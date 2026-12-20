# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: fetching something from an address ZETA did not
choose (a web page, a news feed).

This is the only code of ZETA that reads content from arbitrary places on
the network (and saves the files the user asks ZETA to download: download()),
so it is strict:

  - http and https only, no user name or password in the address;
  - the name is resolved first and every address it resolves to must be a
    public one: loopback, private networks (RFC 1918, unique local IPv6),
    link-local, carrier-grade NAT, multicast, reserved and unspecified
    addresses are refused, also when they hide in an IPv4-mapped, 6to4 or
    NAT64 IPv6 address, and names that only exist on a local network
    (localhost, *.local, *.lan, a bare host name) are refused before any
    lookup. The connection then goes to the very address that was checked
    (no second lookup that could answer differently);
  - the one exception: an address the user typed that is itself plainly
    local (http://192.168.1.20/, http://nas.local/) may be read, and only
    that host: a public-looking name that resolves to a private address is
    refused even when typed, and so is a redirect to any other local host;
  - at most MAX_REDIRECTS redirects, each one checked like the first address,
    never from https down to http;
  - a size limit (counted on the decompressed bytes), one time limit for the
    whole exchange, the content types the caller accepts, no cookies, no
    proxy, the project's User-Agent;
  - what comes back is DATA: this module never interprets it.

Direct connections only: where the network allows the web only through a
proxy, pages and feeds cannot be read (the address check would be
meaningless behind a proxy that resolves names itself).
"""
from __future__ import annotations

import http.client
import ipaddress
import os
import re
import socket
import ssl
import threading
import time
import urllib.parse
import zlib
from dataclasses import dataclass

from i18n import tr

from .. import websearch
from ..providers.base import CancelToken, Canceled

MAX_REDIRECTS = 3
DOWNLOAD_IDLE = 30.0          # seconds a download may wait for the network at a time
DOWNLOAD_SECONDS = 6 * 3600   # and in all
# False: a local address is refused even when the user typed it
TYPED_MAY_BE_LOCAL = True
# names that never leave the local network
LOCAL_SUFFIXES = (".local", ".localhost", ".lan", ".home", ".internal", ".intranet", ".home.arpa",
                  ".localdomain", ".corp", ".private")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

# the lookup of a name, replaceable by the tests
getaddrinfo = socket.getaddrinfo


class FetchError(Exception):
    """Why something could not be fetched. `kind` is a stable key: refused
    (the address is not allowed), offline (no connection, no DNS), timeout,
    http (the site answered with an error; `status`), type (not the kind of
    content asked for), too_large, redirects, network. The message is
    already in the user's language."""

    def __init__(self, kind: str, message: str, status: int = 0):
        super().__init__(message)
        self.kind = kind
        self.status = status


@dataclass
class Fetched:
    url: str               # the final address, after redirects
    content_type: str      # lowercase, without parameters
    charset: str           # from the Content-Type header, "" when not given
    body: bytes
    truncated: bool = False


# ------------------------------------------------------------- the address
def public_address(ip: str) -> bool:
    """True when `ip` is an address on the public internet."""
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        inner = addr.ipv4_mapped or addr.sixtofour
        if inner is None and addr in _NAT64:
            inner = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
        if inner is not None:
            return public_address(str(inner))
    if (addr.is_loopback or addr.is_private or addr.is_link_local or addr.is_multicast
            or addr.is_reserved or addr.is_unspecified or getattr(addr, "is_site_local", False)):
        return False
    # what is left must be positively public (this also drops 100.64.0.0/10,
    # the addresses providers share among customers)
    return bool(addr.is_global)


def _ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return True
    except ValueError:
        return False


def local_name(host: str) -> bool:
    """A name that only means something on this computer or this network."""
    h = host.lower().rstrip(".")
    if not h or _ip_literal(h):
        return False
    return h == "localhost" or "." not in h or h.endswith(LOCAL_SUFFIXES)


def plainly_local(host: str) -> bool:
    """An address that says by itself that it is local: a local name, or a
    literal address that is not public (but never the unspecified, multicast
    or broadcast ones, which are not a place)."""
    h = host.lower().rstrip(".")
    if local_name(h):
        return True
    if not _ip_literal(h):
        return False
    addr = ipaddress.ip_address(h.split("%", 1)[0])
    if addr.is_unspecified or addr.is_multicast or str(addr) == "255.255.255.255":
        return False
    return not public_address(h)


@dataclass
class Target:
    scheme: str
    host: str              # as it goes in the Host header and in TLS
    port: int
    path: str              # path and query, never the fragment
    address: str           # the checked address the connection goes to
    url: str               # the address, normalized


def _refused(reason: str) -> FetchError:
    return FetchError("refused", reason)


def split_address(url: str) -> tuple[str, str, int, str]:
    """(scheme, host, port, path+query) of an http(s) address, or FetchError."""
    url = (url or "").strip()
    if len(url) > 2000 or any(c.isspace() or ord(c) < 32 for c in url):
        raise _refused(tr("That is not a web address I can read."))
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise _refused(tr("That is not a web address I can read.")) from None
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise _refused(tr("I can only read web pages (addresses that start with http or https)."))
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise _refused(tr("I don't read addresses that contain a user name or a password."))
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise _refused(tr("That is not a web address I can read."))
    if not _ip_literal(host):
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise _refused(tr("That is not a web address I can read.")) from None
    if port is None:
        port = 443 if scheme == "https" else 80
    if not 0 < port < 65536:
        raise _refused(tr("That is not a web address I can read."))
    path = urllib.parse.quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    if parts.query:
        path += "?" + urllib.parse.quote(parts.query, safe="/%:@!$&'()*+,;=?~-._")
    return scheme, host, port, path


def check(url: str, local_host: str = "") -> Target:
    """Resolve the address and make sure it may be read. `local_host`: the
    one plainly local host the user typed (see the module notes), else ""."""
    scheme, host, port, path = split_address(url)
    may_be_local = bool(local_host) and TYPED_MAY_BE_LOCAL and host == local_host and plainly_local(host)
    local = tr("That address is on this computer or on the local network: I only read pages on "
               "the internet, unless you write the local address yourself.")
    if local_name(host) and not may_be_local:
        raise _refused(local)
    if _ip_literal(host):
        addresses = [host]
    else:
        try:
            infos = getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise FetchError("offline", tr("I can't find {site}: there is no internet connection, "
                                           "or the address is wrong.").format(site=host)) from None
        except OSError as e:
            raise FetchError("network", tr("I can't reach {site}: {reason}.").format(
                site=host, reason=_reason(e))) from None
        addresses = []
        for info in infos:
            ip = info[4][0]
            if ip not in addresses:
                addresses.append(ip)
    if not addresses:
        raise FetchError("offline", tr("I can't find {site}: there is no internet connection, "
                                       "or the address is wrong.").format(site=host))
    # every address the name resolves to must be allowed, not just the first
    for ip in addresses:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
        if addr.is_unspecified or addr.is_multicast:
            raise _refused(local)
        if not public_address(ip) and not may_be_local:
            raise _refused(local)
    bracket = "[%s]" % host if ":" in host else host
    default = 443 if scheme == "https" else 80
    netloc = bracket if port == default else "%s:%d" % (bracket, port)
    return Target(scheme, host, port, path, addresses[0], "%s://%s%s" % (scheme, netloc, path))


# ---------------------------------------------------------- the connection
class _Pinned(http.client.HTTPConnection):
    """Connects to the address that was checked, whatever the name would
    resolve to now; the name still goes in the Host header."""

    def __init__(self, target: Target, timeout: float, token: CancelToken | None):
        super().__init__(target.host, target.port, timeout=timeout)
        self._target, self._cancel = target, token

    def _raw(self):
        sock = socket.create_connection((self._target.address, self._target.port), self.timeout)
        if self._cancel is not None:
            self._cancel.register(sock)
        return sock

    def connect(self):
        self.sock = self._raw()


class _PinnedTLS(_Pinned):
    default_port = 443

    def connect(self):
        context = ssl.create_default_context()          # certificates checked against the name
        self.sock = context.wrap_socket(self._raw(), server_hostname=self._target.host)


def _user_agent() -> str:
    return websearch._user_agent()


def _site(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


def _matches(content_type: str, accepted) -> bool:
    return any(content_type == a or (a.endswith("/") and content_type.startswith(a))
               or (a.startswith("+") and content_type.endswith(a)) for a in accepted)


def _read_body(resp, limit: int, deadline: float, token, truncate: bool) -> tuple[bytes, bool]:
    """At most `limit` bytes of the body, after decompression."""
    encoding = (resp.getheader("Content-Encoding") or "").strip().lower()
    inflate = zlib.decompressobj(47) if encoding in ("gzip", "x-gzip", "deflate") else None
    if encoding and encoding != "identity" and inflate is None:
        raise FetchError("type", tr("The site sent the page in a form I can't read."))
    out = bytearray()
    while len(out) <= limit:
        if token is not None and token.canceled:
            raise Canceled()
        if time.monotonic() > deadline:
            raise TimeoutError("deadline")
        # read1: what has arrived, without waiting for a full buffer (a site
        # sending one byte at a time must not hold the request open)
        chunk = resp.read1(16384)
        if not chunk:
            # the end of the body, or the socket shut down by the time limit
            # or by «stop»: a body cut short that way is not a page
            if token is not None and token.canceled:
                raise Canceled()
            break
        if inflate is not None:
            try:
                # never inflate more than the limit allows (a small file can
                # hold gigabytes of zeros)
                chunk = inflate.decompress(chunk, limit + 1 - len(out))
            except zlib.error:
                raise FetchError("type", tr("The site sent the page in a form I can't read.")) from None
            while inflate.unconsumed_tail and len(out) + len(chunk) <= limit:
                chunk += inflate.decompress(inflate.unconsumed_tail, limit + 1 - len(out) - len(chunk))
        out += chunk
    if len(out) > limit:
        if not truncate:
            raise FetchError("too_large", tr("That is too large for me to read."))
        return bytes(out[:limit]), True
    return bytes(out), False


def fetch(url: str, *, accept: str, types, max_bytes: int, timeout: float,
          token: CancelToken | None = None, typed: bool = False, truncate: bool = False) -> Fetched:
    """GET `url` inside the rules of this module.

    `types`: accepted content types ("text/html", a prefix "text/", a suffix
    "+xml"). `typed`: the user wrote this very address (see the module
    notes). `truncate`: keep the first max_bytes of a longer body instead of
    refusing it. Raises FetchError (and Canceled)."""
    _scheme, first_host, _port, _path = split_address(url)
    local_host = first_host if typed and plainly_local(first_host) else ""
    # the time limit covers the whole exchange, redirects included: when it
    # passes, the socket is shut down and whatever is waiting on it fails
    own = token.child() if token is not None else CancelToken()
    timer = threading.Timer(timeout, own.cancel, args=("deadline",))
    timer.daemon = True
    timer.start()
    deadline = time.monotonic() + timeout

    def page(resp, target):
        header = resp.getheader("Content-Type") or ""
        content_type = header.split(";", 1)[0].strip().lower()
        if not _matches(content_type, types):
            raise FetchError("type", tr("That address is not a page of text I can read "
                                        "({type}).").format(type=content_type or "?"))
        charset = ""
        for part in header.split(";")[1:]:
            key, _eq, value = part.strip().partition("=")
            if key.lower() == "charset":
                charset = value.strip().strip("\"'").lower()
        if _length(resp) > max_bytes and not truncate and not resp.getheader("Content-Encoding"):
            raise FetchError("too_large", tr("That is too large for me to read."))
        body, cut = _read_body(resp, max_bytes, deadline, own, truncate)
        return Fetched(target.url, content_type, charset, body, cut)
    try:
        with websearch.network(_site(first_host)):
            return _follow(url, local_host, {"Accept": accept, "Accept-Encoding": "gzip, identity"},
                           deadline, own, page)
    except (Canceled, TimeoutError, socket.timeout):
        if own.canceled and own.reason != "deadline":
            raise Canceled() from None
        raise FetchError("timeout", tr("{site} didn't answer in time.").format(
            site=_site(first_host))) from None
    finally:
        timer.cancel()
        own.close()


def download(url: str, path: str, *, max_bytes: int, token: CancelToken | None = None,
             typed: bool = False, idle: float = DOWNLOAD_IDLE) -> str:
    """Save the file at `url` into `path` inside the rules of this module
    (any type, not decompressed). At most `max_bytes`: a longer file is
    refused before it fills the disk. `idle`: the longest wait for the
    network at a time (a large file may take long, a silent site may not).
    Returns the file name the site suggests (Content-Disposition), or "".
    The whole download ends after DOWNLOAD_SECONDS, and `token` (the turn's:
    the stop button) ends it at once.
    Raises FetchError (and Canceled); the file may then be left half written."""
    _scheme, first_host, _port, _path = split_address(url)
    local_host = first_host if typed and plainly_local(first_host) else ""
    own = token.child() if token is not None else CancelToken()
    deadline = time.monotonic() + DOWNLOAD_SECONDS

    def save(resp, _target):
        if _length(resp) > max_bytes:
            raise _too_large(max_bytes)
        written = 0
        f = _disk(open, path, "wb")
        try:
            while True:
                if own.canceled:
                    raise Canceled()
                if time.monotonic() > deadline:
                    raise TimeoutError("deadline")
                chunk = resp.read(1 << 20)        # a network error here is the network's
                if not chunk:
                    if own.canceled:              # the socket shut down by «stop»: not the end
                        raise Canceled()
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise _too_large(max_bytes)
                _disk(f.write, chunk)
            _disk(f.flush)
        finally:
            f.close()
        found = re.search(r'filename="?([^";]+)"?', resp.getheader("Content-Disposition") or "")
        return os.path.basename(found.group(1).strip()) if found else ""
    try:
        with websearch.network(_site(first_host)):
            return _follow(url, local_host, {"Accept": "*/*", "Accept-Encoding": "identity"},
                           deadline, own, save, idle)
    except (Canceled, TimeoutError, socket.timeout):
        if own.canceled:
            raise Canceled() from None
        raise FetchError("timeout", tr("{site} didn't answer in time.").format(
            site=_site(first_host))) from None
    finally:
        own.close()


def _disk(fn, *args):
    """fn(*args), its OSError told as a disk error (full, read-only, no
    permission) rather than as the network's."""
    try:
        return fn(*args)
    except OSError as e:
        raise FetchError("disk", tr("I couldn't save the file: {reason}.").format(
            reason=e.strerror or e)) from None


def _too_large(max_bytes: int) -> FetchError:
    return FetchError("too_large", tr("The file is larger than {size} GB, or than the free space: "
                                      "I didn't download it.").format(size="%.1f" % (max_bytes / 1e9)))


def _http_error(host: str, status: int) -> FetchError:
    site = _site(host)
    if status in (404, 410):
        return FetchError("http", tr("That page doesn't exist on {site}.").format(site=site), status)
    if status in (401, 403, 451):
        return FetchError("http", tr("{site} doesn't let me read that page.").format(site=site), status)
    return FetchError("http", tr("{site} answered with an error ({code}).").format(
        site=site, code=status), status)


def _length(resp) -> int:
    try:
        return int(resp.getheader("Content-Length") or 0)
    except ValueError:
        return 0


def _follow(url, local_host, headers, deadline, token, take, idle=0.0):
    """The request and its redirects; take(response, target) reads the final
    answer (status 200) and gives the result. `idle`: the longest wait for
    the network at a time (0: until the deadline). Canceled and timeouts go
    up to the caller."""
    target = None
    for _hop in range(MAX_REDIRECTS + 1):
        if token.canceled:
            raise Canceled()
        target = check(url, local_host)
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("deadline")
        conn = (_PinnedTLS if target.scheme == "https" else _Pinned)(target, min(left, idle or left), token)
        try:
            conn.request("GET", target.path, headers=dict(headers, **{
                "User-Agent": _user_agent(), "Connection": "close"}))
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                location = (resp.getheader("Location") or "").strip()
                if not location:
                    raise _http_error(target.host, resp.status)
                following = urllib.parse.urljoin(target.url, location)
                if target.scheme == "https" and following.lower().startswith("http:"):
                    raise _refused(tr("The page sends me to an address without encryption: "
                                      "I stopped there."))
                url = following
                continue
            if resp.status != 200:
                raise _http_error(target.host, resp.status)
            return take(resp, target)
        except (FetchError, Canceled, TimeoutError, socket.timeout):
            raise
        except ssl.SSLCertVerificationError:
            raise FetchError("network", tr("The security certificate of {site} is not valid: "
                                           "I didn't read the page.").format(
                site=_site(target.host))) from None
        except (OSError, http.client.HTTPException) as e:
            if token.canceled or time.monotonic() > deadline:
                raise TimeoutError("deadline") from None
            raise FetchError("network", tr("I can't reach {site}: {reason}.").format(
                site=_site(target.host), reason=_reason(e))) from None
        finally:
            conn.close()
    raise FetchError("redirects", tr("{site} keeps sending me to another address: I stopped "
                                     "after {n} redirects.").format(
        site=_site(target.host if target else ""), n=MAX_REDIRECTS))


def _reason(e: Exception) -> str:
    import errno
    num = getattr(e, "errno", None)
    if isinstance(e, ConnectionRefusedError) or num == errno.ECONNREFUSED:
        return tr("connection refused")
    if num in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        return tr("network unreachable")
    if isinstance(e, ssl.SSLError):
        return tr("the secure connection failed")
    return tr("the connection broke off")


def offline_text(site: str) -> str:
    """What ZETA says when a service can't be reached at all."""
    return tr("I can't reach {site}: there seems to be no internet connection right now.").format(
        site=site)


def explain(site: str, e: Exception) -> str:
    """Why a request to a service (the forecast, the place names) failed, in
    the user's words."""
    import errno
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return tr("{site} answered with an error ({code}).").format(site=site, code=e.code)
    reason = getattr(e, "reason", e)
    if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower():
        return tr("{site} didn't answer in time.").format(site=site)
    if isinstance(reason, socket.gaierror) or getattr(reason, "errno", None) in (
            errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN):
        return offline_text(site)
    if isinstance(e, ValueError):
        return tr("{site} sent a reply I can't read.").format(site=site)
    if isinstance(reason, Exception):
        return tr("I can't reach {site}: {reason}.").format(site=site, reason=_reason(reason))
    return offline_text(site)

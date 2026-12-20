# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: downloads that never leave https (6.0).

urllib's default opener follows a redirect from https to plain http, where
anyone on the path can answer in the server's place. Every download whose
content ZETA trusts (the recovery image and its SHA256SUMS, the AI models,
the encyclopedia's metalink and file) goes through open_url: urlopen with a
redirect handler that refuses to go from https to anything else. The refusal
is an urllib.error.HTTPError, which those callers already treat as a server
failure.
"""
import urllib.error
import urllib.parse
import urllib.request


class HttpsRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only when it does not leave https."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old = urllib.parse.urlsplit(req.full_url).scheme.lower()
        new = urllib.parse.urlsplit(newurl).scheme.lower()
        if old == "https" and new != "https":
            raise urllib.error.HTTPError(req.full_url, code, "redirect to %s:// refused (https only)" % new,
                                         headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(HttpsRedirects)


def open_url(request, timeout):
    """urllib.request.urlopen(request, timeout=timeout), https kept across redirects."""
    return _OPENER.open(request, timeout=timeout)

# SPDX-License-Identifier: GPL-3.0-or-later
"""zeta-mcp: other apps on this computer may use ZETA's hands (6.0, off by default).

A small Model Context Protocol server (modelcontextprotocol.io, revision
2026-07-28, which also answers clients of the earlier revisions 2025-11-25,
2025-06-18 and 2025-03-26 that open with `initialize`). Written with the
standard library only: Debian 13 has no Python MCP package (packages.debian.org,
trixie, searched 18 December 2026 for "python3-mcp" and "mcp": none).

Transports (/usr/local/bin/zeta-mcp):
  stdio   `zeta-mcp`: a local client starts it and talks newline-delimited
          JSON-RPC on stdin/stdout; it ends when the client closes stdin.
          The client passes the token in the environment (ZETA_MCP_TOKEN),
          as the specification says for stdio credentials. The token is
          checked again for every message: turning the switch off stops a
          client that is already connected. The safer transport: nothing is
          shared with the other accounts of the computer.
  HTTP    `zeta-mcp --http`: one endpoint, POST /mcp, on 127.0.0.1:PORT only.
          systemd starts it when a client connects (zeta-mcp.socket, enabled
          only by the Settings switch) and it exits after IDLE_SECONDS with no
          authorized request: nothing runs while no app uses it. Every
          request needs `Authorization: Bearer <token>`, checked on the
          headers before any byte of the body is read; a Host other than
          127.0.0.1 or localhost and any foreign Origin are refused (DNS
          rebinding). Each request must arrive whole within REQUEST_SECONDS
          and at most MAX_CONNECTIONS are read at once (one at a time acts),
          so a slow client neither blocks the others nor keeps it running.
          The port is the computer's, shared by every account: while this
          user's socket is not listening (before the login, with the switch
          off) another account could take it and receive the token of a
          client that connects. turn_on refuses a port another account holds
          and `zeta-mcp --status` says who listens (listener()); MCP clients
          cannot connect over a unix socket, so stdio is the advice where
          other people have accounts on the computer.
The token: 32 random bytes in ~/.config/zeta/mcp-token (0600), made when the
user turns the switch on and deleted when it goes off. No token, no service.

Tools (freefall's names, github.com/walidboulanouar/freefall, MIT: ideas only,
no code of it), each through the same gate as ZETA's own sessions
(agent/computer.py) and Settings › AI › ZETA uses the computer:
  observe      the numbered elements of the window in front (never a picture:
               the screen stays on the computer); refused where ZETA never
               goes (the lock screen, password and permission requests,
               apps the user excluded, the terminal)
  act          one line of ZETA's grammar (press 3, type "...", key ctrl+s...).
               An action that sends, buys, pays or deletes is refused here,
               and so is every action with "ask before every action": the
               user confirms only in ZETA's own window, never through the
               client, so those go through run_task
  point        shows where something is (Guide marks), never acts
  run_task     hands a goal to ZETA's window (zeta-core --do): the plan card
               is always shown and the user confirms there
  task_status  how that session is going, from actions.log (steps, result)
  decide       a yes/no or pick-one question about the window in front
  stop         stops what ZETA is doing (the same as Esc twice)
  set_mode     a lower mode for this server's own actions (never higher than
               Settings)
Every action is written to actions.log (origin "mcp") without the typed text,
and the user sees the session's border and pill while it acts; Esc twice
then also refuses every later action of this server (until it starts again).
"""
from __future__ import annotations

import hmac
import io
import json
import os
import re
import secrets
import time
import traceback

from i18n import tr
from system.computer_settings import MODES

PORT = 47823
ENDPOINT = "/mcp"
TOKEN_PATH = os.path.expanduser("~/.config/zeta/mcp-token")
TOKEN_ENV = "ZETA_MCP_TOKEN"
SOCKET_UNIT, SERVICE_UNIT = "zeta-mcp.socket", "zeta-mcp.service"
MODERN = ("2026-07-28",)
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
LEGACY_DEFAULT = "2025-03-26"     # an HTTP request without MCP-Protocol-Version (spec)
IDLE_SECONDS = 120                # the HTTP server exits after this long with no authorized request
REQUEST_SECONDS = 10.0            # the whole HTTP request (line, headers, body) must arrive within this
MAX_CONNECTIONS = 8               # HTTP requests read at the same time; more are closed at once
MAX_BODY = 1_000_000
MAX_DEPTH = 32                    # nesting of a JSON-RPC message (MCP's own need about 6)
MAX_GOAL = 300
TASK_EVERY = 20.0                 # seconds between two run_task: no flood of cards
POINT_SECONDS = 3.0               # how long a mark stays
ORIGIN = "mcp"

V_KEY = "io.modelcontextprotocol/protocolVersion"
CAPS_KEY = "io.modelcontextprotocol/clientCapabilities"
SERVER_KEY = "io.modelcontextprotocol/serverInfo"
# JSON-RPC errors (the MCP range -32020..-32099 only with the specification's meanings)
PARSE_ERROR, INVALID_REQUEST, NO_METHOD, INVALID_PARAMS, INTERNAL = -32700, -32600, -32601, -32602, -32603
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022
NOT_ALLOWED = -31001              # application-defined: the switch is off or the token is wrong

INSTRUCTIONS = (
    "ZETA RAYS: ZETA's hands on this computer. Call observe to read the window in front (numbered "
    "elements, never a picture), then act with one command line at a time. Every action passes ZETA's "
    "safety gate: password fields, the lock screen, permission requests and excluded apps are never "
    "touched. Actions that send, buy, pay, delete or install are refused by act: use run_task, which "
    "shows the user a card in ZETA's window and asks there.")

# besides computer.TALK: the session's ends, ZETA's capabilities (only through
# run_task) and keys or buttons left held down between two calls
NOT_FOR_ACT = {"done", "ask", "do", "hold", "release"}


def server_info() -> dict:
    from system import release
    return {"name": "zeta-mcp", "title": "ZETA RAYS", "version": release.version() or "6.0"}


# ================================================================ the switch
def token() -> str:
    try:
        with open(TOKEN_PATH, encoding="ascii") as f:
            return f.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def enabled() -> bool:
    return bool(token())


def turn_on() -> str:
    """Make a new token (0600) and let systemd listen on 127.0.0.1:PORT; the
    token. OSError when another account already listens there: a client
    would hand it the token."""
    from system import atomic_write, run
    if listener() == "other":
        raise OSError("127.0.0.1:%d is taken by another account of this computer" % PORT)
    os.makedirs(os.path.dirname(TOKEN_PATH), mode=0o700, exist_ok=True)
    value = secrets.token_urlsafe(32)
    atomic_write(TOKEN_PATH, value + "\n", perms=0o600)
    run(["systemctl", "--user", "enable", "--now", SOCKET_UNIT], timeout=20)
    return value


def turn_off() -> None:
    """Stop listening, end a running server and forget the token."""
    from system import run
    run(["systemctl", "--user", "disable", "--now", SOCKET_UNIT], timeout=20)
    run(["systemctl", "--user", "stop", SERVICE_UNIT], timeout=20)
    try:
        os.unlink(TOKEN_PATH)
    except OSError:
        pass


def token_ok(given: str) -> bool:
    want = token()
    return bool(want) and hmac.compare_digest(want.encode(), str(given or "").strip().encode())


NET_TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
# the local addresses, as /proc/net writes them on amd64 and arm64, where a
# client of 127.0.0.1 lands: 127.0.0.1, 0.0.0.0, :: and ::ffff:127.0.0.1
_REACHES_LOOPBACK = {"0100007F", "00000000", "0" * 32, "0000000000000000FFFF00000100007F"}


def listening_uids(table: str, port: int) -> set:
    """The owners (uid) of the sockets of one /proc/net/tcp or tcp6 table
    that listen on `port` where a client of 127.0.0.1 would land."""
    uids = set()
    for line in table.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8 or fields[3] != "0A" or ":" not in fields[1]:      # 0A: LISTEN
            continue
        address, hex_port = fields[1].rsplit(":", 1)
        try:
            if int(hex_port, 16) == port and address.upper() in _REACHES_LOOPBACK:
                uids.add(int(fields[7]))
        except ValueError:
            continue
    return uids


def listener(port: int = PORT) -> str:
    """Who listens on 127.0.0.1:port: "ours" (this user, zeta-mcp.socket),
    "other" (another account holds the port) or "none"."""
    uids = set()
    for path in NET_TABLES:
        try:
            with open(path, encoding="ascii") as f:
                uids |= listening_uids(f.read(), port)
        except (OSError, UnicodeDecodeError):
            continue
    if not uids:
        return "none"
    return "ours" if uids == {os.getuid()} else "other"


# ================================================================ JSON-RPC
class RpcError(Exception):
    def __init__(self, code: int, message: str, data=None, http: int = 400):
        super().__init__(message)
        self.code, self.message, self.data, self.http = code, message, data, http

    def body(self, rid) -> dict:
        err = {"code": self.code, "message": self.message}
        if self.data is not None:
            err["data"] = self.data
        out = {"jsonrpc": "2.0", "error": err}
        if rid is not None:
            out["id"] = rid
        return out


def parse_message(raw):
    """One JSON-RPC message from its text; ValueError when it is not JSON or
    is nested deeper than MAX_DEPTH (json.loads raises RecursionError on a
    deep enough one, and so could str() of a part of it later)."""
    try:
        msg = json.loads(raw)
    except RecursionError:
        raise ValueError("nested too deeply") from None
    stack = [(msg, 1)]
    while stack:
        value, depth = stack.pop()
        if not isinstance(value, (dict, list)):
            continue
        if depth > MAX_DEPTH:
            raise ValueError("nested too deeply")
        stack.extend((child, depth + 1) for child in (value.values() if isinstance(value, dict) else value))
    return msg


def _decode_header(value: str) -> str:
    """An Mcp-Name value, with the specification's Base64 form decoded."""
    import base64
    import binascii
    m = re.fullmatch(r"=\?base64\?([A-Za-z0-9+/=]*)\?=", value or "")
    if not m:
        return value
    try:
        return base64.b64decode(m.group(1), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return "\x00"            # matches no name: a header mismatch


class Server:
    """The protocol, the same for both transports: handle() takes one
    JSON-RPC message and gives (HTTP status, the answer or None)."""

    def __init__(self, tools: Tools | None = None):
        self.tools = tools or Tools()

    def handle(self, msg, headers=None) -> tuple:
        """headers: the HTTP request's headers (lowercase names), None on stdio."""
        rid = msg.get("id") if isinstance(msg, dict) else None
        try:
            return self._handle(msg, headers)
        except RpcError as e:
            error = e
        except Exception:  # noqa: BLE001 - a broken request or tool answers an error, never ends the server
            traceback.print_exc()           # stderr: the journal keeps the bug, the client gets -32603
            error = RpcError(INTERNAL, "Internal error", http=500)
        if isinstance(msg, dict) and "id" not in msg:
            return error.http, None if headers is None else error.body(None)
        return error.http, error.body(rid if isinstance(rid, (str, int)) and not isinstance(rid, bool) else None)

    def _handle(self, msg, headers):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            raise RpcError(INVALID_REQUEST, "Invalid Request")
        method, params = msg["method"], msg.get("params", {})
        if not isinstance(params, dict):
            raise RpcError(INVALID_PARAMS, "params must be an object")
        if "id" not in msg:
            return 202, None                     # notifications: initialized, cancelled... nothing to do
        rid = msg["id"]
        if isinstance(rid, bool) or not isinstance(rid, (str, int)):
            raise RpcError(INVALID_REQUEST, "the id must be a string or an integer")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        modern = V_KEY in meta and method != "initialize"
        if modern:
            self._check_modern(method, params, meta, headers)
        elif headers is not None:
            version = headers.get("mcp-protocol-version") or LEGACY_DEFAULT
            if version not in LEGACY + MODERN:
                raise RpcError(INVALID_REQUEST, "Unsupported protocol version: %s" % version[:40])
        result = self._method(method, params, modern)
        if modern:
            result = dict(result, resultType="complete")
            result["_meta"] = dict(result.get("_meta") or {}, **{SERVER_KEY: server_info()})
        return 200, {"jsonrpc": "2.0", "id": rid, "result": result}

    def _check_modern(self, method, params, meta, headers):
        version = meta.get(V_KEY)
        if version not in MODERN:
            raise RpcError(UNSUPPORTED_VERSION, "Unsupported protocol version",
                           {"supported": list(MODERN + LEGACY), "requested": str(version)[:40]})
        if not isinstance(meta.get(CAPS_KEY), dict):
            raise RpcError(INVALID_PARAMS, "_meta needs %s" % CAPS_KEY)
        if headers is None:
            return
        if headers.get("mcp-protocol-version") != version:
            raise RpcError(HEADER_MISMATCH, "Header mismatch: MCP-Protocol-Version")
        if headers.get("mcp-method") != method:
            raise RpcError(HEADER_MISMATCH, "Header mismatch: Mcp-Method")
        if method == "tools/call" and _decode_header(headers.get("mcp-name") or "") != params.get("name"):
            raise RpcError(HEADER_MISMATCH, "Header mismatch: Mcp-Name")

    def _method(self, method, params, modern) -> dict:
        if method == "initialize":
            asked = params.get("protocolVersion")
            return {"protocolVersion": asked if asked in LEGACY else LEGACY[0],
                    "capabilities": {"tools": {}}, "serverInfo": server_info(), "instructions": INSTRUCTIONS}
        if method == "server/discover":
            return {"supportedVersions": list(MODERN + LEGACY), "capabilities": {"tools": {}},
                    "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments", {})
            if not isinstance(name, str) or name not in TOOL_NAMES:
                raise RpcError(INVALID_PARAMS, "Unknown tool: %s" % str(name)[:60])
            if not isinstance(args, dict):
                raise RpcError(INVALID_PARAMS, "arguments must be an object")
            return self.tools.call(name, args)
        raise RpcError(NO_METHOD, "Method not found", http=404 if modern else 200)


# ================================================================ the tools
def _tool(name, title, description, properties=None, required=(), read_only=False, destructive=False):
    schema = {"type": "object", "properties": properties or {}, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return {"name": name, "title": title, "description": description, "inputSchema": schema,
            "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive,
                            "openWorldHint": False}}


_TEXT = {"type": "string"}
TOOLS = [
    _tool("observe", "Read the window in front",
          "The numbered elements (role, name, state) and the short visible text of the window in front. "
          "Never a picture.", read_only=True),
    _tool("act", "Do one action",
          'One command line of ZETA\'s grammar, for example: press 3 | press "Save" | type "hello" | '
          'key ctrl+s | scroll down 3 | open app "Files" | focus window "Report" | wait 1. Numbers are '
          "those of the last observe. Sending, buying, paying, deleting and installing are refused: use "
          "run_task.", {"line": dict(_TEXT, description="one command line")}, ["line"], destructive=True),
    _tool("point", "Show where something is",
          "Marks an element of the window in front for the user (Guide mode), found by its name as observe "
          "lists it; never clicks.",
          {"target": dict(_TEXT, description="the element's name")}, ["target"], read_only=True),
    _tool("run_task", "Ask ZETA to do a task",
          "Hands a goal to ZETA: the user sees its plan in ZETA's window and confirms there; ZETA then "
          "works with its own local model and asks again before anything sensitive. Returns a task id.",
          {"goal": dict(_TEXT, description="what to do, in words")}, ["goal"], destructive=True),
    _tool("task_status", "How a task is going",
          "waiting (for the user's confirmation), running, done or ended, with the number of steps.",
          {"task": dict(_TEXT, description="the id run_task returned")}, ["task"], read_only=True),
    _tool("decide", "Answer a question about the window",
          "A yes/no or pick-one question about the window in front, answered by ZETA's local model.",
          {"question": _TEXT, "options": {"type": "array", "items": _TEXT, "maxItems": 10}},
          ["question"], read_only=True),
    _tool("stop", "Stop", "Stops what ZETA is doing on the computer, like Esc twice.", read_only=True),
    _tool("set_mode", "Choose a lower mode",
          "guide (only shows), background (no pointer) or drive, for this server's own actions; never "
          "above what the user chose in Settings.",
          {"mode": {"type": "string", "enum": list(MODES)}}, ["mode"]),
]
TOOL_NAMES = {t["name"] for t in TOOLS}


def _result(text: str, error: bool = False, data=None) -> dict:
    out = {"content": [{"type": "text", "text": text}], "isError": bool(error)}
    if data is not None:
        out["structuredContent"] = data
    return out


def _refused(text: str) -> dict:
    return _result(text, True)


class Tools:
    """The tools. Everything they touch comes in through the constructor,
    so the tests give fakes: io (computer_io), settings() (computer_settings
    .load), log(record) (agent.write_log), hand(goal) -> bool (ZETA's window),
    busy() -> bool (a session of ZETA's own is running), notify(title, text),
    hypr(msg) (a Hyprland request), decide(question) -> True/False/None
    (default: cap_computer.decider()), clock, sleep."""

    def __init__(self, io=None, settings=None, log=None, hand=None, busy=None, notify=None, hypr=None,
                 decide=None, clock=time.time, sleep=time.sleep, log_path=""):
        self.io, self.settings, self.log, self.decide = io, settings, log, decide
        self.hand, self.busy, self.notify, self.hypr = hand, busy, notify, hypr
        self.clock, self.sleep = clock, sleep
        self.log_path = log_path
        self.cap = "drive"               # set_mode: this server's own ceiling
        self.last_task = 0.0
        self.told = False
        self.halted = False              # the user pressed Esc twice while it acted: no more actions

    # ---------------------------------------------------------- the pieces
    def _io(self):
        if self.io is None:
            from system import computer_io
            self.io = computer_io
        return self.io

    def _settings(self) -> dict:
        if self.settings is not None:
            return self.settings()
        from system import computer_settings
        return computer_settings.load()

    def _log(self, record):
        if self.log is not None:
            return self.log(record)
        from .agent import write_log
        write_log(record)

    def _busy(self) -> bool:
        if self.busy is not None:
            return self.busy()
        from system import run
        return bool(run(["pgrep", "-x", "-u", str(os.getuid()), "zeta-drive-hud"]).strip())

    def _hand(self, goal) -> bool:
        if self.hand is not None:
            return self.hand(goal)
        from search import inline
        from system import spawn
        return spawn(["zeta-core", "--do", inline.save_task(goal)])

    def _notify_once(self):
        if self.told:
            return
        self.told = True
        title = tr("Another app is using ZETA's hands")
        text = tr("Press Esc twice to stop it. You can turn this off in Settings › AI › ZETA uses the "
                  "computer.")
        if self.notify is not None:
            self.notify(title, text)
        else:
            from system import notify
            notify(title, text, icon="dialog-warning")

    def mode(self, settings) -> str:
        """The lower of Settings' mode and this server's ceiling."""
        chosen = settings.get("mode") if settings.get("mode") in MODES else "background"
        return MODES[min(MODES.index(chosen), MODES.index(self.cap))]

    def _session(self, settings, mode):
        from . import computer as C
        return C.Session("", mode, bool(settings.get("ask_every_action")),
                         tuple(settings.get("never_apps") or ()), origin=ORIGIN)

    def _ready(self):
        """The settings, or the refusal when ZETA may not use the computer now."""
        settings = self._settings()
        if not settings.get("enabled", True):
            return None, _refused("“ZETA uses the computer” is off in Settings › AI.")
        if self.halted:
            return None, _refused("The user stopped this app with Esc twice: no more actions until it "
                                  "connects again.")
        if self._busy():
            return None, _refused("ZETA is already using the computer: wait for it, or call stop.")
        return settings, None

    # ---------------------------------------------------------- the calls
    def call(self, name: str, args: dict) -> dict:
        """The tool's result; a failure of the desktop (a capture, a helper)
        is a tool error the client reads, never the end of the server."""
        try:
            return getattr(self, "t_" + name)(args)
        except (KeyError, TypeError, ValueError) as e:
            return _refused("Invalid arguments: %s" % e)
        except OSError as e:
            return _refused("It did not work: %s" % (e.strerror or e))

    @staticmethod
    def _text_arg(args, key, limit) -> str:
        value = args.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("%s must be a non-empty string" % key)
        return " ".join(value.split())[:limit]

    def _observe(self, settings, mode):
        """(the observation, a refusal or None): never where ZETA never goes."""
        from . import computer as C
        obs = self._io().observe(window=None, want_image=False, whole_screen=False)
        never = C._place_checks({"verb": "observe"}, obs, self._session(settings, mode))
        return obs, (_refused(never.why) if never is not None else None)

    def t_observe(self, args):
        from . import computer as C
        settings, refusal = self._ready()
        if refusal:
            return refusal
        obs, refusal = self._observe(settings, self.mode(settings))
        if refusal:
            return refusal
        items = [{"n": i.get("n"), "role": i.get("role"), "name": i.get("name"),
                  "state": i.get("state")} for i in list(obs.get("items") or ())[:C.MAX_ITEMS]]
        return _result(C.observation_text(dict(obs, image="")), data={"app": C.app_name(obs), "items": items})

    def t_act(self, args):
        from . import computer as C
        line = self._text_arg(args, "line", C.MAX_TEXT + 40)
        try:
            action = C.parse(line)
        except C.GrammarError as e:
            return _refused("Not a command ZETA knows: %s" % e)
        if action["verb"] in C.TALK | NOT_FOR_ACT:
            return _refused("act takes one action on the screen, not %s (run_task can use ZETA's own actions)"
                            % action["verb"])
        settings, refusal = self._ready()
        if refusal:
            return refusal
        return self._do(action, settings, self.mode(settings))

    def t_point(self, args):
        action = {"verb": "point", "target": self._text_arg(args, "target", 120)}
        settings, refusal = self._ready()
        if refusal:
            return refusal
        return self._do(action, settings, "guide", hold=POINT_SECONDS)

    def _do(self, action, settings, mode, hold=0.0):
        from . import computer as C
        obs, refusal = self._observe(settings, mode)
        if refusal:
            return refusal
        session = self._session(settings, mode)
        io = self._io()
        pinned, never = C.pin(action, obs, session, getattr(io, "find_window", None))
        if never is not None:
            return self._refuse(action, obs, never.why)
        action = pinned
        if action["verb"] in C.LOCATED:
            early = C.pointer_checks(action, obs, session)
            if early is not None:
                return self._refuse(action, obs, early.why)
            found = C.locate(action, obs, lambda *_a: "")      # elements by name only: no picture here
            if found is None:
                return self._refuse(action, obs, "no element with that name in the window in front")
            action = found
        verdict = C.gate(action, obs, session)
        if verdict.kind == "never":
            return self._refuse(action, obs, verdict.why)
        if verdict.kind == "confirm":
            return self._refuse(action, obs, "this needs the user's confirmation, which only ZETA's window "
                                             "asks for: use run_task")
        self._notify_once()
        handle = io.begin(self._halt, mode=mode)
        try:
            io.status(handle, C.describe(action, obs, private=True))
            ok, detail = io.act(action, obs, mode)
            if ok and hold:
                self.sleep(hold)
        finally:
            io.end(handle)
        self._record(action, obs, ok, "done" if ok else "failed")
        if not ok:
            why = io.explain(detail) if hasattr(io, "explain") else ""
            return _refused("It did not work: %s" % (why or detail or "unknown reason"))
        if mode == "guide":
            return _result("Shown to the user.", data={"ok": True, "changed": False})
        self.sleep(C.SETTLE)
        after = io.observe(window=None, want_image=False, whole_screen=False)
        changed = after.get("hash") != obs.get("hash")
        return _result("Done; the window %s." % ("changed" if changed else "looks the same"),
                       data={"ok": True, "changed": changed})

    def _halt(self):
        """Esc twice while this server acted: every later action is refused."""
        self.halted = True

    def _refuse(self, action, obs, why):
        self._record(action, obs, False, "refused: " + why)
        return _refused("Refused: %s" % why)

    def _record(self, action, obs, ok, outcome):
        from . import computer as C
        self._log(C.step_record(action, obs, ok, outcome, ORIGIN))

    def t_run_task(self, args):
        goal = self._text_arg(args, "goal", MAX_GOAL)
        _settings, refusal = self._ready()
        if refusal:
            return refusal
        now = self.clock()
        if now - self.last_task < TASK_EVERY:
            return _refused("One task at a time: try again in a few seconds.")
        if not self._hand(goal):
            return _refused("ZETA's window could not be opened.")
        self.last_task = now
        self._log({"action": "mcp_task", "args": {}, "ok": True, "origin": ORIGIN})
        task = "task-" + time.strftime("%Y%m%dT%H%M%S", time.localtime(now))
        return _result("Handed to ZETA as %s: the user confirms in ZETA's window." % task, data={"task": task})

    def t_task_status(self, args):
        task = self._text_arg(args, "task", 40)
        m = re.fullmatch(r"task-(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)", task)
        if not m:
            return _refused("Unknown task id.")
        since = "%s-%s-%sT%s:%s:%s" % m.groups()
        from system import computer_settings
        status = task_status(computer_settings.log_tail(self.log_path), since)
        return _result("%s, %d steps." % (status["status"], status["steps"]), data=status)

    def _decider(self):
        """decide(question) -> True, False or None: the session's small,
        fast yes-or-no model (computer.run's decide), when ZETA has one."""
        if self.decide is not None:
            return self.decide
        from . import cap_computer
        maker = getattr(cap_computer, "decider", None)
        return maker() if maker is not None else None

    def t_decide(self, args):
        """yes/no, or the first option the decision model says yes to."""
        from . import computer as C
        question = self._text_arg(args, "question", 300)
        options = args.get("options") or []
        if not isinstance(options, list) or not all(isinstance(o, str) for o in options) or len(options) > 10:
            raise ValueError("options must be a list of at most 10 strings")
        settings, refusal = self._ready()
        if refusal:
            return refusal
        obs, refusal = self._observe(settings, self.mode(settings))
        if refusal:
            return refusal
        from ..providers.base import ProviderError
        window = C.observation_text(dict(obs, image=""))
        try:
            decide = self._decider()
            if decide is None:
                return _refused("No decision model is installed: ZETA cannot answer this now.")
            answer = self._answer(decide, window, question, options)
        except ProviderError:
            return _refused("ZETA's local model is not answering now: try again in a moment.")
        return _result(answer, data={"answer": answer})

    @staticmethod
    def _answer(decide, window, question, options) -> str:
        """yes, no or unsure; with options, the first one decide says yes to, or none."""
        if not options:
            return {True: "yes", False: "no"}.get(decide("%s\n%s\nAnswer yes or no." % (window, question)), "unsure")
        for option in (" ".join(o.split())[:80] for o in options):
            if decide('%s\n%s\nIs the answer "%s"? Answer yes or no.' % (window, question, option)) is True:
                return option
        return "none"

    def t_stop(self, args):
        """Esc twice, as the session's own binds report it (computer_io.Watch)."""
        from system import hypr_ipc
        send = self.hypr or (lambda msg: hypr_ipc.request(msg, 3.0, any_instance=True))
        for _ in range(2):
            send("dispatch hl.dsp.event('zeta-drive esc')")
        return _result("Asked ZETA to stop.")

    def t_set_mode(self, args):
        mode = args.get("mode")
        if mode not in MODES:
            raise ValueError("mode must be one of %s" % ", ".join(MODES))
        chosen = self._settings().get("mode")
        top = MODES.index(chosen) if chosen in MODES else 1
        if MODES.index(mode) > top:
            return _refused("Only the user can allow %s, in Settings › AI › ZETA uses the computer." % mode)
        self.cap = mode
        return _result("Mode for this server: %s." % mode, data={"mode": mode})


def task_status(lines, since: str) -> dict:
    """{"status": waiting | running | done | ended, "steps"} of the first
    session of ZETA (actions.log, origin "computer") that began at or after
    `since` (ISO time, as the log writes it)."""
    steps = 0
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("origin") != "computer" or str(entry.get("t", "")) < since:
            continue
        if entry.get("action") == "computer_step":
            steps += 1
        elif entry.get("action") == "computer_session":
            args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
            n = args.get("steps") if isinstance(args.get("steps"), int) else steps
            return {"status": "done" if entry.get("ok") is True else "ended", "steps": n}
    return {"status": "running" if steps else "waiting", "steps": steps}


# ================================================================ the transports
def serve_stdio(stdin, stdout, server: Server | None = None, allowed: bool | None = None) -> None:
    """Newline-delimited JSON-RPC until stdin closes. Every message is served
    only while the switch is on and the client's token (ZETA_MCP_TOKEN) is
    the current one, checked again for each (one small file read): once the
    user turns it off, the next request is refused. Otherwise the answer is
    an error that says how to turn it on. allowed: a fixed answer (tests)."""
    server = server or Server()
    given = os.environ.get(TOKEN_ENV, "")
    for raw in stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = parse_message(raw)
        except ValueError:
            _write(stdout, RpcError(PARSE_ERROR, "Parse error").body(None))
            continue
        if not (token_ok(given) if allowed is None else allowed):
            if isinstance(msg, dict) and "id" in msg:
                _write(stdout, RpcError(NOT_ALLOWED, NOT_ALLOWED_TEXT).body(msg.get("id")))
            continue
        _status, answer = server.handle(msg)
        if answer is not None:
            _write(stdout, answer)


NOT_ALLOWED_TEXT = ("Other apps may not use ZETA's hands: turn it on in Settings › AI › ZETA uses the "
                    "computer, then give this app the token it shows (ZETA_MCP_TOKEN).")


def _write(stdout, message: dict) -> None:
    stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
    stdout.flush()


def host_ok(host: str, port: int) -> bool:
    return (host or "").lower() in ("127.0.0.1:%d" % port, "localhost:%d" % port)


def origin_ok(origin, port: int) -> bool:
    """No Origin (a local program), or this server's own."""
    return origin is None or origin.lower() in ("http://127.0.0.1:%d" % port, "http://localhost:%d" % port)


def _reply(status, data=None, extra=()) -> tuple:
    payload = json.dumps(data, ensure_ascii=False).encode() if data is not None else b""
    return status, list(extra) + ([("Content-Type", "application/json")] if data is not None else []), payload


def content_length(headers: dict):
    """The request's Content-Length: 0 when there is none, None when it is
    not a plain number."""
    value = (headers.get("content-length") or "0").strip()
    return int(value) if re.fullmatch(r"[0-9]{1,12}", value) else None


def http_refusal(method: str, path: str, headers: dict, port: int = PORT):
    """The answer to a request refused on its headers alone (Host, Origin,
    token, path, method, size), before any byte of its body is read; None
    when it may go on. Headers with lowercase names."""
    if not host_ok(headers.get("host"), port) or not origin_ok(headers.get("origin"), port):
        return _reply(403, RpcError(INVALID_REQUEST, "Forbidden").body(None))
    auth = headers.get("authorization") or ""
    if not (auth[:7].lower() == "bearer " and token_ok(auth[7:])):
        return _reply(401, RpcError(NOT_ALLOWED, "A valid bearer token is needed").body(None),
                      [("WWW-Authenticate", 'Bearer realm="zeta-mcp"')])
    if path.split("?", 1)[0] != ENDPOINT:
        return _reply(404)
    if method != "POST":
        return _reply(405, extra=[("Allow", "POST")])
    size = content_length(headers)
    if size is None:
        return _reply(400, RpcError(INVALID_REQUEST, "Bad Content-Length").body(None))
    if size > MAX_BODY:
        return _reply(413)
    return None


def http_answer(method: str, path: str, headers: dict, body: bytes, port: int = PORT,
                server: Server | None = None) -> tuple:
    """(status, extra headers, body bytes) of one HTTP request; headers with
    lowercase names. The whole HTTP policy in one pure function."""
    refusal = http_refusal(method, path, headers, port)
    if refusal is not None:
        return refusal
    if len(body) > MAX_BODY:
        return _reply(413)
    try:
        msg = parse_message(body.decode("utf-8"))
    except ValueError:                           # UnicodeDecodeError too
        return _reply(400, RpcError(PARSE_ERROR, "Parse error").body(None))
    status, answer = (server or Server()).handle(msg, headers)
    return _reply(status, answer)


class DeadlineReader(io.RawIOBase):
    """A connection's bytes with one deadline for the whole request: a
    client that sends a byte every few seconds cannot hold the server."""

    def __init__(self, sock, deadline: float):
        super().__init__()
        self.sock, self.deadline = sock, deadline

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("the request took longer than %.0f s" % REQUEST_SECONDS)
        self.sock.settimeout(left)
        return self.sock.recv_into(buffer)


def passed_socket(port: int):
    """The listening socket zeta-mcp.socket passed (fd 3), None when systemd
    did not start this process; OSError when fd 3 is not a TCP socket on
    127.0.0.1:port (nothing is served then)."""
    import socket
    try:
        count = int(os.environ.get("LISTEN_FDS") or 0)
    except ValueError:
        count = 0
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or count < 1:
        return None
    sock = socket.socket(fileno=3)
    if (sock.family != socket.AF_INET or sock.type != socket.SOCK_STREAM
            or sock.getsockname() != ("127.0.0.1", port)):
        sock.close()
        raise OSError("fd 3 is not zeta-mcp.socket's 127.0.0.1:%d" % port)
    return sock


def serve_http(port: int = PORT, server: Server | None = None, idle: float = IDLE_SECONDS) -> None:
    """Answer on 127.0.0.1 (the socket systemd passed, else bound here)
    until `idle` seconds go by without an authorized request. Requests are
    read in threads (at most MAX_CONNECTIONS, each within REQUEST_SECONDS)
    and served one at a time."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from socketserver import ThreadingMixIn
    server = server or Server()
    state = {"last": time.monotonic()}
    serving, slots = threading.Lock(), threading.BoundedSemaphore(MAX_CONNECTIONS)

    class Handler(BaseHTTPRequestHandler):
        timeout = REQUEST_SECONDS

        def setup(self):
            super().setup()
            self.rfile.close()                   # the plain reader, replaced by one with a deadline
            self.rfile = io.BufferedReader(DeadlineReader(self.connection, time.monotonic() + REQUEST_SECONDS))

        def _any(self):
            headers = {k.lower(): v for k, v in self.headers.items()}
            answer = http_refusal(self.command, self.path, headers, port)
            if answer is None:
                body = self.rfile.read(content_length(headers))
                with serving:
                    answer = http_answer(self.command, self.path, headers, body, port, server)
                state["last"] = time.monotonic()
            status, extra, payload = answer
            self.connection.settimeout(REQUEST_SECONDS)
            self.send_response(status)
            for k, v in extra:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True

        do_POST = do_GET = do_DELETE = do_PUT = _any

        def log_message(self, *_args):      # nothing of the requests goes to the journal
            pass

    class Http(ThreadingMixIn, HTTPServer):
        allow_reuse_address = False      # never share the port (listener())
        daemon_threads = False           # the exit waits for the requests being served

        def process_request(self, request, client_address):
            if not slots.acquire(blocking=False):
                self.shutdown_request(request)       # too many at once: closed unanswered
                return
            super().process_request(request, client_address)

        def process_request_thread(self, request, client_address):
            try:
                super().process_request_thread(request, client_address)
            finally:
                slots.release()

    passed = passed_socket(port)
    if passed is not None:
        httpd = Http(("127.0.0.1", port), Handler, bind_and_activate=False)
        httpd.socket.close()
        httpd.socket = passed
    else:
        httpd = Http(("127.0.0.1", port), Handler)
    with httpd:
        while True:
            left = idle - (time.monotonic() - state["last"])
            if left <= 0:
                break
            httpd.timeout = left
            httpd.handle_request()

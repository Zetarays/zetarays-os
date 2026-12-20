#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""zeta-mcp (6.0, W5-C): other apps on this computer may use ZETA's hands.

  - off by default: no token, the socket unit not enabled in the image,
    127.0.0.1 only, the port the same in the unit and the code; turning it
    on writes a 0600 token and enables the socket, off removes both;
  - the protocol: the legacy handshake (initialize), the modern revision
    (server/discover, per-request _meta, unsupported version, missing
    capabilities, header mismatch), ping, notifications, bad requests;
  - tools/list: freefall's tool names with valid schemas;
  - HTTP: Host and Origin checks, bearer token (missing, wrong, right),
    GET 405, other paths 404, a real request through serve_http on a free
    port, idle exit;
  - stdio: refused without the token, served with it, parse errors;
  - SEC-1: the token checked for every stdio message (the switch turned
    off mid-session), deep JSON refused without a crash, the headers
    decide before the body is read, a slow client neither blocks another
    one nor keeps the server running, at most MAX_CONNECTIONS at once,
    who listens on the shared port (another account: turn_on refuses), the
    socket systemd passes is checked, run_task after Esc twice or while
    ZETA is busy;
  - every action through computer.py's gate: password field, confirmation
    (refused here: only ZETA's window asks), lock screen, excluded app,
    terminal, Background mode without the pointer, "ask before every
    action"; observe never returns a picture; actions.log without the
    typed text; point only marks (Guide); set_mode never above Settings;
    run_task hands the goal to ZETA's window, at most one every 20 s;
    task_status from actions.log; stop sends Esc twice.

Nothing real is touched: HOME is a temporary folder, the eyes and hands
are fakes, no systemctl runs.

    python3 tools/tests/test_zeta_mcp.py
"""
import http.client
import io
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-mcp-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "ZETA_MCP_TOKEN"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

import system  # noqa: E402
from intelligence.agent import cap_ui  # noqa: E402
from intelligence.agent import mcp_server as P  # noqa: E402

LOCKED = {"on": False}
cap_ui._screen_locked = lambda: LOCKED["on"]
FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


# ================================================================ off by default
UNITS = os.path.join(CHROOT, "usr", "lib", "systemd", "user")
sock_unit = open(os.path.join(UNITS, "zeta-mcp.socket"), encoding="utf-8").read()
svc_unit = open(os.path.join(UNITS, "zeta-mcp.service"), encoding="utf-8").read()
check("ListenStream=127.0.0.1:%d\n" % P.PORT in sock_unit, "units: the socket listens on 127.0.0.1:%d only" % P.PORT)
check("ConditionPathExists=%h/.config/zeta/mcp-token" in sock_unit and
      "ConditionPathExists=%h/.config/zeta/mcp-token" in svc_unit, "units: no token, no socket and no service")
check("ExecStart=/usr/local/bin/zeta-mcp --http" in svc_unit, "units: the service runs zeta-mcp --http")
wants = []
for root, _dirs, files in os.walk(os.path.join(CHROOT, "etc", "systemd")):
    wants += [f for f in files if f.startswith("zeta-mcp")]
check(wants == [], "off by default: no zeta-mcp unit enabled in the image")
check(len("zeta-mcp") <= 15 and os.access(os.path.join(CHROOT, "usr", "local", "bin", "zeta-mcp"), os.X_OK),
      "the command exists, executable, a short process name")
check(not P.enabled() and P.token() == "", "off by default: no token in a new home")
check(P.IDLE_SECONDS <= 300, "the HTTP server exits when idle")

ran = []
system.run = lambda cmd, **kw: ran.append(cmd) or ""
value = P.turn_on()
check(P.enabled() and P.token() == value and len(value) >= 40, "on: a long random token")
check(stat.S_IMODE(os.stat(P.TOKEN_PATH).st_mode) == 0o600, "on: the token file is 0600")
check(["systemctl", "--user", "enable", "--now", "zeta-mcp.socket"] in ran, "on: the socket is enabled")
check(P.token_ok(value) and not P.token_ok(value + "x") and not P.token_ok(""), "token: compared exactly")
P.turn_off()
check(not P.enabled() and ["systemctl", "--user", "disable", "--now", "zeta-mcp.socket"] in ran,
      "off: socket disabled and token forgotten")
TOKEN = P.turn_on()


# ================================================================ fakes
class FakeIO:
    def __init__(self):
        self.obs = None
        self.acted = []
        self.began = []
        self.ended = 0
        self.ok = True
        self.after = None

    def observe(self, window=None, want_image=False, whole_screen=False):
        self.looked = (want_image, whole_screen)
        if self.acted and self.after is not None:
            return self.after
        return self.obs

    def begin(self, on_stop, mode="drive", window=None):
        self.began.append(mode)
        self.on_stop = on_stop
        return "handle"

    def status(self, handle, text):
        self.status_text = text

    def act(self, action, obs, mode):
        self.acted.append((action, mode))
        return (True, "") if self.ok else (False, "no-element")

    def end(self, handle):
        self.ended += 1

    def explain(self, detail):
        return "the button is gone"


def window(app, items, cls=None, title=None):
    return {"window": {"app": app, "class": cls or app.lower(), "title": title or app, "address": "0x1"},
            "items": items, "hash": "h1", "text": "Hello", "image": "/tmp/should-not-leave.png"}


def el(n, role, name, state=()):
    return {"n": n, "role": role, "name": name, "state": list(state), "box": [10 * n, 10, 8, 8]}


FORM = window("Firefox", [el(1, "entry", "Name", ["focused", "editable"]), el(2, "password text", "Password"),
                          el(3, "push button", "Send"), el(4, "push button", "Next"), el(5, "push button", "Delete")])
SETTINGS = {"enabled": True, "mode": "background", "ask_every_action": False, "never_apps": []}
LOG = []
HANDED = []
NOTES = []
HYPR = []
NOW = {"t": 1_800_000_000.0}


def make(io_=None, **over):
    io_ = io_ or FakeIO()
    io_.obs = io_.obs or FORM
    s = dict(SETTINGS, **over)
    tools = P.Tools(io=io_, settings=lambda: s, log=LOG.append, hand=lambda g: HANDED.append(g) or True,
                    busy=lambda: False, notify=lambda t, x: NOTES.append(t), hypr=HYPR.append,
                    clock=lambda: NOW["t"], sleep=lambda s: None, log_path=os.path.join(TMP, "actions.log"))
    return P.Server(tools), tools, io_


def legacy(server, method, params=None, rid=1):
    return server.handle({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})


META = {P.V_KEY: "2026-07-28", P.CAPS_KEY: {}, "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "1"}}


def modern(server, method, params=None, rid=1, headers=None, meta=None):
    p = dict(params or {}, _meta=meta if meta is not None else META)
    return server.handle({"jsonrpc": "2.0", "id": rid, "method": method, "params": p}, headers)


def call(server, name, args=None):
    status, body = legacy(server, "tools/call", {"name": name, "arguments": args or {}})
    return body["result"]


# ================================================================ the protocol
server, tools, fio = make()
status, body = legacy(server, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                             "clientInfo": {"name": "x", "version": "1"}})
r = body["result"]
check(status == 200 and r["protocolVersion"] == "2025-06-18" and r["capabilities"] == {"tools": {}}
      and r["serverInfo"]["name"] == "zeta-mcp", "legacy: initialize answers the version asked")
check("resultType" not in r, "legacy: no modern fields")
check(legacy(server, "initialize", {"protocolVersion": "1999-01-01"})[1]["result"]["protocolVersion"] == "2025-11-25",
      "legacy: an unknown version gets the latest legacy one")
check(server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) == (202, None),
      "notifications: no answer (202 on HTTP)")
check(legacy(server, "ping")[1]["result"] == {}, "ping")
status, body = modern(server, "server/discover")
r = body["result"]
check(status == 200 and r["resultType"] == "complete" and "2026-07-28" in r["supportedVersions"]
      and r["capabilities"] == {"tools": {}} and r["_meta"][P.SERVER_KEY]["name"] == "zeta-mcp"
      and r["instructions"], "modern: server/discover")
status, body = modern(server, "tools/list", meta=dict(META, **{P.V_KEY: "2099-01-01"}))
check(status == 400 and body["error"]["code"] == -32022 and body["error"]["data"]["requested"] == "2099-01-01"
      and "2026-07-28" in body["error"]["data"]["supported"], "modern: an unsupported version (-32022)")
status, body = modern(server, "tools/list", meta={P.V_KEY: "2026-07-28"})
check(status == 400 and body["error"]["code"] == -32602, "modern: client capabilities are required (-32602)")
status, body = modern(server, "nope/nothing")
check(status == 404 and body["error"]["code"] == -32601, "modern: unknown method (404, -32601)")
check(legacy(server, "nope")[1]["error"]["code"] == -32601, "legacy: unknown method (-32601)")
check(server.handle([1, 2])[1]["error"]["code"] == -32600, "a batch is an invalid request")
check(server.handle({"jsonrpc": "1.0", "id": 1, "method": "ping"})[1]["error"]["code"] == -32600, "jsonrpc 2.0 only")
check(server.handle({"jsonrpc": "2.0", "id": True, "method": "ping"})[1]["error"]["code"] == -32600,
      "a boolean id is refused")
check(legacy(server, "tools/call", {"name": "format_disk", "arguments": {}})[1]["error"]["code"] == -32602,
      "unknown tool (-32602)")

H = {"mcp-protocol-version": "2026-07-28", "mcp-method": "tools/call", "mcp-name": "observe"}
status, body = modern(server, "tools/call", {"name": "observe", "arguments": {}}, headers=H)
check(status == 200 and body["result"]["resultType"] == "complete", "modern over HTTP: matching headers")
status, body = modern(server, "tools/call", {"name": "observe", "arguments": {}}, headers=dict(H, **{"mcp-name": "act"}))
check(status == 400 and body["error"]["code"] == -32020, "modern over HTTP: Mcp-Name mismatch (-32020)")
status, body = modern(server, "tools/call", {"name": "observe", "arguments": {}},
                      headers=dict(H, **{"mcp-name": "=?base64?b2JzZXJ2ZQ==?="}))
check(status == 200, "modern over HTTP: Mcp-Name in Base64")
status, body = modern(server, "tools/list", headers=dict(H, **{"mcp-method": "tools/list",
                                                               "mcp-protocol-version": "2025-11-25"}))
check(status == 400 and body["error"]["code"] == -32020, "modern over HTTP: version header mismatch")
check(server.handle({"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"mcp-protocol-version": "1990-01-01"})[0] == 400,
      "legacy over HTTP: an unknown version header is refused")

# ================================================================ the tools list
status, body = legacy(server, "tools/list")
names = [t["name"] for t in body["result"]["tools"]]
check(names == ["observe", "act", "point", "run_task", "task_status", "decide", "stop", "set_mode"],
      "tools/list: freefall's names, in a stable order")
check(all(t["inputSchema"]["type"] == "object" and t["inputSchema"].get("additionalProperties") is False
          and t["description"] for t in body["result"]["tools"]), "tools/list: object schemas, described")
check(all(set(t["inputSchema"].get("required", [])) <= set(t["inputSchema"]["properties"])
          for t in body["result"]["tools"]), "tools/list: required arguments exist")

# ================================================================ observe
server, tools, fio = make()
res = call(server, "observe")
text = res["content"][0]["text"]
check(not res["isError"] and '"Send"' in text and "Picture: none" in text, "observe: the elements, as text")
check(fio.looked == (False, False), "observe: never asks for a picture, only the window in front")
check("should-not-leave" not in json.dumps(res) and "image" not in json.dumps(res["structuredContent"]),
      "observe: no picture in the answer")
check(res["structuredContent"]["app"] == "Firefox" and len(res["structuredContent"]["items"]) == 5,
      "observe: structured items")
LOCKED["on"] = True
res = call(server, "observe")
check(res["isError"] and "locked" in res["content"][0]["text"], "observe: never the lock screen")
LOCKED["on"] = False
for win, what in ((window("Polkit", [], cls="polkit-gnome-authentication-agent-1", title="Authentication"),
                   "a permission request"),
                  (window("foot", [el(1, "terminal", "")], cls="foot"), "the terminal")):
    fio.obs = win
    res = call(server, "observe")
    check(res["isError"], "observe: refused in %s" % what)
server, tools, fio = make(never_apps=["Firefox"])
check(call(server, "observe")["isError"], "observe: refused in an app the user excluded")
server, tools, fio = make(enabled=False)
check("off" in call(server, "observe")["content"][0]["text"], "observe: refused while ZETA uses the computer is off")
busy_tools = P.Tools(io=FakeIO(), settings=lambda: SETTINGS, busy=lambda: True)
busy_tools.io.obs = FORM
check("already" in busy_tools.call("observe", {})["content"][0]["text"], "observe: refused during ZETA's own session")

# ================================================================ act: through the gate
LOG.clear()
server, tools, fio = make()
fio.after = dict(FORM, hash="h2")
res = call(server, "act", {"line": 'type "Jane Smith"'})
check(not res["isError"] and res["structuredContent"] == {"ok": True, "changed": True}, "act: typed, the window changed")
check(fio.acted[0] == ({"verb": "type", "text": "Jane Smith"}, "background"), "act: the hands got it in Background")
check(fio.began == ["background"] and fio.ended == 1, "act: the session's border is shown, then ended")
check("Jane" not in fio.status_text, "act: the pill never shows the typed text")
check(LOG and LOG[-1]["origin"] == "mcp" and LOG[-1]["ok"] is True and "Jane" not in json.dumps(LOG),
      "act: actions.log line, origin mcp, never the typed text")
check(NOTES == ["Another app is using ZETA's hands"], "act: the user is told once")
call(server, "act", {"line": "press 4"})
check(NOTES == ["Another app is using ZETA's hands"], "act: told only once per server")

server, tools, fio = make()
res = call(server, "act", {"line": "press 2"})
check(res["isError"] and "password" in res["content"][0]["text"] and not fio.acted, "act: never a password field")
res = call(server, "act", {"line": "press 3"})
check(res["isError"] and "run_task" in res["content"][0]["text"] and not fio.acted,
      "act: Send needs a confirmation: refused here, run_task instead")
res = call(server, "act", {"line": "press 5"})
check(res["isError"] and not fio.acted, "act: Delete needs a confirmation: refused")
res = call(server, "act", {"line": 'type "Tr0ub4dor&3x"'})
check(res["isError"] and not fio.acted, "act: never types a password-like text")
res = call(server, "act", {"line": "key super+q"})
check(res["isError"] and not fio.acted, "act: never the system's shortcuts")
res = call(server, "act", {"line": 'open app "foot"'})
check(res["isError"] and not fio.acted, "act: never opens the terminal")
res = call(server, "act", {"line": 'click "Next"'})
check(res["isError"] and "mouse" in res["content"][0]["text"].lower() and not fio.acted,
      "act: no pointer in Background mode")
check(all("Tr0ub4dor" not in json.dumps(x) for x in LOG), "act: refused lines never log the text")
res = call(server, "act", {"line": 'done "ok"'})
check(res["isError"] and "not done" in res["content"][0]["text"], "act: done is not an action")
res = call(server, "act", {"line": 'do set_wallpaper name="x"'})
check(res["isError"] and "run_task" in res["content"][0]["text"] and not fio.acted,
      "act: ZETA's own actions (do) only through run_task")
res = call(server, "act", {"line": "hold shift"})
check(res["isError"] and not fio.acted, "act: nothing held down between two calls")
res = call(server, "act", {"line": "press three"})
check(res["isError"] and "Not a command" in res["content"][0]["text"], "act: a bad line is refused with the reason")
check(call(server, "act", {})["isError"], "act: the line is required")

server, tools, fio = make(ask_every_action=True)
res = call(server, "act", {"line": "press 4"})
check(res["isError"] and not fio.acted, "act: with «ask before every action» everything goes through ZETA's window")
server, tools, fio = make(mode="drive", drive_explained=True)
res = call(server, "act", {"line": 'click "Next"'})
check(not res["isError"] and fio.acted[0][0]["verb"] == "click" and fio.acted[0][0]["x"] == 44,
      "act: in Drive a click on an element by name: %s" % (fio.acted[:1],))
res = call(server, "act", {"line": 'click "the blue sky"'})
check(res["isError"], "act: a click on something that is not an element is refused (no picture here)")
fio.ok = False
res = call(server, "act", {"line": "press 4"})
check(res["isError"] and "the button is gone" in res["content"][0]["text"], "act: a failure is explained")

server, tools, fio = make()
call(server, "act", {"line": "press 4"})
fio.on_stop()
res = call(server, "act", {"line": "press 4"})
check(res["isError"] and "Esc twice" in res["content"][0]["text"] and len(fio.acted) == 1,
      "act: after Esc twice, no more actions from this server")

# point: Guide only
server, tools, fio = make(mode="drive")
res = call(server, "point", {"target": "Next"})
check(not res["isError"] and fio.acted and fio.acted[0][1] == "guide" and fio.began == ["guide"],
      "point: only marks it (Guide)")
res = call(server, "point", {"target": "Send"})
check(not res["isError"] and fio.acted[-1][1] == "guide", "point: Send is only shown, never pressed")

# set_mode
server, tools, fio = make(mode="background")
check(call(server, "set_mode", {"mode": "drive"})["isError"], "set_mode: never above Settings")
check(not call(server, "set_mode", {"mode": "guide"})["isError"] and tools.cap == "guide", "set_mode: lower is fine")
call(server, "act", {"line": "press 4"})
check(fio.acted[-1][1] == "guide", "set_mode: the next action is only shown")
check(call(server, "set_mode", {"mode": "fly"})["isError"], "set_mode: unknown mode")

# run_task, task_status
HANDED.clear()
server, tools, fio = make()
res = call(server, "run_task", {"goal": "  book a table\nfor two  "})
task = res["structuredContent"]["task"]
check(not res["isError"] and HANDED == ["book a table for two"] and task.startswith("task-"),
      "run_task: the goal, on one line, handed to ZETA's window")
check(call(server, "run_task", {"goal": "another"})["isError"] and len(HANDED) == 1, "run_task: one at a time")
NOW["t"] += P.TASK_EVERY + 1
check(not call(server, "run_task", {"goal": "another"})["isError"], "run_task: fine again later")
server_off, _t, _f = make(enabled=False)
check(call(server_off, "run_task", {"goal": "x"})["isError"], "run_task: refused while off")
NOW["t"] += P.TASK_EVERY + 1
tools.halted = True
check(call(server, "run_task", {"goal": "x"})["isError"] and len(HANDED) == 2,
      "run_task: refused after the user pressed Esc twice (SEC-1, AUD-1 L4)")
busy_server, busy_tools, _f = make()
busy_tools.busy = lambda: True
check(call(busy_server, "run_task", {"goal": "x"})["isError"] and len(HANDED) == 2,
      "run_task: refused while ZETA already uses the computer")
since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(1_800_000_000.0))
lines = [json.dumps({"t": "2020-01-01T00:00:00", "origin": "computer", "action": "computer_session", "ok": True,
                     "args": {"steps": 9}}),
         json.dumps({"t": since, "origin": "computer", "action": "computer_step", "args": {}}),
         json.dumps({"t": since, "origin": "computer", "action": "computer_step", "args": {}})]
check(P.task_status([], since) == {"status": "waiting", "steps": 0}, "task_status: waiting for the user")
check(P.task_status(lines, since) == {"status": "running", "steps": 2}, "task_status: running, older sessions ignored")
done = lines + [json.dumps({"t": since, "origin": "computer", "action": "computer_session", "ok": True,
                            "args": {"steps": 3}})]
check(P.task_status(done, since) == {"status": "done", "steps": 3}, "task_status: done")
ended = lines + [json.dumps({"t": since, "origin": "computer", "action": "computer_session", "ok": False,
                             "args": {"steps": 2}})]
check(P.task_status(ended, since)["status"] == "ended", "task_status: ended without the goal")
with open(os.path.join(TMP, "actions.log"), "w") as f:
    f.write("\n".join(done) + "\n")
res = call(server, "task_status", {"task": task})
check(res["structuredContent"] == {"status": "done", "steps": 3}, "task_status: read from actions.log")
check(call(server, "task_status", {"task": "../etc"})["isError"], "task_status: unknown id")

# decide: the session's yes-or-no model, per option
ASKED = []


def fake_decide(q):
    ASKED.append(q)
    return 'answer "Next"' in q or "Send button" in q


dserver = P.Server(P.Tools(io=FakeIO(), settings=lambda: SETTINGS, busy=lambda: False, decide=fake_decide))
dserver.tools.io.obs = FORM
res = call(dserver, "decide", {"question": "Is there a Send button?"})
check(res["structuredContent"] == {"answer": "yes"} and '"Send"' in ASKED[-1] and "yes or no" in ASKED[-1],
      "decide: yes/no about the window in front")
res = call(dserver, "decide", {"question": "Which button goes on?", "options": ["Back", "Next", "Send"]})
check(res["structuredContent"] == {"answer": "Next"} and len(ASKED) == 3, "decide: the first option it says yes to")
nod = P.Server(P.Tools(io=FakeIO(), settings=lambda: SETTINGS, busy=lambda: False, decide=lambda q: None))
nod.tools.io.obs = FORM
check(call(nod, "decide", {"question": "Is it on?"})["structuredContent"] == {"answer": "unsure"},
      "decide: no answer is unsure")
check(call(dserver, "decide", {"question": "x", "options": "yes"})["isError"], "decide: options must be a list")
LOCKED["on"] = True
check(call(dserver, "decide", {"question": "Is it on?"})["isError"], "decide: never about the lock screen")
LOCKED["on"] = False

# stop
HYPR.clear()
res = call(server, "stop")
check(not res["isError"] and HYPR == ["dispatch hl.dsp.event('zeta-drive esc')"] * 2, "stop: Esc twice")

# ================================================================ HTTP policy
GOOD = {"host": "127.0.0.1:%d" % P.PORT, "authorization": "Bearer " + TOKEN, "content-type": "application/json",
        "accept": "application/json, text/event-stream"}
PING = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}).encode()
srv, _t, _f = make()
st, hdrs, out = P.http_answer("POST", "/mcp", GOOD, PING, server=srv)
check(st == 200 and json.loads(out)["result"] == {} and ("Content-Type", "application/json") in hdrs, "HTTP: ping")
st, hdrs, out = P.http_answer("POST", "/mcp", dict(GOOD, authorization=""), PING, server=srv)
check(st == 401 and ("WWW-Authenticate", 'Bearer realm="zeta-mcp"') in hdrs, "HTTP: no token, 401")
st, _h, _o = P.http_answer("POST", "/mcp", dict(GOOD, authorization="Bearer wrong"), PING, server=srv)
check(st == 401, "HTTP: wrong token, 401")
st, _h, _o = P.http_answer("POST", "/mcp", dict(GOOD, authorization="Basic " + TOKEN), PING, server=srv)
check(st == 401, "HTTP: only a bearer token")
st, _h, _o = P.http_answer("POST", "/mcp", dict(GOOD, host="evil.example:%d" % P.PORT), PING, server=srv)
check(st == 403, "HTTP: another Host (DNS rebinding), 403")
st, _h, _o = P.http_answer("POST", "/mcp", dict(GOOD, origin="https://evil.example"), PING, server=srv)
check(st == 403, "HTTP: a web page's Origin, 403")
st, _h, _o = P.http_answer("POST", "/mcp", dict(GOOD, origin="http://localhost:%d" % P.PORT,
                                               host="localhost:%d" % P.PORT), PING, server=srv)
check(st == 200, "HTTP: its own origin")
st, hdrs, _o = P.http_answer("GET", "/mcp", GOOD, b"", server=srv)
check(st == 405 and ("Allow", "POST") in hdrs, "HTTP: GET, 405")
check(P.http_answer("POST", "/other", GOOD, PING, server=srv)[0] == 404, "HTTP: another path, 404")
check(P.http_answer("POST", "/mcp", GOOD, b"{nope", server=srv)[0] == 400, "HTTP: not JSON, 400")
check(P.http_answer("POST", "/mcp", GOOD, b" " * (P.MAX_BODY + 1), server=srv)[0] == 413, "HTTP: too big, 413")
note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
st, _h, out = P.http_answer("POST", "/mcp", GOOD, note, server=srv)
check(st == 202 and out == b"", "HTTP: a notification, 202 without a body")

# a real exchange on a free port, then the idle exit
probe = socket.socket()
probe.bind(("127.0.0.1", 0))
port = probe.getsockname()[1]
probe.close()
thread = threading.Thread(target=P.serve_http, kwargs={"port": port, "server": srv, "idle": 1.0}, daemon=True)
thread.start()
time.sleep(0.3)
conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                              "clientInfo": {"name": "t", "version": "1"}}})
conn.request("POST", "/mcp", init, {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json",
                                     "Accept": "application/json, text/event-stream"})
resp = conn.getresponse()
answer = json.loads(resp.read())
check(resp.status == 200 and answer["result"]["protocolVersion"] == "2025-11-25", "HTTP: a real handshake")
conn.close()
conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
conn.request("POST", "/mcp", init, {"Content-Type": "application/json"})
check(conn.getresponse().status == 401, "HTTP: a real request without the token, 401")
conn.close()
thread.join(timeout=5)
check(not thread.is_alive(), "HTTP: the server exits after its idle time")

# ================================================================ stdio
srv, _t, _f = make()
lines_in = io.StringIO("\n".join([init, "", "{broken", json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                                  json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})]) + "\n")
out = io.StringIO()
P.serve_stdio(lines_in, out, srv, allowed=True)
got = [json.loads(x) for x in out.getvalue().splitlines()]
check(len(got) == 3 and got[0]["id"] == 1 and got[1]["error"]["code"] == -32700 and len(got[2]["result"]["tools"]) == 8,
      "stdio: answers, one line each; a parse error; no answer to a notification")
check(all("\n" not in x for x in out.getvalue().splitlines()), "stdio: no newline inside a message")
out = io.StringIO()
P.serve_stdio(io.StringIO(init + "\n"), out, srv)
err = json.loads(out.getvalue())
check(err["id"] == 1 and err["error"]["code"] == P.NOT_ALLOWED and "Settings" in err["error"]["message"],
      "stdio: without ZETA_MCP_TOKEN every request is refused with how to turn it on")
os.environ["ZETA_MCP_TOKEN"] = TOKEN
out = io.StringIO()
P.serve_stdio(io.StringIO(init + "\n"), out, srv)
check("result" in json.loads(out.getvalue()), "stdio: with the token in the environment, served")
P.turn_off()
out = io.StringIO()
P.serve_stdio(io.StringIO(init + "\n"), out, srv)
check("error" in json.loads(out.getvalue()), "stdio: once turned off, the old token no longer works")

# ================================================================ SEC-1 (AUD-1 M3, L1, L2, L3, L5)
TOKEN = P.turn_on()
os.environ["ZETA_MCP_TOKEN"] = TOKEN
srv, _t, _f = make()
LIST = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})


def lines_then_off():
    yield init + "\n"
    P.turn_off()                     # the user turns the switch off while the client is connected
    yield LIST + "\n"


out = io.StringIO()
P.serve_stdio(lines_then_off(), out, srv)
got = [json.loads(x) for x in out.getvalue().splitlines()]
check(len(got) == 2 and "result" in got[0] and got[1]["error"]["code"] == P.NOT_ALLOWED,
      "stdio: turning the switch off refuses the next message of a client already connected (M3)")
TOKEN = P.turn_on()
os.environ["ZETA_MCP_TOKEN"] = TOKEN

# deep JSON: a parse error, never a crash (L3)
deep = "[" * 200000 + "]" * 200000
for text, label in ((deep, "deeper than Python's recursion limit"),
                    ("[" * (P.MAX_DEPTH + 1) + "]" * (P.MAX_DEPTH + 1), "deeper than MAX_DEPTH")):
    try:
        P.parse_message(text)
        check(False, "parse_message refuses JSON %s" % label)
    except ValueError:
        check(True, "parse_message refuses JSON %s" % label)
flat = "[" * P.MAX_DEPTH + "]" * P.MAX_DEPTH
check(P.parse_message(flat) == json.loads(flat), "parse_message: MAX_DEPTH levels are fine")
out = io.StringIO()
P.serve_stdio(io.StringIO(deep + "\n" + LIST + "\n"), out, srv)
got = [json.loads(x) for x in out.getvalue().splitlines()]
check(len(got) == 2 and got[0]["error"]["code"] == -32700 and "result" in got[1],
      "stdio: a deeply nested message is a parse error and the server goes on")
GOOD = dict(GOOD, authorization="Bearer " + TOKEN)
check(P.http_answer("POST", "/mcp", GOOD, deep.encode(), server=srv)[0] == 400, "HTTP: deeply nested JSON, 400")
name_deep = json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": [[[["x"]]]], "arguments": {}}})
st, _h, out = P.http_answer("POST", "/mcp", GOOD, name_deep.encode(), server=srv)
check(st == 400 and json.loads(out)["error"]["code"] == P.INVALID_PARAMS,
      "HTTP: a list as the tool's name is an invalid-params error, not a crash")

# the headers decide before the body is read (L5)
check(P.http_refusal("POST", "/mcp", dict(GOOD, authorization="", **{"content-length": "999999999"}))[0] == 401,
      "HTTP: no token: refused on the headers, whatever the announced size")
check(P.http_refusal("POST", "/mcp", dict(GOOD, **{"content-length": "12abc"}))[0] == 400,
      "HTTP: a Content-Length that is not a number, 400 (no exception)")
check(P.http_refusal("POST", "/mcp", dict(GOOD, **{"content-length": str(P.MAX_BODY + 1)}))[0] == 413,
      "HTTP: announced too big, 413 before reading it")
check(P.http_refusal("POST", "/mcp", dict(GOOD, **{"content-length": "20"})) is None, "HTTP: a good request goes on")


def free_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def post(port, headers, body=PING, timeout=5):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.request("POST", "/mcp", body, headers)
    resp = conn.getresponse()
    status = resp.status
    resp.read()
    conn.close()
    return status


AUTH = {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}
saved_request = P.REQUEST_SECONDS
P.REQUEST_SECONDS = 1.0
port = free_port()
# idle well above the slowest step below (a loaded CI container is slow)
IDLE = 8.0
thread = threading.Thread(target=P.serve_http, kwargs={"port": port, "server": srv, "idle": IDLE}, daemon=True)
thread.start()
time.sleep(0.3)
slow = socket.create_connection(("127.0.0.1", port))
slow.sendall(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n" % port)
started = time.monotonic()
check(post(port, AUTH) == 200 and time.monotonic() - started < 1.0,
      "HTTP: a slow client does not block another one (L2)")
slow.settimeout(3)
try:
    closed = slow.recv(100) == b""
except socket.timeout:
    closed = False
check(closed and time.monotonic() - started < 2.5, "HTTP: a slow client is cut after REQUEST_SECONDS")
slow.close()
# the flood is held longer than the extra connection waits: a close seen on
# it can only be the refusal, not the REQUEST_SECONDS cut
P.REQUEST_SECONDS = 3.0
flood = [socket.create_connection(("127.0.0.1", port)) for _ in range(P.MAX_CONNECTIONS)]
for c in flood:
    c.sendall(b"POST /mcp HTTP/1.1\r\n")
time.sleep(0.3)
extra = socket.create_connection(("127.0.0.1", port))
extra.settimeout(2.0)
try:
    refused = extra.recv(10) == b""
except socket.timeout:
    refused = False
check(refused, "HTTP: more than MAX_CONNECTIONS at once: the next one is closed unanswered")
extra.close()
time.sleep(P.REQUEST_SECONDS + 0.3)
check(post(port, AUTH) == 200, "HTTP: served again once the slow ones are cut")
for c in flood:
    c.close()
huge = socket.create_connection(("127.0.0.1", port))
huge.sendall(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Length: 900000\r\n\r\n{" % port)
huge.settimeout(2)
first = huge.recv(100)
check(first.startswith(b"HTTP/1.0 401"), "HTTP: no token: 401 at once, the announced body never awaited")
huge.close()
started = time.monotonic()
while thread.is_alive() and time.monotonic() - started < IDLE + 4:
    try:
        post(port, {"Content-Type": "application/json"}, timeout=2)       # no token
    except OSError:
        pass
    time.sleep(0.3)
check(not thread.is_alive() and time.monotonic() - started < IDLE + 1.5,
      "HTTP: requests without the token do not keep the server running")
P.REQUEST_SECONDS = saved_request

# the port is shared with the other accounts (L1)
HEX = "%04X" % P.PORT
TABLE = ("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
         "   0: 0100007F:" + HEX + " 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1001        0 1 1\n"
         "   1: 0100007F:" + HEX + " 0100007F:9C40 01 00000000:00000000 00:00000000 00000000  1002        0 2 1\n"
         "   2: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 3 1\n")
TABLE6 = ("  sl  local_address                         remote_address                        st tx_queue rx_queue "
          "tr tm->when retrnsmt   uid  timeout inode\n"
          "   0: 00000000000000000000000000000000:" + HEX + " 00000000000000000000000000000000:0000 0A "
          "00000000:00000000 00:00000000 00000000  1003        0 4 1\n"
          "   1: 00000000000000000000000001000000:" + HEX + " 00000000000000000000000000000000:0000 0A "
          "00000000:00000000 "
          "00:00000000 00000000  1004        0 5 1\n")
check(P.listening_uids(TABLE, P.PORT) == {1001},
      "listener: who listens on 127.0.0.1:%d" % P.PORT)
check(P.listening_uids(TABLE6, P.PORT) == {1003}, "listener: [::] reaches 127.0.0.1 too, [::1] does not")
check(P.listening_uids("garbage\n1 2 3 0A x y z w\n", P.PORT) == set(), "listener: a strange table is ignored")
nets = os.path.join(TMP, "net")
os.makedirs(nets, exist_ok=True)
saved_tables = P.NET_TABLES
P.NET_TABLES = (os.path.join(nets, "tcp"), os.path.join(nets, "tcp6"))
check(P.listener() == "none", "listener: none when nobody listens (no table)")
for uid, want in ((os.getuid(), "ours"), (os.getuid() + 1, "other")):
    with open(P.NET_TABLES[0], "w") as f:
        f.write(TABLE.replace(" 1001 ", " %d " % uid))
    check(P.listener() == want, "listener: %s" % want)
ran.clear()
try:
    P.turn_off()
    P.turn_on()
    check(False, "on: refused while another account holds the port")
except OSError:
    check(not P.enabled() and not any("enable" in c for c in ran),
          "on: refused while another account holds the port (no token written, nothing enabled)")
P.NET_TABLES = saved_tables
status = subprocess.run([sys.executable, os.path.join(CHROOT, "usr", "local", "bin", "zeta-mcp"), "--status"],
                        capture_output=True, text=True,
                        env=dict(os.environ, PYTHONPATH=os.path.join(CHROOT, "usr", "lib", "zeta")))
check('"listener"' in status.stdout, "zeta-mcp --status says who listens")

# the socket systemd passes must be ours: 127.0.0.1:PORT, TCP
saved_env = {k: os.environ.get(k) for k in ("LISTEN_PID", "LISTEN_FDS")}
os.environ.pop("LISTEN_PID", None)
check(P.passed_socket(P.PORT) is None, "socket activation: none without LISTEN_PID")
try:
    os.fstat(3)
    saved_fd3 = os.dup(3)
except OSError:
    saved_fd3 = None
os.environ.update(LISTEN_PID=str(os.getpid()), LISTEN_FDS="1")
for addr, good in ((("127.0.0.1", 0), False), (("127.0.0.1", free_port()), True)):
    lsock = socket.socket()
    lsock.bind(addr)
    lsock.listen()
    want_port = lsock.getsockname()[1] if good else P.PORT
    if lsock.fileno() == 3:
        lsock.detach()
    else:
        os.dup2(lsock.fileno(), 3)
        lsock.close()
    try:
        got = P.passed_socket(want_port)
        check(good and got.getsockname()[1] == want_port, "socket activation: our 127.0.0.1 socket is used")
        got.close()
    except OSError:
        check(not good, "socket activation: a socket on another port is refused")
if saved_fd3 is not None:
    os.dup2(saved_fd3, 3)
    os.close(saved_fd3)
for k, v in saved_env.items():
    os.environ.pop(k, None) if v is None else os.environ.update({k: v})

# ================================================================ F2: AUD-4a fixes
# H1: Tab to a Send or Delete button, then space or Return: refused like press
FOCUS_SEND = window("Mail", [el(1, "push button", "Delete all"), el(2, "push button", "Reply"),
                             el(3, "push button", "Send", ["focused"])])
for line in ("key space", "key Return", "key shift+space"):
    fio = FakeIO()
    fio.obs = FOCUS_SEND
    server, tools, fio = make(fio)
    res = call(server, "act", {"line": line})
    check(res["isError"] and "run_task" in res["content"][0]["text"] and not fio.acted,
          "H1 act: %s on a focused Send button is refused" % line)
# G3 (AUD-5 L7): shift+Return in a message box is a new line; on the Send button it is refused
CHAT = window("Mail", [el(1, "push button", "Send"), el(2, "entry", "Message", ["focused", "editable"])])
for obs, refused, what in ((CHAT, False, "in the message box goes"), (FOCUS_SEND, True, "on a focused Send button is refused")):
    fio = FakeIO()
    fio.obs = obs
    server, tools, fio = make(fio)
    res = call(server, "act", {"line": "key shift+Return"})
    check(bool(res["isError"]) == refused and bool(fio.acted) != refused, "L7 act: shift+Return %s" % what)
# H2: a partial name never reaches the hands; a whole one is pinned by number
server, tools, fio = make()
for line in ('press "Del"', 'press "Sen"'):
    res = call(server, "act", {"line": line})
    check(res["isError"] and not fio.acted, "H2 act: %s (a prefix only) is refused" % line)
res = call(server, "act", {"line": 'press 3 "Next"'})
check(not res["isError"] and fio.acted[-1][0] == {"verb": "press", "n": 4},
      "H2 act: press N \"name\": the hands get the element the gate judged")
# M2: point and the ink marks find their element
server, tools, fio = make(mode="drive", drive_explained=True)
res = call(server, "point", {"target": "Next"})
mark = fio.acted[-1][0] if fio.acted else {}
check(not res["isError"] and mark.get("verb") == "point" and mark.get("box") == [40, 10, 8, 8],
      "M2 point: the element's box reaches the hands: %s" % (mark,))
res = call(server, "point", {"target": "the blue sky"})
check(res["isError"] and "no element" in res["content"][0]["text"], "M2 point: no such element, said")
for line in ('circle "Next"', 'highlight "Next"', 'arrow "Next" "Send"'):
    res = call(server, "act", {"line": line})
    check(not res["isError"] and "x" in fio.acted[-1][0], "M2 act: %s is located" % line)
# M3: no tool error ends the server
class BrokenIO(FakeIO):
    def observe(self, window=None, want_image=False, whole_screen=False):
        raise RuntimeError("capture failed")


bserver = P.Server(P.Tools(io=BrokenIO(), settings=lambda: SETTINGS, busy=lambda: False))
journal, sys.stderr = sys.stderr, io.StringIO()
try:
    status, body = legacy(bserver, "tools/call", {"name": "observe", "arguments": {}})
    logged = sys.stderr.getvalue()
finally:
    sys.stderr = journal
check(body["error"]["code"] == -32603 and body["id"] == 1, "M3: an unexpected failure is a JSON-RPC error")
check("Traceback" in logged and "capture failed" in logged and "capture failed" not in json.dumps(body),
      "G3: the failure's traceback goes to the journal (stderr), never to the client")
out = io.StringIO()
P.serve_stdio(io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", "id": k, "method": m, "params": p})
                                    for k, m, p in ((1, "tools/call", {"name": "observe", "arguments": {}}),
                                                    (2, "ping", {}))) + "\n"), out, bserver, allowed=True)
got = [json.loads(x) for x in out.getvalue().splitlines()]
check(len(got) == 2 and got[0]["error"]["code"] == -32603 and got[1] == {"jsonrpc": "2.0", "id": 2, "result": {}},
      "M3 stdio: the server answers the next request after a failed tool")


class OSErrorIO(FakeIO):
    def observe(self, window=None, want_image=False, whole_screen=False):
        raise OSError(5, "Input/output error")


res = P.Tools(io=OSErrorIO(), settings=lambda: SETTINGS, busy=lambda: False).call("observe", {})
check(res["isError"] and "Input/output" in res["content"][0]["text"], "M3: a desktop failure is a tool error")
from intelligence.providers.base import ProviderError  # noqa: E402


def model_down(q):
    raise ProviderError("Ollama is not running")


down = P.Server(P.Tools(io=FakeIO(), settings=lambda: SETTINGS, busy=lambda: False, decide=model_down))
down.tools.io.obs = FORM
res = call(down, "decide", {"question": "Is it on?"})
check(res["isError"] and "not answering" in res["content"][0]["text"], "M3 decide: the model down is a clear refusal")

print()
if FAILS:
    print("%d FAILED" % len(FAILS))
    sys.exit(1)
print("ALL OK")

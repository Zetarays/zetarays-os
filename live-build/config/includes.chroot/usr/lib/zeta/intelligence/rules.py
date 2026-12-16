# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: rules said by voice, run by events (5.1).

  "when I connect the headphones, set the volume to 30%"
  "when I open Firefox, turn on Do Not Disturb"
  "when the battery drops below 20%, turn on power saving"
  "every evening at 11 pm turn on Do Not Disturb"
  "what rules do you have?", "remove the headphones rule"
  (the Italian and English words: i18n-data/rules.json)

A rule is one trigger and one or more actions. The actions are capabilities
of the closed catalog (agent/capabilities.py) from the short ALLOWED list
below, or a notification ("_notify": "let me know"). Never a
confirm-level action, never a command line, never a file operation.

The rules are a readable file, ~/.local/share/zeta/rules.json (0600).
Nothing waits or polls for them. Each trigger has its own event source:

  window    the resident `zeta-workspaces listen` (Hyprland's openwindow
            event) runs `zeta-rule event window CLASS` for a class some rule
            names (SessionHook below; it re-reads the file only when it
            changed)
  device    headphones: the udev rule 80-zeta-events.rules (a USB sound
            card or a Bluetooth headset appearing or going away) writes
            /run/zeta-events/audio; the user path unit zeta-audio-event.path
            starts zeta-event@audio.service
  power     the charger and the battery level: the same udev rule on every
            power_supply change writes /run/zeta-events/power
            (zeta-power-event.path, zeta-event@power.service)
  time      a user timer per rule, ~/.config/systemd/user/zeta-rule-ID.timer,
            started by systemd at the time (zeta-rule@ID.service)

usr/libexec/zeta-rule runs the rules of one event and exits. Every run goes
through agent.execute(origin="rule"): the journal gets the action with its
Undo, and a short notification says what was done.

Safety: events are debounced (COOLDOWN per trigger kind, DAILY_MAX runs per
rule), a window rule never opens or closes the app that triggers it, and
for CHAIN_GUARD seconds after a rule ran no window event runs a rule (a
rule that opens an app cannot start another rule, or itself). Nothing runs
in guest mode.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import uuid

from i18n import ntr, tr
from i18n_data import load

HOME = os.path.expanduser("~")
PATH = os.path.join(HOME, ".local", "share", "zeta", "rules.json")
UNIT_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"),
                        "systemd", "user")
EVENTS = "/run/zeta-events"
POWER_SUPPLY = "/sys/class/power_supply"
HELPER = "/usr/libexec/zeta-rule"

MAX_RULES = 30
MAX_ACTIONS = 4
COOLDOWN = {"window": 120, "device": 20, "charger": 20, "battery": 0, "time": 50}
DAILY_MAX = 40
CHAIN_GUARD = 15                 # seconds after a rule ran: no window event runs a rule
STALE = 60                       # seconds: an event file older than this is not news

# The catalog actions a rule may run: they change a setting or open
# something, and Undo puts them back. A capability of these modules may
# also be used when its risk is read or normal (settings by voice, media).
ALLOWED = {
    "set_volume", "set_brightness", "do_not_disturb", "set_power_mode", "night_light",
    "set_theme", "wifi_on", "wifi_off", "bluetooth_on", "bluetooth_off", "bluetooth_connect",
    "bluetooth_disconnect", "media_control", "open_application", "close_application",
    "focus_application", "minimize_window", "maximize_window", "fullscreen_window",
    "go_to_workspace", "activate_scene", "lock_screen", "screen_off", "captions_on",
    "captions_off", "game_mode_on", "game_mode_off", "osk_show", "osk_hide", "open_url",
    "open_folder", "open_settings", "snap_window", "set_wallpaper", "notification_sound",
    "current_time", "weather", "news", "system_status", "check_mail", "list_reminders",
    "network_status",
}
ALLOWED_MODULES = {"cap_settings", "cap_media", "cap_snap", "cap_captions"}
NEVER = {"set_language", "set_keyboard_layout", "set_user_name", "guest_mode", "run_command",
         "terminal_command", "update_system", "add_rule", "remove_rule", "restore_rule",
         "list_rules", "accept_routine", "stop_routines", "undo_last", "undo_step"}
# the actions that open or close an app: never on a window rule of that same app
APP_ACTIONS = {"open_application", "close_application", "focus_application",
               "restart_application", "minimize_window", "maximize_window", "fullscreen_window"}
NOTIFY = "_notify"

_W = load("rules")


def _rx(p):
    return re.compile(p)


_LEAD = _rx(_W["lead"])
_THEN = _W["then"]
_TRIGGERS = {k: [_rx(p) for p in v] for k, v in _W["triggers"].items()}
_NOTIFY = _rx(_W["notify"])
_LIST = _rx(_W["list"])
_REMOVE = _rx(_W["remove"])
_REMOVE_ALL = _rx(_W["remove_all"])
_WHICH_LEAD = _rx(_W["which_lead"])


# ---------------------------------------------------------------- text
def norm(text: str) -> str:
    """Lowercase, no accents, typographic apostrophes as ', single spaces,
    no final punctuation."""
    t = unicodedata.normalize("NFD", (text or "").replace("’", "'"))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").lower()
    return " ".join(t.split()).strip(" .!?;")


# ---------------------------------------------------------------- the file
def load_rules(path: str | None = None) -> list[dict]:
    try:
        with open(path or PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    rules = data.get("rules") if isinstance(data, dict) else None
    return [r for r in rules or [] if isinstance(r, dict) and isinstance(r.get("id"), str)
            and isinstance(r.get("trigger"), dict) and isinstance(r.get("actions"), list)]


def save_rules(rules: list[dict], path: str | None = None) -> bool:
    path = path or PATH
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        from system import atomic_file
        with atomic_file(path, 0o600) as f:
            json.dump({"version": 1, "rules": rules}, f, ensure_ascii=False, indent=1)
            f.write("\n")
        return True
    except OSError:
        return False


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def valid_id(rule_id) -> bool:
    return isinstance(rule_id, str) and bool(re.fullmatch(r"[0-9a-f]{8}", rule_id))


# ---------------------------------------------------------------- checking actions
def allowed(name: str, registry=None) -> bool:
    """Whether a rule may run this capability (it must also still exist,
    with risk read or normal)."""
    if name == NOTIFY:
        return True
    if name in NEVER:
        return False
    if registry is None:
        from .agent import capabilities as C
        registry = C.REGISTRY
    cap = registry.get(name)
    if cap is None or cap.risk not in ("read", "normal"):
        return False
    if name in ALLOWED:
        return True
    module = getattr(cap.execute, "__module__", "") or ""
    return module.rsplit(".", 1)[-1] in ALLOWED_MODULES


def _actions_of(text: str, understand, registry=None):
    """(actions, problem) for the action part of a rule: the capabilities
    understood, each one allowed, or a notification."""
    text = text.strip(" ,.;:")
    if not text:
        return None, "no_action"
    found = None
    try:
        found = understand(text) if understand else None
    except Exception:  # noqa: BLE001 - an action that breaks the rules is just not understood
        found = None
    if found and len(found) <= MAX_ACTIONS and all(allowed(n, registry) for n, _a in found):
        said = list(getattr(found, "said", []) or [])
        out = []
        for i, (n, a) in enumerate(found):
            out.append({"capability": n, "arguments": dict(a or {}),
                        "said": said[i] if i < len(said) and said[i] else text})
        return out, ""
    m = _NOTIFY.fullmatch(text)
    if m:
        what = (m.group("text") or "").strip(" ,.;:")
        return [{"capability": NOTIFY, "arguments": {"text": what[:200]}, "said": text}], ""
    if found:
        return None, "not_allowed"
    return None, "no_action"


# ---------------------------------------------------------------- parsing
def _trigger_of(kind: str, m) -> dict:
    if kind == "headphones_on":
        return {"type": "device", "what": "headphones", "state": "on"}
    if kind == "headphones_off":
        return {"type": "device", "what": "headphones", "state": "off"}
    if kind == "charger_on":
        return {"type": "power", "what": "charger", "state": "on"}
    if kind == "charger_off":
        return {"type": "power", "what": "charger", "state": "off"}
    if kind == "battery_below":
        n = m.groupdict().get("n")
        value = int(n) if n else int(_W["battery_default"])
        return {"type": "power", "what": "battery", "below": max(1, min(95, value))}
    raise ValueError(kind)


def _window_trigger(app_text: str, find_app):
    """The window trigger for an app name, or None when no app is called so."""
    name = app_text.strip(" ,.;:'\"«»“”")
    if not name or find_app is None:
        return None
    try:
        app = find_app(name)
    except Exception:  # noqa: BLE001
        app = None
    if app is None:
        return None
    classes = sorted({c for c in (getattr(app, "classes", None) or ()) if c} | {norm(app.id)})
    return {"type": "window", "app": getattr(app, "name", name) or name, "app_id": app.id,
            "classes": classes[:12]}


def _with_action(rest: str, understand, find_app, registry):
    """LEAD already removed: TRIGGER [,] ACTION -> (trigger, actions, problem).
    A problem is given only when a device, charger or battery trigger was
    recognized and its action was not: a lead word alone ("when is my
    birthday?") is not a rule, and neither is «when I open Firefox, it
    crashes» (the window trigger claims nothing it cannot run)."""
    problem = ""
    for kind, patterns in _TRIGGERS.items():
        if kind == "window":
            continue
        for p in patterns:
            m = re.match("(?:%s)%s(?P<action>.+)$" % (p.pattern, _THEN), rest)
            if m:
                actions, why = _actions_of(m.group("action"), understand, registry)
                if actions:
                    return _trigger_of(kind, m), actions, ""
                problem = problem or why
    # "open libreoffice writer turn on do not disturb": the shortest app name
    # whose rest is an action
    for p in _TRIGGERS["window"]:
        m = p.fullmatch(rest)
        if not m:
            continue
        words = m.group("app").split(" ")
        for cut in range(1, len(words)):
            app_part, action = " ".join(words[:cut]).rstrip(","), " ".join(words[cut:])
            trig = _window_trigger(app_part, find_app)
            if trig is None:
                continue
            actions, why = _actions_of(action, understand, registry)
            if actions:
                return trig, actions, ""
            if why == "not_allowed":
                problem = problem or why
    return None, None, problem


def _trigger_alone(text: str, find_app):
    """A whole TRIGGER (the action came first)."""
    for kind, patterns in _TRIGGERS.items():
        for p in patterns:
            m = p.fullmatch(text)
            if not m:
                continue
            if kind == "window":
                trig = _window_trigger(m.group("app"), find_app)
                if trig:
                    return trig
                continue
            return _trigger_of(kind, m)
    return None


def looks_like_rule(text: str) -> bool:
    """Cheap first look: the sentence starts with a lead word or names one."""
    t = norm(text)
    return bool(re.match(r"%s\b" % _LEAD.pattern, t) or re.search(r"\s%s\s" % _LEAD.pattern, t))


def parse(text: str, understand=None, find_app=None, registry=None, now=None, timeparse=None) -> dict:
    """{"rule": {...}} or {"problem": code} or {} (not a rule at all).

    understand(text) -> [(capability, arguments)] (agent understanding);
    find_app(name) -> App or None; timeparse: the module, for time rules.
    Problems (a trigger was recognized, the rest was not usable):
    no_action, not_allowed, loop. A question is never a rule."""
    t = norm(text)
    if not t or (text or "").rstrip().endswith("?"):
        return {}
    found, problem = None, ""
    lead = re.match(r"%s\s+(?P<rest>.+)$" % _LEAD.pattern, t)
    if lead:
        trig, actions, problem = _with_action(lead.group("rest"), understand, find_app, registry)
        if trig:
            found = (trig, actions)
    if found is None:
        for m in re.finditer(r"(?:,\s*|\s+)%s\s+" % _LEAD.pattern, t):
            action, trigger_text = t[:m.start()].strip(" ,"), t[m.end():]
            trig = _trigger_alone(trigger_text, find_app)
            if trig is None:
                continue
            actions, why = _actions_of(action, understand, registry)
            if actions:
                found = (trig, actions)
                break
            if why == "not_allowed" or trig["type"] != "window":
                problem = problem or why
    if found is None and not lead and timeparse is not None:
        found = _time_rule(text, understand, registry, now, timeparse)
    if found is None:
        return {"problem": problem} if problem else {}
    trig, actions = found
    if trig["type"] == "window":
        names = {norm(trig.get("app", "")), norm(trig.get("app_id", ""))}
        for a in actions:
            target = norm(str((a.get("arguments") or {}).get("app") or ""))
            if a["capability"] in APP_ACTIONS and target and find_app is not None:
                other = find_app(target)
                if other is not None and (other.id == trig.get("app_id") or norm(other.name) in names):
                    return {"problem": "loop"}
    return {"rule": {"id": new_id(), "trigger": trig, "actions": actions,
                     "said": " ".join((text or "").split())[:240], "created": int(time.time())}}


REMINDER_ACTIONS = {"add_reminder", "add_alarm", "add_timer", "add_note", "snooze_reminder"}


def _time_rule(text, understand, registry, now, timeparse):
    """"every evening at 11 pm turn on do not disturb": a repeat, a clock time and
    an allowed action. Anything else is left to the other rules: a repeat
    whose action is a reminder stays a reminder (cap_reminders), an action
    a rule cannot run keeps its usual meaning."""
    from datetime import datetime
    now = now or datetime.now()
    try:
        res = timeparse.parse(text, now)
    except Exception:  # noqa: BLE001 - a sentence the parser cannot read is not a time rule
        return None
    if not res.repeat or res.repeat.split(":")[0] not in ("daily", "weekdays", "weekly", "monthly") \
            or res.when is None or not res.timed or not (res.rest or "").strip():
        return None
    try:
        found = understand(res.rest) if understand else None
    except Exception:  # noqa: BLE001
        found = None
    if not found or any(n in REMINDER_ACTIONS for n, _a in found):
        return None
    actions, _why = _actions_of(res.rest, understand, registry)
    if not actions or actions[0]["capability"] == NOTIFY:
        return None
    trig = {"type": "time", "repeat": res.repeat, "hour": res.when.hour, "minute": res.when.minute}
    return trig, actions


def problem_text(code: str) -> str:
    return {
        "no_action": tr("I understood when, but not what to do. Say for example “when I connect the "
                        "headphones, set the volume to 30%”."),
        "not_allowed": tr("I can't use that action in a rule: rules only change settings, open or close "
                          "apps, play or pause, or tell you something. Nothing that deletes, installs, "
                          "sends or runs commands."),
        "loop": tr("That rule would trigger itself: an app can't be opened or closed by its own rule."),
        "no_trigger": tr("I can watch for: headphones connected or disconnected, the charger plugged in "
                         "or out, the battery dropping below a level, an app opening, or a time of day."),
        "full": tr("You have too many rules: remove one first."),
        "same": tr("I already have that rule."),
    }.get(code, tr("I didn't understand the rule."))


# ---------------------------------------------------------------- describing
def describe_trigger(trig: dict) -> str:
    kind = trig.get("type")
    if kind == "device":
        return tr("when headphones are connected") if trig.get("state") == "on" else \
            tr("when headphones are disconnected")
    if kind == "power" and trig.get("what") == "charger":
        return tr("when the charger is plugged in") if trig.get("state") == "on" else \
            tr("when the charger is unplugged")
    if kind == "power":
        return tr("when the battery drops below {n}%").format(n=trig.get("below"))
    if kind == "window":
        return tr("when {app} opens").format(app=trig.get("app") or trig.get("app_id"))
    if kind == "time":
        from . import timeparse
        return tr("{repeat} at {time}").format(repeat=timeparse.describe_repeat(trig.get("repeat", "")),
                                               time="%02d:%02d" % (trig.get("hour", 0), trig.get("minute", 0)))
    return "?"


def describe_actions(rule: dict) -> str:
    out = []
    for a in rule.get("actions") or []:
        if a.get("capability") == NOTIFY:
            what = (a.get("arguments") or {}).get("text") or ""
            out.append(tr("tell you “{text}”").format(text=what) if what else tr("tell you"))
        else:
            out.append(a.get("said") or a.get("capability"))
    return ", ".join(out)


def describe(rule: dict) -> str:
    head = describe_trigger(rule.get("trigger") or {})
    return "%s: %s" % (head[:1].upper() + head[1:], describe_actions(rule))


def describe_all(rules: list[dict]) -> str:
    if not rules:
        return tr("You have no rules. Say for example “when I connect the headphones, set the volume "
                  "to 30%” or “when I open Firefox, turn on Do Not Disturb”.")
    lines = [ntr("I have {n} rule:", "I have {n} rules:", len(rules)).format(n=len(rules))]
    lines += ["%d. %s" % (i + 1, describe(r)) for i, r in enumerate(rules)]
    lines.append(tr("To remove one, say “remove rule 2” or “remove the headphones rule”."))
    return "\n".join(lines)


def same(a: dict, b: dict) -> bool:
    def key(r):
        t = dict(r.get("trigger") or {})
        t.pop("classes", None)
        return (json.dumps(t, sort_keys=True),
                [(x.get("capability"), json.dumps(x.get("arguments"), sort_keys=True))
                 for x in r.get("actions") or []])
    return key(a) == key(b)


# ---------------------------------------------------------------- removing
def wants_list(text: str) -> bool:
    return bool(_LIST.fullmatch(norm(text)))


def removal(text: str):
    """"remove the headphones rule" -> "headphones"; "*" for all; None."""
    t = norm(text)
    if _REMOVE_ALL.fullmatch(t):
        return "*"
    m = _REMOVE.fullmatch(t)
    if not m:
        return None
    which = m.group("which") or m.group("which2") or m.group("which3") or ""
    return which.strip()


def _keywords(rule: dict) -> set:
    trig = rule.get("trigger") or {}
    kw = _W["keywords"]
    words = set()
    kind = trig.get("type")
    if kind == "device":
        words |= set(kw["headphones"])
    elif kind == "power" and trig.get("what") == "charger":
        words |= set(kw["charger"])
    elif kind == "power":
        words |= set(kw["battery"]) | {str(trig.get("below"))}
    elif kind == "window":
        words |= set(kw["window"]) | set(norm(trig.get("app", "")).split()) | {norm(trig.get("app_id", ""))}
    elif kind == "time":
        words |= set(kw["time"]) | {str(trig.get("hour")), "%d:%02d" % (trig.get("hour", 0), trig.get("minute", 0))}
    for a in rule.get("actions") or []:
        words |= set(norm(a.get("said") or "").split())
    return words - set(_W["stop_words"])


def pick(rules: list[dict], which: str):
    """(the rules meant, ambiguous): "*" is all; a number or an ordinal is
    the position in the list; otherwise the rule whose words match best."""
    if which == "*":
        return list(rules), False
    t = _WHICH_LEAD.sub("", norm(which)).strip()
    if t.isdigit():
        n = int(t)
        return ([rules[n - 1]] if 1 <= n <= len(rules) else []), False
    if t in _W["ordinals"]:
        n = _W["ordinals"][t]
        if n == -1 and rules:
            return [rules[-1]], False
        return ([rules[n - 1]] if 1 <= n <= len(rules) else []), False
    tokens = set(t.split()) - set(_W["stop_words"])
    if not tokens:
        return [], False
    scored = [(len(tokens & _keywords(r)), i) for i, r in enumerate(rules)]
    best = max((s for s, _i in scored), default=0)
    if best == 0:
        return [], False
    chosen = [rules[i] for s, i in scored if s == best]
    return chosen, len(chosen) > 1


# ---------------------------------------------------------------- timers
def on_calendar(trig: dict) -> str | None:
    """The systemd OnCalendar= of a time trigger (local time)."""
    try:
        h, mi = int(trig.get("hour")), int(trig.get("minute"))
    except (TypeError, ValueError):
        return None
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    kind, _sep, arg = str(trig.get("repeat") or "").partition(":")
    hm = "%02d:%02d:00" % (h, mi)
    if kind == "daily":
        return "*-*-* " + hm
    if kind == "weekdays":
        return "Mon..Fri *-*-* " + hm
    if kind == "weekly" and arg.isdigit() and 0 <= int(arg) <= 6:
        return "%s *-*-* %s" % (("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[int(arg)], hm)
    if kind == "monthly" and arg.isdigit() and 1 <= int(arg) <= 31:
        return "*-*-%02d %s" % (int(arg), hm)
    return None


def timer_name(rule_id: str) -> str:
    return "zeta-rule-%s.timer" % rule_id


def timer_text(rule: dict) -> str | None:
    cal = on_calendar(rule.get("trigger") or {})
    if cal is None or not valid_id(rule.get("id")):
        return None
    return ("# ZETA RAYS: written by ZETA for the rule %(id)s (~/.local/share/zeta/rules.json).\n"
            "# «what rules do you have?» lists it; «remove rule N» removes it and this file.\n"
            "[Unit]\nDescription=ZETA rule %(id)s\n\n"
            "[Timer]\nOnCalendar=%(cal)s\nAccuracySec=1s\nPersistent=false\nUnit=zeta-rule@%(id)s.service\n\n"
            "[Install]\nWantedBy=timers.target\n") % {"id": rule["id"], "cal": cal}


def _run(cmd, timeout=15):
    from .agent import state as S
    return S.run(cmd, timeout=timeout)


def install_timer(rule: dict, run=None) -> bool:
    text = timer_text(rule)
    if text is None:
        return False
    run = run or _run
    path = os.path.join(UNIT_DIR, timer_name(rule["id"]))
    try:
        os.makedirs(UNIT_DIR, exist_ok=True)
        from system import atomic_file
        with atomic_file(path, 0o644) as f:
            f.write(text)
    except OSError:
        return False
    run(["systemctl", "--user", "daemon-reload"])
    rc, _o, _e = run(["systemctl", "--user", "enable", "--now", timer_name(rule["id"])])
    return rc == 0


def remove_timer(rule_id: str, run=None) -> None:
    if not valid_id(rule_id):
        return
    run = run or _run
    run(["systemctl", "--user", "disable", "--now", timer_name(rule_id)])
    try:
        os.unlink(os.path.join(UNIT_DIR, timer_name(rule_id)))
    except OSError:
        pass
    run(["systemctl", "--user", "daemon-reload"])


# ---------------------------------------------------------------- events
def _runtime() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()


def state_path() -> str:
    return os.path.join(_runtime(), "zeta", "rules-state.json")


def load_state(path: str | None = None) -> dict:
    try:
        with open(path or state_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict, path: str | None = None) -> None:
    path = path or state_path()
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        from system import atomic_file
        with atomic_file(path, 0o600) as f:
            json.dump(state, f)
    except OSError:
        pass


def cooldown_kind(rule: dict) -> str:
    trig = rule.get("trigger") or {}
    if trig.get("type") == "power":
        return "charger" if trig.get("what") == "charger" else "battery"
    return trig.get("type") or "window"


def may_run(rule: dict, state: dict, now: float, event: str = "") -> str:
    """"" when the rule may run now, else why not (cooldown, daily, chain)."""
    runs = state.get("runs", {}).get(rule["id"], [])
    runs = [t for t in runs if isinstance(t, (int, float))]
    if runs and now - max(runs) < COOLDOWN.get(cooldown_kind(rule), 30):
        return "cooldown"
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if sum(1 for t in runs if time.strftime("%Y-%m-%d", time.localtime(t)) == day) >= DAILY_MAX:
        return "daily"
    if event == "window" and now - float(state.get("last_run", 0) or 0) < CHAIN_GUARD:
        return "chain"
    return ""


def note_run(rule: dict, state: dict, now: float) -> None:
    runs = state.setdefault("runs", {})
    day_ago = now - 86400
    runs[rule["id"]] = [t for t in runs.get(rule["id"], []) if isinstance(t, (int, float)) and t > day_ago] + [now]
    state["last_run"] = now


def window_rules(rules: list[dict], window_class: str) -> list[dict]:
    c = norm(window_class)
    tail = c.rsplit(".", 1)[-1]
    out = []
    for r in rules:
        trig = r.get("trigger") or {}
        if trig.get("type") != "window" or not c:
            continue
        classes = {norm(x) for x in trig.get("classes") or []}
        if c in classes or tail in classes:
            out.append(r)
    return out


def device_rules(rules: list[dict], state_on: bool) -> list[dict]:
    want = "on" if state_on else "off"
    return [r for r in rules if (r.get("trigger") or {}).get("type") == "device"
            and r["trigger"].get("state") == want]


def read_event(kind: str, base: str = EVENTS) -> tuple[float, str]:
    """(time, what) of /run/zeta-events/KIND ("1765720000 audio-added")."""
    try:
        with open(os.path.join(base, kind), encoding="ascii", errors="replace") as f:
            parts = f.read(64).split()
        return float(parts[0]), parts[1] if len(parts) > 1 else ""
    except (OSError, ValueError, IndexError):
        return 0.0, ""


def power_now(base: str = POWER_SUPPLY) -> dict:
    """{"ac": bool|None, "capacity": int|None, "discharging": bool} from sysfs
    (the system batteries only: a mouse's battery has scope Device)."""
    out = {"ac": None, "capacity": None, "discharging": False}
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out

    def read(name, attr):
        try:
            with open(os.path.join(base, name, attr), encoding="ascii", errors="replace") as f:
                return f.read(64).strip()
        except OSError:
            return ""
    caps = []
    for n in names:
        kind = read(n, "type")
        if kind == "Mains":
            online = read(n, "online") == "1"
            out["ac"] = bool(out["ac"]) or online
        elif kind == "Battery" and read(n, "scope") != "Device":
            c = read(n, "capacity")
            if c.isdigit():
                caps.append(int(c))
            if read(n, "status") == "Discharging":
                out["discharging"] = True
    if caps:
        out["capacity"] = round(sum(caps) / len(caps))
    if out["ac"] is None and caps:
        out["ac"] = not out["discharging"]
    return out


def power_rules(rules: list[dict], now_power: dict, state: dict) -> list[dict]:
    """The power rules this change triggers; updates state["power"].

    The charger: when "ac" changes. The battery: when, on battery, the level
    is at or below the rule's value and the rule is armed; a rule is armed
    again on the charger or above its value, so it runs once per discharge
    (logging in at 15% does not run a "below 20%" rule)."""
    prev = state.get("power") if isinstance(state.get("power"), dict) else {}
    armed = dict(prev.get("armed") or {})
    ac, cap = now_power.get("ac"), now_power.get("capacity")
    fire = []
    for r in rules:
        trig = r.get("trigger") or {}
        if trig.get("type") != "power":
            continue
        if trig.get("what") == "charger":
            if prev.get("ac") is not None and ac is not None and ac != prev.get("ac") \
                    and (trig.get("state") == "on") == bool(ac):
                fire.append(r)
            continue
        below = int(trig.get("below") or 0)
        rid = r["id"]
        if rid not in armed:
            armed[rid] = cap is None or cap > below or bool(ac)
        if cap is None:
            continue
        if ac or cap > below:
            armed[rid] = True
        elif armed.get(rid) and now_power.get("discharging"):
            fire.append(r)
            armed[rid] = False
    state["power"] = {"ac": ac, "capacity": cap, "armed": {k: v for k, v in armed.items()
                                                          if any(x["id"] == k for x in rules)}}
    return fire


def wanted(kind: str, rules: list[dict]) -> bool:
    """Whether any rule listens to this event (power, audio, window)."""
    t = {"power": "power", "audio": "device", "window": "window"}.get(kind)
    return any((r.get("trigger") or {}).get("type") == t for r in rules)


# ---------------------------------------------------------------- running
def guest_active() -> bool:
    try:
        from . import guest
        return guest.active()
    except Exception:  # noqa: BLE001
        return False


def notify(title: str, body: str, run=None) -> None:
    import html
    cmd = ["notify-send", "-a", "ZETA", "-i", "zeta-ai", "-u", "low", "-t", "8000", title,
           html.escape(body, quote=False)]
    try:
        (run or _run)(cmd, timeout=5)
    except Exception:  # noqa: BLE001 - a notification never stops a rule
        pass


def run_rule(rule: dict, execute=None, notify_fn=None, registry=None) -> list:
    """Runs the actions of one rule; [(ok, message)]. Each action is one
    agent.execute call (origin "rule"): actions.log, the journal and Undo."""
    if execute is None:
        from .agent import agent
        execute = agent.execute
    results, undoable = [], False
    for a in rule.get("actions") or []:
        name, args = a.get("capability"), dict(a.get("arguments") or {})
        if name == NOTIFY:
            results.append((True, args.get("text") or rule.get("said") or ""))
            continue
        if not allowed(name, registry):           # the catalog changed since the rule was made
            results.append((False, tr("skipped “{action}”: not allowed in a rule").format(action=name)))
            continue
        es = execute(name, args, None, origin="rule")
        undoable = undoable or bool(es.ok and isinstance(getattr(es, "data", None), dict)
                                    and es.data.get("undo"))
        first = (es.message or "").strip().splitlines()
        results.append((bool(es.ok), first[0] if first else name))
    if notify_fn is not False:
        body = "\n".join(m for _ok, m in results if m)
        if undoable:
            body += "\n" + tr("Say “undo” to go back.")
        head = describe_trigger(rule.get("trigger") or {})
        (notify_fn or notify)(tr("ZETA rule: {when}").format(when=head), body)
    return results


# ---------------------------------------------------------------- the bar's listener
class SessionHook:
    """Inside the resident `zeta-workspaces listen` (one object, no thread
    of its own): on each openwindow event, a window class that some rule
    names runs `zeta-rule event window CLASS` (a short process, reaped by a
    thread), and the first opening of each app of the day is noted for the
    routines (intelligence/routines.py). rules.json is read again only when
    its modification time changed. At the start it asks systemd for the one
    login moment, 90 s later (`zeta-nudge login`: routines, birthdays, the
    break reminder), as a transient timer: nothing of it stays."""

    def __init__(self, spawn=None, start_login=True):
        self._mtime = None
        self._classes = set()
        self._spawn = spawn or _spawn
        try:
            from . import routines
            self._opens = routines.OpenLog()
        except Exception:  # noqa: BLE001 - routines are optional
            self._opens = None
        if start_login:
            self._spawn(["systemd-run", "--user", "--quiet", "--collect", "--unit=zeta-login-moment",
                         "--on-active=90", "/usr/libexec/zeta-nudge", "login"])

    def _refresh(self):
        try:
            mtime = os.stat(PATH).st_mtime
        except OSError:
            mtime = None
        if mtime == self._mtime:
            return
        self._mtime = mtime
        classes = set()
        for r in load_rules():
            trig = r.get("trigger") or {}
            if trig.get("type") == "window":
                classes |= {norm(c) for c in trig.get("classes") or []}
        self._classes = classes

    def window(self, line: str) -> None:
        """openwindow>>ADDRESS,WORKSPACE,CLASS,TITLE"""
        try:
            parts = line.split(">>", 1)[1].split(",", 3)
            cls = parts[2].strip()
        except IndexError:
            return
        if not cls or not re.fullmatch(r"[\w.\- ]{1,120}", cls):
            return
        if self._opens is not None:
            try:
                self._opens.note(cls)
            except Exception:  # noqa: BLE001
                pass
        self._refresh()
        c = norm(cls)
        if self._classes and (c in self._classes or c.rsplit(".", 1)[-1] in self._classes):
            self._spawn([HELPER, "event", "window", cls])


def _spawn(argv) -> None:
    """Run argv without waiting and without leaving a zombie."""
    import subprocess
    import threading

    def job():
        try:
            subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
                           check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    threading.Thread(target=job, daemon=True).start()

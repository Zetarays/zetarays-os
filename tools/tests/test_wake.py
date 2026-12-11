#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for "Hey ZETA", the optional wake phrase of 5.0
(usr/lib/zeta/intelligence/wake.py, usr/libexec/zeta-wake,
usr/lib/systemd/user/zeta-wake.service).

No microphone, no Vosk, no systemd: the recognizer, systemctl, hyprctl and
the power supply folder are fakes written here. The real recognizer, the
model and Kokoro-recorded speech (detections, false wakes, CPU, memory) are
measured in a container: .cache/v50/wake-bench, docs/AI.md "Hey ZETA".

    python3 tools/tests/test_wake.py
"""
import fcntl
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-wake-test-"))
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
    os.environ.pop(name, None)                 # ZETA's own phrases in English

from intelligence import wake  # noqa: E402

with open(os.path.join(HERE, "data", "wake.json"), encoding="utf-8") as f:
    DATA = json.load(f)
IT = DATA["phrase"]["it"]                      # the Italian phrase, as data
LEAD, NAME = IT.split()
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def words(*pairs):
    return {"text": " ".join(w for w, _c in pairs),
            "result": [{"word": w, "conf": c} for w, c in pairs]}


# ------------------------------------------------------------------ phrases
it, en = wake.phrases("it"), wake.phrases("en")
check("italian phrases", IT in it and "hey zeta" in it, it)
check("english phrases", en == ["hey zeta"], en)
check("unknown language falls back to english", wake.phrases("xx") == en)
g = json.loads(wake.grammar("it"))
check("grammar: phrases then [unk]", g[-1] == "[unk]" and g[:-1] == it, g)
check("grammar is small", len(g) <= 5, g)
for lang in ("it", "en"):
    data = wake.load("wake")
    for p in wake.phrases(lang):
        last = p.split()[-1]
        check("phrase %r ends with a name" % p, last in data["names"][lang])
        check("phrase %r starts with a lead word" % p, p.split()[0] in data["leads"][lang])

# ------------------------------------------------------------------ heard()
check("plain phrase", wake.heard(words((LEAD, 1.0), (NAME, 1.0)), it) == IT)
check("hey zeta (italian list)", wake.heard(words(("hey", 0.95), ("zeta", 0.99)), it) == "hey zeta")
check("inside [unk]", wake.heard(words(("[unk]", 1.0), (LEAD, 0.97), (NAME, 1.0), ("[unk]", 0.4)), it) == IT)
check("one word under the threshold", wake.heard(words((LEAD, 0.5), (NAME, 1.0)), it) == "")
check("threshold given", wake.heard(words((LEAD, 0.5), (NAME, 1.0)), it, 0.4) == IT)
check("not next to each other", wake.heard(words((LEAD, 1.0), ("[unk]", 1.0), (NAME, 1.0)), it, 0.0) == "")
check("wrong order", wake.heard(words((NAME, 1.0), (LEAD, 1.0)), it, 0.0) == "")
check("only the name", wake.heard(words((NAME, 1.0)), it, 0.0) == "")
check("only [unk]", wake.heard(words(("[unk]", 1.0)), it, 0.0) == "")
check("empty result", wake.heard({"text": ""}, it) == "")
check("no word details: text", wake.heard({"text": "[unk] " + IT}, it) == IT)
check("no word details: part of a word", wake.heard({"text": IT + "s"}, it) == "")
check("english", wake.heard(words(("hey", 0.99), ("zeta", 0.93)), en) == "hey zeta")
check("english does not take the italian phrase", wake.heard(words((LEAD, 1.0), (NAME, 1.0)), en) == "")

# ---------------------------------------------------------- second check
for lang in ("it", "en"):
    for t in DATA["confirmed"][lang]:
        check("confirmed %s %r" % (lang, t), wake.confirmed(t, lang))
    for t in DATA["refused"][lang]:
        check("refused %s %r" % (lang, t), not wake.confirmed(t, lang))

check("second check for italian", wake.second_check("it"))
check("no second check for english (measured)", not wake.second_check("en"))
check("no second check for an unknown language", not wake.second_check("xx"))

# --------------------------------------------------------------------- gate
SILENCE = b"\0" * wake.CHUNK


def tone(amplitude):
    import array
    a = array.array("h", [amplitude if i % 2 else -amplitude for i in range(wake.CHUNK // 2)])
    return a.tobytes()


check("level of silence", wake.level(SILENCE) == 0)
check("level of a tone", wake.level(tone(1000)) == 1000)
check("level of nothing", wake.level(b"") == 0)
gate = wake.Gate()
out = [gate.push(SILENCE) for _ in range(20)]
check("silence passes nothing", all(o == ([], False) for o in out))
for i in range(3):
    gate.push(tone(5))
pieces, closed = gate.push(tone(3000))
check("speech opens with the half second before", len(pieces) == gate.preroll + 1 and not closed, len(pieces))
check("speech chunk is last", pieces[-1] == tone(3000))
check("open passes everything", gate.push(tone(3000)) == ([tone(3000)], False))
res = [gate.push(SILENCE) for _ in range(gate.hang)]
check("quiet chunks pass while it closes", all(len(p) == 1 for p, _c in res))
check("closes after the hang time", res[-1][1] and not any(c for _p, c in res[:-1]))
check("closed again", gate.push(SILENCE) == ([], False))
noisy = wake.Gate()
opened = 0
for i in range(600):                           # a steady fan: 60 s at level 400, with a loud start
    p, _c = noisy.push(tone(400))
    opened += 1 if p else 0
check("a steady noise does not keep it open", not noisy.open and opened < 60, (opened, noisy.floor))
p, _c = noisy.push(tone(2500))
check("speech over the fan opens it", bool(p))
quiet = wake.Gate()
for i in range(10):
    quiet.push(tone(10))
check("a soft voice in a silent room opens it", bool(quiet.push(tone(200))[0]))


# ------------------------------------------------------------------ spotter
class FakeRec:
    """Scripted Vosk: a chunk that starts with b"E" ends an utterance whose
    result is the next one in the list; FinalResult gives the next one too."""

    def __init__(self, results):
        self.results = list(results)
        self.fed = []
        self.resets = 0
        self.finals = 0

    def AcceptWaveform(self, c):
        self.fed.append(c)
        return c[:1] == b"E"

    def _next(self):
        return json.dumps(self.results.pop(0) if self.results else {"text": ""})

    def Result(self):
        return self._next()

    def FinalResult(self):
        self.finals += 1
        return self._next()

    def Reset(self):
        self.resets += 1


SPEECH = b"S" + b"\1" * (wake.CHUNK - 1)
END = b"E" + b"\1" * (wake.CHUNK - 1)
rec = FakeRec([words(("[unk]", 1.0)), words((LEAD, 1.0), (NAME, 1.0))])
sp = wake.Spotter(rec, it)
check("no phrase yet", sp.feed(SPEECH) == "" and sp.feed(END) == "")
check("phrase found", sp.feed(SPEECH) == "" and sp.feed(END) == IT)
check("reset after the phrase", rec.resets == 1)
check("results kept", len(sp.results) == 2)
for _n in range(wake.Spotter.KEPT + 20):            # all day long: only the latest are kept (review minor 13)
    sp._check(json.dumps({"text": "noise %d" % _n}))
check("results bounded", len(sp.results) == wake.Spotter.KEPT and sp.results[-1]["text"] ==
      "noise %d" % (wake.Spotter.KEPT + 19), len(sp.results))

heard_audio = []


def transcribe_as(text):
    def t(audio):
        heard_audio.append(audio)
        return text
    return t


rec = FakeRec([words((LEAD, 1.0), (NAME, 1.0))])
sp = wake.Spotter(rec, it, transcribe=transcribe_as(DATA["near_miss"]), lang="it")
sp.feed(SPEECH)
check("second check refuses a near miss", sp.feed(END) == "" and list(sp.rejected) == [(IT, DATA["near_miss"])])
check("second check hears the utterance", heard_audio[-1] == SPEECH + END)
check("no reset after a refusal", rec.resets == 0)
rec = FakeRec([words((LEAD, 1.0), (NAME, 1.0))])
sp = wake.Spotter(rec, it, transcribe=transcribe_as(DATA["heard_as"]), lang="it")
check("second check confirms", sp.feed(END) == IT and heard_audio[-1] == END)
calls = []
rec = FakeRec([words(("[unk]", 1.0))])
sp = wake.Spotter(rec, it, transcribe=lambda a: calls.append(a) or "")
sp.feed(END)
check("no second check without the phrase", calls == [])
rec = FakeRec([{"text": ""}])
sp = wake.Spotter(rec, it)
for _ in range(100):                           # 10 s of speech without an end
    sp.feed(SPEECH)
check("utterance kept to the last 8 s", len(sp.utterance) == wake.Spotter.MAX_UTTERANCE)
# with the gate: the final result is asked for when the gate closes
rec = FakeRec([words((LEAD, 0.99), (NAME, 0.99))])
sp = wake.Spotter(rec, it, wake.Gate())
for _ in range(10):
    sp.feed(SILENCE)
sp.feed(tone(3000))
check("gate: the recognizer got the half second before", len(rec.fed) == 6, len(rec.fed))
found = [sp.feed(SILENCE) for _ in range(10)]
check("gate closing gives the final result", found[-1] == IT and rec.finals == 1, found)
check("gate: silence after is not fed", sp.feed(SILENCE) == "" and len(rec.fed) == 16, len(rec.fed))

# -------------------------------------------------------------- pause rules
check("listen", wake.pause_reason(False, False, False, False) == "")
check("locked first", wake.pause_reason(True, True, True, True) == wake.LOCKED)
check("battery", wake.pause_reason(False, True, True, False) == wake.BATTERY)
check("conversation", wake.pause_reason(False, False, True, True) == wake.CONVERSATION)
check("dictation", wake.pause_reason(False, False, False, True) == wake.DICTATION)


def supply(base, **devices):
    shutil.rmtree(base, ignore_errors=True)
    for name, fields in devices.items():
        os.makedirs(os.path.join(base, name))
        for k, v in fields.items():
            with open(os.path.join(base, name, k), "w") as f:
                f.write(v + "\n")
    return base


PS = os.path.join(TMP, "power_supply")
check("desktop: no battery", not wake.battery_low(supply(PS)) and not wake.has_battery(PS))
check("missing folder", not wake.battery_low(os.path.join(TMP, "nothing")) and not wake.has_battery(os.path.join(TMP, "nothing")))
check("on battery 15%", wake.battery_low(supply(PS, BAT0={"type": "Battery", "status": "Discharging", "capacity": "15"})))
check("has battery", wake.has_battery(PS))
check("on battery 20%", not wake.battery_low(supply(PS, BAT0={"type": "Battery", "status": "Discharging", "capacity": "20"})))
check("on battery 19%", wake.battery_low(supply(PS, BAT0={"type": "Battery", "status": "Discharging", "capacity": "19"})))
check("charging 5%", not wake.battery_low(supply(PS, BAT0={"type": "Battery", "status": "Charging", "capacity": "5"})))
check("charger plugged, 10%", not wake.battery_low(supply(
    PS, AC={"type": "Mains", "online": "1"}, BAT0={"type": "Battery", "status": "Not charging", "capacity": "10"})))
check("charger unplugged, 10%", wake.battery_low(supply(
    PS, AC={"type": "Mains", "online": "0"}, BAT0={"type": "Battery", "status": "Discharging", "capacity": "10"})))
check("unreadable capacity", not wake.battery_low(supply(PS, BAT0={"type": "Battery", "status": "Discharging", "capacity": "x"})))
check("two batteries, one low", wake.battery_low(supply(
    PS, BAT0={"type": "Battery", "status": "Discharging", "capacity": "50"},
    BAT1={"type": "Battery", "status": "Discharging", "capacity": "10"})))
check("usb mouse battery is not the computer's", not wake.battery_low(supply(
    PS, hidpp={"type": "Mouse", "status": "Discharging", "capacity": "5"})))

locks = wake.lock_files()
check("locks in the runtime folder", all(p.startswith(os.path.join(TMP, "run", "zeta")) for p in locks.values()))
check("the lock names of conversation.py and zeta-dictate",
      os.path.basename(locks[wake.CONVERSATION]) == "conversation.lock"
      and os.path.basename(locks[wake.DICTATION]) == "dictate.lock")
check("screen flag of the hyprlock wrapper", wake.screen_flag() == os.path.join(TMP, "run", "zeta-screen-locked"))
with open(os.path.join(CHROOT, "usr", "local", "bin", "hyprlock")) as f:
    check("hyprlock wrapper writes that flag", "zeta-screen-locked" in f.read())
with open(os.path.join(CHROOT, "usr", "lib", "zeta", "intelligence", "conversation.py")) as f:
    check("conversation.py still uses conversation.lock", '"conversation.lock"' in f.read())
with open(os.path.join(CHROOT, "usr", "libexec", "zeta-dictate")) as f:
    check("zeta-dictate still uses Single(\"dictate\")", 'Single("dictate")' in f.read())

check("no lock file: not held", not wake.held(locks[wake.CONVERSATION]))
os.makedirs(os.path.dirname(locks[wake.CONVERSATION]), mode=0o700, exist_ok=True)
holder = open(locks[wake.CONVERSATION], "a+")
check("unlocked file: not held", not wake.held(locks[wake.CONVERSATION]))
fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
check("held", wake.held(locks[wake.CONVERSATION]))
check("reason: conversation", wake.current_reason(supply(PS)) == wake.CONVERSATION)
fcntl.flock(holder, fcntl.LOCK_UN)
holder.close()
check("released", not wake.held(locks[wake.CONVERSATION]) and wake.current_reason(PS) == "")
check("talk just asked: paused", wake.current_reason(PS, talk_pending=True) == wake.CONVERSATION)
d = open(locks[wake.DICTATION], "a+")
fcntl.flock(d, fcntl.LOCK_EX | fcntl.LOCK_NB)
check("reason: dictation", wake.current_reason(PS) == wake.DICTATION)
open(wake.screen_flag(), "w").close()
check("reason: locked screen first", wake.current_reason(PS) == wake.LOCKED)
os.unlink(wake.screen_flag())
fcntl.flock(d, fcntl.LOCK_UN)
d.close()
supply(PS, BAT0={"type": "Battery", "status": "Discharging", "capacity": "12"})
check("reason: battery", wake.current_reason(PS) == wake.BATTERY)
check("lock test does not write (the spotter watches writes)",
      os.stat(locks[wake.DICTATION]).st_size == 0)

# ----------------------------------------------------------------- commands
BIN = os.path.join(TMP, "bin")
os.makedirs(BIN)
for tool in ("pw-record", "pw-play"):
    p = os.path.join(BIN, tool)
    with open(p, "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(p, 0o755)
old_path = os.environ.get("PATH", "")
os.environ["PATH"] = BIN + os.pathsep + old_path
cmd = wake.recorder_command()
check("recorder: pw-record raw 16 kHz mono s16 on stdout",
      cmd[:5] == ["pw-record", "--raw", "--rate=16000", "--channels=1", "--format=s16"] and cmd[-1] == "-", cmd)
props = cmd[cmd.index("-P") + 1]
check("recorder: application.name ZETA", 'application.name = "ZETA"' in props, props)
check("recorder: node.name zeta-wake", 'node.name = "zeta-wake"' in props, props)
check("recorder: props are one SPA dict", props.startswith("{ ") and props.endswith(" }"))
check("recorder with target", wake.recorder_command("echo-src")[-3:] == ["--target", "echo-src", "-"])
sound = os.path.join(TMP, "message.oga")
open(sound, "w").close()
saved = wake.CHIME
wake.CHIME = (os.path.join(TMP, "missing.oga"), sound)
check("chime: the first sound that exists", wake.chime_command() == ["pw-play", sound])
wake.CHIME = (os.path.join(TMP, "missing.oga"),)
check("chime: no sound file, no chime", wake.chime_command() is None)
wake.CHIME = saved
os.environ["PATH"] = os.path.join(TMP, "empty-bin")
check("no pw-record: no recorder", wake.recorder_command() is None)
check("no pw-play: no chime", wake.chime_command() is None)
os.environ["PATH"] = old_path

shown = "\n".join(["HOME=/home/u", "WAYLAND_DISPLAY=wayland-1", "HYPRLAND_INSTANCE_SIGNATURE=abc_123",
                   "XDG_CURRENT_DESKTOP=Hyprland", "LANG=it_IT.UTF-8", "SECRET=x", "DISPLAY=$'\\033bad'", "garbage"])
env = wake.session_env(shown, {"PATH": "/usr/bin", "DISPLAY": ":0"})
check("env: wayland and hyprland from the manager",
      env["WAYLAND_DISPLAY"] == "wayland-1" and env["HYPRLAND_INSTANCE_SIGNATURE"] == "abc_123", env)
check("env: language", env["LANG"] == "it_IT.UTF-8")
check("env: other variables are not taken", "SECRET" not in env and "HOME" not in env)
check("env: escaped value ignored", env["DISPLAY"] == ":0")
check("env: empty output keeps the base", wake.session_env("", {"A": "1"}) == {"A": "1"})


class Run:
    """Fake subprocess.run: answers by the program name."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        a = self.answers.get(cmd[0], (0, "", ""))
        if isinstance(a, Exception):
            raise a
        return subprocess.CompletedProcess(cmd, a[0], a[1], a[2])


run = Run({"systemctl": (0, "WAYLAND_DISPLAY=wayland-1\nHYPRLAND_INSTANCE_SIGNATURE=sig\n", ""),
           "hyprctl": (0, "ok\n", "")})
check("talk through hyprland", wake.start_talk(run))
check("talk: environment asked first", run.calls[0][0] == ["systemctl", "--user", "show-environment"])
check("talk: same command as Super + J", run.calls[1][0] == ["hyprctl", "dispatch", 'hl.dsp.exec_cmd("zeta-core --talk")'])
check("talk: hyprctl gets the session", run.calls[1][1]["env"]["HYPRLAND_INSTANCE_SIGNATURE"] == "sig")
check("talk: only one way used", len(run.calls) == 2)
run = Run({"systemctl": (0, "", ""), "hyprctl": (0, "error: invalid dispatcher\n", ""), "systemd-run": (0, "", "")})
check("talk: hyprctl refused, transient unit", wake.start_talk(run)
      and run.calls[-1][0] == ["systemd-run", "--user", "--quiet", "--collect", "--", "/usr/local/bin/zeta-core", "--talk"])
run = Run({"systemctl": OSError("no"), "hyprctl": (3, "", "HYPRLAND_INSTANCE_SIGNATURE was not set"),
           "systemd-run": (1, "", "failed")})
check("talk: nothing works", not wake.start_talk(run) and len(run.calls) == 3)
run = Run({"hyprctl": FileNotFoundError("hyprctl"), "systemd-run": (0, "", "")})
check("talk: no hyprctl", wake.start_talk(run))
check("talk script is zeta-core", wake.ZETA_CORE == "/usr/local/bin/zeta-core"
      and os.path.exists(os.path.join(CHROOT, "usr", "local", "bin", "zeta-core")))

check("switch on: enable --now", wake.unit_command(True) == ["systemctl", "--user", "enable", "--now", "zeta-wake.service"])
check("switch off: disable --now", wake.unit_command(False) == ["systemctl", "--user", "disable", "--now", "zeta-wake.service"])
run = Run({"systemctl": (0, "", "")})
check("set on", wake.set_enabled(True, run) == (True, "") and run.calls[0][0] == wake.unit_command(True))
run = Run({"systemctl": (1, "", "Failed to enable unit: Unit file zeta-wake.service does not exist.\n")})
ok, err = wake.set_enabled(False, run)
check("set: error said", not ok and "does not exist" in err, err)
run = Run({"systemctl": subprocess.TimeoutExpired("systemctl", 20)})
check("set: timeout", wake.set_enabled(True, run)[0] is False)
check("is enabled", wake.enabled(Run({"systemctl": (0, "enabled\n", "")})))
check("is disabled", not wake.enabled(Run({"systemctl": (1, "disabled\n", "")})))
check("not found", not wake.enabled(Run({"systemctl": (1, "", "Failed to get unit file state")})))
check("no systemctl", not wake.enabled(Run({"systemctl": FileNotFoundError("systemctl")})))

# ------------------------------------------------------------------- state
wake.write_state("paused", wake.BATTERY)
s = wake.read_state()
check("state written and read", s.get("state") == "paused" and s.get("reason") == "battery" and s.get("pid") == os.getpid(), s)
check("state file private", stat.S_IMODE(os.stat(os.path.dirname(wake.state_path())).st_mode) == 0o700)
with open(wake.state_path(), "w") as f:
    json.dump({"state": "listening", "pid": 2 ** 22 + 12345}, f)
check("state of a dead spotter ignored", wake.read_state() == {})
wake.clear_state()
check("state cleared", not os.path.exists(wake.state_path()) and wake.read_state() == {})
wake.clear_state()
check("clearing twice is fine", True)
d_off = wake.describe({}, False)
check("describe off", d_off.startswith("Off") and "20%" in d_off, d_off)
check("describe listening", wake.describe({"state": "listening"}, True).startswith("On: listening"))
check("describe battery", "battery" in wake.describe({"state": "paused", "reason": "battery"}, True))
check("describe locked", "locked" in wake.describe({"state": "paused", "reason": "locked"}, True))
check("describe conversation", "conversation" in wake.describe({"state": "paused", "reason": "conversation"}, True))
check("describe dictation", "dictation" in wake.describe({"state": "paused", "reason": "dictation"}, True))
check("describe unavailable", wake.describe({"state": "unavailable", "reason": "No microphone connected."}, True)
      == "No microphone connected.")
check("describe starting", wake.describe({}, True).startswith("On: starting"))

# ------------------------------------------------------------ files shipped
unit_path = os.path.join(CHROOT, "usr", "lib", "systemd", "user", "zeta-wake.service")
with open(unit_path) as f:
    unit = f.read()
check("unit runs the spotter", "ExecStart=/usr/libexec/zeta-wake\n" in unit)
check("unit: low priority", "Nice=10\n" in unit and "CPUWeight=20\n" in unit)
check("unit: memory limit", "MemoryMax=" in unit)
check("unit: no network", "RestrictAddressFamilies=AF_UNIX\n" in unit)
check("unit: never restarts forever", "Restart=always" not in unit)
check("unit: enabled only by the switch (has [Install])", "WantedBy=default.target" in unit)
check("unit name", os.path.basename(unit_path) == wake.UNIT)
presets = os.path.join(CHROOT, "usr", "lib", "systemd", "user-preset")
check("not enabled by a preset", not os.path.isdir(presets) or not any(
    "zeta-wake" in open(os.path.join(presets, n)).read() for n in os.listdir(presets)))
wants = os.path.join(CHROOT, "etc", "systemd", "user", "default.target.wants", "zeta-wake.service")
check("not enabled in the image", not os.path.lexists(wants))
exe = os.path.join(CHROOT, "usr", "libexec", "zeta-wake")
check("zeta-wake is executable", os.access(exe, os.X_OK))
with open(exe) as f:
    src = f.read()
check("zeta-wake starts with python3", src.startswith("#!/usr/bin/python3\n# SPDX-License-Identifier"))
try:
    compile(src, exe, "exec")
    check("zeta-wake compiles", True)
except SyntaxError as e:
    check("zeta-wake compiles", False, e)
r = subprocess.run([sys.executable, exe, "--help"], capture_output=True, text=True, timeout=20,
                   env=dict(os.environ, PYTHONPATH=os.path.join(CHROOT, "usr", "lib", "zeta")))
check("zeta-wake --help", r.returncode == 0 and "Hey ZETA" in r.stdout, r.stderr[-300:])
r = subprocess.run([sys.executable, exe, "--status"], capture_output=True, text=True, timeout=20,
                   env=dict(os.environ, PYTHONPATH=os.path.join(CHROOT, "usr", "lib", "zeta")))
check("zeta-wake --status when off", r.returncode == 0 and json.loads(r.stdout) == {"state": "off"}, r.stdout + r.stderr[-300:])

shutil.rmtree(TMP, ignore_errors=True)
# the microphone button of ZETA's window pauses the spotter (lead, 5.0)
import subprocess as _sp
mic_lock = wake.lock_files()[wake.MICROPHONE]
check("microphone lock: not held at rest", not wake.held(mic_lock) or not os.path.exists(mic_lock))
with wake.MicrophoneHold():
    # held() checks from another open file description: a child process is the honest test
    probe = _sp.run([sys.executable, "-c",
                     "import fcntl,sys\nf=open(sys.argv[1])\ntry:\n fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)\n print('free')\nexcept OSError:\n print('held')",
                     mic_lock], capture_output=True, text=True).stdout.strip()
    check("microphone lock: held while the button records", probe == "held", probe)
    check("microphone lock: the pause reads as a conversation",
          wake.current_reason(base=os.path.join(TMP, "no-power")) == wake.CONVERSATION,
          wake.current_reason(base=os.path.join(TMP, "no-power")))
check("microphone lock: released after", not wake.held(mic_lock))

print("%d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK test_wake")

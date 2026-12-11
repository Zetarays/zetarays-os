# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities of «explain and repair» (5.0).

  explain_problem(topic)   read: the checks of intelligence/repair.py and the
                           answer written by the code, with the fixes (the
                           Assistant has the local model explain them instead;
                           this is the action for the local rules and for a
                           turn without the model)
  restart_audio()          normal: restarts PipeWire, its Pulse server and
                           WirePlumber for this user; verified with systemd and
                           the default output
  restart_network()        normal: reconnects the connection in use (or connects
                           the Wi-Fi or cable to a known network); verified with
                           NetworkManager's state
  clear_caches()           confirm: empties the caches apps rebuild by
                           themselves (thumbnails, shader and font caches, the
                           cache of a browser that is closed); never ZETA's index,
                           never a user file; says the size first
  clean_package_cache()    confirm: `pkexec apt-get clean` (administrator password)
  vacuum_journal()         confirm: `pkexec journalctl --vacuum-size=200M`

Closing a program that takes too much is the existing force_close_application
(it asks first). None of these can be undone, and none needs to: a restart
and a deleted cache leave nothing to put back; the journal lists them.

understand(t) is the local rule (agent/understanding.py): the questions, the
fixes said directly, and «do the first one» while the list is fresh.
Language data: i18n-data/repair.json.
"""
from __future__ import annotations

import re

from i18n import tr
from i18n_data import load

from .. import repair as R
from . import state as S
from .capabilities import Outcome, capabilities

_W = load("repair")
_FIXES = [(name, re.compile(p)) for name, p in _W["fixes"].items()]
_PICK = re.compile(_W["pick"])
_DO_IT = re.compile(_W["do_it"])


# ================================================================ the local rule
def picked_fix(t, now=None):
    """(capability, arguments) of the fix the user chose from the list just
    given («do the first one», «do it» when there was one), else None."""
    m = _PICK.match(t)
    if m:
        n = _W["ordinals"].get(m.group("n"), 0)
        fixes = R.fresh_fixes(now)
        if 1 <= n <= len(fixes):
            f = fixes[n - 1]
            return f.capability, dict(f.arguments)
        return None
    if _DO_IT.match(t):
        fixes = R.fresh_fixes(now)
        if len(fixes) == 1:
            return fixes[0].capability, dict(fixes[0].arguments)
    return None


def understand(t):
    picked = picked_fix(t)
    if picked:
        return picked
    for name, rx in _FIXES:
        if rx.search(t):
            return name, {}
    topic = R.question(t)
    if topic:
        return "explain_problem", {"topic": topic}
    return None


# ================================================================ explain
@capabilities("explain_problem",
              "Explains why the computer is slow, why Wi-Fi, the network, the sound or Bluetooth do not work, "
              "whether the disk is full, or what the selected error means (read-only checks).",
              {"topic": "slow, network, wifi, audio, bluetooth, disk, error or health"}, risk="read")
def explain_problem(args):
    topic = R.topic_of(args.get("topic") or "")
    report = R.diagnose(topic, args.get("text") or "")
    if report.missing:
        return Outcome(False, report.missing)
    R.remember_fixes(report.fixes)
    # the log keeps the topic and the fixes, never an error text
    return Outcome(True, R.summary(report),
                   {"log": "explain_problem(%s): %d facts, fixes: %s" % (
                       topic, len(report.facts), ", ".join(f.capability for f in report.fixes) or "-")})


# ================================================================ sound
def _audio_ok(units):
    """Every sound unit running and a default output there."""
    _rc, out = R.run(R.audio_units_command())
    states = R.parse_is_active(out, R.AUDIO_UNITS)
    _rc, vol = R.run(R.SINK_VOLUME)
    return all(states[u] == "active" for u in units) and R.parse_volume(vol)[0] is not None


@capabilities("restart_audio", "Restarts the sound system (PipeWire and WirePlumber) when there is no sound.", {})
def restart_audio(args):
    units = R.loaded_audio_units()
    if not units:
        return Outcome(False, tr("The sound system (PipeWire) is not installed for this user."))
    rc, _out = R.run(["systemctl", "--user", "restart"] + units, timeout=30)
    if rc != 0:
        return Outcome(False, tr("The sound system did not restart (code {code}).").format(code=rc))
    if S.wait(lambda: _audio_ok(units), 8, 0.4):
        return Outcome(True, tr("I restarted the sound system: the sound output is back."))
    _rc, out = R.run(R.audio_units_command())
    states = R.parse_is_active(out, R.AUDIO_UNITS)
    if all(states[u] == "active" for u in units):
        return Outcome(False, tr("I restarted the sound system, but no sound output appears: check that the "
                                 "speakers or headphones are plugged in and turned on."))
    return Outcome(False, tr("I restarted the sound system, but it is not running."))


# ================================================================ network
def _nm_state():
    rc, out = R.run(R.NM_GENERAL)
    return R.parse_nm_general(out) if rc == 0 else None


@capabilities("restart_network", "Reconnects the network connection in use (Wi-Fi or cable).", {})
def restart_network(args):
    nm = _nm_state()
    if not nm or not nm.get("running"):
        return Outcome(False, tr("The network service (NetworkManager) is not running: restarting the "
                                 "computer starts it again."))
    if not nm.get("networking", True):
        R.run(["nmcli", "networking", "on"], timeout=10)
    _rc, out = R.run(R.NM_ACTIVE)
    active = R.parse_nm_active(out)
    if active:
        conn = active[0]
        rc, _out = R.run(["nmcli", "connection", "up", "uuid", conn["uuid"]], timeout=45)
        name = conn["name"]
    else:
        _rc, out = R.run(R.NM_DEVICES)
        devices = [d for d in R.parse_nm_devices(out) if d["state"] == "disconnected"]
        if not devices:
            return Outcome(False, tr("There is no network adapter ready to connect: is Wi-Fi on, or the cable "
                                     "plugged in?"))
        rc, _out = R.run(["nmcli", "device", "connect", devices[0]["device"]], timeout=45)
        name = devices[0]["device"]
    if not S.wait(lambda: (_nm_state() or {}).get("state", "").startswith("connected"), 20, 0.5):
        return Outcome(False, tr("I tried to reconnect “{name}”, but the connection did not come back.").format(
            name=name))
    conn = (_nm_state() or {}).get("connectivity", "")
    if conn == "full":
        return Outcome(True, tr("I reconnected “{name}”: the internet answers.").format(name=name))
    if conn == "portal":
        return Outcome(True, tr("I reconnected “{name}”: the network asks you to sign in on a web page.").format(
            name=name))
    return Outcome(True, tr("I reconnected “{name}”, but the internet does not answer yet.").format(name=name))


# ================================================================ caches
def _cache_preview(args):
    targets, _busy = R.cache_targets()
    return tr("Delete the app caches and thumbnails ({size}): apps rebuild them when needed. "
              "Your files are not touched.").format(size=R.size_text(R.caches_size(targets)))


def _check_caches(args):
    targets, busy = R.cache_targets()
    if R.caches_size(targets) < 1e6:
        if busy:
            return Outcome(True, tr("The caches are almost empty; the one of {app} is in use: close {app} "
                                    "and ask again.").format(app=busy[0]))
        return Outcome(True, tr("The caches are already almost empty."))
    return None


@capabilities("clear_caches", "Deletes the caches and thumbnails apps rebuild by themselves (frees disk space).",
              {}, risk="confirm", preview=_cache_preview, check=_check_caches)
def clear_caches(args):
    protected = R.protected_paths()
    targets, busy = R.cache_targets(protected=protected)
    freed = sum(R.delete_contents(t, protected) for t in targets)
    left = R.caches_size(targets)
    text = tr("I deleted the caches: {size} freed.").format(size=R.size_text(freed))
    if busy:
        text += " " + tr("The cache of {app} was left alone because it is open.").format(app=", ".join(busy))
    return Outcome(freed > 0 or left < 1e6, text, {"freed": freed})


# ================================================================ administrator cleanups
def _pkexec_failed(rc):
    if rc in (126, 127):
        return Outcome(False, tr("Canceled: the administrator password was not given."))
    return Outcome(False, tr("It did not work (code {code}).").format(code=rc))


def _check_apt(args):
    if R.apt_archives_size() < 1e6:
        return Outcome(True, tr("There are no downloaded installation packages to delete."))
    return None


@capabilities("clean_package_cache",
              "Deletes the installation packages already installed and kept after updates (apt clean).", {},
              risk="confirm", check=_check_apt,
              preview=lambda a: tr("Delete the downloaded installation packages ({size}). The administrator "
                                   "password is needed.").format(size=R.size_text(R.apt_archives_size())))
def clean_package_cache(args):
    before = R.apt_archives_size()
    rc, _out = R.run(["pkexec", "/usr/bin/apt-get", "clean"], timeout=300)
    if rc != 0:
        return _pkexec_failed(rc)
    after = R.apt_archives_size()
    return Outcome(after < before or after < 1e6,
                   tr("I deleted the downloaded installation packages: {size} freed.").format(
                       size=R.size_text(before - after)), {"freed": before - after})


def _check_journal(args):
    if R.journal_size() < R.JOURNAL_BIG:
        return Outcome(True, tr("The system log is already small ({size}).").format(size=R.size_text(R.journal_size())))
    return None


@capabilities("vacuum_journal", "Shrinks the system log to its newest 200 MB (frees disk space).", {},
              risk="confirm", check=_check_journal,
              preview=lambda a: tr("Shrink the system log from {size} to 200 MB: the oldest entries are deleted. "
                                   "The administrator password is needed.").format(size=R.size_text(R.journal_size())))
def vacuum_journal(args):
    before = R.journal_size()
    rc, _out = R.run(["pkexec", "/usr/bin/journalctl", "--vacuum-size=" + R.JOURNAL_KEEP], timeout=300)
    if rc != 0:
        return _pkexec_failed(rc)
    after = R.journal_size()
    return Outcome(after < before, tr("I shrank the system log: {size} freed.").format(
        size=R.size_text(max(0, before - after))) if after < before else
        tr("The system log did not get smaller: its newest part is in use."), {"freed": max(0, before - after)})

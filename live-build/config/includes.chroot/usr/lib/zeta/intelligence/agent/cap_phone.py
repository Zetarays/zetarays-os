# SPDX-License-Identifier: GPL-3.0-or-later
"""The phone link by voice (5.0; intelligence/phone.py explains it).

  phone_send_file(item?)   «send this file to my phone»: the file said,
                           else the one selected, else the one copied in
                           Files, else the last one opened today; asks first
                           (the file leaves the computer), naming it
  phone_ring()             «where is my phone?»: the phone rings
  phone_battery()          «how much battery does my phone have?»
  phone_notifications()    «read my phone notifications»: only when the
                           user turned on the phone's notifications
  phone_status()           «is my phone connected?»

Each one refuses, before any confirmation, in guest mode (it is the owner's
phone), when KDE Connect is not installed, when the phone link is off (then
nothing talks to KDE Connect, which would start it), and when no phone is
paired and connected. Commands are argv lists (phone.py).

Words: i18n-data/phone.json, read by understand(), which understanding.py
consults right after guest mode. No model words: only these sentences run
them.
"""
from __future__ import annotations

import os
import re

from i18n import ntr, tr
from i18n_data import load

from .. import guest
from ..lazy import lazy_module
from .capabilities import Outcome, capabilities

P = lazy_module("..phone", __package__)  # loaded at the first use
_W = load("phone")
_SEND = re.compile(_W["send"])
_RING = re.compile(_W["ring"])
_NOTES = re.compile(_W["notifications"])
_BATTERY = re.compile(_W["battery"])
_STATUS = re.compile(_W["status"])
READ_AT_MOST = 5


# ================================================================ by voice
def understand(t: str):
    """(capability, arguments) for the phone sentences; None otherwise.
    `t` as understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    m = _SEND.fullmatch(t)
    if m:
        path = (m.groupdict().get("path") or m.groupdict().get("path2") or "").strip()
        return "phone_send_file", ({"item": path} if path else {})
    if _BATTERY.fullmatch(t):
        return "phone_battery", {}
    if _NOTES.fullmatch(t):
        return "phone_notifications", {}
    if _STATUS.fullmatch(t):
        return "phone_status", {}
    if _RING.fullmatch(t):
        return "phone_ring", {}
    return None


# ================================================================ the checks
def refusal() -> str:
    return tr("I'm in guest mode: the owner's phone stays closed. To end guest mode, use the switch "
              "in the Control Center or in Settings › Privacy.")


def not_ready() -> Outcome | None:
    """Why the phone cannot be used now, or None."""
    if guest.active():
        return Outcome(False, refusal(), {"log": "guest mode"})
    if not P.installed():
        return Outcome(False, tr("The phone link is not set up yet: open Settings › Phone, install "
                                 "KDE Connect and pair your phone."))
    if not P.load_config()["enabled"]:
        return Outcome(False, tr("The phone link is off: turn it on in Settings › Phone."))
    return None


# the device chosen by a check, for the action that follows it (the
# arguments keep only its id: they are written to the action log as JSON)
_CHOSEN: dict = {}


def _device(args) -> tuple:
    """(device, None) or (None, the Outcome that refuses)."""
    stop = not_ready()
    if stop:
        return None, stop
    dev, why = P.pick_device(P.devices())
    if dev is None:
        return None, Outcome(False, why)
    _CHOSEN.clear()
    _CHOSEN[dev.id] = dev
    return dev, None


def _check_device(args):
    dev, stop = _device(args)
    if stop:
        return stop
    args["_device"] = dev.id
    return None


def _check_notifications(args):
    stop = not_ready()
    if stop:
        return stop
    if not P.load_config()["notifications"]:
        return Outcome(False, tr("The phone's notifications are off: turn them on in Settings › Phone "
                                 "if you want me to read them."))
    return _check_device(args)


def _check_send(args):
    dev, stop = _device(args)
    if stop:
        return stop
    path, _where = P.file_to_send(args.get("item") or "")
    if not path:
        return Outcome(False, tr("Which file? Select it, or copy it in Files, then ask again; or say "
                                 "its name: “send ~/Documents/list.pdf to the phone”."))
    why = P.sendable(path)
    if why:
        return Outcome(False, why)
    args["_device"], args["_path"] = dev.id, path
    return None


def _chosen(args, check):
    """The device of the check that ran right before (or run it now)."""
    dev = _CHOSEN.get(args.get("_device") or "")
    if dev is not None:
        return dev, None
    stop = check(args)
    if stop:
        return None, stop
    return _CHOSEN.get(args["_device"]), None


def _preview(args) -> str:
    dev = _CHOSEN.get(args.get("_device") or "")
    return tr("Send “{file}” to {phone}").format(file=os.path.basename(args.get("_path", "")),
                                                   phone=dev.name if dev else tr("the phone"))


# ================================================================ the actions
@capabilities("phone_send_file", "Sends a file to the user's paired phone (KDE Connect).",
              {"item": "optional: the file"}, [], risk="confirm", check=_check_send, preview=_preview)
def phone_send_file(args):
    dev = _CHOSEN.get(args.get("_device") or "") if args.get("_path") else None
    if dev is None:
        stop = _check_send(args)
        if stop:
            return stop
        dev = _CHOSEN[args["_device"]]
    path = args["_path"]
    rc, _out, _err = P.run(P.cli_share(dev.id, path), timeout=30)
    name = os.path.basename(path)
    if rc != 0:
        return Outcome(False, tr("I couldn't send “{file}” to {phone}.").format(file=name, phone=dev.name),
                       {"log": "send failed"})
    return Outcome(True, tr("I'm sending “{file}” to {phone}: it will be in its Downloads folder.").format(
        file=name, phone=dev.name), {"log": "sent a file to the phone"})


@capabilities("phone_ring", "Makes the user's paired phone ring, to find it.", {}, [], check=_check_device)
def phone_ring(args):
    dev, stop = _chosen(args, _check_device)
    if stop:
        return stop
    if "kdeconnect_findmyphone" not in dev.plugins and dev.plugins:
        return Outcome(False, tr("{phone} does not let this computer ring it: turn on “Ring my phone” "
                                 "in KDE Connect on the phone.").format(phone=dev.name))
    rc, _out, _err = P.run(P.cli_ring(dev.id))
    if rc != 0:
        return Outcome(False, tr("I couldn't make {phone} ring.").format(phone=dev.name))
    return Outcome(True, tr("I asked {phone} to ring: follow the sound.").format(phone=dev.name))


def battery_text(dev) -> str:
    if dev.battery is None:
        return tr("{phone} does not tell its battery: allow the battery in KDE Connect on the phone.").format(
            phone=dev.name)
    if dev.charging:
        return tr("{phone} is at {percent}% and charging.").format(phone=dev.name, percent=dev.battery)
    return tr("{phone} is at {percent}%.").format(phone=dev.name, percent=dev.battery)


@capabilities("phone_battery", "How much battery the user's paired phone has.", {}, [], risk="read",
              check=_check_device)
def phone_battery(args):
    dev, stop = _chosen(args, _check_device)
    if stop:
        return stop
    return Outcome(dev.battery is not None, battery_text(dev))


def notifications_text(dev, items) -> str:
    if not items:
        return tr("No notifications on {phone}.").format(phone=dev.name)
    shown = items[:READ_AT_MOST]
    lines = ["%s: %s" % (app, title) if title else app for app, title in shown]
    head = ntr("{n} notification on {phone}:", "{n} notifications on {phone}:", len(items)).format(
        n=len(items), phone=dev.name)
    more = len(items) - len(shown)
    tail = ("\n" + ntr("and {n} more.", "and {n} more.", more).format(n=more)) if more else ""
    return head + "\n" + "\n".join(lines) + tail


@capabilities("phone_notifications", "Reads the notifications of the user's paired phone (only if the user "
              "turned that on).", {}, [], risk="read", check=_check_notifications)
def phone_notifications(args):
    dev, stop = _chosen(args, _check_notifications)
    if stop:
        return stop
    rc, out, _err = P.run(P.cli_notifications(dev.id))
    if rc != 0:
        return Outcome(False, tr("I couldn't read the notifications of {phone}.").format(phone=dev.name))
    items = P.parse_notifications(out)
    # what the phone shows is the user's own: the log keeps only how many
    return Outcome(True, notifications_text(dev, items), {"log": "%d phone notifications" % len(items)})


@capabilities("phone_status", "Whether the user's phone is paired and connected.", {}, [], risk="read")
def phone_status(args):
    stop = not_ready()
    if stop:
        return stop
    found = P.devices()
    dev, why = P.pick_device(found)
    if dev is None:
        return Outcome(True, why)
    text = tr("{phone} is connected.").format(phone=dev.name)
    if dev.battery is not None:
        text += " " + battery_text(dev)
    return Outcome(True, text)

# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Settings › Phone (5.0).

The phone link is KDE Connect (intelligence/phone.py explains what is on
and what is off). The page:

  - Connect Your Phone: what is needed on the phone (the KDE Connect app),
    the install offer with the real download size asked to apt, the switch
    (it opens the firewall ports to the local network only, and closes them
    again: an administrator's password), the switch for the phone's
    notifications (off by default);
  - Devices (only while the link is on): paired phones with battery, phones
    nearby that can be paired, pairing requests with the key to compare on
    both screens, Accept / Reject / Pair / Unpair / Ring;
  - Firewall: what the ports are doing now, with a button when they do not
    match the switch.

Nothing is read in the background: the page reads again when it is shown
and with its Refresh button. While the link is off the page never talks to
KDE Connect (that would start it). GTK is imported only by PhonePage(); the
texts are pure functions tested by tools/tests/test_phone.py.
"""
from __future__ import annotations

from i18n import tr

from intelligence import phone as P

# ================================================================ texts (pure)
def intro_text() -> str:
    return tr("Send files to your phone, make it ring when you can't find it, see its battery and, "
              "if you want, its notifications. On the phone install the free KDE Connect app (Google "
              "Play or F-Droid on Android, the App Store on iPhone and iPad) and keep it on the same "
              "Wi-Fi as this computer.")


def install_subtitle(info: dict | None) -> str:
    """The install row while KDE Connect is missing; info from phone.install_size()."""
    if info is None:
        return tr("Not installed. Checking the download size…")
    if info.get("error") or not info.get("packages"):
        return tr("Not installed. The download size is not known: check the connection and the "
                  "software sources in Software Update.")
    text = tr("Not installed. Download: {size} ({count} packages from the software archive)").format(
        size=P.size_text(info["download"]), count=info["packages"])
    if info.get("installed"):
        text += ", " + tr("{size} on disk").format(size=info["installed"])
    text += "."
    if info["download"] >= P.LARGE_DOWNLOAD:
        text += " " + tr("It is large because KDE Connect brings the KDE libraries it is made with.")
    return text


def switch_subtitle(on: bool) -> str:
    if on:
        return tr("On: your phone can find this computer on the local network (ports {first}-{last} "
                  "open to the local network only).").format(first=P.FIRST_PORT, last=P.LAST_PORT)
    return tr("Off: KDE Connect is not running and its ports are closed.")


def notifications_subtitle(on: bool) -> str:
    if on:
        return tr("On: the phone's notifications appear here too, and ZETA can read them to you when "
                  "you ask.")
    return tr("Off: the phone's notifications stay on the phone.")


def device_subtitle(d) -> str:
    """One line for a device of phone.devices()."""
    if d.requested:
        return tr("Wants to pair with this computer. Check that both screens show the key {key}").format(
            key=d.key or "?") if d.key else tr("Wants to pair with this computer.")
    if d.paired and d.reachable:
        if d.battery is None:
            return tr("Paired, connected")
        if d.charging:
            return tr("Paired, connected · battery {percent}%, charging").format(percent=d.battery)
        return tr("Paired, connected · battery {percent}%").format(percent=d.battery)
    if d.paired:
        return tr("Paired, not connected now")
    return tr("Nearby, not paired")


def device_actions(d) -> list[str]:
    """The buttons of a device row, in order."""
    if d.requested:
        return ["accept", "reject"]
    if d.paired and d.reachable:
        return ["ring", "unpair"]
    if d.paired:
        return ["unpair"]
    if d.reachable:
        return ["pair"]
    return []


def firewall_text(on: bool, saved_open: bool) -> tuple[str, bool]:
    """(the firewall line, True when it does not match the switch)."""
    if on and saved_open:
        return tr("Ports {first}-{last} open to the local network only.").format(
            first=P.FIRST_PORT, last=P.LAST_PORT), False
    if not on and not saved_open:
        return tr("Ports {first}-{last} closed.").format(first=P.FIRST_PORT, last=P.LAST_PORT), False
    if on:
        return tr("The phone link is on but its ports are closed: the phone can't find this computer."), True
    return tr("The phone link is off but its ports are still open."), True


def gather() -> dict:
    """Everything the page shows (runs in a thread)."""
    cfg = P.load_config()
    st = {"installed": P.installed(), "enabled": cfg["enabled"], "notifications": cfg["notifications"],
          "ports": P.ports_open(), "devices": [], "size": None}
    if st["installed"] and st["enabled"]:
        st["devices"] = P.devices()
    return st


# ================================================================ the page
def PhonePage():  # noqa: N802 - zeta-settings builds pages by class name
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from ui.page_tools import bg, confirm, toast

    page = Adw.PreferencesPage()
    state = {"busy": False, "st": None, "rows": []}

    # --- connect your phone
    g = Adw.PreferencesGroup(title=tr("Connect Your Phone"), description=intro_text())
    again = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                       tooltip_text=tr("Refresh"), css_classes=["flat"])
    g.set_header_suffix(again)
    install_row = Adw.ActionRow(title=tr("KDE Connect for this computer"))
    install_btn = Gtk.Button(label=tr("Install"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
    install_row.add_suffix(install_btn)
    g.add(install_row)
    link = Adw.SwitchRow(title=tr("Phone link"))
    g.add(link)
    notes = Adw.SwitchRow(title=tr("Show the phone's notifications"))
    g.add(notes)
    page.add(g)

    # --- devices
    dev_group = Adw.PreferencesGroup(
        title=tr("Devices"),
        description=tr("Open KDE Connect on the phone: this computer appears there. Pair from either "
                       "side, then check that both screens show the same key."))
    search = Gtk.Button(label=tr("Search Again"), valign=Gtk.Align.CENTER)
    dev_group.set_header_suffix(search)
    page.add(dev_group)

    # --- firewall
    fw_group = Adw.PreferencesGroup(title=tr("Firewall"))
    fw_row = Adw.ActionRow(title=tr("Ports of the phone link"))
    fw_fix = Gtk.Button(label=tr("Fix"), valign=Gtk.Align.CENTER)
    fw_row.add_suffix(fw_fix)
    fw_group.add(fw_row)
    page.add(fw_group)

    def clear_devices():
        for row in state["rows"]:
            dev_group.remove(row)
        state["rows"] = []

    def button(label, handler, *args, destructive=False):
        b = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        if destructive:
            b.add_css_class("destructive-action")
        b.connect("clicked", lambda _b: handler(*args))
        return b

    def show(st):
        if isinstance(st, Exception):
            toast(page, str(st))
            return
        state["st"] = st
        state["busy"] = True
        install_row.set_visible(not st["installed"])
        link.set_visible(st["installed"])
        notes.set_visible(st["installed"])
        link.set_active(st["enabled"])
        link.set_subtitle(switch_subtitle(st["enabled"]))
        notes.set_active(st["notifications"])
        notes.set_subtitle(notifications_subtitle(st["notifications"]))
        notes.set_sensitive(st["enabled"])
        dev_group.set_visible(st["installed"] and st["enabled"])
        fw_group.set_visible(st["installed"])
        text, wrong = firewall_text(st["enabled"], st["ports"])
        fw_row.set_subtitle(text)
        fw_fix.set_visible(wrong)
        clear_devices()
        if st["installed"] and st["enabled"]:
            if not st["devices"]:
                row = Adw.ActionRow(title=tr("No phone found yet"),
                                    subtitle=tr("Open KDE Connect on the phone, on the same Wi-Fi."))
                dev_group.add(row)
                state["rows"].append(row)
            for d in st["devices"]:
                row = Adw.ActionRow(title=d.name, subtitle=device_subtitle(d), use_markup=False)
                row.set_subtitle_selectable(bool(d.requested))
                for action in device_actions(d):
                    if action == "accept":
                        row.add_suffix(button(tr("Accept"), act, "accept", d))
                    elif action == "reject":
                        row.add_suffix(button(tr("Reject"), act, "reject", d))
                    elif action == "pair":
                        row.add_suffix(button(tr("Pair"), act, "pair", d))
                    elif action == "ring":
                        row.add_suffix(button(tr("Ring"), act, "ring", d))
                    elif action == "unpair":
                        row.add_suffix(button(tr("Unpair"), ask_unpair, d, destructive=True))
                dev_group.add(row)
                state["rows"].append(row)
        state["busy"] = False
        if not st["installed"]:
            install_row.set_subtitle(install_subtitle(None))
            install_btn.set_sensitive(False)
            bg(P.install_size, show_size)

    def show_size(info):
        if isinstance(info, Exception):
            info = {"error": str(info)}
        if state["st"] is not None:
            state["st"]["size"] = info
        install_row.set_subtitle(install_subtitle(info))
        install_btn.set_sensitive(not info.get("error") and bool(info.get("packages")))

    def refresh(*_a):
        bg(gather, show)

    def on_install(_b):
        info = (state["st"] or {}).get("size") or {}
        body = tr("KDE Connect comes from the software archive: {size} to download. A terminal "
                  "opens and asks for your password.").format(size=P.size_text(info.get("download", 0)))
        if info.get("download", 0) >= P.LARGE_DOWNLOAD:
            body += " " + tr("It is large because KDE Connect brings the KDE libraries it is made with.")

        def go():
            P.install_in_terminal()
            toast(page, tr("The installation started in the terminal. Come back here when it ends."))
        confirm(page, tr("Install KDE Connect?"), body, tr("Install"), go)

    def on_link(row, _p):
        if state["busy"]:
            return
        on = row.get_active()

        def done(res):
            ok, text = res if isinstance(res, tuple) else (False, str(res))
            toast(page, text)
            refresh()
        bg(P.turn_on if on else P.turn_off, done)

    def on_notes(row, _p):
        if state["busy"]:
            return
        on = row.get_active()
        bg(lambda: P.set_notifications(on),
           lambda ok: (None if ok is True else toast(page, tr("Choice not saved")), refresh()))

    def act(action, d):
        def work():
            if action == "accept":
                rc = P.run(P.busctl_device_call(d.id, "acceptPairing"))[0]
            elif action == "reject":
                rc = P.run(P.busctl_device_call(d.id, "cancelPairing"))[0]
            elif action == "pair":
                rc = P.run(P.cli_pair(d.id))[0]
            elif action == "ring":
                rc = P.run(P.cli_ring(d.id))[0]
            else:
                rc = P.run(P.cli_unpair(d.id))[0]
                if rc == 0:
                    P.forget_device(d.id)
            return rc == 0

        texts = {"accept": tr("Paired with {name}"), "reject": tr("Pairing with {name} refused"),
                 "pair": tr("Pairing asked: accept it on {name}"), "ring": tr("{name} is ringing"),
                 "unpair": tr("{name} unpaired")}

        def done(ok):
            toast(page, texts[action].format(name=d.name) if ok is True
                  else tr("That did not work: is {name} still connected?").format(name=d.name))
            refresh()
        bg(work, done)

    def ask_unpair(d):
        confirm(page, tr("Unpair {name}?").format(name=d.name),
                tr("To use it again, pair it again from the phone or from here."),
                tr("Unpair"), lambda: act("unpair", d), destructive=True)

    def on_search(_b):
        bg(lambda: P.run(P.cli_refresh()) if P.enabled() else None, lambda _r: refresh())

    def on_fix(_b):
        st = state["st"] or {}

        def done(res):
            ok, err = res if isinstance(res, tuple) else (False, str(res))
            toast(page, tr("Firewall fixed") if ok else err)
            refresh()
        bg(lambda: P.firewall("open" if st.get("enabled") else "close"), done)

    again.connect("clicked", refresh)
    install_btn.connect("clicked", on_install)
    link.connect("notify::active", on_link)
    notes.connect("notify::active", on_notes)
    search.connect("clicked", on_search)
    fw_fix.connect("clicked", on_fix)
    # shown again (back from the terminal that installed KDE Connect): read again
    page.connect("map", refresh)
    return page

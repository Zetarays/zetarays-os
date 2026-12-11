# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › Wi-Fi & Network › Share my connection (hotspot, system/hotspot.py).

A switch, then the network name, the password and a QR code that a phone
camera reads to join; "New password" replaces it. When the hotspot cannot
start, the switch says why (no access point mode, the internet arrives on
the same card, nothing to share). Everything is read when the page is shown,
in a thread; nothing runs while it is not.

The texts are pure functions (tested without GTK).
"""
from i18n import tr
from system import hotspot


def intro():
    return tr("Phones, tablets and other computers can use this computer's internet through Wi-Fi.")


def switch_subtitle(info, reason):
    if info and info.get("on"):
        return tr("On: devices can join “{name}”.").format(name=info.get("ssid") or "")
    if reason:
        return hotspot.reason_text(reason)
    return tr("Off")


def join_hint(qr):
    if qr:
        return tr("Point the phone camera at the code to join, or type the name and password.")
    return tr("On the other device, choose this network and type the password.")


def group():
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gdk, Gtk
    from ui.page_tools import bg, confirm, toast

    class HotspotGroup(Adw.PreferencesGroup):
        def __init__(self):
            super().__init__(title=tr("Share my connection"), description=intro())
            self._busy = False
            self._setting = False
            self.sw = Adw.SwitchRow(title=tr("Hotspot"), subtitle="…")
            self.sw.connect("notify::active", self._on_switch)
            self.add(self.sw)
            self.r_name = Adw.ActionRow(title=tr("Network name"), visible=False)
            self.r_name.set_subtitle_selectable(True)
            self.add(self.r_name)
            self.r_pw = Adw.ActionRow(title=tr("Password"), visible=False)
            self.r_pw.set_subtitle_selectable(True)
            renew = Gtk.Button(label=tr("New password"), valign=Gtk.Align.CENTER)
            renew.connect("clicked", lambda *_: self._renew())
            self.r_pw.add_suffix(renew)
            self.add(self.r_pw)
            self.qr = Gtk.Picture(can_shrink=True, visible=False, halign=Gtk.Align.CENTER,
                                  margin_top=12, margin_bottom=6)
            self.qr.set_size_request(200, 200)
            self.add(self.qr)
            self.hint = Gtk.Label(wrap=True, visible=False, css_classes=["dim-label"],
                                  justify=Gtk.Justification.CENTER)
            self.add(self.hint)
            self.connect("map", lambda *_: self.refresh())

        def refresh(self):
            def work():
                info = hotspot.status()
                reason = None if info["on"] else hotspot.can_start()[1]
                png = hotspot.qr_png(info["ssid"], info["password"]) if info["on"] and info["password"] else None
                return info, reason, png
            bg(work, self._show)

        def _show(self, res):
            if isinstance(res, Exception):
                return
            info, reason, png = res
            self.set_visible(reason != "no_wifi")
            self._setting = True
            self.sw.set_active(info["on"])
            self._setting = False
            self.sw.set_subtitle(switch_subtitle(info, reason))
            self.sw.set_sensitive(not self._busy and (info["on"] or reason is None))
            on = info["on"]
            self.r_name.set_visible(on)
            self.r_pw.set_visible(on)
            self.r_name.set_subtitle(info["ssid"])
            self.r_pw.set_subtitle(info["password"] or "—")
            if png:
                self.qr.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(png)))
            self.qr.set_visible(bool(on and png))
            self.hint.set_label(join_hint(bool(png)))
            self.hint.set_visible(on)

        def _on_switch(self, row, _p):
            if self._setting or self._busy:
                return
            self._work(row.get_active(), renew=False)

        def _renew(self):
            confirm(self, tr("New password?"),
                    tr("Devices already connected will have to join again with the new password."),
                    tr("New password"), lambda: self._work(True, renew=True))

        def _work(self, on, renew):
            self._busy = True
            self.sw.set_sensitive(False)
            self.sw.set_subtitle(tr("Starting…") if on else tr("Stopping…"))

            def work():
                if on:
                    return hotspot.start(renew=renew)
                return hotspot.stop(), None, None

            def done(res):
                self._busy = False
                if isinstance(res, Exception):
                    toast(self, str(res))
                elif on and not res[0]:
                    toast(self, hotspot.reason_text(res[1]))
                self.refresh()
            bg(work, done)

    return HotspotGroup()

# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › Screen Time (5.0): how long the computer and each app were used.

The numbers come from system/screentime.py (files written by processes that
already run: nothing new stays in memory). The page reads them when it is
shown. In guest mode it shows nothing of the owner's.

Pure and tested (tools/tests/test_family.py): chart_model(), today_rows(),
average().
"""
from __future__ import annotations

from i18n import tr

from system import screentime


def chart_model(days, day_name) -> list[dict]:
    """Bars of the chart: [{"label", "seconds", "fraction", "today"}];
    `days` is [(YYYY-MM-DD, seconds)] with today last."""
    top = max([s for _d, s in days] + [3600])
    hours = -(-top // 3600)                       # the scale: whole hours
    scale = hours * 3600
    out = []
    for i, (day, seconds) in enumerate(days):
        out.append({"label": day_name(day), "seconds": seconds, "fraction": seconds / scale,
                    "today": i == len(days) - 1})
    return out


def scale_hours(days) -> int:
    top = max([s for _d, s in days] + [3600])
    return -(-top // 3600)


def today_rows(apps: dict, names: dict, n: int = 8) -> list[dict]:
    """The most used apps of the day: name, time, share of the first one."""
    top = screentime.top_apps(apps, n)
    first = top[0][1] if top else 1
    return [{"name": names.get(c, c) or c, "seconds": s, "text": screentime.span(s),
             "fraction": s / first} for c, s in top]


def average(days) -> int:
    """Daily average over the days that have any use (today included)."""
    used = [s for _d, s in days if s > 0]
    return int(sum(used) / len(used)) if used else 0


def gather() -> dict:
    """Everything the page shows, read in a worker thread."""
    if screentime.guest_active():
        return {"guest": True}
    today = screentime.usage()
    days = screentime.week()
    names = screentime.app_names([c for c, _s in screentime.top_apps(today["apps"], 8)])
    return {"guest": False, "today": today, "week": days, "names": names,
            "enabled": screentime.enabled(), "required": screentime.required()}


def ScreenTimePage():  # noqa: N802 - zeta-settings builds pages by class name
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk

    from ui.page_tools import bg, confirm, toast

    page = Adw.PreferencesPage()
    state = {"rows": [], "chart": [], "hours": 1, "busy": False}

    def day_name(day):
        y, m, d = (int(x) for x in day.split("-"))
        return GLib.DateTime.new_local(y, m, d, 12, 0, 0).format("%a") or day[5:]

    today = Adw.PreferencesGroup(title=tr("Today"))
    page.add(today)
    total_row = Adw.ActionRow(title=tr("Time on the computer"))
    total_label = Gtk.Label(css_classes=["title-3"], valign=Gtk.Align.CENTER)
    total_row.add_suffix(total_label)
    today.add(total_row)

    week_group = Adw.PreferencesGroup(title=tr("Last 7 days"))
    page.add(week_group)
    area = Gtk.DrawingArea(content_height=170, hexpand=True, margin_top=8, margin_bottom=8)
    frame = Gtk.Frame(child=area, css_classes=["view"])
    week_group.add(frame)
    avg_row = Adw.ActionRow(title=tr("Daily average"))
    avg_label = Gtk.Label(valign=Gtk.Align.CENTER, css_classes=["dim-label"])
    avg_row.add_suffix(avg_label)
    week_group.add(avg_row)

    def draw(_a, cr, width, height):
        bars = state["chart"]
        if not bars:
            return
        fg = area.get_color()
        try:
            acc = Adw.StyleManager.get_default().get_accent_color_rgba()
        except (AttributeError, TypeError):      # libadwaita older than 1.6
            acc = None
        left, right, top, bottom = 40, 12, 18, 26
        w, h = max(1, width - left - right), max(1, height - top - bottom)
        cr.select_font_face("Sans")
        cr.set_font_size(11)
        # the scale: a line at the top, its hours on the left
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.15)
        cr.set_line_width(1)
        for y in (top, top + h / 2, top + h):
            cr.move_to(left, y + 0.5)
            cr.line_to(left + w, y + 0.5)
        cr.stroke()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.6)
        cr.move_to(4, top + 4)
        cr.show_text(tr("{n} h").format(n=state["hours"]))
        slot = w / len(bars)
        bar_w = min(36, slot * 0.6)
        for i, b in enumerate(bars):
            x = left + slot * i + (slot - bar_w) / 2
            bh = max(0.0, b["fraction"]) * h
            if bh > 0:
                if b["today"] and acc is not None:
                    cr.set_source_rgba(acc.red, acc.green, acc.blue, 1)
                else:
                    cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.45 if b["today"] else 0.3)
                r = min(6, bar_w / 2, bh)
                y0 = top + h - bh
                cr.new_sub_path()
                cr.arc(x + bar_w - r, y0 + r, r, -1.5708, 0)
                cr.line_to(x + bar_w, top + h)
                cr.line_to(x, top + h)
                cr.arc(x + r, y0 + r, r, 3.14159, 4.71239)
                cr.close_path()
                cr.fill()
            ext = cr.text_extents(b["label"])
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.9 if b["today"] else 0.6)
            cr.move_to(left + slot * i + (slot - ext.width) / 2, height - 8)
            cr.show_text(b["label"])
    area.set_draw_func(draw)

    settings = Adw.PreferencesGroup(
        title=tr("Recording"),
        description=tr("Screen time stays on this computer. It is never recorded in guest mode, "
                       "and only the last 35 days are kept. Locked, sleeping and idle time "
                       "(no input for five minutes) does not count."))
    page.add(settings)
    switch = Adw.SwitchRow(title=tr("Record screen time"))
    settings.add(switch)
    clear_row = Adw.ActionRow(title=tr("Clear the history"))
    clear_btn = Gtk.Button(label=tr("Clear…"), valign=Gtk.Align.CENTER, css_classes=["destructive-action"])
    clear_row.add_suffix(clear_btn)
    settings.add(clear_row)

    guest_group = Adw.PreferencesGroup(
        title=tr("Guest mode is on"),
        description=tr("Screen time is not recorded and not shown while guest mode is on."))
    page.add(guest_group)

    def fill(data):
        state["busy"] = False
        for row in state["rows"]:
            today.remove(row)
        state["rows"] = []
        if isinstance(data, Exception):
            data = {"guest": False, "today": {"total": 0, "apps": {}}, "week": [], "names": {},
                    "enabled": screentime.enabled()}
        guest = data.get("guest")
        guest_group.set_visible(bool(guest))
        for g in (today, week_group, settings):
            g.set_visible(not guest)
        if guest:
            return
        total_label.set_text(screentime.span(data["today"]["total"]))
        for r in today_rows(data["today"]["apps"], data["names"]):
            row = Adw.ActionRow(title=GLib.markup_escape_text(r["name"]), subtitle=r["text"])
            bar = Gtk.LevelBar(min_value=0, max_value=1, value=r["fraction"], valign=Gtk.Align.CENTER,
                               width_request=140)
            row.add_suffix(bar)
            today.add(row)
            state["rows"].append(row)
        if not data["today"]["apps"] and data.get("enabled"):
            row = Adw.ActionRow(title=tr("No app used for more than a minute yet today"))
            today.add(row)
            state["rows"].append(row)
        state["chart"] = chart_model(data["week"], day_name)
        state["hours"] = scale_hours(data["week"])
        area.queue_draw()
        avg_label.set_text(screentime.span(average(data["week"])))
        required = bool(data.get("required"))
        switch.handler_block_by_func(on_switch)
        switch.set_active(required or bool(data.get("enabled")))
        switch.handler_unblock_by_func(on_switch)
        switch.set_sensitive(not required)
        clear_btn.set_sensitive(not required)
        switch.set_subtitle(tr("Parental controls need it for the app time limits.") if required else "")

    def refresh(*_a):
        if state["busy"]:
            return
        state["busy"] = True
        bg(gather, fill)

    def on_switch(row, _p):
        on = row.get_active()
        if not screentime.set_enabled(on):
            toast(page, tr("Not changed"))
        else:
            toast(page, tr("Screen time is recorded") if on else tr("Screen time is no longer recorded"))

    switch.connect("notify::active", on_switch)

    def on_clear(*_a):
        def really():
            screentime.clear()
            toast(page, tr("The screen time history was cleared"))
            refresh()
        confirm(page, tr("Clear the screen time history?"),
                tr("Every recorded day is deleted from this computer."), tr("Clear"), really,
                destructive=True)

    clear_btn.connect("clicked", on_clear)
    page.connect("map", refresh)
    return page

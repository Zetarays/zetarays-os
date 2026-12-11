# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › Users › Parental controls (5.0): the dialog of one standard account.

Allowed hours per day, a daily limit, blocked apps and a family web filter.
Saved by /usr/libexec/zeta-family through pkexec (an administrator's
password); the rules and their enforcement are in system/family.py.
The dialog says plainly what each control cannot stop.

Pure and tested (tools/tests/test_family.py): times(), rules_from_form(),
form_from_rules(), system_apps(), status_text(), error_text(), warning_texts().
"""
from __future__ import annotations

import json
import os
import subprocess

from i18n import tr

from system import family as F

HELPER = F.HELPER
DEFAULT_SPAN = ("15:00", "19:00")


def day_names():
    return (tr("Monday"), tr("Tuesday"), tr("Wednesday"), tr("Thursday"), tr("Friday"),
            tr("Saturday"), tr("Sunday"))


def times(step: int = 15) -> list[str]:
    """"00:00", "00:15" ... "24:00"."""
    return [F.hm(m) for m in range(0, 24 * 60 + 1, step)]


def rules_from_form(form: dict) -> dict:
    """form = {"hours_on", "days": {day: (on, from, to)}, "limit", "apps", "dns"}."""
    hours = {}
    if form.get("hours_on"):
        for day in F.DAYS:
            on, a, b = form["days"].get(day, (False, "", ""))
            if on:
                hours[day] = [a, b]
    return {"hours": hours, "limit_minutes": int(form.get("limit") or 0),
            "apps": sorted(form.get("apps") or []), "dns": form.get("dns") or ""}


def form_from_rules(rules: dict | None) -> dict:
    rules = rules or {}
    hours = rules.get("hours") or {}
    days = {}
    for day in F.DAYS:
        span = hours.get(day)
        days[day] = (True, span[0], span[1]) if span else (not hours, DEFAULT_SPAN[0], DEFAULT_SPAN[1])
    return {"hours_on": bool(hours), "days": days, "limit": int(rules.get("limit_minutes") or 0),
            "apps": list(rules.get("apps") or []), "dns": rules.get("dns") or ""}


def system_apps(dirs=("/usr/share/applications", "/usr/local/share/applications",
                      "/var/lib/flatpak/exports/share/applications"), lang: str = "") -> list[tuple[str, str]]:
    """[(desktop id, name)] of the apps installed for everybody, by name."""
    seen, out = set(), []
    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            if not name.endswith(".desktop") or name[:-8] in seen or not F.valid_app_id(name[:-8]):
                continue
            try:
                with open(os.path.join(d, name), encoding="utf-8", errors="replace") as f:
                    fields = F._desktop_fields(f.read())
            except OSError:
                continue
            if fields.get("Type") != "Application" or fields.get("NoDisplay", "").lower() == "true" or \
                    fields.get("Hidden", "").lower() == "true" or not fields.get("Exec"):
                continue
            app_id = name[:-8]
            if app_id.startswith("zeta-") or app_id in ("zeta", "org.zetarays.settings"):
                continue                     # the system's own tools stay
            seen.add(app_id)
            out.append((app_id, fields.get("Name[%s]" % lang) or fields.get("Name") or app_id))
    return sorted(out, key=lambda x: x[1].lower())


def status_text(st: dict) -> str:
    from system import screentime
    if not st:
        return tr("No controls yet")
    used = screentime.span(st.get("used") or 0)
    if st.get("left") is not None:
        return tr("Today: {used} used, {left} left").format(used=used, left=screentime.span(st["left"]))
    return tr("Today: {used} used").format(used=used)


def error_text(code: str) -> str:
    return {
        "admin": tr("Parental controls are only for standard accounts, not for administrators."),
        "self": tr("You cannot set parental controls for yourself."),
        "user": tr("This account does not exist."),
        "rules": tr("Some values are not valid: check the hours (the end must come after the start)."),
        "root": tr("Not changed (password not given?)"),
    }.get(code, tr("Not changed"))


def warning_texts(warnings, refused, names) -> list[str]:
    out = []
    if "pam" in warnings or "group" in warnings:
        out.append(tr("The hours and the daily limit could not be switched on at login "
                      "(the login settings of the system were changed by hand)."))
    if "dns" in warnings:
        out.append(tr("The web filter could not be applied (is the firewall service running?)."))
    if refused:
        out.append(tr("These apps cannot be blocked reliably, so they were left open: {apps}.").format(
            apps=", ".join(names.get(a, a) for a in refused)))
    return out


def run_helper(args, payload=None, root=False):
    cmd = (["pkexec", HELPER] if root else [HELPER]) + list(args)
    try:
        r = subprocess.run(cmd, input=json.dumps(payload) if payload is not None else "",
                           capture_output=True, text=True, timeout=180)
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return {"ok": False, "error": "root"}


def open_dialog(parent, user: str, full_name: str = ""):
    """Show the parental controls of `user` over the Settings window."""
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from i18n import language
    from ui.page_tools import bg, toast

    who = full_name or user
    dlg = Adw.PreferencesDialog(title=tr("Parental controls for {name}").format(name=who), content_height=640)
    page = Adw.PreferencesPage()
    dlg.add(page)
    TIMES = times()
    DAY_NAMES = [n[:1].upper() + n[1:] for n in day_names()]
    widgets = {"days": {}, "apps": {}}

    # --- today
    now_group = Adw.PreferencesGroup(
        description=tr("Only for this standard account. The rules apply from its next login; "
                       "if it is logged in now, it gets five minutes before the new rules apply."))
    page.add(now_group)
    status_row = Adw.ActionRow(title=tr("Today"), subtitle=tr("Reading…"))
    now_group.add(status_row)

    # --- hours
    hours = Adw.PreferencesGroup(title=tr("Allowed hours"),
                                 description=tr("Outside these hours the account cannot log in, and it is "
                                                "logged out at the end (with a warning five minutes and one "
                                                "minute before)."))
    page.add(hours)
    hours_on = Adw.SwitchRow(title=tr("Only at certain hours"))
    hours.add(hours_on)

    def time_drop(value):
        dd = Gtk.DropDown.new_from_strings(TIMES)
        dd.set_valign(Gtk.Align.CENTER)
        dd.set_selected(TIMES.index(value) if value in TIMES else 0)
        return dd

    for i, day in enumerate(F.DAYS):
        row = Adw.ActionRow(title=DAY_NAMES[i])
        on = Gtk.Switch(valign=Gtk.Align.CENTER)
        a, b = time_drop(DEFAULT_SPAN[0]), time_drop(DEFAULT_SPAN[1])
        dash = Gtk.Label(label="–")
        for w in (a, dash, b, on):
            row.add_suffix(w)
        on.connect("notify::active", lambda s, _p, a=a, b=b: (a.set_sensitive(s.get_active()),
                                                              b.set_sensitive(s.get_active())))
        hours.add(row)
        widgets["days"][day] = (row, on, a, b)

    def hours_visible(*_a):
        for row, *_w in widgets["days"].values():
            row.set_visible(hours_on.get_active())
    hours_on.connect("notify::active", hours_visible)

    # --- daily limit
    limit_group = Adw.PreferencesGroup(title=tr("Daily limit"))
    page.add(limit_group)
    limit = Adw.SpinRow.new_with_range(0, F.MAX_LIMIT, 15)
    limit.set_title(tr("Minutes per day"))
    limit.set_subtitle(tr("0 means no limit. The time counts while the account is logged in, "
                          "also with the screen locked: log out to save it."))
    limit_group.add(limit)

    # --- apps
    apps_group = Adw.PreferencesGroup(
        title=tr("Blocked apps"),
        description=tr("A blocked app disappears from the menus of this account and its program "
                       "cannot be started by it. It does not stop the web version of the same "
                       "service in the browser, a portable copy brought on a USB stick or "
                       "downloaded, or a similar app. To block the internet as well, block the "
                       "browsers."))
    page.add(apps_group)
    apps_row = Adw.ExpanderRow(title=tr("Apps"), subtitle=tr("None blocked"))
    apps_group.add(apps_row)
    app_list = system_apps(lang=language())
    names = dict(app_list)
    for app_id, name in app_list:
        sw = Adw.SwitchRow(title=name)
        apps_row.add_row(sw)
        widgets["apps"][app_id] = sw

    def apps_count(*_a):
        n = sum(1 for sw in widgets["apps"].values() if sw.get_active())
        apps_row.set_subtitle(tr("None blocked") if not n else tr("Blocked: {n}").format(n=n))
    for sw in widgets["apps"].values():
        sw.connect("notify::active", apps_count)

    # --- web filter
    web = Adw.PreferencesGroup(
        title=tr("Web filter"),
        description=tr("The addresses this account looks up are asked to a family DNS service, which "
                       "refuses adult and dangerous sites. Only this account is filtered. It does not "
                       "work when a browser uses its own secure DNS, with a VPN, or on networks that "
                       "block outside DNS services."))
    page.add(web)
    keys = [""] + list(F.DNS)
    labels = [tr("Off")] + [F.DNS[k]["name"] for k in F.DNS]
    dns = Adw.ComboRow(title=tr("Family DNS service"), model=Gtk.StringList.new(labels))
    web.add(dns)
    resolver_row = Adw.ActionRow(
        title=tr("This computer asks addresses through systemd-resolved: the filter cannot tell "
                 "this account apart and does not work."), visible=False)
    resolver_row.add_css_class("warning")
    web.add(resolver_row)

    # --- buttons
    actions = Adw.PreferencesGroup()
    page.add(actions)
    box = Gtk.Box(spacing=12, halign=Gtk.Align.END, margin_top=6)
    remove = Gtk.Button(label=tr("Remove all controls"), css_classes=["destructive-action"])
    save = Gtk.Button(label=tr("Save"), css_classes=["suggested-action"])
    box.append(remove)
    box.append(save)
    actions.add(box)

    def set_form(form):
        hours_on.set_active(form["hours_on"])
        for day, (on_, a_, b_) in form["days"].items():
            _row, on, a, b = widgets["days"][day]
            on.set_active(on_)
            a.set_selected(TIMES.index(a_) if a_ in TIMES else 0)
            b.set_selected(TIMES.index(b_) if b_ in TIMES else len(TIMES) - 1)
            a.set_sensitive(on_)
            b.set_sensitive(on_)
        hours_visible()
        limit.set_value(form["limit"])
        for app_id, sw in widgets["apps"].items():
            sw.set_active(app_id in form["apps"])
        apps_count()
        dns.set_selected(keys.index(form["dns"]) if form["dns"] in keys else 0)

    def get_form():
        days = {}
        for day, (_row, on, a, b) in widgets["days"].items():
            days[day] = (on.get_active(), TIMES[a.get_selected()], TIMES[b.get_selected()])
        return {"hours_on": hours_on.get_active(), "days": days, "limit": int(limit.get_value()),
                "apps": [k for k, sw in widgets["apps"].items() if sw.get_active()],
                "dns": keys[dns.get_selected()] if dns.get_selected() < len(keys) else ""}

    def loaded(data):
        if isinstance(data, Exception) or not data.get("ok"):
            status_row.set_subtitle(tr("The current rules could not be read."))
            set_form(form_from_rules(None))
            return
        mine = next((u for u in data.get("users", []) if u.get("user") == user), None)
        status_row.set_subtitle(status_text(mine))
        set_form(form_from_rules(mine["rules"] if mine else None))
        resolver_row.set_visible(data.get("resolver") == "resolved")

    def done(res, what):
        save.set_sensitive(True)
        remove.set_sensitive(True)
        if isinstance(res, Exception) or not res.get("ok"):
            toast(parent, error_text("" if isinstance(res, Exception) else res.get("error", "")))
            return
        notes = warning_texts(res.get("warnings") or [], res.get("refused") or [], names)
        if notes:
            d = Adw.AlertDialog(heading=what, body="\n\n".join(notes))
            d.add_response("ok", tr("OK"))
            d.present(parent.get_root())
        else:
            toast(parent, what)
        dlg.close()

    def on_save(*_a):
        form = get_form()
        if form["hours_on"] and not any(on_ for on_, _a, _b in form["days"].values()):
            toast(parent, tr("Choose at least one day, or turn off the allowed hours."))
            return
        rules = rules_from_form(form)
        try:
            F.clean_rules(rules)
        except ValueError:
            toast(parent, error_text("rules"))
            return
        save.set_sensitive(False)
        bg(lambda: run_helper(["set", user], rules, root=True),
           lambda r: done(r, tr("Parental controls saved")))

    def on_remove(*_a):
        save.set_sensitive(False)
        remove.set_sensitive(False)
        bg(lambda: run_helper(["clear", user], root=True),
           lambda r: done(r, tr("Parental controls removed")))

    save.connect("clicked", on_save)
    remove.connect("clicked", on_remove)
    set_form(form_from_rules(None))
    bg(lambda: run_helper(["status", user]), loaded)
    dlg.present(parent.get_root())
    return dlg

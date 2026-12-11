# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › AI › Today's Facts: the town the weather is told
for and the news feeds ZETA reads (intelligence/sources/).

Both follow the switch "Search the web for current information" of the
group above: with it off nothing here goes online, and the rows are greyed
out. Finding a town asks the place-name service once, in a thread; the list
of feeds is only written to the settings, nothing is fetched from here.
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import language, tr  # noqa: E402
from intelligence import websearch  # noqa: E402
from intelligence.registry import load_settings, save_settings  # noqa: E402
from intelligence.sources import news, places, weather  # noqa: E402


def _lang():
    return "it" if language() == "it" else "en"


def build_group(toast, web_switch=None):
    """The "Today's Facts" group; toast(text) shows a confirmation.
    `web_switch`: the SwitchRow of the web lookup, to follow it."""
    g = Adw.PreferencesGroup(
        title=tr("Today's Facts"),
        description=tr("The weather, the news and the web pages you ask ZETA to read. What is sent: "
                       "the name of the town, its position rounded to about a kilometer, the addresses "
                       "of the feeds and of the pages. Never the chat, never your files."))

    # --- the town
    place_row = Adw.ActionRow(title=tr("Town for the weather"))
    forget = Gtk.Button(icon_name="edit-clear-symbolic", valign=Gtk.Align.CENTER,
                        tooltip_text=tr("Forget this town"), css_classes=["flat"])
    place_row.add_suffix(forget)
    entry = Adw.EntryRow(title=tr("Change the town (for example: Milan)"), show_apply_button=True)

    def show_place():
        place = places.load()
        place_row.set_subtitle(place.label() if place else
                               tr("Not chosen: ZETA asks the first time you ask about the weather"))
        forget.set_visible(place is not None)

    def find(_row):
        name = entry.get_text().strip()
        if not name:
            return
        entry.set_sensitive(False)

        def work():
            try:
                found = places.geocode(name, _lang())[0]
                places.save(found)
                result = tr("Weather for {place}").format(place=found.label())
            except places.PlaceError as e:
                result = str(e)
            except Exception as e:  # noqa: BLE001 - Settings must not stop for a lookup
                result = tr("Choice not saved: {error}").format(error=e)

            def done():
                entry.set_sensitive(True)
                entry.set_text("")
                show_place()
                toast(result)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    def forget_place(_b):
        places.forget()
        show_place()
    entry.connect("apply", find)
    forget.connect("clicked", forget_place)
    show_place()
    g.add(place_row)
    g.add(entry)

    # --- the feeds
    feeds_row = Adw.ExpanderRow(title=tr("News feeds"))
    rows = []

    def save(change):
        settings = load_settings()
        result = change(settings)
        try:
            save_settings(settings)
        except OSError as e:
            toast(tr("Choice not saved: {error}").format(error=e))
            return None
        return result

    def fill():
        for r in rows:
            feeds_row.remove(r)
        rows.clear()
        settings = load_settings()
        on = {f.url for f in news.chosen(settings, _lang())}
        for feed in news.all_feeds(settings):
            row = Adw.SwitchRow(title=feed.name, subtitle=feed.url, active=feed.url in on)
            row.connect("notify::active", lambda w, _p, url=feed.url: (
                save(lambda s: news.set_feed(s, url, w.get_active(), _lang())), count()))
            if feed.added:
                gone = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                                  tooltip_text=tr("Remove this feed"), css_classes=["flat"])
                gone.connect("clicked", lambda _b, url=feed.url: (
                    save(lambda s: news.remove_feed(s, url, _lang())), fill()))
                row.add_suffix(gone)
            feeds_row.add_row(row)
            rows.append(row)
        count()

    def count():
        names = [f.name for f in news.chosen(load_settings(), _lang())]
        feeds_row.set_subtitle(", ".join(names) if names else tr("None: ZETA has no news to read"))

    add = Adw.EntryRow(title=tr("Add a feed (the address of an RSS or Atom feed)"), show_apply_button=True)

    def add_feed(_row):
        url = add.get_text().strip()
        if not url:
            return
        feed = save(lambda s: news.add_feed(s, "", url, _lang()))
        if feed is None:
            toast(tr("That is not the address of a feed (it must start with http or https), or it "
                     "is already in the list."))
            return
        add.set_text("")
        fill()
        toast(tr("Added {name}").format(name=feed.name))
    add.connect("apply", add_feed)
    feeds_row.add_row(add)
    fill()
    g.add(feeds_row)

    # --- the credit the weather data license asks for
    g.add(Adw.ActionRow(title=weather.attribution(),
                        subtitle=tr("The weather service is free for personal use and its data is "
                                    "under the CC BY 4.0 license. The news belongs to its publishers: "
                                    "ZETA reads the feeds for you alone, like a feed reader.")))

    def follow(*_a):
        active = web_switch.get_active() if web_switch is not None else websearch.enabled(load_settings())
        for w in (place_row, entry, feeds_row):
            w.set_sensitive(active)
    if web_switch is not None:
        web_switch.connect("notify::active", follow)
    follow()
    return g

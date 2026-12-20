# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › AI: the local model, memory, current information,
language, behavior, voice.

ZETA uses only models that run on this computer (Ollama): there is no online
AI service to choose and no key to enter. Anything that may take more than a
moment (Ollama, downloads, the memory store) runs in a thread: the window
never stops to wait.
"""
import os
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import fmt_number, tr  # noqa: E402
from ui import memory_page  # noqa: E402
from ui import brain_group, gpu_settings  # noqa: E402
from intelligence import engines, models, ollama_manager as og, planner  # noqa: E402
from intelligence import resources, store, websearch  # noqa: E402
from intelligence import memory as M  # noqa: E402
from intelligence.memory import Memory  # noqa: E402
from intelligence.registry import (DEFAULT_SYSTEM, LOCAL, Registry,  # noqa: E402
                                   load_settings, save_settings)
from intelligence import brain  # noqa: E402
from ui.page_tools import bg as _in_thread  # noqa: E402


def _gb(x):
    return (fmt_number(x) + " GB") if x >= 0.1 else (fmt_number(x * 1000, 0) + " MB")


def _abilities(info):
    """What a model can do, for its row in Installed Models (from Ollama's
    /api/show; nothing is shown when Ollama could not say)."""
    if not info or info.get("source") != "ollama":
        return []
    out = []
    if info.get("context"):
        out.append(tr("context {n}K tokens").format(n=info["context"] // 1024))
    if info.get("tools"):
        out.append(tr("tools"))
    if info.get("thinking"):
        out.append(tr("reasoning"))
    if info.get("vision"):
        out.append(tr("images"))
    return out


def _size(n_bytes):
    """A file size: KB below a megabyte (a new memory store is ~70 KB)."""
    return fmt_number(n_bytes / 1e3, 0) + " KB" if n_bytes < 1e6 else _gb(n_bytes / 1e9)


class AIPage:
    def __init__(self, window):
        self.w = window
        self.reg = Registry()
        self.page = Adw.PreferencesPage()
        self.page.add(brain_group.build_group(self.toast))
        self._choice_group()
        self._engine_group()
        self.page.add(gpu_settings.build_group(self.toast))
        self._ollama_group()
        self._vision_group()
        self._computer_group()
        self._semantic_group()
        self._memory_group()
        self._web_group()
        self._encyclopedia_group()
        self._language_group()
        self._behavior_group()
        self._voice_group()
        self._moments_group()
        self._history_group()

    def _history_group(self):
        """What ZETA did on this computer (agent/agent.py writes every action,
        passwords hidden, to ~/.local/share/zeta/actions.log): the latest
        first, with the result."""
        import json
        import os
        log = os.path.expanduser("~/.local/share/zeta/actions.log")
        g = Adw.PreferencesGroup(title=tr("What ZETA did"),
                                 description=tr("Every action ZETA ran on this computer, newest first. "
                                                "Actions that change the system always ask first."))
        try:
            with open(log, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-40:]
        except OSError:
            lines = []
        shown = 0
        for line in reversed(lines):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            title = "%s %s" % ("✓" if e.get("ok") else "✗", e.get("action", "?"))
            row = Adw.ActionRow(title=GLib.markup_escape_text(title),
                                subtitle=GLib.markup_escape_text("%s · %s" % (
                                    str(e.get("t", ""))[:16].replace("T", " "), str(e.get("outcome", ""))[:160])))
            g.add(row)
            shown += 1
        if not shown:
            g.add(Adw.ActionRow(title=tr("No action yet.")))
        self.page.add(g)

    def _voice_group(self):
        """Settings › AI › Voice (ui/voice_settings.py, owned by the voice)."""
        try:
            from ui import voice_settings
            self.page.add(voice_settings.build_group(self.toast))
            self.page.add(voice_settings.build_wake_group(self.toast))
        except Exception as e:  # noqa: BLE001 - the voice section must not bring the page down
            print("ai_page: voice section: %s" % e)

    def _moments_group(self):
        """Settings › AI › ZETA speaks first (ui/moments_settings.py, 5.1)."""
        try:
            from ui import moments_settings
            self.page.add(moments_settings.build_group(self.toast))
        except Exception as e:  # noqa: BLE001 - this section must not bring the page down
            print("ai_page: moments section: %s" % e)

    def _vision_group(self):
        """Settings › AI › Let ZETA see (ui/vision_settings.py, 5.0)."""
        try:
            from ui import vision_settings
            self.page.add(vision_settings.build_group(self.toast))
        except Exception as e:  # noqa: BLE001 - the optional model must not bring the page down
            print("ai_page: vision section: %s" % e)

    def _computer_group(self):
        """Settings › AI › ZETA uses the computer (ui/computer_use_group.py, 6.0)."""
        try:
            from ui import computer_use_group
            self.page.add(computer_use_group.build_group(self.toast, self._download_model))
        except Exception as e:  # noqa: BLE001 - this section must not bring the page down
            print("ai_page: computer section: %s" % e)

    def _semantic_group(self):
        """Settings › AI › Search by meaning (ui/semantic_settings.py, 5.0)."""
        try:
            from ui import semantic_settings
            self.page.add(semantic_settings.build_group(self.toast))
        except Exception as e:  # noqa: BLE001 - the optional model must not bring the page down
            print("ai_page: semantic section: %s" % e)

    def _encyclopedia_group(self):
        """Settings › AI › Offline Encyclopedia (ui/encyclopedia_group.py, 6.0)."""
        try:
            from ui import encyclopedia_group
            self.page.add(encyclopedia_group.build_group(self.toast))
        except Exception as e:  # noqa: BLE001 - this section must not bring the page down
            print("ai_page: encyclopedia section: %s" % e)

    def toast(self, t):
        self.w.toast(t)

    # --- options saved in intelligence.json ---------------------------------
    def _option(self, pid, key, default):
        return self.reg.settings.get("providers", {}).get(pid, {}).get(key, default)

    def _save_option(self, pid, key, value):
        self.reg.set_option(pid, key, value)

    # --- which intelligence -------------------------------------------------
    def _choice_group(self):
        g = Adw.PreferencesGroup(
            title=tr("Intelligence"),
            description=tr("ZETA answers only with models that run on this computer. Your questions, "
                           "memories and voice never go to an online AI service."))
        self.effective_row = Adw.ActionRow(title=tr("In use now"), subtitle="…")
        g.add(self.effective_row)
        m = models.machine()
        profile = (tr("low-power processor ({cpu})").format(cpu=m.cpu or "?") if m.profile == "low-power"
                   else tr("{gb} GB of RAM").format(gb=fmt_number(m.ram_gb, 0)))
        row = Adw.ActionRow(title=tr("Chosen for this computer"),
                            subtitle=tr("{profile}: {models}").format(
                                profile=profile, models=", ".join(models.preferred())))
        row.set_subtitle_lines(0)
        g.add(row)
        # the first choice for this computer, why, and its speed measured here;
        # downloaded only if the user asks (size, disk and memory are checked)
        self.recommend_row = Adw.ActionRow(title=tr("Recommended for this computer"), visible=False)
        self.recommend_row.set_subtitle_lines(0)
        self.recommend_get = Gtk.Button(label=tr("Download"), valign=Gtk.Align.CENTER,
                                        css_classes=["suggested-action"])
        self.recommend_get.connect("clicked", lambda _b: self._download_recommended())
        self.recommend_row.add_suffix(self.recommend_get)
        g.add(self.recommend_row)
        self.page.add(g)
        self._update_effective()
        _in_thread(self._recommendation, self._show_recommendation)

    @staticmethod
    def _recommendation():
        rec = models.recommendation()
        return og.models(), rec, brain.fits(rec["model"])

    def _show_recommendation(self, result):
        if isinstance(result, Exception) or not og.installed():
            return
        installed, rec, fits = result
        self._recommended = rec["model"]
        missing = not models.installed_as(rec["model"], [m["name"] for m in installed])
        if missing and not fits:
            # a 4 GB computer: the model would not fit in memory (brain.fits), and
            # ZETA's Brain above already says so; no "Download" for it here (VM-B)
            self.recommend_row.set_visible(False)
            return
        text = tr("{model}: {why}").format(model=rec["model"], why=rec["why"])
        level = tr("AI level for this computer: {level}").format(level=rec["level_name"]) \
            if rec.get("level_name") else ""
        self.recommend_row.set_subtitle("\n".join(filter(None, (level, text, rec["measured"]))))
        self.recommend_get.set_visible(missing)
        self.recommend_row.set_visible(True)

    def _download_recommended(self):
        self._download_model(getattr(self, "_recommended", ""))

    def _download_model(self, name):
        if name:
            self.o_download.set_text(name)
            self._o_download(self.o_download)

    def _update_effective(self):
        def job():
            reg = Registry()
            p = reg.resolve_default()
            engine, _why = reg.engine()
            text = tr("{name} · model {model}").format(name=engines.label(engine),
                                                       model=p._model() or tr("default"))
            chosen = p.config.model
            if models.stale_choice(chosen, getattr(p, "_last_tags", None) or {}):
                # e.g. granite4:micro-h chosen in 2.5, not in the 3.0 image
                text += "\n" + tr("{model}, chosen earlier, is not installed: ZETA uses the "
                                   "best installed model instead.").format(model=chosen)
            return text
        _in_thread(job, lambda r: self.effective_row.set_subtitle(
            r if isinstance(r, str) else tr("can't be determined")))

    # --- ZETA CORE: the engine, the plan, the check-up ------------------------
    def _engine_group(self):
        g = Adw.PreferencesGroup(
            title="ZETA CORE",
            description=tr("The engine that runs the local model. Automatic chooses the best one "
                           "for this computer; the models stay the ones installed with Ollama."))
        self._engine_ids = list(engines.CHOICES)
        self.engine_row = Adw.ComboRow(
            title=tr("Engine"),
            model=Gtk.StringList.new([engines.label(e) for e in self._engine_ids]))
        self.engine_row.set_subtitle_lines(0)
        self.engine_row.set_selected(self._engine_ids.index(engines.choice(self.reg.settings)))
        self.engine_row.connect("notify::selected", self._engine_changed)
        g.add(self.engine_row)

        self.plan_row = Adw.ExpanderRow(title=tr("Plan for this computer"), subtitle="…")
        self.plan_row.set_subtitle_lines(0)
        self._plan_lines = []
        g.add(self.plan_row)

        self.doctor_row = Adw.ExpanderRow(
            title=tr("Check-up"),
            subtitle=tr("Checks the engine, the model file, the memory and the speed, with a "
                        "fix for every problem"))
        self.doctor_row.set_subtitle_lines(0)
        self._doctor_lines = []
        self.doctor_button = Gtk.Button(label=tr("Check"), valign=Gtk.Align.CENTER)
        self.doctor_button.connect("clicked", self._run_doctor)
        self.doctor_row.add_suffix(self.doctor_button)
        g.add(self.doctor_row)
        self.page.add(g)
        self._engine_refresh()

    def _engine_changed(self, row, _p):
        new = self._engine_ids[row.get_selected()]
        if new == engines.choice(self.reg.settings):
            return
        self.reg.set_engine(new)
        row.set_sensitive(False)

        def job():
            # one model in memory: the engine that stops answering frees its RAM
            # now (the new one loads with the next question)
            engine, _why = engines.resolve(Registry().settings)
            og.free_others(engine)
            return engine

        def done(r):
            row.set_sensitive(True)
            if isinstance(r, str):
                self.toast(tr("{engine} answers from the next question").format(
                    engine=engines.label(r)))
            self._engine_refresh()
            self._update_effective()
            self._o_refresh()
            self._o_ram_refresh()
        _in_thread(job, done)

    def _engine_refresh(self):
        self.plan_row.set_subtitle(tr("calculating…"))

        def job():
            return planner.plan(measure=True)

        def done(p):
            for r in self._plan_lines:
                self.plan_row.remove(r)
            self._plan_lines = []
            if isinstance(p, Exception):
                self.plan_row.set_subtitle(tr("can't be determined"))
                self.engine_row.set_subtitle("")
                return
            engine = p["engine"]
            chosen = engines.choice(Registry().settings)
            why = p.get("engine_why", "") if chosen not in (engines.AUTO, engine) else ""
            sub = tr("In use: {engine}").format(engine=engines.label(engine))
            if why:
                sub += "\n" + why
            self.engine_row.set_subtitle(sub)
            est = p.get("estimate") or {}
            self.plan_row.set_subtitle(
                tr("Speed: {speed}, {source}.").format(speed=planner.speed_words(est["tok_s"]),
                                                       source=planner._source_words(est.get("source", "")))
                if est.get("tok_s") else tr("no model installed"))
            for line in p.get("reasons") or []:
                r = Adw.ActionRow(subtitle=line)
                r.set_subtitle_lines(0)
                r.add_css_class("property")
                self.plan_row.add_row(r)
                self._plan_lines.append(r)
        _in_thread(job, done)

    def _run_doctor(self, b):
        b.set_sensitive(False)
        self.doctor_row.set_subtitle(tr("checking…"))

        def done(checks):
            b.set_sensitive(True)
            for r in self._doctor_lines:
                self.doctor_row.remove(r)
            self._doctor_lines = []
            if isinstance(checks, Exception):
                self.doctor_row.set_subtitle(tr("Error: {error}").format(error=checks))
                return
            bad = [c for c in checks if c["ok"] is False]
            warn = [c for c in checks if c["ok"] is None]
            self.doctor_row.set_subtitle(
                tr("Everything is in order.") if not bad and not warn else
                tr("Problems: {bad} · warnings: {warn}").format(bad=len(bad), warn=len(warn)))
            for c in checks:
                mark = "✓" if c["ok"] else ("⚠" if c["ok"] is None else "✗")
                text = c["detail"] + (("\n→ " + c["fix"]) if c.get("fix") and not c["ok"] else "")
                r = Adw.ActionRow(title="%s %s" % (mark, c["title"]), subtitle=text)
                r.set_subtitle_lines(0)
                self.doctor_row.add_row(r)
                self._doctor_lines.append(r)
            self.doctor_row.set_expanded(True)
        _in_thread(planner.doctor, done)

    # --- Ollama -------------------------------------------------------------
    def _ollama_group(self):
        g = Adw.PreferencesGroup(title=tr("Local Model · Ollama"),
                                 description=tr("Free and private: your questions stay on this "
                                                "computer, and it works without internet."))
        self.o_ram = Adw.ActionRow(title=tr("Memory"), subtitle="…")
        g.add(self.o_ram)
        self._o_ram_refresh()
        self.o_state = Adw.ActionRow(title=tr("Status"), subtitle=tr("checking…"))
        self.o_start = Gtk.Button(valign=Gtk.Align.CENTER, sensitive=False)
        self._o_active = False
        self.o_start.connect("clicked", self._o_start_stop)
        self.o_free_memory = Gtk.Button(label=tr("Free Memory"), valign=Gtk.Align.CENTER,
                                   tooltip_text=tr("Unloads the model from memory: it stays installed "
                                                   "and reloads with the next question"))
        self.o_free_memory.connect("clicked", self._o_free_memory)
        self.o_state.add_suffix(self.o_free_memory)
        self.o_state.add_suffix(self.o_start)
        g.add(self.o_state)

        self.ollama_models = Adw.ExpanderRow(title=tr("Installed Models"), subtitle="…")
        g.add(self.ollama_models)
        self._model_rows = []

        self.o_download = Adw.EntryRow(title=tr("Download a model (e.g. {models})").format(
                                          models=", ".join(models.preferred())),
                                      show_apply_button=True)
        self.o_download.connect("apply", self._o_download)
        g.add(self.o_download)
        self.o_progress_row = Adw.ActionRow(title=tr("Download"), visible=False)
        self.o_prog = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True, show_text=True)
        self.o_stop_dl = Gtk.Button(label=tr("Cancel"), valign=Gtk.Align.CENTER)
        self.o_stop_dl.connect("clicked", lambda *_: setattr(self, "_dl_stopped", True))
        self.o_progress_row.add_suffix(self.o_prog)
        self.o_progress_row.add_suffix(self.o_stop_dl)
        g.add(self.o_progress_row)

        g.add(self._options(LOCAL))
        test = Adw.ActionRow(title=tr("Test"), subtitle=tr("Checks the service, the model and the memory"))
        self._test_button(test, LOCAL)
        g.add(test)
        self.page.add(g)
        self._o_refresh()

    def _o_refresh(self):
        def job():
            installed = og.models()
            # what each model can do, as Ollama reports it (/api/show)
            info = {m["name"]: models.model_info(m["name"]) for m in installed}
            return {"inst": og.installed(), "active": og.service_active(), "ver": og.version(),
                    "models": installed, "info": info, "loaded": og.loaded_models(),
                    "res": og.process_resources()}

        def done(d):
            if isinstance(d, Exception):
                self.o_state.set_subtitle(tr("Error: {error}").format(error=d))
                return
            if not d["inst"]:
                self.o_state.set_subtitle(tr("Ollama isn't installed"))
                self.o_start.set_visible(False)
                self.o_free_memory.set_visible(False)
                return
            self.o_start.set_sensitive(True)
            self._o_active = bool(d["active"])
            self.o_start.set_label(tr("Stop") if d["active"] else tr("Start"))
            if d["active"]:
                # where it runs, from Ollama's own figures: "CPU" unless
                # video memory is really used (ollama_manager.processor)
                loaded = ", ".join("%s (%s, %s)" % (m["name"], _gb(m["gb"]), m["processor"])
                                   for m in d["loaded"])
                self.o_state.set_subtitle(
                    tr("Running · version {version} · {loaded} · processes: {ram} of RAM").format(
                        version=d["ver"] or "?",
                        loaded=(tr("in memory: {models}").format(models=loaded) if loaded
                                else tr("no model in memory")),
                        ram=_gb(d["res"]["ram_gb"])))
            else:
                self.o_state.set_subtitle(tr("Stopped: start it to use ZETA"))
            self.o_free_memory.set_sensitive(bool(d["loaded"]))
            self._o_models(d["models"], d.get("info") or {})
        _in_thread(job, done)

    def _o_models(self, models_, info=None):
        for r in self._model_rows:
            self.ollama_models.remove(r)
        self._model_rows = []
        # a chosen model that is not installed any more gives way to the best
        # installed one (models.resolve), as ZETA itself does
        in_use = models.resolve(self._option(LOCAL, "model", ""), {m["name"]: m["gb"] for m in models_})
        self.ollama_models.set_subtitle(tr("{n} · in use: {model}").format(n=len(models_), model=in_use)
                                        if models_ else tr("none: download one below"))
        for m in models_:
            r = Adw.ActionRow(title=m["name"], subtitle=" · ".join(
                [_gb(m["gb"]), ("%s %s" % (m["parameters"] or "", m["quantization"] or "")).strip()]
                + _abilities((info or {}).get(m["name"]))))
            if m["name"] == in_use:
                r.add_suffix(Gtk.Label(label=tr("In Use"), css_classes=["dim-label"], valign=Gtk.Align.CENTER))
            elif not models.is_embedding(m["name"]):     # a search model can't chat
                use = Gtk.Button(label=tr("Use"), valign=Gtk.Align.CENTER)
                use.connect("clicked", lambda _b, n=m["name"]: self._o_use(n))
                r.add_suffix(use)
            remove_btn = Gtk.Button(icon_name="edit-delete-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text=tr("Remove the model"), css_classes=["flat"])
            remove_btn.connect("clicked", lambda _b, n=m["name"]: self._ollama_remove(n))
            r.add_suffix(remove_btn)
            self.ollama_models.add_row(r)
            self._model_rows.append(r)

    def _o_use(self, name):
        self._save_option(LOCAL, "model", name)
        self.toast(tr("ZETA will use the model {name}").format(name=name))
        self._o_refresh()
        self._update_effective()

    def _ollama_remove(self, name):
        d = Adw.AlertDialog(heading=tr("Remove {name}?").format(name=name),
                            body=tr("The model will be deleted from disk. You can download it again."))
        d.add_response("no", tr("Cancel"))
        d.add_response("yes", tr("Remove"))
        d.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)

        def answer(_d, r):
            if r != "yes":
                return
            def done(res):
                ok, msg = res if isinstance(res, tuple) else (False, str(res))
                self.toast(msg)
                if ok and self._option(LOCAL, "model", "") == name:
                    self._save_option(LOCAL, "model", "")
                self._o_refresh()
            _in_thread(lambda: og.remove(name), done)
        d.connect("response", answer)
        d.present(self.w)

    def _o_download(self, line):
        name = line.get_text().strip()
        if not name:
            return
        self._dl_stopped = False
        line.set_sensitive(False)
        self.o_progress_row.set_visible(True)
        self.o_progress_row.set_title(tr("Downloading {name}").format(name=name))
        self.o_prog.set_fraction(0)
        self.o_prog.set_text(tr("starting…"))

        def progress(text, fraction):
            def ui():
                self.o_prog.set_text(text[:60])
                if fraction is not None:
                    self.o_prog.set_fraction(fraction)
                else:
                    self.o_prog.pulse()
                return False
            GLib.idle_add(ui)

        def done(res):
            ok, msg = res if isinstance(res, tuple) else (False, str(res))
            line.set_sensitive(True)
            self.o_progress_row.set_visible(False)
            if ok:
                line.set_text("")
            self.toast(msg)
            self._o_refresh()
        _in_thread(lambda: og.download(name, progress, lambda: self._dl_stopped), done)

    def _o_start_stop(self, b):
        operation = "stop" if self._o_active else "start"
        b.set_sensitive(False)

        def done(res):
            ok, msg = res if isinstance(res, tuple) else (False, str(res))
            self.toast(msg)
            GLib.timeout_add(1500, lambda: (self._o_refresh(), self._update_effective(), False)[2])
        _in_thread(lambda: og.service(operation), done)

    def _o_free_memory(self, b):
        b.set_sensitive(False)
        _in_thread(og.free_memory, lambda n: (self.toast(tr("Memory freed") if n else
                                                           tr("No model in memory")),
                                                 self._o_refresh()))

    # --- common options (temperature, length, timeout, streaming) -----------
    def _options(self, pid):
        """Option rows of the local model."""
        e = Adw.ExpanderRow(title=tr("Advanced Options"),
                            subtitle=tr("Temperature, length, timeout, context, streaming"))

        def spin(title, below, key, default, minimum, maximum, step, digits=0):
            r = Adw.SpinRow.new_with_range(minimum, maximum, step)
            r.set_title(title)
            r.set_subtitle(below)
            r.set_digits(digits)
            r.set_value(float(self._option(pid, key, default) or default))
            r.connect("notify::value", lambda s, _p: self._save_option(
                pid, key, round(s.get_value(), digits) if digits else int(s.get_value())))
            e.add_row(r)

        spin(tr("Temperature"), tr("0 = precise, repeatable answers; 1 and above = more creative"),
             "temperature", 0.7, 0.0, 2.0, 0.1, 1)
        spin(tr("Maximum Reply Length"), tr("in tokens (about 3/4 of a word each); chosen for "
                                            "this computer: {n}").format(n=models.reply_tokens()),
             "max_tokens", models.reply_tokens(), 16, 32768, 16)
        spin(tr("Maximum Wait Time"), tr("seconds for the whole reply; 0 = default (5 minutes)"),
             "timeout", 0, 0, 900, 5)
        spin(tr("Context"), tr("conversation tokens the model remembers; 0 = chosen for this "
             "computer ({n}). Larger = more memory used").format(n=models.context_size()),
             "context", 0, 0, 131072, 512)
        s = Adw.SwitchRow(title=tr("Streaming"), subtitle=tr("The reply appears as it's written"))
        s.set_active(bool(self._option(pid, "stream", True)))
        s.connect("notify::active", lambda w, _p: self._save_option(pid, "stream", w.get_active()))
        e.add_row(s)
        return e

    def _test_button(self, line, pid):
        b = Gtk.Button(label=tr("Test"), valign=Gtk.Align.CENTER)

        def test(btn):
            btn.set_sensitive(False)
            line.set_subtitle(tr("testing…"))

            def done(res):
                ok, msg = res if isinstance(res, tuple) else (False, str(res))
                btn.set_sensitive(True)
                line.set_subtitle(("✓ " if ok else "✗ ") + msg)
            _in_thread(lambda: Registry().test(pid), done)
        b.connect("clicked", test)
        line.add_suffix(b)

    def _o_ram_refresh(self):
        def job():
            from intelligence.providers.ollama import OllamaProvider
            prov = Registry().get("ollama")         # ZETA CORE and Colibri are OllamaProviders too
            need = prov._model_gb() if isinstance(prov, OllamaProvider) else 0.0
            loaded = isinstance(prov, OllamaProvider) and prov._already_loaded()
            return resources.plan(need), need, og.service_settings(), loaded

        def done(r):
            if isinstance(r, Exception):
                self.o_ram.set_subtitle(tr("can't be determined"))
                return
            p, need, service, loaded = r
            text = tr("{total} GB of RAM, {free} GB free; the model needs about {need} GB. "
                      "Kept in memory {keep} after the last question.").format(
                total=fmt_number(p["nominal_gb"], 0), free=fmt_number(p["available_gb"]),
                need=fmt_number(need or resources.MODEL_GB), keep=p["keep_alive"])
            if service.get("memory_max_gb"):
                # the limit of ollama.service for this memory tier (zeta-ai-tier)
                text += "\n" + tr("The AI service may use at most {limit} GB, so that the "
                                   "desktop stays responsive.").format(
                    limit=fmt_number(service["memory_max_gb"]))
            if p["advice"]:
                text += "\n" + p["advice"]         # about the RAM of this computer
            elif loaded:
                # the free memory is low because the model itself is in it: no
                # warning («not enough memory» while ZETA was answering, 9 Dec)
                text += "\n" + tr("The model is loaded in memory now.")
            elif not p["can_load"]:
                text += "\n" + resources.memory_reason(need)
            self.o_ram.set_subtitle(text)
            self.o_ram.set_subtitle_lines(0)
        _in_thread(job, done)

    # --- memory -------------------------------------------------------------
    def _memory_group(self):
        """What ZETA remembers: the conversation (for how long), the long-term
        memories (their own page, ui/memory_page.py), export and clear."""
        mem = Memory()
        g = Adw.PreferencesGroup(
            title=tr("Memory"),
            description=tr("What ZETA remembers stays on this computer, in a file only you can read."))
        conv = Adw.SwitchRow(title=tr("Remember the conversation"),
                             subtitle=tr("The latest messages help ZETA follow what you are saying"))
        conv.set_active(mem.enabled)
        conv.connect("notify::active", lambda w, _p: Memory().set_enabled(w.get_active()))
        g.add(conv)

        days = list(store.RETENTION_CHOICES)
        labels = [tr("1 day"), tr("7 days"), tr("30 days"), tr("90 days"), tr("1 year")]
        keep = Adw.ComboRow(title=tr("Keep the conversation for"), model=Gtk.StringList.new(labels))
        keep.set_selected(days.index(mem.retention_days))

        def set_days(r, _p):
            i = r.get_selected()
            if 0 <= i < len(days):
                _in_thread(lambda: Memory().set_retention(days[i]),
                           lambda res: (self.toast(tr("Saved")), self._memory_refresh()))
        keep.connect("notify::selected", set_days)
        g.add(keep)

        lt = Adw.SwitchRow(title=tr("Long-term memory"),
                           subtitle=tr("Each question gets only the memories that match it"))
        lt.set_active(mem.long_term)
        lt.connect("notify::active", lambda w, _p: Memory().set_long_term(w.get_active()))
        g.add(lt)

        # 5.0 every memory, the name, "Remember by herself": their own page
        self.facts_row = Adw.ActionRow(title=tr("What I know about you"), subtitle="…", activatable=True)
        self.facts_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self.facts_row.connect("activated", lambda _r: memory_page.present(self.w, self._memory_refresh))
        g.add(self.facts_row)

        self.memory_size = Adw.ActionRow(title=tr("Stored"), subtitle="…")
        export = Gtk.Button(label=tr("Export"), valign=Gtk.Align.CENTER,
                            tooltip_text=tr("Saves everything ZETA remembers in Documents, as a JSON file"))
        export.connect("clicked", self._memory_export)
        clear = Gtk.Button(label=tr("Clear…"), valign=Gtk.Align.CENTER, css_classes=["destructive-action"])
        clear.connect("clicked", self._memory_clear)
        self.memory_size.add_suffix(export)
        self.memory_size.add_suffix(clear)
        g.add(self.memory_size)
        self.page.add(g)
        self._memory_refresh()

    def _memory_refresh(self):
        def job():
            return store.list_facts(), store.stats()

        def done(r):
            if isinstance(r, Exception):
                self.memory_size.set_subtitle(tr("Error: {error}").format(error=r))
                return
            facts, st = r
            self.facts_row.set_subtitle(memory_page.summary(facts, M.said_name()[0]))
            self.memory_size.set_subtitle(
                tr("{turns} messages, {facts} memories, {sources} saved sources · {size}").format(
                    turns=st["turns"], facts=st["facts"], sources=st["knowledge"],
                    size=_size(st["bytes"])))
        _in_thread(job, done)

    def _memory_export(self, _b):
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS) or os.path.expanduser("~")
        dest = os.path.join(folder, "zeta-memory-%s.json" % time.strftime("%Y-%m-%d-%H%M"))
        _in_thread(lambda: store.export(dest), lambda ok: self.toast(
            tr("Saved in {path}").format(path=dest) if ok is True else tr("Not saved")))

    def _memory_clear(self, _b):
        d = Adw.AlertDialog(heading=tr("Clear ZETA's memory?"),
                            body=tr("The conversation is always cleared. “Everything” also removes "
                                    "the memories you asked ZETA to keep and the saved web sources."))
        d.add_response("no", tr("Cancel"))
        d.add_response("conversation", tr("Conversation"))
        d.add_response("everything", tr("Everything"))
        d.set_response_appearance("everything", Adw.ResponseAppearance.DESTRUCTIVE)

        def answer(_d, r):
            if r in ("conversation", "everything"):
                _in_thread(lambda: store.clear(r), lambda _x: (self.toast(tr("Memory cleared")),
                                                                self._memory_refresh()))
        d.connect("response", answer)
        d.present(self.w)

    # --- current information from the web ----------------------------------
    def _web_group(self):
        s = load_settings()
        g = Adw.PreferencesGroup(
            title=tr("Current Information"),
            description=tr("A model only knows the world up to its training date. For questions "
                           "about current facts (office holders, news, prices, versions, weather, "
                           "results) ZETA can look up public sources first, and shows them under "
                           "the answer."))
        on = Adw.SwitchRow(title=tr("Search the web for current information"),
                           subtitle=tr("Only the question, shortened, goes to the public sources "
                                       "named under the answer (Wikipedia, Wikidata, Wiktionary, "
                                       "Open Library and others): never the chat, never your files."))
        on.set_active(websearch.enabled(s))
        ddg = Adw.SwitchRow(title=tr("Also ask DuckDuckGo"),
                            subtitle=tr("Instant answers (api.duckduckgo.com): the shortened "
                                        "question is sent there too."))
        ddg.set_active(bool(s.get(websearch.SETTING_DDG)))
        ddg.set_sensitive(on.get_active())

        def save(key, value):
            st = load_settings()
            st[key] = value
            if key == websearch.SETTING_ENABLED and value:
                st.pop(websearch.SETTING_DECLINED, None)
            try:
                save_settings(st)
            except OSError as e:
                self.toast(tr("Choice not saved: {error}").format(error=e))
                return
            self.reg.settings = st

        def toggled(w, _p):
            save(websearch.SETTING_ENABLED, w.get_active())
            ddg.set_sensitive(w.get_active())
        on.connect("notify::active", toggled)
        ddg.connect("notify::active", lambda w, _p: save(websearch.SETTING_DDG, w.get_active()))
        g.add(on)
        g.add(ddg)
        self.page.add(g)
        # 5.0 the town for the weather and the news feeds (ui/today_facts.py)
        try:
            from ui import today_facts
            self.page.add(today_facts.build_group(self.toast, on))
        except Exception as e:  # noqa: BLE001 - this section must not bring the page down
            print("ai_page: today's facts section: %s" % e)

    # --- language of the replies --------------------------------------------
    def _language_group(self):
        """ZETA answers in the language the user writes or speaks in (the
        system language when that is unclear), or always in the system
        language chosen in Language & Region."""
        from i18n import system_language
        from intelligence.registry import REPLY_LANGUAGE, language_label
        g = Adw.PreferencesGroup(title=tr("Language"))
        system_name = language_label(system_language())
        modes = ["auto", "system"]
        row = Adw.ComboRow(
            title=tr("Reply language"),
            model=Gtk.StringList.new([tr("Same as my message"),
                                      tr("Always {language}").format(language=system_name)]))
        # "Language & Region" has a plain ampersand: markup off before the
        # text is set (as a constructor argument it was parsed as markup first)
        row.set_use_markup(False)
        row.set_subtitle(tr("The language set in Language & Region: {language}").format(language=system_name))
        current = load_settings().get(REPLY_LANGUAGE, "auto")
        row.set_selected(modes.index(current) if current in modes else 0)

        def changed(r, _p):
            st = load_settings()
            st[REPLY_LANGUAGE] = modes[r.get_selected()]
            try:
                save_settings(st)
            except OSError as e:
                self.toast(tr("Choice not saved: {error}").format(error=e))
                return
            self.reg.settings = st
        row.connect("notify::selected", changed)
        g.add(row)
        self.page.add(g)

    # --- behavior -----------------------------------------------------------
    def _behavior_group(self):
        g = Adw.PreferencesGroup(title=tr("ZETA Behavior"))
        e = Adw.ExpanderRow(title=tr("System Instructions"),
                            subtitle=tr("How ZETA introduces itself and behaves"))
        tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8,
                          left_margin=8, right_margin=8)
        tv.get_buffer().set_text(self.reg.settings.get("system", DEFAULT_SYSTEM))
        sc = Gtk.ScrolledWindow(child=tv, min_content_height=130, margin_top=6, margin_bottom=6,
                                margin_start=6, margin_end=6)
        e.add_row(sc)
        buttons = Adw.ActionRow(title="")
        save_btn = Gtk.Button(label=tr("Save"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        restore = Gtk.Button(label=tr("Restore ZETA RAYS Defaults"), valign=Gtk.Align.CENTER)

        def _save(_b):
            b = tv.get_buffer()
            text = b.get_text(b.get_start_iter(), b.get_end_iter(), False).strip()
            s = dict(self.reg.settings)
            if text and text != DEFAULT_SYSTEM:
                s["system"] = text
            else:
                s.pop("system", None)
            save_settings(s)
            self.reg.settings = s
            self.toast(tr("Instructions saved: they apply from the next question"))

        def _restore(_b):
            tv.get_buffer().set_text(DEFAULT_SYSTEM)
            _save(None)
        save_btn.connect("clicked", _save)
        restore.connect("clicked", _restore)
        buttons.add_suffix(restore)
        buttons.add_suffix(save_btn)
        e.add_row(buttons)
        g.add(e)
        from core import greeting           # the good morning: on/off, spoken (5.0)
        for row in greeting.settings_rows(self.toast):
            g.add(row)
        self.behavior_group = g
        self.page.add(g)


def build(window):
    """The AI page and the "Behavior" group (so more rows can be added to it)."""
    p = AIPage(window)
    return p.page, p.behavior_group

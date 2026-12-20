# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Settings › AI › Graphics card (6.0, experimental; system/gpu.py).

Shown only on a computer with a real graphics card (NVIDIA, AMD or Intel):

  - "Use the graphics card for ZETA (experimental)", when gpu.info() finds a
    card ZETA can use. The switch writes /etc/zeta/ai.conf through
    /usr/libexec/zeta-gpu-driver (pkexec, `mode vulkan` or `mode cpu`),
    starts a new trial for this user and stops ZETA CORE's engine, so the
    next question loads the model where it was asked. When the trial sent
    ZETA back to the processor, the row says why and offers Try again.
  - "NVIDIA driver", with an NVIDIA card: Install and Remove run the same
    helper after a click and a confirmation, with the step and a progress
    bar; when something fails, the last lines of its log are shown. The
    work runs in its own system unit: pkexec only starts it, then Settings
    follows it as the user (`zeta-gpu-driver follow`, no password), also
    when opened again, or shows how it ended while the driver is as the job
    left it (gpu.job_problem).
"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import fmt_number, tr  # noqa: E402
from system import gpu  # noqa: E402
from ui.page_tools import bg, confirm, helper_result, pkexec_helper, set_busy  # noqa: E402

# the job ends by itself within gpu.JOB_LIMIT (systemd stops it): the
# follower, the user's own process, is stopped a little later at the latest
FOLLOW_TIMEOUT = gpu.JOB_LIMIT + 600


def build_group(toast):
    """The group for Settings › AI; toast(text) shows a confirmation."""
    return GpuGroup(toast).group


def _words(tok_s):
    from intelligence import resources
    return fmt_number(float(tok_s) * resources.WORDS_PER_TOKEN, 0)


def card_label(card):
    if card["vram_mb"] and not card["integrated"]:
        return tr("{name}, {n} GB").format(name=card["name"], n=fmt_number(card["vram_mb"] / 1024, 0))
    return card["name"]


def secure_boot_text():
    return tr("Secure Boot is on. The NVIDIA driver is built on this computer, and with Secure Boot "
              "it starts only with a key you enroll yourself (MOK). ZETA RAYS does not do that by "
              "itself: turn Secure Boot off in the firmware settings, then install the driver.")


def error_text(outcome):
    code = outcome.get("error") or ""
    if code in ("command", "system", "interrupted"):
        text = tr("A step did not succeed: the details are below and in {log}.").format(log="/" + gpu.LOG)
        if outcome.get("rolled_back"):
            text += " " + tr("What was half installed has been removed: the computer keeps the open driver.")
        return text
    if code == "stopped":
        return tr("The change was stopped before it ended: it took too long, or the computer was "
                  "shutting down. If the driver shows as partly installed, remove it, then install "
                  "it again.")
    return {
        "live": tr("The driver can't be installed on the live session: install ZETA RAYS first."),
        "no-card": tr("No NVIDIA card was found."),
        "secure-boot": secure_boot_text(),
        "busy": tr("Another installation is running. Try again when it ends."),
        "sources": tr("No Debian 13 package source was found, so the driver can't be downloaded."),
    }.get(code, code or tr("Not changed."))


def step_text(step):
    return {
        "sources": tr("Checking the package sources…"),
        "update": tr("Reading the package lists…"),
        "download": tr("Downloading the driver…"),
        "install": tr("Installing and building the driver…"),
        "boot": tr("Preparing the boot…"),
        "remove": tr("Removing the driver…"),
    }.get(step, "…")


def switch_text(usable, on, state):
    cards = ", ".join(card_label(c) for c in usable) or tr("Graphics card")
    if not on:
        return tr("{cards}. ZETA uses the processor, the tested path. Turned on, ZETA tries the card "
                  "and goes back to the processor by itself if the card is slower.").format(cards=cards)
    trial = state.get("trial")
    if trial == "off":
        text = gpu.off_reason(state.get("reason"))
        if state.get("cpu_tps") and state.get("gpu_tps"):
            text += " " + tr("Measured: {card} words per second on the card, {cpu} on the "
                             "processor.").format(card=_words(state["gpu_tps"]), cpu=_words(state["cpu_tps"]))
        return text
    if trial == "ok":
        offload = state.get("offload") or {}
        return tr("{cards}. ZETA answers with the card ({layers} of {total} layers of the "
                  "model).").format(cards=cards, layers=offload.get("layers", "?"),
                                    total=offload.get("of", "?"))
    return tr("{cards}. On: the next answer shows whether the card is faster than the "
              "processor.").format(cards=cards)


def driver_text(ds):
    if ds["live"]:
        return tr("Available once ZETA RAYS is installed on this computer.")
    if ds["partial"]:
        return tr("The driver is only partly installed: remove it, then install it again.")
    if ds["installed"] and ds["running"]:
        return tr("Installed and running.")
    if ds["installed"] and ds["notice"]:
        return tr("Installed, but it did not start at the last boot, so the desktop uses the open "
                  "driver. Restart once more; if it happens again, remove it.")
    if ds["installed"]:
        return tr("Installed: restart the computer to use it.")
    if ds["secure_boot"]:
        return secure_boot_text()
    return tr("The card uses the open driver (nouveau): ZETA can't use it and games are slower. "
              "The official NVIDIA driver comes from Debian: about 400 MB, 5 to 15 minutes, "
              "then a restart.")


class GpuGroup:
    def __init__(self, toast):
        self.toast = toast
        self.group = Adw.PreferencesGroup(
            title=tr("Graphics card"), visible=False,
            description=tr("ZETA runs on the processor, the tested path. On a computer with a graphics "
                           "card ZETA can try the card: often faster, still experimental."))
        self.switch = Adw.SwitchRow(title=tr("Use the graphics card for ZETA (experimental)"),
                                    visible=False)
        self.switch.set_subtitle_lines(0)
        self.retry = Gtk.Button(label=tr("Try again"), valign=Gtk.Align.CENTER, visible=False)
        self.switch.add_suffix(self.retry)
        self.driver = Adw.ActionRow(title=tr("NVIDIA driver"), visible=False)
        self.driver.set_subtitle_lines(0)
        self.install = Gtk.Button(label=tr("Install"), valign=Gtk.Align.CENTER,
                                  css_classes=["suggested-action"], visible=False)
        self.remove = Gtk.Button(label=tr("Remove"), valign=Gtk.Align.CENTER, visible=False)
        self.driver.add_suffix(self.install)
        self.driver.add_suffix(self.remove)
        self.progress = Adw.ActionRow(visible=False)
        self.bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True, show_text=True)
        self.progress.add_suffix(self.bar)
        self.details = Adw.ExpanderRow(title=tr("What happened"), visible=False)
        self.log = Gtk.Label(xalign=0, wrap=True, selectable=True, css_classes=["monospace", "dim-label"],
                             margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        self.details.add_row(self.log)
        for row in (self.switch, self.driver, self.progress, self.details):
            self.group.add(row)
        self.updating = self.busy = False
        self.switch.connect("notify::active", self._switched)
        self.retry.connect("clicked", self._retry)
        self.install.connect("clicked", self._ask_install)
        self.remove.connect("clicked", self._ask_remove)
        self.refresh()

    # --- reading ---------------------------------------------------------------
    def refresh(self):
        def read():
            data = gpu.info()
            return data, gpu.driver_state(data=data), gpu.load_state(), gpu.job_state()
        bg(read, self._show)

    def _show(self, res):
        if isinstance(res, Exception):
            print("gpu_settings: %s" % res)
            return
        data, ds, state, job = res
        on = data["ai_mode"] == "vulkan"
        self.switch.set_visible(bool(data["usable"]) or on)
        self.updating = True
        self.switch.set_active(on)
        self.updating = False
        self.switch.set_subtitle(switch_text(data["usable"], on, state))
        self.retry.set_visible(on and state.get("trial") == "off")
        self.driver.set_visible(ds["card"])
        if not self.busy:
            self.driver.set_subtitle(driver_text(ds))
            self.install.set_visible(not ds["installed"])
            self.install.set_sensitive(not ds["live"] and not ds["secure_boot"])
            self.remove.set_visible(ds["installed"] or bool(ds["packages"]))
            self.remove.set_sensitive(not ds["live"])
            problem = gpu.job_problem(job, ds)
            if job and job["running"]:
                # started before Settings was opened again: follow it
                self._start(job["command"], follow=True, step=job.get("step"))
            elif problem:
                self.driver.set_subtitle(error_text(problem))
                bg(gpu.log_tail, self._show_log)
        self.group.set_visible(self.switch.get_visible() or self.driver.get_visible())

    # --- the switch --------------------------------------------------------------
    def _switched(self, _row, _p):
        if self.updating:
            return
        on = self.switch.get_active()
        self.switch.set_sensitive(False)

        def work():
            ok, outcome = pkexec_helper(gpu.HELPER, "mode", "vulkan" if on else "cpu", timeout=120)
            if ok:
                self._new_trial()
            return ok, outcome

        def done(res):
            self.switch.set_sensitive(True)
            ok, outcome = helper_result(res)
            if ok:
                self.toast(tr("ZETA tries the graphics card from the next question.") if on
                           else tr("ZETA uses the processor from the next question."))
            elif outcome:
                self.toast(error_text(outcome))
            self.refresh()
        bg(work, done)

    def _retry(self, _b):
        self.retry.set_sensitive(False)

        def done(_res):
            self.retry.set_sensitive(True)
            self.toast(tr("ZETA tries the graphics card again from the next question."))
            self.refresh()
        bg(self._new_trial, done)

    @staticmethod
    def _new_trial():
        """The next question decides again, with the engine started anew."""
        from intelligence.providers import core
        gpu.reset_trial()
        core.stop()

    # --- the NVIDIA driver ---------------------------------------------------------
    def _ask_install(self, _b):
        confirm(self.driver, tr("Install the NVIDIA driver?"),
                tr("ZETA RAYS adds Debian's contrib and non-free package sources if they are missing, "
                   "downloads the driver, builds it for this system and prepares the boot. Then "
                   "restart the computer. If the driver does not start, the desktop starts with the "
                   "open driver and Settings tells you."),
                tr("Install"), lambda: self._run("install"))

    def _ask_remove(self, _b):
        confirm(self.driver, tr("Remove the NVIDIA driver?"),
                tr("After a restart the card uses the open driver (nouveau) again."),
                tr("Remove"), lambda: self._run("remove"), destructive=True)

    def _run(self, command):
        self._start(command)

    def _start(self, command, follow=False, step=None):
        """Install or remove (pkexec), or follow the one already running."""
        self.busy = True
        set_busy("gpu-driver", tr("ZETA RAYS is still changing the NVIDIA driver. It goes on by itself "
                                  "after Settings closes: open Settings › AI again to see how it ends."))
        self.install.set_sensitive(False)
        self.remove.set_sensitive(False)
        self.details.set_visible(False)
        self.progress.set_visible(True)
        self.progress.set_title(step_text(step or ("remove" if command == "remove" else "sources")))
        self.bar.set_fraction(0)
        self.bar.set_text("")

        def line(data):                    # in the helper's thread
            if "step" in data:
                GLib.idle_add(self._step, data["step"], data.get("percent"))

        def done(res):
            self.busy = False
            set_busy("gpu-driver")
            self.progress.set_visible(False)
            ok, outcome = helper_result(res)
            if ok:
                self.toast(tr("The NVIDIA driver is installed. Restart the computer to use it.")
                           if command == "install"
                           else tr("The NVIDIA driver is removed. Restart the computer to finish."))
            elif outcome:
                self.toast(error_text(outcome))
            self.refresh()

        def work():
            if not follow:
                # pkexec only starts the job: following it as the user can always be stopped
                ok, outcome = pkexec_helper(gpu.HELPER, command)
                if not ok or not outcome.get("started"):
                    return ok, outcome
            return pkexec_helper(gpu.HELPER, "follow", timeout=FOLLOW_TIMEOUT, on_line=line,
                                 as_root=False)
        bg(work, done)

    def _step(self, step, percent):
        self.progress.set_title(step_text(step))
        if isinstance(percent, int):
            self.bar.set_fraction(percent / 100)
            self.bar.set_text("%d%%" % percent)
        else:
            self.bar.pulse()
        return False

    def _show_log(self, text):
        if isinstance(text, str) and text:
            self.log.set_text(text)
            self.details.set_visible(True)

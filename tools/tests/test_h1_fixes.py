#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixes after the 6.0 VM tests (VM-A, 19 December), without a VM:

  1. the lite installer warns below 3.5 GiB of RAM, not below the AI's 7
     (hook 0100 rewrites welcome.conf in a lite build; the full one keeps 7);
  2. on a computer where no chat model fits (4 GB) ZETA offers no download
     and says the AI needs 8 GB; the doctor reports one line, not three
     errors, for a brain that is not installed (lite);
  4. holiday names in the question's language from the package's data, also
     for a country without names in that language (Germany in Italian).

(3, the full name on the login screen, is in test_sddm_theme.py.) No
network, nothing of the user's is read: a fake /proc/meminfo, a fake
python3-holidays, and the real one only when it is installed (it is not in
the plain CI container: those checks are skipped there).

    python3 tools/tests/test_h1_fixes.py
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import types
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", ".."))
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
TMP = tempfile.mkdtemp(prefix="zeta-h1-test-")
os.environ["HOME"] = TMP
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, ".config")
os.environ["XDG_CACHE_HOME"] = os.path.join(TMP, ".cache")
for name in ("LC_ALL", "LC_MESSAGES", "LANGUAGE"):
    os.environ.pop(name, None)
os.environ["LANGUAGE"] = "en"
os.environ["LANG"] = "C"
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def no_network(*_a, **_k):
    raise AssertionError("network used")


socket.socket.connect = no_network
socket.create_connection = no_network

# ================================================= 1. the lite installer's RAM
HOOK = os.path.join(ROOT, "live-build", "config", "hooks", "normal", "0100-zeta-branding.hook.chroot")
WELCOME = os.path.join(CHROOT, "etc", "calamares", "modules", "welcome.conf")
hook = open(HOOK, encoding="utf-8").read()
block = re.search(r"^WELCOME=/etc/calamares/modules/welcome\.conf\n.*?^fi\n", hook, re.M | re.S)
check("hook 0100: the lite block is there", bool(block))
lite_gib = re.search(r"^LITE_RAM_GIB=(\S+)$", hook, re.M)
lite_gib = float(lite_gib.group(1)) if lite_gib else 0.0
original = open(WELCOME, encoding="utf-8").read()


def run_block(edition):
    """The hook's block on a copy of welcome.conf: (rc, output, new text)."""
    d = tempfile.mkdtemp(dir=TMP)
    conf, ed = os.path.join(d, "welcome.conf"), os.path.join(d, "edition")
    shutil.copy(WELCOME, conf)
    if edition:
        with open(ed, "w") as f:
            f.write(edition + "\n")
    script = block.group(0).replace("/etc/calamares/modules/welcome.conf", conf) \
                           .replace("/usr/share/zeta/edition", ed)
    p = subprocess.run(["sh", "-ec", "LITE_RAM_GIB=%s\n%s" % (lite_gib, script)],
                       capture_output=True, text=True, timeout=30)
    return p.returncode, p.stdout + p.stderr, open(conf, encoding="utf-8").read()


if block and shutil.which("sh"):
    rc, out, text = run_block("lite")
    check("lite: the installer asks for %s GiB" % lite_gib,
          rc == 0 and "\n    requiredRam:        3.5\n" in text, (rc, out))
    check("lite: only that line changes",
          text.replace("requiredRam:        3.5", "requiredRam:        7.0") == original)
    check("lite: the hook prints the line build.sh greps",
          "ZETA RAYS: lite installer asks for 3.5 GiB of RAM" in out, out)
    for edition in ("full", ""):
        rc, out, text = run_block(edition)
        check("%s image: welcome.conf untouched (7 GiB)" % (edition or "no edition file:"),
              rc == 0 and text == original and out == "", (rc, out))
    try:
        import yaml
        rc, out, text = run_block("lite")
        req = yaml.safe_load(text)["requirements"]
        check("lite: still valid YAML, RAM a warning only",
              req["requiredRam"] == 3.5 and "ram" in req["check"] and "ram" not in req["required"], req)
    except ImportError:
        print("skip YAML check (no yaml module)")
build = open(os.path.join(ROOT, "build.sh"), encoding="utf-8").read()
m = re.search(r'"ZETA RAYS: lite installer asks for (\S+) GiB of RAM"', build)
check("build.sh checks the same figure in a lite build",
      bool(m) and float(m.group(1)) == lite_gib and '[ "$LITE" = 1 ] && ! grep -q "ZETA RAYS: lite installer' in build)
from system import hardware_check as HC  # noqa: E402
check("lite figure: below a 4 GB computer (3.6-3.9 GiB), above nothing sensible",
      3.0 <= lite_gib < HC.MIN_RAM_GB - 0.3, lite_gib)
check("full figure unchanged: 7 GiB", "\n    requiredRam:        7.0\n" in original)

# ================================================= 2. the brain on a 4 GB computer
from intelligence import brain, models, planner, resources  # noqa: E402
from intelligence import engines, ollama_manager as og  # noqa: E402

check("brain: 8 GB, as README.md and zeta-check say", brain.AI_RAM_GB == HC.AI_RAM_GB == 8)
readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
check("README.md: 8 GB, 4 GB without the local AI", "| 8 GB (4 GB without the local AI) |" in readme)


def ram(gib):
    """A fake /proc/meminfo with this MemTotal."""
    path = os.path.join(TMP, "meminfo-%s" % gib)
    with open(path, "w") as f:
        f.write("MemTotal:       %d kB\nMemAvailable:   %d kB\n" % (gib * 1024 * 1024, gib * 0.6 * 1024 * 1024))
    resources.MEMINFO = path


models.card_tier = lambda: ""               # no graphics card here
SMALL = models.SMALL_MODEL
for gib, fit in ((3.83, False), (3.6, False), (5.8, True), (7.5, True), (15.5, True), (62.0, True)):
    ram(gib)
    check("fits: %s GiB reported -> %s" % (gib, "a model fits" if fit else "no model fits"),
          brain.fits(SMALL) is fit, (brain.fits(SMALL), resources.nominal_memory_gb()))
resources.MEMINFO = os.path.join(TMP, "missing")
check("fits: memory unknown -> not refused", brain.fits(SMALL))
ram(3.83)
models.card_tier = lambda: "8gb"
check("fits: ZETA on a graphics card -> judged by the card, not the RAM", brain.fits(SMALL))
models.card_tier = lambda: ""

# a store with only the embedding model (the lite image), pins of the image
store = os.path.join(TMP, "store")
os.makedirs(os.path.join(store, "manifests"), exist_ok=True)
real_needed, real_target = brain.needed, brain.target
brain.needed = lambda store_dir=None: True
brain.target = lambda pins=None: SMALL
ram(3.83)
check("4 GB lite: too small, nothing offered", brain.too_small() and brain.offer() == {})
text = brain.missing_text()
check("4 GB lite: the answer says 8 GB and invites no download",
      "8 GB" in text and "4 GB" in text and "Download" not in text and "Settings" not in text, text)
check("4 GB lite: Settings says 8 GB, no download",
      "8 GB" in brain.too_small_text() and "download" not in brain.too_small_text().lower().replace(
          "isn't downloaded", ""), brain.too_small_text())
ram(7.6)
check("8 GB lite: not too small", not brain.too_small())
check("8 GB lite: the usual answer with the download",
      "Settings › AI › ZETA's Brain" in brain.missing_text(), brain.missing_text())

# the doctor, with the AI service running and the brain missing
planner.hardware = lambda measure=False: {"ram_gb": resources.nominal_memory_gb(), "cards": [],
                                          "profile": "8gb"}
engines.resolve = lambda settings, hw=None: ("core", "the default")
engines.choice = lambda settings: "auto"
og.installed = lambda: True
og.service_active = lambda: True
og.version = lambda: "0.40.24"
og.models = lambda: [{"name": "granite-embedding:278m", "gb": 0.6}]
og.service_settings = lambda: {"memory_max_gb": 2.46}
for gib, small in ((3.83, True), (7.6, False)):
    ram(gib)
    checks = planner.doctor()
    brain_lines = [c for c in checks if c["title"] == "ZETA's Brain"]
    label = "%s GiB lite" % gib
    check("doctor %s: no error at all" % label, not any(c["ok"] is False for c in checks),
          planner.doctor_text(checks))
    check("doctor %s: one line about the brain, nothing about a missing model" % label,
          len(brain_lines) == 1 and brain_lines[0]["ok"] is None and checks[-1] is brain_lines[0]
          and not any(c["title"] in ("Model in use", "Memory", "AI service limit") for c in checks),
          planner.doctor_text(checks))
    line = brain_lines[0] if brain_lines else {"detail": "", "fix": ""}
    if small:
        check("doctor %s: says 8 GB, no download offered" % label,
              "8 GB" in line["detail"] and not line["fix"], line)
    else:
        check("doctor %s: offers the download in Settings" % label,
              "not downloaded yet" in line["detail"] and "click Download" in line["fix"], line)
    check("doctor %s: zeta --doctor exits 0 (no ✗)" % label, "✗" not in planner.doctor_text(checks))

# with a brain (8 GB+ and the full image): the checks of before
brain.needed = lambda store_dir=None: False
og.models = lambda: []
checks = planner.doctor()
check("doctor with a brain: the model checks of before",
      not any(c["title"] == "ZETA's Brain" for c in checks) and checks[-1]["title"] == "Models", checks)
brain.needed, brain.target = real_needed, real_target

# ================================================= 4. holiday names
from intelligence.sources import holidays as H  # noqa: E402

with open(os.path.join(HERE, "data", "h1_cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)
X = CASES["expect"]
try:
    import holidays as real_package
except ImportError:
    real_package = None
if real_package is not None:
    H.translations.cache_clear()
    de = dict(H.holidays_of("DE", 2027, "it"))
    check("real package: Germany in Italian, New Year's Day in Italian",
          de.get(date(2027, 1, 1)) == X["real_new_year"], de)
    check("real package: Christmas in Italian", de.get(date(2027, 12, 25)) == X["real_christmas"], de)
    it = dict(H.holidays_of("IT", 2027, "it"))
    check("real package: Italy in Italian, its own names",
          it.get(date(2027, 4, 25)) == X["real_liberation_day"], it)
    en = dict(H.holidays_of("DE", 2027, "en"))
    check("real package: Germany in English stays English", en.get(date(2027, 1, 1)) == "New Year's Day", en)
else:
    print("skip the real python3-holidays checks (not installed here)")

calls = []
LISTS = {tuple(k.split()): v for k, v in CASES["lists"].items()}


def country_holidays(code, years=None, language=None, **_k):
    calls.append((code, years, language))
    if (code, language) not in LISTS:
        raise NotImplementedError(code)
    return {date(years, int(md[:2]), int(md[3:])): n for md, n in LISTS[(code, language)].items()}


sys.modules["holidays"] = types.SimpleNamespace(
    country_holidays=country_holidays, list_localized_countries=lambda: CASES["localized"],
    **{code: types.SimpleNamespace(default_language=lang) for code, lang in CASES["default_language"].items()})
H.translations.cache_clear()
de = dict(H.holidays_of("DE", 2027, "it"))
check("Germany in Italian: the names from the Italian lists of the package",
      de[date(2027, 1, 1)] == X["new_year"] and de[date(2027, 12, 25)] == X["christmas"]
      and de[date(2027, 5, 1)] == X["labor_day"], de)
check("Germany in Italian: a name only CH has in Italian comes from CH",
      de[date(2027, 4, 2)] == X["good_friday_ch"], de)
check("Germany in Italian: the names of an Italian-speaking country win over CH's",
      X["ch_new_year"] not in de.values() and X["ch_christmas"] not in de.values(), de)
check("Germany in Italian: a name no country has in Italian stays in English",
      de[date(2027, 10, 3)] == "German Unity Day", de)
check("Germany in Italian: dates in order", list(de) == sorted(de))
check("two holidays on one day: each name paired", H.translations("it", 2027).get("Feast Day") == X["feast_day"])
del calls[:]
de = dict(H.holidays_of("DE", 2027, "de"))
check("Germany in German: the package's own names, nothing else read",
      de[date(2027, 1, 1)] == "Neujahr" and calls == [("DE", 2027, "de")], calls)
del calls[:]
de = dict(H.holidays_of("DE", 2027, "en"))
check("Germany in English: English, nothing else read",
      de[date(2027, 1, 1)] == "New Year's Day" and calls == [("DE", 2027, "en_US")], calls)
de = dict(H.holidays_of("DE", 2027, "pl"))
check("a language no country has: English names", de[date(2027, 12, 25)] == "Christmas Day", de)
it = dict(H.holidays_of("IT", 2027, "it"))
check("Italy in Italian: its own Italian list", it[date(2027, 4, 25)] == X["liberation_day"], it)
src = H.lookup("DE", 2027, False, "it", today=date(2027, 1, 2))
check("the source the model reads has the Italian names",
      src is not None and "2027-12-25: %s" % X["christmas"] in src.snippet and "Christmas" not in src.snippet, src)
del sys.modules["holidays"]
H.translations.cache_clear()

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)

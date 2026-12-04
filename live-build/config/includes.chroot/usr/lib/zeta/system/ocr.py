# SPDX-License-Identifier: GPL-3.0-or-later
"""Text recognition (Tesseract, on this computer) shared by the OCR window
(zeta-text-capture), Quick Look and the search index.

  languages()            the system language and English, among the installed ones
  installed()            every installed Tesseract model ("ita", "chi_sim"...)
  recognize(...)         text of an image ("document photo" mode: cleaned first)
  pdf_text(...)          text of a PDF: its own text, or OCR page by page
  export_pdf(...)        a searchable PDF (text over the picture)
  installable()          the language packs the package sources offer
  install_languages(...) installs them through PackageKit (asks for the password)

Recognition runs at low priority with at most two threads: the desktop
stays smooth. Nothing goes over the network (installing a language pack
downloads it from the system's package sources, only when asked).
"""
import glob
import json
import os
import shutil
import subprocess
import tempfile

# language code of the locale -> Tesseract model
TESSERACT = {"it": "ita", "fr": "fra", "de": "deu", "es": "spa", "pt": "por", "nl": "nld",
             "pl": "pol", "ru": "rus", "uk": "ukr", "cs": "ces", "sk": "slk", "hu": "hun",
             "ro": "ron", "bg": "bul", "el": "ell", "tr": "tur", "sv": "swe", "nb": "nor",
             "da": "dan", "fi": "fin", "hr": "hrv", "sl": "slv", "sr": "srp", "he": "heb",
             "ar": "ara", "fa": "fas", "hi": "hin", "bn": "ben", "ja": "jpn", "ko": "kor",
             "zh_CN": "chi_sim", "zh_TW": "chi_tra", "en": "eng"}

# page layouts (tesseract --psm): automatic, one column, one block, scattered
LAYOUTS = (3, 4, 6, 11)
PHOTO_MIN_SIDE = 1800            # "document photo": smaller pictures are enlarged
PDF_DPI = 300                    # pages rendered for OCR and for searchable PDFs
SKIP_PACKAGES = {"all", "osd", "equ"}


def installed():
    found = set()
    for f in glob.glob("/usr/share/tesseract-ocr/*/tessdata/*.traineddata"):
        found.add(os.path.basename(f)[:-len(".traineddata")])
    return found


def languages():
    """e.g. "fra+eng" on a French system; "eng" when nothing else is there."""
    loc = ""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        loc = os.environ.get(var, "")
        if loc:
            break
    loc = loc.split(".")[0]
    code = TESSERACT.get(loc) or TESSERACT.get(loc.split("_")[0], "")
    ok = installed()
    choices = [c for c in (code, "eng") if c and c in ok]
    return "+".join(dict.fromkeys(choices)) or "eng"


def light_env():
    """At most two threads (tesseract, left alone, uses them all)."""
    return dict(os.environ, OMP_THREAD_LIMIT="2")


def _nice(argv):
    return ["nice", "-n", "10"] + argv


# ---------------------------------------------------------------- pictures
def _magick():
    """ImageMagick 7 ("magick") or 6 ("convert" + "identify")."""
    if shutil.which("magick"):
        return ["magick"], ["magick", "identify"]
    if shutil.which("convert"):
        return ["convert"], ["identify"]
    return None, None


def image_size(path):
    """(width, height) of the first frame, or None."""
    _convert, identify = _magick()
    if identify is None:
        return None
    try:
        r = subprocess.run(identify + ["-format", "%w %h", os.path.abspath(path) + "[0]"],
                           capture_output=True, text=True, timeout=20)
        w, h = r.stdout.split()[:2]
        return int(w), int(h)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def photo_args(size):
    """ImageMagick options that make a photographed page easier to read:
    grey levels, small pictures enlarged, straightened, contrast stretched."""
    args = ["-auto-orient", "-colorspace", "Gray"]
    if size and max(size) < PHOTO_MIN_SIDE:
        scale = min(300, int(100 * PHOTO_MIN_SIDE / max(1, max(size))) + 1)
        args += ["-resize", "%d%%" % scale]
    args += ["-deskew", "40%", "-normalize", "+repage"]
    return args


def prepare_photo(path, workdir):
    """A cleaned copy of a photographed document (PNG in workdir); the
    original path when ImageMagick is missing or fails."""
    convert, _identify = _magick()
    if convert is None:
        return path
    dest = os.path.join(workdir, "photo.png")
    try:
        r = subprocess.run(_nice(convert + [os.path.abspath(path) + "[0]"]
                                 + photo_args(image_size(path)) + ["png:" + dest]),
                           capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return path
    return dest if r.returncode == 0 and os.path.exists(dest) else path


def recognize(path, lang, psm=3, photo=False):
    """Text of an image. photo: clean it first (photographed documents)."""
    with tempfile.TemporaryDirectory(prefix="zeta-text-") as tmp:
        src = prepare_photo(path, tmp) if photo else path
        r = subprocess.run(_nice(["tesseract", os.path.abspath(src), "stdout", "-l", lang,
                                  "--psm", str(int(psm))]),
                           capture_output=True, text=True, timeout=300, env=light_env())
    if r.returncode != 0:
        raise RuntimeError("tesseract: %s" % ((r.stderr.strip().splitlines() or ["error"])[-1]))
    return r.stdout


def _pdf_pages(path, tmp, dpi):
    subprocess.run(_nice(["pdftoppm", "-r", str(dpi), "-png", os.path.abspath(path),
                          os.path.join(tmp, "p")]),
                   capture_output=True, timeout=600, check=True)
    return sorted(os.path.join(tmp, f) for f in os.listdir(tmp)
                  if f.startswith("p") and f.endswith(".png"))


def pdf_has_text(path):
    try:
        r = subprocess.run(["pdftotext", "-layout", os.path.abspath(path), "-"],
                           capture_output=True, text=True, timeout=60)
        text = r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        text = ""
    return text if len("".join(text.split())) >= 20 else ""


def pdf_text(path, lang, progress=None, psm=3, photo=False):
    """A PDF with real text is read directly (exact and immediate); only if
    there is none (scans, photos) do we fall back to OCR, page by page.
    progress(n, total) is called before each page."""
    direct = pdf_has_text(path)
    if direct:
        return direct
    with tempfile.TemporaryDirectory(prefix="zeta-text-") as tmp:
        pages = _pdf_pages(path, tmp, 200)
        pieces = []
        for i, page in enumerate(pages, 1):
            if progress:
                progress(i, len(pages))
            pieces.append(recognize(page, lang, psm, photo))
        return "\n\f".join(pieces)


def pdf_page_count(path):
    try:
        r = subprocess.run(["pdfinfo", os.path.abspath(path)], capture_output=True, text=True,
                           timeout=10, env=dict(os.environ, LC_ALL="C"))
        for line in r.stdout.splitlines():
            if line.startswith("Pages:"):
                return int(line.split(":", 1)[1])
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def render_pdf_page(path, page, workdir, width=1200):
    """PNG of one page (for the picture next to the text), or None."""
    base = os.path.join(workdir, "view-%d" % page)
    try:
        subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page), "-png", "-singlefile",
                        "-scale-to", str(width), os.path.abspath(path), base],
                       capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return base + ".png" if os.path.exists(base + ".png") else None


# ---------------------------------------------------------------- searchable PDF
def export_pdf(path, dest, lang, psm=3, photo=False, progress=None):
    """A searchable PDF of an image or a PDF: the picture with the
    recognized text over it (selectable, found by search). PDFs go through
    ocrmypdf when installed (pages that already have text stay as they
    are), otherwise every page is rendered and recognized again."""
    out_base = os.path.splitext(dest)[0] + ".zeta-tmp"
    with tempfile.TemporaryDirectory(prefix="zeta-text-") as tmp:
        if path.lower().endswith(".pdf"):
            if shutil.which("ocrmypdf"):
                if progress:
                    progress(0, 0)
                r = subprocess.run(_nice(["ocrmypdf", "--skip-text", "--output-type", "pdf",
                                          "--jobs", "2", "-l", lang,
                                          os.path.abspath(path), out_base + ".pdf"]),
                                   capture_output=True, text=True, timeout=3600, env=light_env())
                if r.returncode != 0:
                    raise RuntimeError("ocrmypdf: %s" % ((r.stderr.strip().splitlines()
                                                          or ["error"])[-1]))
                os.replace(out_base + ".pdf", dest)
                return dest
            images = _pdf_pages(path, tmp, PDF_DPI)
        else:
            images = [prepare_photo(path, tmp) if photo else os.path.abspath(path)]
        if photo and path.lower().endswith(".pdf"):
            cleaned = []
            for i, img in enumerate(images):
                d = os.path.join(tmp, "c%04d" % i)
                os.makedirs(d)
                cleaned.append(prepare_photo(img, d))
            images = cleaned
        listing = os.path.join(tmp, "pages.txt")
        with open(listing, "w", encoding="utf-8") as f:
            f.write("\n".join(images) + "\n")
        if progress:
            progress(len(images), len(images))
        r = subprocess.run(_nice(["tesseract", listing, out_base, "-l", lang,
                                  "--psm", str(int(psm)), "pdf"]),
                           capture_output=True, text=True, timeout=3600, env=light_env())
        if r.returncode != 0 or not os.path.exists(out_base + ".pdf"):
            try:
                os.unlink(out_base + ".pdf")
            except OSError:
                pass
            raise RuntimeError("tesseract: %s" % ((r.stderr.strip().splitlines() or ["error"])[-1]))
        os.replace(out_base + ".pdf", dest)
    return dest


# ---------------------------------------------------------------- more languages
def package_for(code):
    """Debian package of a Tesseract model: chi_sim -> tesseract-ocr-chi-sim."""
    return "tesseract-ocr-" + code.lower().replace("_", "-")


def code_for(package):
    """tesseract-ocr-chi-sim -> chi_sim; None for packages that are not one language."""
    if not package.startswith("tesseract-ocr-"):
        return None
    rest = package[len("tesseract-ocr-"):]
    if not rest or rest in SKIP_PACKAGES or rest.startswith("script-") or "." in rest:
        return None
    return rest.replace("-", "_")


def installable(names=None):
    """Language codes the package sources offer that are not installed
    (from apt's lists, no root needed; empty when the lists were never
    downloaded)."""
    if names is None:
        try:
            r = subprocess.run(["apt-cache", "pkgnames", "tesseract-ocr-"],
                               capture_output=True, text=True, timeout=30)
            names = r.stdout.split()
        except (OSError, subprocess.SubprocessError):
            names = []
    have = installed()
    codes = {code_for(n) for n in names}
    return sorted(c for c in codes if c and c not in have)


_ISO = None


def iso_name(code):
    """Name of a language from iso-codes (translated when the system has
    the translation), or the code itself."""
    global _ISO
    if _ISO is None:
        _ISO = {}
        try:
            with open("/usr/share/iso-codes/json/iso_639-3.json", encoding="utf-8") as f:
                for e in json.load(f).get("639-3", []):
                    _ISO[e.get("alpha_3")] = e.get("name")
        except (OSError, ValueError):
            pass
    base, _sep, variant = code.partition("_")
    name = _ISO.get(base)
    if not name:
        return code
    try:
        import gettext
        name = gettext.dgettext("iso_639-3", name)
    except Exception:  # noqa: BLE001 - untranslated name
        pass
    return "%s (%s)" % (name, variant) if variant else name


def install_languages(codes, on_progress, on_done):
    """Install the language packs through PackageKit (the administrator
    password is asked by the system). on_progress(text); on_done(ok,
    message). Needs a running GLib main loop (the OCR window)."""
    from i18n import tr
    from system import software_update as su
    if su.Pk is None:
        on_done(False, tr("The software service (PackageKit) is not installed."))
        return
    Pk = su.Pk
    session = su.Session()
    names = [package_for(c) for c in codes]
    session._start()
    state = {"refreshed": False}

    def progress(p):
        if on_progress and p.text:
            on_progress(p.text)

    def fail(err):
        session.busy = False
        on_done(False, su.outcome_from_error(err).message or str(err))

    def resolved(results, err):
        if err is not None:
            fail(err)
            return
        ids = [p.get_id() for p in results.get_package_array()]
        if not ids and not state["refreshed"]:
            # lists never downloaded on this computer: refresh once, then try again
            state["refreshed"] = True
            session._call("refresh_cache", (False,), progress, lambda _r, e: (
                fail(e) if e is not None else resolve()))
            return
        if not ids:
            session.busy = False
            on_done(False, tr("This language is not available from the software sources."))
            return
        session._call("install_packages", (Pk.transaction_flag_bitfield_from_string("only-trusted"),
                                           ids), progress, installed_done)

    def installed_done(_results, err):
        if err is not None:
            fail(err)
            return
        session.busy = False
        on_done(True, "")

    def resolve():
        session._call("resolve", (Pk.filter_bitfield_from_string("not-installed;newest"),
                                  names), progress, resolved)
    resolve()
    return session

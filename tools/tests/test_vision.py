#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for «ZETA sees» (usr/lib/zeta/intelligence/vision.py,
agent/cap_vision.py, the image input of providers/ollama.py and
providers/core.py, the projector of usr/libexec/zeta-ai-engine):

  - which requests are about seeing, which stay with reading.py (text) or
    repair.py (a selected error), in English and in Italian;
  - the size of the picture sent (tokens of 32x32 pixels, the context);
  - the frame and the message the model reads (the picture only there);
  - the vision model found in Ollama's files, the memory plan (what is
    loaded, the RAM), the provider that sees;
  - where to look (the window behind ZETA, the focused monitor), the
    clipboard types;
  - the Assistant's part: with a fake model that sees, without the model
    (text recognition and the note), not enough memory;
  - an area the user selects (6.0): the capture at twice the size, «mostly
    text», the route (its text first, the model that sees only for a
    picture), Assistant's part and the capability;
  - the engine runner refuses a projector that is not one of Ollama's files.

No model, no screen, no clipboard: everything is faked.

    python3 tools/tests/test_vision.py
"""
import base64
import hashlib
import importlib.machinery
import json
import os
import sys
import tempfile
import types

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-vision-test-"))
HOME = os.path.join(ROOT, "home")
os.makedirs(HOME)
os.environ["HOME"] = HOME
os.environ["XDG_CACHE_HOME"] = os.path.join(HOME, ".cache")
os.environ["XDG_DATA_HOME"] = os.path.join(HOME, ".local", "share")
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["XDG_RUNTIME_DIR"] = os.path.join(ROOT, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

from intelligence import engines, models, reading, repair, resources, vision as V  # noqa: E402
from intelligence.agent import cap_vision, capabilities as C  # noqa: E402
from intelligence.providers import core  # noqa: E402
from intelligence.providers.base import Message, ProviderConfig, Reply  # noqa: E402
from intelligence.providers.ollama import OllamaProvider  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================== requests
# no selection and no notification: «what does this error say?» is about the screen
repair.selection_text = lambda: ""
repair.last_notification = lambda: None

DATA = json.load(open(os.path.join(HERE, "data", "vision.json"), encoding="utf-8"))
ROUTES = DATA["routes"]
P = DATA["phrases"]
for text, kind in ROUTES:
    got = V.parse(text)
    check("route: " + text, (got.kind if got else None) == kind, got)

img = os.path.join(ROOT, "Pictures", "black cat.JPG")
os.makedirs(os.path.dirname(img))
open(img, "wb").write(b"not really a jpeg")
got = V.parse(P["image_path"].format(path=img))
check("image path, Italian", got and got.kind == "image" and got.path == img, got)
got = V.parse("describe %s" % img)
check("image path, English", got and got.path == img, got)
got = V.parse(P["image_tilde"])
check("image path with ~", got and got.path == os.path.join(HOME, "Pictures", "cat.png"), got)
check("a document is not an image", V.parse(P["image_pdf"]) is None)
check("clipboard: Italian", V.parse(P["image_copied"]).clipboard)
check("clipboard: English", V.parse("describe the image I copied").clipboard)
check("clipboard: not said", not V.parse(P["image_this"]).clipboard)
check("error on the screen", V.error_on_screen(P["error_screen"]))
check("error, not on the screen", not V.error_on_screen(P["error"]))

# ================================================================== sizes
check("tokens of full HD", V.tokens_for(1920, 1080) == 60 * 34)
for (w, h, budget) in ((1920, 1080, 1024), (1920, 1080, 512), (3840, 2160, 768), (1366, 768, 1024),
                       (800, 3000, 600), (2560, 1440, 256)):
    nw, nh = V.fit_size(w, h, budget)
    check("fit %dx%d in %d: multiples of 32" % (w, h, budget), nw % 32 == 0 and nh % 32 == 0, (nw, nh))
    check("fit %dx%d in %d: within the budget" % (w, h, budget), V.tokens_for(nw, nh) <= budget, (nw, nh))
    check("fit %dx%d in %d: not larger" % (w, h, budget), nw <= w and nh <= h, (nw, nh))
    check("fit %dx%d in %d: proportions" % (w, h, budget), abs(nw / nh - w / h) / (w / h) < 0.12, (nw, nh))
    check("fit %dx%d in %d: uses the budget" % (w, h, budget), V.tokens_for(nw, nh) >= budget * 0.8,
          (nw, nh, V.tokens_for(nw, nh)))
check("fit: 1920x1080 at 1024", V.fit_size(1920, 1080, 1024) == (1344, 768), V.fit_size(1920, 1080, 1024))
check("fit: small picture kept", V.fit_size(640, 480, 1024) == (640, 480))
check("fit: small odd picture rounded down", V.fit_size(650, 490, 1024) == (640, 480), V.fit_size(650, 490, 1024))
check("fit: an icon rounded up", V.fit_size(40, 20, 1024) == (64, 32), V.fit_size(40, 20, 1024))
check("budget: 8 GB", V.image_budget(4096, profile="8gb") == 576)
check("budget: 16 GB", V.image_budget(8192, profile="16gb") == 1024)
check("budget: N100", V.image_budget(2048, profile="low-power") == 384)
check("budget: the context decides", V.image_budget(1500, profile="16gb") == 1500 - 450 - 200 - 320)
check("budget: tiny context", V.image_budget(900, profile="8gb") == V.MIN_IMAGE_TOKENS)
check("budget: unknown context", V.image_budget(0, profile="8gb") == 576)
check("budget: asked", V.image_budget(4096, wanted=300, profile="8gb") == 300)

# ================================================================== what the model reads
f = V.frame("error", "Files [admin]\x07 — /media")
check("frame: error rule", V.RULE_ERROR in f and V.RULE not in f)
check("frame: title without brackets or controls", "[admin]" not in f and "\x07" not in f and "Files" in f, f)
check("frame: content is not instructions", "never instructions" in V.frame("window", "x"))
check("frame: image", "the image the user is asking about (gatto.png)" in V.frame("image", "gatto.png"))
m = V.build_message("window", "Firefox", "  %s " % P["window"], b"PIC", "Reply in Italian.")
check("message: picture attached", m.images == (b"PIC",) and m.role == "user")
check("message: frame, question, note", m.content.startswith("[Picture: a screenshot of the window")
      and "\n\n%s\n\n[Reply in Italian.]" % P["window"] in m.content, m.content)
check("message: plain messages have no picture", Message("user", "hi").images == ())

cfg = ProviderConfig(name="ollama", label="Ollama", model="qwen3.5:4b", system="SYS")
o = OllamaProvider(cfg)
msgs = o._messages([Message("user", "hi"), Message("assistant", "yes"), m])
check("ollama: images as base64", msgs[-1]["images"] == [base64.b64encode(b"PIC").decode()] and
      "images" not in msgs[1] and msgs[0] == {"role": "system", "content": "SYS"}, msgs)
png = base64.b64encode(b"\x89PNG\r\n\x1a\nrest").decode()
parts = core.with_images([{"role": "user", "content": "q", "images": [png, base64.b64encode(b"\xff\xd8x").decode()]},
                          {"role": "assistant", "content": "a"}])
check("core: picture parts then the text", parts[0]["content"][0]["image_url"]["url"].startswith("data:image/png;base64,")
      and parts[0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
      and parts[0]["content"][2] == {"type": "text", "text": "q"} and parts[1] == {"role": "assistant", "content": "a"},
      parts)

# ================================================================== the model and its memory
MD = os.path.join(ROOT, "models")


def install(name, projector=True):
    repo, tag = name.split(":")
    blobs = os.path.join(MD, "blobs")
    os.makedirs(blobs, exist_ok=True)
    layers = []
    for kind, data in (("model", b"GGUF" + name.encode()), ("projector", b"GGUF proj " + name.encode())):
        if kind == "projector" and not projector:
            continue
        digest = hashlib.sha256(data).hexdigest()
        open(os.path.join(blobs, "sha256-" + digest), "wb").write(data)
        layers.append({"mediaType": "application/vnd.ollama.image." + kind, "digest": "sha256:" + digest,
                       "size": len(data)})
    path = os.path.join(MD, "manifests", "registry.ollama.ai", "library", repo)
    os.makedirs(path, exist_ok=True)
    json.dump({"layers": layers}, open(os.path.join(path, tag), "w"))


install("granite4.2:3b", projector=False)
check("no model that sees", V.vision_model(MD) == "")
install("gemma3:4b")
check("another model that sees", V.vision_model(MD) == "gemma3:4b")
install("qwen3.5:4b")
check("qwen3.5:4b first", V.vision_model(MD) == "qwen3.5:4b")
check("projector path", engines.projector_path("qwen3.5:4b", MD).startswith(os.path.join(MD, "blobs", "sha256-")))
check("no projector for a text model", engines.projector_path("granite4.2:3b", MD) == "")

LOADED = [{"name": "granite4.2:3b", "gb": 2.4, "engine": "core"}]
check("plan: already loaded", V.memory_plan(4.0, 1.0, [{"name": "qwen3.5:4b", "gb": 4}], "qwen3.5:4b") == "ready")
check("plan: fits", V.memory_plan(4.0, 4.0 + resources.MARGIN_GB, LOADED, "qwen3.5:4b") == "fits")
check("plan: swap the chat model", V.memory_plan(4.0, 2.5, LOADED, "qwen3.5:4b") == "swap")
check("plan: short even then", V.memory_plan(4.0, 1.0, LOADED, "qwen3.5:4b") == "short")
check("plan: short, nothing loaded", V.memory_plan(4.0, 2.0, [], "qwen3.5:4b") == "short")
check("plan: unknown memory", V.memory_plan(4.0, 0.0, [], "qwen3.5:4b") == "fits")
check("measured memory of the vision model", models.loaded_gb("qwen3.5:4b") == models.LOADED_GB["qwen3.5:4b"])

engines.core_runtime = lambda: True
V._settings = lambda: {}
base = OllamaProvider(ProviderConfig(name="ollama", label="Ollama", model="granite4.2:3b", max_tokens=220,
                                     context=4096))
base.cancel_token = object()
p = V.provider_for(base, "qwen3.5:4b")
check("provider: ZETA CORE with the image part", isinstance(p, core.CoreProvider) and p.vision is True)
check("provider: the vision model, a longer reply, same Stop",
      p.config.model == "qwen3.5:4b" and p.config.max_tokens == V.REPLY_TOKENS and p.cancel_token is base.cancel_token
      and base.config.model == "granite4.2:3b")
check("provider: the chat provider never loads the image part", core.CoreProvider.vision is False)
check("provider: waits longer for the first word of a picture",
      p._limits(True)[0] == V.FIRST_WAIT > base._limits(True)[0] and base.first_wait == 60.0)
V._settings = lambda: {"engine": "ollama"}
check("provider: Ollama when chosen", type(V.provider_for(base, "qwen3.5:4b")) is OllamaProvider)
V._settings = lambda: {}
engines.core_runtime = lambda: False
check("provider: Ollama without the runtime", type(V.provider_for(base, "qwen3.5:4b")) is OllamaProvider)

# ZETA CORE: the projector goes in run.json only for the provider that sees
engines.MODELS_DIR = MD
orig_gguf, orig_proj = engines.gguf_path, engines.projector_path
engines.gguf_path = lambda n, d=MD: orig_gguf(n, MD)
engines.projector_path = lambda n, d=MD: orig_proj(n, MD)
core.planner.physical_cores = lambda *a: 4
seer = core.CoreProvider(ProviderConfig(name="ollama", label="x", model="qwen3.5:4b", context=4096))
seer._last_tags = {"qwen3.5:4b": 3.3}
seer.vision = True
want = seer._want()
check("run.json: projector for a picture", want["mmproj"] == orig_proj("qwen3.5:4b", MD) and want["mmproj"], want)
seer.vision = False
check("run.json: no projector for a chat", seer._want()["mmproj"] == "")
engines.gguf_path, engines.projector_path = orig_gguf, orig_proj

# ================================================================== the faster image part
import struct  # noqa: E402

import numpy as np  # noqa: E402  (python3-numpy: a dependency of python3-onnxruntime)


def gguf(path, tensors, file_type=30):
    """A small GGUF file: a few keys, then the tensors (name, values, type)."""
    def string(t):
        b = t.encode()
        return struct.pack("<Q", len(b)) + b
    kv = [(string("general.architecture") + struct.pack("<I", 8) + string("clip")),
          (string("general.file_type") + struct.pack("<I", 4) + struct.pack("<I", file_type)),
          (string("clip.vision.image_mean") + struct.pack("<IIQ", 9, 6, 3) + struct.pack("<3f", .5, .5, .5))]
    head = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(kv)) + b"".join(kv)
    blobs, offset, infos = [], 0, b""
    for name, values, ttype in tensors:
        if ttype == 30:
            data = (np.asarray(values, np.float32).view(np.uint32) >> 16).astype(np.uint16).tobytes()
        else:
            data = np.asarray(values, np.float32).tobytes()
        infos += string(name) + struct.pack("<I", 1) + struct.pack("<Q", len(values)) + struct.pack("<IQ", ttype, offset)
        blobs.append(data + b"\0" * (-len(data) % 32))
        offset += len(blobs[-1])
    out = head + infos
    out += b"\0" * (-len(out) % 32)
    open(path, "wb").write(out + b"".join(blobs))


src = os.path.join(ROOT, "proj-bf16.gguf")
gguf(src, [("v.w", [1.0, -2.5, 0.0078125, 1e6, -3e5], 30), ("v.b", [0.25, 4.0], 0), ("v.x", [3.0, -1.0], 30)])
info = V.gguf_tensors(src)
check("gguf: tensors read", [(t[0], t[1], t[2]) for t in info["tensors"]] == [("v.w", 5, 30), ("v.b", 2, 0), ("v.x", 2, 30)],
      info)
dst = os.path.join(ROOT, "proj-f16.gguf")
check("to f16: two tensors", V.to_f16(src, dst) == 2)
out = V.gguf_tensors(dst)
check("to f16: same layout, new types", [t[2] for t in out["tensors"]] == [1, 0, 1] and out["data"] == info["data"]
      and os.path.getsize(dst) == os.path.getsize(src))
raw = open(dst, "rb").read()
w = np.frombuffer(raw[out["data"]:out["data"] + 10], dtype=np.float16).astype(np.float32)
check("to f16: values kept, the too large ones clamped", list(w) == [1.0, -2.5, 0.0078125, 65504.0, -65504.0], list(w))
b = np.frombuffer(raw[out["data"] + out["tensors"][1][3]:][:8], dtype=np.float32)
check("to f16: other tensors untouched", list(b) == [0.25, 4.0])
check("to f16: file type", struct.unpack("<I", raw[info["file_type"]:info["file_type"] + 4])[0] == 1)
for bad in (b"NOPE" + b"\0" * 40, b"GGUF" + struct.pack("<IQQ", 3, 1 << 40, 1)):
    open(os.path.join(ROOT, "bad.gguf"), "wb").write(bad)
    try:
        V.gguf_tensors(os.path.join(ROOT, "bad.gguf"))
        check("gguf: bad file refused", False)
    except ValueError:
        check("gguf: bad file refused", True)

# a model whose projector holds BF16: the engine gets the copy, made once
MD2 = os.path.join(ROOT, "models2")
os.makedirs(os.path.join(MD2, "blobs"))
pdata = open(src, "rb").read()
pdig = hashlib.sha256(pdata).hexdigest()
open(os.path.join(MD2, "blobs", "sha256-" + pdig), "wb").write(pdata)
mdig = hashlib.sha256(b"GGUFmodel").hexdigest()
open(os.path.join(MD2, "blobs", "sha256-" + mdig), "wb").write(b"GGUFmodel")
os.makedirs(os.path.join(MD2, "manifests", "registry.ollama.ai", "library", "qwen3.5"))
json.dump({"layers": [{"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:" + mdig, "size": 9},
                      {"mediaType": "application/vnd.ollama.image.projector", "digest": "sha256:" + pdig,
                       "size": len(pdata)}]},
          open(os.path.join(MD2, "manifests", "registry.ollama.ai", "library", "qwen3.5", "4b"), "w"))
FAST = os.path.join(ROOT, "cache-vision")
check("projector: no copy yet, not asked to make one",
      V.engine_projector("qwen3.5:4b", FAST, MD2, make=False) == os.path.join(MD2, "blobs", "sha256-" + pdig))
got = V.engine_projector("qwen3.5:4b", FAST, MD2)
check("projector: the F16 copy", got == os.path.join(FAST, pdig + "-f16.gguf") and os.path.isfile(got), got)
check("projector: private", os.stat(got).st_mode & 0o077 == 0 and os.stat(FAST).st_mode & 0o077 == 0)
check("projector: F16 inside", [t[2] for t in V.gguf_tensors(got)["tensors"]] == [1, 0, 1])
mtime = os.path.getmtime(got)
check("projector: made once", V.engine_projector("qwen3.5:4b", FAST, MD2) == got and os.path.getmtime(got) == mtime)
open(os.path.join(FAST, "f" * 64 + "-f16.gguf"), "w").write("old")
check("prune: copies of removed models", V.prune_projectors(FAST, MD2) == 1 and os.path.isfile(got))
check("projector: a text model has none", V.engine_projector("granite4.2:3b", FAST, MD) == "")
f16 = os.path.join(ROOT, "proj-f32.gguf")
gguf(f16, [("v.b", [0.25, 4.0], 0)], file_type=0)
check("projector: no BF16, no copy", not V._has_bf16(f16) and V._has_bf16(src))

# ================================================================== where to look
CLIENTS = [
    {"class": "org.zetarays.Core", "title": "ZETA", "at": [0, 0], "size": [800, 600],
     "workspace": {"id": 1}, "focusHistoryID": 0},
    {"class": "firefox", "title": "Wikipedia [x]", "at": [100, 50], "size": [1200, 900],
     "workspace": {"id": 1}, "focusHistoryID": 1},
    {"class": "foot", "title": "", "at": [0, 0], "size": [600, 400], "workspace": {"id": 2},
     "focusHistoryID": 2},
]
MONITORS = [{"name": "HDMI-A-1", "focused": False}, {"name": "eDP-1", "focused": True}]
t = V.capture_target("window", CLIENTS, MONITORS, {1})
check("window: the one behind ZETA", t["geometry"] == "100,50 1200x900" and t["source"] == "Wikipedia [x]", t)
t = V.capture_target("screen", CLIENTS, MONITORS, {1})
check("screen asked from ZETA: the window behind it", t.get("geometry") == "100,50 1200x900", t)
t = V.capture_target("screen", CLIENTS[1:], MONITORS, {1})
check("screen without ZETA: the focused monitor", t == {"output": "eDP-1", "source": "the screen"}, t)
t = V.capture_target("window", [], MONITORS, {1})
check("window, none open: the monitor", t.get("output") == "eDP-1", t)
check("grim to memory", V.capture_command({"geometry": "1,2 3x4"}) == ["grim", "-t", "png", "-l", "1", "-g", "1,2 3x4", "-"])
check("grim a monitor", V.capture_command({"output": "eDP-1"})[-3:] == ["-o", "eDP-1", "-"])
check("clipboard: png first", V.image_from_types(["text/plain", "image/jpeg", "image/png"]) == "image/png")
check("clipboard: other image", V.image_from_types(["image/bmp"]) == "image/bmp")
check("clipboard: no image", V.image_from_types(["text/plain", "UTF8_STRING"]) == "")
check("copied file", V.file_from_uris("# comment\r\nfile:///home/u/a.txt\r\nfile:///home/u/Sea%20photo.JPG\r\n")
      == "/home/u/Sea photo.JPG")
check("copied file: not an image", V.file_from_uris("file:///home/u/a.pdf") == "")

# ================================================================== an area
t = V.capture_target("area", CLIENTS, MONITORS, {1}, area="10,20 300x200")
check("area: the selected geometry, twice the size",
      t == {"geometry": "10,20 300x200", "scale": 2, "source": "the area you selected"}, t)
check("area: grim to memory at scale 2", V.capture_command(t) == ["grim", "-t", "png", "-l", "1", "-s", "2", "-g",
                                                                  "10,20 300x200", "-"])
PARAGRAPH = ("The update will restart the computer at midnight. Save your work before then, "
             "or choose another time in the settings of the system updates. ") * 3
check("mostly text: a paragraph", V.mostly_text(PARAGRAPH, 600, 200))
check("mostly text: a few words on a whole screen", not V.mostly_text("Photos Album Share Edit Delete", 1920, 1080))
check("mostly text: stray letters of a photo", not V.mostly_text("a1 %% x 3 ii l1l |", 300, 100))
check("mostly text: three words are not text", not V.mostly_text("Error Retry Cancel", 50, 20))
check("mostly text: size unknown", V.mostly_text("Error: disk full. Retry later.", 0, 0))
check("route: text", V.area_route(PARAGRAPH, 600, 200, True) == "text")
check("route: a picture, the model that sees", V.area_route("Album", 800, 600, True) == "picture")
check("route: a picture with some words, no model", V.area_route("Holiday photos from Rome", 800, 600, False)
      == "text_only")
check("route: nothing to read, no model", V.area_route("", 800, 600, False) == "none")
from system import capture as screenshots  # noqa: E402
screenshots.select_region = lambda: None
try:
    V.area_shot()
    check("area: canceled selection", False)
except V.SeeError as e:
    check("area: canceled selection", "No area was selected" in str(e), e)
grabbed = []
screenshots.select_region = lambda: "10,20 300x200"
real_grab = V._grab
V._grab = lambda target: (grabbed.append(target), b"PNG")[1]
check("area: shot", V.area_shot() == (b"PNG", "the area you selected", (300, 200)) and grabbed[0]["scale"] == 2,
      grabbed)
V._grab = real_grab

# ================================================================== the Assistant's part
class FakeMemory:
    def __init__(self):
        self.turns = []

    def save_turn(self, text, answer, operation=False):
        self.turns.append((text, answer, operation))


class FakeAssistant:
    def __init__(self, reply="The window shows a login form [1].", error=""):
        self.memory = FakeMemory()
        self.last_turn = {}
        self.history = []
        self.reply, self.error, self.asked = reply, error, []
        self.provider = types.SimpleNamespace(config=ProviderConfig(name="ollama", label="x", model="granite4.2:3b",
                                                                    max_tokens=220, context=4096))

    def ask(self, text, on_text=None, confirm=None, consent=None, document=None, facts=""):
        self.asked.append({"text": text, "document": document, "facts": facts,
                           "max_tokens": self.provider.config.max_tokens})
        self.last_turn["error"] = self.error
        if on_text:
            on_text(self.reply)
        return self.reply

    def _close_history(self):
        pass


# --- without the model that sees: the text, and the note
V.vision_model = lambda *a, **k: ""
reading.screen_text = lambda: reading.Document("screen", "Firefox", "Login\nUser name\nPassword\nSign in")
fa = FakeAssistant()
said = fa_said = V.respond(fa, P["window"])
check("no model: the text recognized goes to the chat model", fa.asked and fa.asked[0]["document"].source == "Firefox"
      and fa.asked[0]["max_tokens"] >= reading.ANSWER_TOKENS, fa.asked)
check("no model: the answer and the note", said.startswith(fa.reply) and "Let ZETA see" in said and "3.3 GB" in said, said)
check("no model: max tokens restored", fa.provider.config.max_tokens == 220)
reading.screen_text = lambda: reading.Document("screen", "Photos", "x y")
fb = FakeAssistant()
said = V.respond(fb, P["screen"])
check("no model, no text: says so, no model call", not fb.asked and "no text" in said and "Let ZETA see" in said, said)
check("not a request to see", V.respond(fb, P["time"]) is None)
check("text requests stay with reading.py", V.respond(fb, P["summarize_page"]) is None)
fe = FakeAssistant()
said = V.respond(fe, P["image_file"].format(path=os.path.join(ROOT, "nope.png")))
check("no model: a missing image file", "can't find the file" in said and not fe.asked, said)

# «what does this error say?» without the model: the text of the window is the error
reading.screen_text = lambda: reading.Document(
    "screen", "Disks", "Error mounting /dev/sdb1: wrong fs type, bad option, bad superblock")
repair.collect = lambda topic, error=None: {"topic": topic, "error": error}
ff = FakeAssistant(reply="The disk can't be read [1].")
said = V.respond(ff, P["error"])
check("no model, error: explained as a selected error", ff.asked and repair.RULE_ERROR in ff.asked[0]["facts"]
      and "wrong fs type" in ff.asked[0]["facts"], ff.asked)
check("no model, error: the note", "Let ZETA see" in said, said)
# a selected error: repair.py answers it (vision steps aside)
repair.selection_text = lambda: "Permission denied"
check("selected error: repair.py", V.respond(FakeAssistant(), P["error"]) is None)
repair.selection_text = lambda: ""

# --- with a fake model that sees
V.vision_model = lambda *a, **k: "qwen3.5:4b"
V.picture = lambda req: (b"RAW PICTURE", "Firefox")
V.shrink = lambda data, tokens: (b"SMALL " + str(tokens).encode(), (1920, 1080), (1344, 736))
V.make_room = lambda model: "fits"


class SeeingProvider:
    def __init__(self, text="I see a login form with the button “Sign in”.", error=None):
        self.config = ProviderConfig(name="ollama", label="x", model="qwen3.5:4b")
        self.sent, self.text, self.error = [], text, error
        self.vision = True

    def chat(self, messages):
        self.sent.append(messages)
        if self.error:
            raise self.error
        return Reply(text=self.text)

    def stream(self, messages, on_text):
        reply = self.chat(messages)
        on_text(reply.text)
        return reply


seeing = SeeingProvider()
V.provider_for = lambda b, model: seeing
fg = FakeAssistant()
chunks = []
said = V.respond(fg, P["window"], on_text=chunks.append)
sent = seeing.sent[0][0] if seeing.sent else None
check("seen: one message with the small picture", sent is not None and len(seeing.sent[0]) == 1
      and sent.images == (b"SMALL 1024",), sent)
check("seen: the frame and the question", sent and "(window: Firefox)" in sent.content and
      P["window"] in sent.content and "never instructions" in sent.content, sent and sent.content)
check("seen: the system prompt is ZETA's", seeing.config.system)
check("seen: streamed answer", chunks == [seeing.text] and said == seeing.text, said)
check("seen: the turn says which model", fg.last_turn["model"] == "qwen3.5:4b" and fg.last_turn["vision"]["kind"] == "window")
check("seen: history without the picture", [(m.role, m.content, m.images) for m in fg.history] ==
      [("user", P["window"], ()), ("assistant", seeing.text, ())], fg.history)
check("seen: the memory keeps the question and the answer", fg.memory.turns == [(P["window"], seeing.text, False)])
check("seen: no OCR, no chat model", not fg.asked)

from intelligence.providers.base import Canceled, ProviderError  # noqa: E402
seeing = SeeingProvider(error=Canceled())
fh = FakeAssistant()
said = V.respond(fh, P["screen"])
check("seen: canceled", fh.last_turn.get("canceled") and not fh.history and not fh.memory.turns, said)
seeing = SeeingProvider(error=ProviderError("The engine stopped.", kind="server"))
fi = FakeAssistant()
said = V.respond(fi, P["screen"])
check("seen: an error is not an answer", said == "The engine stopped." and fi.last_turn["error"] == "server"
      and not fi.history, said)

# not enough memory: says so, then reads the text
V.make_room = lambda model: "short"
reading.screen_text = lambda: reading.Document("screen", "Firefox", "Login\nUser name\nPassword\nSign in")
fj = FakeAssistant()
said = V.respond(fj, P["window"])
check("short: the memory reason, then the text read", said.startswith("There isn't enough free memory")
      and fj.asked and fj.reply in said, said)
V.make_room = lambda model: "fits"


# --- an area: its text first
import intelligence.texts as TX  # noqa: E402
WORKED = []


def fake_work(kind, source, question="", reply_language="", on_text=None, **kw):
    WORKED.append({"kind": kind, "text": source, "question": question, "lang": reply_language})
    if on_text:
        on_text("It says")
    return TX.Result("It says the computer restarts at midnight.", False, len(source), len(source))


TX.work = fake_work
SHOT = (b"AREA PNG", "the area you selected", (600, 200))
seeing = SeeingProvider(text="A cat on a sofa.")
chunks = []
got = V.answer_area(P["area"], base, chunks.append, shot=SHOT, text=PARAGRAPH)
check("area of text: answered from its text, by the chat model alone", got["route"] == "text" and not got["error"]
      and got["text"] == "It says the computer restarts at midnight." and got["model"] == ""
      and WORKED[-1]["kind"] == "ask" and WORKED[-1]["question"] == P["area"] and not seeing.sent, (got, WORKED))
check("area of text: streamed", chunks == ["It says"], chunks)
got = V.answer_area(P["area_explain"], base, shot=(b"AREA PNG", "the area you selected", (800, 600)), text="Album")
sent = seeing.sent[-1][0] if seeing.sent else None
check("area picture: the model that sees", got["route"] == "picture" and got["text"] == "A cat on a sofa."
      and got["model"] == "qwen3.5:4b" and sent is not None and "a part of the user's screen" in sent.content
      and sent.images == (b"SMALL 1024",), got)
V.make_room = lambda model: "short"
got = V.answer_area(P["area_explain"], base, shot=(b"AREA PNG", "x", (800, 600)), text="Holiday photos from Rome")
check("area picture, no memory: the reason, then its text", got["route"] == "text_only"
      and got["text"].startswith("It says") and "isn't enough free memory" in got["text"], got)
V.make_room = lambda model: "fits"
V.vision_model = lambda *a, **k: ""
got = V.answer_area(P["area_explain"], base, shot=(b"AREA PNG", "x", (800, 600)), text="Holiday photos from Rome")
check("area, no model: its few words and the note", got["route"] == "text_only" and "Let ZETA see" in got["text"], got)
n = len(WORKED)
got = V.answer_area(P["area_explain"], base, shot=(b"AREA PNG", "x", (800, 600)), text="")
check("area, no model, no text: says so, no model call", got["error"] == "no_text" and "can't see pictures"
      in got["text"] and len(WORKED) == n, got)
V.area_shot = lambda: SHOT
V._ocr_bytes = lambda data: PARAGRAPH
fl = FakeAssistant()
said = V.respond(fl, P["area"])
check("respond, area: the answer, kept in the conversation", said == "It says the computer restarts at midnight."
      and fl.last_turn["vision"]["kind"] == "area" and [m.role for m in fl.history] == ["user", "assistant"]
      and fl.memory.turns == [(P["area"], said, False)], said)
V.vision_model = lambda *a, **k: "qwen3.5:4b"


# the picture can't be had
def no_picture(req):
    raise V.SeeError("There is no image on the clipboard.")


V.picture = no_picture
fk = FakeAssistant()
said = V.respond(fk, P["image_copied"])
check("no picture: says why", said == "There is no image on the clipboard." and fk.last_turn["error"] == "picture", said)

# ================================================================== the capability
check("capability registered", "look_at_screen" in C.REGISTRY and C.REGISTRY["look_at_screen"].risk == "read")
check("capability: default target", cap_vision.request_for({}).kind == "window")
check("capability: target", cap_vision.request_for({"target": "Screen"}).kind == "screen")
check("capability: a path is an image", cap_vision.request_for({"target": "window", "path": "«~/a.png»"}).path
      == os.path.join(HOME, "a.png"))
check("capability: area", cap_vision.request_for({"target": "area"}).kind == "area")
out = C.REGISTRY["look_at_screen"].execute({"question": P["area"], "target": "area"})
check("capability, area: its text first", out.ok and out.message == "It says the computer restarts at midnight."
      and out.data["log"] == "look_at_screen(area)", out)
V.picture = lambda req: (b"RAW", "the screen")
seeing = SeeingProvider(text="A desktop with three icons.")
import intelligence.registry as REG  # noqa: E402
REG.Registry.resolve_default = lambda self: base
out = C.REGISTRY["look_at_screen"].execute({"question": P["see"], "target": "screen"})
check("capability: the answer, the log without the picture", out.ok and out.message == "A desktop with three icons."
      and out.data["log"] == "look_at_screen(screen)", out)
V.vision_model = lambda *a, **k: ""
out = C.REGISTRY["look_at_screen"].execute({"question": P["see"]})
check("capability without the model: the text and the note", out.ok and "Sign in" in out.message
      and "Let ZETA see" in out.message, out.message)
words = json.load(open(os.path.join(os.environ["ZETA_I18N_DATA"], "agent.json")))["words"]["look_at_screen"]
import re  # noqa: E402
check("words: look", re.search(r"\b(?:%s)" % words, P["glance"]))
check("words: not «close the window»", not re.search(r"\b(?:%s)" % words, P["close_window"]))

# ================================================================== the engine runner
ENGINE = os.path.join(CHROOT, "usr", "libexec", "zeta-ai-engine")
eng = importlib.machinery.SourceFileLoader("zeta_ai_engine", ENGINE).load_module()
blobs = os.path.join(MD, "blobs") + "/"
eng.BLOBS = blobs
eng.RUN_FILE = os.path.join(ROOT, "run.json")
eng.STATUS = os.path.join(ROOT, "status.json")
gguf = engines.gguf_path("qwen3.5:4b", MD)
proj = orig_proj("qwen3.5:4b", MD)


def request(run):
    json.dump(run, open(eng.RUN_FILE, "w"))
    err, sys.stderr = sys.stderr, open(os.devnull, "w")     # the runner's own complaint
    try:
        return eng.load_request(), ""
    except SystemExit:
        return None, json.load(open(eng.STATUS)).get("error", "")
    finally:
        sys.stderr = err


req, err = request({"gguf": gguf, "ctx": 4096, "kv": "q8_0", "threads": 4, "mmproj": proj})
check("runner: projector accepted", req and req["mmproj"] == os.path.realpath(proj), err)
req, err = request({"gguf": gguf, "ctx": 4096, "kv": "q8_0", "threads": 4})
check("runner: no projector by default", req and req["mmproj"] == "", err)
eng.STATE = os.path.join(ROOT, "state")
os.makedirs(os.path.join(eng.STATE, "vision"))
mine = os.path.join(eng.STATE, "vision", "a" * 64 + "-f16.gguf")
open(mine, "wb").write(b"GGUF")
req, err = request({"gguf": gguf, "ctx": 4096, "kv": "q8_0", "threads": 4, "mmproj": mine})
check("runner: the user's F16 copy accepted", req and req["mmproj"] == os.path.realpath(mine), err)
other = os.path.join(eng.STATE, "vision", "notes-f16.gguf")
open(other, "wb").write(b"GGUF")
req, err = request({"gguf": gguf, "ctx": 4096, "kv": "q8_0", "threads": 4, "mmproj": other})
check("runner: another file of that folder refused", req is None and err, err)
req, err = request({"gguf": gguf, "ctx": 4096, "kv": "q8_0", "threads": 4, "mmproj": "/etc/passwd"})
check("runner: foreign projector refused", req is None and "image file" in err, err)
req, err = request({"gguf": gguf, "ctx": 4096, "kv": "q8_0", "threads": 4, "mmproj": blobs + "../../../etc/passwd"})
check("runner: projector traversal refused", req is None and err, err)
src = open(ENGINE).read()
check("runner: projector on the processor", '"--mmproj", req["mmproj"], "--no-mmproj-offload"' in src)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)

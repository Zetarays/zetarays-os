# SPDX-License-Identifier: GPL-3.0-or-later
"""The model of a bench session: ZETA's own Ollama provider, set up as
cap_computer.model_call sets it (temperature 0, thinking off through
models.thinks, cap_computer.REPLY_TOKENS, the picture sized for the
machine profile by vision.image_budget/fit_size), talking to the local
Ollama at 127.0.0.1:11434. Only the picture resize differs: ZETA uses
GdkPixbuf or ImageMagick (vision.shrink), absent on a Mac, so Pillow makes
the same size here when they are missing.

Every call is timed and kept (Call), so the bench can tell the loop's own
steps from the grounding calls."""
import io
import time
from dataclasses import dataclass, field


@dataclass
class Call:
    kind: str            # "step" | "ground" | "read" | "plan" | "decide" | "other"
    seconds: float
    image: bool
    reply: str
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass
class Recorder:
    calls: list = field(default_factory=list)

    def steps(self):
        return [c for c in self.calls if c.kind == "step"]


def _kind(system: str, user: str) -> str:
    from intelligence.agent import computer as C
    ground = getattr(C, "GROUND", "")
    if ground and user.startswith(ground.split("{", 1)[0]):
        return "ground"
    read = getattr(C, "READ", "")
    if read and user.startswith(read.split("{", 1)[0].split("[", 1)[0]):
        return "read"
    if system:
        return "step"
    return "plan" if user.startswith("List the steps") else "other"


def _shrink(path: str, budget: int) -> bytes:
    from intelligence import vision as V
    with open(path, "rb") as f:
        data = f.read()
    try:
        return V.shrink(data, budget)[0]
    except Exception:  # noqa: BLE001 - no GdkPixbuf / ImageMagick here: the same size with Pillow
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        size = V.fit_size(img.width, img.height, budget)
        if size != (img.width, img.height):
            img = img.resize(size, Image.LANCZOS)
        out = io.BytesIO()
        if img.mode in ("RGBA", "LA", "P"):
            img.save(out, "PNG")
        else:
            img.convert("RGB").save(out, "JPEG", quality=90)
        return out.getvalue()


def ollama_call(model: str, profile: str = "8gb", recorder: Recorder | None = None, full_picture=False,
                stream: bool = True, decide: bool = True):
    """call(system, user, image_path, on_text=None) -> text, as
    cap_computer.SessionModel's: the answer streams (`streams`, `last_cut`)
    and call.decide(question) is the session's yes or no (on 8 GB the same
    model, cap_computer._yes_no). `stream`/`decide` False: the W4 setup."""
    from intelligence import models, vision as V
    from intelligence.agent import cap_computer as CC
    from intelligence.providers.base import Message, ProviderConfig
    from intelligence.providers.ollama import OllamaProvider
    reply_tokens = getattr(CC, "REPLY_TOKENS", 120)
    prov = OllamaProvider(ProviderConfig(name="ollama", label="Ollama", model=model, temperature=0.0,
                                         max_tokens=reply_tokens, stream=False,
                                         endpoint="http://127.0.0.1:11434"))
    prov._check_memory = lambda: None          # a Mac has no /proc/meminfo: Ollama itself decides here
    budget = V.image_budget(models.context_size(profile), reply=reply_tokens, profile=profile)
    rec = recorder if recorder is not None else Recorder()

    class Call_:
        streams = stream
        last_cut = False

        def __call__(self, system: str, user: str, image: str = "", on_text=None) -> str:
            prov.config.system = system
            prov.config.max_tokens = reply_tokens
            images = ()
            if image:
                if full_picture:
                    with open(image, "rb") as f:
                        images = (f.read(),)
                else:
                    images = (_shrink(image, budget),)
            t = time.monotonic()
            messages = [Message("user", user, images=images)]
            c = Call(_kind(system, user), 0.0, bool(images), "")
            rec.calls.append(c)

            def piece(text):
                c.reply += text
                on_text(text)          # a Cut raised here ends the request, as in the session
            try:
                if on_text is not None and stream:
                    reply = prov.stream(messages, piece)
                else:
                    reply = prov.chat(messages)
                    c.reply = reply.text
                c.tokens_in, c.tokens_out = reply.input_tokens, reply.output_tokens
            finally:
                c.seconds = time.monotonic() - t
            self.last_cut = bool(getattr(reply, "cut", False))
            return reply.text

        def decide(self, question: str):
            t = time.monotonic()
            answer = CC._yes_no(prov, question)
            rec.calls.append(Call("decide", time.monotonic() - t, False, str(answer)))
            return answer

    call = Call_()
    if not decide:
        call.decide = None
    call.recorder = rec
    call.budget = budget
    return call


def scripted_call(lines, recorder: Recorder | None = None):
    """A stand-in model that answers the loop's steps from a script (the
    fixture's oracle), and grounding calls with the box of the named
    target taken from `boxes` (set by the bench per observation)."""
    rec = recorder if recorder is not None else Recorder()
    queue = list(lines)
    state = {"ground": None}

    def call(system: str, user: str, image: str = "") -> str:
        kind = _kind(system, user)
        if kind == "ground":
            reply = state["ground"](user) if state["ground"] else "[]"
        elif kind == "read":
            reply = state["read"](user) if state.get("read") else ""
        elif kind == "step":
            reply = queue.pop(0) if queue else 'done "script ended"'
        else:
            reply = "1. step"
        rec.calls.append(Call(kind, 0.0, bool(image), reply))
        return reply
    call.recorder = rec
    call.state = state
    return call

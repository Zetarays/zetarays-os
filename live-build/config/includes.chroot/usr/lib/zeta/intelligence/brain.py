# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's brain at the first start of a lite system (6.0).

The lite image (build.sh LITE=1) has everything but the chat models: about
4.7 GB less to download. Until a chat model is on the computer, ZETA answers
the exact answers and commands that need no model, and says that her brain
is not downloaded yet (missing_text). The welcome (core/firstrun.py) and
Settings › AI (ui/brain_group.py) offer "Download ZETA's brain" with its size:
the model models.preferred() puts first for this computer among the pinned
ones (target), plus the pinned embedding model when it is missing.

One click starts /usr/libexec/zeta-brain (run() below) for this user, detached
from the window that started it:

  idle ──start──> downloading ──pause──> paused ──start──> downloading
                       │                                       │
                       └──────────── all files here ───────────┘
                                         │
                                    installing ──> done
     any step ──> failed (reason) ──start──> downloading (from where it stopped)

The files come from the official Ollama registry, each resumed with an HTTP
range where it stopped and checked against the SHA-256 of the manifests
pinned in the image (intelligence/model_store.py, the code the build uses).
They wait in ~/.cache/zeta/brain/blobs; the root helper zeta-brain-install
copies them into Ollama's store, checking every byte again, and restarts
Ollama. The progress is ~/.cache/zeta/brain/state.json, written at most once a
second: the windows watch it (a file monitor, no timer). Nothing runs when no
download was asked for. Only the digests of the pinned files are sent, with
ZETA's User-Agent.
"""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import time

from i18n import fmt_number, tr
from system import atomic_write

from . import engines, model_store as store, models, resources

STATE_DIR = os.path.expanduser("~/.cache/zeta/brain")
WORKER = "/usr/libexec/zeta-brain"
HELPER = "/usr/libexec/zeta-brain-install"
MARGIN = 1_000_000_000          # bytes left free on each disk after the download
WRITE_EVERY = 1.0               # seconds between two progress writes
ACTIVE = ("downloading", "installing")
# The memory ZETA's local AI needs, as README.md states it ("8 GB, 4 GB
# without the local AI"; system/hardware_check.py AI_RAM_GB says the same).
AI_RAM_GB = 8


# --- what this computer needs -----------------------------------------------------

def chat_installed(store_dir: str = store.STORE) -> list[str]:
    """The chat models on the disk (any, pinned or downloaded by the user)."""
    return sorted(n for n in engines.installed_on_disk(store_dir)
                  if not models.is_embedding(n) and not models.is_cloud(n))


def needed(store_dir: str = store.STORE) -> bool:
    """Ollama's store is here but holds no chat model: ZETA has no brain on
    this computer (False without a store: not a ZETA RAYS system)."""
    return os.path.isdir(store_dir) and not chat_installed(store_dir)


def target(pins: str = store.PINS) -> str:
    """The chat model to download: the first of models.preferred() that is
    pinned (a 32 GB computer prefers a model the image never carried: the
    best pinned one comes first, the larger one stays a download in
    Settings › AI)."""
    chat = [m for m in store.pinned(pins) if not models.is_embedding(m)]
    for want in models.preferred():
        if want in chat:
            return want
    return chat[0] if chat else ""


def fits(model: str = "") -> bool:
    """Whether `model` (default: target()) can run on this computer's
    memory: loaded, it stays within the share of the RAM the zeta-ai-tier
    generator lets the AI service and ZETA CORE's engine use (MemoryMax of
    models.SERVICE_LIMITS and ENGINE_LIMITS, the smaller of the two). On a
    4 GB computer that is about 2.3 GB, and the smallest pinned model needs
    2.65: no model fits. True when the memory is unknown, or when ZETA runs
    on a graphics card (the model is in the card's memory)."""
    total = resources.total_memory_gb()
    if total <= 0:
        return True
    try:
        if models.card_tier():
            return True
    except Exception:  # noqa: BLE001 - no card information: judge by the RAM
        pass
    model = model or target()
    if not model:
        return True
    tier = models.ram_tier(resources.nominal_memory_gb())
    share = min(models.SERVICE_LIMITS[tier][1], models.ENGINE_LIMITS[tier][1]) / 100
    return models.loaded_gb(model) <= total * share


def too_small(store_dir: str = store.STORE, pins: str = store.PINS) -> bool:
    """ZETA has no brain here and none would fit this computer's memory:
    nothing is offered for download (a 4 GB computer with the lite image)."""
    return needed(store_dir) and not fits(target(pins))


def too_small_text() -> str:
    """What Settings and the doctor say on such a computer (third person)."""
    return tr("This computer has {ram} GB of RAM: ZETA's brain needs {ai} GB, so it isn't "
              "downloaded here. ZETA opens apps, changes settings and gives exact answers, "
              "but can't chat or write.").format(
        ram=fmt_number(resources.nominal_memory_gb(), 0), ai=AI_RAM_GB)


def wanted(store_dir: str = store.STORE, pins: str = store.PINS) -> list[str]:
    """The models to download when no chat model is here: the target, and
    the pinned embedding models that are missing too. [] when ZETA has a
    brain already."""
    if not needed(store_dir):
        return []
    out = [target(pins)] + [m for m in store.pinned(pins) if models.is_embedding(m)]
    return [m for m in out if m and not store.installed(m, store_dir, pins)]


def missing_blobs(names, store_dir: str = store.STORE, pins: str = store.PINS):
    """[(model, digest, size)] of the files not in the store yet (a file two
    models share once)."""
    out, seen = [], set()
    for model in names:
        for digest, size in store.blobs(store.load_pin(model, pins)):
            if digest not in seen and not store.has_blob(store.blob_path(store_dir, digest), size):
                seen.add(digest)
                out.append((model, digest, size))
    return out


def _staged(state_dir: str, digest: str) -> str:
    return store.blob_path(state_dir, digest)


def file_size(path: str) -> int:
    """The size of a file, 0 when it is not there (also for the encyclopedia)."""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def downloaded(blobs, state_dir: str = STATE_DIR) -> int:
    """Bytes already here of these files (complete or in part)."""
    return sum(min(size, file_size(_staged(state_dir, d)) or file_size(_staged(state_dir, d) + ".partial"))
               for _m, d, size in blobs)


def offer(store_dir: str = store.STORE, pins: str = store.PINS, state_dir: str = STATE_DIR) -> dict:
    """What the welcome and Settings offer: {"model", "models", "total",
    "left"} (bytes; "left" is what still has to come from the internet).
    {} when nothing is needed, and when the brain would not fit this
    computer's memory (too_small: a download it could not run)."""
    names = wanted(store_dir, pins)
    if not names or not fits(names[0]):
        return {}
    blobs = missing_blobs(names, store_dir, pins)
    total = sum(size for _m, _d, size in blobs)
    return {"model": names[0], "models": names, "total": total,
            "left": total - downloaded(blobs, state_dir)}


def gb(n: int) -> str:
    return "%.1f" % (n / 1e9)


# --- the state file -----------------------------------------------------------------

def _state_path(state_dir: str) -> str:
    return os.path.join(state_dir, "state.json")


def _lock_path(state_dir: str) -> str:
    return os.path.join(state_dir, "lock")


def _pause_path(state_dir: str) -> str:
    return os.path.join(state_dir, "pause")


def write_state(state_dir: str, state: str, **fields) -> dict:
    data = dict(fields, state=state, time=int(time.time()))
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    atomic_write(_state_path(state_dir), json.dumps(data), 0o600)
    return data


def worker_running(state_dir: str = STATE_DIR) -> bool:
    """A download holds the lock (it is released when its process ends)."""
    try:
        fd = os.open(_lock_path(state_dir), os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def read_state(state_dir: str = STATE_DIR) -> dict:
    """The state ({"state": "idle"} when nothing was asked). A download or an
    installation whose process is gone (logout, power cut) is "paused"."""
    try:
        with open(_state_path(state_dir), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"state": "idle"}
    if not isinstance(data, dict) or data.get("state") not in (
            "idle", "downloading", "paused", "installing", "done", "failed"):
        return {"state": "idle"}
    if data["state"] in ACTIVE and not worker_running(state_dir):
        data["state"] = "paused"
    return data


def status_text(data: dict) -> str:
    """One sentence for the state, for Settings and the welcome."""
    state, done, total = data.get("state"), data.get("done", 0), data.get("total", 0)
    if state == "downloading":
        return tr("Downloading ZETA's brain: {done} of {total} GB.").format(done=gb(done), total=gb(total))
    if state == "paused":
        return tr("Paused at {done} of {total} GB. Click Resume to go on from there.").format(
            done=gb(done), total=gb(total))
    if state == "installing":
        return tr("Checking the files and installing ZETA's brain…")
    if state == "done":
        return tr("ZETA's brain is ready.")
    if state == "failed":
        return failure_text(data.get("reason", ""), data.get("need", 0))
    return ""


def failure_text(reason: str, need: int = 0) -> str:
    if reason == "offline":
        return tr("No internet connection. Connect and click Resume: the download goes on "
                  "from where it stopped.")
    if reason == "disk":
        return tr("Not enough free disk space: ZETA's brain needs {need} GB.").format(need=gb(need))
    if reason == "digest":
        return tr("A downloaded file was damaged and has been deleted. Click Resume to "
                  "download it again.")
    if reason == "live":
        return tr("In the live session ZETA's brain would fill the memory: install ZETA RAYS "
                  "first, then download it.")
    if reason == "canceled":
        return tr("The installation was canceled. Click Resume to try again.")
    if reason == "admin":
        return tr("Installing ZETA's brain needs an administrator's password, and it was not "
                  "accepted. Click Resume and enter it, or ask an administrator of this computer.")
    if reason == "busy":
        return tr("ZETA's brain is being installed for another account. Click Resume when it ends.")
    if reason == "http":
        return tr("The download server didn't answer as expected. Try again later.")
    return tr("ZETA's brain couldn't be installed. Click Resume to try again.")


def missing_text(store_dir: str = store.STORE) -> str:
    """ZETA's answer to a question that needs the model, while it is missing
    (on a computer it would not fit: that it needs more memory, and no
    invitation to download it)."""
    if not fits(target()):
        return tr("This computer has {ram} GB of RAM and my brain needs {ai} GB, so I can't "
                  "chat or write here. I can already open apps, change settings and give exact "
                  "answers.").format(ram=fmt_number(resources.nominal_memory_gb(), 0), ai=AI_RAM_GB)
    info = offer(store_dir)
    return tr("My brain isn't downloaded yet, so I can't chat or write. I can already open "
              "apps, change settings and give exact answers. Download it in Settings › AI "
              "› ZETA's Brain ({size} GB).").format(size=gb(info.get("left", 0) if info else 0))


# --- starting and pausing (from a window) ------------------------------------------

def live_session() -> bool:
    from core.firstrun import live_session as live
    return live()


def start(state_dir: str = STATE_DIR, command=(WORKER,)) -> bool:
    """Start (or resume) the download for this user; False when it can't
    start here (the reason is in the state). command: the worker to start
    (the offline encyclopedia uses the same states with its own worker)."""
    if live_session():
        write_state(state_dir, "failed", reason="live")
        return False
    try:
        os.unlink(_pause_path(state_dir))
    except OSError:
        pass
    if worker_running(state_dir):
        return True
    from system import spawn
    return spawn(list(command))


def pause(state_dir: str = STATE_DIR) -> None:
    """Ask the download to stop after the current megabyte (it keeps what
    it has: Resume goes on from there)."""
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    with open(_pause_path(state_dir), "w", encoding="utf-8"):
        pass


def pause_requested(state_dir: str = STATE_DIR) -> bool:
    return os.path.exists(_pause_path(state_dir))


# --- the download itself (zeta-brain, one process per user) -------------------------

def take_lock(state_dir: str):
    """The download lock of state_dir: an open descriptor, released when it
    is closed or the process ends; None when another download holds it."""
    lock = os.open(_lock_path(state_dir), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock)
        return None
    return lock


def space_problem(store_dir: str, state_dir: str, left: int, total: int) -> int:
    """The bytes the download needs when they are not free, else 0. The
    files wait in the home folder (`left` still to come) and are then copied
    into the store (`total`); on one disk both count."""
    try:
        home, dest = os.stat(state_dir).st_dev, os.stat(store_dir).st_dev
        free_home = shutil.disk_usage(state_dir).free
        free_dest = shutil.disk_usage(store_dir).free
    except OSError:
        return 0
    if home == dest:
        need = left + total + MARGIN
        return need if free_home < need else 0
    if free_home < left + MARGIN:
        return left + MARGIN
    return total + MARGIN if free_dest < total + MARGIN else 0


def install_with_helper(names) -> tuple[str, str]:
    """Copy the files into Ollama's store as root (zeta-brain-install, via
    pkexec): ("", "") when done, else (reason, detail)."""
    try:
        p = subprocess.run(["pkexec", HELPER] + list(names), capture_output=True, text=True,
                           timeout=1800)
    except subprocess.TimeoutExpired:
        return "canceled", ""             # nobody answered the password window: Resume asks again
    except (OSError, subprocess.SubprocessError) as e:
        return "install", str(e)
    if p.returncode == 126:
        return "canceled", ""
    if p.returncode == 127:
        return "admin", ""                # this account may not, or the password was wrong
    if p.returncode != 0:
        last = (p.stdout.strip().splitlines() or ["{}"])[-1]
        try:
            result = json.loads(last)
        except ValueError:
            result = None
        if not isinstance(result, dict):
            return "install", last[:200]
        error = str(result.get("error", ""))
        return (error if error in ("disk", "digest", "busy") else "install"), str(result.get("detail", ""))
    return "", ""


class _Progress:
    """Writes the state while a file comes, at most once every WRITE_EVERY."""

    def __init__(self, state_dir, model, base, total):
        self.state_dir, self.model, self.base, self.total = state_dir, model, base, total
        self.last = 0.0

    def __call__(self, in_file):
        now = time.monotonic()
        if now - self.last >= WRITE_EVERY:
            self.last = now
            write_state(self.state_dir, "downloading", model=self.model,
                        done=self.base + in_file, total=self.total)


def run(store_dir: str = store.STORE, pins: str = store.PINS, state_dir: str = STATE_DIR,
        registry: str = store.REGISTRY, install=install_with_helper, user_agent: str = "") -> int:
    """Download what offer() lists, then install it. One at a time per user
    (a second call returns at once). Exit code 0 also when paused."""
    os.makedirs(os.path.join(state_dir, "blobs"), mode=0o700, exist_ok=True)
    lock = take_lock(state_dir)
    if lock is None:
        return 0
    try:
        return _run(store_dir, pins, state_dir, registry, install, user_agent)
    finally:
        os.close(lock)


def _run(store_dir, pins, state_dir, registry, install, user_agent) -> int:
    try:
        names = wanted(store_dir, pins)
        blobs = missing_blobs(names, store_dir, pins)
    except store.StoreError:
        write_state(state_dir, "failed", reason="pin")
        return 1
    if not names:
        write_state(state_dir, "done")
        return 0
    total = sum(size for _m, _d, size in blobs)
    have = downloaded(blobs, state_dir)
    need = space_problem(store_dir, state_dir, total - have, total)
    if need:
        write_state(state_dir, "failed", reason="disk", need=need, done=have, total=total)
        return 1
    if not user_agent:
        from .websearch import _user_agent
        user_agent = _user_agent()
    write_state(state_dir, "downloading", model=names[0], done=have, total=total)
    for model, digest, size in blobs:
        staged = _staged(state_dir, digest)
        if file_size(staged) == size:
            continue
        base = downloaded(blobs, state_dir) - file_size(staged + ".partial")
        try:
            complete = store.download_blob(
                store.blob_url(model, digest, registry), staged + ".partial", digest, size,
                user_agent, _Progress(state_dir, names[0], base, total),
                lambda: pause_requested(state_dir))
        except store.StoreError as e:
            done = downloaded(blobs, state_dir)
            write_state(state_dir, "failed", reason=e.kind, model=names[0], done=done, total=total,
                        need=space_problem(store_dir, state_dir, total - done, total) or total + MARGIN)
            return 1
        if not complete:
            write_state(state_dir, "paused", model=names[0],
                        done=downloaded(blobs, state_dir), total=total)
            return 0
        os.replace(staged + ".partial", staged)
    write_state(state_dir, "installing", model=names[0], done=total, total=total)
    reason, detail = install(names)
    if reason == "digest":
        # a waiting file changed after it was checked: it comes again
        for _m, digest, size in blobs:
            path = _staged(state_dir, digest)
            if os.path.exists(path) and not store.verified(path, digest, size):
                os.unlink(path)
    if reason:
        write_state(state_dir, "failed", reason=reason, detail=detail, model=names[0],
                    done=downloaded(blobs, state_dir), total=total, need=total + MARGIN)
        return 1
    for _m, digest, _s in blobs:
        try:
            os.unlink(_staged(state_dir, digest))
        except OSError:
            pass
    write_state(state_dir, "done", model=names[0], done=total, total=total)
    return 0

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""zeta-pointer (6.0): the command protocol of ZETA's pointer helper
(usr/share/zeta/pointer-src/zeta-pointer.c, built in the image by hook 0410)
and how system/computer_io.py talks to it.

With a C compiler (no Wayland needed), the real program is compiled against
small stand-ins of libwayland-client, the two generated protocol headers and
libxkbcommon that write every request it makes to a log. Checked:
  - "ready" first; every command answered "ok" or "error <code>";
  - move, down/up, click (middle, double, triple), scroll (the axis before
    its source, as Hyprland needs), keydown/keyup with the modifiers sent,
    release, bad lines refused (negative or huge numbers, unknown words,
    too long lines);
  - the end of its input, SIGTERM, and no virtual pointer: everything held
    is released, the devices destroyed;
  - computer_io's real drag, click, scroll, hold and release through it.
Always (also without a compiler): hook 0410 builds exactly those files,
fails the build when anything is missing, removes its build tools and the
sources, and prints the line build.sh checks; the sources are a build input
the upgrade leaves out and make_bundle carries the built program.

    python3 tools/tests/test_zeta_pointer.py
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", ".."))
CONFIG = os.path.join(ROOT, "live-build", "config")
CHROOT = os.path.join(CONFIG, "includes.chroot")
SRC = os.path.join(CHROOT, "usr", "share", "zeta", "pointer-src")
HOOK = os.path.join(CONFIG, "hooks", "normal", "0410-zeta-pointer.hook.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
TMP = tempfile.mkdtemp(prefix="zp-")
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ["LANG"] = "C"
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "HYPRLAND_INSTANCE_SIGNATURE"):
    os.environ.pop(name, None)

failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else "  " + repr(detail)))
    if not cond:
        failed += 1


# ------------------------------------------------------------ the build hook
hook = open(HOOK, encoding="utf-8").read()
source = open(os.path.join(SRC, "zeta-pointer.c"), encoding="utf-8").read()
build = open(os.path.join(ROOT, "build.sh"), encoding="utf-8").read()
check("sources: the program and both protocol files", sorted(os.listdir(SRC)) == [
    "virtual-keyboard-unstable-v1.xml", "wlr-virtual-pointer-unstable-v1.xml", "zeta-pointer.c"],
    os.listdir(SRC))
for xml, interface in (("wlr-virtual-pointer-unstable-v1.xml", "zwlr_virtual_pointer_manager_v1"),
                       ("virtual-keyboard-unstable-v1.xml", "zwp_virtual_keyboard_manager_v1")):
    text = open(os.path.join(SRC, xml), encoding="utf-8").read()
    check("%s: the interface and its MIT notice" % xml,
          '<interface name="%s"' % interface in text and "Permission is hereby granted, free of charge" in text)
    stem = xml[:-4]
    check("hook: scans %s" % xml, stem in hook and '#include "%s-client-protocol.h"' % stem in source)
check("hook: client header and private code for each",
      hook.count("wayland-scanner client-header") == 1 and hook.count("wayland-scanner private-code") == 1
      and "for p in wlr-virtual-pointer-unstable-v1 virtual-keyboard-unstable-v1; do" in hook)
check("hook: compiles with the libraries the image keeps", "pkg-config --cflags --libs wayland-client xkbcommon"
      in hook and "install -Dm0755" in hook and "DEST=/usr/libexec/zeta-pointer" in hook)
check("hook: the build tools are Debian 13 packages, removed afterwards",
      'BUILD_PKGS="gcc libc6-dev pkgconf libwayland-dev libwayland-bin libxkbcommon-dev"' in hook
      and "comm -13" in hook and "apt-get purge -y $NEW_PKGS" in hook)
check("hook: the sources never stay in the image", "trap 'rm -rf \"$SRC\" \"$WORK\"' EXIT" in hook
      and "SRC=/usr/share/zeta/pointer-src" in hook)
check("hook: strict (every failure stops the build)", hook.count("fail \"") >= 5 and "exit 0" in hook
      and "set +e" not in hook)
check("hook: proves the program starts (no compositor in the build)", '"error no-display"' in hook)
flags = " ".join(re.findall(r'^(?:C|LD)FLAGS="([^"]*)"', hook, re.M))
check("hook: hardened like a Debian package (FORTIFY 3, SSP, PIE, RELRO, BIND_NOW)",
      all(f in flags.replace("$CFLAGS", "").split() for f in (
          "-O2", "-D_FORTIFY_SOURCE=3", "-fstack-protector-strong", "-fstack-clash-protection", "-fPIE",
          "-pie", "-Wl,-z,relro", "-Wl,-z,now"))
      and "gcc -std=gnu11 $CFLAGS " in hook and "$LDFLAGS $(pkg-config" in hook, flags)
check("hook: the build fails when the program lacks its hardening",
      "readelf -d \"$WORK/zeta-pointer\" | grep -q \"FLAGS.*BIND_NOW\"" in hook and "GNU_RELRO" in hook
      and "Position-Independent Executable" in hook)
check("source: a signal wakes poll() through a self-pipe (none lost just before poll)",
      "{wake[0], POLLIN, 0}" in source and "write(wake[1]" in source and "make_wake_pipe();" in source
      and "in[1].revents" in source)
m = re.search(r'grep -q "(zeta-pointer built[^"]*)" "\$LOG"', build)
check("build.sh checks the hook's success line", m is not None and 'echo "ZETA RAYS: %s"' % m.group(1) in hook,
      m and m.group(1))
check("build.sh: restores the sources on a resumed build, keeps the program for the upgrade",
      " pointer-src; do" in build and "cp -v chroot/usr/libexec/zeta-pointer /out/zeta-pointer-$ZETA_ARCH" in build
      and "'" not in build[build.index("# and the pointer helper"):build.index("/out/zeta-pointer-$ZETA_ARCH")])
sys.path.insert(0, os.path.join(ROOT, "tools", "upgrade"))
import zeta_files  # noqa: E402
check("upgrade: the sources are a build input it leaves out", zeta_files.excluded("usr/share/zeta/pointer-src/zeta-pointer.c"))
import make_bundle  # noqa: E402
import tempfile  # noqa: E402
import types  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    elf = os.path.join(tmp, "zeta-pointer-arm64")
    header = bytearray(b"\x7fELF" + b"\0" * 60)
    header[18:20] = (183).to_bytes(2, "little")
    open(elf, "wb").write(bytes(header))
    entry = make_bundle.pointer_prebuilt(types.SimpleNamespace(pointer_bin=elf, arch="arm64"),
                                         os.path.join(tmp, "no-old-config"))
check("upgrade: make_bundle carries the built program (0755)",
      make_bundle.POINTER_BIN == "/usr/libexec/zeta-pointer" and entry and entry["mode"] == 0o755
      and "--pointer-bin" in open(os.path.join(ROOT, "tools", "make-upgrade.sh")).read())
reviewed = json.load(open(os.path.join(ROOT, "tools", "upgrade", "hooks-reviewed.json")))["hooks"]
check("upgrade: hook 0410 reviewed", "0410-zeta-pointer.hook.chroot" in reviewed)
check("OVA: the sources are removed", "rm -rf $W/target/usr/share/zeta/pointer-src"
      in open(os.path.join(ROOT, "tools", "make-ova.sh")).read())

# the commands computer_io writes are the ones the program reads
from system import computer_io as C  # noqa: E402
for word in ("move", "down", "up", "click", "scroll", "keydown", "keyup", "release"):
    check("protocol word %r in both" % word, 'strcmp(w[0], "%s")' % word in source
          and (re.search(r'["\']%s[ "\']' % word, open(C.__file__).read()) is not None))
check("buttons agree", all('{"%s", 0x11' % b in source for b in C.BUTTONS))
check("limits agree", "#define CLICKS_MAX %d" % C.CLICKS_MAX in source
      and "#define NOTCHES_MAX %d" % C.SCROLL_MAX in source)

# ------------------------------------------------------------ the program, compiled with stand-ins
CC = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
STUB_H = r"""#pragma once
#include <stdint.h>
typedef int32_t wl_fixed_t;
static inline wl_fixed_t wl_fixed_from_double(double d) { return (wl_fixed_t)(d * 256.0); }
struct wl_interface { const char *name; int version; };
struct wl_display; struct wl_registry; struct wl_seat;
struct wl_registry_listener {
    void (*global)(void *data, struct wl_registry *wl_registry, uint32_t name, const char *interface,
                   uint32_t version);
    void (*global_remove)(void *data, struct wl_registry *wl_registry, uint32_t name);
};
extern const struct wl_interface wl_seat_interface;
struct wl_display *wl_display_connect(const char *name);
void wl_display_disconnect(struct wl_display *display);
int wl_display_roundtrip(struct wl_display *display);
struct wl_registry *wl_display_get_registry(struct wl_display *display);
int wl_registry_add_listener(struct wl_registry *registry, const struct wl_registry_listener *listener, void *data);
void *wl_registry_bind(struct wl_registry *registry, uint32_t name, const struct wl_interface *interface,
                       uint32_t version);
enum wl_pointer_button_state { WL_POINTER_BUTTON_STATE_RELEASED = 0, WL_POINTER_BUTTON_STATE_PRESSED = 1 };
enum wl_pointer_axis { WL_POINTER_AXIS_VERTICAL_SCROLL = 0, WL_POINTER_AXIS_HORIZONTAL_SCROLL = 1 };
enum wl_pointer_axis_source { WL_POINTER_AXIS_SOURCE_WHEEL = 0 };
enum wl_keyboard_key_state { WL_KEYBOARD_KEY_STATE_RELEASED = 0, WL_KEYBOARD_KEY_STATE_PRESSED = 1 };
enum wl_keyboard_keymap_format { WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1 = 1 };
"""
POINTER_H = r"""#pragma once
#include <wayland-client.h>
struct zwlr_virtual_pointer_v1; struct zwlr_virtual_pointer_manager_v1;
extern const struct wl_interface zwlr_virtual_pointer_manager_v1_interface;
struct zwlr_virtual_pointer_v1 *zwlr_virtual_pointer_manager_v1_create_virtual_pointer(
    struct zwlr_virtual_pointer_manager_v1 *m, struct wl_seat *seat);
void zwlr_virtual_pointer_v1_motion_absolute(struct zwlr_virtual_pointer_v1 *p, uint32_t time, uint32_t x,
                                             uint32_t y, uint32_t x_extent, uint32_t y_extent);
void zwlr_virtual_pointer_v1_button(struct zwlr_virtual_pointer_v1 *p, uint32_t time, uint32_t button, uint32_t state);
void zwlr_virtual_pointer_v1_frame(struct zwlr_virtual_pointer_v1 *p);
void zwlr_virtual_pointer_v1_axis_source(struct zwlr_virtual_pointer_v1 *p, uint32_t axis_source);
void zwlr_virtual_pointer_v1_axis_discrete(struct zwlr_virtual_pointer_v1 *p, uint32_t time, uint32_t axis,
                                           wl_fixed_t value, int32_t discrete);
void zwlr_virtual_pointer_v1_destroy(struct zwlr_virtual_pointer_v1 *p);
"""
KEYBOARD_H = r"""#pragma once
#include <wayland-client.h>
struct zwp_virtual_keyboard_v1; struct zwp_virtual_keyboard_manager_v1;
extern const struct wl_interface zwp_virtual_keyboard_manager_v1_interface;
struct zwp_virtual_keyboard_v1 *zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(
    struct zwp_virtual_keyboard_manager_v1 *m, struct wl_seat *seat);
void zwp_virtual_keyboard_v1_keymap(struct zwp_virtual_keyboard_v1 *k, uint32_t format, int32_t fd, uint32_t size);
void zwp_virtual_keyboard_v1_key(struct zwp_virtual_keyboard_v1 *k, uint32_t time, uint32_t key, uint32_t state);
void zwp_virtual_keyboard_v1_modifiers(struct zwp_virtual_keyboard_v1 *k, uint32_t depressed, uint32_t latched,
                                       uint32_t locked, uint32_t group);
void zwp_virtual_keyboard_v1_destroy(struct zwp_virtual_keyboard_v1 *k);
"""
XKB_H = r"""#pragma once
#include <stdint.h>
typedef uint32_t xkb_keycode_t; typedef uint32_t xkb_keysym_t; typedef uint32_t xkb_mod_mask_t;
typedef uint32_t xkb_layout_index_t; typedef uint32_t xkb_level_index_t;
#define XKB_KEY_NoSymbol 0x000000
struct xkb_context; struct xkb_keymap; struct xkb_state;
struct xkb_rule_names { const char *rules, *model, *layout, *variant, *options; };
enum xkb_context_flags { XKB_CONTEXT_NO_FLAGS = 0, XKB_CONTEXT_NO_ENVIRONMENT_NAMES = (1 << 1) };
enum xkb_keymap_compile_flags { XKB_KEYMAP_COMPILE_NO_FLAGS = 0 };
enum xkb_keymap_format { XKB_KEYMAP_FORMAT_TEXT_V1 = 1 };
enum xkb_keysym_flags { XKB_KEYSYM_NO_FLAGS = 0 };
enum xkb_key_direction { XKB_KEY_UP, XKB_KEY_DOWN };
enum xkb_state_component { XKB_STATE_MODS_DEPRESSED = (1 << 0), XKB_STATE_MODS_LATCHED = (1 << 1),
                           XKB_STATE_MODS_LOCKED = (1 << 2), XKB_STATE_LAYOUT_EFFECTIVE = (1 << 7) };
struct xkb_context *xkb_context_new(enum xkb_context_flags flags);
void xkb_context_unref(struct xkb_context *c);
struct xkb_keymap *xkb_keymap_new_from_names(struct xkb_context *c, const struct xkb_rule_names *n,
                                             enum xkb_keymap_compile_flags f);
void xkb_keymap_unref(struct xkb_keymap *k);
char *xkb_keymap_get_as_string(struct xkb_keymap *k, enum xkb_keymap_format f);
struct xkb_state *xkb_state_new(struct xkb_keymap *k);
void xkb_state_unref(struct xkb_state *s);
xkb_keysym_t xkb_keysym_from_name(const char *name, enum xkb_keysym_flags flags);
xkb_keycode_t xkb_keymap_min_keycode(struct xkb_keymap *k);
xkb_keycode_t xkb_keymap_max_keycode(struct xkb_keymap *k);
int xkb_keymap_key_get_syms_by_level(struct xkb_keymap *k, xkb_keycode_t kc, xkb_layout_index_t layout,
                                     xkb_level_index_t level, const xkb_keysym_t **syms_out);
enum xkb_state_component xkb_state_update_key(struct xkb_state *s, xkb_keycode_t kc, enum xkb_key_direction d);
xkb_mod_mask_t xkb_state_serialize_mods(struct xkb_state *s, enum xkb_state_component c);
xkb_layout_index_t xkb_state_serialize_layout(struct xkb_state *s, enum xkb_state_component c);
"""
COMPAT_H = r"""#pragma once
#if !defined(__linux__)
#define MFD_CLOEXEC 1U
int memfd_create(const char *name, unsigned int flags);
#endif
"""
STUB_C = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>
#include "virtual-keyboard-unstable-v1-client-protocol.h"
#include "wlr-virtual-pointer-unstable-v1-client-protocol.h"
static FILE *out;
static void say(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#include <stdarg.h>
static void say(const char *fmt, ...) {
    if (!out) { out = fopen(getenv("STUB_LOG"), "a"); setvbuf(out, NULL, _IOLBF, 0); }
    va_list a; va_start(a, fmt); vfprintf(out, fmt, a); va_end(a); fputc('\n', out);
}
const struct wl_interface wl_seat_interface = {"wl_seat", 1};
const struct wl_interface zwlr_virtual_pointer_manager_v1_interface = {"zwlr_virtual_pointer_manager_v1", 2};
const struct wl_interface zwp_virtual_keyboard_manager_v1_interface = {"zwp_virtual_keyboard_manager_v1", 1};
static int fake;
static const struct wl_registry_listener *listener;
static int announced;
struct wl_display *wl_display_connect(const char *n) { (void)n; return getenv("STUB_NO_DISPLAY") ? NULL : (struct wl_display *)&fake; }
void wl_display_disconnect(struct wl_display *d) { (void)d; say("disconnect"); }
struct wl_registry *wl_display_get_registry(struct wl_display *d) { (void)d; return (struct wl_registry *)&fake; }
int wl_registry_add_listener(struct wl_registry *r, const struct wl_registry_listener *l, void *data) { (void)r; (void)data; listener = l; return 0; }
int wl_display_roundtrip(struct wl_display *d) {
    (void)d;
    if (!announced && listener) {
        announced = 1;
        listener->global(NULL, (struct wl_registry *)&fake, 1, "wl_seat", 9);
        if (!getenv("STUB_NO_POINTER"))
            listener->global(NULL, (struct wl_registry *)&fake, 2, "zwlr_virtual_pointer_manager_v1", 2);
        listener->global(NULL, (struct wl_registry *)&fake, 3, "zwp_virtual_keyboard_manager_v1", 1);
    }
    return 0;
}
void *wl_registry_bind(struct wl_registry *r, uint32_t name, const struct wl_interface *i, uint32_t v) {
    (void)r; say("bind %u %s %u", name, i->name, v); return &fake;
}
struct zwlr_virtual_pointer_v1 *zwlr_virtual_pointer_manager_v1_create_virtual_pointer(
    struct zwlr_virtual_pointer_manager_v1 *m, struct wl_seat *s) { (void)m; say("pointer seat=%d", s != NULL); return (void *)&fake; }
void zwlr_virtual_pointer_v1_motion_absolute(struct zwlr_virtual_pointer_v1 *p, uint32_t t, uint32_t x, uint32_t y, uint32_t w, uint32_t h) { (void)p; say("motion_absolute %u %u %u %u t=%d", x, y, w, h, t != 0); }
void zwlr_virtual_pointer_v1_button(struct zwlr_virtual_pointer_v1 *p, uint32_t t, uint32_t b, uint32_t s) { (void)p; (void)t; say("button %u %u", b, s); }
void zwlr_virtual_pointer_v1_frame(struct zwlr_virtual_pointer_v1 *p) { (void)p; say("frame"); }
void zwlr_virtual_pointer_v1_axis_source(struct zwlr_virtual_pointer_v1 *p, uint32_t s) { (void)p; say("axis_source %u", s); }
void zwlr_virtual_pointer_v1_axis_discrete(struct zwlr_virtual_pointer_v1 *p, uint32_t t, uint32_t a, wl_fixed_t v, int32_t d) { (void)p; say("axis_discrete %u %d %d t=%d", a, v / 256, d, t != 0); }
void zwlr_virtual_pointer_v1_destroy(struct zwlr_virtual_pointer_v1 *p) { (void)p; say("pointer destroyed"); }
struct zwp_virtual_keyboard_v1 *zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(
    struct zwp_virtual_keyboard_manager_v1 *m, struct wl_seat *s) { (void)m; say("keyboard seat=%d", s != NULL); return (void *)&fake; }
void zwp_virtual_keyboard_v1_keymap(struct zwp_virtual_keyboard_v1 *k, uint32_t f, int32_t fd, uint32_t size) {
    (void)k; char buf[64] = {0}; lseek(fd, 0, SEEK_SET); ssize_t n = read(fd, buf, sizeof buf - 1);
    say("keymap %u %u %s nul=%d", f, size, buf, n == (ssize_t)size && buf[size - 1] == 0);
}
void zwp_virtual_keyboard_v1_key(struct zwp_virtual_keyboard_v1 *k, uint32_t t, uint32_t key, uint32_t s) { (void)k; (void)t; say("key %u %u", key, s); }
void zwp_virtual_keyboard_v1_modifiers(struct zwp_virtual_keyboard_v1 *k, uint32_t d, uint32_t l, uint32_t lo, uint32_t g) { (void)k; say("modifiers %u %u %u %u", d, l, lo, g); }
void zwp_virtual_keyboard_v1_destroy(struct zwp_virtual_keyboard_v1 *k) { (void)k; say("keyboard destroyed"); }
/* a tiny US keymap: Shift_L 50, Control_L 37, Alt_L 64, a 38, Left 113 */
static const struct { xkb_keycode_t kc; xkb_keysym_t sym; uint32_t mod; } KEYS[] = {
    {50, 0xffe1, 1}, {37, 0xffe3, 4}, {64, 0xffe9, 8}, {38, 'a', 0}, {113, 0xff51, 0}};
static uint32_t mods;
struct xkb_context *xkb_context_new(enum xkb_context_flags f) { say("xkb context noenv=%d", f == XKB_CONTEXT_NO_ENVIRONMENT_NAMES); return (void *)&fake; }
void xkb_context_unref(struct xkb_context *c) { (void)c; }
struct xkb_keymap *xkb_keymap_new_from_names(struct xkb_context *c, const struct xkb_rule_names *n, enum xkb_keymap_compile_flags f) { (void)c; (void)f; say("xkb names %s %s %s", n->rules, n->model, n->layout); return (void *)&fake; }
void xkb_keymap_unref(struct xkb_keymap *k) { (void)k; }
char *xkb_keymap_get_as_string(struct xkb_keymap *k, enum xkb_keymap_format f) { (void)k; (void)f; return strdup("xkb_keymap{us}"); }
struct xkb_state *xkb_state_new(struct xkb_keymap *k) { (void)k; return (void *)&fake; }
void xkb_state_unref(struct xkb_state *s) { (void)s; }
xkb_keysym_t xkb_keysym_from_name(const char *n, enum xkb_keysym_flags f) {
    (void)f;
    if (!strcmp(n, "Shift_L")) return 0xffe1;
    if (!strcmp(n, "Control_L")) return 0xffe3;
    if (!strcmp(n, "Alt_L")) return 0xffe9;
    if (!strcmp(n, "Left")) return 0xff51;
    if (!strcmp(n, "a")) return 'a';
    if (!strcmp(n, "b")) return 'b';            /* a keysym this keymap has no key for */
    return XKB_KEY_NoSymbol;
}
xkb_keycode_t xkb_keymap_min_keycode(struct xkb_keymap *k) { (void)k; return 8; }
xkb_keycode_t xkb_keymap_max_keycode(struct xkb_keymap *k) { (void)k; return 255; }
int xkb_keymap_key_get_syms_by_level(struct xkb_keymap *k, xkb_keycode_t kc, xkb_layout_index_t l, xkb_level_index_t lv, const xkb_keysym_t **o) {
    (void)k; (void)l; (void)lv;
    for (unsigned i = 0; i < sizeof KEYS / sizeof KEYS[0]; i++)
        if (KEYS[i].kc == kc) { *o = &KEYS[i].sym; return 1; }
    return 0;
}
enum xkb_state_component xkb_state_update_key(struct xkb_state *s, xkb_keycode_t kc, enum xkb_key_direction d) {
    (void)s;
    for (unsigned i = 0; i < sizeof KEYS / sizeof KEYS[0]; i++)
        if (KEYS[i].kc == kc) mods = d == XKB_KEY_DOWN ? mods | KEYS[i].mod : mods & ~KEYS[i].mod;
    return XKB_STATE_MODS_DEPRESSED;
}
xkb_mod_mask_t xkb_state_serialize_mods(struct xkb_state *s, enum xkb_state_component c) { (void)s; return c == XKB_STATE_MODS_DEPRESSED ? mods : 0; }
xkb_layout_index_t xkb_state_serialize_layout(struct xkb_state *s, enum xkb_state_component c) { (void)s; (void)c; return 0; }
#if !defined(__linux__)
#include <stdlib.h>
int memfd_create(const char *name, unsigned int flags) {
    (void)name; (void)flags; char path[] = "/tmp/zp-memfd-XXXXXX"; int fd = mkstemp(path); unlink(path); return fd;
}
#endif
"""
LOG = os.path.join(TMP, "requests.log")
BIN = os.path.join(TMP, "zeta-pointer")


def compile_helper():
    inc = os.path.join(TMP, "include")
    os.makedirs(os.path.join(inc, "xkbcommon"))
    for name, text in (("wayland-client.h", STUB_H), ("xkbcommon/xkbcommon.h", XKB_H), ("compat.h", COMPAT_H),
                       ("wlr-virtual-pointer-unstable-v1-client-protocol.h", POINTER_H),
                       ("virtual-keyboard-unstable-v1-client-protocol.h", KEYBOARD_H)):
        with open(os.path.join(inc, name), "w") as f:
            f.write(text)
    stub = os.path.join(TMP, "stub.c")
    with open(stub, "w") as f:
        f.write(STUB_C)
    r = subprocess.run([CC, "-std=gnu11", "-O1", "-Wall", "-Wextra", "-Werror", "-I", inc, "-include",
                        os.path.join(inc, "compat.h"), "-o", BIN, os.path.join(SRC, "zeta-pointer.c"), stub],
                       capture_output=True, text=True)
    return r


def requests():
    try:
        return [line.rstrip("\n") for line in open(LOG)]
    except OSError:
        return []


def start(env=None):
    open(LOG, "w").close()
    e = dict(os.environ, STUB_LOG=LOG, **(env or {}))
    return subprocess.Popen([BIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1, env=e)


def say(p, line):
    p.stdin.write(line + "\n")
    p.stdin.flush()
    return p.stdout.readline().strip()


if not CC:
    print("SKIP  no C compiler: the program was not compiled here (hook 0410 compiles it in the build)")
else:
    r = compile_helper()
    check("compiles with -Wall -Wextra -Werror (stand-in headers)", r.returncode == 0, r.stderr[-2000:])
    if r.returncode == 0:
        p = start()
        check("first line: ready", p.stdout.readline().strip() == "ready")
        check("binds the seat and both managers, version 1",
              requests()[:3] == ["bind 1 wl_seat 1", "bind 2 zwlr_virtual_pointer_manager_v1 1",
                                 "bind 3 zwp_virtual_keyboard_manager_v1 1"], requests())
        check("one virtual pointer, on the seat", "pointer seat=1" in requests())
        check("no keyboard before the first key", not any(x.startswith("keyboard") for x in requests()))

        mark = len(requests())
        check("move: ok", say(p, "move 1420 230 3200 1080") == "ok")
        check("move: absolute over the box, then a frame",
              requests()[mark:] == ["motion_absolute 1420 230 3200 1080 t=1", "frame"], requests()[mark:])
        for bad, want in (("move -5 3 100 100", "bad-point"), ("move 5 3 0 100", "bad-point"),
                          ("move 101 3 100 100", "bad-point"), ("move 5 x 100 100", "bad-point"),
                          ("move 5 3 100 100000000", "bad-point"), ("move 5 3 100", "bad-command")):
            check("move refused: %s" % bad, say(p, bad) == "error " + want)

        mark = len(requests())
        check("click middle: ok", say(p, "click middle") == "ok")
        check("click middle: press and release of BTN_MIDDLE",
              requests()[mark:] == ["button 274 1", "frame", "button 274 0", "frame"], requests()[mark:])
        mark = len(requests())
        say(p, "click left 3")
        check("triple click: three presses and releases",
              [x for x in requests()[mark:] if x.startswith("button")] == ["button 272 1", "button 272 0"] * 3)
        check("click count limits", say(p, "click left 4") == "error bad-count" and say(p, "click left 0")
              == "error bad-count" and say(p, "click thumb") == "error bad-button")

        mark = len(requests())
        check("down left", say(p, "down left") == "ok")
        check("click while held: refused", say(p, "click left") == "error held")
        say(p, "down left")
        say(p, "move 10 10 100 100")
        check("up left", say(p, "up left") == "ok")
        check("a drag: one press, motion, one release",
              [x for x in requests()[mark:] if x.startswith(("button", "motion"))] ==
              ["button 272 1", "motion_absolute 10 10 100 100 t=1", "button 272 0"], requests()[mark:])

        mark = len(requests())
        check("scroll", say(p, "scroll 3 -2") == "ok")
        check("scroll: each axis, the source after its axis, one frame",
              requests()[mark:] == ["axis_discrete 0 45 3 t=1", "axis_source 0", "axis_discrete 1 -30 -2 t=1",
                                    "axis_source 0", "frame"], requests()[mark:])
        check("scroll limits", say(p, "scroll 26 0") == "error bad-count" and say(p, "scroll 1") == "error bad-command")

        mark = len(requests())
        check("keydown Shift_L", say(p, "keydown Shift_L") == "ok")
        new = requests()[mark:]
        check("first key: a US keymap from names, environment ignored, sent with its final NUL",
              "xkb context noenv=1" in new and "xkb names evdev pc105 us" in new and "keyboard seat=1" in new
              and "keymap 1 15 xkb_keymap{us} nul=1" in new, new)
        check("the key (evdev code) and the modifiers it makes", new[-2:] == ["key 42 1", "modifiers 1 0 0 0"], new)
        say(p, "keydown Shift_L")
        check("a held key is not pressed twice", requests()[-1] == "modifiers 1 0 0 0" and
              requests().count("key 42 1") == 1)
        check("keydown a", say(p, "keydown a") == "ok" and requests()[-2:] == ["key 30 1", "modifiers 1 0 0 0"])
        check("keyup a", say(p, "keyup a") == "ok" and requests()[-2:] == ["key 30 0", "modifiers 1 0 0 0"])
        check("keyup of a key not held: nothing", say(p, "keyup Left") == "ok" and requests()[-1] != "key 105 0")
        check("unknown keys refused", say(p, "keydown Nope") == "error bad-key" and say(p, "keydown b")
              == "error bad-key" and say(p, "keydown a;rm") == "error bad-key")

        say(p, "down right")
        mark = len(requests())
        check("release: everything", say(p, "release") == "ok")
        check("release: the button and the key up",
              [x for x in requests()[mark:] if x.startswith(("button", "key "))] == ["button 273 0", "key 42 0"],
              requests()[mark:])
        check("unknown words and empty lines", say(p, "dance") == "error bad-command"
              and say(p, "") == "error bad-command" and say(p, "move 1 2 3 4 5 6 7") == "error bad-command")
        check("a too long line: one error, then it goes on", say(p, "x" * 400) == "error too-long"
              and say(p, "move 1 1 10 10") == "ok")

        say(p, "down left")
        say(p, "keydown Control_L")
        mark = len(requests())
        p.stdin.close()
        p.wait(timeout=5)
        end = requests()[mark:]
        check("end of input: what is held is released, then the devices go",
              end[:4] == ["button 272 0", "frame", "key 29 0", "modifiers 0 0 0 0"]
              and "keyboard destroyed" in end and "pointer destroyed" in end and end[-1] == "disconnect", end)
        check("end of input: exit 0", p.returncode == 0)

        p = start()
        p.stdout.readline()
        say(p, "down middle")
        mark = len(requests())
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=5)
        check("SIGTERM: the button released before it ends", requests()[mark:][:1] == ["button 274 0"]
              and p.returncode == 0, requests()[mark:])

        p = start({"STUB_NO_POINTER": "1"})
        check("no virtual pointer in the compositor: says so and ends",
              p.stdout.readline().strip() == "error no-virtual-pointer" and p.wait(timeout=5) == 1)
        p = start({"STUB_NO_DISPLAY": "1"})
        check("no compositor: the line hook 0410 checks", p.stdout.readline().strip() == "error no-display"
              and p.wait(timeout=5) == 1)

        # ---- computer_io through the real program
        MONS = [{"name": "A", "x": 0, "y": 0, "w": 1280, "h": 800, "focused": True, "scale": 2.0},
                {"name": "B", "x": 1280, "y": 0, "w": 1920, "h": 1080, "focused": False, "scale": 1.0}]
        WIN = {"address": "0xa1", "class": "x", "title": "x", "pid": 1, "at": [1320, 30], "size": [640, 480]}
        OBS = {"frame": [1320, 30, 640, 480], "window": dict(WIN), "items": []}
        C._monitors = lambda: MONS
        C._clients = lambda: [dict(WIN)]
        C._start_pointer = lambda: C._start(BIN)
        os.environ["STUB_LOG"] = LOG
        open(LOG, "w").close()
        ok = C.act({"verb": "drag", "x": 100, "y": 200, "x2": 300, "y2": 200}, OBS, "drive")
        got = [x for x in requests() if x.startswith(("button", "motion"))]
        steps = ["motion_absolute %d 230 3200 1080 t=1" % x for x, _y in C.drag_path((1420, 230), (1620, 230))]
        check("computer_io drag through zeta-pointer: press, %d steps, release" % C.DRAG_STEPS,
              ok == (True, "dragged") and got == ["motion_absolute 1420 230 3200 1080 t=1", "button 272 1"]
              + steps + ["button 272 0"] and steps[-1].startswith("motion_absolute 1620 "), got)
        check("outside a session the program ends after the action", C._spare is None
              and requests()[-1] == "disconnect")
        open(LOG, "w").close()
        ok = C.act({"verb": "click", "x": 10, "y": 10, "button": "middle", "times": 2}, OBS, "drive")
        check("computer_io middle double click", ok == (True, "clicked") and
              [x for x in requests() if x.startswith("button")] == ["button 274 1", "button 274 0"] * 2)
        open(LOG, "w").close()
        ok = C.act({"verb": "scroll", "direction": "left", "amount": 2}, OBS, "drive")
        check("computer_io scroll left", ok == (True, "scrolled") and "axis_discrete 1 -30 -2 t=1" in requests())
        open(LOG, "w").close()
        ok = C.act({"verb": "hold", "keys": "shift"}, OBS, "drive")
        check("computer_io hold shift (released when the program ends)", ok == (True, "held")
              and requests().count("key 42 1") == 1 and "key 42 0" in requests())
        check("computer_io: a key the program cannot find", C.act({"verb": "hold", "keys": "b"}, OBS, "drive")
              == (False, "bad-keys"))

print("FAILED: %d" % failed if failed else "ALL OK")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if failed else 0)

// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * zeta-pointer: the pointer and the keyboard of "ZETA uses the computer" (6.0).
 *
 * A Wayland client with one virtual pointer (zwlr_virtual_pointer_v1) and,
 * from the first key it holds, one virtual keyboard (zwp_virtual_keyboard_v1).
 * system/computer_io.py starts it in a Drive session when the pointer is
 * first needed and ends it with the session: nothing of it runs when idle.
 * It exists because a button or a key must stay down between two commands
 * (a real drag, hold and release), which a tool that clicks and exits cannot do.
 *
 * Built in the image by hook 0410 (wayland-scanner makes the two protocol
 * headers from the XML files next to this one, taken from Hyprland 0.55.2).
 *
 * One command per line on standard input, one answer per line on standard
 * output: "ok" or "error <code>". The first line it prints is "ready" (or
 * "error <code>", then it exits).
 *
 *   move X Y W H      the pointer to X/W, Y/H of the box around every monitor
 *                     (global logical pixels minus the box's corner; Hyprland
 *                     maps absolute motion onto that box: PointerManager.cpp:811)
 *   down BUTTON       BUTTON: left, right or middle; it stays down
 *   up BUTTON
 *   click BUTTON [N]  N clicks (1 to 3) at the pointer, as a double or triple click
 *   scroll V H        wheel notches, vertical (down > 0) and horizontal (right > 0)
 *   keydown KEYSYM    an X keysym name (Shift_L, Control_L, a, Left...); it stays down
 *   keyup KEYSYM
 *   release           every button and key it holds goes up
 *
 * The end of standard input, SIGTERM, SIGINT, SIGHUP or LIFETIME_MS release
 * everything it holds and end it: a key or a button is never left down. A
 * signal also writes to a pipe that poll() watches, so one that arrives just
 * before poll() still ends it at once (not after LIFETIME_MS).
 * (Hyprland releases a destroyed virtual keyboard's keys itself,
 * VirtualKeyboard.cpp:125-141, but not a destroyed virtual pointer's buttons.)
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>
#include "virtual-keyboard-unstable-v1-client-protocol.h"
#include "wlr-virtual-pointer-unstable-v1-client-protocol.h"

#define LIFETIME_MS (15 * 60 * 1000)  /* a session never lasts that long */
#define LINE_MAX_LEN 200
#define WORDS_MAX 6
#define KEYS_HELD_MAX 8
#define CLICKS_MAX 3
#define NOTCHES_MAX 25
#define NOTCH 15.0                     /* axis units of one wheel notch (as libinput) */
#define CLICK_HOLD_MS 15
#define CLICK_GAP_MS 60                /* well inside every double-click time */
#define COORD_MAX 100000

/* linux/input-event-codes.h: BTN_LEFT, BTN_RIGHT, BTN_MIDDLE */
static const struct {
    const char *name;
    uint32_t code;
} BUTTONS[] = {{"left", 0x110}, {"right", 0x111}, {"middle", 0x112}};
#define N_BUTTONS ((int)(sizeof(BUTTONS) / sizeof(BUTTONS[0])))

static struct {
    struct wl_display *display;
    struct wl_registry *registry;
    struct wl_seat *seat;
    struct zwlr_virtual_pointer_manager_v1 *pointer_manager;
    struct zwp_virtual_keyboard_manager_v1 *keyboard_manager;
    struct zwlr_virtual_pointer_v1 *pointer;
    struct zwp_virtual_keyboard_v1 *keyboard;
    struct xkb_context *xkb;
    struct xkb_keymap *keymap;
    struct xkb_state *state;
    int buttons_held[N_BUTTONS];
    xkb_keycode_t keys_held[KEYS_HELD_MAX];
    int n_keys_held;
} z;

static volatile sig_atomic_t quitting;
static int wake[2] = {-1, -1};         /* self-pipe: a signal makes poll() return */

static void on_signal(int sig) {
    int saved = errno;
    (void)sig;
    quitting = 1;
    if (wake[1] >= 0 && write(wake[1], "x", 1) < 0) {
        /* the pipe is full: poll() is already woken */
    }
    errno = saved;
}

static void make_wake_pipe(void) {
    if (pipe(wake) < 0) {
        wake[0] = wake[1] = -1;        /* poll() ignores -1: EINTR alone then */
        return;
    }
    for (int i = 0; i < 2; i++) {
        fcntl(wake[i], F_SETFL, fcntl(wake[i], F_GETFL) | O_NONBLOCK);
        fcntl(wake[i], F_SETFD, FD_CLOEXEC);
    }
}

static uint64_t monotonic_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000 + (uint64_t)t.tv_nsec / 1000000;
}

/* Event time. Never 0: Hyprland sends an axis event only when its time is
 * not 0 (VirtualPointer.cpp:55-60). */
static uint32_t now_ms(void) {
    uint32_t t = (uint32_t)monotonic_ms();
    return t ? t : 1;
}

static void pause_ms(long ms) {
    struct timespec t = {ms / 1000, (ms % 1000) * 1000000L};
    while (nanosleep(&t, &t) < 0 && errno == EINTR && !quitting)
        ;
}

static int synced(void) {
    return wl_display_roundtrip(z.display) >= 0;
}

static void global(void *data, struct wl_registry *registry, uint32_t name, const char *interface,
                   uint32_t version) {
    (void)data;
    (void)version;
    if (strcmp(interface, wl_seat_interface.name) == 0 && !z.seat)
        z.seat = wl_registry_bind(registry, name, &wl_seat_interface, 1);
    else if (strcmp(interface, zwlr_virtual_pointer_manager_v1_interface.name) == 0)
        z.pointer_manager = wl_registry_bind(registry, name, &zwlr_virtual_pointer_manager_v1_interface, 1);
    else if (strcmp(interface, zwp_virtual_keyboard_manager_v1_interface.name) == 0)
        z.keyboard_manager = wl_registry_bind(registry, name, &zwp_virtual_keyboard_manager_v1_interface, 1);
}

static void global_remove(void *data, struct wl_registry *registry, uint32_t name) {
    (void)data;
    (void)registry;
    (void)name;
}

static const struct wl_registry_listener registry_listener = {global, global_remove};

/* ------------------------------------------------------------ the pointer */
static int button_index(const char *name) {
    for (int i = 0; i < N_BUTTONS; i++)
        if (strcmp(name, BUTTONS[i].name) == 0)
            return i;
    return -1;
}

static void send_button(int i, int down) {
    zwlr_virtual_pointer_v1_button(z.pointer, now_ms(), BUTTONS[i].code,
                                   down ? WL_POINTER_BUTTON_STATE_PRESSED : WL_POINTER_BUTTON_STATE_RELEASED);
    zwlr_virtual_pointer_v1_frame(z.pointer);
    z.buttons_held[i] = down;
}

static const char *move_to(long x, long y, long w, long h) {
    if (w < 1 || h < 1 || x > w || y > h)
        return "bad-point";
    zwlr_virtual_pointer_v1_motion_absolute(z.pointer, now_ms(), (uint32_t)x, (uint32_t)y, (uint32_t)w,
                                            (uint32_t)h);
    zwlr_virtual_pointer_v1_frame(z.pointer);
    return NULL;
}

static const char *click(int i, long times) {
    if (z.buttons_held[i])
        return "held";
    for (long n = 0; n < times && !quitting; n++) {
        if (n)
            pause_ms(CLICK_GAP_MS);
        send_button(i, 1);
        if (!synced())
            return "disconnected";
        pause_ms(CLICK_HOLD_MS);
        send_button(i, 0);
        if (!synced())
            return "disconnected";
    }
    return NULL;
}

/* The source after the axis request: Hyprland gives a source to the axis of
 * the LAST axis request (VirtualPointer.cpp:65), so this order is the one
 * that labels each axis right. */
static void scroll_axis(uint32_t axis, long notches) {
    if (!notches)
        return;
    zwlr_virtual_pointer_v1_axis_discrete(z.pointer, now_ms(), axis, wl_fixed_from_double((double)notches * NOTCH),
                                          (int32_t)notches);
    zwlr_virtual_pointer_v1_axis_source(z.pointer, WL_POINTER_AXIS_SOURCE_WHEEL);
}

/* ------------------------------------------------------------ the keyboard */
static int write_all(int fd, const char *data, size_t size) {
    while (size) {
        ssize_t n = write(fd, data, size);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return 0;
        data += n;
        size -= (size_t)n;
    }
    return 1;
}

/* The virtual keyboard, made at the first key. Its keymap is plain US
 * (evdev): every key it sends is looked up in that same keymap, so what an
 * app reads is always the key that was meant, whatever the user's layout. */
static const char *keyboard_ready(void) {
    if (z.keyboard)
        return NULL;
    if (!z.keyboard_manager || !z.seat)
        return "no-virtual-keyboard";
    struct xkb_rule_names names = {"evdev", "pc105", "us", "", ""};
    z.xkb = xkb_context_new(XKB_CONTEXT_NO_ENVIRONMENT_NAMES);
    z.keymap = z.xkb ? xkb_keymap_new_from_names(z.xkb, &names, XKB_KEYMAP_COMPILE_NO_FLAGS) : NULL;
    z.state = z.keymap ? xkb_state_new(z.keymap) : NULL;
    char *text = z.state ? xkb_keymap_get_as_string(z.keymap, XKB_KEYMAP_FORMAT_TEXT_V1) : NULL;
    if (!text)
        return "no-keymap";
    size_t size = strlen(text) + 1;    /* the compositor reads it as a C string */
    int fd = memfd_create("zeta-pointer-keymap", MFD_CLOEXEC);
    int written = fd >= 0 && write_all(fd, text, size);
    free(text);
    if (!written) {
        if (fd >= 0)
            close(fd);
        return "no-keymap";
    }
    z.keyboard = zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(z.keyboard_manager, z.seat);
    zwp_virtual_keyboard_v1_keymap(z.keyboard, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, fd, (uint32_t)size);
    close(fd);                         /* libwayland sent its own copy */
    return synced() ? NULL : "disconnected";
}

static xkb_keycode_t keycode_of(const char *name) {
    xkb_keysym_t sym = xkb_keysym_from_name(name, XKB_KEYSYM_NO_FLAGS);
    if (sym == XKB_KEY_NoSymbol)
        return 0;
    for (xkb_keycode_t kc = xkb_keymap_min_keycode(z.keymap); kc <= xkb_keymap_max_keycode(z.keymap); kc++) {
        const xkb_keysym_t *syms;
        int n = xkb_keymap_key_get_syms_by_level(z.keymap, kc, 0, 0, &syms);
        for (int i = 0; i < n; i++)
            if (syms[i] == sym)
                return kc;
    }
    return 0;
}

static int held_at(xkb_keycode_t kc) {
    for (int i = 0; i < z.n_keys_held; i++)
        if (z.keys_held[i] == kc)
            return i;
    return -1;
}

static void send_key(xkb_keycode_t kc, int down) {
    zwp_virtual_keyboard_v1_key(z.keyboard, now_ms(), kc - 8,
                                down ? WL_KEYBOARD_KEY_STATE_PRESSED : WL_KEYBOARD_KEY_STATE_RELEASED);
    xkb_state_update_key(z.state, kc, down ? XKB_KEY_DOWN : XKB_KEY_UP);
    zwp_virtual_keyboard_v1_modifiers(z.keyboard, xkb_state_serialize_mods(z.state, XKB_STATE_MODS_DEPRESSED),
                                      xkb_state_serialize_mods(z.state, XKB_STATE_MODS_LATCHED),
                                      xkb_state_serialize_mods(z.state, XKB_STATE_MODS_LOCKED),
                                      xkb_state_serialize_layout(z.state, XKB_STATE_LAYOUT_EFFECTIVE));
}

static const char *key(const char *name, int down) {
    const char *problem = keyboard_ready();
    if (problem)
        return problem;
    xkb_keycode_t kc = keycode_of(name);
    if (!kc)
        return "bad-key";
    int at = held_at(kc);
    if (down && at < 0) {
        if (z.n_keys_held == KEYS_HELD_MAX)
            return "too-many-keys";
        send_key(kc, 1);
        z.keys_held[z.n_keys_held++] = kc;
    } else if (!down && at >= 0) {
        send_key(kc, 0);
        z.keys_held[at] = z.keys_held[--z.n_keys_held];
    }
    return NULL;
}

static void release_all(void) {
    for (int i = 0; i < N_BUTTONS; i++)
        if (z.buttons_held[i])
            send_button(i, 0);
    while (z.n_keys_held)
        send_key(z.keys_held[--z.n_keys_held], 0);
}

/* ------------------------------------------------------------ commands */
static int number(const char *word, long low, long high, long *out) {
    char *end;
    if (!word || !*word)
        return 0;
    errno = 0;
    long v = strtol(word, &end, 10);
    if (errno || *end || v < low || v > high)
        return 0;
    *out = v;
    return 1;
}

static int keysym_name(const char *word) {
    size_t n = word ? strlen(word) : 0;
    if (n < 1 || n > 32)
        return 0;
    for (size_t i = 0; i < n; i++)
        if (!(word[i] == '_' || (word[i] >= '0' && word[i] <= '9') || (word[i] >= 'a' && word[i] <= 'z') ||
              (word[i] >= 'A' && word[i] <= 'Z')))
            return 0;
    return 1;
}

static const char *run(char *line) {
    char *w[WORDS_MAX + 1] = {0};
    int n = 0;
    for (char *save = NULL, *t = strtok_r(line, " \t\r", &save); t; t = strtok_r(NULL, " \t\r", &save)) {
        if (n == WORDS_MAX)
            return "bad-command";
        w[n++] = t;
    }
    if (n == 0)
        return "bad-command";
    long a, b, c, d;
    if (strcmp(w[0], "move") == 0 && n == 5) {
        if (!number(w[1], 0, COORD_MAX, &a) || !number(w[2], 0, COORD_MAX, &b) ||
            !number(w[3], 1, COORD_MAX, &c) || !number(w[4], 1, COORD_MAX, &d))
            return "bad-point";
        return move_to(a, b, c, d);
    }
    if ((strcmp(w[0], "down") == 0 || strcmp(w[0], "up") == 0) && n == 2) {
        int i = button_index(w[1]);
        if (i < 0)
            return "bad-button";
        int down = w[0][0] == 'd';
        if (z.buttons_held[i] != down)
            send_button(i, down);
        return NULL;
    }
    if (strcmp(w[0], "click") == 0 && (n == 2 || n == 3)) {
        int i = button_index(w[1]);
        a = 1;
        if (i < 0)
            return "bad-button";
        if (n == 3 && !number(w[2], 1, CLICKS_MAX, &a))
            return "bad-count";
        return click(i, a);
    }
    if (strcmp(w[0], "scroll") == 0 && n == 3) {
        if (!number(w[1], -NOTCHES_MAX, NOTCHES_MAX, &a) || !number(w[2], -NOTCHES_MAX, NOTCHES_MAX, &b))
            return "bad-count";
        scroll_axis(WL_POINTER_AXIS_VERTICAL_SCROLL, a);
        scroll_axis(WL_POINTER_AXIS_HORIZONTAL_SCROLL, b);
        zwlr_virtual_pointer_v1_frame(z.pointer);
        return NULL;
    }
    if ((strcmp(w[0], "keydown") == 0 || strcmp(w[0], "keyup") == 0) && n == 2) {
        if (!keysym_name(w[1]))
            return "bad-key";
        return key(w[1], w[0][3] == 'd');
    }
    if (strcmp(w[0], "release") == 0 && n == 1) {
        release_all();
        return NULL;
    }
    return "bad-command";
}

static void answer(const char *problem) {
    if (problem)
        printf("error %s\n", problem);
    else
        puts("ok");
    fflush(stdout);
}

static void serve(void) {
    char buf[LINE_MAX_LEN + 1];
    size_t used = 0;
    int skipping = 0;
    uint64_t deadline = monotonic_ms() + LIFETIME_MS;
    while (!quitting) {
        uint64_t now = monotonic_ms();
        if (now >= deadline)
            return;
        struct pollfd in[2] = {{0, POLLIN, 0}, {wake[0], POLLIN, 0}};
        int r = poll(in, 2, (int)(deadline - now));
        if (r < 0 && errno == EINTR)
            continue;
        if (r <= 0 || quitting || in[1].revents)
            return;
        ssize_t got = read(0, buf + used, LINE_MAX_LEN - used);
        if (got < 0 && errno == EINTR)
            continue;
        if (got <= 0)
            return;
        used += (size_t)got;
        char *start = buf, *nl;
        while ((nl = memchr(start, '\n', used - (size_t)(start - buf)))) {
            *nl = '\0';
            if (skipping)
                skipping = 0;
            else {
                const char *problem = run(start);
                if (!problem && !synced())
                    problem = "disconnected";
                answer(problem);
                if (problem && strcmp(problem, "disconnected") == 0)
                    return;
            }
            start = nl + 1;
        }
        used -= (size_t)(start - buf);
        memmove(buf, start, used);
        if (used == LINE_MAX_LEN) {    /* a line too long: dropped up to its end */
            if (!skipping)
                answer("too-long");
            skipping = 1;
            used = 0;
        }
    }
}

int main(void) {
    struct sigaction sa;
    make_wake_pipe();
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;         /* no SA_RESTART: poll() wakes up */
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);
    signal(SIGPIPE, SIG_IGN);

    z.display = wl_display_connect(NULL);
    if (!z.display) {
        answer("no-display");
        return 1;
    }
    z.registry = wl_display_get_registry(z.display);
    wl_registry_add_listener(z.registry, &registry_listener, NULL);
    if (!synced() || !z.pointer_manager) {
        answer("no-virtual-pointer");
        wl_display_disconnect(z.display);
        return 1;
    }
    z.pointer = zwlr_virtual_pointer_manager_v1_create_virtual_pointer(z.pointer_manager, z.seat);
    if (!synced()) {
        answer("disconnected");
        wl_display_disconnect(z.display);
        return 1;
    }
    puts("ready");
    fflush(stdout);

    serve();

    release_all();
    synced();
    if (z.keyboard)
        zwp_virtual_keyboard_v1_destroy(z.keyboard);
    zwlr_virtual_pointer_v1_destroy(z.pointer);
    synced();
    if (z.state)
        xkb_state_unref(z.state);
    if (z.keymap)
        xkb_keymap_unref(z.keymap);
    if (z.xkb)
        xkb_context_unref(z.xkb);
    wl_display_disconnect(z.display);
    return 0;
}

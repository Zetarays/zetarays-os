-- SPDX-License-Identifier: GPL-3.0-or-later
-- Runs the real hyprland.lua against a fake "hl" API (no Hyprland needed) and
-- drives the window guard through its timers and events: it catches runtime
-- errors (a misspelled field, a nil call) that a syntax check cannot see.
--
--   lua5.5 tools/tests/test-hyprland-config.lua CONFIG_DIR GUARD_FILE
--
-- CONFIG_DIR is etc/skel/.config/hypr; GUARD_FILE is
-- usr/lib/zeta/hypr/window_guard.lua (hyprland.lua loads it from
-- /usr/lib/zeta/hypr: dofile and io.open are redirected here).

local CONFIG_DIR = arg[1] or "live-build/config/includes.chroot/etc/skel/.config/hypr"
local GUARD_FILE = arg[2] or "live-build/config/includes.chroot/usr/lib/zeta/hypr/window_guard.lua"
local WITH_BARS = (arg[3] or "bars") == "bars"

local passed, failed = 0, 0
local function check(name, cond, detail)
    if cond then passed = passed + 1
    else failed = failed + 1; print("FAIL " .. name .. (detail and (": " .. detail) or "")) end
end

-- redirect the absolute system paths to the source tree
local real_open, real_dofile = io.open, dofile
local RUNTIME = os.tmpname()
os.remove(RUNTIME)
os.execute("mkdir -p " .. RUNTIME)
local function redirect(p)
    if p == "/usr/lib/zeta/hypr/window_guard.lua" then return GUARD_FILE end
    if p == "/usr/lib/zeta/hypr/window_snap.lua" then return (GUARD_FILE:gsub("window_guard%.lua$", "window_snap.lua")) end
    if p == "/usr/lib/zeta/hypr/hyprbars.so" then return WITH_BARS and GUARD_FILE or "/nonexistent" end
    return p
end
io.open = function(p, m) return real_open(redirect(p), m) end
dofile = function(p) return real_dofile(redirect(p)) end
-- a fake home with a Settings › Windows & Multitasking file: with title bars
-- one written by 4.0 (focus = "pointer", a real choice that must be kept),
-- without them one written before 4.0 (no "focus" key: its follow_mouse 1 was
-- only the old default and must give way to the new one, 2)
local FAKE_HOME = os.tmpname()
os.remove(FAKE_HOME)
os.execute("mkdir -p " .. FAKE_HOME .. "/.config/hypr")
do
    local f = real_open(FAKE_HOME .. "/.config/hypr/zeta_windows.lua", "w")
    if WITH_BARS then
        f:write('return {\n    memory = true,\n    focus = "pointer",\n    config = { input = { follow_mouse = 1 } },\n}\n')
    else
        f:write('return {\n    memory = true,\n    config = { input = { follow_mouse = 1 } },\n}\n')
    end
    f:close()
end
-- ZETA's talk shortcut moved to Super + K in Settings › Keyboard & Mouse
-- (the file system/shortcuts.py writes, run at the end of hyprland.lua)
do
    local f = real_open(FAKE_HOME .. "/.config/hypr/zeta_shortcuts.lua", "w")
    f:write('hl.unbind("SUPER + J")\nhl.bind("SUPER + K", hl.dsp.exec_cmd("zeta-core --talk"))\n')
    f:close()
end
local real_getenv = os.getenv
os.getenv = function(k)
    if k == "XDG_RUNTIME_DIR" then return RUNTIME end
    if k == "HOME" then return FAKE_HOME end
    return real_getenv(k)
end
package.path = FAKE_HOME .. "/.config/hypr/?.lua;" .. CONFIG_DIR .. "/?.lua;" .. package.path

-------------------------------------------------------------------- fake world
local monitors = {
    { id = 1, name = "Virtual-1", focused = true, x = 0, y = 0, width = 1920, height = 1080,
      scale = 1, transform = 0, is_mirror = false },
}
local layers = { { namespace = "waybar", x = 12, y = 1008, w = 1896, h = 60, mapped = true, monitor = 1 } }
local wins = {}
local function add_window(t)
    local w = {
        address = t.address, mapped = true, floating = true, fullscreen = t.fullscreen or 0,
        xwayland = t.xwayland or false, title = t.title or "test", class = t.class or "test",
        at = { x = t.x, y = t.y }, size = { x = t.w, y = t.h },
        workspace = { id = 1, name = "1", special = t.special or false },
        monitor = monitors[1],
    }
    wins[#wins + 1] = w
    return w
end

local handlers, timers, binds, notes, dispatched = {}, {}, {}, {}, {}
local rules, monitor_rules, commands = {}, {}, {}
-- workspace 1 lives on this monitor (nil: workspace 1 does not exist)
local ws1_monitor = monitors[1]

local function descriptor(name)
    return function(args) return { dsp = name, args = args or {} } end
end
local dsp = setmetatable({}, { __index = function(t, k)
    local sub = setmetatable({}, { __index = function(t2, k2)
        local f = descriptor(k .. "." .. k2); rawset(t2, k2, f); return f end,
        __call = function(_, args) return { dsp = k, args = args or {} } end })
    rawset(t, k, sub)
    return sub
end })

local plugin = {}
local follow_mouse      -- last input.follow_mouse passed to hl.config
local cursor = { x = 5000, y = 5000 }
hl = {
    dsp = dsp,
    plugin = setmetatable({ load = function() end }, { __index = function(_, k)
        if k == "hyprbars" and WITH_BARS then return plugin.bars end
        return nil end }),
    notification = { create = function(n) notes[#notes + 1] = n.text end },
    config = function(c)
        if type(c) == "table" and type(c.input) == "table" and c.input.follow_mouse ~= nil then
            follow_mouse = c.input.follow_mouse
        end
    end,
    env = function() end,
    monitor = function(r) monitor_rules[#monitor_rules + 1] = r end,
    curve = function() end, animation = function() end, gesture = function() end,
    layer_rule = function() end, workspace_rule = function() end,
    window_rule = function(r) rules[r.name or ("#" .. (#rules + 1))] = r end,
    exec_cmd = function(c) commands[#commands + 1] = c end, define_submap = function(_, fn) fn() end,
    bind = function(keys, fn, opts) binds[#binds + 1] = { keys = keys, fn = fn, opts = opts or {} } end,
    -- like Hyprland: every bind whose keys match, without spaces or case
    unbind = function(keys)
        local function norm(k) return (k:gsub("%s", ""):lower()) end
        for i = #binds, 1, -1 do
            if norm(binds[i].keys) == norm(keys) then table.remove(binds, i) end
        end
    end,
    on = function(ev, fn) handlers[ev] = handlers[ev] or {}; table.insert(handlers[ev], fn) end,
    timer = function(fn, o)
        local t = { fn = fn, repeating = o.type == "repeat", timeout = o.timeout, enabled = true }
        function t.set_enabled(self, on) self.enabled = on end
        timers[#timers + 1] = t
        return t
    end,
    get_windows = function() return wins end,
    get_monitors = function() return monitors end,
    get_workspace = function(id)
        if id == 1 and ws1_monitor then return { id = 1, name = "1", monitor = ws1_monitor } end
        return nil
    end,
    get_layers = function(q)
        local out = {}
        for _, l in ipairs(layers) do if not q or not q.monitor or q.monitor.id == l.monitor then out[#out + 1] = l end end
        return out
    end,
    get_active_window = function() return nil end,
    get_cursor_pos = function() return { x = cursor.x, y = cursor.y } end,
    dispatch = function(d)
        dispatched[#dispatched + 1] = d
        local a = d.args
        local w = a.window
        if type(w) == "table" and w.at then
            if d.dsp == "window.move" and a.x then w.at = { x = a.x, y = a.y } end
            if d.dsp == "window.resize" and a.x then w.size = { x = a.x, y = a.y } end
            if d.dsp == "window.fullscreen" and a.action == "unset" then w.fullscreen = 0 end
        end
    end,
}
plugin.bars = { add_button = function() end }

local function fire(ev, ...)
    for _, fn in ipairs(handlers[ev] or {}) do fn(...) end
end
local function run_oneshots()
    local keep = {}
    local list = timers
    timers = {}
    for _, t in ipairs(list) do
        if t.repeating then keep[#keep + 1] = t else t.fn() end
    end
    for _, t in ipairs(timers) do keep[#keep + 1] = t end
    timers = keep
end
local function tick()
    for _, t in ipairs(timers) do if t.repeating and t.enabled then t.fn() end end
end

-------------------------------------------------------------------- load
local ok, err = pcall(real_dofile, CONFIG_DIR .. "/hyprland.lua")
check("hyprland.lua runs", ok, tostring(err))
if not ok then print(string.format("hyprland config: %d passed, %d failed", passed, failed)); os.exit(1) end
check("focus: Settings file of 4.0 kept, of 3.5 replaced by click-to-focus",
      follow_mouse == (WITH_BARS and 1 or 2), tostring(follow_mouse))

check("guard ready", zeta_window_guard_ready == true)
check("no error notification", #notes == 0, table.concat(notes, " | "))
local f = real_open(RUNTIME .. "/zeta-title-bars")
check("title bar flag written", f ~= nil)
if f then check("title bar flag value", f:read("l") == (WITH_BARS and "1" or "0")); f:close() end
local BAR = WITH_BARS and 32 or 0

-- keyboard exits
local want = { "close", "minimize", "maximize", "fullscreen", "windows", "recover",
               "force-pick", "force-active", "emergency", "drag", "resize" }
local have = {}
for _, b in ipairs(binds) do
    local d = b.opts.description
    if d and d:match("^zeta%-exit:") then have[d:sub(11)] = b end
end
for _, name in ipairs(want) do check("bind " .. name, have[name] ~= nil) end

-------------------------------------------------------------------- rules
-- every window floats; nothing limits how large the user can make it
local fa = rules["zeta-float-all"]
check("float-all rule", fa ~= nil and fa.float == true)
check("float-all: no max_size (the user can resize freely)", fa ~= nil and fa.max_size == nil)
for name, r in pairs(rules) do
    check("rule " .. name .. ": no max_size", r.max_size == nil)
end

-------------------------------------------------------------------- scale per monitor
-- the default zeta_monitor.lua ({ scale = 1 }): one general rule, nothing else
check("scale: one general rule", #monitor_rules == 1 and monitor_rules[1].output == ""
      and monitor_rules[1].scale == 1, tostring(#monitor_rules))
local function rule_for(name)
    local found
    for _, r in ipairs(monitor_rules) do if r.output == name then found = r end end
    return found
end
-- a laptop (1.5) with an external monitor (1): the external one is the
-- main screen, the laptop gets a rule of its own; equal values get none
monitor_rules = {}
check("zeta_apply_scale", zeta_apply_scale({ scale = 1, outputs = { ["Virtual-1"] = 1, ["eDP-1"] = 1.5 } }))
check("scale: general rule again", monitor_rules[1] and monitor_rules[1].output == "" and monitor_rules[1].scale == 1)
check("scale: laptop screen gets its own", rule_for("eDP-1") and rule_for("eDP-1").scale == 1.5)
check("scale: same as general, no rule", rule_for("Virtual-1") == nil)
-- odd names never reach Hyprland
monitor_rules = {}
zeta_apply_scale({ scale = 1, outputs = { ["eDP-1"] = 1.5, ['x" })'] = 2 } })
check("scale: odd name skipped", #monitor_rules == 2, tostring(#monitor_rules))
-- a screen plugged in later: its scale is computed once, by name
commands = {}
fire("monitor.added", { id = 5, name = "DP-3" })
fire("monitor.added", { id = 5, name = "DP-3" })
fire("monitor.added", { id = 6, name = "eDP-1" })
check("scale: refresh asked once for a new screen", #commands == 1 and commands[1] == "zeta-display-scale --refresh",
      table.concat(commands, " | "))
-- scale chosen by hand: every screen, the laptop's own rule undone
monitor_rules = {}
zeta_apply_scale({ scale = 1.25 })
check("scale by hand: general rule", monitor_rules[1] and monitor_rules[1].scale == 1.25)
check("scale by hand: own rule undone", rule_for("eDP-1") and rule_for("eDP-1").scale == 1.25)
commands = {}
fire("monitor.added", { id = 7, name = "DP-4" })
check("scale by hand: nothing computed for a new screen", #commands == 0)
-- no file to read (the fake home has none): nothing happens, no error
check("zeta_apply_scale without a file", zeta_apply_scale() == false)

-------------------------------------------------------------------- the guard at work
-- the selftest's window: off screen and huge
local w1 = add_window { address = "0x1", x = -400, y = -300, w = 2600, h = 1800 }
tick(); tick()
check("gentle pass: huge window shrunk", w1.size.x == 1904 and w1.size.y == 1008 - BAR - 16,
      w1.size.x .. "x" .. w1.size.y)
check("gentle pass: title bar inside", w1.at.y - BAR >= 0 and w1.at.x >= 0, w1.at.x .. "," .. w1.at.y)

-- window.open: strict at 300/1200 ms
local w2 = add_window { address = "0x2", x = 3000, y = 2000, w = 400, h = 300 }
fire("window.open", w2)
run_oneshots()
check("window.open: dialog inside", w2.at.x == 1520 and w2.at.y == 708, w2.at.x .. "," .. w2.at.y)

-- window.open: a window too large opens at 92% x 84% of the screen,
-- centered in the usable area (title bar below the top edge)
local big = add_window { address = "0xb1", x = 0, y = 0, w = 1910, h = 1070, class = "bigapp" }
fire("window.open", big)
run_oneshots()
check("window.open: large window opens at 92% x 84%", big.size.x == 1766 and big.size.y == 907,
      big.size.x .. "x" .. big.size.y)
local top = BAR + math.floor((1008 - BAR - 907) / 2)
check("window.open: large window centered", big.at.x == 77 and big.at.y == top, big.at.x .. "," .. big.at.y)
-- afterwards the user may make it as large as the usable area: left alone
big.at, big.size = { x = 0, y = BAR }, { x = 1920, y = 1008 - BAR }
tick(); tick()
check("user resize to the whole area kept", big.size.x == 1920 and big.size.y == 1008 - BAR,
      big.size.x .. "x" .. big.size.y)
big.mapped = false
-- a dialog of a system program is capped too (the zeta- apps are never enlarged)
local dlg = add_window { address = "0xb2", x = 0, y = 0, w = 1900, h = 1060, class = "zeta-settings" }
fire("window.open", dlg)
run_oneshots()
check("window.open: system window capped", dlg.size.x == 1766 and dlg.size.y == 907, dlg.size.x .. "x" .. dlg.size.y)
dlg.mapped = false
-- untitled X11 windows (menus) place and size themselves
local xmenu = add_window { address = "0xb3", x = 0, y = 0, w = 1900, h = 1060, xwayland = true, title = "", class = "" }
fire("window.open", xmenu)
run_oneshots()
check("window.open: untitled X11 window not capped", xmenu.size.x == 1900, xmenu.size.x .. "x" .. xmenu.size.y)
xmenu.mapped = false

-- untitled X11 menu: never touched
local menu = add_window { address = "0x3", x = -50, y = 900, w = 150, h = 400, xwayland = true, title = "" }
tick(); tick()
check("menu untouched", menu.at.x == -50)

-- monitor removed: the window's monitor is gone
local w4 = add_window { address = "0x4", x = 2500, y = 300, w = 800, h = 600 }
w4.monitor = nil
fire("monitor.removed", {})
run_oneshots()
check("monitor removed: window back", w4.at.x == 1120, w4.at.x .. "," .. w4.at.y)

-- two monitors left, the focused one is not the primary (workspace 1 is on
-- monitor 1): a window from the unplugged one comes back on monitor 1
monitors[1].focused = false
monitors[2] = { id = 2, name = "DP-2", focused = true, x = 1920, y = 0, width = 1920, height = 1080,
                scale = 1, transform = 0, is_mirror = false }
local w4b = add_window { address = "0x4b", x = 6000, y = 300, w = 800, h = 600 }
w4b.monitor = nil
fire("monitor.removed", {})
run_oneshots()
check("monitor removed: back on the primary display", w4b.at.x == 1120, w4b.at.x .. "," .. w4b.at.y)
-- workspace 1 now on monitor 2: that is the primary one
ws1_monitor = monitors[2]
w4b.at = { x = 6000, y = 300 }
fire("monitor.removed", {})
run_oneshots()
check("monitor removed: primary follows workspace 1", w4b.at.x == 3040, w4b.at.x .. "," .. w4b.at.y)
w4b.mapped = false
ws1_monitor = monitors[1]
monitors[1].focused = true
monitors[2] = nil

-- scale change to 2: logical 960x540, bar moves to y=468
monitors[1].scale = 2
layers[1].y, layers[1].w = 468, 936
fire("monitor.layout_changed")
run_oneshots()
for _, w in ipairs({ w1, w2, w4 }) do
    check("scale change: " .. w.address .. " fits",
          w.at.x >= 0 and w.at.y - BAR >= 0 and w.at.x + w.size.x <= 960 and w.at.y + w.size.y <= 468,
          string.format("%d,%d %dx%d", w.at.x, w.at.y, w.size.x, w.size.y))
end

-- restored from the hidden workspace at its old place
local w5 = add_window { address = "0x5", x = 1500, y = 900, w = 300, h = 200 }
fire("window.move_to_workspace", w5, w5.workspace)
run_oneshots()
check("restored window reachable", w5.at.x + 96 <= 960 and w5.at.y <= 468, w5.at.x .. "," .. w5.at.y)

-- Super+Shift+W: full screen left, then back inside
local w6 = add_window { address = "0x6", x = 0, y = 0, w = 960, h = 540, fullscreen = 2 }
have["recover"].fn()
check("recover: full screen left", w6.fullscreen == 0)
run_oneshots()
check("recover: inside after leaving full screen", w6.at.y - BAR >= 0 and w6.at.y + w6.size.y <= 468)

-- a monitor still being set up (no mode yet) is ignored
monitors[2] = { id = 2, name = "HDMI-A-1", focused = false, x = 960, y = 0, width = 0, height = 0,
                scale = 1, transform = 0, is_mirror = false }
fire("monitor.added", monitors[2])
run_oneshots(); tick(); tick()
check("monitor without a mode: windows keep their size", w1.size.x == 944, w1.size.x .. "x" .. w1.size.y)
monitors[2] = nil

-- a minimized window is never touched
local w7 = add_window { address = "0x7", x = -9000, y = -9000, w = 300, h = 200, special = true }
tick(); tick(); zeta_recover(); run_oneshots()
check("minimized untouched", w7.at.x == -9000)

-- snap layouts (window_snap.lua through hyprland.lua's adapter)
check("snap ready", zeta_snap_ready == true)
local snap_binds = {}
for _, b in ipairs(binds) do
    local d = b.opts.description
    if d and d:match("^zeta%-snap:") then snap_binds[d:sub(11)] = b end
end
for _, name in ipairs({ "left", "right", "maximize", "restore", "menu" }) do
    check("bind snap " .. name, snap_binds[name] ~= nil)
end
local w8 = add_window { address = "0x8", x = 100, y = 100, w = 400, h = 300 }
check("snap left by address", zeta_snap("left", "address:0x8"))
run_oneshots()
-- monitor 1 is now scale 2: logical 960x540, bar at 468
check("snap left: left half of the usable area",
      w8.at.x == 8 and w8.at.y - BAR == 8 and w8.at.x + w8.size.x == 476 and w8.at.y + w8.size.y == 460,
      string.format("%d,%d %dx%d", w8.at.x, w8.at.y, w8.size.x, w8.size.y))
check("snap restore", zeta_snap("restore", "0x8"))
check("snap restore: back", w8.at.x == 100 and w8.size.x == 400, w8.at.x .. "," .. w8.at.y)
local before = #dispatched
zeta_snap("maximize", "0x8")
local d = dispatched[#dispatched]
check("snap maximize", #dispatched == before + 1 and d.dsp == "window.fullscreen"
      and d.args.mode == "maximized" and d.args.action == "set")
check("snap of a minimized window refused", not zeta_snap("left", "0x7"))
check("snap of an unknown name refused", not zeta_snap("os.exit", "0x8"))
snap_binds["left"].fn()       -- no active window in this fake world: nothing, no error

-------------------------------------------------------------------- ZETA's keys
local function runs(keys)
    local out = {}
    for _, b in ipairs(binds) do
        if b.keys == keys and type(b.fn) == "table" and b.fn.dsp == "exec_cmd" then out[#out + 1] = b.fn.args end
    end
    return table.concat(out, " | ")
end
check("shortcut moved in Settings: Super + J free", runs("SUPER + J") == "", runs("SUPER + J"))
check("shortcut moved in Settings: Super + K talks", runs("SUPER + K") == "zeta-core --talk", runs("SUPER + K"))
check("Copilot key talks", runs("SUPER + SHIFT + XF86TouchpadOff") == "zeta-core --talk")
check("assistant key talks", runs("XF86Assistant") == "zeta-core --talk")
check("ZETA mode untouched", runs("SUPER + SHIFT + J") == "zeta-core --mode")

-- snap while dragging: Super + button down starts watching (a timer that
-- is off otherwise), the window follows the pointer to the left edge, the
-- preview file says where it goes, button up snaps it there
check("snap while dragging on", zeta_snap_drag == true)
local drag_binds = {}
for _, b in ipairs(binds) do
    local d = b.opts.description
    if d and d:match("^zeta%-drag:") then drag_binds[d:sub(11)] = b end
end
local down, up = drag_binds["begin"], drag_binds["end"]
check("drag binds: button down with Super, let through",
      down ~= nil and down.keys == "SUPER + mouse:272" and down.opts.non_consuming == true)
check("drag binds: button up with any modifier, let through", up ~= nil and up.keys == "mouse:272"
      and up.opts.release == true and up.opts.ignore_mods == true and up.opts.non_consuming == true)
local drag_timer
for _, t in ipairs(timers) do
    if t.repeating and t.timeout == 50 then drag_timer = t end
end
check("drag timer: there and off", drag_timer ~= nil and drag_timer.enabled == false)
if down and up and drag_timer then
    up.fn()                                     -- an ordinary click: nothing
    check("a click: no timer", not drag_timer.enabled)
    local w9 = add_window { address = "0x9", x = 300, y = 200, w = 300, h = 200 }
    local function drag_to(x, y)
        w9.at = { x = w9.at.x + x - cursor.x, y = w9.at.y + y - cursor.y }
        cursor = { x = x, y = y }
        tick()
    end
    commands = {}
    cursor = { x = 400, y = 300 }
    down.fn()
    check("drag: timer on while the button is held", drag_timer.enabled)
    drag_to(200, 300)
    drag_to(0, 300)
    local pf = real_open(RUNTIME .. "/zeta-snap-preview")
    local line = pf and pf:read("l")
    if pf then pf:close() end
    -- monitor 1 at scale 2: logical 960x540, usable 960x468
    check("drag: preview of the left half", line == "show Virtual-1 8 8 468 452", tostring(line))
    check("drag: the preview program started once",
          #commands == 1 and commands[1] == "zeta-snap preview", table.concat(commands, " | "))
    up.fn()
    run_oneshots()
    check("drag: dropped at the left edge, left half",
          w9.at.x == 8 and w9.at.y - BAR == 8 and w9.at.x + w9.size.x == 476 and w9.at.y + w9.size.y == 460,
          string.format("%d,%d %dx%d", w9.at.x, w9.at.y, w9.size.x, w9.size.y))
    check("drag: timer off again", not drag_timer.enabled)
    pf = real_open(RUNTIME .. "/zeta-snap-preview")
    line = pf and pf:read("l")
    if pf then pf:close() end
    check("drag: the preview is told to end", line == "end", tostring(line))
    check("drag: restore goes to where the drag started", zeta_snap("restore", "0x9")
          and w9.at.x == 300 and w9.at.y == 200 and w9.size.x == 300, w9.at.x .. "," .. w9.at.y)
    -- turned off in Settings (live, through hyprctl eval)
    zeta_snap_drag = false
    cursor = { x = 400, y = 300 }
    down.fn()
    check("drag off: not watched", not drag_timer.enabled)
    zeta_snap_drag = true
    w9.mapped = false
end

-- errors inside the guard are caught and shown as a notification
check("no runtime errors", #notes == 0, table.concat(notes, " | "))

os.execute("rm -rf " .. RUNTIME .. " " .. FAKE_HOME)
print(string.format("hyprland config (%s): %d passed, %d failed", WITH_BARS and "title bars" or "no title bars", passed, failed))
os.exit(failed == 0 and 0 or 1)

-- SPDX-License-Identifier: GPL-3.0-or-later
-- ZETA RAYS — Hyprland configuration (0.55, Lua format)

-- Accent color: the zeta_colors.lua file is written by zeta-accent
local ok, colors = pcall(require, "zeta_colors")
if not ok or type(colors) ~= "table" then
    colors = { accent = "rgb(3A8DFF)" }
end

-- Virtual machine (VirtualBox, QEMU...): zeta-desktop-session writes zeta_vm.lua.
-- In VMs the hardware cursor is often invisible, so we use the software one.
-- When pcall fails it returns the error message in place of the value: it
-- must be reduced to a real boolean, otherwise an error string would count
-- as "I am in a VM" and throw off the effects below.
local vm_ok, vm_val = pcall(require, "zeta_vm")
local is_vm = (vm_ok and vm_val == true)
if is_vm then
    -- in VMs the hardware cursor is often invisible
    hl.config({ cursor = { no_hardware_cursors = true } })
end

-- NVIDIA driver installed from Settings › AI (/usr/libexec/zeta-gpu-driver):
-- its settings, only while nvidia_drm runs with modesetting.
local nv = io.open("/sys/module/nvidia_drm/parameters/modeset", "r")
if nv then
    local modeset = nv:read("*l")
    nv:close()
    if modeset == "Y" then
        pcall(dofile, "/etc/zeta/hypr/nvidia.lua")
    end
end

-------------------
---- MONITORS ----
-------------------

-- Scale computed at login by zeta-display-scale from each screen's real DPI
-- (EDID). zeta_monitor.lua is
--   { scale = S, outputs = { ["eDP-1"] = 1.5, ["HDMI-A-1"] = 1 } }
-- "scale" (the first screen's) is the general rule; a screen whose own scale
-- is different gets a rule of its own, so a laptop with an external monitor
-- no longer takes the external monitor's scale (or the other way round).
-- Without "outputs" (scale chosen by hand in Settings › Appearance, or a file
-- written by an older version) every screen uses "scale". Hyprland's "auto"
-- scale gets it wrong without an EDID (in VMs it picks 2x).
-- XWayland keeps its default scaling (no force_zero_scaling): X11 apps are
-- drawn at the screen's scale by Hyprland.
local mon_ok, mon = pcall(require, "zeta_monitor")
local zeta_mon = (mon_ok and type(mon) == "table") and mon or {}
local monitor_scale = tonumber(zeta_mon.scale) or 1

hl.monitor({
    output   = "",
    mode     = "preferred",
    position = "auto",
    scale    = monitor_scale,
})

-- output name -> scale given to it by a rule of its own (remembered so that
-- the rule can be undone when the scale is chosen by hand later)
local zeta_scaled = {}
local function zeta_output_rules(t)
    local general = tonumber(t.scale) or 1
    local outputs = type(t.outputs) == "table" and t.outputs or {}
    for name, value in pairs(outputs) do
        local s = tonumber(value)
        if type(name) == "string" and name:match("^[%w%-]+$") and s and s > 0
           and (s ~= general or zeta_scaled[name]) then
            hl.monitor({ output = name, mode = "preferred", position = "auto", scale = s })
            zeta_scaled[name] = s
        end
    end
    -- a screen with a rule of its own that no longer has a value of its own:
    -- back to the general scale
    for name in pairs(zeta_scaled) do
        local s = tonumber(outputs[name])
        if not (s and s > 0) then
            hl.monitor({ output = name, mode = "preferred", position = "auto", scale = general })
            zeta_scaled[name] = general
        end
    end
end
zeta_output_rules(zeta_mon)

-- Settings › Displays: resolution, refresh rate, scale, rotation, position,
-- mirroring and primary display, remembered per display (make, model, serial
-- number). Rules for a specific display take precedence over the general one
-- above, which remains for displays that were never configured, and over the
-- automatic scale of each screen: Hyprland uses the LAST rule that matches a
-- screen, and these are always added after the automatic ones.
-- The file exists only after the first "Keep" in Settings: Hyprland reports a
-- require of a module that does not exist as a configuration error (red box)
-- even inside pcall, so we check for the file first.
local disp_path = os.getenv("HOME") .. "/.config/hypr/zeta_displays.lua"
local disp_file = io.open(disp_path, "r")
local disp_ok, apply_displays = false, nil
-- the display chosen as primary in Settings › Displays (it hosts workspace
-- 1): its selector, "desc:make model serial" or a connector name
local zeta_primary_output
if disp_file then
    local text = disp_file:read("*a") or ""
    disp_file:close()
    zeta_primary_output = text:match('workspace = "1", monitor = "([^"]+)"')
    disp_ok, apply_displays = pcall(require, "zeta_displays")
end
if disp_ok and type(apply_displays) == "function" then
    local ok_s, err_s = pcall(apply_displays)
    if not ok_s then hl.notification.create({ text = "zeta_displays: " .. tostring(err_s), timeout = 5000 }) end
end

-- The scale again: the general rule, one rule per screen, then the Settings ›
-- Displays rules (added last, so they still win). t is a table like the one
-- in zeta_monitor.lua; without it the file is read again. zeta-appearance
-- (scale changed in Settings) and "zeta-display-scale --refresh" (a screen
-- plugged in) call zeta_apply_scale() through hyprctl eval.
function zeta_apply_scale(t)
    if type(t) ~= "table" then
        t = nil
        local path = os.getenv("HOME") .. "/.config/hypr/zeta_monitor.lua"
        local f = io.open(path, "r")
        if f then
            f:close()
            local ok_f, v = pcall(dofile, path)
            if ok_f and type(v) == "table" then t = v end
        end
        if not t then return false end
    end
    zeta_mon = t
    hl.monitor({ output = "", mode = "preferred", position = "auto", scale = tonumber(t.scale) or 1 })
    zeta_output_rules(t)
    if disp_ok and type(apply_displays) == "function" then pcall(apply_displays) end
    return true
end

-- A screen plugged in after login has no scale of its own yet:
-- "zeta-display-scale --refresh" computes it from its EDID, rewrites
-- zeta_monitor.lua and calls zeta_apply_scale() (once per screen name, and
-- never when the scale was chosen by hand: then there is no "outputs").
-- The Settings › Displays rules are applied again too: at startup the
-- displays are connected after the configuration is read, and mirroring
-- needs the connector name, known only now.
local zeta_scale_asked = {}
hl.on("monitor.added", function(m)
    local name = m and m.name
    if type(zeta_mon.outputs) == "table" and type(name) == "string" and name:match("^[%w%-]+$")
       and zeta_mon.outputs[name] == nil and not zeta_scale_asked[name] then
        zeta_scale_asked[name] = true
        hl.exec_cmd("zeta-display-scale --refresh")
    end
    if disp_ok and type(apply_displays) == "function" then pcall(apply_displays) end
end)

-------------------
---- STARTUP ----
-------------------

hl.on("hyprland.start", function()
    hl.exec_cmd("zeta-session")
end)

-- Pointer size chosen in Settings > Appearance (zeta-appearance)
-- Keyboard layout of the system (installer, Settings > Language & Region):
-- zeta-desktop-session writes zeta_keyboard.lua from /etc/default/keyboard.
local kb_ok, kb = pcall(require, "zeta_keyboard")
if not kb_ok or type(kb) ~= "table" then kb = {} end
local asp_ok, asp = pcall(require, "zeta_appearance")
local cursor_size = (asp_ok and type(asp) == "table" and asp.cursor) or 24
local light_theme = asp_ok and type(asp) == "table" and asp.theme == "light"
-- Effects chosen in Settings › Appearance. Turning them off makes the desktop
-- more responsive on slow machines; the defaults stay the ZETA RAYS ones.
local asp_t = (asp_ok and type(asp) == "table") and asp or {}
local animations   = asp_t.animations ~= false
local transparency = asp_t.transparency ~= false
local corners      = tonumber(asp_t.corners) or 14

hl.env("XCURSOR_SIZE", tostring(cursor_size))
hl.env("HYPRCURSOR_SIZE", tostring(cursor_size))
hl.env("QT_QPA_PLATFORM", "wayland;xcb")

-------------------
---- APPEARANCE ----
-------------------

hl.config({
    general = {
        gaps_in     = 6,
        gaps_out    = 12,
        border_size = 1,
        col = {
            active_border   = colors.accent,
            inactive_border = light_theme and "rgba(00000018)" or "rgba(ffffff14)",
        },
        resize_on_border = true,
        allow_tearing    = false,
        layout = "dwindle",
    },

    decoration = {
        rounding       = corners,
        rounding_power = 2,
        active_opacity   = 1.0,
        inactive_opacity = 1.0,

        -- The cost of the effects adapts to the machine. Blur and shadows are
        -- the compositor's heaviest operation: "passes = 3" redoes the
        -- computation three times over the whole blurred area. On a real
        -- computer with a GPU you do not notice it; inside a virtual machine,
        -- where everything is drawn by the CPU, it is the main reason the
        -- desktop felt slow. In VMs the same glass look is kept, but with a
        -- single pass and a small radius: it costs about an eighth.
        shadow = {
            enabled      = transparency and not is_vm,
            range        = 40,
            render_power = 3,
            color        = 0xaa000000,
        },

        blur = {
            enabled  = transparency,
            size     = is_vm and 4 or 10,
            -- two passes: looks almost the same as three, a third less work
            passes   = is_vm and 1 or 2,
            vibrancy = 0.17,
            -- do not re-blur what is already behind an opaque window
            new_optimizations = true,
            xray              = true,
        },
    },

    animations = {
        enabled = animations,
    },

    -- A calm, stable picture on every graphics card and monitor (the owner's
    -- Intel N100 mini PC showed windows pulsing and washed-out colors; virtual
    -- machines never did, because there the apps draw without the GPU).
    -- ZETA RAYS has no HDR content, so everything is plain sRGB:
    --   cm_enabled        colour management off: GTK 4.18 apps (text editor,
    --                     Settings, Files...) no longer switch to colour-managed
    --                     drawing through Hyprland's colour pipeline
    --   use_fp16          no experimental 16-bit internal buffer
    --   send_content_type the monitor is not told the content type, so it does
    --                     not switch its own picture mode (brightness, colours)
    --   cm_auto_hdr       never switch to HDR by itself
    -- Written out even where they match Hyprland's defaults, so that a future
    -- version cannot change them silently: no adaptive sync (VRR changes the
    -- brightness of some monitors), no direct scanout (it can show one wrong
    -- frame when it switches on or off), no tearing.
    render = {
        cm_enabled        = false,
        use_fp16          = 0,
        send_content_type = false,
        cm_auto_hdr       = 0,
        direct_scanout    = 0,
    },

    dwindle = {
        preserve_split = true,
    },

    misc = {
        vrr                     = 0,
        force_default_wallpaper = 0,
        disable_hyprland_logo   = true,
        disable_splash_rendering = true,
        background_color        = light_theme and 0xfff6f6f8 or 0xff000000,
        -- if the lock screen exits, a new one can take over the session
        allow_session_lock_restore = true,
        -- display standby: keyboard or mouse wake it up
        key_press_enables_dpms   = true,
        mouse_move_enables_dpms  = true,
    },

    input = {
        kb_layout    = kb.layout or "us",
        kb_variant   = kb.variant or "",
        kb_options   = kb.options or "",
        -- As on macOS: the keyboard stays with the window you clicked, while
        -- the pointer (hover, scrolling) works on whatever window is under it
        -- ("detached"). With 1 (focus follows the pointer) every pass of the
        -- pointer over overlapping windows moved the keyboard focus, so their
        -- borders and title bars flashed between the active and inactive
        -- colors and typing could land in the window behind. Settings ›
        -- Windows & Multitasking can still turn focus-follows-pointer on.
        follow_mouse = 2,
        -- and no exception when the pointer passes between a tiled window
        -- (Super + Shift + V) and a floating one: by default (1) Hyprland
        -- moves the focus there even with follow_mouse 2
        float_switch_override_focus = 0,
        touchpad = {
            natural_scroll = true,
        },
    },
})

-- Settings › Keyboard & Mouse (zeta_input.lua), › Accessibility
-- (zeta_accessibility.lua) and › Windows & Multitasking (zeta_windows.lua):
-- each returns { config = <hl.config table> } (zeta_windows also
-- { memory = true|false }, read by WINDOW MEMORY below).
-- Defaults ship in /etc/skel; the file is checked first, because a require
-- of a missing module is a configuration error (red box) even inside pcall.
local zeta_user = {}
for _, name in ipairs({ "zeta_input", "zeta_accessibility", "zeta_windows" }) do
    local f = io.open(os.getenv("HOME") .. "/.config/hypr/" .. name .. ".lua", "r")
    if f then
        f:close()
        local ok_u, t = pcall(require, name)
        if ok_u and type(t) == "table" then
            -- zeta_windows.lua written before 4.0 always carried the old
            -- default (follow_mouse 1, or 0 for "off"): only a file with the
            -- new "focus" key holds a real choice
            if name == "zeta_windows" and t.focus == nil and type(t.config) == "table"
                    and type(t.config.input) == "table" then
                t.config.input.follow_mouse = nil
            end
            zeta_user[name] = t
            if type(t.config) == "table" then pcall(hl.config, t.config) end
        end
    end
end
-- The pointer stays where it is when a window comes forward from the
-- keyboard or from ZETA (Alt+Tab, Ctrl+Tab, a thumbnail, zeta-core --talk):
-- with click to focus (follow_mouse 2, the default) nothing needs it over
-- the window. It jumped to the middle of ZETA's window, over a label, and
-- opened its tooltip (9 Dec). With focus-follows-pointer it must follow.
local zeta_win = zeta_user.zeta_windows
local zeta_fm = zeta_win and type(zeta_win.config) == "table" and type(zeta_win.config.input) == "table"
    and zeta_win.config.input.follow_mouse or nil
if zeta_fm == nil or zeta_fm == 2 then
    hl.config({ cursor = { no_warps = true } })
end
-- the shortcut that switches keyboard layouts (only with two or more)
local zeta_inp = zeta_user.zeta_input
if zeta_inp and type(zeta_inp.kb_switch) == "string" and (kb.options or ""):find("grp:", 1, true) then
    hl.config({ input = { kb_options = (string.gsub(kb.options, "grp:[%w_]+", zeta_inp.kb_switch)) } })
end
-- zoom level at start (Super + plus / minus change it, see SHORTCUTS)
local zeta_a11y = (zeta_user.zeta_accessibility or {}).config or {}
zeta_zoom_level = tonumber(zeta_a11y.cursor and zeta_a11y.cursor.zoom_factor) or 1

-- Animations: smooth and quick
hl.curve("zeta",   { type = "bezier", points = { {0.2, 0.9}, {0.1, 1} } })
hl.curve("linear", { type = "bezier", points = { {0, 0},     {1, 1}   } })

hl.animation({ leaf = "global",     enabled = true, speed = 8,   bezier = "zeta" })
hl.animation({ leaf = "border",     enabled = true, speed = 5,   bezier = "zeta" })
-- Windows open and close with a fade only (fadeIn/fadeOut, part of "fade"
-- above), never with a change of size or position: "popin" really resizes
-- the window at every frame (Hyprland 0.55, DesktopAnimationManager.cpp:
-- animationPopin animates m_realSize from 90% to 100%), so its content was
-- stretched and redrawn while it appeared and the window seemed to wobble;
-- on the owner's Intel computer it looked like flicker, most of all in the
-- text editor (17 October 2026). Window styles accept only slide, gnomed and
-- popin, all of them with movement: the movement animations are off.
hl.animation({ leaf = "windowsIn",  enabled = false })
hl.animation({ leaf = "windowsOut", enabled = false })
-- Moves and resizes made by ZETA (the window guard bringing a window back,
-- small main windows enlarged when they open) are instant: animated, the
-- old content was shown stretched for a few frames and then redrawn at the
-- new size, which looked like the window was trembling (frames captured on
-- 17 October 2026). Dragging with the mouse is never animated anyway.
hl.animation({ leaf = "windowsMove", enabled = false })
hl.animation({ leaf = "fade",       enabled = true, speed = 3,   bezier = "zeta" })
hl.animation({ leaf = "layersIn",   enabled = true, speed = 3,   bezier = "zeta",   style = "fade" })
hl.animation({ leaf = "layersOut",  enabled = true, speed = 1.5, bezier = "linear", style = "fade" })
hl.animation({ leaf = "workspaces", enabled = true, speed = 3,   bezier = "zeta",   style = "slide" })

hl.gesture({ fingers = 3, direction = "horizontal", action = "workspace" })

-------------------
---- TITLE BARS ----
-------------------

-- Hyprland draws no decorations: without this plugin no window would have
-- close / minimize / maximize. The plugin is compiled at build time against
-- this very Hyprland version (hook 0400).
-- On first startup the plugin is not loaded yet when the configuration is
-- read: zeta-session runs a "hyprctl reload" that completes the cycle.
local BARS = "/usr/lib/zeta/hypr/hyprbars.so"
local bars_file = io.open(BARS, "r")
if bars_file then
    bars_file:close()
    hl.plugin.load(BARS)
end

if hl.plugin.hyprbars then
    hl.config({
        plugin = {
            hyprbars = {
                enabled                    = true,
                bar_height                 = 32,
                -- the title bar follows the theme chosen in Settings. Fully
                -- opaque: at 95% whatever lies behind showed through, and a
                -- moving picture there (ZETA's animated face, a video, a page
                -- that scrolls) made the title bars shimmer as if they were
                -- flickering
                bar_color                  = light_theme and "rgba(F2F2F4FF)" or "rgba(1C1C1EFF)",
                col                        = { text = light_theme and "rgb(1C1C1E)" or "rgb(EDEDEA)" },
                bar_text_size              = 11,
                bar_text_font              = "Roboto",
                bar_text_align             = "center",
                bar_buttons_alignment      = "left",
                bar_padding                = 12,
                bar_button_padding         = 8,
                bar_part_of_window         = true,
                bar_precedence_over_border = true,
                -- the bar is opaque: a blur behind it would not be visible,
                -- but it was computed for every window on every frame
                bar_blur                   = false,
                icon_on_hover              = true,
                on_double_click            = [[hyprctl dispatch 'hl.dsp.window.fullscreen({ mode = "maximized" })']],
            },
        },
    })

    -- Order from the left: close, minimize, maximize.
    hl.plugin.hyprbars.add_button({
        bg_color = "rgb(FF5F57)", fg_color = "rgba(00000099)", size = 13, icon = "×",
        action = [[hyprctl dispatch 'hl.dsp.window.close()']],
    })
    hl.plugin.hyprbars.add_button({
        bg_color = "rgb(FEBC2E)", fg_color = "rgba(00000099)", size = 13, icon = "–",
        action = "zeta-windows minimize",
    })
    hl.plugin.hyprbars.add_button({
        bg_color = "rgb(28C840)", fg_color = "rgba(00000099)", size = 13, icon = "+",
        action = [[hyprctl dispatch 'hl.dsp.window.fullscreen({ mode = "maximized" })']],
    })
end

-------------------
---- RULES ----
-------------------

-- Bar, launcher and notifications with the glass effect
hl.layer_rule({ name = "zeta-bar-blur",      match = { namespace = "^waybar$" },        blur = true, ignore_alpha = 0.1 })
hl.layer_rule({ name = "zeta-launcher-blur", match = { namespace = "^zeta-launcher$" }, blur = true, ignore_alpha = 0.1 })
hl.layer_rule({ name = "zeta-search-blur",   match = { namespace = "^zeta-search$" },    blur = true, ignore_alpha = 0.1 })
hl.layer_rule({ name = "zeta-notify-blur",   match = { namespace = "^notifications$" }, blur = true, ignore_alpha = 0.1 })
hl.layer_rule({ name = "zeta-control-blur",  match = { namespace = "^zeta-control$" },  blur = true, ignore_alpha = 0.1 })
hl.layer_rule({ name = "zeta-clipboard-blur", match = { namespace = "^zeta-clipboard$" }, blur = true, ignore_alpha = 0.1 })
hl.layer_rule({ name = "zeta-power-blur",    match = { namespace = "^zeta-power-menu$" },  blur = true, ignore_alpha = 0.1 })
hl.layer_rule({ name = "zeta-switcher-blur", match = { namespace = "^zeta-switcher$" }, blur = true, ignore_alpha = 0.1 })
hl.layer_rule({ name = "zeta-captions-blur", match = { namespace = "^zeta-captions$" }, blur = true, ignore_alpha = 0.1 })
-- the snapshot of the window being minimized must appear instantly, on top
-- of the real window: with a fade a jump would be visible (zeta-minimize)
hl.layer_rule({ name = "zeta-minimize-instant", match = { namespace = "^zeta-minimize$" }, no_anim = true })
-- the screenshot toolbar must vanish at once: the capture starts right after
hl.layer_rule({ name = "zeta-screenshot-instant", match = { namespace = "^zeta-screenshot$" }, no_anim = true })

-- Floating, centered windows, as on macOS (Super + Shift + V to tile them).
-- A window OPENS at most 92% x 84% of its screen, so on small screens nothing
-- ends up under the bar (window.open below, zeta_open_size); afterwards the
-- user can make it as large as they like (borders, Super + right-drag, snap
-- layouts). No max_size here: it would also stop the user from resizing.
-- Larger than the screen itself, the window guard shrinks it.
hl.window_rule({ name = "zeta-float-all", match = { class = ".*" }, float = true, center = true })
-- Mail: on first launch Thunderbird does not request a size and the main
-- window opened tiny (250x300). Only main windows (title "... - Mozilla
-- Thunderbird"), not dialogs; afterwards it remembers the size by itself.
hl.window_rule({ name = "zeta-mail-size",
                 match = { class = "^thunderbird$", title = ".*Mozilla Thunderbird$" },
                 size = "(monitor_w*0.8) (monitor_h*0.78)" })
-- Firefox: same thing on first launch (small window, the ZETA RAYS start page
-- was only half visible). Only main windows.
hl.window_rule({ name = "zeta-browser-size",
                 match = { class = "^firefox-esr$", title = ".*Mozilla Firefox$" },
                 size = "(monitor_w*0.8) (monitor_h*0.78)" })
-- Blender: the main window is always large, like the system package's one.
-- Versions downloaded from blender.org (5.x) open on Wayland under another
-- name (org.blender.Blender) with a small default size; the system one goes
-- through X11 as "Blender". Only the main window ("Blender", "Blender
-- [file]", "file - Blender 5.2", and also "(Unsaved) - Blender 5.2.2 LTS":
-- without the "LTS" suffix the rule did not fire and 5.2.2 started on
-- Wayland opened at 320x240): Preferences, Render and the file dialogs keep
-- their own size.
hl.window_rule({ name = "zeta-blender-size",
                 match = { class = "^([Bb]lender|org\\.blender\\.Blender)$",
                           title = "^(Blender|Blender\\*?( \\[.*\\])?|.* - Blender( [0-9.]+)?( [A-Za-z][A-Za-z ]*)?)$" },
                 size = "(monitor_w*0.92) (monitor_h*0.84)" })
-- the compose window, by its title in English or Italian (the Italian words
-- are language data: thunderbird_compose_titles in i18n-data/hyprland.json,
-- a list of plain words read without a JSON library)
local function zeta_i18n_words(key)
    local words = {}
    local f = io.open("/usr/share/zeta/i18n-data/hyprland.json", "r")
    if not f then return words end
    local text = f:read("*a") or ""
    f:close()
    local list = text:match('"' .. key .. '"%s*:%s*%[(.-)%]')
    for word in (list or ""):gmatch('"([^"]*)"') do
        words[#words + 1] = word
    end
    return words
end
local compose_titles = zeta_i18n_words("thunderbird_compose_titles")
compose_titles[#compose_titles + 1] = "Compose"
compose_titles[#compose_titles + 1] = "Write"
hl.window_rule({ name = "zeta-mail-compose",
                 match = { class = "^thunderbird$", title = "^(" .. table.concat(compose_titles, "|") .. "): .*" },
                 size = "(monitor_w*0.62) (monitor_h*0.72)" })

-- Main windows that open small. Here every window is floating, and a program
-- with no saved size opens at its factory minimum size (Thunar 640x480, the
-- text editor 700x520): on a large screen it looked like a "collapsed" window
-- to be enlarged by hand.
-- Only main windows are enlarged: a program's first window, or a new one
-- with the same title ending ("... - Thunar"). Dialogs (Preferences, Copy
-- files, Authenticate, Properties) stay as they are, and so does a program
-- that already remembers a large size.
local ZETA_DO_NOT_ENLARGE = { "^zenity$", "^yad$", "^kdialog$", "^polkit", "^pinentry",
    "portal", "^gcr%-prompter$", "^zeta%-", "^org%.zetarays%.", "^nm%-", "^blueman" }

local function zeta_title_suffix(t)
    return (t or ""):match(" [-—] ([^-—]+)$")
end

local function zeta_is_main_window(w)
    local suffix = zeta_title_suffix(w.title)
    local others = 0
    for _, a in ipairs(hl.get_windows()) do
        if a.address ~= w.address and a.class == w.class and a.mapped then
            others = others + 1
            if suffix and zeta_title_suffix(a.title) == suffix then return true end
        end
    end
    return others == 0
end

-------------------
---- WINDOWS ALWAYS REACHABLE ----
-------------------

-- No window may end up where it cannot be closed, minimized, moved or
-- reached. An X11 program can move itself after opening (even to negative
-- coordinates) or ask for a size larger than the screen; unplugging a
-- monitor or changing resolution or scale can leave a window outside; a
-- dialog can place itself off screen. Here, in the compositor itself (no
-- second window manager), every floating window keeps its title bar and
-- buttons (on the left) inside the usable area: the screen minus the
-- ZETA RAYS bar. The decisions live in /usr/lib/zeta/hypr/window_guard.lua
-- (plain Lua, unit-tested outside Hyprland); here they are connected to
-- Hyprland's timers, events and dispatchers.
-- The title bar (hyprbars) sits ABOVE the window position.
local ZG_BAR = hl.plugin.hyprbars and 32 or 0

-- Tell the rest of the desktop whether title bars (and their buttons) are
-- there: without them the bar always shows the Windows button
-- (zeta-windows button / count), so every window can still be closed or minimized
-- with the mouse.
do
    local rt = os.getenv("XDG_RUNTIME_DIR")
    local f = rt and io.open(rt .. "/zeta-title-bars", "w")
    if f then
        f:write(ZG_BAR > 0 and "1\n" or "0\n")
        f:close()
    end
end

local ZG_LIB_FILE = "/usr/lib/zeta/hypr/window_guard.lua"
local zg_lib, zg_error = nil, "missing"
do
    -- checked first: a missing file must not become a configuration error
    local f = io.open(ZG_LIB_FILE, "r")
    if f then
        f:close()
        local ok, lib = pcall(dofile, ZG_LIB_FILE)
        if ok and type(lib) == "table" then zg_lib = lib else zg_error = tostring(lib) end
    end
end

-- Snapshot of a Hyprland window as plain values (each field read once).
local function zeta_snapshot(w)
    local at, size, ws, m = w.at, w.size, w.workspace, w.monitor
    return {
        ref = w, address = w.address,
        x = at.x, y = at.y, w = size.x, h = size.y,
        mapped = w.mapped, floating = w.floating, fullscreen = w.fullscreen,
        xwayland = w.xwayland, title = w.title, class = w.class,
        has_workspace = ws ~= nil, special = ws ~= nil and ws.special or false,
        monitor = m and m.id or nil,
    }
end

-- The primary display: the one hosting workspace 1; when workspace 1 does not
-- exist right now, the one chosen in Settings › Displays. Windows left on a
-- monitor that was unplugged come back there (window_guard.lua, area_for).
local function zeta_primary_id(monitors)
    local ok, id = pcall(function()
        local ws = hl.get_workspace and hl.get_workspace(1)
        local m = ws and ws.monitor
        return m and m.id or nil
    end)
    if ok and id then return id end
    local sel = zeta_primary_output
    if not sel then return nil end
    local desc = sel:match("^desc:%s*(.-)%s*$")
    for _, m in ipairs(monitors) do
        if desc then
            if desc ~= "" and (m.description or ""):sub(1, #desc) == desc then return m.id end
        elseif m.name == sel then
            return m.id
        end
    end
    return nil
end

-- Usable area of every monitor, in logical coordinates (like windows).
local function zeta_areas()
    local out = {}
    local monitors = hl.get_monitors()
    local primary = zeta_primary_id(monitors)
    for _, m in ipairs(monitors) do
        if not m.is_mirror then
            local ls = {}
            local ok, layers = pcall(hl.get_layers, { monitor = m })
            if ok and type(layers) == "table" then
                for _, l in ipairs(layers) do
                    ls[#ls + 1] = { namespace = l.namespace, x = l.x, y = l.y,
                                    w = l.w, h = l.h, mapped = l.mapped }
                end
            end
            out[#out + 1] = zg_lib.usable_area({ id = m.id, focused = m.focused,
                primary = (m.id == primary),
                x = m.x, y = m.y, width = m.width, height = m.height,
                scale = m.scale, transform = m.transform }, ls)    -- nil: skipped
        end
    end
    return out
end

local zg_guard
if zg_lib then
    zg_guard = zg_lib.new({
        windows = function()
            local out = {}
            for _, w in ipairs(hl.get_windows()) do out[#out + 1] = zeta_snapshot(w) end
            return out
        end,
        areas = zeta_areas,
        active = function()
            local w = hl.get_active_window()
            return w and w.address or nil
        end,
        cursor = function()
            local ok, c = pcall(hl.get_cursor_pos)
            return ok and c or nil
        end,
        resize = function(s, W, H)
            hl.dispatch(hl.dsp.window.resize({ x = W, y = H, window = s.ref }))
            local size = s.ref.size
            return size.x, size.y
        end,
        move = function(s, X, Y)
            hl.dispatch(hl.dsp.window.move({ x = X, y = Y, window = s.ref }))
            local at = s.ref.at
            return at.x, at.y
        end,
        unfullscreen = function(s)
            hl.dispatch(hl.dsp.window.fullscreen({ mode = "fullscreen", action = "unset", window = s.ref }))
        end,
        later = function(ms, fn)
            hl.timer(fn, { timeout = ms, type = "oneshot" })
        end,
    }, ZG_BAR)
    -- an unexpected error must not repeat every 1.5 seconds: shown once
    local reported = false
    for _, name in ipairs({ "check_all", "check_one", "recover", "reset" }) do
        local fn = zg_guard[name]
        zg_guard[name] = function(...)
            local ok, res = pcall(fn, ...)
            if not ok and not reported then
                reported = true
                hl.notification.create({ text = "window_guard: " .. tostring(res), timeout = 8000 })
            end
            return ok and res or false
        end
    end
end

-- Usable area of one monitor (used below to enlarge small main windows).
local function zeta_area(m)
    if not zg_lib then
        local sc = (m.scale and m.scale > 0) and m.scale or 1
        return { x0 = m.x, y0 = m.y, x1 = m.x + m.width / sc, y1 = m.y + m.height / sc }
    end
    for _, a in ipairs(zeta_areas()) do
        if a.id == m.id then return a end
    end
    return zeta_areas()[1]
end

-- Manual recovery (Super + Shift + W, "zeta-windows recover", the Windows
-- list, Settings › Displays): full screen windows leave full screen, then
-- every window goes back inside its screen, even those left alone.
function zeta_recover()
    if zg_guard then zg_guard.recover() end
end
-- checked by zeta-selftest (hyprctl eval)
zeta_window_guard_ready = zg_guard ~= nil
if not zg_guard then
    hl.notification.create({ text = "window_guard: " .. zg_error, timeout = 8000 })
end

if zg_guard then
    -- periodic gentle pass: title bar and buttons reachable
    hl.timer(function() zg_guard.check_all("gentle") end, { timeout = 1500, type = "repeat" })
    -- display added, removed, disabled, new resolution or scale: everything
    -- back inside (twice: Hyprland moves the workspaces of a removed
    -- monitor a moment later)
    for _, ev in ipairs({ "monitor.added", "monitor.removed", "monitor.layout_changed" }) do
        hl.on(ev, function()
            for _, t in ipairs({ 600, 2000 }) do
                hl.timer(function() zg_guard.reset(); zg_guard.check_all("strict") end,
                         { timeout = t, type = "oneshot" })
            end
        end)
    end
    -- a window coming back from a hidden workspace (restored after being
    -- minimized, possibly on a display that is gone) or moved to another
    -- workspace: reachable at once
    hl.on("window.move_to_workspace", function(w, ws)
        if not w or (ws and ws.special) then return end
        local addr = w.address
        hl.timer(function() zg_guard.check_one(addr, "now") end, { timeout = 200, type = "oneshot" })
    end)
    hl.on("workspace.move_to_monitor", function()
        hl.timer(function() zg_guard.check_all("now") end, { timeout = 300, type = "oneshot" })
    end)
end

-------------------
---- SNAP LAYOUTS ----
-------------------

-- Halves, thirds, quarters, centered, maximize and restore, like the snap
-- layouts of Windows 11 and the window tiling of macOS (Super + Shift +
-- arrows, Super + Z for the layouts popup, "zeta-snap NAME" from a
-- terminal). The decisions live in /usr/lib/zeta/hypr/window_snap.lua
-- (plain Lua, unit-tested outside Hyprland). Zones lie inside the same
-- usable area the window guard keeps every window in: a snapped window is
-- never under the bar or off screen, and the guard checks the result.
local ZS_LIB_FILE = "/usr/lib/zeta/hypr/window_snap.lua"
local zs_lib
do
    local f = io.open(ZS_LIB_FILE, "r")
    if f then
        f:close()
        local ok, lib = pcall(dofile, ZS_LIB_FILE)
        if ok and type(lib) == "table" then zs_lib = lib end
    end
end

-- "address:0x55AB..", "0x55ab.." and "55ab.." are the same window
local function zeta_norm_address(a)
    a = tostring(a or ""):lower():gsub("^address:", "")
    return (a:gsub("^0x", ""))
end

local zs_snapper
if zs_lib then
    zs_snapper = zs_lib.new({
        window = function(addr)
            local found
            if addr == nil or addr == "" then
                found = hl.get_active_window()
            else
                local want = zeta_norm_address(addr)
                for _, c in ipairs(hl.get_windows()) do
                    if zeta_norm_address(c.address) == want then found = c; break end
                end
            end
            return found and zeta_snapshot(found) or nil
        end,
        area = function(s, monitor)
            if zg_lib then
                local areas = zeta_areas()
                if #areas == 0 then return nil end
                for _, a in ipairs(areas) do
                    if a.id == monitor then return a end
                end
                return zg_lib.area_for(s, areas, ZG_BAR)
            end
            local m = s.ref.monitor
            return m and zeta_area(m) or nil
        end,
        resize = function(s, W, H)
            hl.dispatch(hl.dsp.window.resize({ x = W, y = H, window = s.ref }))
            local size = s.ref.size
            return size.x, size.y
        end,
        move = function(s, X, Y)
            hl.dispatch(hl.dsp.window.move({ x = X, y = Y, window = s.ref }))
            local at = s.ref.at
            return at.x, at.y
        end,
        fullscreen = function(s, mode, action)
            hl.dispatch(hl.dsp.window.fullscreen({ mode = mode, action = action, window = s.ref }))
        end,
        float = function(s, on)
            hl.dispatch(hl.dsp.window.float({ action = on and "enable" or "disable", window = s.ref }))
        end,
        move_dir = function(s, dir)
            -- the layout move acts on the focused window
            local a = hl.get_active_window()
            if not a or a.address ~= s.address then
                hl.dispatch(hl.dsp.focus({ window = s.ref }))
            end
            hl.dispatch(hl.dsp.window.move({ direction = dir }))
        end,
        later = function(ms, fn)
            hl.timer(fn, { timeout = ms, type = "oneshot" })
        end,
        guard = zg_guard and function(addr) zg_guard.check_one(addr, "strict") end or nil,
    }, ZG_BAR)
end

-- zeta_snap("left"), zeta_snap("top-right", "0x55ab..."): see window_snap.lua
-- for the names (and opts). Used by the shortcuts below, by snap while
-- dragging and by zeta-snap (hyprctl eval).
local zs_reported = false
function zeta_snap(name, addr, opts)
    if not zs_snapper then return false end
    local ok, res = pcall(zs_snapper.snap, name, addr, opts)
    if not ok then
        if not zs_reported then
            zs_reported = true
            hl.notification.create({ text = "window_snap: " .. tostring(res), timeout = 8000 })
        end
        return false
    end
    return res
end
-- checked by zeta-selftest (hyprctl eval)
zeta_snap_ready = zs_snapper ~= nil

-- Snap while dragging: Super + drag a window against an edge of the
-- screen (window_snap.lua, dragger). Hyprland gives Lua no pointer events:
-- while the button is held the pointer is looked at every 50 ms, by a
-- timer that is off the rest of the time; "zeta-snap preview" draws the
-- place, started at the first edge a drag reaches, gone when it ends.
-- Settings › Windows & Multitasking turns it off (zeta_windows.lua,
-- snap_drag = false; live: zeta_snap_drag through hyprctl eval).
do
    zeta_snap_drag = (zeta_user.zeta_windows or {}).snap_drag ~= false
    local zd, zd_timer
    local zd_reported = false
    local function zd_call(fn)
        local ok, err = pcall(fn)
        if ok then return end
        pcall(zd.cancel)
        zd_timer:set_enabled(false)
        if not zd_reported then
            zd_reported = true
            hl.notification.create({ text = "window_snap: " .. tostring(err), timeout = 8000 })
        end
    end
    if zs_lib and zs_lib.dragger and zs_snapper and zg_lib and zeta_areas and zeta_snapshot then
        local rt = os.getenv("XDG_RUNTIME_DIR")
        local preview_file = rt and (rt .. "/zeta-snap-preview")
        local preview_started = false
        local function preview_write(line)
            local f = preview_file and io.open(preview_file, "w")
            if f then
                f:write(line, "\n")
                f:close()
            end
        end
        zd_timer = hl.timer(function() zd_call(zd.tick) end, { timeout = zs_lib.DRAG_TICK, type = "repeat" })
        zd_timer:set_enabled(false)
        zd = zs_lib.dragger({
            cursor = function()
                local ok, c = pcall(hl.get_cursor_pos)
                return ok and c or nil
            end,
            monitors = function()
                local out = {}
                for _, m in ipairs(hl.get_monitors()) do
                    if not m.is_mirror then
                        local mw, mh = zg_lib.logical_size(m)
                        out[#out + 1] = { id = m.id, name = m.name, x0 = m.x, y0 = m.y, x1 = m.x + mw, y1 = m.y + mh }
                    end
                end
                return out
            end,
            areas = zeta_areas,
            windows = function()
                local out = {}
                for _, w in ipairs(hl.get_windows()) do out[#out + 1] = zeta_snapshot(w) end
                return out
            end,
            preview = function(r, m)
                if not r then
                    preview_write("hide")
                    return
                end
                preview_write(string.format("show %s %d %d %d %d", m.name, math.floor(r.x - m.x0 + 0.5),
                    math.floor(r.y - m.y0 + 0.5), math.floor(r.w + 0.5), math.floor(r.h + 0.5)))
                if not preview_started then
                    preview_started = true
                    hl.exec_cmd("zeta-snap preview")
                end
            end,
            ticking = function(on)
                zd_timer:set_enabled(on)
                if not on and preview_started then
                    preview_started = false
                    preview_write("end")
                end
            end,
            -- the snapper itself, with opts (where the drag started, the
            -- zone's screen): the zeta_snap of a 5.1 hyprland.lua, kept
            -- when its owner changed the file, drops them (restore then
            -- went to where the window was dropped)
            snap = function(name, addr, opts)
                local ok, res = pcall(zs_snapper.snap, name, addr, opts)
                if ok then return res end
                if not zs_reported then
                    zs_reported = true
                    hl.notification.create({ text = "window_snap: " .. tostring(res), timeout = 8000 })
                end
                return false
            end,
        }, ZG_BAR)
    end
    -- the left button: down with Super starts watching, up snaps (with any
    -- modifier: Super may be let go first); neither takes the click from
    -- Hyprland's own window drag (Super + left button)
    function zeta_drag_begin()
        if zd and zeta_snap_drag then zd_call(zd.begin) end
    end
    function zeta_drag_end()
        if zd and zd.active() then zd_call(zd.finish) end
    end
    hl.bind("SUPER + mouse:272", function() zeta_drag_begin() end,
            { non_consuming = true, description = "zeta-drag:begin" })
    hl.bind("mouse:272", function() zeta_drag_end() end,
            { release = true, non_consuming = true, ignore_mods = true, description = "zeta-drag:end" })
end

-------------------
---- WINDOW MEMORY ----
-------------------

-- A program's main window opens again with the size and place it had when
-- it was last closed (usr/lib/zeta/hypr/window_memory.lua). Settings ›
-- Windows & Multitasking turns it off (zeta_windows.lua, memory = false;
-- live: zeta_window_memory = false through hyprctl eval) and can forget
-- every place (zeta_memory_forget()).
local WM_LIB_FILE = "/usr/lib/zeta/hypr/window_memory.lua"
local wm_lib, wm_store
do
    local f = io.open(WM_LIB_FILE, "r")
    if f then
        f:close()
        local ok, lib = pcall(dofile, WM_LIB_FILE)
        if ok and type(lib) == "table" then wm_lib = lib end
    end
end
zeta_window_memory = (zeta_user.zeta_windows or {}).memory ~= false
if wm_lib then
    local dir = (os.getenv("XDG_STATE_HOME") or (os.getenv("HOME") .. "/.local/state")) .. "/zeta"
    hl.exec_cmd("mkdir -p '" .. dir .. "'")
    wm_store = wm_lib.store(dir .. "/window-places")
end

local function zeta_memory_area(m)
    local a = m and zeta_area(m)
    if not a then return nil end
    return { x0 = a.x0, y0 = a.y0, x1 = a.x1, y1 = a.y1, name = m.name or "" }
end

-- remembers a main window (on close and every half minute: at logout the
-- windows are not closed one by one)
local function zeta_memory_record(w)
    if not (wm_store and zeta_window_memory and w and w.mapped) then return end
    local class = w.class or ""
    for _, p in ipairs(ZETA_DO_NOT_ENLARGE) do
        if class:find(p) then return end
    end
    if not zeta_is_main_window(w) then return end
    local c, place = wm_lib.record(zeta_snapshot(w), zeta_memory_area(w.monitor))
    if c then wm_store.put(c, place) end
end

function zeta_memory_place(w, m, _a)
    if not (wm_store and zeta_window_memory) then return false end
    if not zeta_is_main_window(w) then return false end
    local saved = wm_store.get(w.class)
    if not saved then return false end
    local q = wm_lib.place(zeta_snapshot(w), saved, zeta_memory_area(m), ZG_BAR)
    if q then
        hl.dispatch(hl.dsp.window.resize({ x = q.w, y = q.h, window = w }))
        hl.dispatch(hl.dsp.window.move({ x = q.x, y = q.y, window = w }))
    end
    return true
end

function zeta_memory_forget()
    if wm_store then wm_store.forget_all(); wm_store.save() end
end

if wm_store then
    hl.on("window.close", function(w)
        pcall(zeta_memory_record, w)
        hl.timer(function() pcall(wm_store.save) end, { timeout = 1500, type = "oneshot" })
    end)
    hl.timer(function()
        if not zeta_window_memory then return end
        for _, w in ipairs(hl.get_windows()) do pcall(zeta_memory_record, w) end
        pcall(wm_store.save)
    end, { timeout = 30000, type = "repeat" })
end
-- checked by zeta-selftest (hyprctl eval)
zeta_window_memory_ready = wm_store ~= nil

-- The largest size a window opens at: 92% x 84% of its screen (logical
-- size, like the "monitor_w"/"monitor_h" of the window rules). Only when it
-- opens: the user can enlarge it afterwards. Centered in the usable area, the
-- title bar below the top edge. True when the window was resized.
local ZETA_OPEN_W, ZETA_OPEN_H = 0.92, 0.84
local function zeta_open_size(w, m, a)
    local sc = (m.scale and m.scale > 0) and m.scale or 1
    local mw, mh = m.width / sc, m.height / sc
    if (m.transform or 0) % 2 == 1 then mw, mh = mh, mw end
    local cw, ch = math.floor(mw * ZETA_OPEN_W), math.floor(mh * ZETA_OPEN_H)
    local W, H = w.size.x, w.size.y
    -- a pixel or two over (rounding of the size rules): not worth a resize
    if W <= cw + 2 and H <= ch + 2 then return false end
    local nw, nh = math.min(W, cw), math.min(H, ch)
    local top = a.y0 + ZG_BAR
    local nx = math.floor(a.x0 + math.max(0, (a.x1 - a.x0 - nw) / 2))
    local ny = math.floor(top + math.max(0, (a.y1 - top - nh) / 2))
    hl.dispatch(hl.dsp.window.resize({ x = nw, y = nh, window = w }))
    hl.dispatch(hl.dsp.window.move({ x = nx, y = ny, window = w }))
    return true
end

-- Windows that opened maximized: Hyprland has no earlier size for them, so
-- when the user restores one it would take the program's own default size;
-- it takes the remembered size and place instead (window.fullscreen below).
zeta_born_max = {}
hl.on("window.fullscreen", function(w)
    if not (w and zeta_born_max[w.address]) or w.fullscreen ~= 0 then return end
    zeta_born_max[w.address] = nil
    local addr = w.address
    hl.timer(function()
        for _, x in ipairs(hl.get_windows()) do
            if x.address == addr and x.fullscreen == 0 and x.monitor then
                local xa = zeta_area(x.monitor)
                if xa then pcall(zeta_memory_place, x, x.monitor, xa) end
            end
        end
    end, { timeout = 80, type = "oneshot" })
end)
hl.on("window.close", function(w)
    if w then zeta_born_max[w.address] = nil end
end)

hl.on("window.open", function(w)
    -- Blender on Wayland draws a smaller interface at fractional scales: a
    -- Blender just started on Wayland (downloaded from blender.org and run
    -- directly, for example) is reopened through X11, like ZETA's launchers
    -- do (/usr/libexec/zeta-blender-x11 explains the details)
    if not w.xwayland and (w.class == "blender" or w.class == "Blender"
                           or w.class == "org.blender.Blender") then
        local pid = tonumber(w.pid)
        local first = true                 -- the program's first window
        for _, a in ipairs(hl.get_windows()) do
            if a.address ~= w.address and tonumber(a.pid) == pid then first = false end
        end
        if pid and pid > 1 and first then
            hl.exec_cmd("/usr/libexec/zeta-blender-x11 " .. math.floor(pid))
            return
        end
    end
    -- an X11 program often moves itself right after opening
    local addr = w.address
    if zg_guard then
        for _, t in ipairs({ 300, 1200 }) do
            hl.timer(function() zg_guard.check_one(addr, "strict") end, { timeout = t, type = "oneshot" })
        end
    end

    -- Opened maximized because the program asked for it, while it was a
    -- normal window when it last closed (Files, Text Editor: Hyprland tells
    -- every window it is maximized, they save it and ask again): back to
    -- the remembered size and place (window_memory.lua, reopen_normal)
    if w.fullscreen == 1 and wm_lib and wm_store and zeta_window_memory and wm_lib.reopen_normal
            and zeta_is_main_window(w) and wm_lib.reopen_normal(zeta_snapshot(w), wm_store.get(w.class)) then
        hl.dispatch(hl.dsp.window.fullscreen({ mode = "maximized", action = "unset", window = w }))
        hl.timer(function()
            for _, x in ipairs(hl.get_windows()) do
                if x.address == addr and x.fullscreen == 0 and x.monitor then
                    local xa = zeta_area(x.monitor)
                    if xa then pcall(zeta_memory_place, x, x.monitor, xa) end
                end
            end
        end, { timeout = 80, type = "oneshot" })
        return
    end
    if w.fullscreen == 1 then zeta_born_max[addr] = true end

    if not w.floating or w.fullscreen ~= 0 then return end
    local m = w.monitor
    if not m then return end
    local a = zeta_area(m)
    if not a then return end
    local class = w.class or ""
    local enlarge = class ~= ""
    if enlarge then
        for _, p in ipairs(ZETA_DO_NOT_ENLARGE) do
            if class:find(p) then enlarge = false; break end
        end
    end
    -- the size and place this program had when it was last closed
    if enlarge and zeta_memory_place(w, m, a) then return end
    -- too large to open with the bar in view: 92% x 84% of the screen (every
    -- window, dialogs included; X11 menus and tooltips place themselves)
    if not (w.xwayland and (w.title or "") == "") and zeta_open_size(w, m, a) then return end
    if not enlarge then return end
    local mw, mh = a.x1 - a.x0, a.y1 - a.y0
    local W, H = w.size.x, w.size.y
    if W * H >= mw * mh * 0.42 then return end           -- already large
    if W < 560 or H < 380 then return end                -- dialog size
    if not zeta_is_main_window(w) then return end
    local nw, nh = math.floor(mw * 0.72), math.floor(mh * 0.76)
    -- same center as before (the "center" rule had already centered it),
    -- inside the usable area, with the title bar below the edge
    local nx = math.max(a.x0, math.min(w.at.x - (nw - W) // 2, a.x1 - nw))
    local ny = math.max(a.y0 + ZG_BAR, math.min(w.at.y - (nh - H) // 2, a.y1 - nh))
    hl.dispatch(hl.dsp.window.resize({ x = nw, y = nh, window = w }))
    hl.dispatch(hl.dsp.window.move({ x = nx, y = ny, window = w }))
end)

hl.window_rule({
    name  = "fix-xwayland-drags",
    match = { class = "^$", title = "^$", xwayland = true, float = true, fullscreen = false, pin = false },
    no_focus = true,
})

-------------------
---- SHORTCUTS ----
-------------------

local mod = "SUPER"

hl.bind(mod .. " + SUPER_L",     hl.dsp.exec_cmd("zeta-panel launcher"), { release = true })
hl.bind(mod .. " + SPACE",       hl.dsp.exec_cmd("zeta-panel launcher"))
hl.bind(mod .. " + S",           hl.dsp.exec_cmd("zeta-panel search"))
-- the apps chosen in Settings › Default Apps
hl.bind(mod .. " + RETURN",      hl.dsp.exec_cmd("zeta-default-app terminal"))
hl.bind(mod .. " + E",           hl.dsp.exec_cmd("zeta-default-app file"))
hl.bind(mod .. " + B",           hl.dsp.exec_cmd("zeta-default-app browser"))
hl.bind(mod .. " + I",           hl.dsp.exec_cmd("zeta-settings"))
hl.bind(mod .. " + T",           hl.dsp.exec_cmd("zeta-appearance toggle-theme"))
-- talk with ZETA: starts a voice conversation; again: she stops and listens, or it ends
hl.bind(mod .. " + J",           hl.dsp.exec_cmd("zeta-core --talk"))
-- the Copilot key sends Super + Shift + F23, and the keymap names F23
-- XF86TouchpadOff (binds match the key without its modifiers); the
-- assistant key and the first launch key of some keyboards: they talk too
hl.bind("SUPER + SHIFT + XF86TouchpadOff", hl.dsp.exec_cmd("zeta-core --talk"))
hl.bind("XF86Assistant",        hl.dsp.exec_cmd("zeta-core --talk"))
hl.bind("XF86Launch1",          hl.dsp.exec_cmd("zeta-core --talk"))
-- ZETA mode: ZETA's window full screen, with the pyramid; again: back to the window
hl.bind(mod .. " + SHIFT + J",   hl.dsp.exec_cmd("zeta-core --mode"))
-- dictation: what you say is typed into the window in front; again (or 2 s of silence): it ends
hl.bind(mod .. " + D",           hl.dsp.exec_cmd("/usr/libexec/zeta-dictate"))
-- read the selected text aloud; again: it stops. Escape stops it too, only
-- while she reads: zeta-read-aloud enables this binding and disables it at the end
hl.bind(mod .. " + R",           hl.dsp.exec_cmd("/usr/libexec/zeta-read-aloud"))
zeta_reading_escape = hl.bind("ESCAPE", hl.dsp.exec_cmd("/usr/libexec/zeta-read-aloud --stop"))
if zeta_reading_escape then zeta_reading_escape:set_enabled(false) end
-- live captions of what the computer plays, in a bar at the bottom; again: off
hl.bind(mod .. " + C",           hl.dsp.exec_cmd("/usr/libexec/zeta-captions"))
-- The ways out of any window state work from the keyboard too, also when a
-- window covers the bar or has no title bar: close, minimize, maximize,
-- full screen, Windows list, bring back (Super + Shift + W), force quit.
-- The "zeta-exit:" descriptions are checked by zeta-selftest and the same
-- list is shown in the Windows list (zeta-windows).
hl.bind(mod .. " + Q",           hl.dsp.window.close(), { description = "zeta-exit:close" })
hl.bind(mod .. " + F",           hl.dsp.window.fullscreen(), { description = "zeta-exit:fullscreen" })
-- Clipboard history and emoji, as on Windows 11 (Win+V, Win+.); Super+Ctrl+
-- Space for emoji as on macOS. Floating/tiled moved to Super+Shift+V.
hl.bind(mod .. " + V",           hl.dsp.exec_cmd("zeta-panel clipboard"))
hl.bind(mod .. " + period",      hl.dsp.exec_cmd("zeta-panel emoji"))
hl.bind(mod .. " + CTRL + SPACE", hl.dsp.exec_cmd("zeta-panel emoji"))
hl.bind(mod .. " + SHIFT + V",   hl.dsp.window.float({ action = "toggle" }))
-- Screenshots and screen recordings (zeta-screenshot), like Windows' Snipping
-- Tool and macOS Cmd+Shift+5: saved to Pictures/Screenshots AND copied, with a
-- notification (click: Edit, Copy Text, Open Folder, Delete). Esc cancels.
hl.bind("Print",                 hl.dsp.exec_cmd("zeta-screenshot panel"))
hl.bind("SHIFT + Print",         hl.dsp.exec_cmd("zeta-screenshot screen"))
hl.bind("ALT + Print",           hl.dsp.exec_cmd("zeta-screenshot window --active"))
hl.bind(mod .. " + SHIFT + S",   hl.dsp.exec_cmd("zeta-screenshot region"))
-- start a recording (click a screen or drag an area), the same keys stop it
hl.bind(mod .. " + SHIFT + R",   hl.dsp.exec_cmd("zeta-screenshot record"))
-- Text from an area of the screen (OCR, done locally), like Windows' Text
-- Extractor: select an area, the text ends up in the clipboard.
hl.bind(mod .. " + SHIFT + T",   hl.dsp.exec_cmd("zeta-text-capture"))
-- ZETA looks at an area: select it, then Explain, Translate or Copy text
hl.bind(mod .. " + SHIFT + SPACE", hl.dsp.exec_cmd("zeta-text-capture --zeta"))
hl.bind(mod .. " + SHIFT + E",   hl.dsp.exec_cmd("zeta-panel power"))
hl.bind(mod .. " + ESCAPE",      hl.dsp.exec_cmd("zeta-panel power"))
hl.bind(mod .. " + L",           hl.dsp.exec_cmd("hyprlock"))
hl.bind(mod .. " + A",           hl.dsp.exec_cmd("zeta-panel control"))
hl.bind(mod .. " + W",           hl.dsp.exec_cmd("zeta-windows"), { description = "zeta-exit:windows" })
-- every window back inside the screen, with its buttons within reach
hl.bind(mod .. " + SHIFT + W",   function() zeta_recover() end, { description = "zeta-exit:recover" })
-- Force quit, like Cmd+Alt+Esc on macOS and Ctrl+Shift+Esc on Windows:
-- it is needed when a program stops responding, so it goes through neither
-- the frozen program nor its menu.
-- Ctrl+Alt+Esc: crosshair, click the frozen window (background = full list).
-- Ctrl+Shift+Esc: emergency, closes the active window immediately, with no
-- interface: it works even when a panel struggles to open.
-- NOT Ctrl+Alt+Shift+Esc: with systemd 257 that is logind's "Secure
-- Attention Key", which opens a new login screen (tested: you end up at the
-- login with the session still open behind it).
hl.bind("CTRL + ALT + ESCAPE", hl.dsp.exec_cmd("zeta-windows pick"), { description = "zeta-exit:force-pick" })
hl.bind("CTRL + SHIFT + ESCAPE", hl.dsp.exec_cmd("zeta-windows active"), { description = "zeta-exit:force-active" })
-- Ctrl+Alt+Del: emergency panel (task manager, frozen program, terminal,
-- desktop restore, lock, log out, restart, shut down). Hyprland handles it:
-- a frozen app cannot block it. NOT while the screen is locked: the panel
-- can open a terminal, and the lock must be respected.
hl.bind("CTRL + ALT + Delete", hl.dsp.exec_cmd("zeta-emergency"), { description = "zeta-exit:emergency" })
hl.bind(mod .. " + H",           hl.dsp.exec_cmd("zeta-windows minimize"), { description = "zeta-exit:minimize" })

-- App switcher, like Cmd+Tab on macOS but with Ctrl (works on any keyboard).
-- Ctrl+Tab opens the switcher and enters the "zeta-switcher" submap: there
-- Tab and Shift+Tab cycle, releasing Ctrl brings the chosen app to the
-- front, Esc cancels, Ctrl+Q closes the chosen app. Outside the submap no
-- other key changes. To switch tabs inside apps (Firefox, terminal, editor)
-- Ctrl+PgDn / Ctrl+PgUp still work.
hl.bind("CTRL + TAB", function()
    hl.dispatch(hl.dsp.exec_cmd("zeta-switcher open"))
    hl.dispatch(hl.dsp.submap("zeta-switcher"))
end)
hl.bind("CTRL + SHIFT + TAB", function()
    hl.dispatch(hl.dsp.exec_cmd("zeta-switcher open_back"))
    hl.dispatch(hl.dsp.submap("zeta-switcher"))
end)
hl.define_submap("zeta-switcher", function()
    hl.bind("CTRL + TAB",         hl.dsp.exec_cmd("zeta-switcher next"),     { repeating = true })
    hl.bind("CTRL + SHIFT + TAB", hl.dsp.exec_cmd("zeta-switcher back"),     { repeating = true })
    hl.bind("CTRL + Q",           hl.dsp.exec_cmd("zeta-switcher close"))
    for _, key in ipairs({ "ESCAPE", "CTRL + ESCAPE", "CTRL + SHIFT + ESCAPE" }) do
        hl.bind(key, function()
            hl.dispatch(hl.dsp.exec_cmd("zeta-switcher cancel"))
            hl.dispatch(hl.dsp.submap("reset"))
        end)
    end
    -- releasing Ctrl (left or right): switch to the chosen app
    for _, key in ipairs({ "Control_L", "Control_R" }) do
        hl.bind(key, function()
            hl.dispatch(hl.dsp.exec_cmd("zeta-switcher activate"))
            hl.dispatch(hl.dsp.submap("reset"))
        end, { release = true, ignore_mods = true, transparent = true })
    end
end)
hl.bind(mod .. " + M",           hl.dsp.window.fullscreen({ mode = "maximized" }), { description = "zeta-exit:maximize" })

-- Accessibility (Settings › Accessibility): zoom around the pointer with
-- Super + plus / minus (Super + 0 back to normal), screen reader on or off
-- with Super + Alt + S. "equal" is the + key of US keyboards, "plus" the
-- one of Italian and other layouts.
function zeta_zoom(step)
    if step == 0 then
        zeta_zoom_level = 1
    else
        -- the value in force (Settings may have changed it), else the last one set here
        local ok_z, now = pcall(hl.get_config, "cursor.zoom_factor")
        now = (ok_z and tonumber(now)) or zeta_zoom_level or 1
        zeta_zoom_level = math.max(1, math.min(10, now + step))
    end
    hl.config({ cursor = { zoom_factor = zeta_zoom_level } })
end
for _, key in ipairs({ "equal", "plus", "KP_Add" }) do
    hl.bind(mod .. " + " .. key, function() zeta_zoom(0.5) end, { repeating = true, description = "zeta-zoom:in" })
end
for _, key in ipairs({ "minus", "KP_Subtract" }) do
    hl.bind(mod .. " + " .. key, function() zeta_zoom(-0.5) end, { repeating = true, description = "zeta-zoom:out" })
end
hl.bind(mod .. " + 0", function() zeta_zoom(0) end, { description = "zeta-zoom:reset" })
hl.bind(mod .. " + ALT + S", hl.dsp.exec_cmd("zeta-screen-reader toggle"))

hl.bind(mod .. " + left",  hl.dsp.focus({ direction = "left" }))
hl.bind(mod .. " + right", hl.dsp.focus({ direction = "right" }))
hl.bind(mod .. " + up",    hl.dsp.focus({ direction = "up" }))
hl.bind(mod .. " + down",  hl.dsp.focus({ direction = "down" }))

-- Snap layouts (see SNAP LAYOUTS above): left and right half, maximize,
-- restore; Super + Z opens the popup with every layout (halves, thirds,
-- quarters, centered). The "zeta-snap:" descriptions are checked by zeta-selftest.
hl.bind(mod .. " + SHIFT + left",  function() zeta_snap("left") end,     { description = "zeta-snap:left" })
hl.bind(mod .. " + SHIFT + right", function() zeta_snap("right") end,    { description = "zeta-snap:right" })
hl.bind(mod .. " + SHIFT + up",    function() zeta_snap("maximize") end, { description = "zeta-snap:maximize" })
hl.bind(mod .. " + SHIFT + down",  function() zeta_snap("restore") end,  { description = "zeta-snap:restore" })
hl.bind(mod .. " + Z",             hl.dsp.exec_cmd("zeta-snap menu"),    { description = "zeta-snap:menu" })

for i = 1, 3 do
    hl.bind(mod .. " + " .. i,         hl.dsp.focus({ workspace = i }))
    hl.bind(mod .. " + SHIFT + " .. i, hl.dsp.window.move({ workspace = i }))
end

hl.bind(mod .. " + mouse:272", hl.dsp.window.drag(),   { mouse = true, description = "zeta-exit:drag" })
hl.bind(mod .. " + mouse:273", hl.dsp.window.resize(), { mouse = true, description = "zeta-exit:resize" })

hl.bind("XF86AudioRaiseVolume",  hl.dsp.exec_cmd("zeta-volume up"), { locked = true, repeating = true })
hl.bind("XF86AudioLowerVolume",  hl.dsp.exec_cmd("zeta-volume down"),     { locked = true, repeating = true })
hl.bind("XF86AudioMute",         hl.dsp.exec_cmd("zeta-volume mute"),     { locked = true })
hl.bind("XF86MonBrightnessUp",   hl.dsp.exec_cmd("brightnessctl set 5%+"),                          { locked = true, repeating = true })
hl.bind("XF86MonBrightnessDown", hl.dsp.exec_cmd("brightnessctl set 5%-"),                          { locked = true, repeating = true })

-- ZETA's shortcuts changed in Settings › Keyboard & Mouse: last, so they
-- replace the keys bound above (zeta_shortcuts.lua, written by Settings)
pcall(dofile, os.getenv("HOME") .. "/.config/hypr/zeta_shortcuts.lua")

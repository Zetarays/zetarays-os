-- SPDX-License-Identifier: GPL-3.0-or-later
-- ZETA RAYS: snap layouts, the part that decides.
--
-- Halves, thirds, quarters, centered, maximize and restore, like the snap
-- layouts of Windows 11 and the tiling of macOS Sequoia. hyprland.lua loads
-- this file and connects it to Hyprland through a small adapter (the same
-- pattern as window_guard.lua): everything here is plain Lua with no hl.*
-- call, so it is unit-tested outside Hyprland
-- (tools/tests/test-window-snap.lua).
--
-- Coordinates are Hyprland's logical layout coordinates. A window is a
-- snapshot { address, x, y, w, h, floating, fullscreen, special,
-- has_workspace, mapped }; an area is the usable part of a monitor (monitor
-- minus the ZETA RAYS bar) { x0, y0, x1, y1 }, the very same one the window
-- guard keeps every window inside. The title bar (hyprbars, "bar" pixels
-- high) is drawn ABOVE the window position: a zone holds title bar + window.
--
-- The same zones are reached by dragging a window against a screen edge
-- (M.dragger below).

local M = {}

M.GAP    = 8      -- space between a snapped window and the screen edge or its neighbour
M.SETTLE = 60     -- ms to wait after leaving maximized / floating a window
M.CHECK  = 150    -- ms after a snap: the window guard checks the result

-- zone name -> { left, top, width, height } as fractions of the usable area
M.ZONES = {
    ["left"]             = { 0,   0,   1/2, 1   },
    ["right"]            = { 1/2, 0,   1/2, 1   },
    ["top"]              = { 0,   0,   1,   1/2 },
    ["bottom"]           = { 0,   1/2, 1,   1/2 },
    ["top-left"]         = { 0,   0,   1/2, 1/2 },
    ["top-right"]        = { 1/2, 0,   1/2, 1/2 },
    ["bottom-left"]      = { 0,   1/2, 1/2, 1/2 },
    ["bottom-right"]     = { 1/2, 1/2, 1/2, 1/2 },
    ["left-third"]       = { 0,   0,   1/3, 1   },
    ["center-third"]     = { 1/3, 0,   1/3, 1   },
    ["right-third"]      = { 2/3, 0,   1/3, 1   },
    ["left-two-thirds"]  = { 0,   0,   2/3, 1   },
    ["right-two-thirds"] = { 1/3, 0,   2/3, 1   },
}

-- every name accepted by zeta_snap() and "zeta-snap NAME"
M.NAMES = { "center", "maximize", "restore" }
for name in pairs(M.ZONES) do M.NAMES[#M.NAMES + 1] = name end
table.sort(M.NAMES)

function M.valid(name)
    if M.ZONES[name] then return true end
    return name == "center" or name == "maximize" or name == "restore"
end

-- A tiled window (Super + V) is not given a free position by the keyboard
-- halves: in the dwindle layout it moves to the next place in that
-- direction, which is what the arrows mean in a tiled layout.
M.DIRECTIONS = { left = "l", right = "r", top = "u", bottom = "d" }

local function round(v)
    return math.floor(v + 0.5)
end

-- Rectangle of the window (position below its title bar, and size) that
-- fills the zone, with the gaps. Gaps are full at the screen edges and
-- half on the inner sides, so two neighbouring zones are GAP apart.
function M.zone_rect(name, a, bar)
    local z = M.ZONES[name]
    if not z or not a then return nil end
    bar = bar or 0
    local aw, ah = a.x1 - a.x0, a.y1 - a.y0
    local g, h = M.GAP, M.GAP / 2
    local function span(lo, hi, origin, len)
        local p0 = origin + lo * len + (lo < 0.001 and g or h)
        local p1 = origin + hi * len - (hi > 0.999 and g or h)
        return round(p0), round(p1)
    end
    local x0, x1 = span(z[1], z[1] + z[3], a.x0, aw)
    local y0, y1 = span(z[2], z[2] + z[4], a.y0, ah)
    return { x = x0, y = y0 + bar, w = x1 - x0, h = y1 - y0 - bar }
end

-- Centered: the window keeps its size (shrunk only when it does not fit),
-- as "Center" on macOS. A window that was tiled has no size of its own
-- yet: it gets a comfortable one.
function M.center_rect(w, a, bar, fresh)
    if not a then return nil end
    bar = bar or 0
    local aw, ah = a.x1 - a.x0, a.y1 - a.y0
    local W, H = w.w, w.h
    if fresh then W, H = round(aw * 0.6), round((ah - bar) * 0.7) end
    W = math.min(W, math.floor(aw - 2 * M.GAP))
    H = math.min(H, math.floor(ah - bar - 2 * M.GAP))
    return { x = a.x0 + round((aw - W) / 2), y = a.y0 + bar + round((ah - bar - H) / 2), w = W, h = H }
end

-- Full screen state: 0 none, 1 maximized, 2 full screen, 3 both.
local function fs_mode(fs)
    if (fs & 2) ~= 0 then return "fullscreen" end
    return "maximized"
end

local function same(w, r)
    return r ~= nil and math.abs(w.x - r.x) <= 2 and math.abs(w.y - r.y) <= 2
        and math.abs(w.w - r.w) <= 2 and math.abs(w.h - r.h) <= 2
end
M.same = same

-------------------------------------------------------------------------
-- The snapper: remembers where a window was before its first snap, so
-- "restore" (Super + Shift + Down) puts it back.
--
-- adapter = {
--   window(addr)            snapshot with .ref (nil addr: the active window), or nil
--   area(snap, monitor)     usable area of that monitor id (nil: the window's
--                           own monitor), or nil
--   resize(snap, W, H)      ask Hyprland for that size, return the new w, h
--   move(snap, X, Y)        ask Hyprland for that position, return the new x, y
--   fullscreen(snap, mode, action)   mode "maximized"/"fullscreen", action "set"/"unset"
--   float(snap, on)         make the window floating (true) or tiled (false)
--   move_dir(snap, dir)     move a tiled window in the layout ("l", "r", "u", "d")
--   later(ms, fn)           run fn after ms milliseconds
--   guard(addr)             window guard, strict check of that window (may be nil)
--   allow_size(snap, W, H)  lift the window's maximum size to W x H (may be nil;
--                           only configurations older than 4.0 had a maximum size)
-- }
-------------------------------------------------------------------------

function M.new(adapter, bar)
    local s = {
        ad = adapter, bar = bar or 0,
        saved = {},    -- address -> geometry before the first snap ({ tiled = true } if it was tiled)
        placed = {},   -- address -> geometry the last snap gave it
    }

    local function geometry(w)
        return { x = w.x, y = w.y, w = w.w, h = w.h }
    end

    -- still exactly where the last snap put it (not moved by hand since)
    function s.is_snapped(w)
        return same(w, s.placed[w.address])
    end

    local function prune()
        for addr in pairs(s.saved) do
            if not s.ad.window(addr) then s.saved[addr], s.placed[addr] = nil, nil end
        end
    end

    -- Hyprland computes moves and resizes from the window's current size,
    -- which an X11 program may have changed by itself: repeat until the
    -- result is the one asked for (same as the window guard).
    local function place(w, r)
        if r.w ~= w.w or r.h ~= w.h then
            -- an older hyprland.lua (before 4.0) limited every window to
            -- 92% x 84% of the screen with max_size: that limit must not cut
            -- a half or a third short. Current configurations pass no
            -- allow_size: windows have no maximum size there.
            if s.ad.allow_size then s.ad.allow_size(w, r.w, r.h) end
            for _ = 1, 3 do
                local rw, rh = s.ad.resize(w, r.w, r.h)
                if rw == r.w and rh == r.h then break end
            end
        end
        for _ = 1, 3 do
            local rx, ry = s.ad.move(w, r.x, r.y)
            if rx == r.x and ry == r.y then break end
        end
    end

    -- after a snap: a program that refused the size (its minimum is
    -- larger) is put back inside the screen by the guard; what it ends up
    -- with counts as "snapped", so restore still works
    local function settle(addr)
        s.ad.later(M.CHECK, function()
            if s.ad.guard then s.ad.guard(addr) end
            local w = s.ad.window(addr)
            if w and s.placed[addr] then s.placed[addr] = geometry(w) end
        end)
    end

    -- opts.from: the window's geometry before it was dragged here (the
    -- place restore goes back to); opts.monitor: the screen of the zone
    local function to_zone(w, name, was_tiled, opts)
        local a = s.ad.area(w, opts.monitor)
        if not a then return false end
        local r
        if name == "center" then
            r = M.center_rect(w, a, s.bar, was_tiled)
        else
            r = M.zone_rect(name, a, s.bar)
        end
        if not r then return false end
        local before = opts.from or w
        if was_tiled then
            s.saved[w.address] = { tiled = true }
        elseif not s.saved[w.address] or not same(before, s.placed[w.address]) then
            -- the first snap, or the window was moved by hand since the last
            -- one: this is the place restore goes back to
            s.saved[w.address] = geometry(before)
        end
        place(w, r)
        s.placed[w.address] = r
        settle(w.address)
        return true
    end

    -- name: a zone, "center", "maximize" or "restore"; addr: a window
    -- address (nil: the active window); opts: see to_zone (may be nil).
    -- Returns true when something was done.
    function s.snap(name, addr, opts)
        if not M.valid(name) then return false end
        opts = opts or {}
        local w = s.ad.window(addr)
        if not w or not w.mapped or not w.has_workspace or w.special then return false end
        local fs = math.floor(w.fullscreen or 0)
        prune()

        if name == "maximize" then
            if fs ~= 0 then return true end            -- already filling the screen
            s.ad.fullscreen(w, "maximized", "set")
            return true
        end

        if name == "restore" then
            if fs ~= 0 then
                s.ad.fullscreen(w, fs_mode(fs), "unset")
                return true
            end
            local old = s.saved[w.address]
            if not old then return false end
            local was_snapped = s.is_snapped(w)
            s.saved[w.address], s.placed[w.address] = nil, nil
            if old.tiled then
                -- it left the tiled layout for the snap: it goes back there
                if w.floating then s.ad.float(w, false) end
                return true
            end
            -- moved or resized by hand after the snap: that is where it stays
            if not w.floating or not was_snapped then return false end
            place(w, old)
            settle(w.address)
            return true
        end

        local address = w.address
        local function go()
            local cur = s.ad.window(address)
            if not cur then return end
            if not cur.floating then
                local dir = M.DIRECTIONS[name]
                if dir then
                    s.ad.move_dir(cur, dir)
                    return
                end
                -- a precise zone (thirds, quarters, centered) needs a free
                -- window: it leaves the tiled layout first
                s.ad.float(cur, true)
                s.ad.later(M.SETTLE, function()
                    local f = s.ad.window(address)
                    if f and f.floating then to_zone(f, name, true, opts) end
                end)
                return
            end
            to_zone(cur, name, false, opts)
        end
        if fs ~= 0 then
            -- maximized or full screen: back to a normal window first
            s.ad.fullscreen(w, fs_mode(fs), "unset")
            s.ad.later(M.SETTLE, go)
        else
            go()
        end
        return true
    end

    return s
end

-------------------------------------------------------------------------
-- Snap while dragging, as on Windows 11 and macOS: a window dragged
-- against the left or right edge of a screen fills that half, near a
-- corner of an edge a quarter, against the top edge the whole screen
-- (maximized). While the pointer is there a preview shows the place;
-- letting the button go snaps the window.
--
-- Hyprland 0.55 gives Lua no pointer or drag event (src/config/lua/
-- LuaEventHandler.cpp lists every event: windows, layers, monitors,
-- workspaces, config, submap, screenshare, start and shutdown) and no drag
-- state (the queries of LuaBindingsQuery.cpp: only get_cursor_pos). So
-- hyprland.lua calls begin() when the button that drags a window goes
-- down, tick() every DRAG_TICK ms only while that button is held, and
-- finish() when it goes up.
--
-- adapter = {
--   cursor()                pointer position { x, y }, or nil
--   monitors()              the screens { id, name, x0, y0, x1, y1 }, whole,
--                           in layout coordinates
--   areas()                 usable areas, the same as the snapper's
--   windows()               snapshots of every window (see M.new)
--   preview(rect, monitor)  show the place { x, y, w, h } (title bar
--                           included) on that screen; rect nil: hide it
--   ticking(on)             call tick() from now on (true); false: the drag
--                           is over, the preview goes away with it
--   snap(name, addr, opts)  the snapper's snap
-- }
-------------------------------------------------------------------------

M.DRAG_TICK   = 50     -- ms between two looks at the pointer while dragging
M.DRAG_EDGE   = 6      -- px from a screen edge that count as touching it
M.DRAG_CORNER = 0.25   -- part of a screen side, from each corner, that gives a quarter
M.DRAG_GRAB   = 10     -- px around a window that still grab it (borders)
M.DRAG_FIND   = 10     -- looks with the pointer moving and no window following: not a drag
M.DRAG_LIMIT  = 1200   -- looks (one minute): no drag is watched longer
M.DRAG_CLAMP  = 12     -- px from an edge of its screen where a dragged window is held back

local function contains(m, x, y)
    return x >= m.x0 and x < m.x1 and y >= m.y0 and y < m.y1
end

-- The zone for the pointer at c, and its screen; nil when the pointer is
-- not against an edge. An edge shared with another screen is not an edge:
-- the pointer crosses it to the other screen.
function M.drag_zone(c, monitors)
    local m
    for _, o in ipairs(monitors) do
        if contains(o, c.x, c.y) then m = o; break end
    end
    if not m then return nil end
    local function open(x, y)
        for _, o in ipairs(monitors) do
            if o ~= m and contains(o, x, y) then return false end
        end
        return true
    end
    local E = M.DRAG_EDGE
    local cw, ch = (m.x1 - m.x0) * M.DRAG_CORNER, (m.y1 - m.y0) * M.DRAG_CORNER
    local left  = c.x < m.x0 + E and open(m.x0 - 1, c.y)
    local right = c.x >= m.x1 - E and open(m.x1, c.y)
    if left or right then
        local side = left and "left" or "right"
        if c.y < m.y0 + ch then return "top-" .. side, m end
        if c.y >= m.y1 - ch then return "bottom-" .. side, m end
        return side, m
    end
    if c.y < m.y0 + E and open(c.x, m.y0 - 1) then
        if c.x < m.x0 + cw then return "top-left", m end
        if c.x >= m.x1 - cw then return "top-right", m end
        return "maximize", m
    end
    return nil
end

-- The place a zone gives, title bar included, as the preview draws it.
function M.preview_rect(name, a, bar)
    bar = bar or 0
    if name == "maximize" then
        local x0, y0 = round(a.x0 + M.GAP), round(a.y0 + M.GAP)
        return { x = x0, y = y0, w = round(a.x1 - M.GAP) - x0, h = round(a.y1 - M.GAP) - y0 }
    end
    local r = M.zone_rect(name, a, bar)
    if not r then return nil end
    return { x = r.x, y = r.y - bar, w = r.w, h = r.h + bar }
end

function M.dragger(adapter, bar)
    local d = { ad = adapter, bar = bar or 0 }
    local cur          -- the drag being watched; nil when there is none

    local function stop()
        if not cur then return end
        cur = nil
        d.ad.ticking(false)
    end
    d.cancel = stop

    function d.active()
        return cur ~= nil
    end

    -- a free window the pointer is on (title bar and borders included)
    local function grabbed(w, c)
        local g = M.DRAG_GRAB
        return w.mapped and w.floating and w.has_workspace and not w.special
            and math.floor(w.fullscreen or 0) == 0
            and c.x >= w.x - g and c.x <= w.x + w.w + g
            and c.y >= w.y - d.bar - g and c.y <= w.y + w.h + g
    end

    local function by_address()
        local t = {}
        for _, w in ipairs(d.ad.windows()) do t[w.address] = w end
        return t
    end

    -- The button went down: the windows under the pointer may be dragged.
    function d.begin()
        stop()
        local c = d.ad.cursor()
        if not c then return false end
        local under = {}
        for _, w in ipairs(d.ad.windows()) do
            if grabbed(w, c) then
                under[#under + 1] = { address = w.address, x = w.x, y = w.y, w = w.w, h = w.h,
                                      px = w.x, py = w.y }
            end
        end
        if #under == 0 then return false end
        cur = { start = c, last = c, under = under, looks = 0, misses = 0,
                monitors = d.ad.monitors(), areas = d.ad.areas() }
        d.ad.ticking(true)
        return true
    end

    -- Hyprland keeps a floating window inside its screen while it is
    -- dragged: once the window (title bar included) reaches an edge it
    -- stops there and the pointer goes on alone to the edge, which is the
    -- very move that snaps. A window against an edge may stay put.
    local function held_back(w)
        local E, top = M.DRAG_CLAMP, w.y - d.bar
        for _, list in ipairs({ cur.monitors, cur.areas }) do
            for _, m in ipairs(list) do
                local on = w.x < m.x1 and w.x + w.w > m.x0 and w.y < m.y1 and w.y + w.h > m.y0
                if on and (w.x <= m.x0 + E or w.x + w.w >= m.x1 - E
                           or top <= m.y0 + E or w.y + w.h >= m.y1 - E) then
                    return true
                end
            end
        end
        return false
    end

    -- w moved by (mx, my) from (ox, oy) as the pointer did; on an axis
    -- where it is held back against an edge it may have stayed. A window
    -- that did not move at all never follows: after a first motion of a
    -- pixel or two a window resting under the pointer would be within the
    -- tolerance (VMware run of 19 Dec: the window under the dragged one
    -- snapped instead of it)
    local function follows(w, ox, oy, mx, my)
        if w.x == ox and w.y == oy then return false end
        local fx, fy = math.abs(w.x - ox - mx) <= 2, math.abs(w.y - oy - my) <= 2
        if fx and fy then return true end
        return ((fx and math.abs(mx) > 2 and w.y == oy) or (fy and math.abs(my) > 2 and w.x == ox))
            and held_back(w)
    end

    -- The dragged window is the one that moved exactly as the pointer did
    -- (several windows may lie under the pointer; only one is on top):
    -- since the button went down, or since the previous look. A title-bar
    -- drag (hyprbars) starts moving the window only at the first motion,
    -- so there the window lags the pointer by that first step.
    -- When none did after a few looks, a window already against an edge
    -- that the pointer leaves behind is the one, if it is the only such one.
    local function find_dragged(c, now)
        local dx, dy = c.x - cur.start.x, c.y - cur.start.y
        local sx, sy = c.x - cur.last.x, c.y - cur.last.y
        local step = math.abs(sx) + math.abs(sy) > 2
        local found, still
        for _, u in ipairs(cur.under) do
            local w = now[u.address]
            if w and not found then
                if follows(w, u.x, u.y, dx, dy) or (step and follows(w, u.px, u.py, sx, sy)) then
                    found = { u, w }
                elseif w.x == u.x and w.y == u.y and held_back(w) then
                    if still then still = false elseif still == nil then still = { u, w } end
                end
            end
            if w then u.px, u.py = w.x, w.y end
        end
        if found then return found[1], found[2] end
        if still and cur.misses >= 2 then return still[1], still[2] end
        return nil
    end

    local function area_of(id)
        for _, a in ipairs(cur.areas) do
            if a.id == id then return a end
        end
        return nil
    end

    -- One look at the pointer; false when the drag is over.
    local function look()
        local c = d.ad.cursor()
        if not c then return false end
        local moved = math.abs(c.x - cur.last.x) + math.abs(c.y - cur.last.y) > 2
        local now = by_address()
        if not cur.win then
            if math.abs(c.x - cur.start.x) + math.abs(c.y - cur.start.y) < 3 then return true end
            local u, w = find_dragged(c, now)
            if not u then
                -- the pointer moves and no free window follows it
                cur.misses = cur.misses + 1
                cur.last = c
                return cur.misses < M.DRAG_FIND
            end
            cur.win, cur.wx, cur.wy = u, w.x, w.y
        else
            local w = now[cur.win.address]
            if not w then return false end
            -- the pointer moved and the window stayed: the drag ended
            -- without the button going up here (a key ends it too), unless
            -- the window is held back against an edge of its screen
            if moved and w.x == cur.wx and w.y == cur.wy and not held_back(w) then return false end
            cur.wx, cur.wy = w.x, w.y
        end
        cur.last = c
        local name, m = M.drag_zone(c, cur.monitors)
        local mon = m and m.id
        if name ~= cur.zone or mon ~= cur.mon then
            cur.zone, cur.mon = name, mon
            local a = name and area_of(mon)
            local r = a and M.preview_rect(name, a, d.bar)
            if r then
                d.ad.preview(r, m)
                cur.shown = true
            elseif cur.shown then
                d.ad.preview(nil)
                cur.shown = false
            end
        end
        return true
    end

    function d.tick()
        if not cur then
            d.ad.ticking(false)
            return
        end
        cur.looks = cur.looks + 1
        if cur.looks > M.DRAG_LIMIT or not look() then stop() end
    end

    -- The button went up: snap when the pointer is against an edge.
    function d.finish()
        if not cur then return false end
        local alive = look()
        local name, u, mon = cur.zone, cur.win, cur.mon
        stop()
        if not (alive and name and u) then return false end
        return d.ad.snap(name, u.address, {
            from = { x = u.x, y = u.y, w = u.w, h = u.h }, monitor = mon })
    end

    return d
end

return M

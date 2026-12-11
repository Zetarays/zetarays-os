# SPDX-License-Identifier: GPL-3.0-or-later
# ZETA RAYS patch for Hyprland 0.55.2: floating windows always stay inside
# the usable area of their screen (the screen minus the bar), title bar
# included. Applied by tools/build-hyprland-zeta.sh inside the source tree.
#  - every placement of a floating window (drag, keyboard, a program moving
#    itself, rules) is kept inside the screen that holds its middle;
#  - while dragging, the screen under the pointer is used, so a window can
#    still be dragged to another monitor;
#  - a resize by dragging stops at the screen edges;
#  - a new window larger than the screen opens already shrunk to fit,
#    instead of being shrunk a moment later (no visible jump).
# X11 override-redirect windows (menus, tooltips) place themselves and are
# never touched; a window larger than the screen even at its minimum keeps
# its title bar and buttons visible (top-left wins).
import io

def rep(p, a, b, count=1):
    s = io.open(p, encoding="utf-8").read()
    assert s.count(a) == count, ("NOT FOUND", p, a[:80])
    io.open(p, "w", encoding="utf-8").write(s.replace(a, b))

rep("src/layout/target/WindowTarget.hpp",
    "    class CWindowTarget : public ITarget {",
    """    // ZETA RAYS: the position a floating window may have on a monitor:
    // entirely inside the monitor's usable area, decorations included
    CBox zetaKeepInside(PHLWINDOW w, CBox box, PHLMONITOR mon);
    bool zetaKeepsInside(PHLWINDOW w);

    class CWindowTarget : public ITarget {""")

rep("src/layout/target/WindowTarget.cpp",
    "SP<ITarget> CWindowTarget::create(PHLWINDOW w) {",
    """bool Layout::zetaKeepsInside(PHLWINDOW w) {
    if (!w || w->m_fadingOut)
        return false;
    if (w->m_isX11 && w->isX11OverrideRedirect())
        return false;
    return true;
}

CBox Layout::zetaKeepInside(PHLWINDOW w, CBox box, PHLMONITOR mon) {
    if (!w || !mon)
        return box;
    const auto WA  = mon->logicalBoxMinusReserved();
    const auto EXT = w->getWindowExtentsUnified(Desktop::View::RESERVED_EXTENTS);
    if (WA.w < 64 || WA.h < 64)
        return box;
    const double X0 = WA.x + EXT.topLeft.x, Y0 = WA.y + EXT.topLeft.y;
    const double X1 = WA.x + WA.w - EXT.bottomRight.x - box.w, Y1 = WA.y + WA.h - EXT.bottomRight.y - box.h;
    // larger than the area: the top-left (title bar and its buttons) wins
    box.x = std::max(X0, std::min(box.x, X1));
    box.y = std::max(Y0, std::min(box.y, Y1));
    return box;
}

SP<ITarget> CWindowTarget::create(PHLWINDOW w) {""")

rep("src/layout/target/WindowTarget.cpp",
    """    if (floating() && fullscreenMode() != FSMODE_MAXIMIZED) {
        m_window->m_position = m_box.logicalBox.pos();""",
    """    if (floating() && fullscreenMode() != FSMODE_MAXIMIZED) {
        if (const auto W = m_window.lock(); zetaKeepsInside(W)) {
            auto mon = g_pCompositor->getMonitorFromVector(m_box.logicalBox.middle());
            if (!mon)
                mon = W->m_monitor.lock();
            m_box.logicalBox = zetaKeepInside(W, m_box.logicalBox, mon);
        }
        m_window->m_position = m_box.logicalBox.pos();""")

rep("src/layout/supplementary/DragController.cpp",
    '#include "../space/Space.hpp"\n',
    '#include "../space/Space.hpp"\n#include "../target/WindowTarget.hpp"\n#include "../../helpers/Monitor.hpp"\n')

rep("src/layout/supplementary/DragController.cpp",
    """        newPos = newPos.round();

        DRAGGINGTARGET->setPositionGlobal({newPos, newSize});""",
    """        // ZETA RAYS: the window stays inside the screen under the pointer
        if (DRAGGINGTARGET->floating() && zetaKeepsInside(DRAGGINGTARGET->window()))
            newPos = zetaKeepInside(DRAGGINGTARGET->window(), CBox{newPos, newSize}, g_pCompositor->getMonitorFromVector(mousePos)).pos();

        newPos = newPos.round();

        DRAGGINGTARGET->setPositionGlobal({newPos, newSize});""")

rep("src/layout/supplementary/DragController.cpp",
    """            CBox wb = {newPos, newSize};
            wb.round();
""",
    """            // ZETA RAYS: a resize by dragging stops at the screen edges
            if (const auto W = DRAGGINGTARGET->window(); zetaKeepsInside(W)) {
                const auto MON = g_pCompositor->getMonitorFromVector(m_beginDragPositionXY + m_beginDragSizeXY / 2.F);
                if (MON) {
                    const auto   WA  = MON->logicalBoxMinusReserved();
                    const auto   EXT = W->getWindowExtentsUnified(Desktop::View::RESERVED_EXTENTS);
                    const double L = std::max(newPos.x, WA.x + EXT.topLeft.x), T = std::max(newPos.y, WA.y + EXT.topLeft.y);
                    const double R = std::min(newPos.x + newSize.x, WA.x + WA.w - EXT.bottomRight.x);
                    const double B = std::min(newPos.y + newSize.y, WA.y + WA.h - EXT.bottomRight.y);
                    if (R - L >= MINSIZE.x && B - T >= MINSIZE.y) {
                        newPos  = {L, T};
                        newSize = {R - L, B - T};
                    }
                }
            }

            CBox wb = {newPos, newSize};
            wb.round();
""")

rep("src/layout/algorithm/floating/default/DefaultFloatingAlgorithm.cpp",
    """    if (!posOverridden && (!DESIRED_GEOM || !DESIRED_GEOM->pos))
        windowGeometry = CBox{WORK_AREA.middle() - windowGeometry.size() / 2.F, windowGeometry.size()};
""",
    """    // ZETA RAYS: a new window larger than the screen opens already fitted
    // (title bar included), so it is not shrunk a moment later
    if (target->window() && target->window()->m_firstMap && !(target->window()->m_isX11 && target->window()->isX11OverrideRedirect())) {
        constexpr double BAR = 32, MARGIN = 16;
        const auto       MIN = target->minSize().value_or(Vector2D{1, 1});
        if (windowGeometry.w > WORK_AREA.w - MARGIN)
            windowGeometry.w = std::max(MIN.x, WORK_AREA.w - MARGIN);
        if (windowGeometry.h > WORK_AREA.h - BAR - MARGIN)
            windowGeometry.h = std::max(MIN.y, WORK_AREA.h - BAR - MARGIN);
    }

    if (!posOverridden && (!DESIRED_GEOM || !DESIRED_GEOM->pos))
        windowGeometry = CBox{WORK_AREA.middle() - windowGeometry.size() / 2.F, windowGeometry.size()};
""")
print("fix 4 applied (windows always inside the screen)")

import QtQuick

InkText {
    id: live
    objectName: "liveCaption"
    required property var ui
    required property var viewport
    property var latest: null
    property var avoid: null
    readonly property int margin: 12
    readonly property int preferredX: Math.round(viewport.width * .381)
    readonly property int preferredY: Math.round(viewport.height * .5995)
    maxWidth: Math.max(48, Math.min(612, viewport.width - preferredX - 36))
    rows: Math.max(1, Math.min(5, Math.floor((viewport.height - 28) / leading)))
    readonly property var slot: placement()
    x: slot.x
    y: slot.y
    z: 10

    function point(px, py) {
        let scale = Math.max(1, Number(viewport.ratio) || 1)
        let cx = Math.round(px / scale), cy = Math.round(py / scale)
        if (cx < 0 || cx >= viewport.width || cy < 0 || cy >= viewport.height) {
            latest = null
            return
        }
        latest = {x:cx, y:cy, at:Date.now()}
        if (showing && cx >= x - 28 && cx < x + maxWidth + 30 &&
                cy >= y - 30 && cy < y + rows * leading + 20)
            avoid = latest
    }
    onStarting: avoid = latest && Date.now() - latest.at < 3200 ? latest : null
    onShowingChanged: if (!showing) latest = avoid = null

    // Reserve every line at the start, so the origin never drifts on wrap.
    function placement() {
        let w = maxWidth + 26, h = rows * leading + 3
        let left = ui.x - viewport.x, top = ui.y - viewport.y
        let right = left + ui.width, bottom = top + ui.height
        let floor = viewport.height - (viewport.height > 420 ? 54 : margin)
        let x = Math.max(margin, Math.min(preferredX, viewport.width - margin - w))
        let y = Math.max(margin, Math.min(preferredY, floor - h))
        function candidate(dx, dy) {
            if (dy < margin || dy + h > floor || dx < margin || dx + w > viewport.width) return null
            if (dx < right + 8 && dx + w > left - 8 && dy < bottom + 8 && dy + h > top - 8) return null
            if (avoid && dx < avoid.x + 32 && dx + w > avoid.x - 18 &&
                    dy < avoid.y + 36 && dy + h > avoid.y - 18) return null
            return {x:dx, y:dy}
        }
        return candidate(x, y) || candidate(x, top - h - 14) ||
               candidate(x, margin) || candidate(margin, margin) || {x:x, y:y}
    }
}

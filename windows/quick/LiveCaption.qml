import QtQuick

// Composited inside the existing input-transparent ink window. The dock owns
// the full answer and its controls. This layer never requests focus or input.
Item {
    id: live
    objectName: "liveCaption"
    anchors.fill: parent
    required property var ui
    required property var viewport
    readonly property bool showing: message.length > 0
    visible: showing
    enabled: false
    z: 10

    property string message: ""
    property bool streaming: false
    property bool growing: false
    property color accentColor: "#9dccff"
    property var latest: null
    property var anchor: null

    readonly property int fontSize: height < 660 ? 16 : height > 1100 ? 20 : 18
    readonly property int leading: Math.ceil(fontSize * 1.45)
    readonly property int rows: height < 540 ? 3 : 4
    readonly property int gutter: Math.min(20, Math.round(width * 0.04))
    readonly property int inset: 18
    readonly property int maxWidth: Math.max(48, Math.floor(Math.min(32 * fontSize,
                                                  Math.max(320, width * 0.58), width - 2 * gutter)))
    readonly property int textWidth: Math.min(maxWidth - 2 * inset - 4, Math.ceil(measure.implicitWidth) + 2)
    readonly property var slot: placement()

    function point(px, py) {
        let scale = Math.max(1, Number(viewport.ratio) || 1)
        let x = Math.round(px / scale), y = Math.round(py / scale)
        // The window already has screen geometry while its hidden content
        // item can still be 0 x 0 until the first caption is shown.
        if (!(x >= 0 && x < viewport.width && y >= 0 && y < viewport.height)) {
            latest = null
            return
        }
        latest = {x:x, y:y, ox:viewport.x, oy:viewport.y, at:Date.now()}
        // Don't chase a moving pointer. Only move an existing caption out of
        // the way if the new action would land underneath the text.
        if (showing && x >= plate.x - 40 && x < plate.x + plate.width + 16 &&
                y >= plate.y - 42 && y < plate.y + plate.height + 16)
            anchor = latest
    }

    function present(text, partial, ttlMs, accent) {
        let value = String(text || "").replace(/\r\n?/g, "\n").trim()
        if (!value.length) {
            if (!partial) dismiss()
            return
        }
        let entering = !showing || leave.running
        growing = !entering && streaming
        hold.stop()
        leave.stop()
        if (!growing)
            anchor = latest && Date.now() - latest.at < 3200 ? latest : null
        streaming = !!partial
        accentColor = /^#([0-9a-f]{6}|[0-9a-f]{8})$/i.test(String(accent)) ? String(accent) : "#9dccff"
        // Trim long cumulative replies in blocks to avoid shifting the line
        // breaks on every token. Keep UTF-16 surrogate pairs intact.
        let start = Math.max(0, Math.floor((value.length - 1024) / 512) * 512)
        if (start && /[\uDC00-\uDFFF]/.test(value.charAt(start))) ++start
        message = value.slice(start)
        if (entering) appear.restart()
        let duration = streaming ? 18000 : Math.min(14000, Math.max(3500, 2200 + value.length * 90))
        hold.interval = Number(ttlMs) > 0 ? Math.max(500, Math.min(60000, Number(ttlMs))) : duration
        hold.restart()
    }

    function dismiss() {
        hold.stop()
        appear.stop()
        leave.stop()
        plate.opacity = 0
        growing = streaming = false
        message = ""
        latest = anchor = null
    }

    // Reserve the whole four-line envelope when choosing the side of a target.
    // As a reply grows it can stay on that side without jumping across the point.
    function placement() {
        let w = maxWidth, h = rows * leading + 16
        let left = ui.x - viewport.x, top = ui.y - viewport.y
        let right = left + ui.width, bottom = top + ui.height
        let floor = height - (height > 420 ? 60 : 12)
        let p = anchor
        if (p && (p.ox !== viewport.x || p.oy !== viewport.y || p.x >= width || p.y >= height))
            p = null
        function candidate(cx, edge, down) {
            let x = Math.max(gutter, Math.min(cx - w / 2, width - w - gutter))
            let y = down ? edge : edge - h
            if (y < gutter || y + h > floor) return null
            if (x < right + 10 && x + w > left - 10 && y < bottom + 10 && y + h > top - 10) return null
            if (p && x < p.x + 44 && x + w > p.x - 24 && y < p.y + 46 && y + h > p.y - 24) return null
            return {center:cx, edge:edge, down:down}
        }
        let center = width / 2
        let base = Math.max(gutter + h, floor - 36)
        return (p && (candidate(p.x, Math.min(floor, p.y - 30), false) || candidate(p.x, p.y + 52, true)))
                || candidate(center, base, false)
                || candidate(center, top - 14, false)
                || candidate(center, bottom + 14, true)
                || candidate(center, gutter, true)
                || candidate(gutter + w / 2, gutter, true)
                || candidate(width - gutter - w / 2, gutter, true)
                || {center:center, edge:Math.max(h, floor), down:false}
    }

    Timer { id: hold; onTriggered: leave.restart() }
    NumberAnimation {
        id: appear
        target: plate; property: "opacity"; to: 1
        duration: 130; easing.type: Easing.OutCubic
    }
    NumberAnimation {
        id: leave
        target: plate; property: "opacity"; to: 0
        duration: 180; easing.type: Easing.InQuad
        onFinished: {
            live.streaming = live.growing = false
            live.message = ""
            live.anchor = null
        }
    }

    Text {
        id: measure
        visible: false
        text: live.message
        textFormat: Text.PlainText
        font.family: live.ui.family
        font.pixelSize: live.fontSize
        font.weight: Font.Medium
    }
    Item {
        id: plate
        objectName: "captionPlate"
        opacity: 0
        width: live.textWidth + 2 * live.inset + 4
        height: Math.min(live.rows, Math.max(1, words.lineCount)) * live.leading + 16
        x: Math.round(Math.max(live.gutter, Math.min(live.width - live.gutter - width, live.slot.center - width / 2)))
        y: Math.round(live.slot.down ? live.slot.edge : live.slot.edge - height)
        Behavior on width {
            enabled: live.growing
            NumberAnimation { duration: 115; easing.type: Easing.OutCubic }
        }
        Behavior on height {
            enabled: live.growing
            NumberAnimation { duration: 125; easing.type: Easing.OutCubic }
        }
        Rectangle {
            x: -1; y: 2; width: parent.width + 2; height: parent.height + 1
            radius: 15; color: "#22070a14"
        }
        Rectangle {
            anchors.fill: parent
            radius: 14
            border.width: 1
            border.color: "#45ffffff"
            gradient: Gradient {
                GradientStop { position: 0; color: "#ed222830" }
                GradientStop { position: 1; color: "#ec0d1219" }
            }
        }
        Rectangle {
            x: 10; y: 8 + Math.round((live.leading - height) / 2)
            width: 3; height: 14; radius: 1.5
            color: live.accentColor
            opacity: live.streaming ? 1 : 0.76
        }
        Item {
            x: live.inset + 4; y: 8
            width: Math.max(1, parent.width - x - live.inset)
            height: parent.height - 16
            clip: true
            Text {
                id: words
                objectName: "captionText"
                text: live.message
                textFormat: Text.PlainText
                font: measure.font
                color: "#fbfcff"
                width: Math.max(1, live.textWidth)
                wrapMode: Text.Wrap
                lineHeightMode: Text.FixedHeight
                lineHeight: live.leading
                y: Math.min(0, (live.rows - lineCount) * live.leading)
                Behavior on y {
                    enabled: live.growing
                    NumberAnimation { duration: 105; easing.type: Easing.OutCubic }
                }
            }
        }
    }
}

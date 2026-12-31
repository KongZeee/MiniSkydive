import QtQuick
import QtQuick.Shapes

// Common renderer for a cumulative answer and independently placed labels.
// All coordinates are in device-independent pixels. No surface accepts input.
Item {
    id: ink
    property bool label: false
    property int maxWidth: 612
    property int rows: 5
    property string family: "Microsoft YaHei UI"
    property color paper: "white"
    property color foreground: "black"
    readonly property bool plain: paper.a === 0
    readonly property int inset: plain ? 0 : 14
    readonly property int leading: 41
    readonly property int rowCount: Math.min(rows, Math.max(1, words.lineCount))
    readonly property bool showing: message.length > 0
    property string message: ""
    property bool streaming: false
    property var queued: null
    property real position: 0
    readonly property int written: Math.min(message.length, Math.ceil(position))
    property real opening: 0
    property real expand: 0
    property real pull: 0
    property real rebound: 0
    property real shrink: 0
    property real wipe: 0
    property real offsetX: 0
    property real offsetY: 0
    signal expired()
    signal starting()
    visible: showing
    enabled: false
    width: plate.width
    height: plate.height

    function present(text, partial, ttlMs, accent) {
        let value = String(text || "").replace(/\r\n?/g, "\n").trim()
        if (!value) {
            if (!partial) dismiss()
            return
        }
        // Only a bounded tail needs typesetting. Dock keeps the full answer.
        let start = Math.max(0, Math.floor((value.length - 1024) / 512) * 512)
        if (start && /[\uDC00-\uDFFF]/.test(value.charAt(start))) ++start
        let next = value.slice(start)
        if (erase.running || (showing && !streaming && next !== message)) {
            queued = {text: next, partial: partial, ttl: ttlMs, accent: accent}
            retire()
            return
        }
        let fresh = !showing
        let same = next === message
        let appended = next.startsWith(message)
        streaming = !!partial
        hold.stop()
        if (Number(ttlMs) > 0 || streaming) {
            hold.interval = Number(ttlMs) > 0 ? Math.min(3600000, Number(ttlMs)) : 18000
            hold.start()
        }
        if (!label) foreground = /^#[0-9a-f]{6}$/i.test(String(accent)) ? accent : "black"
        if (fresh) {
            starting()
            message = next
            if (plain) {
                expand = opening = shrink = 1
                position = message.length
            } else {
                seed.restart()
            }
        } else if (!same) {
            write.stop()
            message = next
            if (!seed.running) advance(appended)
        } else if (!streaming && !seed.running && !write.running && !release.running && shrink === 0) {
            release.start()
        }
    }

    function advance(appended) {
        // Never replay the prefix or queue a delay behind a corrected answer.
        let tail = message.slice(Math.floor(position))
        let simple = /^[\x20-\x7E\n\t\u2000-\u200A\u2010-\u205E\u3000-\u3029\u3400-\u9FFF\uFF01-\uFF60]+$/
        if (!appended || plain || tail.length > 100 || !simple.test(tail)) {
            position = message.length
            finishWriting()
            return
        }
        write.from = position
        write.to = message.length
        write.duration = Math.min(420, Math.ceil((message.length - position) * 15))
        write.start()
    }
    function finishWriting() {
        if (!streaming && !plain && !erase.running) release.restart()
    }
    function stopMotion() {
        seed.stop()
        widen.stop()
        write.stop()
        release.stop()
        hold.stop()
    }
    // A sequence of labels shares one writing point. Only hand it off after
    // the preceding line is complete, without restarting its text or timer.
    function takePoint() {
        if (!release.running || shrink > 0 || erase.running) return null
        let p = {x: x + drop.x, y: y + drop.y}
        release.stop()
        shrink = 1
        return p
    }
    function retire(discardQueued) {
        if (discardQueued) queued = null
        if (!showing || erase.running) return
        stopMotion()
        erase.start()
    }
    function dismiss() {
        stopMotion()
        erase.stop()
        queued = null
        streaming = false
        offsetX = offsetY = 0
        message = ""
        opening = expand = pull = rebound = shrink = wipe = position = 0
    }

    Timer { id: hold; onTriggered: ink.retire() }
    NumberAnimation {
        id: seed
        target: ink; property: "opening"; from: 0; to: 1; duration: 260
        onFinished: { widen.start(); ink.advance(true) }
    }
    NumberAnimation {
        id: widen
        target: ink; property: "expand"; from: 0; to: 1; duration: 55
        easing.type: Easing.OutQuad
    }
    NumberAnimation {
        id: write
        target: ink; property: "position"
        onFinished: ink.finishWriting()
    }
    SequentialAnimation {
        id: release
        PauseAnimation { duration: 45 }
        NumberAnimation {
            target: ink; property: "pull"; to: 1; duration: 195
            easing.type: Easing.InQuad
        }
        NumberAnimation {
            target: ink; property: "rebound"; to: 1; duration: 370
            easing.type: Easing.OutBack; easing.overshoot: 2.8
        }
        PauseAnimation { duration: 1050 }
        NumberAnimation { target: ink; property: "shrink"; to: 1; duration: 145; easing.type: Easing.InQuad }
    }
    NumberAnimation {
        id: erase
        target: ink; property: "wipe"; from: 0; to: 1
        duration: 115; easing.type: Easing.OutQuad
        onFinished: {
            let update = ink.queued
            ink.dismiss()
            if (update) ink.present(update.text, update.partial, update.ttl, update.accent)
            else ink.expired()
        }
    }

    // Clip the old ink from the left. The letters and right radius stay put.
    Item {
        id: mask
        x: Math.ceil((plate.width + 30) * ink.wipe)
        width: Math.max(0, plate.width + 30 - x)
        height: 44 + (ink.rowCount - 1) * ink.leading
        clip: erase.running
        Item {
            id: plate
            objectName: ink.label ? "labelPlate" : "captionPlate"
            readonly property real travel: (1 - ink.opening) * (1 - ink.opening)
            x: -mask.x + ink.offsetX * travel
            y: ink.offsetY * travel
            width: Math.min(ink.maxWidth, Math.max(28, Math.ceil(words.contentWidth) + 2 * ink.inset))
            height: 43 + (ink.rowCount - 1) * ink.leading + (ink.rowCount > 1 ? 1 : 0)
            readonly property real lineEnd: ink.inset + words.advance
            readonly property real pendingWidth: (ink.written - ink.position) * 19
            readonly property real lastY: 21.5 + (ink.rowCount - 1) * ink.leading
            readonly property real tailX: Math.min(width - 3,
                        Math.max(14, lineEnd + 10 - pendingWidth))
            Rectangle {
                id: body
                objectName: ink.label ? "labelBody" : "captionBody"
                readonly property real seedSize: 16 + 12 * Math.min(1, ink.opening * 1.24)
                x: (28 - seedSize) / 2
                y: (43 - height) / 2 * (1 - ink.expand)
                readonly property real trailing: ink.rowCount === 1 ? plate.pendingWidth : 0
                width: seedSize + (plate.width - seedSize - trailing) * ink.expand
                height: seedSize + (plate.height - seedSize) * ink.expand
                radius: Math.min(20.5, height / 2)
                color: ink.paper
                opacity: Math.min(1, ink.opening * 4)
                antialiasing: true
            }
            Item {
                x: ink.inset
                width: Math.max(0, body.width - 2 * x)
                height: plate.height
                clip: true
                Text {
                    id: words
                    objectName: ink.label ? "labelText" : "captionText"
                    property real advance: 0
                    onLineLaidOut: function(line) { if (line.isLast) advance = line.implicitWidth }
                    text: {
                        let prefix = ink.message.slice(0, ink.written)
                        // Put a follow-up question on its own line even if
                        // the provider sent the two sentences as one line.
                        if (!ink.label && !ink.message.includes("\n") &&
                                /^[^。！？]{6,30}[。！][^。！？]{2,30}？$/.test(ink.message))
                            return prefix.replace(/([。！])(?=.)/, "$1\n")
                        return prefix
                    }
                    textFormat: Text.PlainText
                    font.family: ink.family
                    font.pixelSize: 19
                    font.weight: Font.Normal
                    renderType: Text.NativeRendering
                    color: ink.foreground
                    opacity: ink.expand
                    width: Math.max(1, ink.maxWidth - 2 * ink.inset)
                    wrapMode: Text.Wrap
                    lineHeightMode: Text.FixedHeight
                    lineHeight: ink.leading
                    // Qt adds the extra space from FixedHeight above the
                    // baseline. Align the glyph centers with the writing tip.
                    y: -7 + Math.min(0, (ink.rows - lineCount) * ink.leading)
                    Behavior on y {
                        enabled: ink.streaming && !seed.running
                        NumberAnimation { duration: 84; easing.type: Easing.OutCubic }
                    }
                }
            }

            // The writing point separates into a small drop of the background
            // color. Join it to the rounded edge until the neck pinches off.
            Item {
                id: drop
                objectName: ink.label ? "labelDrop" : "captionDrop"
                visible: !ink.plain && ink.shrink < 1 && !erase.running
                x: 14 + (plate.tailX - 14) * ink.expand +
                   (plate.width - plate.tailX + 14) * ink.pull + 3 * ink.rebound
                y: plate.lastY
                opacity: 1 - ink.shrink
                readonly property real gap: x - plate.width
                Shape {
                    visible: drop.gap > -6 && drop.gap < 13 && ink.pull > 0
                    preferredRendererType: Shape.CurveRenderer
                    ShapePath {
                        strokeWidth: -1
                        fillColor: ink.paper
                        startX: -drop.gap - 9; startY: -16
                        PathCubic {
                            control1X: -drop.gap + 2; control1Y: -13
                            control2X: -10; control2Y: -4
                            x: 0; y: -8
                        }
                        PathLine { x: 0; y: 8 }
                        PathCubic {
                            control1X: -10; control1Y: 4
                            control2X: -drop.gap + 2; control2Y: 13
                            x: -drop.gap - 9; y: 16
                        }
                        PathLine { x: -drop.gap - 9; y: -16 }
                    }
                }
                Rectangle {
                    visible: ink.pull > 0
                    width: 17 * (1 - ink.shrink); height: width; radius: width / 2
                    x: -radius; y: -radius
                    color: ink.paper
                    antialiasing: true
                }
                Rectangle {
                    width: 17 * Math.max(0, Math.min(1, (ink.opening - .2) * 1.5)) * (1 - ink.pull)
                    height: width; radius: width / 2
                    x: -radius; y: -radius
                    color: ink.foreground
                    antialiasing: true
                }
            }
        }
    }
}

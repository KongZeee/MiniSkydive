import QtQuick

// Same damped spring as ui_components._Spring. Use real frame time and
// stop the animation clock entirely once the glints have settled.
Item {
    id: motion
    required property bool enabledGlass

    property bool hot: false
    readonly property bool follow: bridge.glassMotion()
    readonly property real scaleFactor: Screen.devicePixelRatio
    readonly property string rimSize: "/" + width + "/" + height + "/" + scaleFactor
    readonly property real power: Math.max(0, fade.value)
    readonly property real shine: horizontal.value
    readonly property real tilt: vertical.value
    property real aimX: 0.5
    property real aimY: 0
    property bool inside: false

    function aim(x,y) {
        if (!enabledGlass || !follow) return
        aimX = Math.max(0,Math.min(1,x))
        aimY = Math.max(-1,Math.min(1,y))
        if (!power) horizontal.value=aimX
        inside = true
        clock.running = true
    }
    function leave() {
        inside = false
        if (power) clock.running = true
    }
    onEnabledGlassChanged: if (!enabledGlass) {
        clock.running=false
        inside=false
        fade.speed=fade.value=0
    }
    component Spring: QtObject {
        property real value: 0
        property real speed: 0
        function step(target,dt) {
            if (value===target && !speed) return false
            const decay=Math.exp(-19*dt), s=Math.sin(17*dt), c=Math.cos(17*dt)
            const x=value-target, y=(speed+19*x)/17
            value=target+decay*(x*c+y*s)
            speed=decay*(speed*c-(17*x+19*y)*s)
            if (Math.abs(value-target)+Math.abs(speed)*.04<.002) {
                value=target
                speed=0
            }
            return true
        }
    }
    Spring { id: horizontal; value: .5 }
    Spring { id: vertical }
    Spring { id: fade }
    FrameAnimation {
        id: clock
        running: false
        onTriggered: {
            const dt=frameTime>0 ? frameTime : .008
            const a=horizontal.step(motion.aimX,dt)
            const b=vertical.step(motion.aimY,dt)
            const c=fade.step(motion.inside ? 1 : 0,dt)
            const dx=(motion.shine-.5)*46+Math.max(-15,Math.min(15,horizontal.speed*4))
            bridge.tilt(dx*motion.power,12*motion.tilt*motion.power)
            if (!a && !b && !c) running=false
        }
    }
    visible: enabledGlass
    Image {
        anchors.fill: parent
        source: motion.enabledGlass && width>0 && height>0 ?
                "image://quickrim/"+(motion.hot?"focus":"rim")+motion.rimSize : ""
    }
    Item {
        anchors.fill: parent
        anchors.leftMargin: motion.height/2
        anchors.rightMargin: motion.height/2
        clip: true
        visible: motion.power>0.001
        Image {
            width: 384; height: 15
            source: motion.enabledGlass ? "image://quickrim/top/384/15/"+motion.scaleFactor : ""
            x: motion.shine*motion.width-width/2-parent.x
            opacity: (.19-.075*motion.tilt)*motion.power
        }
        Image {
            width: 480; height: 16
            source: motion.enabledGlass ? "image://quickrim/bottom/480/16/"+motion.scaleFactor : ""
            x: motion.shine*motion.width-width/2-parent.x-32
            anchors.bottom: parent.bottom
            opacity: (.12+.08*motion.tilt)*motion.power
        }
    }
}

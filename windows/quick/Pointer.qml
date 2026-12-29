import QtQuick
import QtQuick.Shapes
Window {
    id:surface
    objectName:"overlay"
    required property var ui
    flags:Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint|Qt.WindowTransparentForInput|Qt.WindowDoesNotAcceptFocus|Qt.NoDropShadowWindowHint
    color:"transparent"
    title:"MiniSkydive · Overlay"
    required property var viewport
    readonly property real ratio:Math.max(1,viewport.screen.devicePixelRatio)
    property real spaceX:0
    property real spaceY:0
    property bool showing:false
    property bool placed:false
    property bool previousRight:false
    visible: showing||flash.running
    function hideCursor(){cursorEnd.stop();showing=false;placed=false}
    function clearAll(){flash.stop();ring.opacity=0;hideCursor()}
    function simulate(){
        previousRight=!previousRight
        moveAt((previousRight?.68:.32)*viewport.width*ratio,(previousRight?.64:.35)*viewport.height*ratio,"move")
    }
    // A bounded transparent swapchain covers both endpoints. Reuse its position
    // while the current trajectory fits. Keep all animation values display-local.
    function ensureSpace(px,py) {
        let sw=viewport.width, sh=viewport.height
        let a=placed ? pointer.x:px, b=placed ? pointer.y:py
        let l=Math.min(a,px)-44, r=Math.max(a,px)+65
        let t=Math.min(b,py)-44, bot=Math.max(b,py)+65
        let ww=Math.min(sw,Math.max(Math.ceil(sw*.50),Math.ceil((r-l)/128)*128))
        let hh=Math.min(sh,Math.max(Math.ceil(sh*.40),Math.ceil((bot-t)/128)*128))
        if(!placed || width<r-l || height<bot-t || l<spaceX || t<spaceY || r>spaceX+width || bot>spaceY+height ||
           width*height>2.4*ww*hh || x!==viewport.x+spaceX || y!==viewport.y+spaceY) {
            spaceX=Math.max(0,Math.min(sw-ww,Math.round((l+r-ww)/2)))
            spaceY=Math.max(0,Math.min(sh-hh,Math.round((t+bot-hh)/2)))
            x=viewport.x+spaceX; y=viewport.y+spaceY; width=ww; height=hh
        }
    }
    function moveAt(px,py,verb){
        let tx=px/ratio, ty=py/ratio
        ensureSpace(tx,ty)
        pointer.x=tx; pointer.y=ty
        if(!placed)placed=true
        showing=true
        cursorEnd.restart()
    }
    function pulse(px,py){
        let tx=px/ratio,ty=py/ratio
        ensureSpace(tx,ty)
        ring.x=tx-26;ring.y=ty-26
        flash.restart()
    }
    Timer {id:cursorEnd;interval:3200;onTriggered:surface.hideCursor()}
    Item {
      x:-surface.spaceX; y:-surface.spaceY
      width:surface.viewport.width; height:surface.viewport.height
    Rectangle {
        id:ring; width:52;height:52;radius:26;color:"#1d3bddff";border.width:2.4;border.color:"#54edff";opacity:0
        ParallelAnimation {
            id:flash
            ScaleAnimator {target:ring;from:.2;to:1.15;duration:410;easing.type:Easing.OutCubic}
            OpacityAnimator {target:ring;from:1;to:0;duration:410;easing.type:Easing.InQuad}
        }
    }
    Item {
        id:pointer
        objectName:"aiPointer"
        visible:surface.showing; width:34;height:34
        Behavior on x {enabled:surface.placed;XAnimator {duration:165;easing.type:Easing.OutCubic}}
        Behavior on y {enabled:surface.placed;YAnimator {duration:165;easing.type:Easing.OutCubic}}
        Shape {
            x:-4;y:-4;width:38;height:38
            preferredRendererType:Shape.CurveRenderer
            ShapePath {
                strokeWidth:3;strokeColor:"#6c091635";fillColor:"#7b102048";joinStyle:ShapePath.RoundJoin
                PathSvg {path:"M5 7 L31 19 L19 23 L14 34 Z"}
            }
            ShapePath {
                strokeWidth:2.1;strokeColor:"#ffffff";joinStyle:ShapePath.RoundJoin
                fillGradient: LinearGradient {x1:2;y1:3;x2:23;y2:29
                    GradientStop {position:0;color:"#25e3fa"}
                    GradientStop {position:1;color:"#4237ff"}
                }
                PathSvg {path:"M4 4 L30 16 L18 20 L13 31 Z"}
            }
        }
        Rectangle {
            x:21;y:23;width:27;height:18;radius:8;color:"#314edc";border.color:"#baffffff"
            Text {anchors.centerIn:parent;text:"AI";font.pixelSize:10;font.bold:true;color:"white"}
        }
    }
    }
}

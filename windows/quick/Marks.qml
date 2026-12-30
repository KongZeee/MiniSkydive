import QtQuick
import QtQuick.Shapes
Window {
    id:surface
    objectName:"ink"
    required property var ui
    flags:Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint|Qt.WindowTransparentForInput|Qt.WindowDoesNotAcceptFocus|Qt.NoDropShadowWindowHint
    color:"transparent"
    title:"MiniSkydive · Overlay"
    property real ratio:Math.max(1,Screen.devicePixelRatio)
    property var strokes:[]
    visible: strokes.length>0 || captions.showing
    readonly property bool hasCaption: captions.showing
    function clearAll(){strokes=[];captions.dismiss()}
    function dismissCaption(){captions.dismiss()}
    function caption(text,partial,ttl,accent){captions.present(text,partial,ttl,accent)}
    function aim(x,y){captions.point(x,y)}
    LiveCaption {id:captions;ui:surface.ui;viewport:surface}
    function ink(v){
        let p=v.params||{}
        let c={shape:v.shape,color:v.color,w:Math.max(1,(p.width || (v.shape==="marker"?22:4))/ratio),
               expire:Date.now()+Math.min(20000,Math.max(2000,Number(v.ttl_ms)||10000)),label:p.text||""}
        let fw=p.frame_w||width*ratio,fh=p.frame_h||height*ratio
        c.x=(p.nx!==undefined?p.nx:((p.x||0)/fw))*width
        c.y=(p.ny!==undefined?p.ny:((p.y||0)/fh))*height
        let norm=p.norm_points && p.norm_points.length>0
        let pts=norm?p.norm_points:(p.points||[])
        let path=[]
        for(let pt of pts)path.push(Qt.point(pt[0]*width/(norm?1:fw),pt[1]*height/(norm?1:fh)))
        c.points=path
        strokes=strokes.slice(-69).concat([c])
    }
    Timer {
        interval:160;repeat:true;running:surface.strokes.length>0
        onTriggered:{let now=Date.now();let alive=surface.strokes.filter(function(c){return c.expire>now})
            if(alive.length!==surface.strokes.length) surface.strokes=alive}
    }
    Repeater {
        model:surface.strokes
        Item {
            id:s
            required property var modelData
            anchors.fill:parent
            Shape {
                visible:s.modelData.points.length>1
                anchors.fill:parent;opacity:s.modelData.shape==="marker"?.5:1
                ShapePath {
                    strokeColor:s.modelData.color;strokeWidth:s.modelData.w;fillColor:"transparent"
                    capStyle:ShapePath.RoundCap; joinStyle:ShapePath.RoundJoin
                    PathPolyline { path:s.modelData.points }
                }
            }
            Rectangle {
                visible:s.modelData.shape==="label"
                x:Math.min(parent.width-width-4,Math.max(4,s.modelData.x))
                y:Math.min(parent.height-height-4,Math.max(4,s.modelData.y))
                radius:10; color:"#ef111c30";border.color:s.modelData.color;border.width:1.5
                width:txt.width+22;height:txt.height+12
                Text {
                    id:txt;textFormat:Text.PlainText;text:s.modelData.label;color:"white"; anchors.centerIn:parent
                    font.pixelSize:15;font.family:surface.ui.family;font.weight:Font.DemiBold
                    width:Math.min(implicitWidth,440);wrapMode:Text.Wrap
                }
            }
        }
    }
}

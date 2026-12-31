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
    visible: strokes.length>0 || captions.showing || labels.count>0
    readonly property bool hasCaption: captions.showing
    function clearAll(){strokes=[];labels.clear();captions.dismiss()}
    function retireAll(){
        strokes=[]
        captions.retire(true)
        for(let i=0;i<labelViews.count;i++) labelViews.itemAt(i)?.retire()
    }
    function dismissCaption(){captions.dismiss()}
    function caption(text,partial,ttl,accent){captions.present(text,partial,ttl,accent)}
    function aim(x,y){captions.point(x,y)}
    LiveCaption {id:captions;ui:surface.ui;viewport:surface}
    // Keep existing delegates alive when another label arrives. Rebuilding a
    // JS array here would replay the opening animation of every prior label.
    ListModel {id:labels}
    Repeater {
        id:labelViews
        model: labels
        InkText {
            required property int index
            required property var model
            label: true
            foreground: model.inkColor
            paper: model.fillColor
            maxWidth: Math.max(48,Math.min(612,surface.width-40))
            rows: Math.max(1,Math.min(5,Math.floor((surface.height-16)/leading)))
            x: Math.max(4,Math.min(surface.width-width-4,Math.round(model.ax*surface.width)))
            y: Math.max(4,Math.min(surface.height-height-4,Math.round(model.ay*surface.height)))
            Component.onCompleted: {
                if (!plain && index>0) {
                    let p=labelViews.itemAt(index-1)?.takePoint()
                    if (p) { offsetX=p.x-x-14; offsetY=p.y-y-21.5 }
                }
                present(model.content,false,model.lifetime,"")
            }
            onExpired: if(index>=0 && index<labels.count) labels.remove(index)
        }
    }
    function ink(v){
        let p=v.params||{}
        let fw=p.frame_w||width*ratio,fh=p.frame_h||height*ratio
        if (v.shape==="label") {
            if (!String(p.text||"").trim()) return
            if (labels.count>=48) labels.remove(0)
            labels.append({content:String(p.text),inkColor:String(v.color||"#000000"),
                fillColor:p.bg===false?"transparent":String(p.background||"#ffffff"),
                ax:Number(p.nx!==undefined?p.nx:((p.x||0)/fw)),
                ay:Number(p.ny!==undefined?p.ny:((p.y||0)/fh)),
                lifetime:Number(v.ttl_ms||0)})
            return
        }
        let c={shape:v.shape,color:v.color,w:Math.max(1,(p.width || (v.shape==="marker"?22:4))/ratio),
               expire:Date.now()+Math.min(20000,Math.max(2000,Number(v.ttl_ms)||10000))}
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
        }
    }
}

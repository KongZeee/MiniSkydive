import QtQuick
import QtQuick.Controls
AbstractButton {
    id: b
    property string glyph: ""
    property string originalIcon: ""
    property string tip: ""
    property color ink: "#e5eeff"
    property color activeInk: ink
    property int size:19
    property bool tinted: false
    property color fill: "#225cabe9"
    implicitWidth: 36; implicitHeight: 36
    hoverEnabled: true
    Accessible.name:tip
    ToolTip.visible: hovered && !pressed && tip.length>0
    ToolTip.text:tip
    ToolTip.delay:600
    padding:0
    scale:down?.89:hovered?1.05:1
    Behavior on scale {NumberAnimation {duration:140; easing.type:Easing.OutCubic}}
    background: Rectangle {
        radius:height/2
        color: b.down ? "#338db9fe":b.hovered || b.activeFocus ? "#267ea9ed" : b.tinted ? b.fill : "transparent"
        border.width: b.activeFocus ? 1:0; border.color:"#877acfff"
        Behavior on color {ColorAnimation{duration:110}}
    }
    contentItem:Item {
        GlassInk {anchors.horizontalCenter:parent.horizontalCenter;key:b.originalIcon;icon:true}
        Glyph {visible:!b.originalIcon;anchors.centerIn:parent;name:b.glyph;ink:b.tinted?b.activeInk:b.ink;width:b.size;height:width}
    }
    HoverHandler {cursorShape:Qt.PointingHandCursor}
}

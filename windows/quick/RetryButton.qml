import QtQuick
import QtQuick.Controls

AbstractButton {
    id: button
    required property var ui
    text:ui.t("重试","Retry")
    Accessible.name:ui.t("重新发送这条指令","Resubmit this request")
    implicitWidth:label.implicitWidth+48
    implicitHeight:36
    hoverEnabled:true
    padding:0
    opacity:enabled?1:.5
    scale:down?.94:1
    Behavior on scale {NumberAnimation{duration:110;easing.type:Easing.OutCubic}}
    HoverHandler{cursorShape:Qt.PointingHandCursor}
    background:Rectangle{
        radius:height/2
        color:button.down?"#1850b9":button.hovered?"#327aff":"#1e61db"
        border.color:button.activeFocus?"white":"#44ffffff"
        Behavior on color {ColorAnimation{duration:110}}
    }
    contentItem:Item{
        Row{
            anchors.centerIn:parent;spacing:5
            Glyph{name:"refresh";width:16;height:16;anchors.verticalCenter:parent.verticalCenter}
            Text{id:label;text:button.text;font.family:button.ui.family;font.pixelSize:14;font.weight:Font.DemiBold;color:"white"}
        }
    }
}

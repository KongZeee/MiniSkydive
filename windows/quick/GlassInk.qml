import QtQuick

Image {
    required property string key
    property bool icon: false
    property bool chinese: true
    readonly property real dpr: Screen.devicePixelRatio
    source: key.length ? "image://quickrim/" + (icon?"icon/":"label/") + key + (chinese?"/zh-CN/":"/en/") + dpr : ""
    width: Math.round(implicitWidth/dpr)
    height: Math.round(implicitHeight/dpr)
    anchors.verticalCenter: parent.verticalCenter
}

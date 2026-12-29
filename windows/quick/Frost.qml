import QtQuick
Rectangle {
    id: base
    property bool light: false
    property bool glass: true
    property bool sheet: false
    property bool clearMaterial: false
    property bool panelSurface: false
    property real shine: 0.25
    property real glow: 0
    property color surface: light ? "#ecf6faff" : (sheet ? (glass ? "#e2111928":"#fa131a26") : (glass ? "#b10b1525":"#f5141d30"))
    radius: height/2
    antialiasing: true
    color: clearMaterial ? (panelSurface ? "#32101419" : "#0e000000") : surface
    border.color: clearMaterial ? (panelSurface ? "#44ffffff" : "transparent") : light ? "#95ffffff" : "#44dfecff"
    border.width: 1
    Rectangle {
        anchors.fill: parent; anchors.margins: 1; radius: parent.radius-1
        antialiasing: true
        visible: !base.clearMaterial
        gradient: Gradient {
            GradientStop {position:0;color: base.light ? "#acffffff":(base.sheet?"#12cdecff":"#32cae6ff")}
            GradientStop {position:0.13;color:base.light ? "#47ffffff":(base.sheet?"#06bcd5ff":"#1ca2c5ff")}
            GradientStop {position:0.54;color:"#0083c6ff"}
            GradientStop {position:0.96;color:base.sheet?"#05050623":"#13050916"}
            GradientStop {position:1;color:"#247cd4ff"}
        }
    }
    Rectangle {
        anchors.fill: parent; anchors.margins: 1; radius: parent.radius-1; visible: !base.sheet && !base.clearMaterial
        gradient: Gradient {
            orientation:Gradient.Horizontal
            GradientStop {position:0;color:"#207bebff"}
            GradientStop {position:.22;color:"#001753d1"}
            GradientStop {position:.76;color:"#00526bfa"}
            GradientStop {position:1;color:"#286d79ef"}
        }
    }
    Rectangle {
        anchors.fill: parent; anchors.margins: 1; radius: parent.radius-1
        visible: !base.clearMaterial
        color:"transparent"; border.width: 1; border.color:base.light?"#ccffffff":"#18ffffff"
    }
    Rectangle {
        visible: !base.clearMaterial
        x: base.radius*.84; width: parent.width-x*2; height:1; y:1
        gradient: Gradient {
            orientation:Gradient.Horizontal
            GradientStop {position:0;color:"#00ffffff"}
            GradientStop {position:.1;color:"#b0ffffff"}
            GradientStop {position:.43;color:"#31ffffff"}
            GradientStop {position:.8;color:"#76e3f0ff"}
            GradientStop {position:1;color:"#00ffffff"}
        }
    }
    Rectangle {
        visible: !base.clearMaterial && opacity>.01; opacity: base.glow
        anchors.fill:parent; anchors.margins: 1; radius: parent.radius-1
        gradient: Gradient {
            orientation:Gradient.Horizontal
            GradientStop { position: Math.max(0,base.shine-.16); color:"#00bcfaff" }
            GradientStop { position: base.shine; color:"#1a9aecff" }
            GradientStop { position: Math.min(1,base.shine+.16);color:"#00affbff" }
        }
    }
    Rectangle {
        visible: !base.clearMaterial
        width: Math.min(parent.width*.23,130); height:2
        x:(base.width-width-2*base.radius)*base.shine+base.radius; y:1
        opacity:base.glow
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop {position:0;color:"#00ffffff"}
            GradientStop {position:.5;color:"white"}
            GradientStop {position:1;color:"#00ffffff"}
        }
    }
}

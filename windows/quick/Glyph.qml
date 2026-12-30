import QtQuick
import QtQuick.Shapes
Item {
    id: root
    property string name: ""
    property color ink: "white"
    property real stroke: 1.75
    implicitWidth: 20
    implicitHeight: 20
    readonly property var paths: ({
        transcript:"M5 4 H19 Q21 4 21 6 V17 Q21 19 19 19 H5 Q3 19 3 17 V6 Q3 4 5 4 Z M7 9 H17 M7 14 H10 M13 14 H17",
        mic:"M9 5.5 A3 3 0 0 1 15 5.5 L15 11 A3 3 0 0 1 9 11 Z M5.5 10.5 L5.5 11 A6.5 6.5 0 0 0 18.5 11 L18.5 10.5 M12 17.5 V21 M9 21 H15",
        muted:"M9 6 V5.5 A3 3 0 0 1 15 5.5 V11 M9 10 V11 A3 3 0 0 0 13 13.85 M5.5 10.5 A6.5 6.5 0 0 0 15.8 16 M18.4 12 L18.5 10.5 M12 17.5 V21 M9 21 H15 M3 3 L21 21",
        history:"M3 10 A9 9 0 1 1 4.7 17.3 M3 5 V10 H8 M12 7 V12 L15.5 14.5",
        sliders:"M3 7 H6 M10 7 H21 M3 17 H14 M18 17 H21 M10 7 A2 2 0 1 0 6 7 A2 2 0 1 0 10 7 M18 17 A2 2 0 1 0 14 17 A2 2 0 1 0 18 17",
        close:"M6 6 L18 18 M18 6 L6 18",
        hide:"M5 12 H19", send:"M12 20 V4 M4.8 11.2 L12 4 L19.2 11.2",
        pause:"M8 5 V19 M16 5 V19", play:"M7 5 L18 12 L7 19 Z",
        stop:"M6 5 H18 Q19 5 19 6 V18 Q19 19 18 19 H6 Q5 19 5 18 V6 Q5 5 6 5Z",
        speaker:"M3 10 H6 L11 6 V18 L6 14 H3 Z M15 9 Q18 12 15 15 M18 6 Q24 12 18 18",
        eye:"M2 12 Q12 -2 22 12 Q12 26 2 12Z M15 12 A3 3 0 1 0 9 12 A3 3 0 1 0 15 12",
        copy:"M9 8 H19 Q21 8 21 10 V19 Q21 21 19 21 H10 Q8 21 8 19 V10 Q8 8 9 8Z M15 5 V4 Q15 3 13 3 H5 Q3 3 3 5 V13 Q3 15 5 15",
        clear:"M3 11 L12 2 Q13 1 14 2 L21 9 Q22 10 21 11 L12 20 H8 L3 15 Q1 13 3 11 Z M8 6 L17 15 M12 20 H22",
        api:"M13 10 A6.5 6.5 0 1 1 15.5 14 L12 17 H9 V20 H4 V16 L13 7 M18 7 L18 7.4",
        model:"M12 2.4 L21 7.2 V16.8 L12 21.6 L3 16.8 V7.2 Z M3 7.2 L12 12 L21 7.2 M12 12 V21.6 M7.5 4.8 L16.5 9.6",
        desktop:"M4 4 H20 Q22 4 22 6 V16 Q22 18 20 18 H4 Q2 18 2 16 V6 Q2 4 4 4 Z M12 18 V21 M8 21 H16",
        arrow:"M5 8.5 L12 15.5 L19 8.5", check:"M4 12 L10 18 L20 6",
        refresh:"M4 8 A9 9 0 1 1 3 14 M4 3 V8 H9",
        power:"M12 2 V11 M6.5 5.5 A8.5 8.5 0 1 0 17.5 5.5",
        grip:"M9 5 h.15 M9 12 h.15 M9 19 h.15 M15 5 h.15 M15 12 h.15 M15 19 h.15",
        pointer:"M2.6 2.3 L21 10.3 L13 13.2 L10.4 21.7 Z"
    })
    Shape {
        width: 24; height: 24
        transformOrigin: Item.TopLeft
        scale: root.width / 24
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: root.ink
            strokeWidth: root.stroke
            fillColor: root.name==="stop" ? root.ink : "transparent"
            capStyle: ShapePath.RoundCap
            joinStyle: ShapePath.RoundJoin
            PathSvg {path: root.paths[root.name] || ""}
        }
    }
}

import QtQuick
import QtQuick.Effects

// Keep contrast close to the foreground, without dimming the rest of the glass.
MultiEffect {
    shadowEnabled: true
    shadowColor: "#f0000000"
    shadowOpacity: 1
    shadowHorizontalOffset: 0
    shadowVerticalOffset: 0.45
    shadowBlur: 0.58
    blurMax: 4
    autoPaddingEnabled: true
}

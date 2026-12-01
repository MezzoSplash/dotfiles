import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Wayland

// Dims every monitor that does not have keyboard focus.
// The layer is click-through, so the mouse still focuses that screen.
Scope {
    id: root
    readonly property real dim: 0.3

    Variants {
        model: Quickshell.screens

        PanelWindow {
            id: win
            required property var modelData
            screen: modelData

            anchors { top: true; bottom: true; left: true; right: true }
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.namespace: "active-screen"
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

            readonly property bool active: {
                var fm = Hyprland.focusedMonitor
                return !fm || fm.name === modelData.name
            }

            visible: !active || veil.opacity > 0.01
            mask: Region { width: 0; height: 0 }

            Rectangle {
                id: veil
                anchors.fill: parent
                color: "black"
                opacity: win.active ? 0 : root.dim
                Behavior on opacity {
                    NumberAnimation { duration: 160; easing.type: Easing.OutQuad }
                }
            }
        }
    }
}

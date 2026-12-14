import QtQuick
import QtQuick.Controls

// 只有图标的小按钮（行尾复制、窄屏工具栏）；positive 时显示成功底色，selected 时显示选中底色
Button {
    id: control
    property string iconName: "copy"
    property string hint: ""
    property bool positive: false
    property bool selected: false
    implicitWidth: 32
    implicitHeight: 32
    padding: 0
    hoverEnabled: true
    opacity: enabled ? 1 : 0.45
    Accessible.name: hint
    ToolTip.visible: hovered && hint !== ""
    ToolTip.text: hint
    ToolTip.delay: 650
    HoverHandler { enabled: control.enabled; cursorShape: Qt.PointingHandCursor }
    background: Rectangle {
        radius: 6
        color: control.positive ? Theme.successSurface : control.selected ? Theme.navigation
             : control.down ? Theme.hover : control.hovered ? Theme.raised : "transparent"
        border.width: control.activeFocus ? 1 : 0
        border.color: Theme.accent
    }
    contentItem: Item {
        Icon { anchors.centerIn: parent; width: 16; height: 16; name: control.iconName }
    }
}

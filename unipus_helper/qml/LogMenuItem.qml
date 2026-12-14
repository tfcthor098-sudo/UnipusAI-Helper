import QtQuick
import QtQuick.Controls

// 暗色菜单项；隐藏时高度归零，动态菜单里不留空行
MenuItem {
    id: item
    property string shortcutText: ""
    implicitHeight: 34
    height: visible ? implicitHeight : 0
    leftPadding: 12
    rightPadding: 12
    hoverEnabled: true
    opacity: enabled ? 1 : 0.45
    background: Rectangle {
        radius: 6
        color: item.highlighted || item.hovered ? Theme.hover : "transparent"
    }
    contentItem: Item {
        implicitWidth: label.implicitWidth + (shortcut.text !== "" ? shortcut.implicitWidth + 24 : 0)
        implicitHeight: label.implicitHeight
        UiText {
            id: label
            anchors.left: parent.left; anchors.right: shortcut.left; anchors.rightMargin: 12
            anchors.verticalCenter: parent.verticalCenter
            text: item.text; font.pixelSize: 13; color: Theme.ink
        }
        UiText {
            id: shortcut
            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
            text: item.shortcutText; font.pixelSize: 12; color: Theme.muted
        }
    }
}

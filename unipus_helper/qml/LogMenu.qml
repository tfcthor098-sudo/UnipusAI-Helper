import QtQuick
import QtQuick.Controls

// 运行日志用的暗色菜单（分裂复制按钮、列表/文本右键菜单共用）
Menu {
    id: menu
    padding: 6
    implicitWidth: 268
    background: Rectangle {
        implicitWidth: 268
        radius: 10
        color: Theme.raised
        border.width: 1
        border.color: Theme.line
    }
}

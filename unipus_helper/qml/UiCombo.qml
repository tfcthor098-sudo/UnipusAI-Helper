import QtQuick
import QtQuick.Controls

// 暗色下拉框：model 为 [{ value, label }]，用 setValue / currentValue 读写。
ComboBox {
    id: combo
    implicitHeight: 36
    textRole: "label"
    valueRole: "value"
    font.family: Theme.fontFamily; font.pixelSize: 13
    function setValue(value, fallback) {
        var index = indexOfValue(String(value === undefined || value === null || value === "" ? fallback : value))
        currentIndex = Math.max(0, index)
    }
    contentItem: UiText {
        leftPadding: 12; rightPadding: combo.indicator.width + 12
        text: combo.displayText; font: combo.font; color: Theme.ink
        verticalAlignment: Text.AlignVCenter
    }
    indicator: UiText {
        x: combo.width - width - 12
        y: combo.topPadding + (combo.availableHeight - height) / 2
        text: "▾"; color: Theme.muted; font.pixelSize: 13
    }
    background: Rectangle {
        radius: 7; color: Theme.canvas
        border.color: combo.activeFocus || combo.popup.visible ? Theme.accent : Theme.line
    }
    delegate: ItemDelegate {
        required property var modelData
        required property int index
        width: combo.width
        highlighted: combo.highlightedIndex === index
        contentItem: UiText { text: modelData.label; color: Theme.ink; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { color: highlighted ? Theme.hover : Theme.surface }
    }
    popup: Popup {
        y: combo.height + 4
        width: combo.width
        padding: 4
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: combo.popup.visible ? combo.delegateModel : null
            currentIndex: combo.highlightedIndex
        }
        background: Rectangle { radius: 8; color: Theme.surface; border.color: Theme.line }
    }
}

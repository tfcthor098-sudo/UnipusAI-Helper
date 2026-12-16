import QtQuick
import QtQuick.Controls

// 运行日志「文本模式」：当前分区的纯文本，可自由划选任意片段。
// 数据通过 fetchText 函数按需拉取；有选区或不在底部时不覆写文本，只提示有新日志。
Item {
    id: pane
    objectName: "logTextPane"
    property var logModel: null
    property var fetchText: null
    property string sectionKey: ""
    property int runKey: -1
    property string emptyText: "本区暂无日志"
    property bool hasPendingUpdates: false
    readonly property alias textArea: textArea
    // 只在滚动位置变化时更新：换行、窗口缩放让内容变高时仍记得「原本在底部」，并继续跟随
    property bool atBottom: true
    signal copySectionRequested()
    signal copyAiBundleRequested()
    signal switchToListRequested()

    function scrollToBottom() {
        pane.atBottom = true
        Qt.callLater(function() { flick.contentY = Math.max(0, flick.contentHeight - flick.height) })
    }
    // force：进入文本模式、切换分区或点击刷新提示时强制同步并回到底部
    function syncText(force) {
        if (!force && (textArea.selectedText.length > 0 || !pane.atBottom)) {
            pane.hasPendingUpdates = true
            return
        }
        var text = typeof pane.fetchText === "function" ? pane.fetchText() : ""
        if (text !== textArea.text) textArea.text = text
        // 光标放到末尾：TextArea 会让光标保持可见，光标留在开头时换行/缩放会把视图拉回顶部
        textArea.cursorPosition = textArea.length
        pane.hasPendingUpdates = false
        pane.scrollToBottom()
    }
    function logsChanged() { if (pane.visible) Qt.callLater(pane.syncText, false) }

    onVisibleChanged: if (visible) syncText(true)
    onSectionKeyChanged: if (visible) { textArea.deselect(); syncText(true) }
    onRunKeyChanged: if (visible) { textArea.deselect(); syncText(true) }
    Connections {
        target: pane.logModel
        function onRowsInserted() { pane.logsChanged() }
        function onRowsRemoved() { pane.logsChanged() }
        function onDataChanged() { pane.logsChanged() }
        function onModelReset() { pane.logsChanged() }
    }

    Flickable {
        id: flick
        anchors.fill: parent
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        onContentYChanged: pane.atBottom = contentY >= contentHeight - height - 2
        onContentHeightChanged: if (pane.atBottom) pane.scrollToBottom()
        onHeightChanged: if (pane.atBottom) pane.scrollToBottom()
        // 用户自己滚回底部且没有选区时，补上积压的新日志
        onAtYEndChanged: if (atYEnd && pane.hasPendingUpdates && textArea.selectedText.length === 0) Qt.callLater(pane.syncText, false)
        TextArea.flickable: TextArea {
            id: textArea
            objectName: "logTextArea"
            readOnly: true
            selectByMouse: true
            persistentSelection: true
            textFormat: TextEdit.PlainText
            wrapMode: TextEdit.Wrap
            color: Theme.ink
            selectionColor: Theme.accentFill
            selectedTextColor: "white"
            font.pixelSize: 13
            font.family: Theme.fontFamily
            renderType: TextEdit.NativeRendering
            leftPadding: 16; rightPadding: 16; topPadding: 12; bottomPadding: 12
            background: null
            onSelectedTextChanged: if (selectedText.length === 0 && pane.hasPendingUpdates && pane.atBottom) pane.syncText(false)
        }
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
    }

    // 右键菜单：只接右键，左键划选交给 TextArea
    MouseArea {
        anchors.fill: flick
        acceptedButtons: Qt.RightButton
        cursorShape: Qt.IBeamCursor
        onPressed: (mouse) => textMenu.popup(pane, mouse.x, mouse.y)
    }

    LogMenu {
        id: textMenu
        objectName: "logTextMenu"
        LogMenuItem {
            objectName: "textMenuCopySelected"
            text: "复制所选文字"; shortcutText: "Ctrl+C"
            enabled: textArea.selectedText.length > 0
            onTriggered: textArea.copy()
        }
        LogMenuItem {
            objectName: "textMenuSelectAll"
            text: "全选本区文本"; shortcutText: "Ctrl+A"
            onTriggered: { textArea.forceActiveFocus(); textArea.selectAll() }
        }
        LogMenuSeparator {}
        LogMenuItem { objectName: "textMenuCopySection"; text: "复制本区日志（带头部信息）"; onTriggered: pane.copySectionRequested() }
        LogMenuItem { objectName: "textMenuCopyAiBundle"; text: "一键复制 AI 排查包"; onTriggered: pane.copyAiBundleRequested() }
        LogMenuItem { objectName: "textMenuSwitchToList"; text: "切回列表模式"; onTriggered: pane.switchToListRequested() }
    }

    UiText {
        visible: textArea.text === ""
        anchors.centerIn: parent
        text: pane.emptyText; font.pixelSize: 14; color: Theme.muted
    }

    ActionButton {
        objectName: "logTextRefreshBanner"
        visible: pane.hasPendingUpdates
        anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 12
        primary: true; iconName: "refresh"
        text: "有新日志 · 点击刷新并回到最新"
        onClicked: { textArea.deselect(); pane.syncText(true) }
    }
}

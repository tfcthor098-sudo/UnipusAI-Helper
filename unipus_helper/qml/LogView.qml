import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ListView {
    id: view
    property var logModel: null
    property bool followTail: true
    property string emptyText: "暂无日志"
    // 切换分区或轮次时清空旧选区
    property string sectionKey: ""
    property int runKey: -1
    // 选区按日志全局唯一 id 记录（不按行号），头部旧日志被上限裁剪后已选行也不会错位
    property var selectedIds: ({})
    property int selectedCount: 0
    property int anchorId: -1
    readonly property int edgeZone: 28
    readonly property bool dragSelecting: selectArea.dragging
    signal copyIncidentRequested(int incidentId)
    signal copySelectionRequested(var logIds)
    signal copyLineRequested(int logId, bool messageOnly)
    signal copyContextRequested(int logId)
    signal copySectionRequested()
    signal copyAiBundleRequested()
    signal copyAllTimelineRequested()
    signal copySelectedMessagesRequested(var logIds)
    signal switchToTextModeRequested()
    signal openLogsFolderRequested()
    // 行尾「复制本行」按钮复制后短暂显示 ✓
    property int lastCopiedLogId: -1
    // 右键菜单针对的行
    property int menuRowId: -1
    property int menuIncidentId: 0
    property bool menuInSelection: false

    function copyLine(logId) {
        copyLineRequested(logId, false)
        lastCopiedLogId = logId
        copiedFeedbackTimer.restart()
    }
    // x/y 为 ListView 坐标。右键点在已选行上保留多选；点在未选行上只针对该行，不改动选区
    function openContextMenu(x, y) {
        var row = rowAt(y, false)
        menuRowId = row >= 0 && logModel ? logModel.idAt(row) : -1
        var item = row >= 0 ? itemAtIndex(row) : null
        menuIncidentId = item && item.incidentId ? item.incidentId : 0
        menuInSelection = menuRowId >= 0 && isSelected(menuRowId) && selectedCount > 0
        contextMenu.popup(view, x, y)
    }

    function followLatest() { if (followTail && count > 0) Qt.callLater(function() { view.positionViewAtEnd() }) }
    function isSelected(logId) { return selectedIds[logId] === true }
    function selectedIdList() {
        var ids = []
        for (var key in selectedIds) if (selectedIds[key] === true) ids.push(Number(key))
        ids.sort(function(a, b) { return a - b })
        return ids
    }
    function assignSelection(ids) {
        var next = {}
        var total = 0
        for (var i = 0; i < ids.length; ++i) {
            if (next[ids[i]] === true) continue
            next[ids[i]] = true
            ++total
        }
        selectedIds = next
        selectedCount = total
    }
    function setSelection(ids) {
        assignSelection(ids)
        // 存在选区时不再追尾，避免新日志把视图拉到底部
        if (selectedCount > 0) followTail = false
    }
    function clearSelection() {
        anchorId = -1
        if (selectedCount === 0) return
        assignSelection([])
        followTail = atYEnd
    }
    function selectAll() {
        if (!logModel || count === 0) return
        setSelection(logModel.allIds())
        anchorId = logModel.idAt(0)
    }
    function copySelection() { if (selectedCount > 0) copySelectionRequested(selectedIdList()) }
    function pruneSelection() {
        if (!logModel) return
        if (anchorId >= 0 && logModel.indexOfId(anchorId) < 0 && !selectArea.dragging) anchorId = -1
        if (selectedCount === 0) return
        var kept = logModel.existingIds(selectedIdList())
        if (kept.length === selectedCount) return
        if (kept.length > 0) assignSelection(kept)
        else clearSelection()
    }
    // y 为 ListView 坐标；clamp 时拖出首行上方取 0、拖出末行下方取 count - 1
    function rowAt(y, clamp) {
        if (count === 0) return -1
        var localY = clamp ? Math.max(0, Math.min(height - 1, y)) : y
        var point = view.mapToItem(view.contentItem, width / 2, localY)
        var row = indexAt(point.x, point.y)
        if (row >= 0 || !clamp) return row
        var first = itemAtIndex(0)
        return first && point.y < first.y ? 0 : count - 1
    }

    model: logModel
    clip: true
    Component.onCompleted: contentItem.z = 1
    boundsBehavior: Flickable.StopAtBounds
    keyNavigationEnabled: false
    spacing: 0
    onCountChanged: followLatest()
    onHeightChanged: followLatest()
    onWidthChanged: followLatest()
    onSectionKeyChanged: clearSelection()
    onRunKeyChanged: clearSelection()
    onMovementStarted: followTail = false
    onMovementEnded: followTail = atYEnd && selectedCount === 0
    onAtYEndChanged: if (atYEnd && !moving && selectedCount === 0 && !selectArea.dragging) followTail = true
    Connections {
        target: view.logModel
        function onRowsRemoved() { view.pruneSelection() }
        function onModelReset() { view.pruneSelection() }
    }
    Keys.onPressed: (event) => {
        if (event.matches(StandardKey.Copy)) {
            if (view.selectedCount > 0) { view.copySelection(); event.accepted = true }
        } else if (event.matches(StandardKey.SelectAll)) {
            view.selectAll(); event.accepted = true
        } else if (event.key === Qt.Key_Escape && view.selectedCount > 0) {
            view.clearSelection(); event.accepted = true
        }
    }

    header: Rectangle {
        width: view.width; height: 36; color: Theme.raised
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16; spacing: 16
            UiText { text: "时间"; font.pixelSize: 13; color: Theme.muted; Layout.preferredWidth: 72 }
            UiText { text: "类型"; font.pixelSize: 13; color: Theme.muted; Layout.preferredWidth: 40 }
            UiText { text: "内容"; font.pixelSize: 13; color: Theme.muted; Layout.fillWidth: true }
        }
    }
    delegate: Rectangle {
        id: logRow
        required property int index
        required property int logId
        required property string time
        required property string level
        required property string message
        required property string source
        required property int incidentId
        readonly property bool selected: view.selectedIds[logId] === true
        readonly property color tone: level === "error" ? Theme.error : level === "warning" ? Theme.warning : level === "success" ? Theme.success : Theme.secondary
        readonly property string levelName: level === "error" ? "错误" : level === "warning" ? "提醒" : level === "success" ? "成功" : "信息"
        readonly property bool isIncident: incidentId > 0
        objectName: "log_" + logId
        width: view.width
        height: Math.max(34, messageColumn.implicitHeight + 12)
        color: selected ? Theme.selection : level === "error" ? Qt.rgba(0.94, 0.67, 0.65, 0.06) : level === "warning" ? Qt.rgba(0.89, 0.75, 0.53, 0.04) : "transparent"
        Rectangle { anchors.fill: parent; color: "transparent"; border.width: 1; border.color: Theme.selectionLine; visible: logRow.selected }
        Rectangle { anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 2; color: logRow.tone; visible: logRow.level === "error" || logRow.level === "warning" }
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine; visible: !logRow.selected }
        // 悬停底纹（HoverHandler 不截留按下与拖动，框选照常）
        Rectangle { anchors.fill: parent; color: Theme.hover; opacity: 0.22; visible: rowHover.hovered && !logRow.selected }
        HoverHandler { id: rowHover }
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 12; anchors.topMargin: 6; anchors.bottomMargin: 6; spacing: 14
            UiText { text: logRow.time; color: Theme.muted; font.family: "Consolas"; font.features: { "tnum": 1 }; font.pixelSize: 12; Layout.alignment: Qt.AlignTop; Layout.preferredWidth: 64; Layout.topMargin: 3 }
            UiText { text: logRow.levelName; color: logRow.tone; font.pixelSize: 13; font.weight: Font.Medium; Layout.alignment: Qt.AlignTop; Layout.preferredWidth: 40; Layout.topMargin: 2 }
            ColumnLayout {
                id: messageColumn
                spacing: 2
                Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.alignment: Qt.AlignTop
                UiText {
                    objectName: "logSource_" + logRow.logId
                    visible: logRow.source !== ""
                    text: "来源：" + logRow.source; color: Theme.muted; font.pixelSize: 12
                }
                // 只读展示，不截留鼠标，整行交给框选层处理
                UiText {
                    objectName: "logMessage_" + logRow.logId
                    text: logRow.message; color: logRow.tone; font.weight: Font.Medium; font.pixelSize: 14
                    textFormat: Text.PlainText; wrapMode: Text.Wrap; elide: Text.ElideNone
                    verticalAlignment: Text.AlignTop
                    Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.alignment: Qt.AlignTop
                    Accessible.name: logRow.levelName + "，" + logRow.message
                }
            }
            // 固定占位，按钮显隐不改变正文宽度；占位本身不接鼠标，未悬停时这里仍可点选/拖选
            Item {
                Layout.preferredWidth: 24; Layout.preferredHeight: 24; Layout.alignment: Qt.AlignTop
                IconButton {
                    id: lineCopy
                    objectName: "copyLine_" + logRow.logId
                    readonly property bool copied: view.lastCopiedLogId === logRow.logId
                    anchors.fill: parent
                    visible: rowHover.hovered || hovered || copied
                    positive: copied; iconName: copied ? "check" : "copy"
                    hint: copied ? "已复制" : "复制本行日志"
                    onClicked: view.copyLine(logRow.logId)
                }
            }
            ActionButton {
                objectName: "copyIncident_" + logRow.incidentId
                visible: logRow.isIncident; text: "复制报告"; iconName: "copy"; implicitHeight: 26
                Layout.alignment: Qt.AlignTop
                hint: "复制这份异常诊断报告，可直接粘贴给 AI 定位原因"
                onClicked: view.copyIncidentRequested(logRow.incidentId)
            }
        }
    }

    // 框选层：叠放在 contentItem 与滚动条下方，「复制报告」按钮与滚动条优先响应。
    // 注意不能用 z: -1——负 z 会排到 ListView 自身之下，按下事件会先被 Flickable 吃掉；
    // 因此框选层 z: 0，把 contentItem 抬到 z: 1、滚动条 z: 2。
    // preventStealing 阻止 Flickable 抢走左键纵向拖动；滚轮事件不处理，仍由列表原生滚动。
    MouseArea {
        id: selectArea
        objectName: "logSelectArea"
        parent: view
        anchors.fill: parent
        z: 0
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        preventStealing: true
        property bool dragging: false
        property real pressX: 0
        property real pressContentY: 0
        property real lastX: 0
        property real lastY: 0
        property int pressRow: -1
        property bool additive: false
        property var baseIds: []

        function beginDrag() {
            dragging = true
            view.followTail = false
            if (pressRow < 0 || !view.logModel || view.logModel.indexOfId(view.anchorId) < 0) {
                var row = view.rowAt(pressContentY - view.contentY, true)
                view.anchorId = view.logModel ? view.logModel.idAt(row) : -1
            }
            updateDrag()
        }
        function updateDrag() {
            if (!view.logModel || view.count === 0) return
            var row = view.rowAt(lastY, true)
            var anchorRow = view.logModel.indexOfId(view.anchorId)
            if (anchorRow < 0) {
                anchorRow = row
                view.anchorId = view.logModel.idAt(row)
            }
            view.setSelection(baseIds.concat(view.logModel.idsBetween(anchorRow, row)))
        }

        onPressed: (mouse) => {
            view.forceActiveFocus()
            if (mouse.button === Qt.RightButton) {
                dragging = false
                view.openContextMenu(mouse.x, mouse.y)
                return
            }
            dragging = false
            pressX = mouse.x; lastX = mouse.x; lastY = mouse.y
            pressContentY = mouse.y + view.contentY
            additive = (mouse.modifiers & Qt.ControlModifier) !== 0
            var shift = (mouse.modifiers & Qt.ShiftModifier) !== 0
            var previous = view.selectedIdList()
            pressRow = view.rowAt(mouse.y, false)
            if (pressRow < 0 || !view.logModel) {
                baseIds = additive || shift ? previous : []
                return
            }
            var id = view.logModel.idAt(pressRow)
            var anchorRow = view.logModel.indexOfId(view.anchorId)
            if (shift && anchorRow >= 0) {
                // Shift：锚点到当前行连选；同时按住 Ctrl 时并入原有选区
                baseIds = additive ? previous : []
                view.setSelection(baseIds.concat(view.logModel.idsBetween(anchorRow, pressRow)))
            } else if (additive) {
                // Ctrl：增减单条，不连续
                var index = previous.indexOf(id)
                if (index >= 0) previous.splice(index, 1)
                else previous.push(id)
                baseIds = previous
                view.anchorId = id
                if (previous.length > 0) view.setSelection(previous)
                else view.clearSelection()
            } else {
                baseIds = []
                view.anchorId = id
                view.setSelection([id])
            }
        }
        onPositionChanged: (mouse) => {
            if (!(mouse.buttons & Qt.LeftButton)) return
            lastX = mouse.x; lastY = mouse.y
            if (!dragging) {
                if (Math.abs(mouse.y - (pressContentY - view.contentY)) < 4) return
                beginDrag()
            } else {
                updateDrag()
            }
        }
        onReleased: (mouse) => {
            if (mouse.button === Qt.RightButton) return
            // 单击空白处清空选择
            if (!dragging && pressRow < 0 && !additive) view.clearSelection()
            dragging = false
        }
        onCanceled: dragging = false
    }

    // 拖到顶部/底部热区时自动滚屏并同步扩展选区
    Timer {
        id: autoScroll
        interval: 16; repeat: true
        running: selectArea.dragging && (selectArea.lastY < view.edgeZone || selectArea.lastY > view.height - view.edgeZone)
        onTriggered: {
            var y = selectArea.lastY
            var depth = y < view.edgeZone ? y - view.edgeZone : y - (view.height - view.edgeZone)
            var step = Math.max(-40, Math.min(40, depth * 0.45))
            if (Math.abs(step) < 2) step = step < 0 ? -2 : 2
            var minY = view.originY
            var maxY = view.originY + Math.max(0, view.contentHeight - view.height)
            view.contentY = Math.max(minY, Math.min(maxY, view.contentY + step))
            selectArea.updateDrag()
        }
    }

    // 拖动时的半透明橡皮筋选框（起点按内容坐标记录，自动滚屏时随内容移动）
    Rectangle {
        objectName: "logRubberBand"
        parent: view
        z: 3
        visible: selectArea.dragging
        readonly property real startY: selectArea.pressContentY - view.contentY
        readonly property real bandTop: Math.max(0, Math.min(startY, selectArea.lastY))
        readonly property real bandBottom: Math.min(view.height, Math.max(startY, selectArea.lastY))
        readonly property real bandLeft: Math.max(0, Math.min(selectArea.pressX, selectArea.lastX))
        readonly property real bandRight: Math.min(view.width, Math.max(selectArea.pressX, selectArea.lastX))
        x: bandLeft; y: bandTop
        width: Math.max(2, bandRight - bandLeft); height: Math.max(0, bandBottom - bandTop)
        radius: 2
        color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.12)
        border.width: 1; border.color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.6)
    }

    Timer { id: copiedFeedbackTimer; interval: 1500; onTriggered: view.lastCopiedLogId = -1 }

    LogMenu {
        id: contextMenu
        objectName: "logContextMenu"
        // 针对选区
        LogMenuItem {
            objectName: "ctxCopySelection"; visible: view.menuInSelection
            text: "复制所选（" + view.selectedCount + " 条）"; shortcutText: "Ctrl+C"
            onTriggered: view.copySelection()
        }
        LogMenuItem {
            objectName: "ctxCopySelectedMessages"; visible: view.menuInSelection
            text: "仅复制所选正文（" + view.selectedCount + " 条）"
            onTriggered: view.copySelectedMessagesRequested(view.selectedIdList())
        }
        LogMenuItem {
            objectName: "ctxClearSelection"; visible: view.menuInSelection
            text: "取消选择"; shortcutText: "Esc"
            onTriggered: view.clearSelection()
        }
        // 针对单行
        LogMenuItem {
            objectName: "ctxCopyIncident"; visible: !view.menuInSelection && view.menuIncidentId > 0
            text: "复制完整异常诊断报告"
            onTriggered: view.copyIncidentRequested(view.menuIncidentId)
        }
        LogMenuItem {
            objectName: "ctxCopyLine"; visible: !view.menuInSelection && view.menuRowId >= 0
            text: "复制本行"
            onTriggered: view.copyLine(view.menuRowId)
        }
        LogMenuItem {
            objectName: "ctxCopyLineMessage"; visible: !view.menuInSelection && view.menuRowId >= 0
            text: "仅复制本行正文"
            onTriggered: view.copyLineRequested(view.menuRowId, true)
        }
        LogMenuItem {
            objectName: "ctxCopyContext"; visible: !view.menuInSelection && view.menuRowId >= 0
            text: "复制前后上下文（±10 条 · 跨分区）"
            onTriggered: view.copyContextRequested(view.menuRowId)
        }
        LogMenuSeparator { visible: view.menuRowId >= 0 }
        // 通用
        LogMenuItem { objectName: "ctxCopySection"; text: "复制本区日志"; onTriggered: view.copySectionRequested() }
        LogMenuItem { objectName: "ctxCopyAiBundle"; text: "一键复制 AI 排查包"; onTriggered: view.copyAiBundleRequested() }
        LogMenuItem { objectName: "ctxCopyAllTimeline"; text: "复制全部分区（时间线）"; onTriggered: view.copyAllTimelineRequested() }
        LogMenuItem { objectName: "ctxSwitchToText"; text: "切换到文本模式（自由划词）"; onTriggered: view.switchToTextModeRequested() }
        LogMenuItem { objectName: "ctxOpenLogsFolder"; text: "打开本地日志目录"; onTriggered: view.openLogsFolderRequested() }
    }

    UiText { visible: view.count === 0; anchors.centerIn: parent; text: view.emptyText; font.pixelSize: 14; color: Theme.muted }
    ScrollBar.vertical: ScrollBar { z: 2; policy: ScrollBar.AsNeeded; onPressedChanged: { if (pressed) view.followTail = false; else view.followTail = view.atYEnd && view.selectedCount === 0 } }
}

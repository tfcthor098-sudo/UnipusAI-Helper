import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 「任务处理」分页：按轮次折叠展示每轮执行的任务，默认折叠；点击轮次行展开具体任务点，
// 支持就地重做低分/跳过任务、本轮只读查分及一键跳转本轮日志。
Item {
    id: root
    objectName: "taskHistoryView"

    property var runs: []
    property bool busy: false
    property bool ready: false
    property bool compact: false
    // 筛选："all" 全部 · "actionable" 含低分或跳过 · "error" 有异常
    property string activeFilter: "all"
    // 已展开的轮次 id 映射（默认全部折叠）
    property var expandedIds: ({})

    signal redoTasksRequested(var taskIds, string actionLabel)
    signal rescoreTasksRequested(var taskIds)
    signal openRunLogsRequested(int runId, bool preferIssue)
    signal goToTasksRequested()

    readonly property var filteredRuns: {
        var list = root.runs || []
        var result = []
        for (var i = 0; i < list.length; ++i) {
            var run = list[i]
            if (root.activeFilter === "actionable" && (run.redoLowCount || 0) === 0 && (run.redoSkippedCount || 0) === 0)
                continue
            if (root.activeFilter === "error" && !run.hasError)
                continue
            result.push(run)
        }
        return result
    }
    readonly property int actionableRunCount: {
        var list = root.runs || []
        var total = 0
        for (var i = 0; i < list.length; ++i)
            if ((list[i].redoLowCount || 0) > 0 || (list[i].redoSkippedCount || 0) > 0) ++total
        return total
    }
    readonly property int errorRunCount: {
        var list = root.runs || []
        var total = 0
        for (var i = 0; i < list.length; ++i)
            if (list[i].hasError) ++total
        return total
    }

    function isExpanded(runId) { return expandedIds[runId] === true }
    function toggleRun(runId) {
        var next = Object.assign({}, expandedIds)
        if (next[runId] === true) delete next[runId]
        else next[runId] = true
        expandedIds = next
    }
    function expandRun(runId) {
        var next = Object.assign({}, expandedIds)
        next[runId] = true
        expandedIds = next
    }
    function setAllExpanded(expand) {
        var next = {}
        if (expand) {
            var list = root.runs || []
            for (var i = 0; i < list.length; ++i) next[list[i].id] = true
        }
        expandedIds = next
    }

    function statusBg(status) {
        if (status === "done") return Theme.successSurface
        if (status === "running") return Theme.navigation
        if (status === "error") return "#5c1f1f"
        if (status === "stopped") return "#4a3a1e"
        return Theme.raised
    }
    function statusFg(status) {
        if (status === "done") return Theme.success
        if (status === "running") return Theme.accent
        if (status === "error") return Theme.error
        if (status === "stopped") return Theme.warning
        return Theme.secondary
    }
    function outcomeBg(outcome) {
        if (outcome === "done" || outcome === "redone" || outcome === "rescore_updated") return Theme.successSurface
        if (outcome === "error" || outcome === "rescore_failed") return "#5c1f1f"
        if (outcome === "filled" || outcome === "skipped" || outcome === "skip_finished") return "#4a3a1e"
        if (outcome === "pending") return Theme.navigation
        return Theme.raised
    }
    function outcomeFg(outcome) {
        if (outcome === "done" || outcome === "redone" || outcome === "rescore_updated") return Theme.success
        if (outcome === "error" || outcome === "rescore_failed") return Theme.error
        if (outcome === "filled" || outcome === "skipped" || outcome === "skip_finished") return Theme.warning
        if (outcome === "pending") return Theme.accent
        return Theme.secondary
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: root.compact ? 10 : 12

        // 顶部筛选与全部展开/折叠栏
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Repeater {
                model: [
                    { key: "all", label: "全部轮次", count: (root.runs || []).length, tone: "" },
                    { key: "actionable", label: "含低分或跳过", count: root.actionableRunCount, tone: "warn" },
                    { key: "error", label: "有异常", count: root.errorRunCount, tone: "error" }
                ]
                Button {
                    id: filterPill
                    required property var modelData
                    readonly property bool selected: root.activeFilter === modelData.key
                    objectName: "taskRunFilter_" + modelData.key
                    implicitWidth: pillText.implicitWidth + 20
                    implicitHeight: 32
                    hoverEnabled: true
                    onClicked: root.activeFilter = modelData.key
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    background: Rectangle {
                        radius: 7
                        color: filterPill.selected ? Theme.navigation : filterPill.hovered ? Theme.hover : "transparent"
                        border.width: filterPill.selected || filterPill.activeFocus ? 1 : 0
                        border.color: filterPill.activeFocus ? Theme.accent : Theme.selectionLine
                    }
                    contentItem: UiText {
                        id: pillText
                        text: filterPill.modelData.label + "  " + filterPill.modelData.count
                        font.pixelSize: 13
                        font.weight: filterPill.selected ? Font.DemiBold : Font.Medium
                        color: filterPill.modelData.tone === "error" && filterPill.modelData.count > 0 ? Theme.error
                             : filterPill.modelData.tone === "warn" && filterPill.modelData.count > 0 ? Theme.warning
                             : filterPill.selected ? Theme.ink : Theme.secondary
                        horizontalAlignment: Text.AlignHCenter
                    }
                }
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "expandAllTaskRuns"
                text: "全部展开"; quiet: true; implicitHeight: 32
                enabled: (root.runs || []).length > 0
                onClicked: root.setAllExpanded(true)
            }
            ActionButton {
                objectName: "collapseAllTaskRuns"
                text: "全部折叠"; quiet: true; implicitHeight: 32
                enabled: (root.runs || []).length > 0
                onClicked: root.setAllExpanded(false)
            }
        }

        // 轮次折叠主表格卡片
        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            color: Theme.surface
            radius: 12
            border.color: Theme.line

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 1
                spacing: 0

                // 表头
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 36
                    color: Theme.raised
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.line }
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 18; anchors.rightMargin: 18; spacing: 12
                        UiText { text: "轮次名称（点击行展开 / 折叠）"; color: Theme.muted; font.pixelSize: 13; Layout.fillWidth: true }
                        UiText { text: "任务数"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 56; horizontalAlignment: Text.AlignHCenter }
                        UiText { text: "处理结果"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 190 }
                        UiText { text: "状态"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 72; horizontalAlignment: Text.AlignHCenter }
                        UiText { text: "快捷操作"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 138; horizontalAlignment: Text.AlignRight }
                    }
                }

                ListView {
                    id: runList
                    objectName: "taskRunsList"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumHeight: 0
                    clip: true
                    model: root.filteredRuns
                    boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                    delegate: Item {
                        id: runItem
                        required property var modelData
                        readonly property int runId: modelData.id
                        readonly property bool expanded: root.expandedIds[runId] === true
                        readonly property var taskItems: modelData.tasks || []
                        objectName: "taskRunGroup_" + runId
                        width: runList.width
                        height: groupColumn.implicitHeight

                        ColumnLayout {
                            id: groupColumn
                            width: parent.width
                            spacing: 0

                            // 折叠态主表格行
                            Rectangle {
                                id: headerBar
                                objectName: "taskRunRow_" + runItem.runId
                                Layout.fillWidth: true
                                implicitHeight: 56
                                color: runItem.expanded ? "#262b34" : rowHover.hovered ? Theme.hover : "transparent"
                                Rectangle { anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 3; color: runItem.modelData.hasError ? Theme.error : Theme.accent; visible: runItem.modelData.hasError || runItem.modelData.status === "running" }
                                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: runItem.expanded ? Theme.line : Theme.subtleLine }
                                HoverHandler { id: rowHover }
                                MouseArea {
                                    objectName: "taskRunToggle_" + runItem.runId
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.toggleRun(runItem.runId)
                                }
                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 18; anchors.rightMargin: 18; spacing: 12
                                    RowLayout {
                                        Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 10
                                        UiText {
                                            text: runItem.expanded ? "▾" : "▸"
                                            color: runItem.expanded ? Theme.accent : Theme.muted
                                            font.pixelSize: 13
                                            Layout.preferredWidth: 14
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                                            UiText {
                                                text: runItem.modelData.title || ""
                                                font.pixelSize: 14; font.weight: Font.DemiBold
                                                Layout.fillWidth: true; Layout.minimumWidth: 0
                                            }
                                            UiText {
                                                text: (runItem.modelData.startedAt || "")
                                                      + (runItem.modelData.endedAt ? " ~ " + runItem.modelData.endedAt : " ~ 进行中…")
                                                      + (runItem.expanded ? " · 点击收起任务点" : " · 点击展开查看具体任务点")
                                                color: Theme.muted; font.pixelSize: 12
                                                font.features: { "tnum": 1 }
                                                Layout.fillWidth: true; Layout.minimumWidth: 0
                                            }
                                        }
                                    }
                                    UiText {
                                        text: (runItem.modelData.taskCount || 0) + " 项"
                                        color: Theme.secondary; font.pixelSize: 13
                                        font.features: { "tnum": 1 }
                                        Layout.preferredWidth: 56; horizontalAlignment: Text.AlignHCenter
                                    }
                                    UiText {
                                        text: runItem.modelData.summaryText || ""
                                        color: runItem.modelData.hasError ? Theme.error
                                             : (runItem.modelData.redoLowCount || 0) > 0 || (runItem.modelData.redoSkippedCount || 0) > 0 ? Theme.warning
                                             : Theme.secondary
                                        font.pixelSize: 13
                                        Layout.preferredWidth: 190
                                    }
                                    Rectangle {
                                        Layout.preferredWidth: 72; Layout.preferredHeight: 24; radius: 6
                                        color: root.statusBg(runItem.modelData.status)
                                        UiText {
                                            anchors.centerIn: parent
                                            text: runItem.modelData.statusLabel || ""
                                            color: root.statusFg(runItem.modelData.status)
                                            font.pixelSize: 12
                                        }
                                    }
                                    RowLayout {
                                        Layout.preferredWidth: 138; spacing: 6
                                        Item { Layout.fillWidth: true }
                                        ActionButton {
                                            objectName: "runRescore_" + runItem.runId
                                            text: "查分"; implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                            enabled: root.ready && !root.busy && (runItem.modelData.rescoreCount || 0) > 0
                                            hint: "只读核对本轮所有计分任务的最新分数"
                                            onClicked: root.rescoreTasksRequested(runItem.modelData.rescoreIds || [])
                                        }
                                        ActionButton {
                                            objectName: "runOpenLog_" + runItem.runId
                                            text: runItem.modelData.hasError ? "看报错" : "看日志"
                                            accented: !runItem.modelData.hasError
                                            destructive: !!runItem.modelData.hasError
                                            implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                            hint: "跳转到「运行日志」并展开本轮日志"
                                            onClicked: root.openRunLogsRequested(runItem.runId, !!runItem.modelData.hasError)
                                        }
                                    }
                                }
                            }

                            // 展开后的任务点明细面板
                            Rectangle {
                                objectName: "taskRunDetail_" + runItem.runId
                                visible: runItem.expanded
                                Layout.fillWidth: true
                                implicitHeight: detailColumn.implicitHeight
                                color: Theme.canvas
                                Rectangle { anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 2; color: Theme.accent }
                                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.line }

                                ColumnLayout {
                                    id: detailColumn
                                    width: parent.width
                                    spacing: 0

                                    // 本轮批量操作条
                                    Rectangle {
                                        Layout.fillWidth: true
                                        implicitHeight: 44
                                        color: "#1c1d21"
                                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
                                        RowLayout {
                                            anchors.fill: parent
                                            anchors.leftMargin: 42; anchors.rightMargin: 18; spacing: 8
                                            ActionButton {
                                                objectName: "runRedoLow_" + runItem.runId
                                                text: "重做低分（" + (runItem.modelData.redoLowCount || 0) + " 项）"
                                                destructive: (runItem.modelData.redoLowCount || 0) > 0
                                                implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                                enabled: root.ready && !root.busy && (runItem.modelData.redoLowCount || 0) > 0
                                                hint: "对本轮中分数低于达标线且支持重做的任务开启新一轮重做处理"
                                                onClicked: root.redoTasksRequested(runItem.modelData.redoLowIds || [], "重做处理")
                                            }
                                            ActionButton {
                                                objectName: "runRedoSkipped_" + runItem.runId
                                                text: "重做跳过/未完成（" + (runItem.modelData.redoSkippedCount || 0) + " 项）"
                                                accented: (runItem.modelData.redoSkippedCount || 0) > 0
                                                implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                                enabled: root.ready && !root.busy && (runItem.modelData.redoSkippedCount || 0) > 0
                                                hint: "对本轮中已跳过、未处理或失败的任务发起重做"
                                                onClicked: root.redoTasksRequested(runItem.modelData.redoSkippedIds || [], "重做处理")
                                            }
                                            ActionButton {
                                                objectName: "runRescoreAll_" + runItem.runId
                                                text: "本轮查分（" + (runItem.modelData.rescoreCount || 0) + " 项）"
                                                implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                                enabled: root.ready && !root.busy && (runItem.modelData.rescoreCount || 0) > 0
                                                onClicked: root.rescoreTasksRequested(runItem.modelData.rescoreIds || [])
                                            }
                                            Item { Layout.fillWidth: true }
                                            UiText {
                                                visible: runItem.modelData.errorMessage !== ""
                                                text: "中断原因：" + (runItem.modelData.errorMessage || "")
                                                color: Theme.error; font.pixelSize: 12
                                                Layout.maximumWidth: 320
                                            }
                                        }
                                    }

                                    // 逐项任务点明细
                                    Repeater {
                                        model: runItem.taskItems
                                        Rectangle {
                                            id: taskDetailRow
                                            required property int index
                                            required property var modelData
                                            objectName: "taskRunItem_" + runItem.runId + "_" + index
                                            Layout.fillWidth: true
                                            implicitHeight: Math.max(48, taskInfoCol.implicitHeight + 18)
                                            color: detailHover.hovered ? Qt.rgba(1, 1, 1, 0.03) : "transparent"
                                            HoverHandler { id: detailHover }
                                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: "#232327"; visible: taskDetailRow.index < runItem.taskItems.length - 1 }
                                            RowLayout {
                                                anchors.fill: parent
                                                anchors.leftMargin: 42; anchors.rightMargin: 18; anchors.topMargin: 8; anchors.bottomMargin: 8; spacing: 12
                                                ColumnLayout {
                                                    id: taskInfoCol
                                                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                                                    UiText {
                                                        text: (taskDetailRow.modelData.unit || "") + " / " + (taskDetailRow.modelData.section || "")
                                                        color: Theme.muted; font.pixelSize: 12
                                                        Layout.fillWidth: true; Layout.minimumWidth: 0
                                                    }
                                                    UiText {
                                                        text: taskDetailRow.modelData.title || ""
                                                        color: Theme.ink; font.pixelSize: 14; font.weight: Font.Medium
                                                        Layout.fillWidth: true; Layout.minimumWidth: 0
                                                    }
                                                    UiText {
                                                        visible: (taskDetailRow.modelData.detail || "") !== "" || (taskDetailRow.modelData.redoHint || "") !== ""
                                                        text: taskDetailRow.modelData.detail || taskDetailRow.modelData.redoHint || ""
                                                        color: taskDetailRow.modelData.outcome === "error" || taskDetailRow.modelData.scoreAbnormal ? Theme.error : Theme.warning
                                                        font.pixelSize: 12
                                                        wrapMode: Text.Wrap; elide: Text.ElideNone
                                                        Layout.fillWidth: true; Layout.minimumWidth: 0
                                                    }
                                                }
                                                Rectangle {
                                                    Layout.preferredWidth: 86; Layout.preferredHeight: 24; radius: 6
                                                    color: root.outcomeBg(taskDetailRow.modelData.outcome)
                                                    UiText {
                                                        anchors.centerIn: parent
                                                        text: taskDetailRow.modelData.outcomeLabel || ""
                                                        color: root.outcomeFg(taskDetailRow.modelData.outcome)
                                                        font.pixelSize: 12
                                                    }
                                                }
                                                Rectangle {
                                                    Layout.preferredWidth: 94; Layout.preferredHeight: 24; radius: 6
                                                    color: !taskDetailRow.modelData.hasScore ? Theme.raised
                                                         : taskDetailRow.modelData.scoreAbnormal ? "#5c1f1f" : Theme.successSurface
                                                    UiText {
                                                        anchors.centerIn: parent
                                                        text: taskDetailRow.modelData.scoreText || "暂无分数"
                                                        color: !taskDetailRow.modelData.hasScore ? Theme.muted
                                                             : taskDetailRow.modelData.scoreAbnormal ? Theme.error : Theme.success
                                                        font.pixelSize: 12; font.features: { "tnum": 1 }
                                                    }
                                                }
                                                RowLayout {
                                                    Layout.preferredWidth: 138; spacing: 6
                                                    Item { Layout.fillWidth: true }
                                                    ActionButton {
                                                        objectName: "taskRunRedo_" + runItem.runId + "_" + taskDetailRow.index
                                                        visible: !!taskDetailRow.modelData.canRedo
                                                        text: taskDetailRow.modelData.redoKind === "low_score" ? "重做低分" : "重做"
                                                        destructive: taskDetailRow.modelData.redoKind === "low_score"
                                                        accented: taskDetailRow.modelData.redoKind === "skipped"
                                                        implicitHeight: 26; leftPadding: 9; rightPadding: 9
                                                        enabled: root.ready && !root.busy
                                                        hint: taskDetailRow.modelData.redoHint || "对这一项单独发起重做处理"
                                                        onClicked: root.redoTasksRequested([taskDetailRow.modelData.resolvedTaskId], "重做处理")
                                                    }
                                                    ActionButton {
                                                        objectName: "taskRunRescore_" + runItem.runId + "_" + taskDetailRow.index
                                                        visible: !!taskDetailRow.modelData.canRescore
                                                        text: "查分"
                                                        implicitHeight: 26; leftPadding: 9; rightPadding: 9
                                                        enabled: root.ready && !root.busy
                                                        hint: "只读核对这一项的最新分数"
                                                        onClicked: root.rescoreTasksRequested([taskDetailRow.modelData.resolvedTaskId])
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    // 无任务明细时（如「处理当前页」）
                                    UiText {
                                        visible: runItem.taskItems.length === 0
                                        text: "本轮为「" + (runItem.modelData.actionName || "快捷处理") + "」，无逐项任务列表；可点击右上角「看日志」查看详细记录。"
                                        color: Theme.muted; font.pixelSize: 13
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 42; Layout.rightMargin: 18; Layout.topMargin: 12; Layout.bottomMargin: 12
                                    }
                                }
                            }
                        }
                    }

                    // 空状态
                    ColumnLayout {
                        anchors.centerIn: parent
                        width: Math.min(420, parent.width - 64)
                        spacing: 12
                        visible: runList.count === 0
                        UiText {
                            text: (root.runs || []).length === 0 ? "还没有任务处理记录" : "当前筛选条件下没有轮次"
                            font.pixelSize: 18; font.weight: Font.Medium
                            Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter
                        }
                        UiText {
                            text: (root.runs || []).length === 0
                                  ? "在「课程任务」中选择任务并开始处理后，每轮记录会按时间自动命名并折叠显示在这里。"
                                  : "试试切换到「全部轮次」查看所有历史处理记录。"
                            color: Theme.muted; font.pixelSize: 13; wrapMode: Text.Wrap
                            Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter
                        }
                        ActionButton {
                            objectName: "taskRunsGoToTasks"
                            visible: (root.runs || []).length === 0
                            Layout.alignment: Qt.AlignHCenter
                            text: "前往课程任务"; iconName: "list"; primary: true
                            onClicked: root.goToTasksRequested()
                        }
                    }
                }
            }
        }
    }
}

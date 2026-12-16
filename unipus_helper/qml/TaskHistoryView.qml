import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 「任务处理」分页：左右分栏。左侧窄栏选轮次（2 行摘要 + 状态点），右侧全高展示该轮任务点明细；
// 重做/查分按钮只在有对应任务时出现，并可一键跳转本轮日志。不引用全局上下文，便于独立编译。
Item {
    id: root
    objectName: "taskHistoryView"

    property var runs: []
    property bool busy: false
    property bool ready: false
    property bool compact: false
    // 筛选："all" 全部 · "actionable" 含低分或跳过 · "error" 有异常
    property string activeFilter: "all"
    // 当前选中的轮次 id；-1 表示跟随最新一轮
    property int selectedRunId: -1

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
    readonly property int actionableRunCount: (root.runs || []).filter(r => (r.redoLowCount || 0) > 0 || (r.redoSkippedCount || 0) > 0).length
    readonly property int errorRunCount: (root.runs || []).filter(r => !!r.hasError).length
    // 选中轮次：显式选中且仍在列表里时用它，否则默认最新一轮
    readonly property var selectedRun: {
        var list = root.filteredRuns
        for (var i = 0; i < list.length; ++i)
            if (list[i].id === root.selectedRunId) return list[i]
        return list.length > 0 ? list[0] : null
    }
    readonly property var detailTasks: selectedRun ? (selectedRun.tasks || []) : []

    function selectRun(runId) {
        root.selectedRunId = runId
        if (!root.filteredRuns.some(r => r.id === runId)) root.activeFilter = "all"
    }
    // 兼容旧名：托盘通知、完成横幅与运行日志的「查看本轮任务点」都调用 expandRun
    function expandRun(runId) { selectRun(runId) }

    function statusColor(status) {
        if (status === "done") return Theme.success
        if (status === "running") return Theme.accent
        if (status === "error") return Theme.error
        if (status === "stopped") return Theme.warning
        return Theme.muted
    }
    function statusSurface(status) {
        if (status === "done") return Theme.successSurface
        if (status === "running") return Theme.navigation
        if (status === "error") return Theme.errorSurface
        if (status === "stopped") return Theme.warningSurface
        return Theme.raised
    }
    function outcomeColor(outcome) {
        if (outcome === "done" || outcome === "redone" || outcome === "rescore_updated") return Theme.success
        if (outcome === "error" || outcome === "rescore_failed") return Theme.error
        if (outcome === "filled" || outcome === "skipped" || outcome === "skip_finished") return Theme.warning
        if (outcome === "pending") return Theme.accent
        return Theme.muted
    }

    RowLayout {
        anchors.fill: parent
        spacing: 12

        // ---- 左侧：轮次列表 ----
        Rectangle {
            Layout.preferredWidth: root.compact ? 236 : 276
            Layout.fillHeight: true; Layout.minimumHeight: 0
            color: Theme.surface; radius: 10; border.color: Theme.subtleLine
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 1; spacing: 0
                RowLayout {
                    Layout.fillWidth: true; Layout.preferredHeight: 44
                    Layout.leftMargin: 10; Layout.rightMargin: 10; spacing: 2
                    Repeater {
                        model: [
                            { key: "all", label: "全部", count: (root.runs || []).length, tone: "" },
                            { key: "actionable", label: "待重做", count: root.actionableRunCount, tone: "warn" },
                            { key: "error", label: "异常", count: root.errorRunCount, tone: "error" }
                        ]
                        Button {
                            id: filterPill
                            required property var modelData
                            readonly property bool selected: root.activeFilter === modelData.key
                            objectName: "taskRunFilter_" + modelData.key
                            implicitWidth: pillText.implicitWidth + 16; implicitHeight: 28
                            hoverEnabled: true
                            onClicked: root.activeFilter = modelData.key
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            background: Rectangle {
                                radius: 6
                                color: filterPill.selected ? Theme.navigation : filterPill.hovered ? Theme.hover : "transparent"
                                border.width: filterPill.activeFocus ? 1 : 0; border.color: Theme.accent
                            }
                            contentItem: UiText {
                                id: pillText
                                text: filterPill.modelData.label + " " + filterPill.modelData.count
                                font.pixelSize: 12; font.weight: filterPill.selected ? Font.DemiBold : Font.Medium
                                color: filterPill.modelData.tone === "error" && filterPill.modelData.count > 0 ? Theme.error
                                     : filterPill.modelData.tone === "warn" && filterPill.modelData.count > 0 ? Theme.warning
                                     : filterPill.selected ? Theme.ink : Theme.secondary
                                horizontalAlignment: Text.AlignHCenter
                            }
                        }
                    }
                    Item { Layout.fillWidth: true }
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.subtleLine }
                ListView {
                    id: runList
                    objectName: "taskRunsList"
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                    clip: true; model: root.filteredRuns
                    boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    delegate: Rectangle {
                        id: runItem
                        required property var modelData
                        readonly property int runId: modelData.id
                        readonly property bool current: root.selectedRun !== null && root.selectedRun.id === runId
                        objectName: "taskRunRow_" + runId
                        width: runList.width; height: 58
                        color: current ? Theme.selection : runHover.hovered ? Theme.hover : "transparent"
                        HoverHandler { id: runHover }
                        Rectangle { visible: runItem.current; width: 3; height: parent.height; color: Theme.accent }
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
                        MouseArea {
                            objectName: "taskRunToggle_" + runItem.runId
                            anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                            onClicked: root.selectRun(runItem.runId)
                        }
                        ColumnLayout {
                            anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 12
                            anchors.topMargin: 9; anchors.bottomMargin: 9; spacing: 3
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                Rectangle { width: 7; height: 7; radius: 4; color: root.statusColor(runItem.modelData.status) }
                                UiText {
                                    text: runItem.modelData.title || ""
                                    font.pixelSize: 13; font.weight: runItem.current ? Font.DemiBold : Font.Medium
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                }
                                UiText {
                                    text: (runItem.modelData.taskCount || 0) + " 项"
                                    color: Theme.muted; font.pixelSize: 12; font.features: { "tnum": 1 }
                                }
                            }
                            RowLayout {
                                Layout.fillWidth: true; Layout.leftMargin: 15; spacing: 8
                                UiText {
                                    text: runItem.modelData.summaryText || runItem.modelData.statusLabel || ""
                                    color: runItem.modelData.hasError ? Theme.error
                                         : (runItem.modelData.redoLowCount || 0) > 0 || (runItem.modelData.redoSkippedCount || 0) > 0 ? Theme.warning
                                         : Theme.muted
                                    font.pixelSize: 12; Layout.fillWidth: true; Layout.minimumWidth: 0
                                }
                                UiText {
                                    text: (runItem.modelData.startedAt || "").slice(-8)
                                    color: Theme.muted; font.pixelSize: 11; font.features: { "tnum": 1 }
                                }
                            }
                        }
                    }
                    UiText {
                        anchors.centerIn: parent; width: parent.width - 32
                        visible: runList.count === 0 && (root.runs || []).length > 0
                        text: "当前筛选下没有轮次"; color: Theme.muted; font.pixelSize: 13
                        horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                    }
                }
            }
        }

        // ---- 右侧：轮次明细 ----
        Rectangle {
            objectName: "taskRunDetailPane"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumWidth: 0; Layout.minimumHeight: 0
            color: Theme.surface; radius: 10; border.color: Theme.subtleLine; clip: true

            ColumnLayout {
                anchors.fill: parent; anchors.margins: 1; spacing: 0
                visible: root.selectedRun !== null

                // 头部：标题、状态、时间与按需出现的操作
                Item {
                    Layout.fillWidth: true
                    Layout.preferredHeight: headerFlow.implicitHeight + 24
                    Flow {
                        id: headerFlow
                        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 18; anchors.rightMargin: 14; spacing: 8
                        ColumnLayout {
                            width: Math.max(220, headerFlow.width - actionRow.implicitWidth - 12); spacing: 3
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                UiText {
                                    objectName: "taskRunDetailTitle"
                                    text: root.selectedRun ? (root.selectedRun.title || "") : ""
                                    font.pixelSize: 15; font.weight: Font.DemiBold
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                }
                                Rectangle {
                                    implicitWidth: statusLabel.implicitWidth + 14; implicitHeight: 20; radius: 10
                                    color: root.statusSurface(root.selectedRun ? root.selectedRun.status : "")
                                    UiText {
                                        id: statusLabel; anchors.centerIn: parent
                                        text: root.selectedRun ? (root.selectedRun.statusLabel || "") : ""
                                        color: root.statusColor(root.selectedRun ? root.selectedRun.status : "")
                                        font.pixelSize: 11
                                    }
                                }
                            }
                            UiText {
                                text: root.selectedRun
                                      ? (root.selectedRun.startedAt || "") + (root.selectedRun.endedAt ? " ~ " + root.selectedRun.endedAt : " ~ 进行中…")
                                        + (root.selectedRun.summaryText ? " · " + root.selectedRun.summaryText : "")
                                      : ""
                                color: Theme.muted; font.pixelSize: 12; font.features: { "tnum": 1 }
                                Layout.fillWidth: true; Layout.minimumWidth: 0
                            }
                        }
                        Row {
                            id: actionRow; spacing: 6
                            readonly property var run: root.selectedRun || ({})
                            readonly property int rid: run.id || 0
                            ActionButton {
                                objectName: "runRedoLow_" + actionRow.rid
                                visible: (actionRow.run.redoLowCount || 0) > 0
                                text: "重做低分 " + (actionRow.run.redoLowCount || 0)
                                destructive: true; implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                enabled: root.ready && !root.busy
                                hint: "对本轮中分数低于达标线且支持重做的任务开启新一轮重做处理"
                                onClicked: root.redoTasksRequested(actionRow.run.redoLowIds || [], "重做处理")
                            }
                            ActionButton {
                                objectName: "runRedoSkipped_" + actionRow.rid
                                visible: (actionRow.run.redoSkippedCount || 0) > 0
                                text: "重做跳过/未完成 " + (actionRow.run.redoSkippedCount || 0)
                                accented: true; implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                enabled: root.ready && !root.busy
                                hint: "对本轮中已跳过、未处理或失败的任务发起重做"
                                onClicked: root.redoTasksRequested(actionRow.run.redoSkippedIds || [], "重做处理")
                            }
                            ActionButton {
                                objectName: "runRescoreAll_" + actionRow.rid
                                visible: (actionRow.run.rescoreCount || 0) > 0
                                text: "本轮查分"; quiet: true; implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                enabled: root.ready && !root.busy
                                hint: "只读核对本轮 " + (actionRow.run.rescoreCount || 0) + " 项计分任务的最新分数"
                                onClicked: root.rescoreTasksRequested(actionRow.run.rescoreIds || [])
                            }
                            ActionButton {
                                objectName: "runOpenLog_" + actionRow.rid
                                text: actionRow.run.hasError ? "查看报错日志" : "查看本轮日志"
                                destructive: !!actionRow.run.hasError; accented: !actionRow.run.hasError; quiet: true
                                iconName: "logs"; implicitHeight: 28; leftPadding: 10; rightPadding: 10
                                hint: "跳转到「运行日志」并显示本轮日志"
                                onClicked: root.openRunLogsRequested(actionRow.rid, !!actionRow.run.hasError)
                            }
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.subtleLine }
                Rectangle {
                    objectName: "taskRunError"
                    visible: !!root.selectedRun && (root.selectedRun.errorMessage || "") !== ""
                    Layout.fillWidth: true; implicitHeight: errorText.implicitHeight + 16
                    color: Theme.errorSurface
                    UiText {
                        id: errorText
                        anchors.fill: parent; anchors.leftMargin: 18; anchors.rightMargin: 18; anchors.topMargin: 8
                        text: "中断原因：" + (root.selectedRun ? (root.selectedRun.errorMessage || "") : "")
                        color: Theme.error; font.pixelSize: 12; wrapMode: Text.Wrap; elide: Text.ElideNone
                    }
                }

                // 任务点明细
                ListView {
                    id: detailList
                    objectName: "taskRunDetail_" + (root.selectedRun ? root.selectedRun.id : 0)
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                    clip: true; model: root.detailTasks
                    boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    delegate: Rectangle {
                        id: taskDetailRow
                        required property int index
                        required property var modelData
                        readonly property int rid: root.selectedRun ? root.selectedRun.id : 0
                        objectName: "taskRunItem_" + rid + "_" + index
                        width: detailList.width
                        height: Math.max(48, taskInfoCol.implicitHeight + 18)
                        color: detailHover.hovered ? Theme.hover : "transparent"
                        HoverHandler { id: detailHover }
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 18; anchors.rightMargin: 14
                            anchors.topMargin: 8; anchors.bottomMargin: 8; spacing: 12
                            ColumnLayout {
                                id: taskInfoCol
                                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                                UiText {
                                    text: (taskDetailRow.modelData.unit || "") + " / " + (taskDetailRow.modelData.section || "")
                                    color: Theme.muted; font.pixelSize: 11
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                }
                                UiText {
                                    text: taskDetailRow.modelData.title || ""
                                    color: Theme.ink; font.pixelSize: 13; font.weight: Font.Medium
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                }
                                UiText {
                                    visible: (taskDetailRow.modelData.detail || "") !== "" || (taskDetailRow.modelData.redoHint || "") !== ""
                                    text: taskDetailRow.modelData.detail || taskDetailRow.modelData.redoHint || ""
                                    color: taskDetailRow.modelData.outcome === "error" || taskDetailRow.modelData.scoreAbnormal ? Theme.error : Theme.warning
                                    font.pixelSize: 12; wrapMode: Text.Wrap; elide: Text.ElideNone
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                }
                            }
                            RowLayout {
                                Layout.preferredWidth: root.compact ? 84 : 96; spacing: 6
                                Rectangle { width: 6; height: 6; radius: 3; color: root.outcomeColor(taskDetailRow.modelData.outcome) }
                                UiText {
                                    text: taskDetailRow.modelData.outcomeLabel || ""
                                    color: root.outcomeColor(taskDetailRow.modelData.outcome); font.pixelSize: 12
                                    Layout.fillWidth: true
                                }
                            }
                            UiText {
                                Layout.preferredWidth: 64; horizontalAlignment: Text.AlignRight
                                text: taskDetailRow.modelData.scoreText || "—"
                                color: !taskDetailRow.modelData.hasScore ? Theme.muted
                                     : taskDetailRow.modelData.scoreAbnormal ? Theme.error : Theme.success
                                font.pixelSize: 13; font.features: { "tnum": 1 }
                            }
                            Row {
                                Layout.preferredWidth: 112; layoutDirection: Qt.RightToLeft; spacing: 4
                                ActionButton {
                                    objectName: "taskRunRescore_" + taskDetailRow.rid + "_" + taskDetailRow.index
                                    visible: !!taskDetailRow.modelData.canRescore
                                    text: "查分"; quiet: true
                                    implicitHeight: 26; leftPadding: 8; rightPadding: 8
                                    enabled: root.ready && !root.busy
                                    hint: "只读核对这一项的最新分数"
                                    onClicked: root.rescoreTasksRequested([taskDetailRow.modelData.resolvedTaskId])
                                }
                                ActionButton {
                                    objectName: "taskRunRedo_" + taskDetailRow.rid + "_" + taskDetailRow.index
                                    visible: !!taskDetailRow.modelData.canRedo
                                    text: taskDetailRow.modelData.redoKind === "low_score" ? "重做低分" : "重做"
                                    destructive: taskDetailRow.modelData.redoKind === "low_score"
                                    accented: taskDetailRow.modelData.redoKind === "skipped"; quiet: true
                                    implicitHeight: 26; leftPadding: 8; rightPadding: 8
                                    enabled: root.ready && !root.busy
                                    hint: taskDetailRow.modelData.redoHint || "对这一项单独发起重做处理"
                                    onClicked: root.redoTasksRequested([taskDetailRow.modelData.resolvedTaskId], "重做处理")
                                }
                            }
                        }
                    }
                    UiText {
                        anchors.centerIn: parent; width: Math.min(420, parent.width - 48)
                        visible: detailList.count === 0
                        text: "本轮为「" + (root.selectedRun ? (root.selectedRun.actionName || "快捷处理") : "") + "」，没有逐项任务列表；可点击右上角查看本轮日志。"
                        color: Theme.muted; font.pixelSize: 13; wrapMode: Text.Wrap
                        horizontalAlignment: Text.AlignHCenter
                    }
                }
            }

            // 空状态
            ColumnLayout {
                anchors.centerIn: parent
                width: Math.min(420, parent.width - 64); spacing: 12
                visible: root.selectedRun === null
                UiText {
                    text: (root.runs || []).length === 0 ? "还没有任务处理记录" : "当前筛选条件下没有轮次"
                    font.pixelSize: 17; font.weight: Font.Medium
                    Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter
                }
                UiText {
                    text: (root.runs || []).length === 0
                          ? "在「课程任务」中选择任务并开始处理后，每轮记录会按时间自动命名并显示在这里。"
                          : "切换到左上角「全部」查看所有历史处理记录。"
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

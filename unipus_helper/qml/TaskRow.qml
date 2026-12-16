import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: row
    required property int index
    required property string taskId
    required property string title
    required property string status
    required property string statusName
    required property bool chosen
    required property bool isRequired
    required property var scored
    required property string sectionHeader
    required property bool selectable
    required property string scoreText
    required property string scoreHint
    required property bool hasScore
    required property bool scoreAbnormal
    required property var questionDetails
    required property bool inActiveRound
    required property bool queuedNext
    property bool editable: true
    // 处理进行中：勾选表示「下一轮」，本轮任务锁定不可再选
    property bool queueMode: false
    signal questionDetailsRequested(string taskId)
    readonly property int questionCount: questionDetails ? questionDetails.length : 0
    readonly property int completedQuestionCount: questionCount ? questionDetails.filter(question => question.status === "done").length : 0
    readonly property int sectionHeight: sectionHeader ? 30 : 0
    readonly property int bodyHeight: questionCount ? 52 : 44
    readonly property color statusColor: row.inActiveRound ? Theme.accent
        : row.status === "done" ? (row.scoreAbnormal ? Theme.error : Theme.success)
        : row.status === "doing" ? Theme.accent : Theme.muted
    height: sectionHeight + bodyHeight

    function toggleSelection(keyboard) {
        if (!row.editable || !row.selectable) return
        row.ListView.view.currentIndex = row.index
        if (keyboard || !taskControl.activeFocus)
            taskControl.forceActiveFocus(keyboard ? Qt.TabFocusReason : Qt.MouseFocusReason)
        workbench.selectTask(row.taskId, !row.chosen)
    }

    function focusTask() { taskControl.forceActiveFocus(Qt.TabFocusReason) }
    function focusIndex(targetIndex) {
        const view = row.ListView.view
        const next = Math.max(0, Math.min(view.count - 1, targetIndex))
        view.currentIndex = next
        view.positionViewAtIndex(next, ListView.Contain)
        Qt.callLater(function() {
            const target = view.itemAtIndex(next)
            if (target) target.focusTask()
        })
    }

    function moveFocus(step) { focusIndex(row.index + step) }

    Rectangle {
        width: parent.width; height: 30; visible: row.sectionHeader !== ""
        color: Theme.canvas
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
        UiText {
            id: sectionTitle; x: 20; height: parent.height; width: parent.width - 40
            text: row.sectionHeader; color: Theme.muted; font.pixelSize: 12; font.weight: Font.Medium
        }
        HoverHandler { id: sectionHover }
        ToolTip.visible: sectionHover.hovered && sectionTitle.truncated
        ToolTip.text: row.sectionHeader
        ToolTip.delay: 650
    }
    ItemDelegate {
        id: taskControl
        objectName: "task_" + row.taskId
        anchors.fill: parent; anchors.topMargin: row.sectionHeight
        enabled: row.editable; hoverEnabled: true
        checkable: false; checked: row.chosen
        focusPolicy: Qt.StrongFocus
        leftPadding: 20; rightPadding: 20; topPadding: 0; bottomPadding: 0
        Accessible.role: Accessible.CheckBox
        Accessible.name: row.title + "，" + (row.isRequired ? "必修" : "选修") + "，" + row.statusName + "，" + row.scoreText
        Accessible.checkable: true
        Accessible.checked: row.chosen
        Accessible.onPressAction: row.toggleSelection(false)
        Accessible.onToggleAction: row.toggleSelection(false)
        Accessible.description: row.selectable ? (row.queueMode ? "点击整行加入或移出下一轮" : "点击整行或按空格勾选任务") : row.lockReason
        onClicked: row.toggleSelection(false)
        Keys.onSpacePressed: row.toggleSelection(true)
        Keys.onReturnPressed: row.toggleSelection(true)
        Keys.onEnterPressed: row.toggleSelection(true)
        Keys.onPressed: function(event) {
            if (event.key === Qt.Key_Home || event.key === Qt.Key_End) {
                row.focusIndex(event.key === Qt.Key_Home ? 0 : row.ListView.view.count - 1)
                event.accepted = true
            } else if (event.key === Qt.Key_A && (event.modifiers & Qt.ControlModifier)) {
                workbench.selectVisible("all")
                event.accepted = true
            }
        }
        Keys.onUpPressed: row.moveFocus(-1)
        Keys.onDownPressed: row.moveFocus(1)
        background: Rectangle {
            radius: 6
            color: row.queuedNext ? (taskControl.hovered ? Qt.lighter(Theme.queueSurface, 1.15) : Theme.queueSurface)
                 : taskControl.down && row.selectable ? Theme.selectionHover
                 : row.chosen ? (taskControl.hovered ? Theme.selectionHover : Theme.selection)
                 : taskControl.hovered ? Theme.raised : "transparent"
            border.width: taskControl.visualFocus ? 1 : 0
            border.color: Theme.accent
            Rectangle { visible: row.inActiveRound || row.queuedNext; width: 2; height: parent.height; color: row.queuedNext ? Theme.queue : Theme.accent }
        }
        HoverHandler { enabled: row.editable; cursorShape: row.selectable ? Qt.PointingHandCursor : Qt.ForbiddenCursor }
        contentItem: RowLayout {
            spacing: 14
            CheckIndicator {
                objectName: "taskCheck_" + row.taskId
                Layout.preferredWidth: 16; Layout.preferredHeight: 16
                checkState: row.chosen ? Qt.Checked : Qt.Unchecked
                opacity: row.selectable ? 1 : 0.35
                highlighted: row.selectable && (taskControl.hovered || taskControl.visualFocus)
            }
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 1
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    UiText {
                        id: taskTitle
                        text: row.title; Layout.fillWidth: true; Layout.minimumWidth: 0; textFormat: Text.PlainText
                        font.pixelSize: 14; font.weight: row.status === "doing" || row.inActiveRound ? Font.DemiBold : Font.Normal
                    }
                    Rectangle {
                        objectName: "roundTag_" + row.taskId
                        visible: row.inActiveRound || row.queuedNext
                        implicitWidth: roundTagText.implicitWidth + 12; implicitHeight: 18; radius: 9
                        color: row.queuedNext ? Theme.queueSurface : Theme.navigation
                        UiText {
                            id: roundTagText; anchors.centerIn: parent
                            text: row.queuedNext ? "下一轮" : "本轮处理中"
                            color: row.queuedNext ? Theme.queue : Theme.accent; font.pixelSize: 11
                        }
                    }
                    Rectangle {
                        objectName: "requirement_" + row.taskId
                        visible: row.isRequired
                        implicitWidth: 34; implicitHeight: 18; radius: 4
                        color: Theme.compulsorySurface
                        UiText { anchors.centerIn: parent; text: "必修"; color: Theme.compulsory; font.pixelSize: 11 }
                    }
                }
                UiText {
                    objectName: "questionSummary_" + row.taskId
                    visible: row.questionCount > 0; Layout.fillWidth: true; Layout.minimumWidth: 0
                    text: "已完成 " + row.completedQuestionCount + " / 已识别 " + row.questionCount + " 题"
                    color: Theme.muted; font.pixelSize: 11
                }
            }
            UiText { text: row.scored === false ? "不计分" : row.scored === null ? "待确认" : "计分"; color: row.scored === false ? Theme.muted : Theme.secondary; font.pixelSize: 12; Layout.preferredWidth: 52; horizontalAlignment: Text.AlignHCenter }
            Item {
                objectName: "score_" + row.taskId
                Layout.preferredWidth: 64; Layout.preferredHeight: 24
                UiText {
                    objectName: "scoreLabel_" + row.taskId
                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                    text: row.scoreText; font.pixelSize: 13; font.features: { "tnum": 1 }
                    font.weight: row.hasScore ? Font.Medium : Font.Normal
                    color: !row.hasScore ? Theme.muted : row.scoreAbnormal ? Theme.error : Theme.success
                }
                HoverHandler { id: scoreHover; cursorShape: Qt.WhatsThisCursor }
                ToolTip.visible: scoreHover.hovered
                ToolTip.text: row.scoreHint
                ToolTip.delay: 650
            }
            RowLayout {
                Layout.preferredWidth: 96; spacing: 6
                Rectangle { width: 6; height: 6; radius: 3; color: row.statusColor }
                UiText {
                    text: row.inActiveRound && row.status !== "done" ? "处理中" : row.statusName
                    font.pixelSize: 12; color: row.statusColor === Theme.muted ? Theme.secondary : row.statusColor
                    Layout.fillWidth: true
                }
            }
            Item { Layout.preferredWidth: 52; Layout.preferredHeight: 26 }
        }
        ToolTip.visible: hovered && !scoreHover.hovered && (!row.selectable || taskTitle.truncated)
        ToolTip.text: row.selectable ? row.title : row.lockReason
        ToolTip.delay: 650
    }
    readonly property string lockReason: row.inActiveRound ? "本轮正在处理，结束前不能重复加入"
        : row.queueMode ? "高分已完成、平台限制重做或已提交的作业不能加入下一轮"
        : "已排除不计分题目，关闭底部选项后可勾选"
    ActionButton {
        id: questionButton
        objectName: "questionDetails_" + row.taskId
        width: 52; height: 26; x: row.width - width - 20; leftPadding: 6; rightPadding: 6
        y: row.sectionHeight + (row.bodyHeight - height) / 2
        text: "详情"; quiet: true; accented: true; hint: "查看题目详情"
        focusPolicy: Qt.StrongFocus
        Accessible.name: row.title + "，查看题目详情"
        onClicked: row.questionDetailsRequested(row.taskId)
    }
}

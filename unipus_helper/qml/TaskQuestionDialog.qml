import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: dialog
    objectName: "taskQuestionDialog"
    property string taskId: ""
    property var task: null
    readonly property string entriesKey: JSON.stringify(task && task.questionDetails || [])
    readonly property var entries: JSON.parse(entriesKey)
    readonly property int completedCount: entries.filter(entry => entry.status === "done").length
    readonly property bool hasScore: task !== null && typeof task.score === "number" && task.score >= 0 && task.score <= 100
    modal: true
    closePolicy: Popup.CloseOnEscape
    padding: 24
    spacing: 16
    title: "题目详情"
    onOpened: closeDetails.forceActiveFocus()
    onClosed: taskId = ""
    onTaskChanged: if (opened && !task) close()

    function statusName(status) {
        switch (status) {
        case "done": return "已完成"
        case "filled": return "已填写·提交待确认"
        case "partial": return "部分填写"
        case "pending": return "未完成"
        default: return "待确认"
        }
    }

    function statusColor(status) {
        switch (status) {
        case "done": return Theme.success
        case "filled": return Theme.accent
        case "partial":
        case "pending": return Theme.warning
        default: return Theme.muted
        }
    }

    header: ColumnLayout {
        width: parent.width; spacing: 6
        UiText {
            Layout.fillWidth: true; Layout.topMargin: 20; Layout.leftMargin: 24; Layout.rightMargin: 24
            text: dialog.title; font.pixelSize: 21; font.weight: Font.DemiBold
        }
        UiText {
            Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24
            text: dialog.task ? dialog.task.title : ""; textFormat: Text.PlainText
            font.pixelSize: 14; color: Theme.secondary
        }
    }

    background: Rectangle { color: Theme.surface; radius: 16; border.color: Theme.line }

    contentItem: ColumnLayout {
        spacing: 10
        UiText {
            objectName: "taskScoreReason"
            Layout.fillWidth: true; visible: text !== ""; color: Theme.secondary
            font.pixelSize: 13; textFormat: Text.PlainText; wrapMode: Text.Wrap; elide: Text.ElideNone
            text: dialog.task && !dialog.hasScore && dialog.task.scoreReason
                  ? "缺分原因：" + dialog.task.scoreReason : ""
        }
        UiText {
            objectName: "questionProgressCount"
            Layout.fillWidth: true; visible: dialog.entries.length > 0
            text: "已完成 " + dialog.completedCount + " / 已识别 " + dialog.entries.length + " 题"
            color: Theme.ink; font.pixelSize: 14; font.weight: Font.DemiBold
        }
        UiText {
            objectName: "questionCoverage"
            Layout.fillWidth: true; visible: text !== ""; color: Theme.secondary
            font.pixelSize: 13; textFormat: Text.PlainText; wrapMode: Text.Wrap; elide: Text.ElideNone
            text: dialog.task && dialog.task.questionCoverage ? dialog.task.questionCoverage : dialog.entries.length
                  ? "仅列出本次运行识别到的题目；已完成表示已确认提交。" : ""
        }
        Rectangle {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
            color: Theme.canvas; radius: 8; border.color: Theme.line

            ListView {
                id: questionList
                objectName: "questionDetailsList"
                anchors.fill: parent; anchors.margins: 1
                visible: count > 0; clip: true; model: dialog.entries
                boundsBehavior: Flickable.StopAtBounds
                keyNavigationEnabled: true; activeFocusOnTab: true
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                highlight: Rectangle { color: Theme.raised; visible: questionList.activeFocus }
                delegate: Item {
                    id: questionRow
                    required property int index
                    required property var modelData
                    readonly property string position: modelData.label || ("第 " + (index + 1) + " 题")
                    readonly property string questionText: modelData.text || ""
                    readonly property string reason: modelData.detail || ""
                    readonly property string stateLabel: dialog.statusName(modelData.status)
                    readonly property color stateColor: dialog.statusColor(modelData.status)
                    objectName: "questionDetailRow_" + index
                    width: ListView.view.width; height: questionContent.implicitHeight + 20
                    Accessible.role: Accessible.ListItem
                    Accessible.name: [position, questionText, stateLabel, reason].filter(Boolean).join("，")

                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
                    RowLayout {
                        id: questionContent
                        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                        anchors.leftMargin: 14; anchors.rightMargin: 20; anchors.topMargin: 10; spacing: 12
                        ColumnLayout {
                            Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 3
                            UiText {
                                Layout.fillWidth: true; text: questionRow.position; textFormat: Text.PlainText
                                font.pixelSize: 12; color: Theme.secondary
                            }
                            UiText {
                                Layout.fillWidth: true; text: questionRow.questionText; visible: text !== ""
                                wrapMode: Text.Wrap; textFormat: Text.PlainText; maximumLineCount: 3
                            }
                            UiText {
                                Layout.fillWidth: true; text: questionRow.reason; visible: text !== ""
                                font.pixelSize: 12; color: Theme.secondary
                                wrapMode: Text.Wrap; textFormat: Text.PlainText; elide: Text.ElideNone
                            }
                        }
                        Rectangle {
                            Layout.alignment: Qt.AlignTop; Layout.preferredWidth: 114; Layout.preferredHeight: 24
                            color: questionRow.modelData.status === "done" ? Theme.successSurface : Theme.raised
                            radius: 6
                            UiText {
                                objectName: "questionStatus_" + questionRow.index
                                anchors.centerIn: parent; text: questionRow.stateLabel; color: questionRow.stateColor
                                font.pixelSize: 12
                            }
                        }
                    }
                }
            }

            ColumnLayout {
                anchors.centerIn: parent; width: Math.min(340, parent.width - 48); spacing: 8
                visible: questionList.count === 0
                UiText {
                    Layout.fillWidth: true; text: "还没有逐题记录"; font.pixelSize: 16; font.weight: Font.Medium
                }
                UiText {
                    Layout.fillWidth: true; color: Theme.secondary; font.pixelSize: 13
                    text: "课程目录只提供任务状态。运行此任务后，这里会显示助手识别到的题目。"
                    wrapMode: Text.Wrap; elide: Text.ElideNone
                }
            }
        }
        ActionButton {
            id: closeDetails
            objectName: "closeQuestionDetails"
            Layout.alignment: Qt.AlignRight
            text: "关闭"; onClicked: dialog.close()
        }
    }
}

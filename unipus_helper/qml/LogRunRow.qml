import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 「运行日志」左侧窄栏的单个轮次项：2 行摘要（状态点 + 轮次名 + 条数/错误数，时间），
// 悬停或选中时才在右下角浮现「复制」与「AI包」，不切换轮次也能复制单轮。
Rectangle {
    id: row
    property var run: ({})
    property bool expanded: false   // 当前选中（右侧正在显示这一轮）
    property bool compact: false

    signal toggleRequested(int runId)
    signal copyRunTimelineRequested(int runId)
    signal copyRunAiBundleRequested(int runId)

    readonly property int runId: run && run.id !== undefined ? run.id : 0
    readonly property bool hasError: !!(run && run.hasError)
    readonly property int errorCount: run && run.errorCount ? run.errorCount : 0
    readonly property int warningCount: run && run.warningCount ? run.warningCount : 0
    readonly property int logCount: run && run.logCount ? run.logCount : 0
    readonly property bool showActions: rowHover.hovered || row.expanded

    objectName: "logRunRow_" + runId
    implicitHeight: 56
    color: expanded ? Theme.selection : rowHover.hovered ? Theme.hover : "transparent"

    function statusColor(status) {
        if (status === "done") return Theme.success
        if (status === "running") return Theme.accent
        if (status === "error") return Theme.error
        if (status === "stopped") return Theme.warning
        return Theme.muted
    }

    Rectangle { visible: row.expanded; width: 3; height: parent.height; color: Theme.accent }
    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
    HoverHandler { id: rowHover }
    MouseArea {
        objectName: "logRunToggle_" + row.runId
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: row.toggleRequested(row.runId)
    }

    ColumnLayout {
        anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 10
        anchors.topMargin: 8; anchors.bottomMargin: 8; spacing: 3
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Rectangle { width: 7; height: 7; radius: 4; color: row.statusColor(row.run && row.run.status) }
            UiText {
                text: (row.run && row.run.title) || ""
                font.pixelSize: 13; font.weight: row.expanded ? Font.DemiBold : Font.Medium
                Layout.fillWidth: true; Layout.minimumWidth: 0
            }
            UiText {
                text: row.errorCount > 0 ? row.errorCount + " 错误" : row.logCount + " 条"
                color: row.errorCount > 0 ? Theme.error : Theme.muted
                font.pixelSize: 11; font.features: { "tnum": 1 }
            }
        }
        RowLayout {
            Layout.fillWidth: true; Layout.leftMargin: 15; spacing: 4
            UiText {
                text: ((row.run && row.run.startedAt) || "").slice(-8)
                      + (row.run && row.run.status === "running" ? " · 进行中" : "")
                      + (row.warningCount > 0 ? " · " + row.warningCount + " 提醒" : "")
                color: row.warningCount > 0 && !row.showActions ? Theme.warning : Theme.muted
                font.pixelSize: 11; font.features: { "tnum": 1 }
                Layout.fillWidth: true; Layout.minimumWidth: 0
            }
            ActionButton {
                objectName: "copyRunLogs_" + row.runId
                visible: row.showActions
                text: "复制"; quiet: true; implicitHeight: 22; leftPadding: 6; rightPadding: 6
                enabled: row.logCount > 0
                hint: "仅复制这一轮的时间线日志，不混入其他轮次"
                onClicked: row.copyRunTimelineRequested(row.runId)
            }
            ActionButton {
                objectName: "copyRunAi_" + row.runId
                visible: row.showActions
                text: "AI包"; quiet: true; implicitHeight: 22; leftPadding: 6; rightPadding: 6
                destructive: row.hasError; accented: !row.hasError
                hint: "一键复制仅含本轮日志、本轮诊断报告和本轮任务清单的 AI 排查包"
                onClicked: row.copyRunAiBundleRequested(row.runId)
            }
        }
    }
}

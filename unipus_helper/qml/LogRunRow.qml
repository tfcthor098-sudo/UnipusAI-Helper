import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 「运行日志」按轮次折叠的单条轮次表格行。
// 未点击时折叠显示该轮名称、时间、条数与错误红标，行尾可直接一键复制本轮日志或本轮 AI 排查包。
Rectangle {
    id: row
    property var run: ({})
    property bool expanded: false
    property bool compact: false

    signal toggleRequested(int runId)
    signal copyRunTimelineRequested(int runId)
    signal copyRunAiBundleRequested(int runId)

    readonly property int runId: run && run.id !== undefined ? run.id : 0
    readonly property bool hasError: !!(run && run.hasError)
    readonly property int errorCount: run && run.errorCount ? run.errorCount : 0
    readonly property int warningCount: run && run.warningCount ? run.warningCount : 0
    readonly property int logCount: run && run.logCount ? run.logCount : 0
    readonly property int incidentCount: run && run.incidentCount ? run.incidentCount : 0

    objectName: "logRunRow_" + runId
    implicitHeight: 50
    color: expanded ? "#262b34" : rowHover.hovered ? Theme.hover : "transparent"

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

    Rectangle {
        anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
        width: 3
        color: row.hasError ? Theme.error : Theme.accent
        visible: row.hasError || (row.run && row.run.status === "running")
    }
    Rectangle {
        anchors.bottom: parent.bottom; width: parent.width; height: 1
        color: row.expanded ? Theme.line : Theme.subtleLine
    }
    HoverHandler { id: rowHover }
    MouseArea {
        objectName: "logRunToggle_" + row.runId
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: row.toggleRequested(row.runId)
    }

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 16; anchors.rightMargin: 16; spacing: 12

        RowLayout {
            Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 10
            UiText {
                text: row.expanded ? "▾" : "▸"
                color: row.expanded ? Theme.accent : Theme.muted
                font.pixelSize: 13
                Layout.preferredWidth: 14
            }
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                UiText {
                    text: (row.run && row.run.title) || ""
                    font.pixelSize: 14; font.weight: Font.DemiBold
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                }
                UiText {
                    text: ((row.run && row.run.startedAt) || "")
                          + (row.run && row.run.endedAt ? " ~ " + row.run.endedAt : " ~ 进行中…")
                          + " · 共 " + row.logCount + " 条"
                          + (row.incidentCount > 0 ? " · 含 " + row.incidentCount + " 份诊断报告" : "")
                    color: Theme.muted; font.pixelSize: 12
                    font.features: { "tnum": 1 }
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                }
            }
        }

        RowLayout {
            visible: !row.compact
            Layout.preferredWidth: 144; spacing: 6
            Rectangle {
                implicitWidth: errText.implicitWidth + 14; implicitHeight: 22; radius: 5
                color: row.errorCount > 0 ? "#5c1f1f" : Theme.successSurface
                UiText {
                    id: errText; anchors.centerIn: parent
                    text: row.errorCount > 0 ? row.errorCount + " 错误" : "0 错误"
                    color: row.errorCount > 0 ? Theme.error : Theme.success
                    font.pixelSize: 12; font.weight: row.errorCount > 0 ? Font.DemiBold : Font.Medium
                }
            }
            Rectangle {
                visible: row.warningCount > 0
                implicitWidth: warnText.implicitWidth + 14; implicitHeight: 22; radius: 5
                color: "#4a3a1e"
                UiText {
                    id: warnText; anchors.centerIn: parent
                    text: row.warningCount + " 提醒"
                    color: Theme.warning; font.pixelSize: 12
                }
            }
            Item { Layout.fillWidth: true }
        }

        Rectangle {
            Layout.preferredWidth: 64; Layout.preferredHeight: 22; radius: 5
            color: row.statusBg(row.run && row.run.status)
            UiText {
                anchors.centerIn: parent
                text: (row.run && row.run.statusLabel) || ""
                color: row.statusFg(row.run && row.run.status)
                font.pixelSize: 12
            }
        }

        RowLayout {
            spacing: 6
            ActionButton {
                objectName: "copyRunLogs_" + row.runId
                text: "复制本轮"; implicitHeight: 28; leftPadding: 10; rightPadding: 10
                enabled: row.logCount > 0
                hint: "仅复制这一轮的时间线日志，不混入其他轮次"
                onClicked: row.copyRunTimelineRequested(row.runId)
            }
            ActionButton {
                objectName: "copyRunAi_" + row.runId
                text: "AI 排查包"
                destructive: row.hasError
                accented: !row.hasError
                implicitHeight: 28; leftPadding: 10; rightPadding: 10
                hint: "一键复制仅含本轮日志、本轮诊断报告和本轮任务清单的 AI 排查包"
                onClicked: row.copyRunAiBundleRequested(row.runId)
            }
        }
    }
}

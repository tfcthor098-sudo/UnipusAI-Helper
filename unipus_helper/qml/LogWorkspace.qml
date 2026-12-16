import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 「运行日志」左右分栏：左侧窄栏选轮次（含「全部日志」），右侧全高日志工作区——
// 第 1 行上下文与工具栏，第 2 行分区下划线 Tab 紧贴日志正文，多选操作浮在底部居中。
// 不引用全局上下文：所有读写都经 bridge 属性（主界面传入 workbench）。
Item {
    id: root
    objectName: "logWorkspace"

    property var bridge: null
    property var logRuns: []
    property var logSections: []
    property int logCount: 0
    property bool compact: false
    // "list" 结构化列表 · "text" 纯文本（自由划选）
    property string viewMode: "list"
    // 任意复制成功后，主复制按钮 1.5 秒内显示「已复制」
    property bool copyFeedback: false
    property string runFilter: "all"
    readonly property alias activity: activity
    signal jumpToTaskRunRequested(int runId)

    readonly property string activeSection: bridge ? bridge.activeLogSection : ""
    readonly property int activeRunId: bridge ? bridge.activeLogRunId : -1
    readonly property bool hasLogRuns: (logRuns || []).length > 0
    readonly property var currentRun: {
        var list = root.logRuns || []
        for (var i = 0; i < list.length; ++i)
            if (list[i].id === root.activeRunId) return list[i]
        return null
    }
    readonly property var filteredRuns: (logRuns || []).filter(r => root.runFilter !== "error" || !!r.hasError || (r.errorCount || 0) > 0)
    readonly property int errorRunCount: (logRuns || []).filter(r => !!r.hasError || (r.errorCount || 0) > 0).length

    // 工具栏按剩余宽度分档（只用固定参照，不读自身尺寸，避免布局循环）：
    // 0 文字切换 + 完整复制 · 1 图标切换 + 完整复制 · 2 图标切换 + 图标复制 · 3 只留图标复制（切换进 ▾ 菜单）
    readonly property real toolbarWidth: rightPane.width - 32 - titleMetrics.advanceWidth - (jumpButton.visible ? jumpButton.implicitWidth + 8 : 0)
    readonly property real toggleFullWidth: 2 * (Math.ceil(modeLabelMetrics.advanceWidth) + 20) + 2 + 8
    readonly property real toggleIconWidth: 2 * 30 + 2 + 8
    readonly property real copyGroupFullWidth: copyLogsSizer.implicitWidth + 1 + 32
    readonly property real copyGroupCompactWidth: 40 + 1 + 28
    readonly property real aiQuickWidth: aiQuickSizer.implicitWidth + 8
    readonly property int toolsTier: toolbarWidth >= toggleFullWidth + aiQuickWidth + copyGroupFullWidth + 24 ? 0
        : toolbarWidth >= toggleIconWidth + aiQuickWidth + copyGroupFullWidth + 24 ? 1
        : toolbarWidth >= toggleIconWidth + copyGroupCompactWidth + 24 ? 2 : 3
    TextMetrics { id: modeLabelMetrics; text: "列表"; font.pixelSize: 13; font.family: Theme.fontFamily; font.weight: Font.DemiBold }
    TextMetrics { id: titleMetrics; text: "第 99 轮 · 处理 99 项任务"; font.pixelSize: 14; font.family: Theme.fontFamily; font.weight: Font.DemiBold }
    ActionButton { id: copyLogsSizer; visible: false; text: "复制本区日志"; iconName: "copy" }
    ActionButton { id: aiQuickSizer; visible: false; text: "AI 排查包"; iconName: "copy" }

    function setViewMode(mode) {
        if (mode === viewMode) return
        if (mode === "text") activity.clearSelection()
        viewMode = mode
        if (mode === "list") { activity.followTail = true; activity.followLatest(); activity.forceActiveFocus() }
    }
    function flashCopied(ok) { if (ok) { copyFeedback = true; copyFeedbackTimer.restart() } }
    function chooseRun(runId) {
        if (!bridge) return
        bridge.chooseLogRun(runId)
        activity.followTail = true
        activity.followLatest()
    }
    function chooseSection(section) {
        if (!bridge) return
        bridge.chooseLogSection(section)
        activity.followTail = true
        activity.followLatest()
    }
    Timer { id: copyFeedbackTimer; interval: 1500; onTriggered: root.copyFeedback = false }

    RowLayout {
        anchors.fill: parent
        spacing: 12

        // ---- 左侧：轮次列表 ----
        Rectangle {
            objectName: "logRunsColumn"
            visible: root.hasLogRuns
            Layout.preferredWidth: root.compact ? 220 : 260
            Layout.fillHeight: true; Layout.minimumHeight: 0
            color: Theme.surface; radius: 10; border.color: Theme.subtleLine
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 1; spacing: 0
                RowLayout {
                    Layout.fillWidth: true; Layout.preferredHeight: 44; Layout.leftMargin: 14; Layout.rightMargin: 8; spacing: 2
                    UiText { text: "运行轮次"; font.pixelSize: 13; font.weight: Font.DemiBold; Layout.fillWidth: true }
                    Repeater {
                        model: [{ key: "all", label: "全部" }, { key: "error", label: "异常" }]
                        Button {
                            id: runFilterButton
                            required property var modelData
                            readonly property bool selected: root.runFilter === modelData.key
                            objectName: "logRunFilter_" + modelData.key
                            implicitWidth: runFilterText.implicitWidth + 14; implicitHeight: 26; hoverEnabled: true
                            onClicked: root.runFilter = modelData.key
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            background: Rectangle { radius: 6; color: runFilterButton.selected ? Theme.navigation : runFilterButton.hovered ? Theme.hover : "transparent" }
                            contentItem: UiText {
                                id: runFilterText
                                text: runFilterButton.modelData.label + (runFilterButton.modelData.key === "error" && root.errorRunCount > 0 ? " " + root.errorRunCount : "")
                                font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter
                                color: runFilterButton.modelData.key === "error" && root.errorRunCount > 0 ? Theme.error
                                     : runFilterButton.selected ? Theme.ink : Theme.secondary
                            }
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.subtleLine }
                // 「全部日志」：不分轮次，包含启动与登录等轮次外日志
                Rectangle {
                    objectName: "logRunAll"
                    Layout.fillWidth: true; Layout.preferredHeight: 38
                    color: root.activeRunId < 0 ? Theme.selection : allHover.hovered ? Theme.hover : "transparent"
                    HoverHandler { id: allHover }
                    Rectangle { visible: root.activeRunId < 0; width: 3; height: parent.height; color: Theme.accent }
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.chooseRun(-1) }
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 12; spacing: 8
                        Icon { name: "layers"; Layout.preferredWidth: 14; Layout.preferredHeight: 14 }
                        UiText { text: "全部日志（含启动与登录）"; font.pixelSize: 12; color: root.activeRunId < 0 ? Theme.ink : Theme.secondary; Layout.fillWidth: true }
                    }
                }
                ListView {
                    id: runList
                    objectName: "logRunsList"
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                    clip: true; model: root.filteredRuns
                    boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    delegate: LogRunRow {
                        required property var modelData
                        width: runList.width
                        run: modelData; expanded: modelData.id === root.activeRunId; compact: root.compact
                        onToggleRequested: function(rid) { root.chooseRun(rid) }
                        onCopyRunTimelineRequested: function(rid) { root.flashCopied(root.bridge.copyRunLogs(rid, "timeline")) }
                        onCopyRunAiBundleRequested: function(rid) { root.flashCopied(root.bridge.copyRunLogs(rid, "ai")) }
                    }
                }
            }
        }

        // ---- 右侧：日志工作区 ----
        Rectangle {
            id: rightPane
            objectName: "logDetailPane"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumWidth: 0; Layout.minimumHeight: 0
            color: Theme.surface; radius: 10; border.color: Theme.subtleLine; clip: true
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 1; spacing: 0

                // 第 1 行：上下文与工具
                RowLayout {
                    Layout.fillWidth: true; Layout.preferredHeight: 48; Layout.leftMargin: 16; Layout.rightMargin: 10; spacing: 8
                    UiText {
                        objectName: "logContextTitle"
                        text: root.currentRun ? (root.currentRun.title || "") : (root.hasLogRuns ? "全部日志" : "运行日志")
                        font.pixelSize: 14; font.weight: Font.DemiBold
                        Layout.fillWidth: true; Layout.minimumWidth: 0
                    }
                    ActionButton {
                        id: jumpButton
                        objectName: "logJumpToTaskRun"
                        visible: !!root.currentRun && root.currentRun.kind === "task"
                        text: "查看本轮任务点"; quiet: true; accented: true; implicitHeight: 28; leftPadding: 8; rightPadding: 8
                        onClicked: root.jumpToTaskRunRequested(root.currentRun.id)
                    }
                    Rectangle {
                        id: logViewModeToggle; objectName: "logViewModeToggle"; visible: root.toolsTier < 3
                        implicitWidth: modeRow.implicitWidth + 6; implicitHeight: 32
                        radius: 7; color: Theme.canvas; border.color: Theme.subtleLine
                        Row {
                            id: modeRow; anchors.centerIn: parent; spacing: 2
                            Repeater {
                                model: [{ "mode": "list", "label": "列表", "icon": "list", "name": "logModeList", "tip": "列表模式：点选、框选、右键菜单" },
                                        { "mode": "text", "label": "文本", "icon": "page", "name": "logModeText", "tip": "文本模式：像记事本一样自由划选任意片段" }]
                                Button {
                                    id: modeButton
                                    required property var modelData
                                    readonly property bool selected: root.viewMode === modelData.mode
                                    readonly property bool iconOnly: root.toolsTier > 0
                                    objectName: modelData.name
                                    implicitWidth: iconOnly ? 30 : Math.ceil(modeLabelMetrics.advanceWidth) + 20; implicitHeight: 26; hoverEnabled: true
                                    onClicked: root.setViewMode(modelData.mode)
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    ToolTip.visible: hovered; ToolTip.delay: 650; ToolTip.text: modelData.tip
                                    Accessible.name: modelData.label + "模式"
                                    background: Rectangle { radius: 5; color: modeButton.selected ? Theme.navigation : modeButton.hovered ? Theme.hover : "transparent" }
                                    contentItem: Item {
                                        UiText { visible: !modeButton.iconOnly; anchors.fill: parent; text: modeButton.modelData.label; font.pixelSize: 12; font.weight: modeButton.selected ? Font.DemiBold : Font.Medium; color: modeButton.selected ? Theme.ink : Theme.secondary; horizontalAlignment: Text.AlignHCenter }
                                        Icon { visible: modeButton.iconOnly; anchors.centerIn: parent; width: 15; height: 15; name: modeButton.modelData.icon }
                                    }
                                }
                            }
                        }
                    }
                    ActionButton {
                        objectName: "copyAiBundleQuick"; visible: root.toolsTier < 2
                        text: "AI 排查包"; iconName: "copy"; quiet: true; accented: true; implicitHeight: 32; leftPadding: 10; rightPadding: 10
                        hint: root.currentRun ? "一键复制第 " + root.currentRun.id + " 轮 AI 排查包（日志 + 诊断报告 + 任务清单）" : "一键复制 AI 排查包，可直接粘贴给 AI 定位问题"
                        onClicked: root.flashCopied(root.bridge.copyAiBundle())
                    }
                    // 分裂复制按钮：左侧复制本区，右侧 ▾ 展开更多复制与导出
                    Rectangle {
                        id: copyLogsGroup; objectName: "copyLogsGroup"
                        implicitWidth: copyLogsRow.implicitWidth; implicitHeight: 32
                        radius: 7; color: Theme.raised; border.color: Theme.line
                        Row {
                            id: copyLogsRow; anchors.fill: parent
                            ActionButton {
                                id: copyLogsButton; objectName: "copyLogs"; quiet: true; positive: root.copyFeedback
                                readonly property bool compact: root.toolsTier >= 2
                                enabled: root.logCount > 0
                                text: compact ? "" : root.copyFeedback ? "已复制" : "复制本区日志"; iconName: root.copyFeedback ? "check" : "copy"
                                Accessible.name: root.copyFeedback ? "已复制" : "复制本区日志"
                                implicitHeight: 32; implicitWidth: compact ? 40 : copyLogsSizer.implicitWidth
                                leftPadding: compact ? 0 : 14; rightPadding: compact ? 0 : 14
                                hint: root.activeSection === "issue"
                                      ? "复制异常区的日志与全部诊断报告，可直接粘贴给 AI 排查"
                                      : root.activeSection === "task_result"
                                      ? "复制全部提醒与成功记录（含跳过提示），可直接粘贴给 AI 对应处理"
                                      : "复制当前分区的日志，可直接粘贴给 AI"
                                onClicked: { root.bridge.copyLogs(); root.flashCopied(true) }
                            }
                            Rectangle { width: 1; height: parent.height; color: Theme.line }
                            ActionButton {
                                id: copyLogsMenuTrigger; objectName: "copyLogsMenuTrigger"; quiet: true
                                text: "▾"; implicitWidth: copyLogsButton.compact ? 28 : 32; implicitHeight: 32; leftPadding: 0; rightPadding: 0
                                hint: "更多复制与导出选项"; Accessible.name: "更多复制与导出选项"
                                onClicked: copyLogsMenu.popup(copyLogsMenuTrigger, copyLogsMenuTrigger.width - copyLogsMenu.width, copyLogsMenuTrigger.height + 4)
                            }
                        }
                        LogMenu {
                            id: copyLogsMenu; objectName: "copyLogsMenu"; implicitWidth: 284
                            LogMenuItem {
                                objectName: "menuCopyAiBundle"
                                text: root.currentRun && root.currentRun.id > 0 ? "一键复制第 " + root.currentRun.id + " 轮 AI 排查包" : "一键复制 AI 排查包"
                                onTriggered: root.flashCopied(root.bridge.copyAiBundle())
                            }
                            LogMenuItem {
                                objectName: "menuCopySection"
                                text: root.currentRun && root.currentRun.id > 0 ? "复制第 " + root.currentRun.id + " 轮本区日志" : "复制本区日志"
                                enabled: root.logCount > 0
                                onTriggered: { root.bridge.copyLogs(); root.flashCopied(true) }
                            }
                            LogMenuItem {
                                objectName: "menuCopyAllTimeline"
                                text: root.currentRun && root.currentRun.id > 0 ? "复制第 " + root.currentRun.id + " 轮全部分区（时间线）" : "复制全部分区（时间线）"
                                onTriggered: root.flashCopied(root.bridge.copyAllTimeline(0) > 0)
                            }
                            LogMenuItem {
                                objectName: "menuCopyAllRunsTimeline"
                                visible: root.currentRun !== null
                                text: "复制全部轮次（总时间线）"
                                onTriggered: root.flashCopied(root.bridge.copyAllTimeline(0, true) > 0)
                            }
                            LogMenuItem { objectName: "menuCopyRecent50"; text: "复制最近 50 条（时间线）"; onTriggered: root.flashCopied(root.bridge.copyAllTimeline(50) > 0) }
                            LogMenuItem { objectName: "menuCopyRecent200"; text: "复制最近 200 条（时间线）"; onTriggered: root.flashCopied(root.bridge.copyAllTimeline(200) > 0) }
                            LogMenuSeparator {}
                            LogMenuItem { objectName: "menuExportLogs"; text: "导出全部日志到文件…"; onTriggered: root.bridge.exportLogs("timeline") }
                            LogMenuItem { objectName: "menuExportAiBundle"; text: "导出 AI 排查包到文件…"; onTriggered: root.bridge.exportLogs("ai") }
                            LogMenuItem { objectName: "menuOpenLogsFolder"; text: "打开本地日志目录"; onTriggered: root.bridge.openLogsFolder() }
                            LogMenuSeparator {}
                            LogMenuItem {
                                objectName: "menuToggleViewMode"
                                text: root.viewMode === "list" ? "切换到文本模式（自由划词）" : "切换到列表模式"
                                onTriggered: root.setViewMode(root.viewMode === "list" ? "text" : "list")
                            }
                        }
                    }
                }

                // 第 2 行：分区下划线 Tab，紧贴日志正文
                Item {
                    Layout.fillWidth: true; Layout.preferredHeight: 36
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
                    Flickable {
                        anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                        contentWidth: logSectionsRow.implicitWidth; clip: true
                        boundsBehavior: Flickable.StopAtBounds; flickableDirection: Flickable.HorizontalFlick
                        Row {
                            id: logSectionsRow; objectName: "logSections"; height: parent.height; spacing: 2
                            Repeater {
                                model: root.logSections || []
                                Button {
                                    id: sectionButton
                                    required property var modelData
                                    readonly property bool selected: root.activeSection === modelData.id
                                    readonly property bool alert: modelData.id === "issue" && (modelData.count || 0) > 0
                                    readonly property bool warn: modelData.id === "task_result" && (modelData.warnings || 0) > 0
                                    objectName: "logSection_" + modelData.id
                                    height: 36; implicitWidth: sectionRow.implicitWidth + 20; hoverEnabled: true
                                    onClicked: root.chooseSection(modelData.id)
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    ToolTip.visible: hovered; ToolTip.delay: 650; ToolTip.text: modelData.title
                                    Accessible.name: modelData.title + "，" + (modelData.count || 0) + " 条"
                                    background: Item {
                                        Rectangle { anchors.fill: parent; anchors.bottomMargin: 2; radius: 6; color: sectionButton.hovered && !sectionButton.selected ? Theme.hover : "transparent" }
                                        Rectangle { visible: sectionButton.selected; anchors.bottom: parent.bottom; anchors.horizontalCenter: parent.horizontalCenter; width: parent.width - 12; height: 2; radius: 1; color: Theme.accent }
                                    }
                                    contentItem: Item {
                                        Row {
                                            id: sectionRow; anchors.centerIn: parent; spacing: 6
                                            UiText { text: sectionButton.modelData.name; font.pixelSize: 13; font.weight: sectionButton.selected ? Font.DemiBold : Font.Medium; color: sectionButton.selected ? Theme.ink : Theme.secondary }
                                            UiText {
                                                text: String(sectionButton.modelData.count || 0)
                                                font.pixelSize: 12; font.features: { "tnum": 1 }
                                                color: sectionButton.alert ? Theme.error : sectionButton.warn ? Theme.warning : Theme.muted
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // 日志主体：占满剩余高度
                Item {
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                    LogView {
                        id: activity; objectName: "allActivity"; anchors.fill: parent; anchors.margins: 6
                        visible: root.viewMode === "list"
                        logModel: root.bridge ? root.bridge.logModel : null
                        sectionKey: root.activeSection; runKey: root.activeRunId
                        emptyText: root.activeSection === "issue" ? "暂无异常"
                                   : root.activeSection === "task_result" ? "暂无提醒或成功记录"
                                   : "本区暂无日志"
                        onCopyIncidentRequested: function(incidentId) { root.bridge.copyIncident(incidentId) }
                        onCopySelectionRequested: function(logIds) { root.bridge.copySelectedLogs(logIds) }
                        onCopyLineRequested: function(logId, messageOnly) { root.bridge.copySingleLog(logId, messageOnly) }
                        onCopyContextRequested: function(logId) { root.bridge.copyLogContext(logId, 10) }
                        onCopySectionRequested: { root.bridge.copyLogs(); root.flashCopied(true) }
                        onCopyAiBundleRequested: root.flashCopied(root.bridge.copyAiBundle())
                        onCopyAllTimelineRequested: root.flashCopied(root.bridge.copyAllTimeline(0) > 0)
                        onCopySelectedMessagesRequested: function(logIds) { root.bridge.copySelectedMessages(logIds) }
                        onSwitchToTextModeRequested: root.setViewMode("text")
                        onOpenLogsFolderRequested: root.bridge.openLogsFolder()
                    }
                    LogTextPane {
                        id: logTextPane; anchors.fill: parent; anchors.margins: 6
                        visible: root.viewMode === "text"
                        logModel: root.bridge ? root.bridge.logModel : null
                        sectionKey: root.activeSection; runKey: root.activeRunId
                        fetchText: function() { return root.bridge ? root.bridge.getSectionPlainText() : "" }
                        emptyText: activity.emptyText
                        onCopySectionRequested: { root.bridge.copyLogs(); root.flashCopied(true) }
                        onCopyAiBundleRequested: root.flashCopied(root.bridge.copyAiBundle())
                        onSwitchToListRequested: root.setViewMode("list")
                    }
                    // 选中日志行时底部居中浮现的操作胶囊，不撑动顶部工具栏
                    Rectangle {
                        objectName: "logSelectionFloating"
                        visible: root.viewMode === "list" && activity.selectedCount > 0
                        anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 18
                        width: selectionRow.implicitWidth + 16; height: selectionRow.implicitHeight + 12; radius: height / 2
                        color: Theme.raised; border.color: Theme.line; z: 6
                        Row {
                            id: selectionRow; anchors.centerIn: parent; spacing: 6
                            ActionButton {
                                objectName: "copySelectedLogsFloating"; primary: true; iconName: "copy"; implicitHeight: 32
                                text: "复制所选（" + activity.selectedCount + " 条）"
                                hint: "复制选中的日志行（Ctrl+C）；在列表中拖动框选，Shift/Ctrl 单击可连选或增减"
                                onClicked: { activity.copySelection(); activity.forceActiveFocus() }
                            }
                            ActionButton {
                                objectName: "clearLogSelectionFloating"; text: "取消选择"; quiet: true; implicitHeight: 32
                                hint: "清空当前选中的日志行（Esc）"
                                onClicked: { activity.clearSelection(); activity.forceActiveFocus() }
                            }
                        }
                    }
                    ActionButton {
                        objectName: "latestLogs"; visible: root.viewMode === "list" && !activity.followTail && !activity.atYEnd && activity.count > 0
                        anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 20; z: 5
                        text: "回到最新"; onClicked: { activity.followTail = true; activity.followLatest() }
                    }
                }
            }
        }
    }
}

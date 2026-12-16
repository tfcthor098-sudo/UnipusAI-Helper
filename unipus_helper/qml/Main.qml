import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Design pass informed by unslop, Damir Sokolovsky (@heydamir), CC BY 4.0.
ApplicationWindow {
    id: window
    objectName: "workbenchWindow"
    minimumWidth: 960; minimumHeight: 640
    width: Math.max(minimumWidth, Math.min(1280, Screen.desktopAvailableWidth - 64))
    height: Math.max(minimumHeight, Math.min(840, Screen.desktopAvailableHeight - 64))
    visible: true
    title: "UnipusAI-Helper"
    color: Theme.canvas
    palette.window: Theme.surface
    palette.windowText: Theme.ink
    palette.base: Theme.canvas
    palette.text: Theme.ink
    palette.button: Theme.raised
    palette.buttonText: Theme.ink
    palette.highlight: Theme.accentFill
    palette.highlightedText: "white"
    // 0 课程任务 · 1 运行日志 · 2 账号管理 · 3 任务处理（启动后默认显示账号管理，由用户选择账号登录）
    property int currentPage: 2
    property int dismissedFinishedRunId: 0
    readonly property var logRuns: (appState && appState.logRuns) || []
    readonly property bool hasLogRuns: logRuns.length > 0
    readonly property int expandedLogRunIdx: {
        if (!hasLogRuns || workbench.activeLogRunId < 0) return -1
        for (var i = 0; i < logRuns.length; ++i)
            if (logRuns[i].id === workbench.activeLogRunId) return i
        return -1
    }
    readonly property var expandedLogRun: expandedLogRunIdx >= 0 ? logRuns[expandedLogRunIdx] : null
    readonly property var logRunsBefore: expandedLogRunIdx >= 0 ? logRuns.slice(0, expandedLogRunIdx) : logRuns
    readonly property var logRunsAfter: expandedLogRunIdx >= 0 ? logRuns.slice(expandedLogRunIdx + 1) : []
    readonly property int pageMargin: width < 1100 ? 20 : 28
    readonly property bool compactHeight: height < 720
    readonly property var appState: workbench.state
    readonly property var summary: workbench.summary
    readonly property bool busy: !!appState.busy
    // 日志选区操作按钮：顶部操作栏放得下时放在「复制本区日志」旁，否则浮在日志列表左下角。
    // 按窗口宽度估算可用空间（不读工具栏自身宽度），避免显示按钮撑宽布局后形成循环。
    readonly property real toolbarAvailableWidth: width - (width < 1100 ? 224 : 244) - 2 * pageMargin
    // 运行日志工具（列表/文本切换、分裂复制按钮）按剩余宽度分四档，宽度都用固定参照计算，不读自身尺寸，避免布局循环：
    // 0 文字切换 + 完整复制 · 1 图标切换 + 完整复制 · 2 图标切换 + 图标复制 · 3 只留图标复制（切换放进 ▾ 菜单）
    readonly property real logToolbarBudget: toolbarAvailableWidth - logSectionsRow.implicitWidth - 12
    readonly property real logToggleFullWidth: 2 * (Math.ceil(modeLabelMetrics.advanceWidth) + 20) + 2 + 8
    readonly property real logToggleIconWidth: 2 * 30 + 2 + 8
    readonly property real copyGroupFullWidth: copyLogsSizer.implicitWidth + 1 + 32
    readonly property real copyGroupCompactWidth: 40 + 1 + 28
    readonly property int logToolsTier: logToolbarBudget >= logToggleFullWidth + copyGroupFullWidth + 24 ? 0
        : logToolbarBudget >= logToggleIconWidth + copyGroupFullWidth + 24 ? 1
        : logToolbarBudget >= logToggleIconWidth + copyGroupCompactWidth + 24 ? 2 : 3
    readonly property real logToolsWidth: (logToolsTier === 0 ? logToggleFullWidth + 12 : logToolsTier < 3 ? logToggleIconWidth + 12 : 0)
        + (logToolsTier < 2 ? copyGroupFullWidth : copyGroupCompactWidth) + 12
    // 选区按钮放得下才进顶部操作栏，否则浮在日志列表左下角
    readonly property bool logSelectionInToolbar: logToolbarBudget >= logToolsWidth
        + clearLogSelectionButton.implicitWidth + copySelectedLogsButton.implicitWidth + 24
    TextMetrics { id: modeLabelMetrics; text: "列表"; font.pixelSize: 13; font.family: Theme.fontFamily; font.weight: Font.DemiBold }
    // 运行日志显示方式："list" 结构化列表 · "text" 纯文本（自由划选）
    property string logViewMode: "list"
    function setLogViewMode(mode) {
        if (mode === logViewMode) return
        if (mode === "text") activity.clearSelection()
        logViewMode = mode
        if (mode === "list") { activity.followTail = true; activity.followLatest(); activity.forceActiveFocus() }
    }
    // 任意复制成功后，主复制按钮 1.5 秒内显示「已复制」
    property bool logCopyFeedback: false
    function flashLogCopied(ok) { if (ok) { logCopyFeedback = true; logCopyFeedbackTimer.restart() } }
    Timer { id: logCopyFeedbackTimer; interval: 1500; onTriggered: window.logCopyFeedback = false }
    ActionButton { id: copyLogsSizer; visible: false; text: "复制本区日志"; iconName: "copy" }
    ConfigEditor { id: settingsWindow; visible: false }

    // 系统托盘：Python 端创建托盘后把 trayEnabled 置真，关闭窗口改为隐藏到托盘；
    // 只有托盘菜单「退出」等显式退出路径会先把 allowQuit 置真，才放行真正的关闭。
    property bool trayEnabled: false
    property bool allowQuit: false
    signal hiddenToTray()
    onClosing: (close) => {
        if (!trayEnabled || allowQuit) return
        close.accepted = false
        settingsWindow.hide()
        window.hide()
        window.hiddenToTray()
    }

    property bool returnToTasksWhenIdle: false

    function finishProcessingNavigation() {
        if (!returnToTasksWhenIdle || !appState || appState.busy) return
        returnToTasksWhenIdle = false
        if (appState.status === "就绪" && !appState.error) currentPage = 0
    }
    onAppStateChanged: { finishProcessingNavigation(); finishLoginNavigation() }

    // 登录成功后自动切到「课程任务」；登录失败则留在账号管理页。
    property bool goToTasksAfterLogin: false
    function finishLoginNavigation() {
        if (!goToTasksAfterLogin || !appState || appState.busy) return
        goToTasksAfterLogin = false
        if (appState.ready) currentPage = 0
    }
    function loginAccount(accountId) {
        const account = (workbench.accounts || []).find(item => item.id === accountId)
        if (account && account.active) { currentPage = 0; return }
        if (!workbench.loginAccount(accountId)) return
        workbench.chooseLogSection("startup")
        goToTasksAfterLogin = true
        finishLoginNavigation()
    }

    function startProcessing(action) {
        if (!workbench.start(action)) return
        workbench.chooseLogSection(action.indexOf("scan") === 0 ? "scan" : "task_info")
        if (window.appState && window.appState.activeRunId > 0)
            workbench.chooseLogRun(window.appState.activeRunId)
        returnToTasksWhenIdle = true
        currentPage = 1
        finishProcessingNavigation()
    }
    function startRedoFromHistory(taskIds, actionLabel) {
        if (!workbench.redoRunTasks(taskIds, actionLabel || "重做处理")) return
        workbench.chooseLogSection("task_info")
        if (window.appState && window.appState.activeRunId > 0)
            workbench.chooseLogRun(window.appState.activeRunId)
        returnToTasksWhenIdle = false
        currentPage = 1
    }
    function startRescoreFromHistory(taskIds) {
        if (!workbench.rescoreRunTasks(taskIds)) return
        workbench.chooseLogSection("task_info")
        if (window.appState && window.appState.activeRunId > 0)
            workbench.chooseLogRun(window.appState.activeRunId)
        returnToTasksWhenIdle = false
        currentPage = 1
    }
    function toggleLogRun(runId) {
        if (workbench.activeLogRunId === runId) workbench.chooseLogRun(-1)
        else { workbench.chooseLogRun(runId); activity.followTail = true; activity.followLatest() }
    }
    function openRunLogs(runId, preferIssue) {
        workbench.chooseLogRun(runId)
        workbench.chooseLogSection(preferIssue ? "issue" : runId === 0 ? "startup" : "task_info")
        currentPage = 1
        activity.followTail = true
        activity.followLatest()
    }
    function openTaskRun(runId) {
        currentPage = 3
        workbench.markRunsRead()
        dismissedFinishedRunId = runId
        if (runId > 0) taskHistoryView.expandRun(runId)
    }
    function openTaskRunFromTray(runId) { openTaskRun(runId) }

    function resetTaskPosition() { if (taskList) { taskList.currentIndex = -1; taskList.positionViewAtBeginning() } }
    function focusFirstTask() {
        if (taskList.count === 0) return
        taskList.currentIndex = 0
        taskList.positionViewAtBeginning()
        Qt.callLater(function() {
            const first = taskList.itemAtIndex(0)
            if (first) first.focusTask()
        })
    }
    function clearTaskFilters() {
        searchInput.clear()
        workbench.resetFilters()
        resetTaskPosition()
        searchInput.forceActiveFocus()
    }

    Shortcut { sequences: [StandardKey.Find]; onActivated: { window.currentPage = 0; searchInput.forceActiveFocus(); searchInput.selectAll() } }
    Shortcut { sequence: StandardKey.Quit; onActivated: { window.allowQuit = true; Qt.quit() } }

    RowLayout {
        anchors.fill: parent; spacing: 0
        Rectangle {
            Layout.preferredWidth: window.width < 1100 ? 224 : 244
            Layout.minimumWidth: Layout.preferredWidth; Layout.maximumWidth: Layout.preferredWidth
            Layout.fillHeight: true; Layout.minimumHeight: 0
            color: Theme.sidebar
            Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.line }
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 16; spacing: 4
                RowLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 4; Layout.topMargin: window.compactHeight ? 12 : 20
                    Layout.bottomMargin: window.compactHeight ? 24 : 32; spacing: 8
                    Image { source: "icons/app.svg"; sourceSize.width: 80; sourceSize.height: 80; Layout.preferredWidth: 32; Layout.preferredHeight: 32 }
                    UiText { objectName: "projectName"; text: "UnipusAI-Helper"; font.pixelSize: window.width < 1100 ? 16 : 17; font.weight: Font.DemiBold; Layout.fillWidth: true }
                }
                NavItem { objectName: "accountsPage"; Layout.fillWidth: true; text: "账号管理"; iconName: "account"; selected: window.currentPage === 2; onClicked: window.currentPage = 2 }
                NavItem { objectName: "tasksPage"; Layout.fillWidth: true; text: "课程任务"; iconName: "list"; selected: window.currentPage === 0; onClicked: window.currentPage = 0 }
                NavItem {
                    objectName: "taskRunsPage"; Layout.fillWidth: true; text: "任务处理"; iconName: "play"
                    selected: window.currentPage === 3
                    count: workbench.unreadRunCount > 0 ? ("+" + workbench.unreadRunCount + " 新")
                           : ((window.appState.taskRuns || []).length > 0 ? String((window.appState.taskRuns || []).length) : "")
                    onClicked: { window.currentPage = 3; workbench.markRunsRead() }
                }
                NavItem { objectName: "logsPage"; Layout.fillWidth: true; text: "运行日志"; iconName: "logs"; selected: window.currentPage === 1; onClicked: window.currentPage = 1 }
                NavItem { objectName: "settingsPage"; Layout.fillWidth: true; text: "配置"; iconName: "page"; selected: false; onClicked: { settingsWindow.show(); settingsWindow.raise(); settingsWindow.requestActivate() } }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line; Layout.topMargin: 16; Layout.bottomMargin: 12 }
                RowLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 8; Layout.rightMargin: 8; Layout.bottomMargin: 8
                    UiText { text: "课程目录"; color: Theme.secondary; font.pixelSize: 13; Layout.fillWidth: true }
                    UiText { text: workbench.units.length ? workbench.units.length + " 个单元" : "待扫描"; color: Theme.muted; font.pixelSize: 13 }
                }
                NavItem {
                    objectName: "allUnits"; Layout.fillWidth: true; text: "全部单元"; iconName: "layers"
                    selected: window.currentPage === 0 && workbench.activeUnit === "all"
                    count: summary.total > 0 ? summary.total : ""
                    onClicked: { workbench.chooseUnit("all"); window.currentPage = 0; window.resetTaskPosition() }
                }
                ListView {
                    id: unitList; objectName: "unitList"
                    Layout.fillHeight: true; Layout.fillWidth: true; Layout.minimumHeight: 0
                    Layout.topMargin: 8; clip: true; spacing: 4; model: workbench.units
                    delegate: Button {
                        id: unitButton
                        required property var modelData
                        readonly property bool selected: workbench.activeUnit === modelData.name && window.currentPage === 0
                        objectName: "unit_" + modelData.name
                        width: unitList.width; height: 60
                        leftPadding: 12; rightPadding: 12; hoverEnabled: true
                        Accessible.name: modelData.name + "，已完成 " + modelData.done + " / " + modelData.total
                        onClicked: { workbench.chooseUnit(modelData.name); window.currentPage = 0; window.resetTaskPosition() }
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        background: Rectangle {
                            radius: 8; color: unitButton.selected ? Theme.navigation : unitButton.hovered ? Theme.hover : "transparent"
                            border.width: unitButton.activeFocus ? 1 : 0; border.color: Theme.accent
                        }
                        contentItem: ColumnLayout {
                            spacing: 6
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                UiText { text: unitButton.modelData.name; font.pixelSize: 14; font.weight: Font.Medium; Layout.fillWidth: true }
                                UiText { text: unitButton.modelData.done + "/" + unitButton.modelData.total; font.pixelSize: 13; color: Theme.secondary; font.features: { "tnum": 1 } }
                            }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                UiText { text: (unitButton.modelData.total - unitButton.modelData.done) + " 项未完成"; font.pixelSize: 13; color: Theme.muted; Layout.fillWidth: true }
                                ProgressTrack { Layout.preferredWidth: 68; implicitHeight: 4; value: unitButton.modelData.done / Math.max(1, unitButton.modelData.total); Accessible.ignored: true }
                            }
                        }
                        ToolTip.visible: hovered && modelData.title !== ""
                        ToolTip.text: modelData.title
                        ToolTip.delay: 650
                    }
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                }
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 1
                    Layout.topMargin: 12; Layout.bottomMargin: 8; color: Theme.line
                }
                ColumnLayout {
                    objectName: "githubInfo"
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    Layout.leftMargin: 8; Layout.rightMargin: 8; spacing: 8
                    RowLayout {
                        Layout.fillWidth: true; spacing: 8
                        Icon { name: "github"; Layout.preferredWidth: 18; Layout.preferredHeight: 18 }
                        UiText { objectName: "githubLabel"; text: "GitHub 地址"; color: Theme.secondary; font.pixelSize: 13; Layout.fillWidth: true }
                    }
                    TextEdit {
                        objectName: "githubAddress"
                        Layout.fillWidth: true; Layout.minimumWidth: 0
                        text: "github.com/YSJohnson/UnipusAI-Helper"
                        readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText
                        wrapMode: TextEdit.Wrap
                        font.family: Theme.fontFamily; font.pixelSize: 13; font.weight: Font.Normal
                        font.hintingPreference: Font.PreferFullHinting; renderType: TextEdit.NativeRendering
                        color: Theme.muted; selectedTextColor: "white"; selectionColor: Theme.accentFill
                        Accessible.name: "GitHub 地址：" + text
                    }
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumWidth: 0; Layout.minimumHeight: 0
            Layout.leftMargin: window.pageMargin; Layout.rightMargin: window.pageMargin; spacing: 0
            RowLayout {
                Layout.fillWidth: true; Layout.preferredHeight: window.compactHeight ? 64 : 72
                Layout.topMargin: window.compactHeight ? 16 : 24; Layout.bottomMargin: window.compactHeight ? 16 : 20; spacing: 24
                ColumnLayout {
                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 4
                    UiText {
                        text: window.currentPage === 2 ? "账号管理"
                              : window.currentPage === 3 ? "任务处理"
                              : window.currentPage === 1 ? "运行日志"
                              : workbench.activeUnit === "all" ? "全部课程任务" : workbench.activeUnit
                        font.pixelSize: window.compactHeight ? 28 : 30; font.weight: Font.DemiBold; Layout.fillWidth: true
                    }
                    UiText { visible: window.currentPage === 0 && summary.unitTitle !== ""; text: summary.unitTitle; color: Theme.secondary; font.pixelSize: 13; Layout.fillWidth: true }
                    UiText { visible: window.currentPage === 2; text: "选择一个已保存的账号登录，可随时切换"; color: Theme.secondary; font.pixelSize: 13; Layout.fillWidth: true }
                    UiText { visible: window.currentPage === 3; text: "按轮次折叠记录每轮处理的任务；点击行展开查看具体任务点，并可直接重做低分/跳过或查分"; color: Theme.secondary; font.pixelSize: 13; Layout.fillWidth: true }
                }
                AccountSummary {
                    objectName: "accountDetails"; Layout.fillWidth: false; Layout.preferredWidth: window.width < 1100 ? 296 : 352
                    Layout.minimumWidth: 296; Layout.maximumWidth: Layout.preferredWidth
                    account: window.appState.account; model: window.appState.model; status: window.appState.status
                    apiConfigured: !!window.appState.apiConfigured; apiTesting: !!window.appState.apiTesting
                    answerApiEnabled: !!window.appState.answerApiEnabled
                    apiStatus: window.appState.apiStatus || ""; apiOk: !!window.appState.apiOk; apiFail: !!window.appState.apiFail
                    busy: window.busy; ready: !!window.appState.ready; hasError: !!window.appState.error
                    onTestApiRequested: workbench.testApi()
                }
            }
            CourseOverview {
                objectName: "courseOverview"; visible: window.currentPage === 0
                Layout.fillWidth: true; Layout.bottomMargin: window.compactHeight ? 12 : 16
                counts: summary.counts; compact: window.width < 1100 || window.compactHeight
            }
            RowLayout {
                visible: window.currentPage === 0 || window.currentPage === 1
                Layout.fillWidth: true; Layout.bottomMargin: window.compactHeight ? 12 : 16; spacing: 12
                ActionButton {
                    objectName: "scanAll"; visible: window.currentPage === 0; text: "扫描全部单元"; iconName: "refresh"; implicitHeight: window.compactHeight ? 36 : 40
                    primary: true; leftPadding: 20; rightPadding: 20
                    hint: "读取当前教材全部单元的任务"; enabled: window.appState.ready && !window.busy; onClicked: workbench.start("scan")
                }
                ActionButton {
                    objectName: "scanUnit"; visible: window.currentPage === 0; text: "扫描当前单元"; iconName: "layers"; implicitHeight: window.compactHeight ? 36 : 40
                    hint: "读取课程浏览器当前所在的单元"; enabled: window.appState.ready && !window.busy; onClicked: workbench.start("scan_unit")
                }
                ActionButton {
                    objectName: "scanHomework"; visible: window.currentPage === 0; text: "扫描我的作业"; iconName: "list"; implicitHeight: window.compactHeight ? 36 : 40
                    hint: "读取「我的作业」的待作答、批阅中、已批阅，已批阅的同时读取分数；作业提交后无法修改，扫描后默认不勾选；作答完毕后不自动提交，需在浏览器中手动提交"; enabled: window.appState.ready && !window.busy; onClicked: workbench.start("scan_homework")
                }
                ActionButton {
                    objectName: "processPage"; visible: window.currentPage === 0; text: "处理当前页"; iconName: "page"; implicitHeight: window.compactHeight ? 36 : 40
                    hint: "直接处理课程浏览器中已打开的题目"; enabled: window.appState.ready && !window.busy; onClicked: quickDialog.open()
                }
                RowLayout {
                    id: logSectionsRow; objectName: "logSections"; visible: window.currentPage === 1; spacing: 4
                    Repeater {
                        model: window.appState.logSections || []
                        Button {
                            id: sectionButton
                            required property var modelData
                            readonly property bool selected: workbench.activeLogSection === modelData.id
                            readonly property bool alert: modelData.id === "issue" && (modelData.count || 0) > 0
                            readonly property bool warn: modelData.id === "task_result" && (modelData.warnings || 0) > 0
                            objectName: "logSection_" + modelData.id
                            implicitWidth: sectionText.implicitWidth + (window.width < 1100 ? 12 : 16); implicitHeight: 32; hoverEnabled: true
                            onClicked: { workbench.chooseLogSection(modelData.id); activity.followTail = true; activity.followLatest() }
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            ToolTip.visible: hovered; ToolTip.delay: 650; ToolTip.text: modelData.title
                            Accessible.name: modelData.title + "，" + (modelData.count || 0) + " 条"
                            background: Rectangle { radius: 7; color: sectionButton.selected ? Theme.navigation : sectionButton.hovered ? Theme.hover : "transparent"; border.width: sectionButton.selected || sectionButton.activeFocus ? 1 : 0; border.color: sectionButton.activeFocus ? Theme.accent : Theme.selectionLine }
                            contentItem: UiText { id: sectionText; text: sectionButton.modelData.name + (window.width < 1100 ? " " : "  ") + (sectionButton.modelData.count || 0); font.pixelSize: 13; font.weight: sectionButton.selected ? Font.DemiBold : Font.Medium; color: sectionButton.alert ? Theme.error : sectionButton.warn ? Theme.warning : sectionButton.selected ? Theme.ink : Theme.secondary; horizontalAlignment: Text.AlignHCenter }
                        }
                    }
                }
                Item { Layout.fillWidth: true }
                ActionButton {
                    objectName: "restartBrowser"; visible: window.currentPage === 0; text: "重启浏览器"; iconName: "refresh"; quiet: true
                    implicitHeight: window.compactHeight ? 36 : 40
                    enabled: !window.busy; onClicked: workbench.restartBrowser()
                }
                ActionButton {
                    id: clearLogSelectionButton; objectName: "clearLogSelection"
                    visible: window.currentPage === 1 && window.logViewMode === "list" && activity.selectedCount > 0 && window.logSelectionInToolbar
                    text: "取消选择"; quiet: true; implicitHeight: 40; hint: "清空当前选中的日志行（Esc）"
                    onClicked: { activity.clearSelection(); activity.forceActiveFocus() }
                }
                ActionButton {
                    id: copySelectedLogsButton; objectName: "copySelectedLogs"
                    visible: window.currentPage === 1 && window.logViewMode === "list" && activity.selectedCount > 0 && window.logSelectionInToolbar
                    text: "复制所选（" + activity.selectedCount + " 条）"; iconName: "copy"; implicitHeight: 40
                    hint: "复制选中的日志行（Ctrl+C）；在列表中拖动框选，Shift/Ctrl 单击可连选或增减"
                    onClicked: { activity.copySelection(); activity.forceActiveFocus() }
                }
                Rectangle {
                    id: logViewModeToggle; objectName: "logViewModeToggle"; visible: window.currentPage === 1 && window.logToolsTier < 3
                    implicitWidth: modeRow.implicitWidth + 8; implicitHeight: 40
                    radius: 8; color: Theme.raised; border.color: Theme.line
                    Row {
                        id: modeRow; anchors.centerIn: parent; spacing: 2
                        Repeater {
                            model: [{ "mode": "list", "label": "列表", "icon": "list", "name": "logModeList", "tip": "列表模式：点选、框选、右键菜单" },
                                    { "mode": "text", "label": "文本", "icon": "page", "name": "logModeText", "tip": "文本模式：像记事本一样自由划选任意片段" }]
                            Button {
                                id: modeButton
                                required property var modelData
                                readonly property bool selected: window.logViewMode === modelData.mode
                                objectName: modelData.name
                                readonly property bool iconOnly: window.logToolsTier > 0
                                implicitWidth: iconOnly ? 30 : Math.ceil(modeLabelMetrics.advanceWidth) + 20; implicitHeight: 32; hoverEnabled: true
                                onClicked: window.setLogViewMode(modelData.mode)
                                HoverHandler { cursorShape: Qt.PointingHandCursor }
                                ToolTip.visible: hovered; ToolTip.delay: 650; ToolTip.text: modelData.tip
                                Accessible.name: modelData.label + "模式"
                                background: Rectangle { radius: 6; color: modeButton.selected ? Theme.navigation : modeButton.hovered ? Theme.hover : "transparent" }
                                contentItem: Item {
                                    UiText { visible: !modeButton.iconOnly; anchors.fill: parent; text: modeButton.modelData.label; font.pixelSize: 13; font.weight: modeButton.selected ? Font.DemiBold : Font.Medium; color: modeButton.selected ? Theme.ink : Theme.secondary; horizontalAlignment: Text.AlignHCenter }
                                    Icon { visible: modeButton.iconOnly; anchors.centerIn: parent; width: 16; height: 16; name: modeButton.modelData.icon }
                                }
                            }
                        }
                    }
                }
                // 分裂复制按钮：左侧复制本区，右侧 ▾ 展开更多复制与导出
                Rectangle {
                    id: copyLogsGroup; objectName: "copyLogsGroup"; visible: window.currentPage === 1
                    implicitWidth: copyLogsRow.implicitWidth; implicitHeight: 40
                    radius: 8; color: Theme.surface; border.color: Theme.line
                    Row {
                        id: copyLogsRow; anchors.fill: parent
                        ActionButton {
                            id: copyLogsButton; objectName: "copyLogs"; quiet: true; positive: window.logCopyFeedback
                            readonly property bool compact: window.logToolsTier >= 2
                            enabled: (window.appState.logs || []).length > 0
                            text: compact ? "" : window.logCopyFeedback ? "已复制" : "复制本区日志"; iconName: window.logCopyFeedback ? "check" : "copy"
                            Accessible.name: window.logCopyFeedback ? "已复制" : "复制本区日志"
                            implicitHeight: 40; implicitWidth: compact ? 40 : copyLogsSizer.implicitWidth
                            leftPadding: compact ? 0 : 14; rightPadding: compact ? 0 : 14
                            hint: workbench.activeLogSection === "issue"
                                  ? "复制异常区的日志与全部诊断报告，可直接粘贴给 AI 排查"
                                  : workbench.activeLogSection === "task_result"
                                  ? "复制全部提醒与成功记录（含跳过提示），可直接粘贴给 AI 对应处理"
                                  : "复制当前分区的日志，可直接粘贴给 AI"
                            onClicked: { workbench.copyLogs(); window.flashLogCopied(true) }
                        }
                        Rectangle { width: 1; height: parent.height; color: Theme.line }
                        ActionButton {
                            id: copyLogsMenuTrigger; objectName: "copyLogsMenuTrigger"; quiet: true
                            text: "▾"; implicitWidth: copyLogsButton.compact ? 28 : 32; implicitHeight: 40; leftPadding: 0; rightPadding: 0
                            hint: "更多复制与导出选项"; Accessible.name: "更多复制与导出选项"
                            onClicked: copyLogsMenu.popup(copyLogsMenuTrigger, copyLogsMenuTrigger.width - copyLogsMenu.width, copyLogsMenuTrigger.height + 4)
                        }
                    }
                    LogMenu {
                        id: copyLogsMenu; objectName: "copyLogsMenu"; implicitWidth: 284
                        LogMenuItem {
                            objectName: "menuCopyAiBundle"
                            text: window.expandedLogRun && window.expandedLogRun.id > 0
                                  ? "一键复制第 " + window.expandedLogRun.id + " 轮 AI 排查包"
                                  : "一键复制 AI 排查包"
                            onTriggered: window.flashLogCopied(workbench.copyAiBundle())
                        }
                        LogMenuItem {
                            objectName: "menuCopySection"
                            text: window.expandedLogRun && window.expandedLogRun.id > 0
                                  ? "复制第 " + window.expandedLogRun.id + " 轮本区日志"
                                  : "复制本区日志"
                            enabled: (window.appState.logs || []).length > 0
                            onTriggered: { workbench.copyLogs(); window.flashLogCopied(true) }
                        }
                        LogMenuItem {
                            objectName: "menuCopyAllTimeline"
                            text: window.expandedLogRun && window.expandedLogRun.id > 0
                                  ? "复制第 " + window.expandedLogRun.id + " 轮全部分区（时间线）"
                                  : "复制全部分区（时间线）"
                            onTriggered: window.flashLogCopied(workbench.copyAllTimeline(0) > 0)
                        }
                        LogMenuItem {
                            objectName: "menuCopyAllRunsTimeline"
                            visible: window.expandedLogRun !== null
                            text: "复制全部轮次（总时间线）"
                            onTriggered: window.flashLogCopied(workbench.copyAllTimeline(0, true) > 0)
                        }
                        LogMenuItem { objectName: "menuCopyRecent50"; text: "复制最近 50 条（时间线）"; onTriggered: window.flashLogCopied(workbench.copyAllTimeline(50) > 0) }
                        LogMenuItem { objectName: "menuCopyRecent200"; text: "复制最近 200 条（时间线）"; onTriggered: window.flashLogCopied(workbench.copyAllTimeline(200) > 0) }
                        LogMenuSeparator {}
                        LogMenuItem { objectName: "menuExportLogs"; text: "导出全部日志到文件…"; onTriggered: workbench.exportLogs("timeline") }
                        LogMenuItem { objectName: "menuExportAiBundle"; text: "导出 AI 排查包到文件…"; onTriggered: workbench.exportLogs("ai") }
                        LogMenuItem { objectName: "menuOpenLogsFolder"; text: "打开本地日志目录"; onTriggered: workbench.openLogsFolder() }
                        LogMenuSeparator {}
                        LogMenuItem {
                            objectName: "menuToggleViewMode"
                            text: window.logViewMode === "list" ? "切换到文本模式（自由划词）" : "切换到列表模式"
                            onTriggered: window.setLogViewMode(window.logViewMode === "list" ? "text" : "list")
                        }
                    }
                }
            }
            Rectangle {
                objectName: "runFinishedBanner"
                visible: !window.busy && window.currentPage !== 2
                         && workbench.lastFinishedRun && (workbench.lastFinishedRun.id || 0) > 0
                         && workbench.lastFinishedRun.id !== window.dismissedFinishedRunId
                Layout.fillWidth: true; implicitHeight: finishedBannerRow.implicitHeight + 20; Layout.bottomMargin: 12
                color: Theme.surface; radius: 8; border.color: Theme.line
                Rectangle {
                    anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 3; radius: 2
                    color: workbench.lastFinishedRun && workbench.lastFinishedRun.hasError ? Theme.error
                           : workbench.lastFinishedRun && workbench.lastFinishedRun.status === "stopped" ? Theme.warning
                           : Theme.success
                }
                RowLayout {
                    id: finishedBannerRow
                    anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 12; anchors.topMargin: 10; anchors.bottomMargin: 10; spacing: 10
                    UiText {
                        Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 13; color: Theme.ink
                        text: workbench.lastFinishedRun && workbench.lastFinishedRun.id
                              ? (workbench.lastFinishedRun.title + " · " + (workbench.lastFinishedRun.statusLabel || "已完成")
                                 + (workbench.lastFinishedRun.summaryText ? "（" + workbench.lastFinishedRun.summaryText + "）" : ""))
                              : ""
                    }
                    ActionButton {
                        objectName: "openFinishedRunButton"
                        text: "查看明细"; accented: true; implicitHeight: 28; leftPadding: 10; rightPadding: 10
                        onClicked: window.openTaskRun(workbench.lastFinishedRun.id || 0)
                    }
                    ActionButton {
                        objectName: "dismissFinishedRunButton"
                        iconName: "close"; quiet: true; implicitHeight: 28; Accessible.name: "关闭完成提示"
                        onClicked: window.dismissedFinishedRunId = workbench.lastFinishedRun.id || 0
                    }
                }
            }
            Rectangle {
                visible: !!window.appState.error || workbench.notice !== ""
                Layout.fillWidth: true; implicitHeight: noticeText.implicitHeight + 24; Layout.bottomMargin: 12
                color: Theme.surface; radius: 8; border.color: Theme.line
                RowLayout {
                    anchors.fill: parent; anchors.margins: 12; spacing: 12
                    UiText { id: noticeText; text: workbench.notice || window.appState.error || ""; color: window.appState.error ? Theme.error : Theme.secondary; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    ActionButton { visible: workbench.notice !== ""; iconName: "close"; quiet: true; Accessible.name: "关闭提示"; onClicked: workbench.dismissNotice() }
                }
            }
            Rectangle {
                objectName: "taskSurface"; visible: window.currentPage === 0
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0; Layout.minimumWidth: 0
                color: Theme.surface; radius: 12; border.color: Theme.line
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 1; spacing: 0
                    Item {
                        Layout.fillWidth: true; Layout.preferredHeight: window.compactHeight ? 48 : 56
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16; spacing: 12
                            RowLayout {
                                spacing: 8
                                Repeater {
                                    model: [{key:"all",title:"全部"},{key:"pending",title:"未完成"},{key:"required",title:"必修"},{key:"redo",title:"低分重做"},{key:"done",title:"已完成"}]
                                    Button {
                                        id: filterButton
                                        required property var modelData
                                        readonly property bool selected: workbench.activeFilter === modelData.key
                                        objectName: "filter_" + modelData.key
                                        implicitWidth: filterText.implicitWidth + 20; implicitHeight: 32; hoverEnabled: true
                                        onClicked: { workbench.chooseFilter(modelData.key); window.resetTaskPosition() }
                                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                                        Accessible.name: modelData.title
                                        background: Rectangle { radius: 7; color: filterButton.selected ? Theme.navigation : filterButton.hovered ? Theme.hover : "transparent"; border.width: filterButton.selected || filterButton.activeFocus ? 1 : 0; border.color: filterButton.activeFocus ? Theme.accent : Theme.selectionLine }
                                        contentItem: UiText { id: filterText; text: filterButton.modelData.title + "  " + summary.counts[filterButton.modelData.key]; font.pixelSize: 13; font.weight: filterButton.selected ? Font.DemiBold : Font.Medium; color: filterButton.modelData.key === "required" ? Theme.compulsory : filterButton.selected ? Theme.ink : Theme.secondary; horizontalAlignment: Text.AlignHCenter }
                                    }
                                }
                            }
                            Item { Layout.fillWidth: true }
                            TextField {
                                id: searchInput; objectName: "taskSearch"
                                Layout.preferredWidth: window.width < 1100 ? 152 : 240; Layout.minimumWidth: 120
                                implicitHeight: 32; placeholderText: "搜索任务"; color: Theme.ink; placeholderTextColor: Theme.muted
                                font.family: Theme.fontFamily; font.weight: Font.Medium; font.pixelSize: 13
                                font.hintingPreference: Font.PreferFullHinting; renderType: Text.NativeRendering
                                leftPadding: 32; rightPadding: 28; selectByMouse: true
                                Accessible.name: "搜索任务"; onTextChanged: { workbench.search(text); window.resetTaskPosition() }
                                Keys.onEscapePressed: { if (text !== "") clear(); else window.focusFirstTask() }
                                Keys.onReturnPressed: window.focusFirstTask()
                                Keys.onEnterPressed: window.focusFirstTask()
                                Keys.onDownPressed: window.focusFirstTask()
                                background: Rectangle { radius: 7; color: Theme.raised; border.width: 1; border.color: searchInput.activeFocus ? Theme.accent : Theme.line }
                                Icon { x: 8; anchors.verticalCenter: parent.verticalCenter; name: "search"; width: 16; height: 16 }
                                ActionButton { objectName: "clearSearch"; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; width: 28; height: 28; leftPadding: 6; rightPadding: 6; visible: searchInput.text !== ""; quiet: true; iconName: "close"; Accessible.name: "清空搜索"; hint: "清空搜索（Esc）"; onClicked: { searchInput.clear(); searchInput.forceActiveFocus() } }
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; Layout.preferredHeight: 36; color: Theme.raised
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 24; anchors.rightMargin: 16; spacing: 12
                            UiCheck {
                                objectName: "selectAllTasks"; text: "全选 · " + summary.selectableVisible + " 项"
                                hint: "仅选择当前列表中的可选任务，不影响其他单元或被筛选隐藏的选择"
                                checkState: summary.allChecked ? Qt.Checked : summary.someChecked ? Qt.PartiallyChecked : Qt.Unchecked
                                enabled: !window.busy && summary.selectableVisible > 0; onClicked: workbench.toggleVisible()
                            }
                            Item { Layout.fillWidth: true }
                            ActionButton { objectName: "selectPending"; text: "选择未完成必修"; accented: true; quiet: true; implicitHeight: 32; hint: "只调整当前列表，不影响隐藏任务的选择"; enabled: !window.busy && summary.selectableVisible > 0; onClicked: workbench.selectVisible("pending") }
                            ActionButton { objectName: "selectLowScore"; text: "选择低分重做"; quiet: true; implicitHeight: 32; hint: "选择本次运行后分数低于达标线的已完成任务"; enabled: !window.busy && summary.counts.redo > 0; onClicked: workbench.selectVisible("redo") }
                            Rectangle { width: 1; height: 16; color: Theme.line }
                            ActionButton { objectName: "clearSelection"; text: "清空全部选择"; hint: "清空所有单元的选择，包括筛选隐藏的任务"; quiet: true; implicitHeight: 32; enabled: !window.busy && summary.selected > 0; onClicked: workbench.clearSelection() }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; Layout.preferredHeight: 32; color: Theme.surface
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.line }
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 60; anchors.rightMargin: 24; spacing: 16
                            UiText { text: "任务名称"; color: Theme.muted; font.pixelSize: 13; Layout.fillWidth: true }
                            UiText { text: "要求"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 48; horizontalAlignment: Text.AlignHCenter }
                            UiText { text: "计分"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 64; horizontalAlignment: Text.AlignHCenter }
                            UiText { text: "分数"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 64; horizontalAlignment: Text.AlignHCenter }
                            UiText { text: "状态"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 72; horizontalAlignment: Text.AlignHCenter }
                            Item { Layout.preferredWidth: 78; Layout.preferredHeight: 1 }
                        }
                    }
                    ListView {
                        id: taskList; objectName: "taskList"
                        Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0; Layout.bottomMargin: 8
                        clip: true; model: taskModel; currentIndex: -1
                        boundsBehavior: Flickable.StopAtBounds
                        delegate: TaskRow {
                            width: taskList.width; editable: !window.busy
                            onQuestionDetailsRequested: function(taskId) {
                                questionDialog.taskId = taskId
                                questionDialog.open()
                            }
                        }
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                        ColumnLayout {
                            anchors.centerIn: parent; width: Math.min(400, parent.width - 64); spacing: 12
                            visible: taskList.count === 0
                            UiText { text: summary.total ? "没有匹配的任务" : window.appState.ready ? "还没有课程任务" : window.appState.operation === "login" ? "正在登录 U 校园" : "尚未登录账号"; font.pixelSize: 18; font.weight: Font.Medium; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter }
                            UiText { text: summary.total ? "试试其他关键词，或清除搜索与筛选" : window.appState.ready ? "在课程浏览器中打开目录，然后扫描课程" : window.appState.operation === "login" ? "如出现验证码，请在课程浏览器中手动完成验证" : "请先在「账号管理」中选择账号并登录"; color: Theme.muted; font.pixelSize: 13; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap }
                            ActionButton {
                                objectName: "gotoAccounts"; visible: !summary.total && !window.appState.ready && !window.busy
                                Layout.alignment: Qt.AlignHCenter; text: "前往账号管理"; iconName: "account"; primary: true
                                onClicked: window.currentPage = 2
                            }
                            ActionButton {
                                objectName: "resetTaskFilters"; visible: summary.total > 0
                                Layout.alignment: Qt.AlignHCenter; text: "清除搜索与筛选"; hint: "保留当前单元和已选任务"
                                onClicked: window.clearTaskFilters()
                            }
                        }
                    }
                }
            }
            AccountManager {
                id: accountManager; objectName: "accountManager"
                visible: window.currentPage === 2
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                accounts: workbench.accounts; busy: window.busy; compact: window.compactHeight
                loggingIn: window.appState.operation === "login"; status: window.appState.status || ""
                onLoginRequested: function(accountId) { window.loginAccount(accountId) }
                onLogsRequested: window.currentPage = 1
            }
            TaskHistoryView {
                id: taskHistoryView
                visible: window.currentPage === 3
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0; Layout.bottomMargin: 16
                runs: window.appState.taskRuns || []
                busy: window.busy; ready: !!window.appState.ready; compact: window.compactHeight
                onRedoTasksRequested: function(taskIds, label) { window.startRedoFromHistory(taskIds, label) }
                onRescoreTasksRequested: function(taskIds) { window.startRescoreFromHistory(taskIds) }
                onOpenRunLogsRequested: function(runId, preferIssue) { window.openRunLogs(runId, preferIssue) }
                onGoToTasksRequested: window.currentPage = 0
            }
            Rectangle {
                visible: window.currentPage === 1; Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                color: Theme.surface; radius: 12; border.color: Theme.line; clip: true
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: window.hasLogRuns ? 1 : 0; spacing: 0

                    // 轮次折叠表头（存在操作轮次时显示）
                    Rectangle {
                        objectName: "logRunsTableHeader"
                        visible: window.hasLogRuns
                        Layout.fillWidth: true; Layout.preferredHeight: 34
                        color: Theme.raised
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.line }
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16; spacing: 12
                            UiText { text: "日志轮次（默认折叠，点击某轮就地展开）"; color: Theme.muted; font.pixelSize: 13; Layout.fillWidth: true }
                            UiText { visible: window.width >= 1100; text: "错误与提醒"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 144 }
                            UiText { text: "状态"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 64; horizontalAlignment: Text.AlignHCenter }
                            UiText { text: "单轮快捷复制"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 186; horizontalAlignment: Text.AlignRight }
                        }
                    }

                    // 上段折叠轮次列表（未展开任何轮次时占满显示全部轮次）
                    Flickable {
                        id: runsBeforeFlick
                        visible: window.hasLogRuns && window.logRunsBefore.length > 0
                        Layout.fillWidth: true
                        Layout.fillHeight: window.expandedLogRun === null
                        Layout.preferredHeight: window.expandedLogRun === null ? 0 : Math.min(runsBeforeCol.implicitHeight, 150)
                        contentHeight: runsBeforeCol.implicitHeight
                        clip: true; boundsBehavior: Flickable.StopAtBounds
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                        Column {
                            id: runsBeforeCol; width: runsBeforeFlick.width
                            Repeater {
                                model: window.logRunsBefore
                                LogRunRow {
                                    required property var modelData
                                    width: runsBeforeCol.width; run: modelData; expanded: false; compact: window.width < 1100
                                    onToggleRequested: function(rid) { window.toggleLogRun(rid) }
                                    onCopyRunTimelineRequested: function(rid) { window.flashLogCopied(workbench.copyRunLogs(rid, "timeline")) }
                                    onCopyRunAiBundleRequested: function(rid) { window.flashLogCopied(workbench.copyRunLogs(rid, "ai")) }
                                }
                            }
                        }
                    }

                    // 当前展开的轮次表头与工具子栏
                    LogRunRow {
                        visible: window.expandedLogRun !== null
                        Layout.fillWidth: true
                        run: window.expandedLogRun || ({}); expanded: true; compact: window.width < 1100
                        onToggleRequested: function(rid) { window.toggleLogRun(rid) }
                        onCopyRunTimelineRequested: function(rid) { window.flashLogCopied(workbench.copyRunLogs(rid, "timeline")) }
                        onCopyRunAiBundleRequested: function(rid) { window.flashLogCopied(workbench.copyRunLogs(rid, "ai")) }
                    }
                    Rectangle {
                        objectName: "logExpandedSubbar"
                        visible: window.expandedLogRun !== null
                        Layout.fillWidth: true; Layout.preferredHeight: 34
                        color: "#1c1d21"
                        Rectangle { anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 2; color: Theme.accent }
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 12; spacing: 8
                            UiText {
                                Layout.fillWidth: true; font.pixelSize: 12; color: Theme.muted
                                text: window.expandedLogRun ? ("当前仅显示：" + (window.expandedLogRun.title || "") + " · 复制/排查包仅含本轮") : ""
                            }
                            ActionButton {
                                objectName: "logJumpToTaskRun"
                                visible: window.expandedLogRun && window.expandedLogRun.kind === "task"
                                text: "查看本轮任务点"; quiet: true; accented: true; implicitHeight: 26; leftPadding: 8; rightPadding: 8
                                onClicked: window.openTaskRun(window.expandedLogRun.id)
                            }
                            ActionButton {
                                objectName: "collapseExpandedLogRun"
                                text: "收起本轮 ▴"; quiet: true; implicitHeight: 26; leftPadding: 8; rightPadding: 8
                                onClicked: workbench.chooseLogRun(-1)
                            }
                        }
                    }

                    // 唯一日志正文容器（未产生任何轮次时直接展示，展开某轮时就地嵌入中段）
                    Item {
                        Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                        visible: !window.hasLogRuns || window.expandedLogRun !== null
                        Rectangle {
                            visible: window.expandedLogRun !== null
                            anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
                            width: 2; color: Theme.accent; z: 4
                        }
                        LogView {
                            id: activity; objectName: "allActivity"; anchors.fill: parent; anchors.margins: 12
                            visible: window.logViewMode === "list"
                            logModel: workbench.logModel; sectionKey: workbench.activeLogSection; runKey: workbench.activeLogRunId
                            emptyText: workbench.activeLogSection === "issue" ? "暂无异常"
                                       : workbench.activeLogSection === "task_result" ? "暂无提醒或成功记录"
                                       : "本区暂无日志"
                            onCopyIncidentRequested: function(incidentId) { workbench.copyIncident(incidentId) }
                            onCopySelectionRequested: function(logIds) { workbench.copySelectedLogs(logIds) }
                            onCopyLineRequested: function(logId, messageOnly) { workbench.copySingleLog(logId, messageOnly) }
                            onCopyContextRequested: function(logId) { workbench.copyLogContext(logId, 10) }
                            onCopySectionRequested: { workbench.copyLogs(); window.flashLogCopied(true) }
                            onCopyAiBundleRequested: window.flashLogCopied(workbench.copyAiBundle())
                            onCopyAllTimelineRequested: window.flashLogCopied(workbench.copyAllTimeline(0) > 0)
                            onCopySelectedMessagesRequested: function(logIds) { workbench.copySelectedMessages(logIds) }
                            onSwitchToTextModeRequested: window.setLogViewMode("text")
                            onOpenLogsFolderRequested: workbench.openLogsFolder()
                        }
                        LogTextPane {
                            id: logTextPane; anchors.fill: parent; anchors.margins: 12
                            visible: window.logViewMode === "text"
                            logModel: workbench.logModel; sectionKey: workbench.activeLogSection; runKey: workbench.activeLogRunId
                            fetchText: function() { return workbench.getSectionPlainText() }
                            emptyText: activity.emptyText
                            onCopySectionRequested: { workbench.copyLogs(); window.flashLogCopied(true) }
                            onCopyAiBundleRequested: window.flashLogCopied(workbench.copyAiBundle())
                            onSwitchToListRequested: window.setLogViewMode("list")
                        }
                        Row {
                            objectName: "logSelectionFloating"; visible: window.logViewMode === "list" && activity.selectedCount > 0 && !window.logSelectionInToolbar
                            anchors.left: parent.left; anchors.bottom: parent.bottom; anchors.margins: 24; spacing: 8
                            ActionButton {
                                objectName: "copySelectedLogsFloating"; primary: true; iconName: "copy"
                                text: "复制所选（" + activity.selectedCount + " 条）"
                                hint: "复制选中的日志行（Ctrl+C）；在列表中拖动框选，Shift/Ctrl 单击可连选或增减"
                                onClicked: { activity.copySelection(); activity.forceActiveFocus() }
                            }
                            ActionButton {
                                objectName: "clearLogSelectionFloating"; text: "取消选择"; hint: "清空当前选中的日志行（Esc）"
                                onClicked: { activity.clearSelection(); activity.forceActiveFocus() }
                            }
                        }
                        ActionButton {
                            objectName: "latestLogs"; visible: window.logViewMode === "list" && !activity.followTail && !activity.atYEnd && activity.count > 0
                            anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 24
                            text: "回到最新"; onClicked: { activity.followTail = true; activity.followLatest() }
                        }
                    }

                    // 下段折叠轮次列表
                    Flickable {
                        id: runsAfterFlick
                        visible: window.hasLogRuns && window.expandedLogRun !== null && window.logRunsAfter.length > 0
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(runsAfterCol.implicitHeight, 150)
                        contentHeight: runsAfterCol.implicitHeight
                        clip: true; boundsBehavior: Flickable.StopAtBounds
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                        Column {
                            id: runsAfterCol; width: runsAfterFlick.width
                            Repeater {
                                model: window.logRunsAfter
                                LogRunRow {
                                    required property var modelData
                                    width: runsAfterCol.width; run: modelData; expanded: false; compact: window.width < 1100
                                    onToggleRequested: function(rid) { window.toggleLogRun(rid) }
                                    onCopyRunTimelineRequested: function(rid) { window.flashLogCopied(workbench.copyRunLogs(rid, "timeline")) }
                                    onCopyRunAiBundleRequested: function(rid) { window.flashLogCopied(workbench.copyRunLogs(rid, "ai")) }
                                }
                            }
                        }
                    }
                }
            }
            Rectangle {
                objectName: "taskActions"; visible: window.currentPage === 0 || (window.busy && window.currentPage === 1)
                Layout.fillWidth: true; Layout.preferredHeight: window.compactHeight ? 64 : 76
                Layout.topMargin: window.compactHeight ? 12 : 16; Layout.bottomMargin: 16
                radius: 12; color: Theme.surface; border.color: Theme.subtleLine
                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 20; anchors.rightMargin: 16; spacing: window.width < 1100 ? 16 : 20
                    Rectangle {
                        objectName: "selectionToggle"
                        visible: window.width >= 1100; width: 28; height: 28; radius: 6
                        color: window.busy ? Theme.navigation : summary.selected > 0 ? Theme.accentFill : Theme.raised
                        border.width: window.busy || summary.selected > 0 ? 0 : 1; border.color: Theme.line
                        Icon { anchors.centerIn: parent; name: window.busy ? "play" : "check"; width: 20; height: 20; white: true; visible: window.busy || summary.selected > 0 }
                        // 总勾选框：有已选任务时点击取消全部所选，没有时勾选当前列表里可选的任务。
                        readonly property bool clickable: window.currentPage === 0 && !window.busy
                                                          && (summary.selected > 0 || summary.selectableVisible > 0)
                        function activate() {
                            if (!clickable) return
                            if (summary.selected > 0) workbench.clearSelection()
                            else workbench.toggleVisible()
                        }
                        MouseArea {
                            id: selectionToggleArea; anchors.fill: parent; hoverEnabled: true
                            enabled: parent.clickable; cursorShape: Qt.PointingHandCursor
                            onClicked: parent.activate()
                        }
                        ToolTip.visible: selectionToggleArea.containsMouse
                        ToolTip.text: summary.selected > 0 ? "取消全部所选（含其他单元和被筛选隐藏的任务）" : "勾选当前列表中可选的任务"
                        ToolTip.delay: 650
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 4
                        UiText {
                            text: window.busy ? (window.appState.progress.total > 0 ? "本次新完成 " + window.appState.progress.newlyCompleted + " · 已完成任务重跑 " + window.appState.progress.redoneCompleted + " · 已完成任务跳过 " + window.appState.progress.alreadyCompleted + " · 其他跳过 " + window.appState.progress.skipped + " / 共 " + window.appState.progress.total + " 项" : window.appState.status) : summary.selected ? "已选择 " + summary.selected + " 项任务" : "选择需要处理的任务"
                            font.pixelSize: 16; font.weight: Font.DemiBold; Layout.fillWidth: true
                        }
                        UiText {
                            objectName: "selectionDetails"
                            visible: !window.busy
                            text: summary.selectedCompleted > 0 ? "包含 " + summary.selectedCompleted + " 项已完成任务，将重新处理" + (summary.selectedHidden > 0 ? " · 另有 " + summary.selectedHidden + " 项隐藏" : "")
                                  : summary.selectedHidden > 0 ? "当前列表 " + summary.selectedVisible + " 项，另有 " + summary.selectedHidden + " 项已选"
                                  : summary.selectedUnits > 1 ? "来自 " + summary.selectedUnits + " 个单元" : "点击整行勾选 · 空格切换"
                            font.pixelSize: 13; color: summary.selectedHidden > 0 ? Theme.secondary : Theme.muted; Layout.fillWidth: true
                            HoverHandler { id: selectionHint }
                            ToolTip.visible: selectionHint.hovered
                            ToolTip.text: summary.selectedHidden > 0 ? "另有 " + summary.selectedHidden + " 项已选任务位于其他单元或被当前筛选隐藏，开始处理时也会包含这些任务" : "点击整行勾选；↑↓ 移动；空格或回车切换；Ctrl+A 全选当前列表"
                            ToolTip.delay: 650
                        }
                        ProgressTrack {
                            visible: window.busy && window.appState.progress.total > 0
                            Layout.fillWidth: true; Layout.maximumWidth: 240; implicitHeight: 4
                            value: window.appState.progress.completed / Math.max(1, window.appState.progress.total)
                        }
                    }
                    ActionButton {
                        objectName: "cancelAllSelected"; visible: window.currentPage === 0 && !window.busy && summary.selected > 0
                        text: "取消全部所选"; iconName: "close"; quiet: true; implicitHeight: window.compactHeight ? 40 : 44
                        hint: "取消当前所选的全部 " + summary.selected + " 项任务，包括其他单元和被筛选隐藏的任务"
                        enabled: !window.busy && summary.selected > 0
                        onClicked: workbench.clearSelection()
                    }
                    UiCheck { objectName: "excludeUngraded"; visible: window.currentPage === 0; text: "排除不计分题目"; hint: "开启后取消并禁止选择明确不计分的任务，计分待确认的任务仍可选择"; checked: !!window.appState.excludeUngraded; enabled: !window.busy; onClicked: workbench.excludeUngraded(checked) }
                    ActionButton {
                        objectName: "rescoreTasks"; visible: window.currentPage === 0; text: "重新查分"; iconName: "refresh"
                        implicitHeight: window.compactHeight ? 40 : 44
                        hint: "只读取分数，不作答：重新读取选中任务的学习记录，并逐个打开任务页面核对页面上显示的得分"
                        enabled: window.appState.ready && !window.busy && summary.selected > 0
                        onClicked: window.startProcessing("rescore")
                    }
                    Rectangle { visible: window.currentPage === 0; width: 1; height: 24; color: Theme.line }
                    ActionButton {
                        objectName: "startTasks"; Layout.preferredWidth: window.width < 1100 ? 136 : 164; implicitHeight: window.compactHeight ? 40 : 44
                        text: window.appState.status === "正在停止" ? "正在停止…" : window.busy ? "停止处理" : "开始处理"
                        iconName: window.busy ? "stop" : "play"; primary: !window.busy; destructive: window.busy
                        enabled: window.appState.status !== "正在停止" && window.appState.operation !== "login" && (window.busy || (window.appState.ready && summary.selected > 0))
                        onClicked: window.busy ? workbench.stop() : window.startProcessing("run")
                    }
                }
            }
            Item { visible: window.currentPage === 1 && !window.busy; Layout.preferredHeight: 24 }
        }
    }
    TaskQuestionDialog {
        id: questionDialog
        task: taskId ? (window.appState.tasks || []).find(item => item.id === taskId) || null : null
        anchors.centerIn: parent
        width: Math.min(650, window.width - 56)
        height: Math.min(570, window.height - 56)
    }
    Dialog {
        id: quickDialog; objectName: "quickDialog"; modal: true
        closePolicy: Popup.CloseOnEscape
        onOpened: cancelQuick.forceActiveFocus()
        anchors.centerIn: parent; width: 456; padding: 24
        header: UiText { text: "处理当前页"; font.pixelSize: 20; font.weight: Font.Medium; padding: 24; bottomPadding: 8 }
        onAccepted: window.startProcessing("quick")
        background: Rectangle { color: Theme.surface; radius: 16; border.color: Theme.line }
        ColumnLayout {
            width: parent.width; spacing: 24
            UiText { Layout.fillWidth: true; text: "确认处理浏览器当前打开的题目？"; wrapMode: Text.Wrap; lineHeight: 1.5; color: Theme.secondary }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Item { Layout.fillWidth: true }
                ActionButton { id: cancelQuick; objectName: "cancelQuick"; text: "取消"; onClicked: quickDialog.reject() }
                ActionButton { objectName: "confirmQuick"; text: "处理当前页"; primary: true; enabled: window.appState.ready && !window.busy; onClicked: quickDialog.accept() }
            }
        }
    }
}

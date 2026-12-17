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
    // 0 课程任务 · 1 运行日志 · 2 账号管理 · 3 任务处理 · 4 MCP 接入（启动后默认显示账号管理，由用户选择账号登录）
    property int currentPage: 2
    property int dismissedFinishedRunId: 0
    readonly property var logRuns: (appState && appState.logRuns) || []
    readonly property bool hasLogRuns: logRuns.length > 0
    readonly property int pageMargin: width < 1100 ? 20 : 24
    readonly property bool compactHeight: height < 720
    readonly property bool narrow: width < 1100
    readonly property var appState: workbench.state
    readonly property var summary: workbench.summary
    readonly property bool busy: !!appState.busy
    // 处理进行中（处理 / 查分 / 当前页）可以继续勾选「下一轮」
    readonly property bool queueMode: busy && !!appState.canQueueNext
    readonly property bool tasksEditable: !busy || queueMode
    readonly property var unitCounts: summary.counts || ({ all: 0, done: 0, pending: 0 })
    // 运行日志显示方式与复制反馈由 LogWorkspace 维护，这里保留同名入口
    property alias logViewMode: logWorkspace.viewMode
    property alias logCopyFeedback: logWorkspace.copyFeedback
    function setLogViewMode(mode) { logWorkspace.setViewMode(mode) }
    function flashLogCopied(ok) { logWorkspace.flashCopied(ok) }
    ConfigEditor { id: settingsWindow; visible: false }
    function openSettings(tab) {
        if (tab) settingsWindow.activeTab = tab
        settingsWindow.show(); settingsWindow.raise(); settingsWindow.requestActivate()
    }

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

    onAppStateChanged: { finishLoginNavigation(); followActiveRun() }
    // 停在「运行日志」页时自动跟随新开启的轮次（含自动接力的下一轮）；不在日志页时不抢切页面
    property int followedRunId: 0
    function followActiveRun() {
        const rid = appState ? (appState.activeRunId || 0) : 0
        if (rid === followedRunId) return
        followedRunId = rid
        // 延后到本次信号处理之后再切换，避免在 appState 变更回调里同步刷新造成绑定循环
        if (rid > 0 && currentPage === 1)
            Qt.callLater(function() { if (workbench.activeLogRunId !== rid) workbench.chooseLogRun(rid) })
    }
    // 进入日志页且没有选中轮次时，默认显示最新一轮
    onCurrentPageChanged: {
        if (currentPage === 1 && hasLogRuns && workbench.activeLogRunId < 0) workbench.chooseLogRun(logRuns[0].id)
    }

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

    function showActiveRunLogs(section) {
        workbench.chooseLogSection(section)
        if (window.appState && window.appState.activeRunId > 0)
            workbench.chooseLogRun(window.appState.activeRunId)
        currentPage = 1
    }
    function startProcessing(action) {
        if (!workbench.start(action)) return
        showActiveRunLogs(action.indexOf("scan") === 0 ? "scan" : "task_info")
    }
    function startRedoFromHistory(taskIds, actionLabel) {
        if (!workbench.redoRunTasks(taskIds, actionLabel || "重做处理")) return
        showActiveRunLogs("task_info")
    }
    function startRescoreFromHistory(taskIds) {
        if (!workbench.rescoreRunTasks(taskIds)) return
        showActiveRunLogs("task_info")
    }
    function openRunLogs(runId, preferIssue) {
        workbench.chooseLogRun(runId)
        workbench.chooseLogSection(preferIssue ? "issue" : runId === 0 ? "startup" : "task_info")
        currentPage = 1
        logWorkspace.activity.followTail = true
        logWorkspace.activity.followLatest()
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
                NavItem { objectName: "mcpPage"; Layout.fillWidth: true; text: "MCP 接入"; iconName: "plug"; selected: window.currentPage === 4; onClicked: window.currentPage = 4 }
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
            // ---- 52px 顶栏：页面标题（课程任务页内联单元进度）+ 状态胶囊组 ----
            RowLayout {
                objectName: "topBar"
                Layout.fillWidth: true; Layout.preferredHeight: 52; Layout.topMargin: 8; Layout.bottomMargin: 6; spacing: 14
                UiText {
                    objectName: "pageTitle"
                    text: window.currentPage === 2 ? "账号管理"
                          : window.currentPage === 3 ? "任务处理"
                          : window.currentPage === 1 ? "运行日志"
                          : window.currentPage === 4 ? "MCP 接入"
                          : workbench.activeUnit === "all" ? "全部课程任务" : workbench.activeUnit
                    font.pixelSize: 18; font.weight: Font.DemiBold
                    Layout.maximumWidth: window.narrow ? 150 : 260
                }
                RowLayout {
                    objectName: "unitProgress"
                    visible: window.currentPage === 0 && window.unitCounts.all > 0
                    spacing: 10
                    UiText {
                        objectName: "unitProgressText"
                        text: "已完成 " + window.unitCounts.done + "/" + window.unitCounts.all + " · "
                              + Math.round(100 * window.unitCounts.done / Math.max(1, window.unitCounts.all)) + "%"
                        color: Theme.secondary; font.pixelSize: 12; font.features: { "tnum": 1 }
                    }
                    ProgressTrack { objectName: "courseProgress"; visible: !window.narrow; Layout.preferredWidth: 80; implicitHeight: 4; value: window.unitCounts.done / Math.max(1, window.unitCounts.all) }
                }
                UiText {
                    text: window.currentPage === 2 ? "选择一个已保存的账号登录，可随时切换"
                          : window.currentPage === 4 ? "让外部 AI 客户端通过 MCP 调用本软件"
                          : window.currentPage === 0 && !window.narrow ? summary.unitTitle || "" : ""
                    color: Theme.muted; font.pixelSize: 12
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                }
                AccountSummary {
                    objectName: "accountDetails"
                    // 可收缩：窄窗口里先压缩账号名与模型名，不把右侧内容挤出窗口
                    Layout.fillWidth: true; Layout.minimumWidth: 240
                    Layout.preferredWidth: implicitWidth; Layout.maximumWidth: implicitWidth
                    compact: window.narrow
                    account: window.appState.account; model: window.appState.model
                    modelName: window.appState.activeModelName || window.appState.model || ""
                    profiles: window.appState.modelProfiles || []
                    activeModelId: window.appState.activeModelId || ""
                    status: window.appState.status
                    apiConfigured: !!window.appState.apiConfigured; apiTesting: !!window.appState.apiTesting
                    answerApiEnabled: !!window.appState.answerApiEnabled
                    apiStatus: window.appState.apiStatus || ""; apiOk: !!window.appState.apiOk; apiFail: !!window.appState.apiFail
                    busy: window.busy; ready: !!window.appState.ready; hasError: !!window.appState.error
                    onTestApiRequested: workbench.testApi()
                    onSwitchModelRequested: function(profileId) { workbench.switchModelProfile(profileId) }
                    onManageModelsRequested: window.openSettings("models")
                }
            }
            // ---- 课程任务：扫描按钮与搜索合并为一行 ----
            RowLayout {
                visible: window.currentPage === 0
                Layout.fillWidth: true; Layout.preferredHeight: 40; Layout.bottomMargin: 8; spacing: 8
                ActionButton {
                    objectName: "scanAll"; text: "扫描全部单元"; iconName: "refresh"; implicitHeight: 34
                    primary: true; leftPadding: 14; rightPadding: 14
                    hint: "读取当前教材全部单元的任务"; enabled: window.appState.ready && !window.busy; onClicked: workbench.start("scan")
                }
                ActionButton {
                    objectName: "scanUnit"; text: window.narrow ? "当前单元" : "扫描当前单元"; iconName: "layers"; implicitHeight: 34
                    hint: "读取课程浏览器当前所在的单元"; enabled: window.appState.ready && !window.busy; onClicked: workbench.start("scan_unit")
                }
                ActionButton {
                    objectName: "scanHomework"; text: window.narrow ? "我的作业" : "扫描我的作业"; iconName: "list"; implicitHeight: 34
                    hint: "读取「我的作业」的待作答、批阅中、已批阅，已批阅的同时读取分数；作业提交后无法修改，扫描后默认不勾选；作答完毕后不自动提交，需在浏览器中手动提交"; enabled: window.appState.ready && !window.busy; onClicked: workbench.start("scan_homework")
                }
                ActionButton {
                    objectName: "processPage"; text: "处理当前页"; iconName: "page"; implicitHeight: 34
                    hint: "直接处理课程浏览器中已打开的题目"; enabled: window.appState.ready && !window.busy; onClicked: quickDialog.open()
                }
                ActionButton {
                    objectName: "restartBrowser"; text: window.narrow ? "" : "重启浏览器"; iconName: "refresh"; quiet: true; implicitHeight: 34
                    hint: "重启课程浏览器并重新登录"; Accessible.name: "重启浏览器"
                    enabled: !window.busy; onClicked: workbench.restartBrowser()
                }
                Item { Layout.fillWidth: true }
                TextField {
                    id: searchInput; objectName: "taskSearch"
                    Layout.fillWidth: true; Layout.preferredWidth: 220; Layout.maximumWidth: 220; Layout.minimumWidth: 110
                    implicitHeight: 34; placeholderText: "搜索任务"; color: Theme.ink; placeholderTextColor: Theme.muted
                    font.family: Theme.fontFamily; font.weight: Font.Medium; font.pixelSize: 13
                    font.hintingPreference: Font.PreferFullHinting; renderType: Text.NativeRendering
                    leftPadding: 30; rightPadding: 28; selectByMouse: true
                    Accessible.name: "搜索任务"; onTextChanged: { workbench.search(text); window.resetTaskPosition() }
                    Keys.onEscapePressed: { if (text !== "") clear(); else window.focusFirstTask() }
                    Keys.onReturnPressed: window.focusFirstTask()
                    Keys.onEnterPressed: window.focusFirstTask()
                    Keys.onDownPressed: window.focusFirstTask()
                    background: Rectangle { radius: 7; color: Theme.surface; border.width: 1; border.color: searchInput.activeFocus ? Theme.accent : Theme.line }
                    Icon { x: 8; anchors.verticalCenter: parent.verticalCenter; name: "search"; width: 15; height: 15 }
                    ActionButton { objectName: "clearSearch"; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; width: 28; height: 28; leftPadding: 6; rightPadding: 6; visible: searchInput.text !== ""; quiet: true; iconName: "close"; Accessible.name: "清空搜索"; hint: "清空搜索（Esc）"; onClicked: { searchInput.clear(); searchInput.forceActiveFocus() } }
                }
            }
            Rectangle {
                objectName: "runFinishedBanner"
                visible: !window.busy && window.currentPage !== 2
                         && workbench.lastFinishedRun && (workbench.lastFinishedRun.id || 0) > 0
                         && workbench.lastFinishedRun.id !== window.dismissedFinishedRunId
                Layout.fillWidth: true; implicitHeight: finishedBannerRow.implicitHeight + 14; Layout.bottomMargin: 8
                color: Theme.surface; radius: 8; border.color: Theme.subtleLine
                Rectangle {
                    anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 3; radius: 2
                    color: workbench.lastFinishedRun && workbench.lastFinishedRun.hasError ? Theme.error
                           : workbench.lastFinishedRun && workbench.lastFinishedRun.status === "stopped" ? Theme.warning
                           : Theme.success
                }
                RowLayout {
                    id: finishedBannerRow
                    anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 8; anchors.topMargin: 7; anchors.bottomMargin: 7; spacing: 10
                    UiText {
                        Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 13; color: Theme.ink
                        text: workbench.lastFinishedRun && workbench.lastFinishedRun.id
                              ? (workbench.lastFinishedRun.title + " · " + (workbench.lastFinishedRun.statusLabel || "已完成")
                                 + (workbench.lastFinishedRun.summaryText ? "（" + workbench.lastFinishedRun.summaryText + "）" : ""))
                              : ""
                    }
                    ActionButton {
                        objectName: "openFinishedRunButton"
                        text: "查看明细"; accented: true; quiet: true; implicitHeight: 28; leftPadding: 10; rightPadding: 10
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
                Layout.fillWidth: true; implicitHeight: noticeText.implicitHeight + 16; Layout.bottomMargin: 8
                color: window.appState.error && workbench.notice === "" ? Theme.errorSurface : Theme.surface; radius: 8; border.color: Theme.subtleLine
                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 6; anchors.topMargin: 8; anchors.bottomMargin: 8; spacing: 12
                    UiText { id: noticeText; text: workbench.notice || window.appState.error || ""; color: window.appState.error && workbench.notice === "" ? Theme.error : Theme.secondary; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    ActionButton { visible: workbench.notice !== ""; iconName: "close"; quiet: true; implicitHeight: 26; Accessible.name: "关闭提示"; onClicked: workbench.dismissNotice() }
                }
            }
            // ---- 课程任务列表 ----
            Rectangle {
                objectName: "taskSurface"; visible: window.currentPage === 0
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0; Layout.minimumWidth: 0
                color: Theme.surface; radius: 10; border.color: Theme.subtleLine; clip: true
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 1; spacing: 0
                    // 运行中横幅：本轮进度 + 已排下一轮 + 查看实时日志
                    Rectangle {
                        objectName: "runningQueueBanner"
                        visible: window.queueMode
                        Layout.fillWidth: true; Layout.preferredHeight: 38
                        color: Theme.selection
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.selectionLine }
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 8; spacing: 10
                            Rectangle { width: 7; height: 7; radius: 4; color: Theme.accent }
                            UiText {
                                text: (window.appState.status || "正在处理") + (window.appState.progress && window.appState.progress.total > 0
                                      ? " · " + window.appState.progress.completed + "/" + window.appState.progress.total : "")
                                font.pixelSize: 12; font.weight: Font.Medium; color: Theme.ink; font.features: { "tnum": 1 }
                            }
                            ProgressTrack {
                                visible: !!window.appState.progress && window.appState.progress.total > 0
                                Layout.preferredWidth: 120; implicitHeight: 4
                                value: window.appState.progress ? window.appState.progress.completed / Math.max(1, window.appState.progress.total) : 0
                            }
                            Rectangle {
                                visible: (summary.queuedNext || 0) > 0
                                implicitWidth: queuedBadge.implicitWidth + 14; implicitHeight: 20; radius: 10; color: Theme.queueSurface
                                UiText { id: queuedBadge; anchors.centerIn: parent; text: "下一轮 " + (summary.queuedNext || 0) + " 项"; color: Theme.queue; font.pixelSize: 11 }
                            }
                            UiText {
                                text: window.narrow ? "" : "勾选其他任务即排入下一轮，本轮完成后自动接力"
                                color: Theme.muted; font.pixelSize: 12; Layout.fillWidth: true; Layout.minimumWidth: 0
                            }
                            ActionButton {
                                objectName: "viewLiveLogs"; text: "查看实时日志"; quiet: true; accented: true; implicitHeight: 26; leftPadding: 8; rightPadding: 8
                                onClicked: window.showActiveRunLogs("task_info")
                            }
                        }
                    }
                    // 筛选与快捷勾选
                    RowLayout {
                        Layout.fillWidth: true; Layout.preferredHeight: 44; Layout.leftMargin: 12; Layout.rightMargin: 12; spacing: 4
                        Repeater {
                            model: [{key:"all",title:"全部"},{key:"pending",title:"未完成"},{key:"required",title:"必修"},{key:"redo",title:"低分重做"},{key:"done",title:"已完成"}]
                            Button {
                                id: filterButton
                                required property var modelData
                                readonly property bool selected: workbench.activeFilter === modelData.key
                                objectName: "filter_" + modelData.key
                                implicitWidth: filterText.implicitWidth + 18; implicitHeight: 28; hoverEnabled: true
                                onClicked: { workbench.chooseFilter(modelData.key); window.resetTaskPosition() }
                                HoverHandler { cursorShape: Qt.PointingHandCursor }
                                Accessible.name: modelData.title
                                background: Rectangle { radius: 6; color: filterButton.selected ? Theme.navigation : filterButton.hovered ? Theme.hover : "transparent"; border.width: filterButton.activeFocus ? 1 : 0; border.color: Theme.accent }
                                contentItem: UiText { id: filterText; text: filterButton.modelData.title + " " + ((summary.counts || {})[filterButton.modelData.key] || 0); font.pixelSize: 12; font.features: { "tnum": 1 }; font.weight: filterButton.selected ? Font.DemiBold : Font.Medium; color: filterButton.selected ? Theme.ink : Theme.secondary; horizontalAlignment: Text.AlignHCenter }
                            }
                        }
                        Item { Layout.fillWidth: true }
                        ActionButton { objectName: "selectPending"; text: "选择未完成必修"; accented: true; quiet: true; implicitHeight: 28; leftPadding: 8; rightPadding: 8; hint: window.queueMode ? "把当前列表中未完成的必修任务排入下一轮" : "只调整当前列表，不影响隐藏任务的选择"; enabled: window.tasksEditable && summary.selectableVisible > 0; onClicked: workbench.selectVisible("pending") }
                        ActionButton { objectName: "selectLowScore"; text: "选择低分重做"; quiet: true; implicitHeight: 28; leftPadding: 8; rightPadding: 8; hint: "选择分数低于达标线、可重做的已完成任务"; enabled: window.tasksEditable && ((summary.counts || {}).redo || 0) > 0; onClicked: workbench.selectVisible("redo") }
                    }
                    // 表头（左端全选框）
                    Rectangle {
                        Layout.fillWidth: true; Layout.preferredHeight: 32; color: Theme.raised
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.subtleLine }
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 18; anchors.rightMargin: 20; spacing: 14
                            UiCheck {
                                objectName: "selectAllTasks"; text: (window.queueMode ? "下一轮 · " : "全选 · ") + summary.selectableVisible + " 项"
                                hint: window.queueMode ? "把当前列表中可排队的任务全部排入或移出下一轮" : "仅选择当前列表中的可选任务，不影响其他单元或被筛选隐藏的选择"
                                checkState: summary.allChecked ? Qt.Checked : summary.someChecked ? Qt.PartiallyChecked : Qt.Unchecked
                                enabled: window.tasksEditable && summary.selectableVisible > 0; onClicked: workbench.toggleVisible()
                                implicitHeight: 28
                                Layout.fillWidth: true
                            }
                            UiText { text: "计分"; color: Theme.muted; font.pixelSize: 12; Layout.preferredWidth: 52; horizontalAlignment: Text.AlignHCenter }
                            UiText { text: "分数"; color: Theme.muted; font.pixelSize: 12; Layout.preferredWidth: 64; horizontalAlignment: Text.AlignRight }
                            UiText { text: "状态"; color: Theme.muted; font.pixelSize: 12; Layout.preferredWidth: 96 }
                            Item { Layout.preferredWidth: 52; Layout.preferredHeight: 1 }
                        }
                    }
                    ListView {
                        id: taskList; objectName: "taskList"
                        Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                        clip: true; model: taskModel; currentIndex: -1
                        boundsBehavior: Flickable.StopAtBounds
                        delegate: TaskRow {
                            width: taskList.width; editable: window.tasksEditable; queueMode: window.queueMode
                            onQuestionDetailsRequested: function(taskId) {
                                questionDialog.taskId = taskId
                                questionDialog.open()
                            }
                        }
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                        ColumnLayout {
                            anchors.centerIn: parent; width: Math.min(400, parent.width - 64); spacing: 12
                            visible: taskList.count === 0
                            UiText { text: summary.total ? "没有匹配的任务" : window.appState.ready ? "还没有课程任务" : window.appState.operation === "login" ? "正在登录 U 校园" : "尚未登录账号"; font.pixelSize: 17; font.weight: Font.Medium; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter }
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
                busy: window.busy; ready: !!window.appState.ready; compact: window.narrow
                onRedoTasksRequested: function(taskIds, label) { window.startRedoFromHistory(taskIds, label) }
                onRescoreTasksRequested: function(taskIds) { window.startRescoreFromHistory(taskIds) }
                onOpenRunLogsRequested: function(runId, preferIssue) { window.openRunLogs(runId, preferIssue) }
                onGoToTasksRequested: window.currentPage = 0
            }
            McpPanel {
                id: mcpPanel; objectName: "mcpPanel"
                visible: window.currentPage === 4
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                bridge: workbench.mcp; compact: window.narrow
            }
            LogWorkspace {
                id: logWorkspace
                visible: window.currentPage === 1
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                Layout.bottomMargin: window.busy ? 0 : 16
                bridge: workbench
                logRuns: window.logRuns
                logSections: window.appState.logSections || []
                logCount: (window.appState.logs || []).length
                compact: window.narrow
                onJumpToTaskRunRequested: function(runId) { window.openTaskRun(runId) }
            }
            // ---- 底栏：空闲时勾选与开始处理；运行中显示下一轮预选与停止 ----
            Rectangle {
                objectName: "taskActions"; visible: window.currentPage === 0 || (window.busy && window.currentPage === 1)
                Layout.fillWidth: true; Layout.preferredHeight: 56
                Layout.topMargin: 10; Layout.bottomMargin: 14
                radius: 10; color: Theme.surface; border.color: Theme.subtleLine
                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 10; spacing: window.narrow ? 10 : 14
                    Rectangle {
                        objectName: "selectionToggle"
                        visible: window.width >= 1100; width: 24; height: 24; radius: 6
                        color: window.queueMode ? Theme.queueSurface : window.busy ? Theme.navigation : summary.selected > 0 ? Theme.accentFill : Theme.raised
                        border.width: window.busy || summary.selected > 0 ? 0 : 1; border.color: Theme.line
                        Icon { anchors.centerIn: parent; name: window.busy ? "play" : "check"; width: 16; height: 16; white: true; visible: window.busy || summary.selected > 0 }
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
                        Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                        UiText {
                            objectName: "selectionHeadline"
                            text: window.queueMode
                                  ? ((summary.queuedNext || 0) > 0 ? "下一轮已预选 " + summary.queuedNext + " 项（本轮完成后自动开始）" : "可直接勾选其他任务，本轮完成后自动接力")
                                  : window.busy ? (window.appState.progress.total > 0 ? "本次新完成 " + window.appState.progress.newlyCompleted + " · 重跑 " + window.appState.progress.redoneCompleted + " · 已完成跳过 " + window.appState.progress.alreadyCompleted + " · 其他跳过 " + window.appState.progress.skipped + " / 共 " + window.appState.progress.total + " 项" : window.appState.status)
                                  : summary.selected ? "已选择 " + summary.selected + " 项任务" : "选择需要处理的任务"
                            color: window.queueMode && (summary.queuedNext || 0) > 0 ? Theme.queue : Theme.ink
                            font.pixelSize: 14; font.weight: Font.DemiBold; Layout.fillWidth: true
                        }
                        UiText {
                            objectName: "selectionDetails"
                            visible: !window.busy || window.queueMode
                            text: window.queueMode
                                  ? ("本轮 " + (window.appState.progress ? window.appState.progress.completed + "/" + window.appState.progress.total : "") + " · 手动停止或中断时不会自动接力，预选会保留为勾选"
                                     + ((summary.queuedHidden || 0) > 0 ? " · 另有 " + summary.queuedHidden + " 项在其他单元" : ""))
                                  : summary.selectedCompleted > 0 ? "包含 " + summary.selectedCompleted + " 项已完成任务，将重新处理" + (summary.selectedHidden > 0 ? " · 另有 " + summary.selectedHidden + " 项隐藏" : "")
                                  : summary.selectedHidden > 0 ? "当前列表 " + summary.selectedVisible + " 项，另有 " + summary.selectedHidden + " 项已选"
                                  : summary.selectedUnits > 1 ? "来自 " + summary.selectedUnits + " 个单元" : "点击整行勾选 · 空格切换"
                            font.pixelSize: 12; color: Theme.muted; Layout.fillWidth: true
                            HoverHandler { id: selectionHint }
                            ToolTip.visible: selectionHint.hovered && !window.busy
                            ToolTip.text: summary.selectedHidden > 0 ? "另有 " + summary.selectedHidden + " 项已选任务位于其他单元或被当前筛选隐藏，开始处理时也会包含这些任务" : "点击整行勾选；↑↓ 移动；空格或回车切换；Ctrl+A 全选当前列表"
                            ToolTip.delay: 650
                        }
                        ProgressTrack {
                            visible: window.busy && !window.queueMode && window.appState.progress.total > 0
                            Layout.fillWidth: true; Layout.maximumWidth: 240; implicitHeight: 3
                            value: window.appState.progress.completed / Math.max(1, window.appState.progress.total)
                        }
                    }
                    ActionButton {
                        objectName: "clearNextQueue"; visible: window.queueMode && window.currentPage === 0 && (summary.queuedNext || 0) > 0
                        text: "清空下一轮"; iconName: "close"; quiet: true; implicitHeight: 36
                        onClicked: workbench.clearNextQueue()
                    }
                    ActionButton {
                        objectName: "cancelAllSelected"; visible: window.currentPage === 0 && !window.busy && summary.selected > 0
                        text: "清空"; iconName: "close"; quiet: true; implicitHeight: 36
                        hint: "取消当前所选的全部 " + summary.selected + " 项任务，包括其他单元和被筛选隐藏的任务"
                        enabled: !window.busy && summary.selected > 0
                        onClicked: workbench.clearSelection()
                    }
                    UiCheck { objectName: "excludeUngraded"; visible: window.currentPage === 0; text: window.narrow ? "排除不计分" : "排除不计分题目"; hint: "开启后取消并禁止选择明确不计分的任务，计分待确认的任务仍可选择"; checked: !!window.appState.excludeUngraded; enabled: window.tasksEditable; onClicked: workbench.excludeUngraded(checked) }
                    ActionButton {
                        objectName: "rescoreTasks"; visible: window.currentPage === 0 && !window.busy; text: "重新查分"; iconName: "refresh"
                        implicitHeight: 36
                        hint: "只读取分数，不作答：重新读取选中任务的学习记录，并逐个打开任务页面核对页面上显示的得分"
                        enabled: window.appState.ready && !window.busy && summary.selected > 0
                        onClicked: window.startProcessing("rescore")
                    }
                    ActionButton {
                        objectName: "startTasks"; Layout.preferredWidth: window.narrow ? 124 : 144; implicitHeight: 36
                        text: window.appState.status === "正在停止" ? "正在停止…" : window.busy ? "停止处理" : "开始处理"
                        iconName: window.busy ? "stop" : "play"; primary: !window.busy; destructive: window.busy
                        enabled: window.appState.status !== "正在停止" && window.appState.operation !== "login" && (window.busy || (window.appState.ready && summary.selected > 0))
                        onClicked: window.busy ? workbench.stop() : window.startProcessing("run")
                    }
                }
            }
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

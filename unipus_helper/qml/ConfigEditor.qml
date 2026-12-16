import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 配置窗口：左侧 4 分组导航 + 右侧内容区。4 个分组面板常驻（只切 visible），
// 任何分组下都能按 objectName 找到全部控件；未保存的修改在重新打开窗口时整体丢弃。
ApplicationWindow {
    id: window
    objectName: "configWindow"
    title: "UnipusAI-Helper 配置"
    width: 860; height: 640
    minimumWidth: 680; minimumHeight: 520
    visible: true
    color: Theme.canvas
    palette.window: Theme.surface
    palette.windowText: Theme.ink
    palette.base: Theme.canvas
    palette.text: Theme.ink
    palette.highlight: Theme.accentFill
    palette.highlightedText: "white"
    property string notice: ""
    property bool noticeOk: true
    property string activeTab: "models"
    // 模型方案编辑草稿：保存时整体提交，重新打开窗口时从磁盘重新载入
    property var profiles: []
    property string activeId: ""
    property int editIndex: 0
    property bool showApiKey: false
    readonly property var editing: profiles.length > 0 && editIndex >= 0 && editIndex < profiles.length ? profiles[editIndex] : null

    function textValue(key, fallback) {
        let value = configEditor.values[key]
        return value == null || value === "" ? (fallback === undefined ? "" : String(fallback)) : String(value)
    }
    function newProfileId() { return "profile-" + Date.now().toString(36) + Math.floor(Math.random() * 1000) }
    function blankProfile() {
        return { "id": newProfileId(), "name": "", "api_key": "", "base_url": "", "model": "",
                 "max_tokens": 32768, "temperature": 0.3 }
    }
    function profileHost(profile) {
        let url = String(profile.base_url || "")
        let match = url.match(/^[a-z]+:\/\/([^\/]+)/i)
        return match ? match[1] : url
    }
    function profileTitle(profile) { return profile.name || profile.model || "未命名方案" }
    // 编辑卡里的输入写回草稿（复制数组，触发列表刷新）
    function updateProfile(key, value) {
        if (!editing) return
        let next = profiles.slice()
        next[editIndex] = Object.assign({}, next[editIndex])
        next[editIndex][key] = value
        profiles = next
    }
    function loadEditor() {
        let p = editing || blankProfile()
        profileNameInput.value = p.name || ""
        modelInput.value = p.model || ""
        baseUrlInput.value = p.base_url || ""
        apiKeyInput.value = p.api_key || ""
        maxTokensInput.value = String(p.max_tokens === undefined || p.max_tokens === null ? 32768 : p.max_tokens)
        temperatureInput.value = String(p.temperature === undefined || p.temperature === null ? 0.3 : p.temperature)
        showApiKey = false
    }
    function selectProfile(index) { editIndex = index; loadEditor() }
    function addProfile() {
        let next = profiles.slice()
        next.push(blankProfile())
        profiles = next
        if (!activeId) activeId = next[0].id
        selectProfile(next.length - 1)
        profileNameInput.focusInput()
    }
    function duplicateProfile() {
        if (!editing) return
        let copy = Object.assign({}, editing)
        copy.id = newProfileId()
        copy.name = (profileTitle(editing) + " 副本").slice(0, 40)
        let next = profiles.slice()
        next.splice(editIndex + 1, 0, copy)
        profiles = next
        selectProfile(editIndex + 1)
    }
    function deleteProfile() {
        if (!editing) return
        let removed = editing.id
        let next = profiles.slice()
        next.splice(editIndex, 1)
        if (next.length === 0) next.push(blankProfile())
        profiles = next
        if (activeId === removed || !next.some(p => p.id === activeId)) activeId = next[0].id
        selectProfile(Math.min(editIndex, next.length - 1))
    }
    function activateProfile(index) {
        if (index >= 0 && index < profiles.length) activeId = profiles[index].id
    }
    function isBlank(p) { return !p.name && !p.model && !p.base_url && !p.api_key }
    function syncFromConfig() {
        let saved = configEditor.values.model_profiles
        let list = []
        if (saved && saved.length !== undefined)
            for (let i = 0; i < saved.length; ++i) list.push(Object.assign({}, saved[i]))
        let active = String(configEditor.values.active_model_id || "")
        if (list.length === 0) {
            // 首次运行或旧配置没有方案：用顶层字段（可能为空）生成一条草稿，直接填写即可
            let draft = blankProfile()
            draft.model = textValue("model"); draft.base_url = textValue("base_url"); draft.api_key = textValue("api_key")
            draft.max_tokens = textValue("max_tokens", 32768); draft.temperature = textValue("temperature", 0.3)
            list.push(draft)
        }
        if (!list.some(p => p.id === active)) active = list[0].id
        profiles = list
        activeId = active
        editIndex = Math.max(0, list.findIndex(p => p.id === active))
        loadEditor()
        urlInput.value = textValue("url")
        recordThresholdInput.value = textValue("record_score_threshold")
        scoreThresholdInput.value = textValue("score_threshold")
        ttsVoiceInput.value = textValue("tts_voice")
        ttsProxyInput.value = textValue("tts_proxy")
        tokenInput.text = textValue("token_full")
        readingSpeedInput.text = textValue("reading_speed_wpm", 220)
        typingSpeedInput.text = textValue("typing_speed_cpm", 180)
        studyPacingCheck.checked = !!configEditor.values.study_pacing_enabled
        debugCheck.checked = !!configEditor.values.debug_mode
        screenshotCheck.checked = !!configEditor.values.screenshot
        answerApiCheck.checked = configEditor.values.answer_api_enabled === true
        skipRecordCombo.setValue(configEditor.values.skip_record_mode, "off")
        ttsEngineCombo.setValue(configEditor.values.tts_engine, "auto")
        browserCombo.setValue(configEditor.values.browser, "edge")
    }
    function saveSettings() {
        let kept = profiles.filter(p => !isBlank(p))
        let active = kept.some(p => p.id === activeId) ? activeId : (kept.length ? kept[0].id : "")
        let values = {"model_profiles": kept, "active_model_id": active,
                      "url": urlInput.value,
                      "record_score_threshold": recordThresholdInput.value,
                      "score_threshold": scoreThresholdInput.value,
                      "tts_engine": ttsEngineCombo.currentValue || "auto",
                      "tts_voice": ttsVoiceInput.value, "tts_proxy": ttsProxyInput.value,
                      "browser": browserCombo.currentValue || "edge",
                      "token_full": tokenInput.text, "debug_mode": debugCheck.checked,
                      "screenshot": screenshotCheck.checked,
                      "answer_api_enabled": answerApiCheck.checked,
                      "study_pacing_enabled": studyPacingCheck.checked,
                      "reading_speed_wpm": readingSpeedInput.text,
                      "typing_speed_cpm": typingSpeedInput.text,
                      "skip_record_mode": skipRecordCombo.currentValue || "off"}
        configEditor.save(values)
    }
    Component.onCompleted: syncFromConfig()
    onVisibleChanged: {
        if (!visible || configEditor.firstRun)
            return
        window.notice = ""
        if (typeof configEditor.reload === "function")
            configEditor.reload()
        window.syncFromConfig()
    }
    Connections {
        target: configEditor
        function onSaved(message, ok) { window.notice = message; window.noticeOk = ok; if (ok && configEditor.firstRun) window.close() }
    }
    Shortcut { sequences: [StandardKey.Save]; onActivated: window.saveSettings() }
    Shortcut { sequence: "Escape"; onActivated: window.close() }
    Shortcut { sequences: [StandardKey.Close]; onActivated: window.close() }

    // 一行：左侧标签 + 右侧输入框
    component FieldRow: RowLayout {
        id: fieldRow
        property string key: ""
        property string label: ""
        property string hint: ""
        property bool secret: false
        property alias value: input.text
        signal edited(string text)
        function focusInput() { input.forceActiveFocus() }
        Layout.fillWidth: true
        spacing: 16
        UiText { Layout.preferredWidth: 128; text: fieldRow.label; color: Theme.secondary; font.pixelSize: 13 }
        TextField {
            id: input
            objectName: "field_" + fieldRow.key
            Layout.fillWidth: true
            implicitHeight: 36
            echoMode: fieldRow.secret ? TextInput.Password : TextInput.Normal
            placeholderText: fieldRow.hint
            placeholderTextColor: Theme.muted
            color: Theme.ink; selectionColor: Theme.accentFill
            font.family: Theme.fontFamily; font.pixelSize: 13
            Accessible.name: fieldRow.label
            onTextEdited: fieldRow.edited(text)
            background: Rectangle { radius: 7; color: Theme.canvas; border.color: input.activeFocus ? Theme.accent : Theme.line }
        }
    }
    component Note: UiText {
        color: Theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; elide: Text.ElideNone
        Layout.fillWidth: true; Layout.leftMargin: 144
    }
    component Card: Rectangle {
        default property alias content: cardColumn.data
        property string title: ""
        Layout.fillWidth: true
        implicitHeight: cardColumn.implicitHeight + 36
        radius: 10; color: Theme.surface; border.color: Theme.subtleLine
        ColumnLayout {
            id: cardColumn
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.margins: 18; spacing: 12
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0
        // ---- 左侧分组导航 ----
        Rectangle {
            Layout.preferredWidth: 168; Layout.fillHeight: true
            color: Theme.sidebar
            Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.line }
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 12; anchors.topMargin: 20; spacing: 4
                UiText { text: "配置"; font.pixelSize: 20; font.weight: Font.DemiBold; Layout.leftMargin: 8; Layout.bottomMargin: 12 }
                Repeater {
                    model: [{ key: "models", label: "AI 模型方案", icon: "page" },
                            { key: "scoring", label: "作答与评分", icon: "check" },
                            { key: "tts", label: "语音与学习节奏", icon: "play" },
                            { key: "browser", label: "浏览器与登录", icon: "account" }]
                    NavItem {
                        required property var modelData
                        objectName: "configTab_" + modelData.key
                        Layout.fillWidth: true
                        text: modelData.label; iconName: modelData.icon
                        selected: window.activeTab === modelData.key
                        onClicked: window.activeTab = modelData.key
                    }
                }
                Item { Layout.fillHeight: true }
                UiText {
                    Layout.fillWidth: true; Layout.leftMargin: 8; wrapMode: Text.Wrap; elide: Text.ElideNone
                    text: configEditor.firstRun ? "均可稍后修改；账号在主界面「账号管理」中添加" : "保存后立即生效；切换浏览器需重启浏览器"
                    color: Theme.muted; font.pixelSize: 12
                }
            }
        }

        // ---- 右侧内容区 ----
        ColumnLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumWidth: 0
            spacing: 0
            ScrollView {
                id: scroll
                Layout.fillWidth: true; Layout.fillHeight: true
                clip: true
                contentWidth: availableWidth
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ColumnLayout {
                    width: scroll.availableWidth
                    spacing: 0
                    Item { Layout.preferredHeight: 20 }

                    // ===== AI 模型方案 =====
                    ColumnLayout {
                        objectName: "configPanel_models"
                        visible: window.activeTab === "models"
                        Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24; spacing: 14
                        RowLayout {
                            Layout.fillWidth: true
                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 3
                                UiText { text: "AI 模型方案"; font.pixelSize: 17; font.weight: Font.DemiBold }
                                UiText { text: "可保存多个模型，在主界面右上角一键切换；标「当前使用」的方案用于作答"; color: Theme.muted; font.pixelSize: 12; Layout.fillWidth: true }
                            }
                            ActionButton { objectName: "addModelProfile"; text: "新增模型"; iconName: "check"; accented: true; implicitHeight: 32; onClicked: window.addProfile() }
                        }
                        Rectangle {
                            objectName: "modelProfileList"
                            Layout.fillWidth: true
                            implicitHeight: profileColumn.implicitHeight + 2
                            radius: 10; color: Theme.surface; border.color: Theme.subtleLine
                            Column {
                                id: profileColumn
                                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 1
                                Repeater {
                                    model: window.profiles
                                    Rectangle {
                                        id: profileRow
                                        required property var modelData
                                        required property int index
                                        readonly property bool editingThis: window.editIndex === index
                                        readonly property bool isActive: modelData.id === window.activeId
                                        objectName: "modelProfile_" + index
                                        width: profileColumn.width; height: 50
                                        color: editingThis ? Theme.selection : profileHover.hovered ? Theme.hover : "transparent"
                                        radius: 9
                                        HoverHandler { id: profileHover }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: window.selectProfile(profileRow.index) }
                                        RowLayout {
                                            anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 10; spacing: 10
                                            Rectangle {
                                                width: 8; height: 8; radius: 4
                                                color: profileRow.isActive ? Theme.success : "transparent"
                                                border.width: profileRow.isActive ? 0 : 1; border.color: Theme.muted
                                            }
                                            ColumnLayout {
                                                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 1
                                                UiText { text: window.profileTitle(profileRow.modelData); font.pixelSize: 13; font.weight: Font.Medium; Layout.fillWidth: true }
                                                UiText {
                                                    text: (profileRow.modelData.model || "未填写模型") + (window.profileHost(profileRow.modelData) ? " · " + window.profileHost(profileRow.modelData) : "")
                                                    color: Theme.muted; font.pixelSize: 11; Layout.fillWidth: true
                                                }
                                            }
                                            Rectangle {
                                                visible: profileRow.isActive
                                                implicitWidth: activeLabel.implicitWidth + 14; implicitHeight: 20; radius: 10
                                                color: Theme.successSurface
                                                UiText { id: activeLabel; anchors.centerIn: parent; text: "当前使用"; color: Theme.success; font.pixelSize: 11 }
                                            }
                                            ActionButton {
                                                objectName: "activateModelProfile_" + profileRow.index
                                                visible: !profileRow.isActive
                                                text: "设为当前"; quiet: true; accented: true; implicitHeight: 26; leftPadding: 8; rightPadding: 8
                                                onClicked: window.activateProfile(profileRow.index)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        Card {
                            objectName: "modelProfileEditor"
                            RowLayout {
                                Layout.fillWidth: true
                                UiText { text: "编辑方案"; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.fillWidth: true }
                                ActionButton { objectName: "duplicateModelProfile"; text: "复制一份"; quiet: true; implicitHeight: 28; onClicked: window.duplicateProfile() }
                                ActionButton { objectName: "deleteModelProfile"; text: "删除"; quiet: true; destructive: true; implicitHeight: 28; onClicked: window.deleteProfile() }
                            }
                            FieldRow { id: profileNameInput; key: "profile_name"; label: "方案名称"; hint: "例如：DeepSeek 主力（留空用模型名）"; onEdited: (t) => window.updateProfile("name", t) }
                            FieldRow { id: modelInput; key: "model"; label: "模型名称"; hint: "填写接口提供的模型名称"; onEdited: (t) => window.updateProfile("model", t) }
                            FieldRow { id: baseUrlInput; key: "base_url"; label: "API 地址"; hint: "兼容 OpenAI 的接口地址"; onEdited: (t) => window.updateProfile("base_url", t) }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                FieldRow { id: apiKeyInput; key: "api_key"; label: "API Key"; hint: "AI 作答需要填写 API Key"; secret: !window.showApiKey; onEdited: (t) => window.updateProfile("api_key", t) }
                                ActionButton {
                                    objectName: "toggleApiKeyMask"
                                    text: window.showApiKey ? "隐藏" : "显示"; quiet: true; implicitHeight: 32
                                    onClicked: window.showApiKey = !window.showApiKey
                                }
                            }
                            FieldRow { id: maxTokensInput; key: "max_tokens"; label: "最大 Token 数"; hint: "32768"; onEdited: (t) => window.updateProfile("max_tokens", t) }
                            FieldRow { id: temperatureInput; key: "temperature"; label: "温度（0–2）"; hint: "0.3"; onEdited: (t) => window.updateProfile("temperature", t) }
                            Note { text: "API 地址、Key、模型名称要么都填，要么都留空（只用官方答案接口）。保存后「当前使用」的方案立即生效。" }
                        }
                    }

                    // ===== 作答与评分 =====
                    ColumnLayout {
                        objectName: "configPanel_scoring"
                        visible: window.activeTab === "scoring"
                        Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24; spacing: 14
                        UiText { text: "作答与评分"; font.pixelSize: 17; font.weight: Font.DemiBold }
                        Card {
                            FieldRow { id: recordThresholdInput; key: "record_score_threshold"; label: "录音、朗读达标分"; hint: "70（0–100）" }
                            FieldRow { id: scoreThresholdInput; key: "score_threshold"; label: "其余题型达标分"; hint: "80（0–100）" }
                            Note { text: "达标分只用于检查平台已给出的成绩，低于达标分的已完成任务可勾选「低分重做」；不保证得分。" }
                        }
                        Card {
                            RowLayout {
                                Layout.fillWidth: true; spacing: 16
                                UiText { Layout.preferredWidth: 128; text: "跟读跳过（实验性）"; color: Theme.secondary; font.pixelSize: 13 }
                                UiCombo {
                                    id: skipRecordCombo
                                    objectName: "field_skip_record_mode"
                                    Layout.fillWidth: true
                                    model: [{ value: "off", label: "不跳过（正常作答）" },
                                            { value: "follow_aloud", label: "仅跳过跟读与朗读（保留自由口语）" },
                                            { value: "all", label: "跳过全部录音题（含自由口语）" }]
                                    Accessible.name: "跟读/录音跳过"
                                }
                            }
                            Note { text: "默认关闭：开启跟读跳过后，纯跟读任务将保留未完成状态。" }
                            UiCheck { id: screenshotCheck; objectName: "field_screenshot"; text: "识图模式：题目截图发给模型（需支持识图）"; Layout.fillWidth: true }
                            Note { Layout.leftMargin: 30; text: "开启后发送练习截图，消耗较多 token。依赖图片的口语题需要使用支持识图的模型。" }
                            UiCheck { id: answerApiCheck; objectName: "field_answer_api_enabled"; text: "启用官方答案接口（实验性）"; Layout.fillWidth: true }
                            Note { Layout.leftMargin: 30; text: "默认由 AI 作答。开启后，客观题优先使用题库答案，未命中时由 AI 作答。" }
                        }
                    }

                    // ===== 语音与学习节奏 =====
                    ColumnLayout {
                        objectName: "configPanel_tts"
                        visible: window.activeTab === "tts"
                        Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24; spacing: 14
                        UiText { text: "语音与学习节奏"; font.pixelSize: 17; font.weight: Font.DemiBold }
                        Card {
                            RowLayout {
                                Layout.fillWidth: true; spacing: 16
                                UiText { Layout.preferredWidth: 128; text: "录音题 TTS 引擎"; color: Theme.secondary; font.pixelSize: 13 }
                                UiCombo {
                                    id: ttsEngineCombo
                                    objectName: "field_tts_engine"
                                    Layout.fillWidth: true
                                    model: [{ value: "auto", label: "自动（auto）" }, { value: "edge", label: "Edge 在线语音（edge）" },
                                            { value: "sapi", label: "Windows 本地语音（sapi）" }, { value: "off", label: "关闭（off）" }]
                                    Accessible.name: "录音题 TTS 引擎"
                                }
                            }
                            FieldRow { id: ttsVoiceInput; key: "tts_voice"; label: "TTS 音色"; hint: "留空使用默认英语音色" }
                            FieldRow { id: ttsProxyInput; key: "tts_proxy"; label: "TTS 代理"; hint: "可选，例如 http://127.0.0.1:7890" }
                        }
                        Card {
                            UiCheck { id: studyPacingCheck; objectName: "field_study_pacing_enabled"; text: "启用阅读等待与逐字输入（学习节奏测试）"; Layout.fillWidth: true }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 12; Layout.leftMargin: 30
                                UiText { text: "阅读词/字每分钟"; color: Theme.muted; font.pixelSize: 12 }
                                TextField {
                                    id: readingSpeedInput
                                    objectName: "field_reading_speed_wpm"
                                    Layout.preferredWidth: 82; implicitHeight: 32
                                    validator: IntValidator { bottom: 30; top: 600 }
                                    Accessible.name: "英文阅读词每分钟"
                                }
                                UiText { text: "文本输入字/分钟"; color: Theme.muted; font.pixelSize: 12 }
                                TextField {
                                    id: typingSpeedInput
                                    objectName: "field_typing_speed_cpm"
                                    Layout.preferredWidth: 82; implicitHeight: 32
                                    validator: IntValidator { bottom: 30; top: 600 }
                                    Accessible.name: "文本输入字每分钟"
                                }
                                Item { Layout.fillWidth: true }
                            }
                            Note { Layout.leftMargin: 30; text: "仅用于测试作答节奏；中文阅读按字数估算。速度设为 30–600，保存后立即生效。" }
                        }
                    }

                    // ===== 浏览器与登录 =====
                    ColumnLayout {
                        objectName: "configPanel_browser"
                        visible: window.activeTab === "browser"
                        Layout.fillWidth: true; Layout.leftMargin: 24; Layout.rightMargin: 24; spacing: 14
                        UiText { text: "浏览器与登录"; font.pixelSize: 17; font.weight: Font.DemiBold }
                        Card {
                            RowLayout {
                                Layout.fillWidth: true; spacing: 16
                                UiText { Layout.preferredWidth: 128; text: "浏览器"; color: Theme.secondary; font.pixelSize: 13 }
                                UiCombo {
                                    id: browserCombo
                                    objectName: "field_browser"
                                    Layout.fillWidth: true
                                    model: [{ value: "edge", label: "Microsoft Edge（默认）" }, { value: "chrome", label: "Google Chrome" }]
                                    Accessible.name: "浏览器"
                                }
                            }
                            FieldRow { id: urlInput; key: "url"; label: "登录地址"; hint: "U校园登录地址" }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 16
                                UiText { Layout.preferredWidth: 128; Layout.alignment: Qt.AlignTop; Layout.topMargin: 8; text: "Token（可选）"; color: Theme.secondary; font.pixelSize: 13 }
                                ScrollView {
                                    Layout.fillWidth: true; Layout.preferredHeight: 96
                                    clip: true
                                    background: Rectangle { radius: 7; color: Theme.canvas; border.color: tokenInput.activeFocus ? Theme.accent : Theme.line }
                                    TextArea {
                                        id: tokenInput
                                        objectName: "field_token_full"
                                        placeholderText: "留空使用登录会话；也可粘贴 __token 或 5.0 Authorization"
                                        placeholderTextColor: Theme.muted
                                        color: Theme.ink; selectionColor: Theme.accentFill
                                        font.family: Theme.fontFamily; font.pixelSize: 13
                                        wrapMode: TextEdit.Wrap
                                        Accessible.name: "Token（可选）"
                                    }
                                }
                            }
                            UiCheck { id: debugCheck; objectName: "field_debug_mode"; text: "调试模式：开启调试输出"; Layout.fillWidth: true }
                        }
                    }
                    Item { Layout.preferredHeight: 20 }
                }
            }
            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
            RowLayout {
                Layout.fillWidth: true; Layout.preferredHeight: 60
                Layout.leftMargin: 24; Layout.rightMargin: 24; spacing: 12
                UiText { text: window.notice; color: window.noticeOk ? Theme.success : Theme.error; Layout.fillWidth: true; font.pixelSize: 13; wrapMode: Text.Wrap; maximumLineCount: 2 }
                ActionButton { objectName: "cancelConfig"; text: "关闭"; quiet: true; visible: !configEditor.firstRun; onClicked: window.close() }
                ActionButton { objectName: "saveButton"; text: "保存配置"; primary: true; onClicked: window.saveSettings() }
            }
        }
    }
}

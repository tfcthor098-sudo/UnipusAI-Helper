import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 顶栏紧凑状态胶囊组：账号状态 | 模型一键快切（下拉） | 接口测试。
// 下拉列表只收到不含 API Key 的方案摘要；不引用全局上下文，切换/管理通过信号交给 Main.qml。
Rectangle {
    id: identity
    property string account: ""
    property string model: ""
    property string modelName: ""
    property var profiles: []
    property string activeModelId: ""
    property string status: ""
    property string apiStatus: ""
    property bool apiConfigured: false
    property bool answerApiEnabled: false
    property bool apiTesting: false
    property bool apiOk: false
    property bool apiFail: false
    property bool busy: false
    property bool ready: false
    property bool hasError: false
    property bool compact: false
    signal testApiRequested()
    signal switchModelRequested(string profileId)
    signal manageModelsRequested()
    implicitHeight: 34
    implicitWidth: chips.implicitWidth + 8
    radius: 17; color: Theme.surface; border.color: Theme.subtleLine

    RowLayout {
        id: chips
        anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 4; spacing: 8
        Rectangle { width: 7; height: 7; radius: 4; color: identity.hasError ? Theme.error : identity.busy ? Theme.accent : identity.ready ? Theme.success : Theme.muted }
        UiText {
            objectName: "accountName"; text: identity.account
            font.pixelSize: 12; font.weight: Font.Medium
            Layout.fillWidth: true; Layout.minimumWidth: 24
            Layout.preferredWidth: implicitWidth; Layout.maximumWidth: Math.min(implicitWidth, identity.compact ? 84 : 120)
        }
        UiText {
            objectName: "runtimeStatus"; text: identity.status
            font.pixelSize: 12; color: identity.hasError ? Theme.error : Theme.muted
            Layout.maximumWidth: 72
        }
        Rectangle { width: 1; height: 16; color: Theme.line }
        Button {
            id: modelSwitcher
            objectName: "modelSwitcher"
            hoverEnabled: true
            implicitHeight: 26
            leftPadding: 8; rightPadding: 8; topPadding: 0; bottomPadding: 0
            Layout.fillWidth: true; Layout.minimumWidth: 64
            Layout.preferredWidth: implicitWidth; Layout.maximumWidth: Math.min(implicitWidth, identity.compact ? 150 : 210)
            Accessible.name: "切换模型：" + modelText.text
            onClicked: modelMenu.opened ? modelMenu.close() : modelMenu.open()
            HoverHandler { cursorShape: Qt.PointingHandCursor }
            background: Rectangle {
                radius: 6
                color: modelSwitcher.down || modelMenu.opened ? Theme.navigation : modelSwitcher.hovered ? Theme.hover : "transparent"
                border.width: modelSwitcher.activeFocus ? 1 : 0; border.color: Theme.accent
            }
            contentItem: RowLayout {
                spacing: 6
                UiText {
                    id: modelText; objectName: "modelName"
                    text: identity.modelName || identity.model || "未配置"
                    font.pixelSize: 12; font.weight: Font.Medium
                    color: identity.apiConfigured ? Theme.accent : Theme.muted
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                }
                UiText { text: "▾"; color: Theme.muted; font.pixelSize: 11 }
            }
            ToolTip.visible: hovered && !modelMenu.opened
            ToolTip.text: "当前模型：" + (identity.model || "未配置") + "（点击切换已保存的模型方案）"
            ToolTip.delay: 650

            Popup {
                id: modelMenu
                objectName: "modelSwitcherMenu"
                y: modelSwitcher.height + 6
                x: Math.min(0, modelSwitcher.width - width)
                width: 280; padding: 6
                background: Rectangle { radius: 10; color: Theme.raised; border.color: Theme.line }
                contentItem: Column {
                    spacing: 2
                    UiText { text: "切换模型（立即生效）"; color: Theme.muted; font.pixelSize: 11; leftPadding: 8; height: 24 }
                    Repeater {
                        model: identity.profiles || []
                        Button {
                            id: option
                            required property var modelData
                            readonly property bool current: modelData.id === identity.activeModelId
                            objectName: "modelOption_" + modelData.id
                            width: 268; implicitHeight: 42
                            hoverEnabled: true
                            enabled: !!modelData.configured || current
                            onClicked: { modelMenu.close(); if (!option.current) identity.switchModelRequested(option.modelData.id) }
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            background: Rectangle { radius: 6; color: option.hovered ? Theme.hover : option.current ? Theme.selection : "transparent" }
                            contentItem: RowLayout {
                                spacing: 8
                                Rectangle { width: 7; height: 7; radius: 4; color: option.current ? Theme.success : "transparent"; border.width: option.current ? 0 : 1; border.color: Theme.muted }
                                ColumnLayout {
                                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 0
                                    UiText { text: option.modelData.name || option.modelData.model; font.pixelSize: 13; font.weight: option.current ? Font.DemiBold : Font.Medium; Layout.fillWidth: true }
                                    UiText {
                                        text: option.modelData.configured ? (option.modelData.model + (option.modelData.host ? " · " + option.modelData.host : "")) : "未填写完整，去配置中补全"
                                        color: option.modelData.configured ? Theme.muted : Theme.warning; font.pixelSize: 11; Layout.fillWidth: true
                                    }
                                }
                            }
                        }
                    }
                    UiText {
                        visible: (identity.profiles || []).length === 0
                        text: "还没有保存的模型方案"; color: Theme.muted; font.pixelSize: 12; leftPadding: 8; height: 30
                    }
                    Rectangle { width: 268; height: 1; color: Theme.line }
                    Button {
                        id: manageOption
                        objectName: "manageModelProfiles"
                        width: 268; implicitHeight: 34; hoverEnabled: true
                        onClicked: { modelMenu.close(); identity.manageModelsRequested() }
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        background: Rectangle { radius: 6; color: manageOption.hovered ? Theme.hover : "transparent" }
                        contentItem: UiText { text: "管理 / 新增模型配置…"; color: Theme.accent; font.pixelSize: 13; leftPadding: 8 }
                    }
                }
            }
        }
        UiText {
            visible: !identity.apiConfigured
            objectName: "apiUnconfigured"
            text: identity.answerApiEnabled ? "仅用题库" : "待配置 AI"
            font.pixelSize: 11; color: Theme.muted
        }
        Button {
            id: apiTestButton
            visible: identity.apiConfigured
            objectName: "apiStatus"
            enabled: !identity.apiTesting
            hoverEnabled: true
            leftPadding: 8; rightPadding: 8; topPadding: 0; bottomPadding: 0
            implicitHeight: 26
            Layout.maximumWidth: identity.compact ? 96 : 130
            text: identity.apiTesting ? "检测中…" : (identity.apiStatus === "未检测" || !identity.apiStatus ? "测试接口" : identity.apiStatus)
            Accessible.name: "测试模型接口"
            onClicked: identity.testApiRequested()
            HoverHandler { cursorShape: apiTestButton.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
            background: Rectangle {
                radius: 13
                color: apiTestButton.down ? Theme.navigation : apiTestButton.hovered && apiTestButton.enabled ? Theme.hover
                     : identity.apiOk ? Theme.successSurface : identity.apiFail ? Theme.errorSurface : Theme.raised
                border.width: apiTestButton.activeFocus ? 1 : 0; border.color: Theme.accent
            }
            contentItem: UiText {
                text: apiTestButton.text
                font.pixelSize: 11
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                color: identity.apiTesting ? Theme.muted : identity.apiOk ? Theme.success : identity.apiFail ? Theme.error : Theme.secondary
            }
            ToolTip.visible: hovered
            ToolTip.text: identity.apiTesting ? "正在检测模型接口连通性" : (identity.apiStatus && identity.apiStatus !== "未检测" ? identity.apiStatus + "（点击重新测试）" : "点击测试模型 API 连通性")
            ToolTip.delay: 450
        }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// MCP 接入页：选择外部 AI 客户端，把 unipus-helper 写进它的 mcpServers 配置（目前只支持 Antigravity CLI）。
Item {
    id: page
    property var bridge: null
    property bool compact: false
    readonly property var status: bridge ? bridge.status : ({})
    readonly property string state: status.state || "absent"

    function stateText() {
        if (state === "ok") return "已接入"
        if (state === "stale") return "已接入，但与本机路径不一致，建议更新"
        if (state === "error") return "配置文件有问题"
        return "未接入"
    }
    function stateColor() { return state === "ok" ? Theme.success : state === "stale" ? Theme.warning : state === "error" ? Theme.error : Theme.muted }
    function stateSurface() { return state === "ok" ? Theme.successSurface : state === "stale" ? Theme.warningSurface : state === "error" ? Theme.errorSurface : Theme.raised }

    component InfoRow: RowLayout {
        property string label: ""
        property string value: ""
        property color valueColor: Theme.secondary
        Layout.fillWidth: true; spacing: 16
        UiText { text: parent.label; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 96; Layout.alignment: Qt.AlignTop }
        TextEdit {
            Layout.fillWidth: true; Layout.minimumWidth: 0
            text: parent.value; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere
            textFormat: TextEdit.PlainText
            font.family: Theme.fontFamily; font.pixelSize: 13; renderType: TextEdit.NativeRendering
            color: parent.valueColor; selectedTextColor: "white"; selectionColor: Theme.accentFill
        }
    }

    Rectangle {
        objectName: "mcpSurface"
        anchors.fill: parent; anchors.bottomMargin: 16
        color: Theme.surface; radius: 12; border.color: Theme.line
        ScrollView {
            id: scroller
            anchors.fill: parent; anchors.margins: 1; clip: true
            contentWidth: availableWidth
            ColumnLayout {
                width: scroller.availableWidth; spacing: 16
                Item { Layout.preferredHeight: 4 }
                RowLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 20; Layout.rightMargin: 20; spacing: 12
                    UiText { text: "接入客户端"; font.pixelSize: 15; font.weight: Font.DemiBold }
                    UiCombo {
                        id: clientCombo; objectName: "mcpClientCombo"
                        Layout.preferredWidth: 260
                        model: page.bridge ? page.bridge.clients : []
                        Component.onCompleted: if (page.bridge) setValue(page.bridge.clientId)
                        onActivated: if (page.bridge) page.bridge.chooseClient(currentValue)
                    }
                    Item { Layout.fillWidth: true }
                    ActionButton {
                        objectName: "mcpRefresh"; text: "重新检测"; iconName: "refresh"; implicitHeight: 32
                        onClicked: if (page.bridge) page.bridge.refresh()
                    }
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
                ColumnLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 20; Layout.rightMargin: 20; spacing: 10
                    RowLayout {
                        Layout.fillWidth: true; spacing: 16
                        UiText { text: "接入状态"; color: Theme.muted; font.pixelSize: 13; Layout.preferredWidth: 96 }
                        Rectangle {
                            objectName: "mcpStateBadge"
                            implicitWidth: stateLabel.implicitWidth + 20; implicitHeight: 24; radius: 12; color: page.stateSurface()
                            UiText { id: stateLabel; objectName: "mcpStateText"; anchors.centerIn: parent; text: page.stateText(); color: page.stateColor(); font.pixelSize: 12; font.weight: Font.Medium }
                        }
                        Item { Layout.fillWidth: true }
                    }
                    InfoRow {
                        label: "客户端程序"
                        value: page.status.clientPath || "未检测到 agy，可以先写入配置，安装后即生效"
                        valueColor: page.status.clientPath ? Theme.secondary : Theme.warning
                    }
                    InfoRow {
                        label: "MCP 依赖"
                        value: page.status.mcpInstalled ? "已安装" : "未安装"
                        valueColor: page.status.mcpInstalled ? Theme.success : Theme.warning
                    }
                    InfoRow { label: "Python"; value: page.status.python || "未找到" }
                    InfoRow { label: "项目源码"; value: page.status.sourceRoot || "未找到" }
                    InfoRow {
                        label: "配置文件"
                        value: (page.status.configPath || "") + (page.status.otherServers > 0
                               ? "（另有 " + page.status.otherServers + " 个 MCP 服务，写入时原样保留）" : "")
                    }
                    InfoRow {
                        visible: !!page.status.desktopConfig
                        label: "软件配置"; value: (page.status.desktopConfig || "") + "（MCP 使用这份 config.json 里的模型与 API 设置）"
                    }
                }
                ColumnLayout {
                    objectName: "mcpProblems"
                    visible: (page.status.problems || []).length > 0 || !!page.status.configError
                    Layout.fillWidth: true; Layout.leftMargin: 20; Layout.rightMargin: 20; spacing: 6
                    Repeater {
                        model: page.status.problems || []
                        UiText { required property var modelData; text: modelData; color: Theme.warning; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    }
                    UiText { visible: !!page.status.configError; text: page.status.configError || ""; color: Theme.error; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    RowLayout {
                        visible: !page.status.mcpInstalled && !!page.status.installCommand
                        Layout.fillWidth: true; spacing: 8
                        UiText { text: "安装命令：" + (page.status.installCommand || ""); color: Theme.secondary; font.pixelSize: 12; Layout.fillWidth: true; Layout.minimumWidth: 0 }
                        ActionButton { objectName: "mcpCopyInstall"; text: "复制"; iconName: "copy"; quiet: true; implicitHeight: 28; onClicked: page.bridge.copyText(page.status.installCommand) }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 20; Layout.rightMargin: 20; spacing: 8
                    ActionButton {
                        objectName: "mcpInstall"; primary: true; implicitHeight: 34
                        text: page.state === "ok" ? "重新写入配置" : page.state === "stale" ? "更新配置" : "写入配置"
                        hint: "把 unipus-helper 写进客户端的 mcpServers，其他 MCP 服务保持不变；原文件会先备份"
                        enabled: !!page.status.canInstall; onClicked: page.bridge.install()
                    }
                    ActionButton {
                        objectName: "mcpRemove"; text: "移除接入"; destructive: true; implicitHeight: 34
                        hint: "只删除 unipus-helper 这一项"
                        enabled: page.state === "ok" || page.state === "stale"; onClicked: page.bridge.remove()
                    }
                    ActionButton {
                        objectName: "mcpCopySnippet"; text: "复制配置片段"; iconName: "copy"; implicitHeight: 34
                        hint: "手动粘贴到其他客户端时使用"
                        enabled: !!page.status.snippet; onClicked: page.bridge.copyText(page.status.snippet)
                    }
                    ActionButton {
                        objectName: "mcpOpenFolder"; text: "打开配置文件夹"; quiet: true; implicitHeight: 34
                        onClicked: page.bridge.openConfigFolder()
                    }
                    Item { Layout.fillWidth: true }
                }
                UiText {
                    objectName: "mcpMessage"
                    visible: page.bridge && page.bridge.message !== ""
                    text: page.bridge ? page.bridge.message : ""
                    color: page.bridge && page.bridge.messageOk ? Theme.success : Theme.error
                    font.pixelSize: 13; wrapMode: Text.Wrap; elide: Text.ElideNone
                    Layout.fillWidth: true; Layout.leftMargin: 20; Layout.rightMargin: 20
                }
                Rectangle {
                    visible: !!page.status.snippet
                    Layout.fillWidth: true; Layout.leftMargin: 20; Layout.rightMargin: 20
                    implicitHeight: snippetText.implicitHeight + 24
                    radius: 8; color: Theme.canvas; border.color: Theme.subtleLine
                    TextEdit {
                        id: snippetText; objectName: "mcpSnippet"
                        anchors.fill: parent; anchors.margins: 12
                        text: page.status.snippet || ""; readOnly: true; selectByMouse: true
                        wrapMode: TextEdit.WrapAnywhere; textFormat: TextEdit.PlainText
                        font.family: "Consolas"; font.pixelSize: 12
                        color: Theme.secondary; selectedTextColor: "white"; selectionColor: Theme.accentFill
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true; Layout.leftMargin: 20; Layout.rightMargin: 20; spacing: 6
                    UiText { text: "使用说明"; font.pixelSize: 14; font.weight: Font.DemiBold }
                    Repeater {
                        model: [
                            "1. 点「写入配置」后，" + (page.status.restartHint || "重新启动客户端。"),
                            "2. MCP 和本软件共用同一个课程浏览器，不能同时使用：在客户端里用之前，先完全退出本软件（包括托盘图标）。MCP 登录期间再打开本软件会直接退出。",
                            "3. 在客户端里直接说需求即可，例如「用 unipus-helper 登录 U 校园，扫描 Unit 2 的任务并托管作答」。作业只作答不提交，提交仍需手动完成。",
                            "4. 更多工具说明见项目目录下的 docs/MCP_GUIDE.md。"
                        ]
                        UiText { required property var modelData; text: modelData; color: Theme.secondary; font.pixelSize: 13; wrapMode: Text.Wrap; elide: Text.ElideNone; Layout.fillWidth: true; lineHeight: 1.3 }
                    }
                }
                Item { Layout.preferredHeight: 12 }
            }
        }
    }
}

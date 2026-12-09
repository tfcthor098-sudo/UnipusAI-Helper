import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 账号管理页：列出软件内保存的账号，选择其一后点「登录该账号」启动课程浏览器并登录。
Item {
    id: page
    property var accounts: []
    property bool busy: false
    property bool loggingIn: false
    property bool compact: false
    property string status: ""
    property string selectedId: ""
    signal loginRequested(string accountId)
    signal logsRequested()

    readonly property var selectedAccount: {
        for (let i = 0; i < accounts.length; ++i)
            if (accounts[i].id === selectedId) return accounts[i]
        return null
    }

    function displayName(account) {
        return account ? (account.label !== "" ? account.label : account.maskedUsername) : ""
    }

    // 列表变化后保持选择有效：优先当前登录账号，其次最近登录过的账号，最后第一个账号。
    function ensureSelection() {
        if (selectedAccount) return
        let pick = null
        for (let i = 0; i < accounts.length; ++i) {
            const item = accounts[i]
            if (item.active || item.loggingIn) { pick = item; break }
            if (item.lastLogin !== "" && (!pick || item.lastLogin > pick.lastLogin)) pick = item
        }
        if (!pick && accounts.length) pick = accounts[0]
        selectedId = pick ? pick.id : ""
    }
    onAccountsChanged: ensureSelection()
    Component.onCompleted: ensureSelection()

    function requestLogin(accountId) {
        if (busy || !accountId) return
        selectedId = accountId
        page.loginRequested(accountId)
    }

    function openAdd() { accountDialog.openFor(null) }

    ColumnLayout {
        anchors.fill: parent; spacing: 0

        Rectangle {
            objectName: "accountSurface"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
            color: Theme.surface; radius: 12; border.color: Theme.line
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 1; spacing: 0
                Item {
                    Layout.fillWidth: true; Layout.preferredHeight: page.compact ? 48 : 56
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 20; anchors.rightMargin: 16; spacing: 12
                        UiText { text: "已保存的账号"; font.pixelSize: 15; font.weight: Font.DemiBold }
                        UiText { text: page.accounts.length + " 个"; color: Theme.muted; font.pixelSize: 13; Layout.fillWidth: true }
                        ActionButton {
                            objectName: "addAccount"; text: "添加账号"; iconName: "account"; implicitHeight: 32
                            hint: "保存一个 U校园 账号和密码，之后可随时选择登录"
                            onClicked: page.openAdd()
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
                ListView {
                    id: accountList; objectName: "accountList"
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                    clip: true; model: page.accounts; boundsBehavior: Flickable.StopAtBounds
                    delegate: Item {
                        id: accountRow
                        required property var modelData
                        required property int index
                        readonly property bool selected: page.selectedId === modelData.id
                        width: accountList.width; height: 68
                        Rectangle {
                            anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8; anchors.topMargin: 4; anchors.bottomMargin: 0
                            radius: 8
                            color: accountRow.selected ? Theme.selection : rowHover.hovered ? Theme.hover : "transparent"
                            border.width: accountRow.selected ? 1 : 0; border.color: Theme.selectionLine
                        }
                        HoverHandler { id: rowHover; cursorShape: Qt.PointingHandCursor }
                        TapHandler {
                            onTapped: page.selectedId = accountRow.modelData.id
                            onDoubleTapped: page.requestLogin(accountRow.modelData.id)
                        }
                        Accessible.role: Accessible.RadioButton
                        Accessible.name: page.displayName(modelData) + (modelData.active ? "，当前登录" : "")
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 24; anchors.rightMargin: 20; anchors.topMargin: 4; spacing: 14
                            Rectangle {
                                width: 18; height: 18; radius: 9; color: "transparent"
                                border.width: 2; border.color: accountRow.selected ? Theme.accent : Theme.track
                                Rectangle { anchors.centerIn: parent; width: 8; height: 8; radius: 4; color: Theme.accent; visible: accountRow.selected }
                            }
                            Rectangle {
                                width: 36; height: 36; radius: 18; color: Theme.raised
                                Icon { anchors.centerIn: parent; name: "account"; width: 20; height: 20 }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 3
                                UiText { text: page.displayName(accountRow.modelData); font.pixelSize: 14; font.weight: Font.Medium; Layout.fillWidth: true }
                                UiText {
                                    text: (accountRow.modelData.label !== "" ? accountRow.modelData.maskedUsername + " · " : "")
                                          + (accountRow.modelData.lastLogin !== "" ? "上次登录 " + accountRow.modelData.lastLogin : "尚未在本软件登录")
                                    color: Theme.muted; font.pixelSize: 12; Layout.fillWidth: true
                                }
                            }
                            Rectangle {
                                visible: accountRow.modelData.active || accountRow.modelData.loggingIn
                                implicitWidth: badgeText.implicitWidth + 16; implicitHeight: 24; radius: 12
                                color: accountRow.modelData.active ? Theme.successSurface : Theme.navigation
                                UiText {
                                    id: badgeText; anchors.centerIn: parent; font.pixelSize: 12; font.weight: Font.Medium
                                    text: accountRow.modelData.active ? "当前登录" : "登录中…"
                                    color: accountRow.modelData.active ? Theme.success : Theme.accent
                                }
                            }
                            ActionButton {
                                objectName: "editAccount_" + accountRow.index; text: "编辑"; quiet: true; implicitHeight: 30
                                enabled: !accountRow.modelData.loggingIn
                                onClicked: accountDialog.openFor(accountRow.modelData)
                            }
                            ActionButton {
                                objectName: "removeAccount_" + accountRow.index; text: "删除"; quiet: true; destructive: true; implicitHeight: 30
                                enabled: !accountRow.modelData.loggingIn
                                onClicked: { removeDialog.account = accountRow.modelData; removeDialog.open() }
                            }
                        }
                    }
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    ColumnLayout {
                        anchors.centerIn: parent; width: Math.min(400, parent.width - 64); spacing: 12
                        visible: accountList.count === 0
                        UiText { text: "还没有保存的账号"; font.pixelSize: 18; font.weight: Font.Medium; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter }
                        UiText { text: "添加 U校园 账号后，选择其中一个即可登录；可保存多个账号随时切换"; color: Theme.muted; font.pixelSize: 13; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap }
                        ActionButton { objectName: "addFirstAccount"; Layout.alignment: Qt.AlignHCenter; text: "添加账号"; primary: true; iconName: "account"; onClicked: page.openAdd() }
                    }
                }
            }
        }

        Rectangle {
            objectName: "accountActions"
            Layout.fillWidth: true; Layout.preferredHeight: page.compact ? 64 : 76
            Layout.topMargin: page.compact ? 12 : 16; Layout.bottomMargin: 16
            radius: 12; color: Theme.surface; border.color: Theme.subtleLine
            RowLayout {
                anchors.fill: parent; anchors.leftMargin: 20; anchors.rightMargin: 16; spacing: 16
                ColumnLayout {
                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 4
                    UiText {
                        text: page.loggingIn ? page.status + "…"
                              : page.selectedAccount ? "已选择：" + page.displayName(page.selectedAccount)
                              : "请选择要登录的账号"
                        font.pixelSize: 16; font.weight: Font.DemiBold; Layout.fillWidth: true
                    }
                    UiText {
                        text: page.loggingIn ? "如出现验证码，请在课程浏览器中手动完成验证"
                              : page.selectedAccount && page.selectedAccount.active ? "该账号已登录，可前往「课程任务」扫描课程"
                              : "登录时会按所选账号启动课程浏览器；切换账号会重启浏览器"
                        color: Theme.muted; font.pixelSize: 13; Layout.fillWidth: true
                    }
                }
                ActionButton {
                    objectName: "accountLogs"; visible: page.loggingIn; text: "查看运行日志"; iconName: "logs"; quiet: true
                    implicitHeight: page.compact ? 40 : 44; onClicked: page.logsRequested()
                }
                ActionButton {
                    objectName: "loginAccount"; Layout.preferredWidth: 164; implicitHeight: page.compact ? 40 : 44
                    text: page.loggingIn ? "正在登录…" : page.selectedAccount && page.selectedAccount.active ? "前往课程任务" : "登录该账号"
                    iconName: "play"; primary: true
                    hint: "双击账号也可直接登录"
                    enabled: !page.busy && page.selectedAccount !== null
                    onClicked: page.requestLogin(page.selectedId)
                }
            }
        }
    }

    Dialog {
        id: accountDialog; objectName: "accountDialog"; modal: true
        property string accountId: ""
        property string error: ""
        readonly property bool editing: accountId !== ""
        function openFor(account) {
            accountId = account ? account.id : ""
            usernameInput.text = account ? account.username : ""
            passwordInput.text = ""
            labelInput.text = account ? account.label : ""
            error = ""
            open()
        }
        function submit() {
            const message = editing
                ? workbench.updateAccount(accountId, usernameInput.text, passwordInput.text, labelInput.text)
                : workbench.addAccount(usernameInput.text, passwordInput.text, labelInput.text)
            if (message !== "") { error = message; return }
            if (!editing && page.accounts.length) {
                for (let i = 0; i < page.accounts.length; ++i)
                    if (page.accounts[i].username === usernameInput.text.trim()) page.selectedId = page.accounts[i].id
            }
            close()
        }
        onOpened: usernameInput.forceActiveFocus()
        closePolicy: Popup.CloseOnEscape
        parent: Overlay.overlay
        anchors.centerIn: parent; width: 440; padding: 24
        header: UiText { text: accountDialog.editing ? "编辑账号" : "添加账号"; font.pixelSize: 20; font.weight: Font.Medium; padding: 24; bottomPadding: 8 }
        background: Rectangle { color: Theme.surface; radius: 16; border.color: Theme.line }
        ColumnLayout {
            width: parent.width; spacing: 14
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                UiText { text: "账号"; color: Theme.secondary; font.pixelSize: 13; Layout.preferredWidth: 84 }
                TextField {
                    id: usernameInput; objectName: "accountUsername"
                    Layout.fillWidth: true; implicitHeight: 38
                    placeholderText: "U校园AI版账号"; Accessible.name: "账号"
                    color: Theme.ink; placeholderTextColor: Theme.muted; selectByMouse: true; selectionColor: Theme.accentFill
                    font.family: Theme.fontFamily; font.pixelSize: 14
                    background: Rectangle { radius: 7; color: Theme.canvas; border.color: usernameInput.activeFocus ? Theme.accent : Theme.line }
                    Keys.onReturnPressed: accountDialog.submit()
                    Keys.onEnterPressed: accountDialog.submit()
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                UiText { text: "密码"; color: Theme.secondary; font.pixelSize: 13; Layout.preferredWidth: 84 }
                TextField {
                    id: passwordInput; objectName: "accountPassword"
                    Layout.fillWidth: true; implicitHeight: 38; echoMode: TextInput.Password
                    placeholderText: accountDialog.editing ? "留空则不修改密码" : "U校园AI版密码"; Accessible.name: "密码"
                    color: Theme.ink; placeholderTextColor: Theme.muted; selectByMouse: true; selectionColor: Theme.accentFill
                    font.family: Theme.fontFamily; font.pixelSize: 14
                    background: Rectangle { radius: 7; color: Theme.canvas; border.color: passwordInput.activeFocus ? Theme.accent : Theme.line }
                    Keys.onReturnPressed: accountDialog.submit()
                    Keys.onEnterPressed: accountDialog.submit()
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                UiText { text: "备注（可选）"; color: Theme.secondary; font.pixelSize: 13; Layout.preferredWidth: 84 }
                TextField {
                    id: labelInput; objectName: "accountLabel"
                    Layout.fillWidth: true; implicitHeight: 38; maximumLength: 40
                    placeholderText: "例如：本人 / 室友"; Accessible.name: "备注"
                    color: Theme.ink; placeholderTextColor: Theme.muted; selectByMouse: true; selectionColor: Theme.accentFill
                    font.family: Theme.fontFamily; font.pixelSize: 14
                    background: Rectangle { radius: 7; color: Theme.canvas; border.color: labelInput.activeFocus ? Theme.accent : Theme.line }
                    Keys.onReturnPressed: accountDialog.submit()
                    Keys.onEnterPressed: accountDialog.submit()
                }
            }
            UiText { visible: accountDialog.error !== ""; text: accountDialog.error; color: Theme.error; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true }
            UiText { text: "账号和密码只保存在本机，用于登录 U校园。"; color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Item { Layout.fillWidth: true }
                ActionButton { text: "取消"; onClicked: accountDialog.close() }
                ActionButton { objectName: "saveAccount"; text: "保存"; primary: true; onClicked: accountDialog.submit() }
            }
        }
    }

    Dialog {
        id: removeDialog; objectName: "removeAccountDialog"; modal: true
        property var account: null
        closePolicy: Popup.CloseOnEscape
        parent: Overlay.overlay
        anchors.centerIn: parent; width: 420; padding: 24
        header: UiText { text: "删除账号"; font.pixelSize: 20; font.weight: Font.Medium; padding: 24; bottomPadding: 8 }
        background: Rectangle { color: Theme.surface; radius: 16; border.color: Theme.line }
        ColumnLayout {
            width: parent.width; spacing: 24
            UiText {
                Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.secondary; lineHeight: 1.4
                text: "确定从本软件删除「" + page.displayName(removeDialog.account) + "」吗？只会删除保存的账号密码，不影响 U校园 上的数据。"
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Item { Layout.fillWidth: true }
                ActionButton { text: "取消"; onClicked: removeDialog.close() }
                ActionButton {
                    objectName: "confirmRemoveAccount"; text: "删除"; destructive: true
                    onClicked: { if (removeDialog.account) workbench.removeAccount(removeDialog.account.id); removeDialog.close() }
                }
            }
        }
    }
}

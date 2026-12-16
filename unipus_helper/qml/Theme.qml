pragma Singleton
import QtQuick

// 暗色设计语言：三层背景 + 低饱和语义色（小圆点 / 文字色 + 轻底色徽章），避免大块亮色。
QtObject {
    readonly property bool dark: true
    readonly property string fontFamily: Qt.application.font.family
    readonly property color canvas: "#111215"
    readonly property color sidebar: "#16171b"
    readonly property color surface: "#1b1c21"
    readonly property color raised: "#23252c"
    readonly property color hover: "#2a2d36"
    readonly property color line: "#323540"
    readonly property color subtleLine: "#262830"
    readonly property color ink: "#f1f2f5"
    readonly property color secondary: "#b9bcc8"
    readonly property color muted: "#7e8394"
    readonly property color accent: "#5ba4ff"
    readonly property color accentFill: "#1b74e4"
    readonly property color accentPressed: "#1463c8"
    readonly property color navigation: "#1d3250"
    readonly property color selection: "#1e2d42"
    readonly property color selectionHover: "#263850"
    readonly property color selectionLine: "#385882"
    readonly property color track: "#3a3d48"
    readonly property color success: "#5cd08a"
    readonly property color successSurface: "#1b3326"
    readonly property color warning: "#e8b863"
    readonly property color warningSurface: "#332a19"
    readonly property color error: "#f27c78"
    readonly property color errorSurface: "#3a2022"
    readonly property color compulsory: "#f09c42"
    readonly property color compulsorySurface: "#332516"
    readonly property color requiredInk: "#24180c"
    readonly property color queue: "#b69bff"
    readonly property color queueSurface: "#29223a"
}

import QtQuick
import QtQuick.Controls

MenuSeparator {
    id: separator
    height: visible ? implicitHeight : 0
    topPadding: 4
    bottomPadding: 4
    contentItem: Rectangle { implicitWidth: 200; implicitHeight: 1; color: Theme.line }
}

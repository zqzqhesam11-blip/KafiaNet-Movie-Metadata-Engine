import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../components"

Item {
    id: root
    anchors.fill: parent

    property var games: []
    property string gameSignature: ""
    property string searchText: ""
    property bool cardHovered: false
    property bool autoScrollArmed: false
    property bool autoScrollEnabled: appController
                                      ? appController.getDashboardAutoScrollEnabled()
                                      : true

    function refreshGames() {
        if (!appController || !appController.getDashboardGames)
            return

        var discovered = appController.getDashboardGames() || []
        var signatureParts = []
        for (var i = 0; i < discovered.length; ++i) {
            var item = discovered[i]
            signatureParts.push([
                item.name || "",
                item.sourcePath || "",
                item.imageSource || "",
                item.isCustom ? "1" : "0"
            ].join("|"))
        }
        var nextSignature = signatureParts.join("\n")
        if (nextSignature !== root.gameSignature) {
            root.games = discovered
            root.gameSignature = nextSignature
        }
    }

    function filteredGames() {
        var query = root.searchText.trim().toLocaleLowerCase()
        if (!query)
            return root.games
        var result = []
        for (var i = 0; i < root.games.length; ++i) {
            var item = root.games[i]
            if (String(item.name || "").toLocaleLowerCase().indexOf(query) !== -1)
                result.push(item)
        }
        return result
    }

    function autoScrollAtEnd() {
        return dashboardFlickable.contentY
                >= Math.max(0, dashboardFlickable.contentHeight - dashboardFlickable.height) - 1
    }

    function pauseAutoScrollForManualInput() {
        root.autoScrollArmed = false
        autoScrollAnimation.stop()
        scrollToTopAnimation.stop()

        if (root.autoScrollEnabled && !root.cardHovered
                && root.searchText.trim().length === 0 && !root.autoScrollAtEnd()) {
            autoScrollResumeTimer.restart()
        } else {
            autoScrollResumeTimer.stop()
        }
    }

    function setCardHovered(hovered) {
        if (hovered) {
            root.cardHovered = true
            root.autoScrollArmed = false
            autoScrollResumeTimer.stop()
            autoScrollAnimation.stop()
            scrollToTopAnimation.stop()
        } else {
            root.cardHovered = false
            if (root.autoScrollEnabled && root.searchText.trim().length === 0)
                autoScrollResumeTimer.restart()
        }
    }

    function syncAutoScrollSetting() {
        if (!appController || !appController.getDashboardAutoScrollEnabled)
            return
        root.autoScrollEnabled = Boolean(appController.getDashboardAutoScrollEnabled())
    }

    Rectangle {
        anchors.fill: parent
        color: "#070910"
    }

    Flickable {
        id: dashboardFlickable
        anchors.fill: parent
        anchors.margins: 30
        contentWidth: width
        contentHeight: contentColumn.height + 30
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        WheelHandler {
            target: null
            blocking: false
            acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
            onWheel: function(event) {
                if (event.angleDelta.y !== 0 || event.pixelDelta.y !== 0)
                    root.pauseAutoScrollForManualInput()
            }
        }

        onMovementStarted: root.pauseAutoScrollForManualInput()
        onMovementEnded: {
            if (root.autoScrollEnabled && !root.cardHovered
                    && root.searchText.trim().length === 0 && !root.autoScrollAtEnd()) {
                autoScrollResumeTimer.restart()
            } else {
                autoScrollResumeTimer.stop()
            }
        }

        ScrollBar.vertical: ScrollBar {
            policy: ScrollBar.AsNeeded
        }

        Column {
            id: contentColumn
            width: parent.width
            spacing: 18

            TextField {
                id: gameSearchField
                width: parent.width
                height: 46
                text: root.searchText
                placeholderText: "ابحث عن لعبة..."
                selectByMouse: true
                color: "#F0F5FC"
                placeholderTextColor: "#7F91A8"
                leftPadding: 16
                rightPadding: 16
                font.pixelSize: 14
                background: Rectangle {
                    radius: 12
                    color: "#101927"
                    border.width: 1
                    border.color: gameSearchField.activeFocus ? "#00D9FF" : "#29384B"
                }
                onTextChanged: {
                    if (root.searchText !== text)
                        root.searchText = text
                }
            }

            Grid {
                id: grid
                width: parent.width
                columns: width >= 1250 ? 4 : width >= 850 ? 3 : 2
                spacing: 22
                property real responsiveCardScale: Math.max(
                    0.72, Math.min(1.0, root.width / 1260)
                )
                property real cardWidth: Math.max(
                    150,
                    Math.min(
                        245 * responsiveCardScale,
                        (width - spacing * (columns - 1)) / columns
                    )
                )

                Repeater {
                    model: root.filteredGames()
                    delegate: GameCard {
                        width: grid.cardWidth
                        height: width * 310 / 245
                        gameName: String(modelData.name || "")
                        imageSource: String(modelData.imageSource || "")
                        gameColor: String(modelData.color || "#00D9FF")
                        sourcePath: String(modelData.sourcePath || "")
                        isCustom: Boolean(modelData.isCustom)
                        onHoverChanged: root.setCardHovered(hovered)
                    }
                }
            }

            Text {
                width: parent.width
                visible: root.filteredGames().length === 0
                text: root.searchText.trim().length
                      ? "لا توجد لعبة تطابق عبارة البحث."
                      : "لا توجد ألعاب لعرضها في مصدر الألعاب الحالي."
                color: "#8B9DB2"
                font.pixelSize: 13
                horizontalAlignment: Text.AlignHCenter
            }
        }

        NumberAnimation {
            id: autoScrollAnimation
            target: dashboardFlickable
            property: "contentY"
            to: Math.max(0, dashboardFlickable.contentHeight - dashboardFlickable.height)
            duration: Math.max(
                1,
                Math.round(
                    Math.max(
                        0,
                        dashboardFlickable.contentHeight - dashboardFlickable.height
                        - dashboardFlickable.contentY
                    ) * 1000 / 22
                )
            )
            loops: 1
            easing.type: Easing.Linear
            onFinished: {
                root.autoScrollArmed = false
                autoScrollResumeTimer.stop()
                if (root.autoScrollEnabled && !root.cardHovered
                        && root.searchText.trim().length === 0
                        && dashboardFlickable.contentHeight > dashboardFlickable.height + 8) {
                    scrollToTopAnimation.restart()
                }
            }
            running: root.autoScrollEnabled
                     && root.autoScrollArmed
                     && !root.cardHovered
                     && root.searchText.trim().length === 0
                     && dashboardFlickable.contentHeight > dashboardFlickable.height + 8
        }

        NumberAnimation {
            id: scrollToTopAnimation
            target: dashboardFlickable
            property: "contentY"
            to: 0
            duration: 480
            easing.type: Easing.OutCubic
            onFinished: {
                if (root.autoScrollEnabled && !root.cardHovered
                        && root.searchText.trim().length === 0
                        && dashboardFlickable.contentHeight > dashboardFlickable.height + 8) {
                    root.autoScrollArmed = true
                } else {
                    root.autoScrollArmed = false
                }
            }
        }

        Timer {
            id: autoScrollResumeTimer
            interval: 3000
            repeat: false
            onTriggered: {
                if (root.autoScrollEnabled && !root.cardHovered
                        && !dashboardFlickable.moving
                        && root.searchText.trim().length === 0
                        && dashboardFlickable.contentHeight > dashboardFlickable.height + 8) {
                    if (root.autoScrollAtEnd()) {
                        scrollToTopAnimation.restart()
                    } else {
                        root.autoScrollArmed = true
                    }
                }
            }
        }
    }

    Timer {
        interval: 5000
        running: true
        repeat: true
        onTriggered: root.refreshGames()
    }

    Connections {
        target: appController
        ignoreUnknownSignals: true
        function onDashboardAutoScrollEnabledChanged(enabled) {
            root.autoScrollEnabled = Boolean(enabled)
            root.autoScrollArmed = false
            autoScrollAnimation.stop()
            scrollToTopAnimation.stop()
            if (enabled && !root.cardHovered)
                autoScrollResumeTimer.restart()
        }
    }

    onAutoScrollEnabledChanged: {
        autoScrollArmed = false
        autoScrollAnimation.stop()
        scrollToTopAnimation.stop()
        if (autoScrollEnabled && !cardHovered && searchText.trim().length === 0)
            autoScrollResumeTimer.restart()
    }

    onSearchTextChanged: {
        if (searchText.trim().length > 0) {
            autoScrollArmed = false
            autoScrollResumeTimer.stop()
            autoScrollAnimation.stop()
            scrollToTopAnimation.restart()
        } else if (autoScrollEnabled && !cardHovered && !autoScrollAtEnd()) {
            autoScrollResumeTimer.restart()
        } else {
            autoScrollResumeTimer.stop()
        }
    }

    Component.onCompleted: {
        root.syncAutoScrollSetting()
        root.refreshGames()
        if (root.autoScrollEnabled)
            autoScrollResumeTimer.restart()
    }
}

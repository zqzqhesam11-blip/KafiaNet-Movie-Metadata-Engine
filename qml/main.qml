import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "pages"

ApplicationWindow {

    id: window
    objectName: "mainWindow"

    visible: true

    width: 1500
    height: 900

    minimumWidth: 680
    minimumHeight: 700

    title: "CN PlayHub"

    color: "#070910"

    property string activePage: "الألعاب"
    property bool sidebarCollapsed: false
    property int sidebarWidth: sidebarCollapsed ? 78 : 240

    property bool appUnlocked: false
    property bool loginRequired: appController ? !appController.hasRememberedLogin() : true

    property bool wirelessConnected: true
    property bool usbReady: false
    property bool customSourceReady: false
    property string customSourcePath: ""
    property string activeSource: "WIRELESS"
    property string pubgSourceSize: "Saved"

    property int totalGames: 0
    property int transferPercent: 0
    property int transferCompletedCount: appController && appController.getTransferSummary
                                         ? Number(appController.getTransferSummary().completedToday || 0)
                                         : 0
    property string transferSpeed: "0 B/s"
    property string transferEta: "00:00"

    // =============================================================
    // ANDROID / ADB DEVICE STATE
    // =============================================================

    property bool adbDeviceConnected: false
    property string wirelessPairingQrUrl: ""
    property string wirelessPairingMessage: "جاهز لإضافة هاتف Android عبر QR."
    property string wirelessPairingStatus: "idle"
    property string legacyAdbWifiMessage: "حدد هاتف Android ثم اضغط تفعيل الاتصال للأجهزة القديمة."
    property var iphoneTransferState: ({
        status: "idle",
        message: "اختر VLC أو nPlayer لبدء نقل iPhone.",
        selected_count: 0,
        selected_summary: "لم يتم اختيار ملفات",
        url: "",
        percent: 0,
        sent_bytes: 0,
        total_bytes: 0,
        target: ""
    })
    property string iphoneTransferTarget: "vlc"
    property string iphoneReceiverUrl: ""
    property string iphoneVlcPasscode: ""
    property string legacyAdbWifiStatus: "idle"

    function updateLegacyAdbWifiState(state) {
        var value = state || {}
        window.legacyAdbWifiMessage = String(
            value.message || "بانتظار تهيئة اتصال الهاتف."
        )
        window.legacyAdbWifiStatus = String(value.status || "idle")
    }

    function updateWirelessPairingState(state) {
        var value = state || {}
        window.wirelessPairingQrUrl = String(value.qr_url || "")
        window.wirelessPairingMessage = String(
            value.message || "بانتظار إجراء الاقتران."
        )
        window.wirelessPairingStatus = String(value.status || "idle")
    }
    function updateIPhoneTransferState(state) {
        var value = state || {}
        window.iphoneTransferState = value
    }

    function deviceUnitsForSerials(serials) {
        var total = 0
        var selected = serials || []
        for (var i = 0; i < selected.length; ++i) {
            var target = null
            for (var j = 0; j < window.adbDevices.length; ++j) {
                if (window.adbDevices[j].serial === selected[i]) {
                    target = window.adbDevices[j]
                    break
                }
            }
            if (target)
                total += Math.max(1, Number(target.units || 1))
        }
        return total
    }

    function refreshDashboardGameCount() {
        if (!appController || !appController.getDashboardGames) {
            window.totalGames = 0
            return
        }
        try {
            var discoveredGames = appController.getDashboardGames() || []
            window.totalGames = discoveredGames.length
        } catch (error) {
            console.warn("Could not refresh dashboard game count:", error)
        }
    }

    function refreshDailyTransferCount() {
        if (!appController || !appController.getTransferSummary)
            return
        try {
            var summary = appController.getTransferSummary() || {}
            window.transferCompletedCount = Number(summary.completedToday || 0)
        } catch (error) {
            console.warn("Could not refresh today's transfer count:", error)
        }
    }

    function updateAdbDeviceStatus() {
        var availableUnits = window.deviceUnitsForSerials(
            window.adbDevices.map(function(item) { return item.serial })
        )
        var selectedUnits = window.deviceUnitsForSerials(window.selectedAdbSerials)
        window.adbDeviceConnected = window.adbDevices.length > 0
        if (window.adbDevices.length === 0) {
            window.adbDeviceText = "لا يوجد جهاز متصل"
        } else {
            window.adbDeviceText = window.adbDevices.length
                    + " جهاز متصل - " + window.selectedAdbSerials.length + " محدد"
        }
    }

    property string adbDeviceText: "لا يوجد جهاز متصل"

    function updateBreakDeviceStatus() {
        var rows = window.breakDevices || []
        var wifi = rows.filter(function(item) {
            return String(item.type || "") === "wifi_receiver"
        })
        var usb = rows.filter(function(item) {
            return String(item.type || "") === "usb_storage"
        })
        window.breakDeviceConnected = wifi.length > 0
        if (wifi.length === 0 && usb.length === 0) {
            window.breakDeviceText = "لا يوجد هاتف أو فلاشة متصلة"
        } else {
            window.breakDeviceText = wifi.length + " هاتف Wi-Fi"
                + (usb.length ? " • " + usb.length + " فلاشة" : "")
                + " • " + window.selectedBreakSerials.length + " محدد"
        }
    }

    property var adbDevices: []
    property var selectedAdbSerials: []
    property var breakDevices: []
    property var selectedBreakSerials: []
    property bool breakDeviceConnected: false
    property string breakDeviceText: "لا يوجد هاتف يفتح تطبيق الاستقبال"
    property bool operationBusy: false
    property bool operationPaused: false
    property string renameDeviceSerial: ""
    property string renameDeviceDisplayName: ""
    property var transferDevices: []
    property bool transferPanelDismissed: false
    property bool transferPanelCollapsed: false
    property bool transferCompletedCountVisible: true

    // User-resizable floating transfer panel; dimensions stay within the main window.
    property real transferPanelWidth: 250
    property real transferPanelHeight: 850
    property real transferPanelRightMargin: 16
    property real transferPanelBottomMargin: 16

    function clampTransferPanelWidth(value) {
        var maximum = Math.max(250, Math.min(900, window.width - 32))
        return Math.max(250, Math.min(maximum, Number(value) || 250))
    }

    function clampTransferPanelHeight(value) {
        var maximum = Math.max(150, window.height - 32)
        return Math.max(150, Math.min(maximum, Number(value) || 850))
    }

    // Full-screen guard is an application-level kiosk-style lock.
    property bool fullscreenLocked: false
    property bool fullscreenGuardEnabled: false
    property bool pendingFullscreenUnlock: false
    property bool pendingFullscreenClose: false
    property bool wasMaximizedBeforeLock: false
    property real savedWindowX: 0
    property real savedWindowY: 0
    property real savedWindowWidth: 1500
    property real savedWindowHeight: 900

    function enterFullscreenLock() {
        if (fullscreenLocked) {
            askWindowUnlock()
            return
        }

        // The native Windows desktop guard is required before the
        // password-protected fullscreen lock can activate.
        var guardReady = Boolean(
            appController && appController.setFullscreenProtection(true)
        )
        // Do not present this as a protected fullscreen lock if Windows did not
        // confirm the native guard. The controller already explains the failure.
        if (!guardReady) {
            fullscreenGuardEnabled = false
            console.warn(
                "FULLSCREEN LOCK: Windows protection was not confirmed; "
                + "refusing to enter the locked fullscreen state."
            )
            return
        }
        fullscreenGuardEnabled = true

        wasMaximizedBeforeLock = visibility === Window.Maximized
        savedWindowX = x
        savedWindowY = y
        savedWindowWidth = width
        savedWindowHeight = height
        fullscreenLocked = true
        // Keep the normal decorated Qt window flags intact. showFullScreen()
        // changes only its visibility state; showNormal() can then restore
        // the native caption, close button, and taskbar without recreating HWND.
        Qt.callLater(function() {
            window.showFullScreen()
            window.requestActivate()
        })
    }

    function openFullscreenPasswordDialog(closeApplicationOnSuccess) {
        if (windowUnlockDialog.visible) {
            if (closeApplicationOnSuccess)
                pendingFullscreenClose = true
            return
        }

        pendingFullscreenClose = Boolean(closeApplicationOnSuccess)
        windowUnlockPassword.text = ""
        windowUnlockError.visible = false
        windowUnlockDialog.open()
        Qt.callLater(function() {
            windowUnlockPassword.forceActiveFocus()
        })
    }

    function askWindowUnlock() {
        openFullscreenPasswordDialog(false)
    }

    function logoutFromSettings() {
        if (!appController || !appController.clearRememberedLogin())
            return false
        window.loginRequired = true
        startupPasswordField.text = ""
        startupPasswordError.visible = false
        Qt.callLater(function() { startupPasswordField.forceActiveFocus() })
        return true
    }

    function handleWindowUnlock() {
        if (pendingFullscreenUnlock)
            return

        if (appController && appController.verifyWindowPassword(windowUnlockPassword.text)) {
            windowUnlockError.visible = false
            pendingFullscreenUnlock = true
            // Wait for the modal popup's closed signal before changing
            // the window state; closing the root window too early can race
            // the popup transition.
            windowUnlockDialog.close()
        } else {
            windowUnlockError.visible = true
            windowUnlockPassword.selectAll()
            windowUnlockPassword.forceActiveFocus()
        }
    }

    function leaveFullscreenLock(closeApplicationAfterUnlock) {
        if (!fullscreenLocked)
            return

        // Do not mutate Window.flags or hide/recreate the native window.
        // Switching visibility state preserves Windows caption controls.
        // Restore the native taskbar protection only after Qt has left
        // fullscreen, otherwise the fullscreen HWND can cover the taskbar
        // during the restore operation.
        fullscreenLocked = false
        Qt.callLater(function() {
            window.showNormal()
            window.x = savedWindowX
            window.y = savedWindowY
            window.width = savedWindowWidth
            window.height = savedWindowHeight

            if (wasMaximizedBeforeLock)
                window.showMaximized()

            window.raise()
            window.requestActivate()

            Qt.callLater(function() {
                if (appController && fullscreenGuardEnabled)
                    appController.setFullscreenProtection(false)
                fullscreenGuardEnabled = false
                if (closeApplicationAfterUnlock)
                    window.close()
            })
        })
    }

    onClosing: function(closeEvent) {
        // Normal window closing is deliberately password-free. While the
        // fullscreen lock is active, however, closing is treated as a
        // protected exit and the close event must wait for the password.
        if (fullscreenLocked) {
            closeEvent.accepted = false
            openFullscreenPasswordDialog(true)
            return
        }

        closeEvent.accepted = true
        if (appController)
            appController.releaseFullscreenProtection()
    }

    onVisibilityChanged: {
        if (fullscreenLocked && visibility !== Window.FullScreen) {
            Qt.callLater(function() {
                if (window.fullscreenLocked
                        && window.visibility !== Window.FullScreen)
                    window.showFullScreen()
            })
        }
    }

    onActiveChanged: {
        if (fullscreenLocked && active) {
            Qt.callLater(function() {
                if (!window.fullscreenLocked)
                    return
                window.showFullScreen()
                if (appController && window.fullscreenGuardEnabled)
                    appController.setFullscreenProtection(true)
            })
        }
    }

    // Stable model: update existing rows in place so progress ticks do not
    // reset ListView's model or jump the user's scroll position.
    ListModel {
        id: transferDevicesModel
    }

    function syncTransferDeviceModel(devices) {
        const incomingRows = devices || []
        const desiredSerials = []

        for (let i = 0; i < incomingRows.length; ++i) {
            const incoming = incomingRows[i]
            const serial = String(incoming.serial || "")
            if (serial.length === 0)
                continue

            desiredSerials.push(serial)
            const rowData = {
                serial: serial,
                deviceModel: String(incoming.model || "Android"),
                game: String(incoming.game || ""),
                kind: String(incoming.kind || ""),
                status: String(incoming.status || "انتظار"),
                percent: Number(incoming.percent === undefined ? 0 : incoming.percent),
                operation: String(incoming.operation || ""),
                speed: String(incoming.speed || "--"),
                eta: String(incoming.eta || "--"),
                error: String(incoming.error || ""),
                cancelled: Boolean(incoming.cancelled),
                completed: Boolean(incoming.completed),
                awaitingFallback: Boolean(incoming.awaitingFallback)
            }

            let rowIndex = -1
            for (let j = 0; j < transferDevicesModel.count; ++j) {
                if (transferDevicesModel.get(j).serial === serial) {
                    rowIndex = j
                    break
                }
            }

            if (rowIndex < 0) {
                transferDevicesModel.append(rowData)
            } else {
                const roleNames = Object.keys(rowData)
                const existingRow = transferDevicesModel.get(rowIndex)
                for (let k = 0; k < roleNames.length; ++k) {
                    const roleName = roleNames[k]
                    if (existingRow[roleName] !== rowData[roleName]) {
                        transferDevicesModel.setProperty(
                            rowIndex, roleName, rowData[roleName]
                        )
                    }
                }
            }
        }

        // Remove only devices that are no longer in the controller's snapshot.
        // Ordinary percentage/speed updates never clear or replace the model.
        for (let i = transferDevicesModel.count - 1; i >= 0; --i) {
            const serial = transferDevicesModel.get(i).serial
            if (desiredSerials.indexOf(serial) < 0)
                transferDevicesModel.remove(i)
        }
    }
    property string operationMessage: ""
    property string deviceCopyHelpTitle: "إرشادات إصلاح النسخ"
    property string deviceCopyHelpText: ""

    property var androidDataFallbackQueue: []
    property bool androidDataFallbackDialogActive: false
    property string androidDataFallbackSerial: ""
    property string androidDataFallbackGame: ""
    property string androidDataFallbackDestination: ""
    property string androidDataFallbackReason: ""

    function queueAndroidDataFallback(serial, gameName, destination, reason) {
        const queue = window.androidDataFallbackQueue.slice()
        queue.push({
            serial: String(serial || ""),
            gameName: String(gameName || "اللعبة"),
            destination: String(destination || "/sdcard/"),
            reason: String(reason || "")
        })
        window.androidDataFallbackQueue = queue
        window.openNextAndroidDataFallback()
    }

    function openNextAndroidDataFallback() {
        if (window.androidDataFallbackDialogActive
                || window.androidDataFallbackQueue.length === 0)
            return

        const queue = window.androidDataFallbackQueue.slice()
        const next = queue.shift()
        window.androidDataFallbackQueue = queue
        window.androidDataFallbackSerial = next.serial
        window.androidDataFallbackGame = next.gameName
        window.androidDataFallbackDestination = next.destination
        window.androidDataFallbackReason = next.reason
        window.androidDataFallbackDialogActive = true
        androidDataFallbackDialog.open()
    }

    function finishAndroidDataFallback(useRoot) {
        const serial = window.androidDataFallbackSerial
        if (!serial)
            return

        if (useRoot) {
            if (!appController.copyToDeviceRoot(serial))
                appController.declineRootFallback(serial)
        } else {
            appController.declineRootFallback(serial)
        }

        window.androidDataFallbackDialogActive = false
        androidDataFallbackDialog.close()
        window.androidDataFallbackSerial = ""
        window.androidDataFallbackGame = ""
        window.androidDataFallbackDestination = ""
        window.androidDataFallbackReason = ""
        Qt.callLater(window.openNextAndroidDataFallback)
    }

    // =============================================================
    // MAIN
    // =============================================================

    Row {

        anchors.fill: parent

        spacing: 0


        // =========================================================
        // SIDEBAR
        // =========================================================

        Rectangle {

            objectName: "mainSidebar"

            width: window.sidebarWidth

            Behavior on width {
                NumberAnimation { duration: 180; easing.type: Easing.OutCubic }
            }

            height: parent.height

            color: "#0B0E16"


            Column {

                anchors.fill: parent

                anchors.margins: window.sidebarCollapsed ? 10 : 18

                spacing: 10


                Rectangle {

                    width: parent.width

                    height: 75

                    color: "transparent"


                    RowLayout {
                        anchors.fill: parent
                        spacing: 5

                        Column {
                            visible: !window.sidebarCollapsed
                            Layout.fillWidth: true
                            Layout.alignment: Qt.AlignVCenter
                            spacing: 2

                            Text {
                                text: "كافيه نت"
                                color: "#00D9FF"
                                font.pixelSize: 27
                                font.bold: true
                            }

                            Text {
                                text: "هشام الريمي"
                                color: "#737B8F"
                                font.pixelSize: 13
                                font.bold: true
                            }
                        }

                        Text {
                            visible: window.sidebarCollapsed
                            Layout.fillWidth: true
                            text: "KN"
                            color: "#00D9FF"
                            font.pixelSize: 21
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }

                        Button {
                            Layout.preferredWidth: 32
                            Layout.preferredHeight: 32
                            text: window.sidebarCollapsed ? "›" : "‹"
                            onClicked: window.sidebarCollapsed = !window.sidebarCollapsed

                            background: Rectangle {
                                radius: 8
                                color: parent.hovered ? "#1C2A3A" : "#111925"
                                border.width: 1
                                border.color: "#2C3B50"
                            }

                            contentItem: Text {
                                text: window.sidebarCollapsed ? "›" : "‹"
                                color: "#B9C9DE"
                                font.pixelSize: 19
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                        }
                    }

                }


                Rectangle {

                    width: parent.width

                    height: 1

                    color: "#202532"

                }


                Item {

                    width: 1

                    height: 8

                }


                Repeater {

                    model: [
                        { icon: "▦", title: "الألعاب", page: "الألعاب" },
                        { icon: "⇄", title: "نقل الملفات", page: "نقل الملفات" },
                        { icon: "◷", title: "الاستراحة", page: "الاستراحة" },
                        { icon: "↓", title: "التثبيت", page: "التثبيت" },
                        { icon: "↻", title: "سجل النقل", page: "سجل النقل" },
                        { icon: "▣", title: "التخزين", page: "التخزين" },
                        { icon: "⚙", title: "الإعدادات", page: "الإعدادات" }
                    ]


                    delegate: Rectangle {

                        width: parent.width

                        height: 48

                        radius: 13

                        color: window.activePage === modelData.page
                               ? "#122B3A"
                               : navMouseArea.containsMouse ? "#111C2A" : "transparent"
                        border.width: window.activePage === modelData.page ? 1 : 0
                        border.color: "#25485B"


                        Rectangle {

                            visible: window.activePage === modelData.page

                            width: 3

                            height: 28

                            radius: 2

                            anchors.left: parent.left

                            anchors.verticalCenter: parent.verticalCenter

                            color: "#00D9FF"

                        }


                        Text {

                            anchors.fill: parent

                            anchors.leftMargin: window.sidebarCollapsed ? 0 : 18

                            verticalAlignment: Text.AlignVCenter
                            horizontalAlignment: window.sidebarCollapsed
                                                 ? Text.AlignHCenter : Text.AlignLeft

                            text: window.sidebarCollapsed
                                  ? modelData.icon
                                  : modelData.icon + "   " + modelData.title
                            font.family: "Segoe UI Symbol"
                            font.pixelSize: window.sidebarCollapsed ? 22 : 15

                            color: window.activePage === modelData.page
                                   ? "#F1FAFF"
                                   : navMouseArea.containsMouse ? "#D5E6F3" : "#9AAEC0"

                            font.bold: window.activePage === modelData.page

                        }


                        ToolTip.visible: window.sidebarCollapsed && navMouseArea.containsMouse
                        ToolTip.text: modelData.title
                        ToolTip.delay: 350

                        MouseArea {
                            id: navMouseArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor

                            onClicked: {

                                window.activePage = modelData.page

                            }

                        }

                    }

                }


                Item {

                    width: 1

                    height: 6

                }


                // SYSTEM STATUS

                Rectangle {
                    width: parent.width
                    height: window.sidebarCollapsed ? 72 : 112
                    radius: 14
                    color: "#0F141E"
                    border.width: 1
                    border.color: "#1E2634"

                    Column {
                        anchors.fill: parent
                        anchors.margins: window.sidebarCollapsed ? 6 : 14
                        spacing: window.sidebarCollapsed ? 5 : 9

                        Text {
                            visible: !window.sidebarCollapsed
                            text: "حالة النظام"
                            color: "#7E879A"
                            font.pixelSize: 12
                        }

                        Row {
                            width: parent.width
                            spacing: window.sidebarCollapsed ? 0 : 8

                            Rectangle {
                                width: 9
                                height: 9
                                radius: 5
                                color: "#27D17F"
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                visible: !window.sidebarCollapsed
                                text: "النظام يعمل"
                                color: "#D9E0EC"
                                font.pixelSize: 13
                            }
                        }

                        Row {
                            width: parent.width
                            spacing: window.sidebarCollapsed ? 0 : 8

                            Text {
                                visible: !window.sidebarCollapsed
                                text: "الألعاب"
                                color: "#687285"
                                font.pixelSize: 11
                            }

                            Text {
                                text: String(window.totalGames)
                                color: "#00D9FF"
                                font.pixelSize: 12
                                font.bold: true
                                width: window.sidebarCollapsed ? parent.width : implicitWidth
                                horizontalAlignment: window.sidebarCollapsed
                                                     ? Text.AlignHCenter : Text.AlignLeft
                            }
                        }
                    }
                }


                Item {

                    width: 1

                    height: 1

                }


                Text {
                    visible: !window.sidebarCollapsed
                    width: parent.width
                    text: "هشام الريمي"
                    color: "#3F4757"
                    horizontalAlignment: Text.AlignHCenter
                    font.pixelSize: 11
                }

                Text {
                    visible: window.sidebarCollapsed
                    width: parent.width
                    text: "👤"
                    color: "#3F4757"
                    horizontalAlignment: Text.AlignHCenter
                    font.pixelSize: 18
                }

            }

        }


        // =========================================================
        // MAIN AREA
        // =========================================================

        Rectangle {

            width: parent.width - window.sidebarWidth

            height: parent.height

            color: "#070910"


            Column {

                anchors.fill: parent

                spacing: 0


                // =================================================
                // HEADER
                // =================================================

                Rectangle {
                    id: mainHeader
                    objectName: "mainHeader"
                    width: parent.width
                    height: headerControls.implicitHeight + 24
                    color: "#0B0E16"

                    Flow {
                        id: headerControls
                        objectName: "mainHeaderControls"
                        x: 14
                        y: 12
                        width: parent.width - 28
                        spacing: window.width < 1200 ? 8 : 14
                        flow: Flow.LeftToRight


                        ColumnLayout {
                            width: 220
                            height: 58
                            spacing: 3


                            Text {

                                text: window.activePage

                                color: "#FFFFFF"

                                font.pixelSize: 28

                                font.bold: true

                            }


                            Text {

                                text: "إدارة ونقل ألعاب الأجهزة بسهولة وسرعة"

                                color: "#737C90"

                                font.pixelSize: 13

                            }

                        }


                        // =================================================
                        // PUBG SOURCE SIZE
                        // =================================================

                        Rectangle {
                            width: 175
                            height: 58
                            radius: 12
                            color: "#0E121A"
                            border.width: 1
                            border.color: "#202938"

                            Column {
                                anchors.fill: parent
                                anchors.margins: 8
                                spacing: 2

                                Text {
                                    text: "حجم PUBG / FLASH"
                                    color: "#AAB6C8"
                                    font.pixelSize: 10
                                    font.bold: true
                                }

                                ComboBox {
                                    id: pubgSourceSizeSelector
                                    width: parent.width
                                    height: 34
                                    model: ["كامل", "متوسط", "منخفض"]
                                    currentIndex: window.pubgSourceSize === "Medium"
                                                  ? 1
                                                  : window.pubgSourceSize === "Low" ? 2 : 0

                                    onActivated: {
                                        var values = ["Saved", "Medium", "Low"]
                                        appController.setPubgSourceSize(values[index])
                                    }

                                    indicator: Text {
                                        x: pubgSourceSizeSelector.width - width - 11
                                        y: (pubgSourceSizeSelector.height - height) / 2
                                        text: pubgSourceSizeSelector.popup.visible ? "⌃" : "⌄"
                                        color: "#67D9EA"
                                        font.pixelSize: 16
                                        font.bold: true
                                        verticalAlignment: Text.AlignVCenter
                                    }

                                    background: Rectangle {
                                        radius: 10
                                        color: pubgSourceSizeSelector.pressed
                                               ? "#1B2B3D" : "#111C2B"
                                        border.width: 1
                                        border.color: pubgSourceSizeSelector.popup.visible
                                                      ? "#29B7D1" : "#344A63"
                                        gradient: Gradient {
                                            GradientStop { position: 0.0; color: "#19283B" }
                                            GradientStop { position: 1.0; color: "#101925" }
                                        }
                                    }

                                    contentItem: Text {
                                        text: pubgSourceSizeSelector.displayText
                                        color: "#F3F7FC"
                                        font.pixelSize: 12
                                        font.bold: true
                                        verticalAlignment: Text.AlignVCenter
                                        horizontalAlignment: Text.AlignRight
                                        leftPadding: 12
                                        rightPadding: 34
                                        elide: Text.ElideRight
                                    }

                                    delegate: ItemDelegate {
                                        width: pubgSourceSizeSelector.width
                                        height: 40
                                        highlighted: pubgSourceSizeSelector.highlightedIndex === index

                                        contentItem: Row {
                                            anchors.fill: parent
                                            anchors.leftMargin: 11
                                            anchors.rightMargin: 11
                                            spacing: 9

                                            Text {
                                                width: 18
                                                height: parent.height
                                                text: pubgSourceSizeSelector.currentIndex === index ? "✓" : ""
                                                color: "#52D6E8"
                                                font.pixelSize: 13
                                                font.bold: true
                                                verticalAlignment: Text.AlignVCenter
                                            }

                                            Text {
                                                width: parent.width - 27
                                                height: parent.height
                                                text: modelData
                                                color: pubgSourceSizeSelector.currentIndex === index
                                                       ? "#FFFFFF" : "#C7D2E2"
                                                font.pixelSize: 12
                                                font.bold: pubgSourceSizeSelector.currentIndex === index
                                                horizontalAlignment: Text.AlignRight
                                                verticalAlignment: Text.AlignVCenter
                                            }
                                        }

                                        background: Rectangle {
                                            radius: 8
                                            color: parent.highlighted ? "#1B3C4A"
                                                   : parent.pressed ? "#213044" : "transparent"
                                            border.width: parent.highlighted ? 1 : 0
                                            border.color: "#2CAFC7"
                                        }
                                    }

                                    popup: Popup {
                                        y: pubgSourceSizeSelector.height + 5
                                        width: pubgSourceSizeSelector.width
                                        implicitHeight: contentItem.implicitHeight + 12
                                        padding: 6

                                        background: Rectangle {
                                            radius: 12
                                            color: "#0D1521"
                                            border.width: 1
                                            border.color: "#2B5369"
                                        }

                                        contentItem: ListView {
                                            clip: true
                                            implicitHeight: contentHeight
                                            model: pubgSourceSizeSelector.popup.visible
                                                   ? pubgSourceSizeSelector.delegateModel : null
                                            currentIndex: pubgSourceSizeSelector.highlightedIndex
                                            spacing: 3
                                            boundsBehavior: Flickable.StopAtBounds
                                        }
                                    }
                                }
                            }
                        }


                        // =================================================
                        // WIRELESS
                        // =================================================

                        Rectangle {

                            width: 155

                            height: 58

                            radius: 12

                            color: window.wirelessConnected
                                   ? "#0E171C"
                                   : "#151015"

                            border.width: 1

                            border.color: window.wirelessConnected
                                           ? "#193642"
                                           : "#3A2025"


                            Column {

                                anchors.fill: parent

                                anchors.margins: 10

                                spacing: 3


                                Text {

                                    text: "LAN"

                                    color: window.wirelessConnected
                                           ? "#00D9FF"
                                           : "#D96B76"

                                    font.pixelSize: 12

                                    font.bold: true

                                }


                                Row {

                                    spacing: 6


                                    Rectangle {

                                        width: 7

                                        height: 7

                                        radius: 4

                                        color: window.wirelessConnected
                                               ? "#27D17F"
                                               : "#D94D5B"

                                        anchors.verticalCenter: parent.verticalCenter

                                    }


                                    Text {

                                        text: window.wirelessConnected
                                              ? "متصل"
                                              : "غير متصل"

                                        color: "#B9C3D2"

                                        font.pixelSize: 11

                                    }

                                }

                            }


                            MouseArea {

                                anchors.fill: parent

                                cursorShape: Qt.PointingHandCursor

                                onClicked: {
                                    if (appController.useWirelessSource()) {
                                        window.wirelessConnected = true
                                        window.usbReady = false
                                        window.customSourceReady = false
                                        window.activeSource = "WIRELESS"
                                    }
                                }

                            }

                        }


                        // =================================================
                        // USB
                        // =================================================

                        Rectangle {

                            width: 135

                            height: 58

                            radius: 12

                            color: window.usbReady
                                   ? "#101820"
                                   : "#151015"

                            border.width: 1

                            border.color: window.usbReady
                                           ? "#243A43"
                                           : "#3A2025"


                            Column {

                                anchors.fill: parent

                                anchors.margins: 10

                                spacing: 3


                                Text {

                                    text: "HDD"

                                    color: "#FFFFFF"

                                    font.pixelSize: 12

                                    font.bold: true

                                }


                                Row {

                                    spacing: 6


                                    Rectangle {

                                        width: 7

                                        height: 7

                                        radius: 4

                                        color: window.usbReady
                                               ? "#27D17F"
                                               : "#D94D5B"

                                        anchors.verticalCenter: parent.verticalCenter

                                    }


                                    Text {

                                        text: window.usbReady
                                              ? "متصل"
                                              : "غير متصل"

                                        color: "#B9C3D2"

                                        font.pixelSize: 11

                                    }

                                }

                            }


                            MouseArea {

                                anchors.fill: parent

                                cursorShape: Qt.PointingHandCursor

                                onClicked: {
                                    if (appController.useUsbSource()) {
                                        window.usbReady = true
                                        window.wirelessConnected = false
                                        window.customSourceReady = false
                                        window.activeSource = "USB"
                                    }
                                }

                            }

                        }



                        // =================================================
                        // CUSTOM GAMES SOURCE
                        // =================================================

                        Rectangle {
                            width: 132
                            height: 58
                            radius: 12
                            color: window.activeSource === "CUSTOM"
                                   ? "#10202B" : "#10141D"
                            border.width: 1
                            border.color: window.activeSource === "CUSTOM"
                                           ? "#00B8D9" : "#263445"

                            Column {
                                anchors.fill: parent
                                anchors.margins: 9
                                spacing: 3

                                Text {
                                    text: "مخصص"
                                    color: window.activeSource === "CUSTOM"
                                           ? "#00D9FF" : "#FFFFFF"
                                    font.pixelSize: 12
                                    font.bold: true
                                }

                                Text {
                                    width: parent.width
                                    text: window.customSourcePath.length > 0
                                          ? "مجلد ألعاب محدد"
                                          : "اختيار مجلد"
                                    color: "#AAB6C8"
                                    font.pixelSize: 10
                                    elide: Text.ElideRight
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (appController.chooseCustomSource()) {
                                        var sourceState = appController.getSourceState()
                                        window.activeSource = "CUSTOM"
                                        window.customSourceReady = true
                                        window.customSourcePath = sourceState.customPath || ""
                                        window.wirelessConnected = false
                                        window.usbReady = false
                                    }
                                }
                            }
                        }


                        // =================================================
                        // ANDROID DEVICES / ADB
                        // =================================================

                        Rectangle {

                            // Keep the device picker inside the red boundary marked by the user.
                            width: 148
                            height: 52

                            radius: 12

                            color: (window.activePage === "الاستراحة"
                                    ? window.breakDeviceConnected
                                    : window.adbDeviceConnected)
                                   ? "#0E171C" : "#151015"

                            border.width: 1

                            border.color: (window.activePage === "الاستراحة"
                                           ? window.breakDeviceConnected
                                           : window.adbDeviceConnected)
                                          ? "#193642" : "#3A2025"

                            Column {

                                anchors.fill: parent
                                anchors.margins: 10
                                spacing: 3

                                Text {

                                    text: window.activePage === "الاستراحة"
                                          ? "أجهزة الاستراحة ▤" : "الأجهزة ▤"

                                    color: (window.activePage === "الاستراحة"
                                            ? window.breakDeviceConnected
                                            : window.adbDeviceConnected)
                                           ? "#00D9FF" : "#D96B76"

                                    font.pixelSize: 12
                                    font.bold: true

                                }

                                Row {

                                    spacing: 6

                                    Rectangle {

                                        width: 7
                                        height: 7
                                        radius: 4

                                        color: (window.activePage === "الاستراحة"
                                                ? window.breakDeviceConnected
                                                : window.adbDeviceConnected)
                                               ? "#27D17F" : "#D94D5B"

                                        anchors.verticalCenter: parent.verticalCenter

                                    }

                                    Text {

                                        text: window.activePage === "الاستراحة"
                                              ? window.breakDeviceText
                                              : (window.adbDeviceConnected
                                                 ? window.adbDeviceText : "لا يوجد جهاز متصل")

                                        color: "#FFFFFF"
                                        font.pixelSize: 10

                                        elide: Text.ElideRight
                                        maximumLineCount: 1

                                    }

                                }

                            }

                            MouseArea {

                                anchors.fill: parent

                                cursorShape: Qt.PointingHandCursor

                                onClicked: {
                                    if (window.activePage === "الاستراحة") {
                                        if (appController && appController.refreshBreakDevices)
                                            window.breakDevices = appController.refreshBreakDevices()
                                        window.updateBreakDeviceStatus()
                                        breakDevicePopup.open()
                                    } else {
                                        appController.refreshADBDevices()
                                        adbDevicePopup.open()
                                    }
                                }

                            }

                        }


                        Rectangle {
                            id: transferCompletedBadge
                            width: 94
                            height: 58
                            radius: 12
                            color: "#101622"
                            border.width: 1
                            border.color: "#245C49"

                            Column {
                                anchors.centerIn: parent
                                width: parent.width - 6
                                spacing: 2

                                Text {
                                    text: window.transferCompletedCountVisible ? "نسخ ناجح اليوم  ◉" : "نسخ ناجح اليوم  ◌"
                                    color: "#91A29E"
                                    font.pixelSize: 10
                                    horizontalAlignment: Text.AlignHCenter
                                    width: parent.width
                                }

                                Text {
                                    objectName: "transferCompletedCountToggle"
                                    text: window.transferCompletedCountVisible
                                          ? String(window.transferCompletedCount) : "•••"
                                    color: "#42D995"
                                    font.pixelSize: 18
                                    font.bold: true
                                    horizontalAlignment: Text.AlignHCenter
                                    width: parent.width
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: window.transferCompletedCountVisible =
                                               !window.transferCompletedCountVisible
                            }
                        }

                        Rectangle {
                            id: fullscreenLockButton
                            objectName: "fullscreenLockButton"
                            width: 46
                            height: 46
                            radius: 11
                            color: window.fullscreenLocked ? "#15372F" : "#10141D"
                            border.width: 1
                            border.color: window.fullscreenLocked ? "#287A58" : "#344254"

                            Text {
                                anchors.centerIn: parent
                                text: window.fullscreenLocked ? "↙" : "⛶"
                                color: window.fullscreenLocked ? "#9BF0C5" : "#C6CEDB"
                                font.pixelSize: 22
                                font.bold: true
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (window.fullscreenLocked)
                                        window.askWindowUnlock()
                                    else
                                        window.enterFullscreenLock()
                                }
                            }
                        }

                        // =================================================
                        // REFRESH
                        // =================================================

                        Rectangle {

                            width: 48

                            height: 48

                            radius: 12

                            color: "#10141D"

                            border.width: 1

                            border.color: "#242B39"


                            Text {

                                anchors.centerIn: parent

                                text: "↻"

                                color: "#AAB3C3"

                                font.pixelSize: 23

                            }


                            MouseArea {

                                anchors.fill: parent

                                cursorShape: Qt.PointingHandCursor

                                onClicked: {

                                    console.log("REFRESH")
                                    if (window.activePage === "الاستراحة") {
                                        if (appController && appController.refreshBreakDevices)
                                            window.breakDevices = appController.refreshBreakDevices()
                                        window.updateBreakDeviceStatus()
                                        breakDevicePopup.open()
                                    } else {
                                        appController.refreshADBDevices()
                                        adbDevicePopup.open()
                                    }

                                }

                            }

                        }


                        // SETTINGS

                        Rectangle {

                            width: 48

                            height: 48

                            radius: 12

                            color: "#10141D"

                            border.width: 1

                            border.color: "#242B39"


                            Text {

                                anchors.centerIn: parent

                                text: "⚙"

                                color: "#AAB3C3"

                                font.pixelSize: 19

                            }


                            MouseArea {

                                anchors.fill: parent

                                cursorShape: Qt.PointingHandCursor

                                onClicked: {

                                    window.activePage = "الإعدادات"

                                }

                            }

                        }

                    }

                }


                // =================================================
                // CONTENT
                // =================================================

                Item {

                    width: parent.width

                    height: parent.height - mainHeader.height


                    Loader {
                        anchors.fill: parent
                        sourceComponent: window.activePage === "الاستراحة"
                                         ? breakWindowPage
                                         : window.activePage === "سجل النقل"
                                           ? transferHistoryPage
                                           : window.activePage === "نقل الملفات"
                                             ? transferFilesPage
                                             : window.activePage === "التثبيت"
                                               ? installAllPage
                                               : window.activePage === "الإعدادات"
                                                 ? settingsPage
                                                 : dashboardPage
                    }

                }

            }

        }

    }


    Timer {
        interval: 15000
        running: true
        repeat: true
        onTriggered: window.refreshDashboardGameCount()
    }

    Timer {
        interval: 60000
        running: true
        repeat: true
        onTriggered: window.refreshDailyTransferCount()
    }

    // Re-discover already-authorized wireless phones after Wi-Fi/ADB reconnects.
    // refreshADBDevices guards against overlapping workers and keeps the UI thread free.
    Timer {
        id: adbAutoDiscoveryTimer
        objectName: "adbAutoDiscoveryTimer"
        interval: 15000
        running: true
        repeat: true
        onTriggered: {
            if (appController)
                appController.refreshADBDevices()
        }
    }

    Component.onCompleted: {
        window.refreshDashboardGameCount()
        window.refreshDailyTransferCount()
        if (appController && appController.getLegacyAdbWifiState)
            window.updateLegacyAdbWifiState(appController.getLegacyAdbWifiState())
        if (appController && appController.getSourceState) {
            var sourceState = appController.getSourceState()
            window.activeSource = sourceState.source || "WIRELESS"
            window.customSourcePath = sourceState.customPath || ""
            window.wirelessConnected =
                    window.activeSource === "WIRELESS" && Boolean(sourceState.exists)
            window.usbReady =
                    window.activeSource === "USB" && Boolean(sourceState.exists)
            window.customSourceReady =
                    window.activeSource === "CUSTOM" && Boolean(sourceState.exists)
        }
        if (appController && appController.getPubgSourceSize) {
            window.pubgSourceSize = appController.getPubgSourceSize() || "Saved"
        }
        if (appController && appController.getADBDevices) {
            appController.refreshADBDevices()
        }
        if (appController && appController.refreshBreakDevices) {
            window.breakDevices = appController.refreshBreakDevices()
            window.selectedBreakSerials = appController.getBreakTargetSelection
                    ? appController.getBreakTargetSelection() : []
            window.updateBreakDeviceStatus()
        }
    }


    // =============================================================
    // CONNECT TO EXISTING CONTROLLER SIGNALS
    // =============================================================

    Connections {

        target: appController

        function onAndroidDataFallbackRequested(serial, gameName, destination, reason) {
            window.queueAndroidDataFallback(serial, gameName, destination, reason)
        }

        function onTransferPercentChanged(percent) {

            window.transferPercent = percent

        }

        function onTransferSpeedChanged(speed) {

            window.transferSpeed = speed

        }

        function onTransferEtaChanged(eta) {

            window.transferEta = eta

        }

        function onTransferSummaryChanged(summary) {
            window.transferCompletedCount = Number(summary && summary.completedToday || 0)
        }

        function onPubgSourceSizeChanged(size) {
            window.pubgSourceSize = String(size || "Saved")
        }

        function onTransferFinished(success, message) {

            if (success) {

                window.transferPercent = 100

            }

            else {

                window.transferPercent = 0

            }

        }

        function onOperationStateChanged(state) {
            window.operationBusy = state !== "IDLE"
        }

        function onTransferPausedChanged(paused) {
            window.operationPaused = paused
        }

        function onTransferBatchChanged(devices) {
            window.transferDevices = devices || []
            window.syncTransferDeviceModel(window.transferDevices)
            if (window.transferDevices.length > 0)
                window.transferPanelDismissed = false
        }

        function onOperationFinished(message) {
            window.operationMessage = message
        }

        function onOperationRejected(message) {
            window.operationMessage = message
        }

        function onMessageChanged(message) {
            window.operationMessage = message
        }

        function onAdbDevicesChanged(devices) {
            console.log("COPY TARGETS FROM PYTHON:", devices || [])
            var incomingDevices = devices || []
            window.adbDevices = incomingDevices
            // Python is the selection source of truth and remaps a phone by
            // physical_id when its selected ADB transport changes from USB to IP:5555.
            window.selectedAdbSerials = incomingDevices.filter(function(device) {
                return Boolean(device.selected)
            }).map(function(device) {
                return device.serial
            })
            window.updateAdbDeviceStatus()
        }

        function onBreakDevicesChanged(devices) {
            window.breakDevices = devices || []
            window.selectedBreakSerials = window.breakDevices.filter(function(device) {
                return Boolean(device.selected)
            }).map(function(device) { return device.serial })
            window.updateBreakDeviceStatus()
        }

        function onWirelessPairingChanged(state) {
            window.updateWirelessPairingState(state)
        }

        function onLegacyAdbWifiChanged(state) {
            window.updateLegacyAdbWifiState(state)
        }

        function onIphoneTransferChanged(state) {
            window.updateIPhoneTransferState(state)
        }

    }

    Component {
        id: dashboardPage
        Dashboard {
            objectName: "dashboardPage"
            anchors.fill: parent
        }
    }

    Component {
        id: transferHistoryPage
        TransferHistory {
            anchors.fill: parent
        }
    }

    Component {
        id: transferFilesPage
        TransferFiles {
            anchors.fill: parent
        }
    }

    Component {
        id: breakWindowPage
        BreakWindow {
            anchors.fill: parent
            selectedSerials: window.selectedBreakSerials
            devices: window.breakDevices
            operations: window.transferDevices
        }
    }

    Component {
        id: installAllPage
        InstallAll {
            anchors.fill: parent
        }
    }

    Component {
        id: settingsPage
        AppSettings {
            anchors.fill: parent
            selectedSerial: window.selectedAdbSerials.length > 0
                            ? window.selectedAdbSerials[0] : ""
            selectedDeviceName: {
                for (var i = 0; i < window.adbDevices.length; ++i) {
                    if (window.adbDevices[i].serial === selectedSerial)
                        return String(window.adbDevices[i].name || window.adbDevices[i].model || selectedSerial)
                }
                return selectedSerial
            }
            logoutAction: function() { return window.logoutFromSettings() }
        }
    }

    Rectangle {
        id: transferPanel
        objectName: "transferPanel"

        visible: window.transferDevices.length > 0 && !window.transferPanelDismissed
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.rightMargin: window.transferPanelRightMargin
        anchors.bottomMargin: window.transferPanelBottomMargin
        width: window.clampTransferPanelWidth(window.transferPanelWidth)
        height: window.transferPanelCollapsed
               ? 56
               : window.clampTransferPanelHeight(window.transferPanelHeight)
        radius: 16
        color: "#111722"
        border.width: 1
        border.color: window.operationBusy ? "#00AFCF" : "#2A3445"
        z: 20

        Column {
            anchors.fill: parent
            anchors.margins: 10
            spacing: 5

            RowLayout {
                width: parent.width
                height: 32
                spacing: 6

                Text {
                    Layout.fillWidth: true
                    text: window.operationPaused
                          ? "النقل متوقف مؤقتًا"
                          : window.operationBusy
                            ? "العملية قيد التنفيذ"
                            : "نتيجة العملية"
                    color: "#00D9FF"
                    font.pixelSize: 16
                    font.bold: true
                    elide: Text.ElideRight
                }

                Row {
                    Layout.alignment: Qt.AlignRight | Qt.AlignVCenter
                    spacing: transferPanel.width < 390 ? 3 : 8

                    Button {
                        width: transferPanel.width < 390 ? 32 : 82
                        height: 34
                        visible: window.operationBusy && !window.operationPaused
                        text: transferPanel.width < 390 ? "Ⅱ" : "إيقاف مؤقت"
                        onClicked: appController.pauseTransfer()

                        background: Rectangle {
                            radius: 10
                            color: parent.pressed ? "#59451F"
                                   : parent.hovered ? "#3C321F"
                                   : "#282519"
                            border.width: 1
                            border.color: "#80662B"
                        }

                        contentItem: Text {
                            text: parent.text
                            color: "#FFE19A"
                            font.pixelSize: 11
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                    }

                    Button {
                        width: transferPanel.width < 390 ? 32 : 82
                        height: 34
                        visible: window.operationBusy && window.operationPaused
                        text: transferPanel.width < 390 ? "▶" : "استئناف"
                        onClicked: appController.resumeTransfer()

                        background: Rectangle {
                            radius: 10
                            color: parent.pressed ? "#1C6B4A"
                                   : parent.hovered ? "#184D3A"
                                   : "#153629"
                            border.width: 1
                            border.color: "#287A58"
                        }

                        contentItem: Text {
                            text: parent.text
                            color: "#9BF0C5"
                            font.pixelSize: 11
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                    }

                    Button {
                        width: transferPanel.width < 390 ? 34 : 104
                        height: 34
                        visible: window.operationBusy
                        text: transferPanel.width < 390 ? "×" : "إلغاء الكل"
                        onClicked: appController.cancelTransfer()

                        background: Rectangle {
                            radius: 10
                            color: parent.pressed ? "#7A2734"
                                   : parent.hovered ? "#542630"
                                   : "#2C1B24"
                            border.width: 1
                            border.color: "#944052"
                        }

                        contentItem: Text {
                            text: parent.text
                            color: "#FFC0C7"
                            font.pixelSize: 12
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                    }

                    Button {
                        width: transferPanel.width < 390 ? 38 : 68
                        height: 34
                        text: transferPanel.width < 390
                              ? "↕"
                              : window.transferPanelCollapsed ? "تكبير" : "تصغير"
                        onClicked: window.transferPanelCollapsed = !window.transferPanelCollapsed

                        background: Rectangle {
                            radius: 10
                            color: parent.pressed ? "#343C4B"
                                   : parent.hovered ? "#252E3D"
                                   : "#1A2230"
                            border.width: 1
                            border.color: "#3A4659"
                        }

                        contentItem: Text {
                            text: parent.text
                            color: "#C6CEDB"
                            font.pixelSize: 10
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                    }

                    Button {
                        width: transferPanel.width < 390 ? 28 : 34
                        height: 34
                        text: "✕"
                        onClicked: window.transferPanelDismissed = true

                        background: Rectangle {
                            radius: 10
                            color: parent.pressed ? "#343C4B"
                                   : parent.hovered ? "#252E3D"
                                   : "#1A2230"
                            border.width: 1
                            border.color: "#3A4659"
                        }

                        contentItem: Text {
                            text: parent.text
                            color: "#C6CEDB"
                            font.pixelSize: 15
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                }
            }

            Text {
                width: parent.width
                height: 22
                visible: !window.transferPanelCollapsed
                text: window.operationMessage
                color: "#B9C3D2"
                wrapMode: Text.Wrap
                maximumLineCount: 2
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }

            ListView {
                id: transferListView
                visible: !window.transferPanelCollapsed
                width: parent.width
                height: Math.max(0, parent.height - 70)
                clip: true
                spacing: 5
                model: transferDevicesModel
                boundsBehavior: Flickable.StopAtBounds

                ScrollBar.vertical: ScrollBar {
                    policy: ScrollBar.AsNeeded
                }

                delegate: Rectangle {
                    width: ListView.view.width
                    height: 98
                    radius: 10
                    color: "#181F2B"
                    border.width: 1
                    border.color: status === "فشل"
                                  ? "#A83232"
                                  : status === "مساحة غير كافية"
                                    ? "#A87624"
                                    : status === "اكتمل" || status === "تكملة"
                                      ? "#247A58"
                                      : "#29384A"

                    Column {
                        anchors.fill: parent
                        anchors.margins: 8
                        spacing: 3

                        RowLayout {
                            width: parent.width
                            height: 20
                            spacing: 6

                            Text {
                                Layout.fillWidth: true
                                text: deviceModel
                                color: "white"
                                font.pixelSize: 13
                                font.bold: true
                                elide: Text.ElideRight
                                verticalAlignment: Text.AlignVCenter
                            }

                            Button {
                                visible: completed && !awaitingFallback
                                Layout.preferredWidth: 23
                                Layout.preferredHeight: 21
                                text: "✕"
                                padding: 0
                                onClicked: appController.dismissDeviceOperation(serial)

                                background: Rectangle {
                                    radius: 6
                                    color: parent.hovered ? "#44252D" : "#242B38"
                                    border.width: 1
                                    border.color: "#6C3945"
                                }

                                contentItem: Text {
                                    text: parent.text
                                    color: "#FFC0C7"
                                    font.pixelSize: 12
                                    font.bold: true
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                }
                            }
                        }

                        RowLayout {
                            width: parent.width
                            height: 16
                            spacing: 6

                            Text {
                                Layout.fillWidth: true
                                text: game + "  •  " + serial
                                color: "#AAB6C8"
                                font.pixelSize: 10
                                elide: Text.ElideRight
                            }

                            Text {
                                text: status
                                color: status === "فشل" || status === "ملغي"
                                       ? "#FF8C8C"
                                       : status === "مساحة غير كافية"
                                         ? "#FFC56E"
                                         : status === "اكتمل" || status === "تكملة"
                                           ? "#42D995" : "#00D9FF"
                                font.pixelSize: 10
                                font.bold: true
                            }
                        }

                        RowLayout {
                            width: parent.width
                            height: 12
                            spacing: 6

                            Rectangle {
                                Layout.fillWidth: true
                                height: 6
                                radius: 3
                                color: "#252C3A"

                                Rectangle {
                                    width: parent.width
                                           * Math.max(0, Math.min(100, percent)) / 100
                                    height: parent.height
                                    radius: 3
                                    color: status === "فشل" ? "#D95B66"
                                           : status === "مساحة غير كافية" ? "#D89A38"
                                           : "#00B8D9"
                                }
                            }

                            Text {
                                text: percent >= 0 ? percent + "%" : "..."
                                color: "#DCE4F0"
                                font.pixelSize: 10
                            }
                        }

                        RowLayout {
                            width: parent.width
                            height: 22
                            spacing: 5

                            Text {
                                Layout.fillWidth: true
                                text: status === "فشل" && error !== ""
                                      ? error
                                      : operation + "  |  " + speed + "  |  ETA " + eta
                                color: "#AAB6C8"
                                font.pixelSize: 9
                                elide: Text.ElideRight
                                verticalAlignment: Text.AlignVCenter
                            }

                            Button {
                                visible: !completed && !awaitingFallback
                                Layout.preferredWidth: 62
                                Layout.preferredHeight: 22
                                text: "إلغاء"
                                padding: 0
                                onClicked: appController.cancelDevice(serial)

                                background: Rectangle {
                                    radius: 6
                                    color: parent.pressed ? "#702630" : "#281B22"
                                    border.width: 1
                                    border.color: "#8D3A49"
                                }

                                contentItem: Text {
                                    text: parent.text
                                    color: "#FFB6BF"
                                    font.pixelSize: 10
                                    font.bold: true
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                }
                            }

                            Button {
                                visible: status === "فشل" && kind === "copy"
                                         && error !== ""
                                Layout.preferredWidth: 88
                                Layout.preferredHeight: 22
                                text: "إرشادات"
                                padding: 0
                                onClicked: {
                                    window.deviceCopyHelpTitle =
                                        "إصلاح النسخ — " + deviceModel
                                    window.deviceCopyHelpText =
                                        appController.deviceCopyHelp(serial)
                                    deviceCopyHelpDialog.open()
                                }

                                background: Rectangle {
                                    radius: 6
                                    color: parent.hovered ? "#153846" : "#122B35"
                                    border.width: 1
                                    border.color: "#26768A"
                                }

                                contentItem: Text {
                                    text: parent.text
                                    color: "#9CEBFA"
                                    font.pixelSize: 10
                                    font.bold: true
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                }
                            }
                        }

                    }
                }
            }
        }
        // Drag the left/right edges to resize the panel width.
        MouseArea {
            id: transferPanelLeftResizeHandle
            objectName: "transferPanelLeftResizeHandle"
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            anchors.topMargin: 12
            anchors.bottomMargin: 12
            width: 9
            z: 100
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton
            preventStealing: true
            cursorShape: Qt.SizeHorCursor
            property real pressX: 0
            property real initialWidth: 250
            onPressed: {
                pressX = mapToItem(parent.parent, mouse.x, mouse.y).x
                initialWidth = window.transferPanelWidth
            }
            onPositionChanged: {
                if (!pressed)
                    return
                var pointer = mapToItem(parent.parent, mouse.x, mouse.y)
                window.transferPanelWidth = window.clampTransferPanelWidth(
                    initialWidth - (pointer.x - pressX)
                )
            }
        }

        MouseArea {
            id: transferPanelRightResizeHandle
            objectName: "transferPanelRightResizeHandle"
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            anchors.topMargin: 12
            anchors.bottomMargin: 12
            width: 9
            z: 100
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton
            preventStealing: true
            cursorShape: Qt.SizeHorCursor
            property real pressX: 0
            property real initialWidth: 250
            property real initialRightMargin: 16
            onPressed: {
                pressX = mapToItem(parent.parent, mouse.x, mouse.y).x
                initialWidth = window.transferPanelWidth
                initialRightMargin = window.transferPanelRightMargin
            }
            onPositionChanged: {
                if (!pressed)
                    return
                var pointer = mapToItem(parent.parent, mouse.x, mouse.y)
                var nextWidth = window.clampTransferPanelWidth(
                    initialWidth + (pointer.x - pressX)
                )
                window.transferPanelWidth = nextWidth
                window.transferPanelRightMargin = Math.max(
                    0, initialRightMargin - (nextWidth - initialWidth)
                )
            }
        }

        // Drag the top/bottom edges to resize height. Vertical resizing is disabled while collapsed.
        MouseArea {
            id: transferPanelTopResizeHandle
            objectName: "transferPanelTopResizeHandle"
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.leftMargin: 12
            anchors.rightMargin: 12
            height: 9
            z: 101
            visible: !window.transferPanelCollapsed
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton
            preventStealing: true
            cursorShape: Qt.SizeVerCursor
            property real pressY: 0
            property real initialHeight: 850
            onPressed: {
                pressY = mapToItem(parent.parent, mouse.x, mouse.y).y
                initialHeight = window.transferPanelHeight
            }
            onPositionChanged: {
                if (!pressed)
                    return
                var pointer = mapToItem(parent.parent, mouse.x, mouse.y)
                window.transferPanelHeight = window.clampTransferPanelHeight(
                    initialHeight - (pointer.y - pressY)
                )
            }
        }

        MouseArea {
            id: transferPanelBottomResizeHandle
            objectName: "transferPanelBottomResizeHandle"
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.leftMargin: 12
            anchors.rightMargin: 12
            height: 9
            z: 101
            visible: !window.transferPanelCollapsed
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton
            preventStealing: true
            cursorShape: Qt.SizeVerCursor
            property real pressY: 0
            property real initialHeight: 850
            property real initialBottomMargin: 16
            onPressed: {
                pressY = mapToItem(parent.parent, mouse.x, mouse.y).y
                initialHeight = window.transferPanelHeight
                initialBottomMargin = window.transferPanelBottomMargin
            }
            onPositionChanged: {
                if (!pressed)
                    return
                var pointer = mapToItem(parent.parent, mouse.x, mouse.y)
                var nextHeight = window.clampTransferPanelHeight(
                    initialHeight + (pointer.y - pressY)
                )
                window.transferPanelHeight = nextHeight
                window.transferPanelBottomMargin = Math.max(
                    0, initialBottomMargin - (nextHeight - initialHeight)
                )
            }
        }
    }

    Dialog {
        id: androidDataFallbackDialog
        modal: true
        focus: true
        closePolicy: Popup.NoAutoClose
        title: "تعذر النسخ إلى Android/data"
        width: Math.min(640, window.width - 40)
        height: Math.min(460, window.height - 40)
        x: Math.max(20, (window.width - width) / 2)
        y: Math.max(20, (window.height - height) / 2)

        background: Rectangle {
            color: "#111722"
            radius: 14
            border.width: 1
            border.color: "#C18A39"
        }

        contentItem: ScrollView {
            clip: true
            Column {
                width: androidDataFallbackDialog.width - 48
                spacing: 12

                Text {
                    width: parent.width
                    text: "رفض الهاتف " + window.androidDataFallbackSerial
                          + " الكتابة إلى Android/data أثناء نسخ "
                          + window.androidDataFallbackGame + "."
                    color: "#DCE4F0"
                    wrapMode: Text.Wrap
                    font.pixelSize: 14
                }

                Text {
                    width: parent.width
                    text: "هل تريد إعادة النسخ إلى مجلد مستقل في جذر الذاكرة الداخلية بدلًا من ذلك؟"
                    color: "#DCE4F0"
                    wrapMode: Text.Wrap
                    font.pixelSize: 13
                }

                Rectangle {
                    width: parent.width
                    height: 48
                    radius: 8
                    color: "#1A2533"
                    border.width: 1
                    border.color: "#5B6E86"

                    Text {
                        anchors.fill: parent
                        anchors.margins: 10
                        verticalAlignment: Text.AlignVCenter
                        text: window.androidDataFallbackDestination
                        color: "#9CEBFA"
                        font.pixelSize: 13
                        elide: Text.ElideMiddle
                    }
                }

                Text {
                    width: parent.width
                    text: window.androidDataFallbackReason
                    color: "#AAB6C8"
                    wrapMode: Text.Wrap
                    font.pixelSize: 11
                    textFormat: Text.PlainText
                }
            }
        }

        footer: RowLayout {
            width: androidDataFallbackDialog.width - 24
            spacing: 12

            Button {
                text: "نسخ إلى الجذر"
                Layout.alignment: Qt.AlignRight
                onClicked: window.finishAndroidDataFallback(true)
            }

            Button {
                text: "إلغاء"
                onClicked: window.finishAndroidDataFallback(false)
            }
        }
    }

    Dialog {
        id: deviceCopyHelpDialog
        modal: true
        focus: true
        title: window.deviceCopyHelpTitle
        width: Math.min(660, window.width - 40)
        height: Math.min(540, window.height - 40)
        x: Math.max(20, (window.width - width) / 2)
        y: Math.max(20, (window.height - height) / 2)
        standardButtons: Dialog.Ok

        background: Rectangle {
            color: "#111722"
            radius: 14
            border.width: 1
            border.color: "#26768A"
        }

        contentItem: ScrollView {
            clip: true

            Text {
                width: deviceCopyHelpDialog.width - 72
                text: window.deviceCopyHelpText
                color: "#DCE4F0"
                font.pixelSize: 13
                wrapMode: Text.Wrap
                padding: 10
                textFormat: Text.PlainText
            }
        }
    }

    Dialog {
        id: wirelessPairingDialog
        objectName: "wirelessPairingDialog"
        modal: true
        focus: true
        closePolicy: Popup.NoAutoClose
        title: "إضافة هاتف Android لاسلكيًا"
        width: Math.min(620, window.width - 40)
        height: Math.min(570, window.height - 40)
        x: Math.max(20, (window.width - width) / 2)
        y: Math.max(20, (window.height - height) / 2)
        standardButtons: Dialog.NoButton

        onRejected: {
            if (appController)
                appController.cancelWirelessPairing()
        }

        background: Rectangle {
            color: "#111722"
            radius: 14
            border.width: 1
            border.color: "#26768A"
        }

        contentItem: ColumnLayout {
            spacing: 12

            Text {
                Layout.fillWidth: true
                text: "على الهاتف افتح: خيارات المطوّر ← تصحيح الأخطاء اللاسلكي ← الاقتران باستخدام QR."
                color: "#DCE4F0"
                font.pixelSize: 13
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
            }

            Image {
                id: wirelessPairingQrImage
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: 310
                Layout.preferredHeight: 310
                source: window.wirelessPairingQrUrl
                visible: source.toString().length > 0
                cache: false
                asynchronous: false
                fillMode: Image.PreserveAspectFit
                smooth: false
                mipmap: false
            }

            Text {
                Layout.fillWidth: true
                text: window.wirelessPairingMessage
                color: window.wirelessPairingStatus === "connected"
                       ? "#42D995"
                       : window.wirelessPairingStatus === "error"
                         ? "#FF8A8A" : "#B9C3D2"
                font.pixelSize: 12
                font.bold: true
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignHCenter
                spacing: 10

                Button {
                    text: "إلغاء"
                    enabled: window.wirelessPairingStatus !== "connected"
                    onClicked: {
                        if (appController)
                            appController.cancelWirelessPairing()
                        wirelessPairingDialog.close()
                    }
                }

                Button {
                    text: "إغلاق"
                    onClicked: {
                        if (appController)
                            appController.cancelWirelessPairing()
                        wirelessPairingDialog.close()
                    }
                }
            }
        }
    }

    Dialog {
        id: legacyAdbWifiDialog
        objectName: "legacyAdbWifiDialog"
        modal: true
        focus: true
        title: "تفعيل اتصال Wi-Fi لـ Android 10 وما دونه"
        width: Math.min(440, window.width - 40)
        height: 230
        x: Math.max(20, (window.width - width) / 2)
        y: Math.max(20, (window.height - height) / 2)
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        standardButtons: Dialog.NoButton

        background: Rectangle {
            color: "#111722"
            radius: 14
            border.width: 1
            border.color: "#26768A"
        }

        contentItem: ColumnLayout {
            spacing: 12

            Text {
                Layout.fillWidth: true
                text: "يتم تنفيذ التهيئة للهاتف المحدد فقط، ولا يتغير اتصال أي هاتف آخر. أبقِ كابل USB موصولاً حتى يؤكد البرنامج نجاح الاتصال."
                color: "#DCE4F0"
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            Text {
                Layout.fillWidth: true
                text: window.legacyAdbWifiMessage
                color: window.legacyAdbWifiStatus === "connected"
                       ? "#42D995"
                       : window.legacyAdbWifiStatus === "error"
                         ? "#FF8A8A" : "#B9C3D2"
                font.pixelSize: 13
                font.bold: true
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignHCenter

                Button {
                    text: "إغلاق"
                    Layout.preferredWidth: 100
                    onClicked: legacyAdbWifiDialog.close()
                }
            }
        }
    }

    Dialog {
        id: iphoneTransferDialog
        objectName: "iphoneTransferDialog"
        modal: true
        focus: true
        title: "نقل الملفات إلى iPhone عبر Wi-Fi"
        width: Math.min(640, window.width - 36)
        height: Math.min(650, window.height - 36)
        x: Math.max(18, (window.width - width) / 2)
        y: Math.max(18, (window.height - height) / 2)
        standardButtons: Dialog.NoButton
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        background: Rectangle {
            color: "#111722"
            radius: 14
            border.width: 1
            border.color: "#26768A"
        }

        contentItem: ScrollView {
            clip: true
            ScrollBar.vertical.policy: ScrollBar.AsNeeded

            ColumnLayout {
                width: parent.width
                spacing: 10

                Text {
                    Layout.fillWidth: true
                    text: "يشترط أن يكون الكمبيوتر والآيفون على الشبكة المحلية نفسها. لا يستخدم هذا المسار ADB أو Shizuku."
                    color: "#DCE4F0"
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14

                    RadioButton {
                        text: "VLC — إرسال مباشر"
                        checked: window.iphoneTransferTarget === "vlc"
                        onToggled: if (checked) window.iphoneTransferTarget = "vlc"
                    }

                    RadioButton {
                        text: "nPlayer — WebDAV احتياطي"
                        checked: window.iphoneTransferTarget === "nplayer"
                        onToggled: if (checked) window.iphoneTransferTarget = "nplayer"
                    }
                }

                Text {
                    Layout.fillWidth: true
                    visible: window.iphoneTransferTarget === "vlc"
                    text: "في الآيفون افتح VLC ← Network ← Sharing via WiFi، ثم أدخل عنوان HTTP الذي يعرضه VLC أدناه. إذا فعّلت كلمة مرور Wi-Fi في VLC فأدخلها أيضًا."
                    color: "#AAB6C8"
                    font.pixelSize: 11
                    wrapMode: Text.Wrap
                }

                TextField {
                    id: iphoneVlcUrlField
                    objectName: "iphoneVlcUrlField"
                    Layout.fillWidth: true
                    visible: window.iphoneTransferTarget === "vlc"
                    text: window.iphoneReceiverUrl
                    placeholderText: "http://192.168.1.20:8080"
                    selectByMouse: true
                    onTextEdited: window.iphoneReceiverUrl = text
                }

                TextField {
                    id: iphoneVlcPasscodeField
                    objectName: "iphoneVlcPasscodeField"
                    Layout.fillWidth: true
                    visible: window.iphoneTransferTarget === "vlc"
                    text: window.iphoneVlcPasscode
                    placeholderText: "كلمة مرور VLC (اتركها فارغة إذا لم تُفعّلها)"
                    echoMode: TextInput.Password
                    onTextEdited: window.iphoneVlcPasscode = text
                }

                Text {
                    Layout.fillWidth: true
                    visible: window.iphoneTransferTarget === "nplayer"
                    text: "nPlayer يستخدم خادم WebDAV مؤقتًا من الكمبيوتر. بعد تشغيله افتح nPlayer ← Network ← + ← WebDAV، وأضف العنوان الذي سيظهر. افتح المجلد واضغط مطولًا على الملف أو المجلد ثم Download. لا يمكن للتطبيق نقل الملفات بصمت إلى مساحة nPlayer."
                    color: "#AAB6C8"
                    font.pixelSize: 11
                    wrapMode: Text.Wrap
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    Button {
                        Layout.fillWidth: true
                        text: "اختيار ملفات"
                        onClicked: appController.chooseIPhoneTransferFiles()
                    }

                    Button {
                        Layout.fillWidth: true
                        text: "اختيار مجلد"
                        onClicked: appController.chooseIPhoneTransferFolder()
                    }
                }

                Text {
                    objectName: "iphoneTransferSelectionSummary"
                    Layout.fillWidth: true
                    text: String(window.iphoneTransferState.selected_summary || "لم يتم اختيار ملفات")
                    color: "#C6D8E8"
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    Button {
                        objectName: "iphoneTransferStartVlcButton"
                        Layout.fillWidth: true
                        visible: window.iphoneTransferTarget === "vlc"
                        enabled: Number(window.iphoneTransferState.selected_count || 0) > 0
                                 && window.iphoneReceiverUrl.trim().length > 0
                                 && !["starting", "sending", "share_ready", "serving"].includes(
                                     String(window.iphoneTransferState.status || "")
                                 )
                        text: "إرسال إلى VLC"
                        onClicked: window.updateIPhoneTransferState(
                            appController.startIPhoneTransfer(
                                "vlc", window.iphoneReceiverUrl, window.iphoneVlcPasscode
                            )
                        )
                    }

                    Button {
                        objectName: "iphoneTransferStartNPlayerButton"
                        Layout.fillWidth: true
                        visible: window.iphoneTransferTarget === "nplayer"
                        enabled: Number(window.iphoneTransferState.selected_count || 0) > 0
                                 && !["starting", "sending", "share_ready", "serving"].includes(
                                     String(window.iphoneTransferState.status || "")
                                 )
                        text: "تشغيل WebDAV لـ nPlayer"
                        onClicked: window.updateIPhoneTransferState(
                            appController.startIPhoneTransfer("nplayer", "", "")
                        )
                    }

                    Button {
                        objectName: "iphoneTransferStopButton"
                        visible: ["starting", "sending", "share_ready", "serving"].includes(
                            String(window.iphoneTransferState.status || "")
                        )
                        text: "إيقاف"
                        onClicked: appController.stopIPhoneTransfer()
                    }
                }

                TextField {
                    objectName: "iphoneNPlayerWebDavUrl"
                    Layout.fillWidth: true
                    visible: window.iphoneTransferTarget === "nplayer"
                             && String(window.iphoneTransferState.url || "").length > 0
                    readOnly: true
                    text: String(window.iphoneTransferState.url || "")
                    selectByMouse: true
                }

                Button {
                    Layout.fillWidth: true
                    visible: window.iphoneTransferTarget === "nplayer"
                             && String(window.iphoneTransferState.url || "").length > 0
                    text: "نسخ عنوان WebDAV"
                    onClicked: appController.copyIPhoneTransferUrl()
                }

                ProgressBar {
                    Layout.fillWidth: true
                    visible: ["sending", "serving"].includes(
                        String(window.iphoneTransferState.status || "")
                    )
                    indeterminate: Number(window.iphoneTransferState.percent) < 0
                    value: Math.max(0, Math.min(100, Number(window.iphoneTransferState.percent || 0))) / 100
                }

                Text {
                    Layout.fillWidth: true
                    text: String(window.iphoneTransferState.message || "")
                         + (Number(window.iphoneTransferState.sent_bytes || 0) > 0
                            ? "  •  " + Number(window.iphoneTransferState.sent_bytes).toLocaleString()
                              + " بايت مُرسلة" : "")
                    color: window.iphoneTransferState.status === "completed"
                           ? "#42D995"
                           : window.iphoneTransferState.status === "error"
                             ? "#FF8A8A" : "#B9C3D2"
                    font.pixelSize: 12
                    font.bold: true
                    wrapMode: Text.Wrap
                }

                Button {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: 110
                    text: "إغلاق"
                    onClicked: iphoneTransferDialog.close()
                }
            }
        }
    }

    Popup {
        id: adbDevicePopup
        objectName: "adbDevicePopup"
        x: Math.max(16, (window.width - width) / 2)
        y: Math.max(16, (window.height - height) / 2)
        width: Math.min(560, window.width - 32)
        height: Math.min(600, window.height - 32)
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        background: Rectangle {
            color: "#101722"
            radius: 18
            border.width: 1
            border.color: "#29465B"
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: "الأجهزة المتصلة"
                        color: "#F1F6FC"
                        font.pixelSize: 17
                        font.bold: true
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "حدد الهاتف أو بطاقة USB التي تريد استخدامها"
                        color: "#8493A8"
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }
                }

            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Button {
                    id: wirelessPairingButton
                    objectName: "wirelessPairingButton"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.preferredHeight: 46
                    text: "إضافة عبر QR"
                    padding: 7
                    contentItem: Text {
                        text: "▦  " + wirelessPairingButton.text
                        color: wirelessPairingButton.enabled ? "#EAFBFF" : "#788695"
                        font.pixelSize: 12
                        font.bold: true
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                        wrapMode: Text.NoWrap
                    }
                    background: Rectangle {
                        radius: 13
                        gradient: Gradient {
                            GradientStop { position: 0.0; color: wirelessPairingButton.down ? "#0C4658" : wirelessPairingButton.hovered ? "#1C5365" : "#163B4B" }
                            GradientStop { position: 1.0; color: wirelessPairingButton.down ? "#092D3A" : "#102A37" }
                        }
                        border.width: 1
                        border.color: wirelessPairingButton.hovered ? "#39DDF5" : "#00BBD8"
                    }
                    onClicked: {
                        if (!appController)
                            return
                        window.updateWirelessPairingState(appController.startWirelessPairing())
                        wirelessPairingDialog.open()
                    }
                }
                Button {
                    id: legacyAdbWifiButton
                    objectName: "legacyAdbWifiButton"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.preferredHeight: 46
                    text: "Android 10 وتحت"
                    enabled: window.selectedAdbSerials.some(function(serial) {
                        return window.adbDevices.some(function(device) {
                            return device.serial === serial && device.type !== "usb_storage"
                                   && !Boolean(device.busy)
                        })
                    })
                    ToolTip.visible: hovered
                    ToolTip.text: "يعمل عند الضغط فقط للهاتف المحدد، لأجهزة Android 10 وما دونه."
                    padding: 7
                    contentItem: Text {
                        text: "⌁  " + legacyAdbWifiButton.text
                        color: legacyAdbWifiButton.enabled ? "#EAF0FF" : "#788695"
                        font.pixelSize: 11
                        font.bold: true
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                        wrapMode: Text.NoWrap
                    }
                    background: Rectangle {
                        radius: 13
                        gradient: Gradient {
                            GradientStop { position: 0.0; color: !legacyAdbWifiButton.enabled ? "#202733" : legacyAdbWifiButton.down ? "#31557B" : legacyAdbWifiButton.hovered ? "#2C5076" : "#203D5C" }
                            GradientStop { position: 1.0; color: !legacyAdbWifiButton.enabled ? "#171E29" : "#142A43" }
                        }
                        border.width: 1
                        border.color: legacyAdbWifiButton.enabled ? (legacyAdbWifiButton.hovered ? "#8BB9F0" : "#547EB3") : "#354052"
                    }
                    onClicked: {
                        if (!appController)
                            return
                        window.updateLegacyAdbWifiState(
                            appController.startLegacyAdbWifiForSelectedDevice()
                        )
                        legacyAdbWifiDialog.open()
                    }
                }
            }

            Button {
                id: iphoneTransferOpenButton
                objectName: "iphoneTransferOpenButton"
                Layout.fillWidth: true
                Layout.preferredHeight: 42
                text: "نقل إلى iPhone عبر Wi-Fi  •  VLC / nPlayer"
                onClicked: {
                    if (appController && appController.getIPhoneTransferState)
                        window.updateIPhoneTransferState(appController.getIPhoneTransferState())
                    iphoneTransferDialog.open()
                }
                contentItem: Text {
                    text: iphoneTransferOpenButton.text
                    color: "#EAFBFF"
                    font.pixelSize: 12
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    radius: 11
                    color: iphoneTransferOpenButton.down ? "#0D4857"
                           : iphoneTransferOpenButton.hovered ? "#174454" : "#123543"
                    border.width: 1
                    border.color: "#00BBD8"
                }
            }

            ListView {
                id: adbDeviceList
                objectName: "adbDeviceList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 180
                clip: true
                spacing: 7
                model: window.adbDevices
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {
                    policy: ScrollBar.AsNeeded
                    width: 8
                }
                delegate: Item {
                    id: deviceSelectionRow
                    width: adbDeviceList.width
                    height: 64

                    CheckBox {
                        id: deviceSelectionCheckBox
                        x: 0
                        y: 0
                        width: parent.width - (modelData.type === "usb_storage" ? 0 : 214)
                        height: parent.height
                        leftPadding: 38
                        rightPadding: 10
                        topPadding: 5
                        bottomPadding: 5
                        spacing: 7
                        clip: true
                        text: String(modelData.name || modelData.model || "Android")
                        checked: window.selectedAdbSerials.indexOf(modelData.serial) !== -1
                        // A busy phone can be unchecked, but cannot be newly selected.
                        enabled: !Boolean(modelData.busy) || checked
                        ToolTip.visible: hovered
                        ToolTip.text: deviceSelectionCheckBox.text
                        indicator: Rectangle {
                            implicitWidth: 21
                            implicitHeight: 21
                            x: 8
                            y: (deviceSelectionCheckBox.height - height) / 2
                            radius: 6
                            color: deviceSelectionCheckBox.checked ? "#00CBE8" : "#0B121C"
                            border.width: 1
                            border.color: deviceSelectionCheckBox.checked ? "#00CBE8" : "#61758D"
                            Text {
                                anchors.centerIn: parent
                                visible: deviceSelectionCheckBox.checked
                                text: "✓"
                                color: "#06131B"
                                font.pixelSize: 14
                                font.bold: true
                            }
                        }
                        contentItem: Column {
                            anchors.fill: parent
                            anchors.rightMargin: 8
                            spacing: 2
                            Text {
                                width: parent.width
                                height: 22
                                text: deviceSelectionCheckBox.text
                                color: deviceSelectionCheckBox.checked ? "#FFFFFF" : "#DCE6F2"
                                font.pixelSize: 13
                                font.bold: deviceSelectionCheckBox.checked
                                maximumLineCount: 1
                                clip: true
                                verticalAlignment: Text.AlignVCenter
                                elide: Text.ElideRight
                                wrapMode: Text.NoWrap
                            }
                            Text {
                                width: parent.width
                                height: 16
                                visible: modelData.type === "usb_storage" || Boolean(modelData.busy)
                                text: modelData.type === "usb_storage"
                                      ? String(modelData.units || 1) + " وحدة  •  قيمة "
                                        + String(modelData.billingValue || 0) + "  •  متاح "
                                        + String(modelData.freeText || "--")
                                      : "قيد النسخ الآن"
                                color: modelData.type === "usb_storage" ? "#8EA6BC" : "#FFC56E"
                                font.pixelSize: 9
                                verticalAlignment: Text.AlignVCenter
                                elide: Text.ElideRight
                                wrapMode: Text.NoWrap
                            }
                        }
                        background: Rectangle {
                            radius: 11
                            color: deviceSelectionCheckBox.checked ? "#153545"
                                   : deviceSelectionCheckBox.hovered ? "#1A2938" : "#121C29"
                            border.width: 1
                            border.color: deviceSelectionCheckBox.checked ? "#00BBD8" : "#293B50"
                        }
                        onClicked: {
                            var selected = window.selectedAdbSerials.slice()
                            var index = selected.indexOf(modelData.serial)
                            if (checked && index === -1)
                                selected.push(modelData.serial)
                            else if (!checked && index !== -1)
                                selected.splice(index, 1)
                            window.selectedAdbSerials = selected
                            appController.setADBDeviceSelection(selected)
                            window.updateAdbDeviceStatus()
                        }
                    }

                    Button {
                        id: renameDeviceButton
                        objectName: "renameDeviceButton"
                        anchors.right: syncDeviceButton.left
                        anchors.rightMargin: 5
                        anchors.verticalCenter: parent.verticalCenter
                        width: 28
                        height: 28
                        visible: modelData.type !== "usb_storage"
                        padding: 0
                        ToolTip.visible: hovered
                        ToolTip.text: "تغيير الاسم داخل التطبيق فقط"
                        onClicked: {
                            window.renameDeviceSerial = String(modelData.serial || "")
                            window.renameDeviceDisplayName = String(modelData.name || modelData.model || "")
                            renameDeviceDialog.open()
                            Qt.callLater(function() {
                                renameDeviceNameField.text = window.renameDeviceDisplayName
                                renameDeviceNameField.selectAll()
                                renameDeviceNameField.forceActiveFocus()
                            })
                        }
                        contentItem: Text {
                            text: "✎"
                            color: renameDeviceButton.hovered ? "#9CEBFA" : "#B7D4E6"
                            font.family: "Segoe UI Symbol"
                            font.pixelSize: 16
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 8
                            color: renameDeviceButton.pressed ? "#174357"
                                   : renameDeviceButton.hovered ? "#1B3448" : "#142536"
                            border.width: 1
                            border.color: renameDeviceButton.hovered ? "#2E8EAC" : "#36546D"
                        }
                    }


                    Button {
                        id: pubgFlashDeviceButton
                        objectName: "pubgFlashDeviceButton"
                        anchors.right: renameDeviceButton.left
                        anchors.rightMargin: 5
                        anchors.verticalCenter: parent.verticalCenter
                        width: 48
                        height: 28
                        visible: modelData.type !== "usb_storage"
                        enabled: visible && deviceSelectionCheckBox.checked
                                 && !Boolean(modelData.busy)
                                 && Boolean(appController && appController.isWirelessAdbSerial(
                                     String(modelData.serial || "")
                                 ))
                        padding: 0
                        checkable: true
                        checked: Boolean(appController && appController.pubgFlashSourceSerial === String(modelData.serial || ""))
                        ToolTip.visible: hovered
                        ToolTip.text: checked
                                      ? "تم تحديد FLASH مصدرًا. اضغط «نسخ» في بطاقة PUBG لبدء النقل."
                                      : enabled
                                        ? "حدد FLASH كمصدر فقط. لن يبدأ النقل حتى تضغط «نسخ» في بطاقة PUBG."
                                        : "حدد الهاتف واتصل به عبر تصحيح ADB اللاسلكي أولًا، ثم وصّل فلاشة OTG."
                        onClicked: appController.setPubgFlashSourceForDevice(
                            String(modelData.serial || ""), checked
                        )
                        contentItem: Text {
                            text: "FLASH"
                            color: pubgFlashDeviceButton.checked
                                   ? "#FFFFFF"
                                   : pubgFlashDeviceButton.enabled
                                     ? (pubgFlashDeviceButton.hovered ? "#FFFFFF" : "#A7F4FF")
                                     : "#788695"
                            font.pixelSize: 10
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 8
                            color: pubgFlashDeviceButton.checked
                                   ? (pubgFlashDeviceButton.pressed ? "#166534" : "#15803D")
                                   : pubgFlashDeviceButton.pressed ? "#0C6675"
                                     : pubgFlashDeviceButton.enabled
                                       ? (pubgFlashDeviceButton.hovered ? "#17566B" : "#123D4D")
                                       : "#171F2A"
                            border.width: 1
                            border.color: pubgFlashDeviceButton.checked ? "#22C55E"
                                           : pubgFlashDeviceButton.enabled ? "#16BDD4" : "#303B49"
                        }
                    }

                    Button {
                        id: syncDeviceButton
                        objectName: "syncDeviceButton"
                        anchors.right: protectedPathDeviceButton.left
                        anchors.rightMargin: 5
                        anchors.verticalCenter: parent.verticalCenter
                        width: 27
                        height: 28
                        visible: modelData.type !== "usb_storage"
                        enabled: visible && !Boolean(modelData.busy)
                        checkable: true
                        checked: Boolean(modelData.syncEnabled)
                        padding: 0
                        ToolTip.visible: hovered
                        ToolTip.text: checked
                                      ? "Sync مفعّل: يتخطى الملفات غير الأحدث على الهاتف."
                                      : "Sync متوقف: نسخ سريع ويستبدل الملفات الموجودة."
                        contentItem: Text {
                            text: "↻"
                            color: syncDeviceButton.checked ? "#A6F4D0"
                                  : syncDeviceButton.enabled ? "#B7D4E6" : "#788695"
                            font.pixelSize: 18
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 8
                            color: syncDeviceButton.checked ? "#174B3E"
                                  : syncDeviceButton.enabled
                                    ? (syncDeviceButton.hovered ? "#1B3448" : "#142536")
                                    : "#171F2A"
                            border.width: 1
                            border.color: syncDeviceButton.checked ? "#42D995"
                                          : syncDeviceButton.enabled ? "#36546D" : "#303B49"
                        }
                        onClicked: {
                            if (!appController.setDeviceSyncEnabled(
                                    modelData.serial, checked)) {
                                checked = Boolean(modelData.syncEnabled)
                            }
                        }
                    }

                    Button {
                        id: protectedPathDeviceButton
                        objectName: "protectedPathDeviceButton"
                        anchors.right: continueDeviceButton.left
                        anchors.rightMargin: 5
                        anchors.verticalCenter: parent.verticalCenter
                        width: 27
                        height: 28
                        visible: modelData.type !== "usb_storage"
                        enabled: visible && !Boolean(modelData.busy)
                        checkable: true
                        checked: Boolean(modelData.protectedPathEnabled)
                        padding: 0
                        ToolTip.visible: hovered
                        ToolTip.text: checked
                                      ? "طلب المسار المحمي مفعّل لهذا الهاتف. لا تعمل إلا الألعاب التي لديها محرك محمي معتمد."
                                      : "عند تفعيله يطلب تعديل التطبيق للمسار المحمي؛ يعتمد توفره على اللعبة."
                        contentItem: Text {
                            text: "▣"
                            color: protectedPathDeviceButton.checked ? "#9BD7FF"
                                  : protectedPathDeviceButton.enabled ? "#B7D4E6" : "#788695"
                            font.pixelSize: 15
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 8
                            color: protectedPathDeviceButton.checked ? "#173E58"
                                  : protectedPathDeviceButton.enabled
                                    ? (protectedPathDeviceButton.hovered ? "#1B3448" : "#142536")
                                    : "#171F2A"
                            border.width: 1
                            border.color: protectedPathDeviceButton.checked ? "#5BB8F4"
                                          : protectedPathDeviceButton.enabled ? "#36546D" : "#303B49"
                        }
                        onClicked: {
                            if (!appController.setDeviceProtectedPathEnabled(
                                    modelData.serial, checked)) {
                                checked = Boolean(modelData.protectedPathEnabled)
                            }
                        }
                    }

                    Button {
                        id: continueDeviceButton
                        objectName: "continueDeviceButton"
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        width: 56
                        height: 34
                        checkable: true
                        checked: Boolean(modelData.continueEnabled)
                        visible: modelData.type !== "usb_storage"
                        enabled: visible && !Boolean(modelData.busy)
                        text: "تكملة"
                        padding: 3
                        ToolTip.visible: hovered
                        ToolTip.text: checked
                                      ? "سيُسجل الهاتف في تكملة عند نجاح النسخ."
                                      : "فعّل الخيار لإضافة الهاتف إلى سجل تكملة بعد اكتمال النسخ."
                        contentItem: Text {
                            text: continueDeviceButton.checked ? "✓" : "تكملة"
                            color: continueDeviceButton.checked ? "#E8FFF4"
                                  : continueDeviceButton.enabled ? "#B7D4E6" : "#788695"
                            font.pixelSize: 11
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                        }
                        background: Rectangle {
                            radius: 9
                            color: continueDeviceButton.checked ? "#15513F"
                                   : continueDeviceButton.enabled
                                     ? (continueDeviceButton.hovered ? "#1C3446" : "#172635")
                                     : "#171F2A"
                            border.width: 1
                            border.color: continueDeviceButton.checked ? "#42D995"
                                          : continueDeviceButton.enabled ? "#3D637B" : "#303B49"
                        }
                        onClicked: {
                            if (!appController.setDeviceContinueEnabled(
                                    modelData.serial, checked)) {
                                checked = Boolean(modelData.continueEnabled)
                            }
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Button {
                    Layout.preferredWidth: 104
                    Layout.preferredHeight: 36
                    text: "تحديد الكل"
                    contentItem: Text {
                        text: "تحديد الكل"
                        color: "#DBE8F5"
                        font.pixelSize: 11
                        font.bold: true
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 9
                        color: parent.hovered ? "#263A50" : "#1A2A3C"
                        border.width: 1
                        border.color: "#3A5877"
                    }
                    onClicked: {
                        var selected = []
                        var previous = window.selectedAdbSerials.slice()
                        for (var i = 0; i < window.adbDevices.length; i++) {
                            var serial = window.adbDevices[i].serial
                            if (!Boolean(window.adbDevices[i].busy)
                                    || previous.indexOf(serial) !== -1)
                                selected.push(serial)
                        }
                        window.selectedAdbSerials = selected
                        appController.setADBDeviceSelection(selected)
                        window.updateAdbDeviceStatus()
                    }
                }
                Button {
                    Layout.preferredWidth: 92
                    Layout.preferredHeight: 36
                    text: "مسح الكل"
                    contentItem: Text {
                        text: "مسح الكل"
                        color: "#DBE8F5"
                        font.pixelSize: 11
                        font.bold: true
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 9
                        color: parent.hovered ? "#352B35" : "#241E2A"
                        border.width: 1
                        border.color: "#624350"
                    }
                    onClicked: {
                        // Active transfers retain their own target snapshots;
                        // clearing this list only prepares the next transfer.
                        window.selectedAdbSerials = []
                        appController.setADBDeviceSelection([])
                        window.updateAdbDeviceStatus()
                    }
                }
                Text {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: window.deviceUnitsForSerials(window.selectedAdbSerials)
                          + " وحدة محسوبة  •  " + window.selectedAdbSerials.length + " محدد"
                    color: "#AABBD0"
                    font.pixelSize: 10
                    verticalAlignment: Text.AlignVCenter
                    horizontalAlignment: Text.AlignRight
                    elide: Text.ElideLeft
                    wrapMode: Text.NoWrap
                    clip: true
                }
            }
        }
    }


    Popup {
        id: breakDevicePopup
        objectName: "breakDevicePopup"
        x: Math.max(16, (window.width - width) / 2)
        y: Math.max(16, (window.height - height) / 2)
        width: Math.min(520, window.width - 32)
        height: Math.min(540, window.height - 32)
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        background: Rectangle {
            color: "#101722"
            radius: 18
            border.width: 1
            border.color: "#285642"
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 10

            Text {
                Layout.fillWidth: true
                text: "أجهزة الاستراحة المتصلة"
                color: "#F1F6FC"
                font.pixelSize: 17
                font.bold: true
            }
            Text {
                Layout.fillWidth: true
                text: "تظهر هنا الهواتف التي فتحت تطبيق CN PlayHub WiFi Receiver فقط، مع الفلاشات. أجهزة ADB تبقى في قائمتها المستقلة."
                color: "#8493A8"
                font.pixelSize: 10
                wrapMode: Text.WordWrap
            }

            ListView {
                id: breakDeviceList
                objectName: "breakDeviceList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 160
                clip: true
                spacing: 7
                model: window.breakDevices
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {
                    policy: ScrollBar.AsNeeded
                    width: 8
                }
                delegate: Item {
                    width: breakDeviceList.width
                    height: 64
                    CheckBox {
                        id: breakDeviceCheck
                        anchors.fill: parent
                        leftPadding: 38
                        rightPadding: 12
                        topPadding: 5
                        bottomPadding: 5
                        spacing: 7
                        clip: true
                        text: String(modelData.name || modelData.model || modelData.serial || "جهاز")
                        checked: window.selectedBreakSerials.indexOf(String(modelData.serial || "")) !== -1
                        enabled: !Boolean(modelData.busy) || checked
                        indicator: Rectangle {
                            implicitWidth: 21
                            implicitHeight: 21
                            x: 8
                            y: (breakDeviceCheck.height - height) / 2
                            radius: 6
                            color: breakDeviceCheck.checked ? "#42D995" : "#0B121C"
                            border.width: 1
                            border.color: breakDeviceCheck.checked ? "#42D995" : "#61758D"
                            Text {
                                anchors.centerIn: parent
                                visible: breakDeviceCheck.checked
                                text: "✓"
                                color: "#06131B"
                                font.pixelSize: 14
                                font.bold: true
                            }
                        }
                        contentItem: Column {
                            anchors.fill: parent
                            anchors.rightMargin: 8
                            spacing: 2
                            Text {
                                width: parent.width
                                height: 22
                                text: breakDeviceCheck.text
                                color: breakDeviceCheck.checked ? "#FFFFFF" : "#DCE6F2"
                                font.pixelSize: 13
                                font.bold: breakDeviceCheck.checked
                                elide: Text.ElideRight
                                verticalAlignment: Text.AlignVCenter
                            }
                            Text {
                                width: parent.width
                                height: 16
                                text: modelData.type === "wifi_receiver"
                                      ? String(modelData.ip || "") + ":" + String(modelData.port || "")
                                        + " • Android " + String(modelData.android_sdk || "?")
                                        + " • Receiver " + String(modelData.version || "?")
                                      : "USB • " + String(modelData.drive || modelData.root || "")
                                color: modelData.type === "wifi_receiver" ? "#70D8A6" : "#8EA6BC"
                                font.pixelSize: 9
                                elide: Text.ElideRight
                                verticalAlignment: Text.AlignVCenter
                            }
                        }
                        background: Rectangle {
                            radius: 11
                            color: breakDeviceCheck.checked ? "#15372F"
                                   : breakDeviceCheck.hovered ? "#1A2938" : "#121C29"
                            border.width: 1
                            border.color: breakDeviceCheck.checked ? "#42D995" : "#293B50"
                        }
                        onClicked: {
                            var selected = window.selectedBreakSerials.slice()
                            var serial = String(modelData.serial || "")
                            var index = selected.indexOf(serial)
                            if (checked && index === -1)
                                selected.push(serial)
                            else if (!checked && index !== -1)
                                selected.splice(index, 1)
                            if (appController)
                                appController.setBreakTargetSelection(selected)
                            window.selectedBreakSerials = appController
                                    ? appController.getBreakTargetSelection() : selected
                            window.updateBreakDeviceStatus()
                        }
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                visible: window.breakDevices.length === 0
                text: "لا توجد هواتف تشغّل تطبيق الاستقبال حاليًا. افتح CN PlayHub WiFi Receiver على الهاتف."
                color: "#D7B06E"
                font.pixelSize: 11
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Button {
                    Layout.preferredWidth: 86
                    text: "تحديث"
                    onClicked: {
                        if (appController && appController.refreshBreakDevices)
                            window.breakDevices = appController.refreshBreakDevices()
                        window.updateBreakDeviceStatus()
                    }
                }
                Button {
                    Layout.preferredWidth: 86
                    text: "تحديد الكل"
                    onClicked: {
                        var selected = []
                        for (var i = 0; i < window.breakDevices.length; ++i) {
                            var row = window.breakDevices[i]
                            if (!Boolean(row.busy))
                                selected.push(String(row.serial || ""))
                        }
                        if (appController)
                            appController.setBreakTargetSelection(selected)
                        window.selectedBreakSerials = appController
                                ? appController.getBreakTargetSelection() : selected
                        window.updateBreakDeviceStatus()
                    }
                }
                Button {
                    Layout.preferredWidth: 82
                    text: "مسح الكل"
                    onClicked: {
                        if (appController)
                            appController.setBreakTargetSelection([])
                        window.selectedBreakSerials = []
                        window.updateBreakDeviceStatus()
                    }
                }
                Item { Layout.fillWidth: true }
                Button {
                    Layout.preferredWidth: 76
                    text: "إغلاق"
                    onClicked: breakDevicePopup.close()
                }
            }
        }
    }

    Dialog {
        id: renameDeviceDialog
        objectName: "renameDeviceDialog"
        modal: true
        width: Math.min(380, window.width - 36)
        height: 210
        anchors.centerIn: parent
        standardButtons: Dialog.NoButton
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background: Rectangle {
            radius: 15
            color: "#101722"
            border.width: 1
            border.color: "#31566E"
        }
        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 10
            Text {
                Layout.fillWidth: true
                text: "اسم الهاتف داخل التطبيق"
                color: "#F2F7FC"
                font.pixelSize: 16
                font.bold: true
            }
            Text {
                Layout.fillWidth: true
                text: "هذا الاسم محلي في KafiaNet فقط؛ لن يتغير الاسم الأصلي داخل Android."
                color: "#9EB0C2"
                font.pixelSize: 10
                wrapMode: Text.WordWrap
            }
            TextField {
                id: renameDeviceNameField
                objectName: "renameDeviceNameField"
                Layout.fillWidth: true
                maximumLength: 32
                placeholderText: "اسم العرض"
                onAccepted: {
                    if (appController && appController.renameADBDevice(
                            window.renameDeviceSerial, text))
                        renameDeviceDialog.close()
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Button {
                    Layout.fillWidth: true
                    text: "حفظ الاسم"
                    onClicked: {
                        if (appController && appController.renameADBDevice(
                                window.renameDeviceSerial, renameDeviceNameField.text))
                            renameDeviceDialog.close()
                    }
                }
                Button {
                    Layout.fillWidth: true
                    text: "إلغاء"
                    onClicked: renameDeviceDialog.close()
                }
            }
        }
    }

    Dialog {
        id: windowUnlockDialog
        objectName: "windowUnlockDialog"
        modal: true
        focus: true
        closePolicy: Popup.NoAutoClose
        onClosed: {
            if (window.pendingFullscreenUnlock) {
                window.pendingFullscreenUnlock = false
                var closeAfterUnlock = window.pendingFullscreenClose
                window.pendingFullscreenClose = false
                Qt.callLater(function() {
                    window.leaveFullscreenLock(closeAfterUnlock)
                })
            }
        }
        width: 390
        height: 245
        x: Math.max(16, (window.width - width) / 2)
        y: Math.max(16, (window.height - height) / 2)
        standardButtons: Dialog.NoButton

        background: Rectangle {
            radius: 14
            color: "#111722"
            border.width: 1
            border.color: "#26768A"
        }

        contentItem: ColumnLayout {
            spacing: 12

            Text {
                Layout.fillWidth: true
                text: window.pendingFullscreenClose
                      ? "أدخل كلمة المرور لإغلاق التطبيق أثناء ملء الشاشة"
                      : "الخروج من الشاشة الكاملة محمي بكلمة مرور"
                color: "#FFFFFF"
                font.pixelSize: 15
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
            }

            Text {
                Layout.fillWidth: true
                text: window.pendingFullscreenClose
                      ? "سيتم إغلاق التطبيق بعد التحقق من كلمة المرور."
                      : "أدخل كلمة المرور للخروج من الشاشة الكاملة."
                color: "#AAB6C8"
                font.pixelSize: 11
                horizontalAlignment: Text.AlignHCenter
            }

            TextField {
                id: windowUnlockPassword
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: "كلمة المرور"
                horizontalAlignment: TextInput.AlignHCenter
                onAccepted: window.handleWindowUnlock()
            }

            Text {
                id: windowUnlockError
                Layout.fillWidth: true
                visible: false
                text: "كلمة المرور غير صحيحة."
                color: "#FF7777"
                font.pixelSize: 11
                horizontalAlignment: Text.AlignHCenter
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Button {
                    Layout.fillWidth: true
                    text: window.pendingFullscreenClose ? "إلغاء الإغلاق" : "إلغاء"
                    onClicked: {
                        window.pendingFullscreenUnlock = false
                        window.pendingFullscreenClose = false
                        windowUnlockDialog.close()
                    }
                }

                Button {
                    id: windowUnlockConfirmButton
                    Layout.fillWidth: true
                    text: "تأكيد"
                    onClicked: window.handleWindowUnlock()
                }
            }
        }
    }

    Dialog {
        id: startupPasswordDialog
        modal: true
        closePolicy: Popup.NoAutoClose
        visible: window.loginRequired
        width: Math.min(400, window.width - 36)
        height: Math.min(286, window.height - 32)
        anchors.centerIn: parent
        standardButtons: Dialog.NoButton

        function submitStartupPassword() {
            if (appController
                    && appController.verifyWindowPassword(startupPasswordField.text)) {
                startupPasswordError.visible = false
                appController.rememberWindowLogin()
                window.loginRequired = false
                window.appUnlocked = true
                startupPasswordDialog.close()
                return true
            }
            startupPasswordError.visible = true
            startupPasswordField.selectAll()
            startupPasswordField.forceActiveFocus()
            return false
        }

        onOpened: Qt.callLater(function() {
            startupPasswordField.forceActiveFocus()
        })

        background: Rectangle {
            radius: 18
            color: "#101722"
            border.width: 1
            border.color: "#2C5870"
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 20
            spacing: 12
            Rectangle {
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: 42
                Layout.preferredHeight: 42
                radius: 13
                color: "#123244"
                border.width: 1
                border.color: "#147F9B"
                Text {
                    anchors.centerIn: parent
                    text: "🔒"
                    font.pixelSize: 19
                }
            }
            Text {
                Layout.fillWidth: true
                text: "مرحباً بك في CN PlayHub"
                color: "#F4F8FC"
                font.pixelSize: 18
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
            }
            TextField {
                id: startupPasswordField
                objectName: "startupPasswordField"
                Layout.fillWidth: true
                Layout.preferredHeight: 46
                echoMode: TextInput.Password
                placeholderText: "أدخل كلمة المرور"
                horizontalAlignment: TextInput.AlignHCenter
                color: "#ECF5FC"
                font.pixelSize: 14
                selectByMouse: true
                background: Rectangle {
                    radius: 11
                    color: "#0B121C"
                    border.width: 1
                    border.color: startupPasswordField.activeFocus ? "#00C8E7" : "#34485F"
                }
                onAccepted: startupPasswordDialog.submitStartupPassword()
            }
            Text {
                id: startupPasswordError
                Layout.fillWidth: true
                text: "كلمة المرور غير صحيحة"
                color: "#FF7777"
                visible: false
                horizontalAlignment: Text.AlignHCenter
                font.pixelSize: 11
            }
            Button {
                id: startupPasswordLoginButton
                objectName: "startupPasswordLoginButton"
                Layout.fillWidth: true
                Layout.preferredHeight: 48
                text: "دخول"
                onClicked: startupPasswordDialog.submitStartupPassword()
                contentItem: Text {
                    text: "دخول"
                    color: "#04131B"
                    font.pixelSize: 15
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    radius: 14
                    gradient: Gradient {
                        GradientStop { position: 0.0; color: startupPasswordLoginButton.down ? "#13AFCB" : startupPasswordLoginButton.hovered ? "#67E6F7" : "#35D6ED" }
                        GradientStop { position: 1.0; color: startupPasswordLoginButton.down ? "#087C99" : "#0BAAC8" }
                    }
                    border.width: 1
                    border.color: parent.hovered ? "#A3F2FC" : "#45D8ED"
                }
            }
        }
    }


}

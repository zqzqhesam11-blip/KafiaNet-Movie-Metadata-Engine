import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "breakWindowPage"

    property string sourcePath: ""
    property var selectedPaths: []
    property var selectedFilePaths: []
    property var selectedFolderPaths: []
    property string folderName: ""
    property bool folderNameCustomized: false
    property string statusText: "اسحب الملفات أو المجلدات وأفلتها في مساحة الاستقبال."
    property var selectedSerials: []
    property var devices: []
    property var operations: []

    readonly property bool elevatedDrag: Boolean(
        appController && appController.isRunningElevated
    )

    function selectedAndroidRows() {
        var result = []
        var selected = root.selectedSerials || []
        var available = root.devices || []
        for (var i = 0; i < available.length; ++i) {
            var device = available[i]
            if (selected.indexOf(String(device.serial || "")) !== -1
                    && String(device.type || "") === "wifi_receiver") {
                result.push(device)
            }
        }
        return result
    }

    function hasSelectedUsb() {
        var selected = root.selectedSerials || []
        var available = root.devices || []
        for (var i = 0; i < available.length; ++i) {
            if (selected.indexOf(String(available[i].serial || "")) !== -1
                    && String(available[i].type || "") === "usb_storage") {
                return true
            }
        }
        return false
    }

    function selectedUsbRows() {
        var result = []
        var selected = root.selectedSerials || []
        var available = root.devices || []
        for (var i = 0; i < available.length; ++i) {
            var device = available[i]
            if (selected.indexOf(String(device.serial || "")) !== -1
                    && String(device.type || "") === "usb_storage")
                result.push(device)
        }
        return result
    }

    function selectedTargetRows() {
        return root.selectedAndroidRows().concat(root.selectedUsbRows())
    }

    function selectedDevicesSummary() {
        var rows = root.selectedTargetRows()
        if (rows.length === 0)
            return "لم يتم تحديد هاتف أو فلاشة"
        var names = []
        for (var i = 0; i < rows.length; ++i) {
            var isUsb = String(rows[i].type || "") === "usb_storage"
            names.push((isUsb ? "فلاشة " : "هاتف Wi-Fi ")
                + String(rows[i].model || rows[i].name || rows[i].serial || "جهاز"))
        }
        return rows.length + " وجهات: " + names.join("، ")
    }

    function breakOperationRows() {
        var result = []
        var rows = root.operations || []
        for (var i = 0; i < rows.length; ++i) {
            if (String(rows[i].kind || "") === "break_copy")
                result.push(rows[i])
        }
        return result
    }

    function breakOperationCount(status) {
        var count = 0
        var rows = root.breakOperationRows()
        for (var i = 0; i < rows.length; ++i) {
            if (status === "active") {
                if (!Boolean(rows[i].completed))
                    count += 1
            } else if (status === "completed") {
                if (Boolean(rows[i].completed) && !rows[i].error)
                    count += 1
            } else if (status === "failed") {
                if (rows[i].error || String(rows[i].status || "").indexOf("فشل") >= 0)
                    count += 1
            }
        }
        return count
    }

    function statusColor(status, hasError) {
        if (status === "مساحة غير كافية")
            return "#F1C75B"
        if (hasError || String(status || "").indexOf("فشل") >= 0)
            return "#FF8C8C"
        if (status === "اكتمل" || status === "مكتمل" || status === "تم النسخ")
            return "#42D995"
        if (status === "ملغي")
            return "#FFC56E"
        return "#67C7F2"
    }

    function folderLeafName(path) {
        var pieces = String(path || "").replace(/\\/g, "/").split("/")
        return pieces.length > 0 ? pieces[pieces.length - 1] : String(path || "")
    }

    function inferredLooseFileFolderName(paths) {
        if (!appController || !paths || paths.length === 0)
            return ""
        var names = []
        for (var i = 0; i < paths.length; ++i) {
            var name = String(appController.suggestBreakFolderName(paths[i]) || "").trim()
            if (name.length > 0 && names.indexOf(name.toLowerCase()) === -1)
                names.push(name.toLowerCase())
            if (names.length > 1)
                return ""
        }
        if (names.length === 0)
            return ""
        // Return the original spelling for the single distinct inferred name.
        return String(appController.suggestBreakFolderName(paths[0]) || "")
    }

    function acceptDroppedUrls(urls) {
        if (!appController || !urls || urls.length === 0)
            return

        var dropped = []
        for (var i = 0; i < urls.length; ++i)
            dropped.push(String(urls[i]))

        var inspected = appController.inspectBreakMediaDropAccumulated(
            dropped, root.selectedPaths
        )
        if (!inspected || !inspected.paths || inspected.paths.length === 0) {
            root.statusText = inspected && inspected.error
                ? String(inspected.error)
                : "لم يتم استقبال ملفات أو مجلدات صالحة."
            return
        }

        // The controller returns the whole ordered selection, not only this drop.
        root.selectedPaths = inspected.paths
        root.selectedFilePaths = inspected.files || []
        root.selectedFolderPaths = inspected.folders || []

        var names = []
        var visibleNameCount = Math.min(5, inspected.paths.length)
        for (var j = 0; j < visibleNameCount; ++j)
            names.push(root.folderLeafName(inspected.paths[j]))
        if (inspected.paths.length > visibleNameCount)
            names.push("وغيرها " + (inspected.paths.length - visibleNameCount))
        root.sourcePath = inspected.paths.length + " عناصر: " + names.join("، ")

        // Unless the user explicitly entered one shared destination, infer
        // the destination from every loose file's own source folder.
        if (root.selectedFilePaths.length > 0 && !root.folderNameCustomized)
            root.folderName = root.inferredLooseFileFolderName(root.selectedFilePaths)

        var addedCount = Number(inspected.addedCount || 0)
        if (addedCount === 0) {
            if (Number(inspected.rejectedCount || 0) > 0) {
                root.statusText = "لم تتم إضافة عناصر جديدة؛ تعذر قراءة "
                    + inspected.rejectedCount + " عناصر مسحوبة."
            } else {
                root.statusText = "هذه العناصر موجودة مسبقاً في القائمة ولم تُضف مرة أخرى."
            }
            return
        }

        var details = []
        if (root.selectedFolderPaths.length > 0)
            details.push(root.selectedFolderPaths.length + " مجلدات")
        if (root.selectedFilePaths.length > 0)
            details.push(root.selectedFilePaths.length + " ملفات")
        root.statusText = "تمت إضافة " + addedCount + " عناصر. الإجمالي: "
            + inspected.paths.length + " (" + details.join(" و") + ")."
        if (root.selectedFilePaths.length > 0) {
            root.statusText += root.folderName.trim().length > 0
                ? " مجلد الملفات: " + root.folderName + "."
                : " سيُحفظ كل ملف داخل مجلد مصدره تلقائياً."
        }
        if (Number(inspected.duplicateCount || 0) > 0)
            root.statusText += " تم تجاهل " + inspected.duplicateCount + " عناصر مكررة."
        if (Number(inspected.rejectedCount || 0) > 0)
            root.statusText += " تعذر قراءة " + inspected.rejectedCount + " عناصر."
    }

    function rebuildSelection(paths, message) {
        if (!appController) {
            root.clearSelection()
            return
        }
        var keepFolderName = root.folderName
        var inspected = appController.inspectBreakMediaDrop(paths || [])
        if (!inspected || !inspected.paths || inspected.paths.length === 0) {
            root.selectedPaths = []
            root.selectedFilePaths = []
            root.selectedFolderPaths = []
            root.sourcePath = ""
            root.folderName = ""
            root.folderNameCustomized = false
            if (message)
                root.statusText = String(message)
            return
        }
        root.selectedPaths = inspected.paths
        root.selectedFilePaths = inspected.files || []
        root.selectedFolderPaths = inspected.folders || []
        var names = []
        var visibleCount = Math.min(5, inspected.paths.length)
        for (var i = 0; i < visibleCount; ++i)
            names.push(root.folderLeafName(inspected.paths[i]))
        if (inspected.paths.length > visibleCount)
            names.push("وغيرها " + (inspected.paths.length - visibleCount))
        root.sourcePath = inspected.paths.length + " عناصر: " + names.join("، ")
        if (root.selectedFilePaths.length > 0) {
            root.folderName = root.folderNameCustomized
                ? keepFolderName
                : root.inferredLooseFileFolderName(root.selectedFilePaths)
        } else {
            root.folderName = ""
            root.folderNameCustomized = false
        }
        root.statusText = String(message || (
            "القائمة تحتوي الآن على " + inspected.paths.length + " عناصر."
        ))
    }

    function undoLastSelection() {
        if (root.selectedPaths.length === 0)
            return
        var remaining = root.selectedPaths.slice()
        var removed = remaining.pop()
        root.rebuildSelection(
            remaining,
            "تم التراجع عن آخر عنصر: " + root.folderLeafName(removed)
        )
    }

    function clearSelection() {
        var previousCount = root.selectedPaths.length
        root.selectedPaths = []
        root.selectedFilePaths = []
        root.selectedFolderPaths = []
        root.sourcePath = ""
        root.folderName = ""
        root.folderNameCustomized = false
        root.statusText = previousCount > 0
            ? "تم مسح القائمة وإلغاء تحديد جميع العناصر (" + previousCount + "). النسخ الذي بدأ سابقًا لا يتأثر."
            : "قائمة الاستراحة فارغة."
    }

    function updateNativeDropBounds() {
        if (!appController || !root.elevatedDrag)
            return
        if (!root.visible || !dropTarget.visible || dropTarget.width <= 0
                || dropTarget.height <= 0) {
            appController.setBreakDropTargetRect(0, 0, 0, 0, false)
            return
        }
        var point = dropTarget.mapToItem(null, 0, 0)
        appController.setBreakDropTargetRect(
            point.x, point.y, dropTarget.width, dropTarget.height, true
        )
    }

    function scheduleNativeDropBounds() {
        Qt.callLater(function() {
            root.updateNativeDropBounds()
        })
    }

    Rectangle {
        anchors.fill: parent
        color: "#070910"
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 26
        spacing: 14

        // Same heading geometry and typography as Transfer History.
        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 44
            spacing: 12

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2

                Text {
                    text: "الاستراحة"
                    color: "#FFFFFF"
                    font.pixelSize: 23
                    font.bold: true
                }

                Text {
                    text: "تجميع المجلدات والأفلام والحلقات ثم إرسالها إلى هواتف الاستراحة عبر Wi-Fi"
                    color: "#7F8A9D"
                    font.pixelSize: 11
                }
            }

            Text {
                text: root.selectedTargetRows().length
                      + " جهاز محدد  •  " + root.selectedPaths.length + " عنصر"
                color: "#42D995"
                font.pixelSize: 11
                font.bold: true
                horizontalAlignment: Text.AlignRight
            }
        }

        Text {
            Layout.fillWidth: true
            text: "قائمة الاستراحة: " + root.selectedFolderPaths.length + " مجلدات"
                  + " • " + root.selectedFilePaths.length + " ملفات منفردة"
                  + " • " + root.breakOperationRows().length + " عملية نسخ مسجلة"
            color: "#77869B"
            font.pixelSize: 10
        }

        // Summary cards follow the same layout rhythm and visual style as the
        // Transfer History summary cards, but retain Break Window-specific data.
        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 82
            spacing: 10

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 12
                color: "#111722"
                border.width: 1
                border.color: "#28516A"
                Column {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 4
                    Text { text: "إجمالي العناصر"; color: "#91A7B4"; font.pixelSize: 10 }
                    Text {
                        text: root.selectedPaths.length
                        color: "#67C7F2"
                        font.pixelSize: 23
                        font.bold: true
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 12
                color: "#111722"
                border.width: 1
                border.color: "#245C49"
                Column {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 4
                    Text { text: "المجلدات"; color: "#91A29E"; font.pixelSize: 10 }
                    Text {
                        text: root.selectedFolderPaths.length
                        color: "#42D995"
                        font.pixelSize: 23
                        font.bold: true
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 12
                color: "#111722"
                border.width: 1
                border.color: "#28516A"
                Column {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 4
                    Text { text: "الملفات"; color: "#91A7B4"; font.pixelSize: 10 }
                    Text {
                        text: root.selectedFilePaths.length
                        color: "#67C7F2"
                        font.pixelSize: 23
                        font.bold: true
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 12
                color: "#111722"
                border.width: 1
                border.color: "#245C49"
                Column {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 4
                    Text { text: "أجهزة محددة"; color: "#91A29E"; font.pixelSize: 10 }
                    Text {
                        text: root.selectedTargetRows().length
                        color: "#42D995"
                        font.pixelSize: 23
                        font.bold: true
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 12
                color: "#111722"
                border.width: 1
                border.color: "#765A2B"
                Column {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 4
                    Text { text: "عمليات نشطة"; color: "#B7A58A"; font.pixelSize: 10 }
                    Text {
                        text: root.breakOperationCount("active")
                        color: "#FFC56E"
                        font.pixelSize: 23
                        font.bold: true
                    }
                }
            }
        }

        // Keep the drop/source panel on the physical left and operations on the right.
        // Mirroring only this row reverses its two panels without mirroring their contents.
        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 260
            spacing: 12
            LayoutMirroring.enabled: true
            LayoutMirroring.childrenInherit: false

            Rectangle {
                objectName: "breakWindowOperationsPanel"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 1
                radius: 12
                color: "#0E141E"
                border.width: 1
                border.color: "#263548"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8

                    Text {
                        Layout.fillWidth: true
                        text: "حالة الأجهزة والعمليات"
                        color: "#00D9FF"
                        font.pixelSize: 13
                        font.bold: true
                    }

                    Text {
                        Layout.fillWidth: true
                        text: "متابعة نسخ مواد الاستراحة إلى الهواتف والفلاشات المحددة"
                        color: "#77869B"
                        font.pixelSize: 10
                    }

                    ListView {
                        id: breakOperationsList
                        objectName: "breakWindowOperationsList"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        spacing: 7
                        model: root.breakOperationRows()
                        boundsBehavior: Flickable.StopAtBounds
                        reuseItems: true

                        ScrollBar.vertical: ScrollBar {
                            policy: ScrollBar.AsNeeded
                            width: 9
                        }

                        delegate: Rectangle {
                            required property var modelData
                            readonly property bool successfulBreakCopy:
                                Boolean(modelData.completed)
                                && !Boolean(modelData.error)
                                && !Boolean(modelData.cancelled)

                            width: breakOperationsList.width
                            height: successfulBreakCopy ? 48
                                    : Boolean(modelData.retryable) ? 106 : 82
                            radius: 9
                            color: successfulBreakCopy ? "#15372F" : "#111722"
                            border.width: 1
                            border.color: successfulBreakCopy
                                         ? "#24644D"
                                         : root.statusColor(
                                               modelData.status, Boolean(modelData.error)
                                           )

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                spacing: 8

                                Rectangle {
                                    visible: successfulBreakCopy
                                    Layout.preferredWidth: 7
                                    Layout.preferredHeight: 7
                                    radius: 4
                                    color: "#42D995"
                                }

                                Text {
                                    visible: successfulBreakCopy
                                    Layout.fillWidth: true
                                    text: String(modelData.model || "Android")
                                          + " • " + String(modelData.successful_copies || 1)
                                          + " نسخ ناجحة"
                                    color: "#42D995"
                                    font.pixelSize: 11
                                    font.bold: true
                                    elide: Text.ElideRight
                                    verticalAlignment: Text.AlignVCenter
                                }

                                Text {
                                    visible: successfulBreakCopy
                                    text: "ناجح"
                                    color: "#9BE5C5"
                                    font.pixelSize: 9
                                }

                                RowLayout {
                                    visible: !successfulBreakCopy
                                    Layout.fillWidth: true
                                    spacing: 8

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 4

                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.game || "مواد الاستراحة")
                                                  + " • "
                                                  + String(modelData.model || modelData.serial || "")
                                            color: "#EDF3FA"
                                            font.pixelSize: 11
                                            font.bold: true
                                            elide: Text.ElideRight
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.error
                                                  ? String(modelData.error)
                                                  : Number(modelData.percent) < 0
                                                    ? String(modelData.status || "جاري التجهيز")
                                                      + " • بانتظار تقدم النقل الفعلي"
                                                    : String(modelData.operation || modelData.status || "")
                                                      + " • " + String(modelData.speed || "--")
                                                      + " • ETA " + String(modelData.eta || "--")
                                            color: modelData.status === "مساحة غير كافية"
                                                   ? "#F1C75B"
                                                   : modelData.error ? "#F0A36B" : "#8996AA"
                                            font.pixelSize: 9
                                            elide: Text.ElideRight
                                        }

                                        ProgressBar {
                                            id: breakOperationProgress
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: 6
                                            visible: Number(modelData.percent) >= 0
                                                     && !Boolean(modelData.error)
                                                     && !Boolean(modelData.cancelled)
                                            from: 0
                                            to: 100
                                            value: Math.max(0, Math.min(100, Number(modelData.percent)))
                                            background: Rectangle {
                                                implicitHeight: 6
                                                radius: 3
                                                color: "#263443"
                                            }
                                            contentItem: Item {
                                                implicitHeight: 6
                                                Rectangle {
                                                    width: parent.width * breakOperationProgress.visualPosition
                                                    height: parent.height
                                                    radius: 3
                                                    color: "#42B8D3"
                                                }
                                            }
                                        }
                                    }

                                    ColumnLayout {
                                        Layout.preferredWidth: 66
                                        spacing: 4

                                        Text {
                                            Layout.fillWidth: true
                                            text: Number(modelData.percent) >= 0
                                                  ? String(Math.max(0, Math.min(100, Number(modelData.percent)))) + "%"
                                                  : "—"
                                            color: root.statusColor(
                                                modelData.status, Boolean(modelData.error)
                                            )
                                            font.pixelSize: 11
                                            font.bold: true
                                            horizontalAlignment: Text.AlignHCenter
                                        }

                                        Button {
                                            visible: !Boolean(modelData.completed)
                                                      && !Boolean(modelData.cancelled)
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: 25
                                            text: "إلغاء"
                                            onClicked: {
                                                if (appController)
                                                    appController.cancelDevice(
                                                        String(modelData.serial || "")
                                                    )
                                            }
                                            background: Rectangle {
                                                radius: 6
                                                color: "#38222A"
                                                border.color: "#74404D"
                                            }
                                            contentItem: Text {
                                                text: "إلغاء"
                                                color: "#F3C8D0"
                                                font.pixelSize: 9
                                                horizontalAlignment: Text.AlignHCenter
                                                verticalAlignment: Text.AlignVCenter
                                            }
                                        }

                                        Button {
                                            visible: Boolean(modelData.retryable)
                                                     && Boolean(modelData.completed)
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: 23
                                            text: "إعادة المحاولة"
                                            onClicked: {
                                                if (appController)
                                                    appController.retryBreakCopy(
                                                        String(modelData.serial || "")
                                                    )
                                            }
                                            background: Rectangle {
                                                radius: 6
                                                color: parent.pressed ? "#69531F" : "#4B3D1C"
                                                border.color: "#B99436"
                                            }
                                            contentItem: Text {
                                                text: "إعادة المحاولة"
                                                color: "#FFE39A"
                                                font.pixelSize: 9
                                                font.bold: true
                                                horizontalAlignment: Text.AlignHCenter
                                                verticalAlignment: Text.AlignVCenter
                                            }
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            visible: Boolean(modelData.cancelled)
                                                     || (Boolean(modelData.completed)
                                                         && Boolean(modelData.error)
                                                         && !Boolean(modelData.retryable))
                                            text: modelData.cancelled ? "ملغي" : "فشل"
                                            color: "#F0A36B"
                                            font.pixelSize: 9
                                            horizontalAlignment: Text.AlignHCenter
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        visible: root.breakOperationRows().length === 0
                        text: "لا توجد عمليات بعد — ستظهر هنا حالة كل هاتف عند بدء النسخ."
                        color: "#6E7A8E"
                        font.pixelSize: 12
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                }
            }

            Rectangle {
                objectName: "breakWindowSourcePanel"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 1
                radius: 12
                color: "#0E141E"
                border.width: 1
                border.color: "#285642"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            Layout.fillWidth: true
                            text: "الملفات والمجلدات والوجهة"
                            color: "#42D995"
                            font.pixelSize: 13
                            font.bold: true
                        }

                        Text {
                            text: "المصدر"
                            color: "#77869B"
                            font.pixelSize: 10
                        }
                    }

                    TextField {
                        id: sourceField
                        Layout.fillWidth: true
                        Layout.preferredHeight: 38
                        readOnly: true
                        text: root.sourcePath
                        placeholderText: "العناصر التي أسقطتها هنا"
                        color: "#DCE5F1"
                        font.pixelSize: 10
                        selectByMouse: true
                        background: Rectangle {
                            radius: 8
                            color: "#090F17"
                            border.color: sourceField.activeFocus ? "#3A9AB0" : "#2A3A4D"
                            border.width: 1
                        }
                    }

                    Rectangle {
                        id: dropTarget
                        objectName: "breakWindowDropTarget"
                        Layout.fillWidth: true
                        Layout.preferredHeight: 112
                        radius: 11
                        color: dropArea.containsDrag ? "#153D39" : "#0C1823"
                        border.color: dropArea.containsDrag ? "#43D7AE" : "#2F7185"
                        border.width: dropArea.containsDrag ? 2 : 1

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 6

                            Text {
                                Layout.fillWidth: true
                                text: root.elevatedDrag
                                      ? "اسحب الملفات أو المجلدات وأفلتها هنا"
                                      : (dropArea.containsDrag
                                         ? "أفلت الملفات والمجلدات هنا"
                                         : "اسحب الملفات أو المجلدات وأفلتها هنا")
                                color: dropArea.containsDrag ? "#8FFFE0" : "#DDF8FF"
                                font.pixelSize: 13
                                font.bold: true
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }

                            Text {
                                Layout.fillWidth: true
                                text: root.elevatedDrag
                                      ? (appController && appController.elevatedDropAvailable
                                         ? "استقبال Windows مفعّل مع تشغيل التطبيق كمسؤول"
                                         : "تعذر تهيئة استقبال السحب في وضع المسؤول")
                                      : "يمكن إسقاط عدة ملفات ومجلدات من مستكشف Windows أو مجلد شبكة"
                                color: root.elevatedDrag
                                       ? (appController && appController.elevatedDropAvailable
                                          ? "#56DDA4" : "#F0A36B")
                                       : "#8191A6"
                                font.pixelSize: 10
                                wrapMode: Text.Wrap
                                horizontalAlignment: Text.AlignHCenter
                            }
                        }

                        // Qt OLE DropArea is used for standard launches only.
                        // Elevated launches use the window-scoped WM_DROPFILES
                        // bridge so Explorer does not have to cross the UIPI
                        // boundary through Qt's IDropTarget registration.
                        DropArea {
                            id: dropArea
                            anchors.fill: parent
                            enabled: !root.elevatedDrag
                            onDropped: function(drop) {
                                if (!drop.hasUrls) {
                                    drop.accepted = false
                                    root.statusText = "اسحب ملفات أو مجلدات من مستكشف Windows."
                                    return
                                }
                                var droppedUrls = []
                                for (var i = 0; i < drop.urls.length; ++i)
                                    droppedUrls.push(String(drop.urls[i]))
                                drop.acceptProposedAction()
                                root.acceptDroppedUrls(droppedUrls)
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 34
                        spacing: 8
                        Button {
                            Layout.preferredWidth: 132
                            Layout.preferredHeight: 32
                            text: "↶ رجوع (آخر عنصر)"
                            enabled: root.selectedPaths.length > 0
                            onClicked: root.undoLastSelection()
                            background: Rectangle {
                                radius: 8
                                color: parent.enabled ? "#173449" : "#202A36"
                                border.color: parent.enabled ? "#356D8C" : "#303B48"
                            }
                            contentItem: Text {
                                text: parent.text
                                color: parent.enabled ? "#DDF5FF" : "#82909E"
                                font.pixelSize: 10
                                font.bold: true
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                        }
                        Button {
                            Layout.preferredWidth: 104
                            Layout.preferredHeight: 32
                            text: "مسح الكل"
                            enabled: root.selectedPaths.length > 0
                            onClicked: root.clearSelection()
                            background: Rectangle {
                                radius: 8
                                color: parent.enabled ? "#38222A" : "#202A36"
                                border.color: parent.enabled ? "#74404D" : "#303B48"
                            }
                            contentItem: Text {
                                text: parent.text
                                color: parent.enabled ? "#FFD4DC" : "#82909E"
                                font.pixelSize: 10
                                font.bold: true
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            text: root.selectedPaths.length + " عناصر محددة"
                            color: "#8C9AAE"
                            font.pixelSize: 10
                            horizontalAlignment: Text.AlignRight
                            verticalAlignment: Text.AlignVCenter
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.selectedFilePaths.length > 0
                              ? "اسم موحّد اختياري؛ اتركه فارغاً ليُحفظ كل ملف حسب مجلد مصدره"
                              : "سيُحفظ كل مجلد باسمه الأصلي داخل كافية نت أو CN PlayHub في الفلاشة"
                        color: "#9AA9BC"
                        font.pixelSize: 10
                    }

                    TextField {
                        id: folderNameField
                        Layout.fillWidth: true
                        Layout.preferredHeight: 38
                        visible: root.selectedFilePaths.length > 0
                        text: root.folderName
                        placeholderText: "اتركه فارغاً للحفظ حسب مجلد المصدر"
                        selectByMouse: true
                        color: "#FFFFFF"
                        selectionColor: "#187F70"
                        selectedTextColor: "#FFFFFF"
                        font.pixelSize: 11
                        onTextEdited: {
                            root.folderName = text
                            root.folderNameCustomized = text.trim().length > 0
                        }
                        background: Rectangle {
                            radius: 8
                            color: "#090F17"
                            border.color: folderNameField.activeFocus ? "#35D6B4" : "#2A3A4D"
                            border.width: 1
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 36
                        radius: 8
                        color: "#0C211B"
                        border.color: "#285642"
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            spacing: 7
                            Text {
                                text: "مسار الحفظ"
                                color: "#83A99A"
                                font.pixelSize: 10
                            }
                            Text {
                                Layout.fillWidth: true
                                text: root.hasSelectedUsb()
                                      ? "الهاتف: /sdcard/كافية نت/  •  الفلاشة: CN PlayHub/"
                                      : root.selectedFolderPaths.length > 0
                                        && root.selectedFilePaths.length === 0
                                        ? "/sdcard/كافية نت/ (كل مجلد باسمه)"
                                        : root.selectedFolderPaths.length > 0
                                          ? "/sdcard/كافية نت/ (مجلدات بأسمائها + ملفات داخل "
                                            + root.folderName.trim() + ")"
                                          : "/sdcard/كافية نت/"
                                            + (root.folderName.trim().length > 0
                                               ? root.folderName.trim() : "اسم المجلد")
                                color: "#56DDA4"
                                font.pixelSize: 10
                                font.bold: true
                                elide: Text.ElideMiddle
                                horizontalAlignment: Text.AlignRight
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.selectedDevicesSummary()
                        color: root.selectedAndroidRows().length > 0 ? "#6BDDAE" : "#E5B86C"
                        font.pixelSize: 10
                        wrapMode: Text.Wrap
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: root.hasSelectedUsb()
                        text: "ستُنسخ العناصر المحددة إلى CN PlayHub في كل فلاشة، مع تخطي الملفات الموجودة."
                        color: "#6BDDAE"
                        font.pixelSize: 10
                        wrapMode: Text.Wrap
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            Layout.fillWidth: true
                            text: root.statusText
                            color: "#D4DFEC"
                            font.pixelSize: 10
                            wrapMode: Text.Wrap
                        }

                        Button {
                            id: startButton
                            Layout.preferredWidth: 160
                            Layout.preferredHeight: 40
                            text: "بدء النسخ إلى الأجهزة المحددة"
                            enabled: Boolean(appController)
                                     && root.selectedPaths.length > 0
                                     && root.selectedTargetRows().length > 0
                            onClicked: {
                                if (!appController)
                                    return
                                var started = appController.startBreakCopySelection(
                                    root.selectedPaths, root.folderName
                                )
                                if (started) {
                                    root.clearSelection()
                                    root.statusText = "بدأ نسخ العناصر بالتتابع إلى الأجهزة المحددة. تابع حالة كل هاتف أو فلاشة في لوحة العمليات."
                                }
                            }
                            background: Rectangle {
                                radius: 9
                                color: !startButton.enabled ? "#26333D"
                                      : startButton.down ? "#14775D" : "#17654F"
                                border.color: !startButton.enabled ? "#3A4854" : "#36A783"
                                border.width: 1
                            }
                            contentItem: Text {
                                text: startButton.text
                                color: startButton.enabled ? "#F1FFF8" : "#8A9AA8"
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

        Text {
            Layout.fillWidth: true
            text: "تُرسل الهواتف عبر Wi-Fi إلى كافية نت في جذر الذاكرة وتُستخدم المجلدات الموجودة دون تكرارها. تبقى الفلاشات على مسار CN PlayHub مع تخطي الملفات الموجودة."
            color: "#71849A"
            font.pixelSize: 10
            wrapMode: Text.Wrap
        }
    }

    Connections {
        target: appController

        function onMessageChanged(message) {
            if (message)
                root.statusText = String(message)
        }

        function onBreakMediaDropReceived(paths) {
            root.acceptDroppedUrls(paths || [])
        }

        function onElevatedDropAvailableChanged(available) {
            if (root.elevatedDrag && !available)
                root.statusText = "تعذر تهيئة استقبال السحب والإفلات في وضع المسؤول."
        }
    }

    Component.onCompleted: root.scheduleNativeDropBounds()
    Component.onDestruction: {
        if (appController && root.elevatedDrag)
            appController.setBreakDropTargetRect(0, 0, 0, 0, false)
    }
    onVisibleChanged: root.scheduleNativeDropBounds()
    onWidthChanged: root.scheduleNativeDropBounds()
    onHeightChanged: root.scheduleNativeDropBounds()

    Connections {
        target: dropTarget
        function onXChanged() { root.scheduleNativeDropBounds() }
        function onYChanged() { root.scheduleNativeDropBounds() }
        function onWidthChanged() { root.scheduleNativeDropBounds() }
        function onHeightChanged() { root.scheduleNativeDropBounds() }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "breakWindowPage"

    property string sourcePath: ""
    property var selectedFolderPaths: []
    property string folderName: ""
    property string statusText: "اختر ملفاً أو مجلداً من مكتبة الشبكة المحلية."
    property var selectedSerials: []
    property var devices: []
    property var operations: []

    function selectedAndroidRows() {
        var result = []
        var selected = root.selectedSerials || []
        var available = root.devices || []
        for (var i = 0; i < available.length; ++i) {
            var device = available[i]
            if (selected.indexOf(String(device.serial || "")) !== -1
                    && String(device.type || "android") !== "usb_storage") {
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

    function selectedDevicesSummary() {
        var rows = root.selectedAndroidRows()
        if (rows.length === 0)
            return "لم يتم تحديد هاتف Android"
        var names = []
        for (var i = 0; i < rows.length; ++i)
            names.push(String(rows[i].model || rows[i].name || rows[i].serial || "Android"))
        return rows.length + " هاتف: " + names.join("، ")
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

    function folderLeafName(path) {
        var pieces = String(path || "").replace(/\\/g, "/").split("/")
        return pieces.length > 0 ? pieces[pieces.length - 1] : String(path || "")
    }

    function selectFile() {
        if (!appController)
            return
        var selected = String(appController.chooseBreakMediaFile() || "")
        if (selected.length > 0) {
            root.selectedFolderPaths = []
            root.sourcePath = selected
            root.folderName = String(appController.suggestBreakFolderName(selected) || "")
            root.statusText = "تم اختيار الملف. راجع اسم مجلد الهاتف قبل بدء النسخ."
        }
    }

    function selectFolder() {
        if (!appController)
            return
        var selected = String(appController.chooseBreakMediaFolder() || "")
        if (selected.length > 0) {
            root.selectedFolderPaths = []
            root.sourcePath = selected
            root.folderName = String(appController.suggestBreakFolderName(selected) || "")
            root.statusText = "تم اختيار المجلد. راجع اسم مجلد الهاتف قبل بدء النسخ."
        }
    }

    function selectMultipleFolders() {
        if (!appController)
            return
        var selected = appController.chooseBreakMediaFolders()
        if (selected && selected.length > 0) {
            root.selectedFolderPaths = selected
            var names = []
            for (var i = 0; i < selected.length; ++i)
                names.push(root.folderLeafName(selected[i]))
            root.sourcePath = selected.length + " مجلد: " + names.join("، ")
            root.folderName = ""
            root.statusText = "تم تحديد المجلدات. سيُحفظ كل مجلد في الهاتف باسمه الأصلي."
        }
    }

    Rectangle {
        anchors.fill: parent
        color: "#070910"
    }

    ScrollView {
        id: pageScroll
        anchors.fill: parent
        anchors.margins: 22
        clip: true
        ScrollBar.vertical.policy: ScrollBar.AsNeeded

        ColumnLayout {
            id: pageContent
            width: pageScroll.availableWidth
            spacing: 14

            // Page heading
            RowLayout {
                Layout.fillWidth: true
                spacing: 13

                Rectangle {
                    Layout.preferredWidth: 50
                    Layout.preferredHeight: 50
                    radius: 13
                    color: "#132A35"
                    border.color: "#24596A"
                    Text {
                        anchors.centerIn: parent
                        text: "☕"
                        font.pixelSize: 25
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    Text {
                        text: "نافذة الاستراحة"
                        color: "#F4F7FB"
                        font.pixelSize: 22
                        font.bold: true
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "انقل الأفلام والحلقات من خادم الشبكة إلى الهاتف في مجلد مستقل."
                        color: "#91A1B5"
                        font.pixelSize: 11
                        wrapMode: Text.Wrap
                    }
                }

                Rectangle {
                    Layout.preferredWidth: 154
                    Layout.preferredHeight: 42
                    radius: 10
                    color: "#10271F"
                    border.color: "#285642"
                    RowLayout {
                        anchors.centerIn: parent
                        spacing: 7
                        Text {
                            text: "✓"
                            color: "#42D995"
                            font.pixelSize: 14
                            font.bold: true
                        }
                        Text {
                            text: "خارج الفاتورة"
                            color: "#B6EBD5"
                            font.pixelSize: 11
                            font.bold: true
                        }
                    }
                }
            }

            // Source and destination settings
            GridLayout {
                Layout.fillWidth: true
                columns: pageScroll.availableWidth >= 980 ? 2 : 1
                columnSpacing: 14
                rowSpacing: 14

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 236
                    radius: 15
                    color: "#101722"
                    border.color: "#26394A"
                    border.width: 1

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 17
                        spacing: 11

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 9
                            Rectangle {
                                Layout.preferredWidth: 27
                                Layout.preferredHeight: 27
                                radius: 8
                                color: "#173543"
                                Text {
                                    anchors.centerIn: parent
                                    text: "1"
                                    color: "#65DDF2"
                                    font.pixelSize: 12
                                    font.bold: true
                                }
                            }
                            Text {
                                text: "مصدر الفيلم أو الحلقة"
                                color: "#EAF0F8"
                                font.pixelSize: 15
                                font.bold: true
                            }
                            Item { Layout.fillWidth: true }
                            Text {
                                text: "المصدر"
                                color: "#71849A"
                                font.pixelSize: 10
                            }
                        }

                        TextField {
                            id: sourceField
                            Layout.fillWidth: true
                            Layout.preferredHeight: 43
                            readOnly: true
                            text: root.sourcePath
                            placeholderText: "اختر ملفاً أو مجلداً من الشبكة"
                            color: "#DCE5F1"
                            font.pixelSize: 11
                            selectByMouse: true
                            background: Rectangle {
                                radius: 8
                                color: "#090F17"
                                border.color: sourceField.activeFocus ? "#3A9AB0" : "#2A3A4D"
                                border.width: 1
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 9

                            Button {
                                id: fileButton
                                Layout.fillWidth: true
                                Layout.preferredHeight: 42
                                text: "اختيار ملف"
                                onClicked: root.selectFile()
                                background: Rectangle {
                                    radius: 8
                                    color: fileButton.down ? "#194957" : "#153746"
                                    border.color: "#2F7185"
                                    border.width: 1
                                }
                                contentItem: Text {
                                    text: fileButton.text
                                    color: "#DDF8FF"
                                    font.pixelSize: 11
                                    font.bold: true
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                }
                            }

                            Button {
                                id: folderButton
                                Layout.fillWidth: true
                                Layout.preferredHeight: 42
                                text: "مجلد واحد"
                                onClicked: root.selectFolder()
                                background: Rectangle {
                                    radius: 8
                                    color: folderButton.down ? "#194957" : "#153746"
                                    border.color: "#2F7185"
                                    border.width: 1
                                }
                                contentItem: Text {
                                    text: folderButton.text
                                    color: "#DDF8FF"
                                    font.pixelSize: 11
                                    font.bold: true
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                }
                            }

                            Button {
                                id: multiFolderButton
                                Layout.fillWidth: true
                                Layout.preferredHeight: 42
                                text: "عدة مجلدات"
                                onClicked: root.selectMultipleFolders()
                                background: Rectangle {
                                    radius: 8
                                    color: multiFolderButton.down ? "#194957" : "#153746"
                                    border.color: "#2F7185"
                                    border.width: 1
                                }
                                contentItem: Text {
                                    text: multiFolderButton.text
                                    color: "#DDF8FF"
                                    font.pixelSize: 11
                                    font.bold: true
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                }
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: "يمكن اختيار اختصار شبكة أو مسار مشاركة خادم مثل \\\\SERVER\\Movies؛ يعتمد الوصول على صلاحيات حساب Windows."
                            color: "#8191A6"
                            font.pixelSize: 10
                            wrapMode: Text.Wrap
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 236
                    radius: 15
                    color: "#101722"
                    border.color: "#26394A"
                    border.width: 1

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 17
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 9
                            Rectangle {
                                Layout.preferredWidth: 27
                                Layout.preferredHeight: 27
                                radius: 8
                                color: "#173543"
                                Text {
                                    anchors.centerIn: parent
                                    text: "2"
                                    color: "#65DDF2"
                                    font.pixelSize: 12
                                    font.bold: true
                                }
                            }
                            Text {
                                text: "مجلد الهاتف"
                                color: "#EAF0F8"
                                font.pixelSize: 15
                                font.bold: true
                            }
                            Item { Layout.fillWidth: true }
                            Text {
                                text: "الوجهة"
                                color: "#71849A"
                                font.pixelSize: 10
                            }
                        }

                        Text {
                            text: root.selectedFolderPaths.length > 0
                                  ? "سيُنشأ مجلد مستقل لكل اختيار باسمه الأصلي"
                                  : "اسم المجلد الذي سيظهر داخل كافية نت"
                            color: "#9AA9BC"
                            font.pixelSize: 10
                        }

                        TextField {
                            id: folderNameField
                            Layout.fillWidth: true
                            Layout.preferredHeight: 43
                            visible: root.selectedFolderPaths.length === 0
                            text: root.folderName
                            placeholderText: "مثال: فيلم 2026 أو الحلقة 03"
                            selectByMouse: true
                            color: "#FFFFFF"
                            selectionColor: "#187F70"
                            selectedTextColor: "#FFFFFF"
                            font.pixelSize: 12
                            onTextEdited: root.folderName = text
                            background: Rectangle {
                                radius: 8
                                color: "#090F17"
                                border.color: folderNameField.activeFocus ? "#35D6B4" : "#2A3A4D"
                                border.width: 1
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 40
                            radius: 8
                            color: "#0C211B"
                            border.color: "#285642"
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 11
                                anchors.rightMargin: 11
                                spacing: 7
                                Text {
                                    text: "مسار الحفظ"
                                    color: "#83A99A"
                                    font.pixelSize: 10
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: root.selectedFolderPaths.length > 0
                                          ? "/sdcard/كافية نت/ (مجلد مستقل لكل اختيار)"
                                          : "/sdcard/كافية نت/" + (root.folderName.trim().length > 0 ? root.folderName.trim() : "اسم المجلد")
                                    color: "#56DDA4"
                                    font.pixelSize: 11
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
                    }
                }
            }

            // Start action and status
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 70
                radius: 13
                color: "#101722"
                border.color: "#26394A"
                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 12

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Text {
                            text: root.statusText
                            color: "#D4DFEC"
                            font.pixelSize: 11
                            wrapMode: Text.Wrap
                        }
                        Text {
                            visible: root.hasSelectedUsb()
                            text: "تنبيه: أزل تحديد الفلاشات؛ هذه العملية مخصصة لهواتف Android."
                            color: "#F0A36B"
                            font.pixelSize: 10
                        }
                    }

                    Button {
                        id: startButton
                        Layout.preferredWidth: 220
                        Layout.preferredHeight: 44
                        text: "بدء النسخ إلى الهاتف"
                        enabled: Boolean(appController)
                                 && (root.selectedFolderPaths.length > 0
                                     || (root.sourcePath.length > 0 && root.folderName.trim().length > 0))
                                 && root.selectedAndroidRows().length > 0
                                 && !root.hasSelectedUsb()
                        onClicked: {
                            if (!appController)
                                return
                            var started = root.selectedFolderPaths.length > 0
                                ? appController.startBreakCopyBatch(root.selectedFolderPaths)
                                : appController.startBreakCopy(root.sourcePath, root.folderName)
                            if (started) {
                                root.statusText = root.selectedFolderPaths.length > 0
                                    ? "بدأ نسخ المجلدات المحددة بالتتابع. تابع التقدم في سجل العمليات أدناه."
                                    : "بدأ النسخ. تابع حالة كل هاتف في سجل العمليات أدناه."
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
                            font.pixelSize: 11
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                }
            }

            // Independent progress history for this feature
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 8

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        text: "عمليات نافذة الاستراحة"
                        color: "#EAF0F8"
                        font.pixelSize: 14
                        font.bold: true
                    }
                    Text {
                        text: "(" + root.breakOperationRows().length + ")"
                        color: "#6D8299"
                        font.pixelSize: 11
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: "التقدم والحالة لكل هاتف"
                        color: "#71849A"
                        font.pixelSize: 10
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.max(
                        116,
                        Math.min(230, root.breakOperationRows().length * 88 + 18)
                    )
                    radius: 13
                    color: "#0D141E"
                    border.color: "#243447"
                    ListView {
                        id: breakOperationsList
                        anchors.fill: parent
                        anchors.margins: 9
                        clip: true
                        spacing: 7
                        model: root.breakOperationRows()

                        delegate: Rectangle {
                            required property var modelData
                            width: breakOperationsList.width
                            height: 78
                            radius: 9
                            color: "#131E2A"
                            border.color: "#293B4E"
                            border.width: 1

                            ColumnLayout {
                                anchors.fill: parent
                                anchors.margins: 9
                                spacing: 4

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.game || "مجلد الاستراحة")
                                              + "  •  "
                                              + String(modelData.model || modelData.serial || "")
                                        color: "#E0E8F2"
                                        font.pixelSize: 10
                                        font.bold: true
                                        elide: Text.ElideMiddle
                                    }
                                    Text {
                                        text: Number(modelData.percent) >= 0
                                              ? String(modelData.percent) + "%"
                                              : "بانتظار نسبة ADB الفعلية"
                                        color: "#56DDA4"
                                        font.pixelSize: 10
                                        font.bold: true
                                    }
                                }

                                ProgressBar {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 7
                                    from: 0
                                    to: 100
                                    indeterminate: Number(modelData.percent) < 0
                                    value: Math.max(0, Math.min(100, Number(modelData.percent || 0)))
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.error
                                              ? String(modelData.error)
                                              : Number(modelData.percent) < 0
                                                ? "يجري النقل؛ لم تصل نسبة فعلية من ADB بعد"
                                                  + " • " + String(modelData.status || modelData.operation || "")
                                                : String(modelData.status || modelData.operation || "")
                                                  + " • " + String(modelData.speed || "0 B/s")
                                                  + " • ETA " + String(modelData.eta || "--")
                                        color: modelData.error ? "#F0A36B" : "#91A2B8"
                                        font.pixelSize: 9
                                        elide: Text.ElideRight
                                    }
                                    Button {
                                        visible: !Boolean(modelData.completed)
                                        Layout.preferredHeight: 25
                                        text: "إلغاء"
                                        onClicked: {
                                            if (appController)
                                                appController.cancelDevice(String(modelData.serial || ""))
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
                                }
                            }
                        }
                    }

                    Text {
                        anchors.centerIn: parent
                        visible: root.breakOperationRows().length === 0
                        text: "لا توجد عمليات بعد — ستظهر هنا حالة النقل عند بدء النسخ."
                        color: "#71849A"
                        font.pixelSize: 11
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                text: "يُنشأ مجلد «كافية نت» تلقائياً. يستخدم النقل ADB --sync لدمج الملفات دون حذف ملفات الهاتف الإضافية الموجودة داخل الوجهة."
                color: "#71849A"
                font.pixelSize: 10
                wrapMode: Text.Wrap
            }
        }
    }

    Connections {
        target: appController
        function onMessageChanged(message) {
            if (message)
                root.statusText = String(message)
        }
    }
}

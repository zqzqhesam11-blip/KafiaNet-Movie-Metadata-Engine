import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "breakWindowPage"

    property string sourcePath: ""
    property string folderName: ""
    property string statusText: "اختر ملف فيلم أو حلقة، أو مجلداً كاملاً من اختصارات الشبكة المحلية."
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

    function breakOperationRows() {
        var result = []
        var rows = root.operations || []
        for (var i = 0; i < rows.length; ++i) {
            if (String(rows[i].kind || "") === "break_copy")
                result.push(rows[i])
        }
        return result
    }

    function selectFile() {
        if (!appController)
            return
        var selected = String(appController.chooseBreakMediaFile() || "")
        if (selected.length > 0) {
            root.sourcePath = selected
            root.folderName = String(appController.suggestBreakFolderName(selected) || "")
            root.statusText = "تم اختيار الملف. راجع اسم مجلد الهاتف ثم ابدأ النسخ."
        }
    }

    function selectFolder() {
        if (!appController)
            return
        var selected = String(appController.chooseBreakMediaFolder() || "")
        if (selected.length > 0) {
            root.sourcePath = selected
            root.folderName = String(appController.suggestBreakFolderName(selected) || "")
            root.statusText = "تم اختيار المجلد. راجع اسم مجلد الهاتف ثم ابدأ النسخ."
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
            width: pageScroll.availableWidth
            spacing: 14

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 88
                radius: 14
                color: "#101722"
                border.color: "#26394A"
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 5

                    Text {
                        text: "☕ نافذة الاستراحة"
                        color: "#00D9FF"
                        font.pixelSize: 23
                        font.bold: true
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "نسخ فيلم أو حلقة من مجلدات الشبكة المحلية مباشرة إلى الهاتف، خارج عدّاد النسخ العادي."
                        color: "#9AA9BC"
                        font.pixelSize: 12
                        wrapMode: Text.Wrap
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 190
                radius: 14
                color: "#101722"
                border.color: "#26394A"
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 10

                    Text {
                        text: "1. اختر محتوى الفيلم أو الحلقة"
                        color: "#EAF0F8"
                        font.pixelSize: 15
                        font.bold: true
                    }

                    TextField {
                        id: sourceField
                        Layout.fillWidth: true
                        readOnly: true
                        text: root.sourcePath
                        placeholderText: "لم يتم اختيار مصدر بعد"
                        color: "#DCE5F1"
                        background: Rectangle {
                            color: "#0A1018"
                            radius: 8
                            border.color: "#2A3A4D"
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Button {
                            Layout.fillWidth: true
                            text: "اختيار ملف فيلم / حلقة"
                            onClicked: root.selectFile()
                        }
                        Button {
                            Layout.fillWidth: true
                            text: "اختيار مجلد كامل"
                            onClicked: root.selectFolder()
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: "نافذة اختيار Windows تتيح فتح اختصارات الشبكة ومشاركة الخوادم UNC، ويمكن اختيار ملف واحد أو مجلد كامل مع مجلداته الفرعية."
                        color: "#77879D"
                        font.pixelSize: 10
                        wrapMode: Text.Wrap
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 210
                radius: 14
                color: "#101722"
                border.color: "#26394A"
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 9

                    Text {
                        text: "2. اسم مجلد الهاتف"
                        color: "#EAF0F8"
                        font.pixelSize: 15
                        font.bold: true
                    }

                    TextField {
                        id: folderNameField
                        Layout.fillWidth: true
                        text: root.folderName
                        placeholderText: "مثال: مسلسل - الموسم 1 - الحلقة 03"
                        selectByMouse: true
                        color: "#FFFFFF"
                        onTextEdited: root.folderName = text
                        background: Rectangle {
                            color: "#0A1018"
                            radius: 8
                            border.color: "#2A3A4D"
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: "وجهة الهاتف: /sdcard/KafiaNet/" + (root.folderName.trim().length > 0 ? root.folderName.trim() : "اسم المجلد")
                        color: "#42D995"
                        font.pixelSize: 12
                        font.bold: true
                        wrapMode: Text.WrapAnywhere
                    }

                    Text {
                        Layout.fillWidth: true
                        text: "ينشئ التطبيق مجلد KafiaNet تلقائياً عند عدم وجوده. إذا كان مجلد الحلقة أو الفيلم موجوداً، يدمج الملفات داخله دون حذف الملفات الأخرى الموجودة."
                        color: "#77879D"
                        font.pixelSize: 10
                        wrapMode: Text.Wrap
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 128
                radius: 14
                color: "#101722"
                border.color: "#26394A"
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 8

                    Text {
                        text: "3. الهاتف المستهدف"
                        color: "#EAF0F8"
                        font.pixelSize: 15
                        font.bold: true
                    }

                    Text {
                        Layout.fillWidth: true
                        text: {
                            var rows = root.selectedAndroidRows()
                            if (rows.length === 0)
                                return "لا يوجد هاتف Android محدد. استخدم زر الأجهزة أعلى النافذة لتحديد الهاتف."
                            var names = []
                            for (var i = 0; i < rows.length; ++i)
                                names.push(String(rows[i].model || rows[i].name || rows[i].serial))
                            return "الهواتف المحددة (" + rows.length + "): " + names.join("، ")
                        }
                        color: root.selectedAndroidRows().length > 0 ? "#42D995" : "#E6B86A"
                        font.pixelSize: 11
                        wrapMode: Text.Wrap
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: root.hasSelectedUsb()
                        text: "أزل تحديد الفلاشات؛ نافذة الاستراحة تنسخ إلى هواتف Android فقط."
                        color: "#F0A36B"
                        font.pixelSize: 10
                        wrapMode: Text.Wrap
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 126
                radius: 14
                color: "#111B28"
                border.color: "#24513F"
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 10

                    Text {
                        Layout.fillWidth: true
                        text: root.statusText
                        color: "#D4DFEC"
                        font.pixelSize: 11
                        wrapMode: Text.Wrap
                    }

                    Button {
                        id: startButton
                        Layout.fillWidth: true
                        Layout.preferredHeight: 44
                        text: "نسخ إلى الهاتف داخل KafiaNet"
                        enabled: Boolean(appController)
                                 && root.sourcePath.length > 0
                                 && root.folderName.trim().length > 0
                                 && root.selectedAndroidRows().length > 0
                                 && !root.hasSelectedUsb()
                        onClicked: {
                            if (!appController)
                                return
                            var started = appController.startBreakCopy(
                                root.sourcePath,
                                root.folderName
                            )
                            if (started)
                                root.statusText = "بدأ النسخ. تابع التقدم أدناه؛ هذه العملية لا تدخل في عدّاد النسخ الناجح العادي."
                        }
                    }
                }
            }

            Text {
                text: "عمليات نافذة الاستراحة"
                color: "#EAF0F8"
                font.pixelSize: 15
                font.bold: true
            }

            ListView {
                id: breakOperationsList
                Layout.fillWidth: true
                Layout.preferredHeight: Math.max(100, Math.min(260, contentHeight))
                clip: true
                spacing: 8
                model: root.breakOperationRows()

                delegate: Rectangle {
                    required property var modelData
                    width: breakOperationsList.width
                    height: 92
                    radius: 10
                    color: "#101722"
                    border.color: "#28384C"
                    border.width: 1

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 5

                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: String(modelData.game || "مجلد الاستراحة")
                                      + " — " + String(modelData.model || modelData.serial || "")
                                color: "#DCE5F1"
                                font.pixelSize: 11
                                font.bold: true
                                elide: Text.ElideMiddle
                            }
                            Text {
                                text: String(modelData.percent || 0) + "%"
                                color: "#42D995"
                                font.pixelSize: 11
                                font.bold: true
                            }
                        }

                        ProgressBar {
                            Layout.fillWidth: true
                            from: 0
                            to: 100
                            value: Math.max(0, Math.min(100, Number(modelData.percent || 0)))
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: String(modelData.status || modelData.operation || "")
                                color: modelData.error ? "#F0A36B" : "#91A2B8"
                                font.pixelSize: 10
                                elide: Text.ElideRight
                            }
                            Button {
                                visible: !Boolean(modelData.completed)
                                text: "إلغاء"
                                onClicked: {
                                    if (appController)
                                        appController.cancelDevice(String(modelData.serial || ""))
                                }
                            }
                        }
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                text: "النسخ يستخدم ADB مع --sync: يضيف المحتوى إلى المجلد الموجود، ويتجاوز الملفات الموجودة الأحدث أو المطابقة، ولا يحذف ملفات الهاتف غير الموجودة في المصدر."
                color: "#73839A"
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

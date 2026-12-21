import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root

    property string selectedSerial: ""
    property string selectedDeviceName: ""
    property var logoutAction: null
    property bool compatibilityChecksEnabled: appController
                                              ? appController.getOemCompatibilityChecksEnabled()
                                              : false
    property string reportText: "فعّل الفحص ثم حدّد هاتفاً متصلاً واضغط «فحص الجهاز»."
    property bool autoScrollEnabled: appController
                                      ? appController.getDashboardAutoScrollEnabled() : true
    property string backupStatusText: "النسخة الاحتياطية تحفظ قاعدة الأجهزة وسجل النقل بصيغة JSON غير مشفّرة."
    property string backupMode: "export"

    function openDataBackupDialog(mode) {
        root.backupMode = mode === "import" ? "import" : "export"
        backupOperationPassword.text = ""
        backupOperationError.text = ""
        dataBackupPasswordDialog.open()
        Qt.callLater(function() { backupOperationPassword.forceActiveFocus() })
    }


    function runDeviceCheck() {
        if (!appController || !root.compatibilityChecksEnabled || !root.selectedSerial.length)
            return

        var result = appController.inspectDeviceCompatibility(root.selectedSerial)
        if (!result || !result.ok) {
            root.reportText = String(result && result.message
                                     ? result.message : "تعذر إكمال فحص الجهاز.")
            return
        }

        var lines = []
        lines.push("نتيجة الفحص الفعلي — قراءة فقط")
        lines.push("الشركة: " + String(result.manufacturer || "غير معروف"))
        lines.push("الموديل: " + String(result.model || "Android"))
        lines.push("Android: " + String(result.android_release || "؟")
                   + " (SDK " + String(result.android_sdk || "؟") + ")")
        lines.push("اتصال ADB: مصرح ومتصل")
        lines.push("هوية ADB shell: " + String(result.adb_identity_label || "غير معروفة"))
        lines.push("تفاصيل الهوية: " + String(result.adb_shell_identity || "غير متاحة"))
        lines.push("تطبيق Shizuku: "
                   + (result.shizuku_installed === true ? "مثبت"
                      : result.shizuku_installed === false ? "غير مثبت" : "تعذر التحقق"))
        lines.push("خادم Shizuku: "
                   + (result.shizuku_server_running === true
                      ? "تم رصد PID " + String(result.shizuku_server_pid || "")
                      : "لم يُرصد؛ لا يعني ذلك وحده أنه متوقف"))
        lines.push("KafiaNet Bridge: "
                   + (result.helper_installed === true ? "مثبت"
                      : result.helper_installed === false ? "غير مثبت" : "تعذر التحقق"))

        if (String(result.oem_setting_name || "").length) {
            lines.push("إعداد الشركة الموثق: " + String(result.oem_setting_name))
            lines.push(String(result.oem_setting_source || ""))
        } else {
            lines.push("إعداد خاص بالشركة: لا يوجد مفتاح Xiaomi/OnePlus ينطبق على الشركة التي اكتشفها ADB.")
        }
        lines.push(String(result.oem_setting_note || ""))
        lines.push("لم يتم تغيير أي إعداد، ولم تُكتب ملفات على الهاتف.")
        root.reportText = lines.join("\n")
    }

    Rectangle {
        anchors.fill: parent
        color: "#070910"
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 22
        spacing: 14

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "الإعدادات"
                color: "#F5F8FC"
                font.pixelSize: 22
                font.bold: true
            }
            Item { Layout.fillWidth: true }
            Text {
                text: "KAFIA NET CONTROL PRO"
                color: "#73859B"
                font.pixelSize: 10
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 148
            radius: 12
            color: "#101722"
            border.width: 1
            border.color: "#2B394B"

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 8

                Text {
                    text: "فحص توافق الشركات الحقيقي"
                    color: "#66E8C1"
                    font.pixelSize: 16
                    font.bold: true
                }

                Switch {
                    id: oemCompatibilitySwitch
                    objectName: "oemCompatibilitySwitch"
                    text: "تفعيل فحص توافق ADB / Shizuku"
                    checked: root.compatibilityChecksEnabled
                    onToggled: {
                        root.compatibilityChecksEnabled = checked
                        if (appController)
                            appController.setOemCompatibilityChecksEnabled(checked)
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: "يفحص الهاتف المتصل فعلياً: الشركة والموديل وإصدار Android وهوية ADB ووجود Shizuku وBridge. لا يحاكي MIUI أو OxygenOS/ColorOS، ولا يغيّر إعدادات الحماية أو يكتب على الهاتف."
                    color: "#AAB8C8"
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 92
            radius: 10
            color: "#0D141F"
            border.width: 1
            border.color: "#34465B"

            RowLayout {
                anchors.fill: parent
                anchors.margins: 14
                spacing: 12

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        text: "الهاتف المحدد"
                        color: "#9AAEC2"
                        font.pixelSize: 10
                    }
                    Text {
                        text: root.selectedDeviceName.length
                              ? root.selectedDeviceName + "  •  " + root.selectedSerial
                              : "لا يوجد هاتف محدد. اختر هاتفاً من قائمة الأجهزة أولاً."
                        color: "#E6EDF6"
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }
                }

                Button {
                    objectName: "runOemCompatibilityCheckButton"
                    text: "فحص الجهاز"
                    enabled: root.compatibilityChecksEnabled && root.selectedSerial.length > 0
                    onClicked: root.runDeviceCheck()
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 150
            radius: 10
            color: "#101722"
            border.width: 1
            border.color: "#2B394B"

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 12
                spacing: 5

                Text {
                    text: "مكتبة الألعاب والنسخ الاحتياطي"
                    color: "#66E8C1"
                    font.pixelSize: 14
                    font.bold: true
                }

                Switch {
                    id: autoScrollSwitch
                    objectName: "dashboardAutoScrollSwitch"
                    text: "التمرير التلقائي البطيء في مكتبة الألعاب"
                    checked: root.autoScrollEnabled
                    onToggled: {
                        if (appController
                                && appController.setDashboardAutoScrollEnabled(checked)) {
                            root.autoScrollEnabled = checked
                        } else {
                            checked = root.autoScrollEnabled
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Button {
                        objectName: "exportDeviceHistoryBackupButton"
                        Layout.fillWidth: true
                        text: "تصدير الأجهزة والسجل"
                        onClicked: root.openDataBackupDialog("export")
                    }
                    Button {
                        objectName: "importDeviceHistoryBackupButton"
                        Layout.fillWidth: true
                        text: "استيراد الأجهزة والسجل"
                        onClicked: root.openDataBackupDialog("import")
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: root.backupStatusText
                    color: "#94A7BC"
                    font.pixelSize: 9
                    wrapMode: Text.WordWrap
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 104
            radius: 10
            color: "#101722"
            border.width: 1
            border.color: "#2B394B"

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 12
                spacing: 5

                Text {
                    text: "حساب التطبيق والأمان"
                    color: "#66E8C1"
                    font.pixelSize: 14
                    font.bold: true
                }

                Text {
                    Layout.fillWidth: true
                    text: "سيبقى الدخول محفوظاً عند إغلاق التطبيق حتى تختار تسجيل الخروج."
                    color: "#AAB8C8"
                    font.pixelSize: 10
                    wrapMode: Text.WordWrap
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    Button {
                        objectName: "changeWindowPasswordButton"
                        Layout.fillWidth: true
                        text: "تغيير كلمة السر"
                        onClicked: {
                            currentPasswordField.text = ""
                            newPasswordField.text = ""
                            confirmNewPasswordField.text = ""
                            changePasswordError.visible = false
                            changeWindowPasswordDialog.open()
                        }
                    }

                    Button {
                        objectName: "logoutFromSettingsButton"
                        Layout.fillWidth: true
                        text: "تسجيل الخروج"
                        onClicked: confirmLogoutDialog.open()
                    }
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 180
            radius: 10
            color: "#0B111A"
            border.width: 1
            border.color: "#2A394C"

            ScrollView {
                anchors.fill: parent
                anchors.margins: 14
                clip: true
                Text {
                    width: parent.width
                    text: root.reportText
                    color: "#D5E1EF"
                    font.pixelSize: 12
                    font.family: "Consolas"
                    wrapMode: Text.WordWrap
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            Button {
                text: "توثيق Shizuku الرسمي"
                onClicked: Qt.openUrlExternally("https://shizuku.rikka.app/guide/setup/")
            }
            Button {
                text: "أدوات Android الرسمية"
                onClicked: Qt.openUrlExternally("https://developer.android.com/tools/releases/platform-tools")
            }
        }
    }

    Dialog {
        id: dataBackupPasswordDialog
        objectName: "dataBackupPasswordDialog"
        parent: Overlay.overlay
        modal: true
        focus: true
        closePolicy: Popup.NoAutoClose
        width: Math.min(430, root.width - 36)
        height: 290
        anchors.centerIn: Overlay.overlay
        standardButtons: Dialog.NoButton

        background: Rectangle {
            radius: 16
            color: "#101722"
            border.width: 1
            border.color: "#2C5870"
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 10

            Text {
                Layout.fillWidth: true
                text: root.backupMode === "export"
                      ? "تصدير قاعدة الأجهزة وسجل النقل"
                      : "استيراد قاعدة الأجهزة وسجل النقل"
                color: "#F5F8FC"
                font.pixelSize: 16
                font.bold: true
                wrapMode: Text.WordWrap
            }

            Text {
                Layout.fillWidth: true
                text: root.backupMode === "import"
                      ? "سيستبدل الاستيراد قاعدة الأجهزة المحفوظة وسجل النقل الحاليين. لن يغيّر كلمة مرور دخول التطبيق أو بقية إعداداته."
                      : "كلمة المرور مطلوبة لتنفيذ التصدير فقط. ملف JSON الناتج غير مشفّر."
                color: "#AAB8C8"
                font.pixelSize: 11
                wrapMode: Text.WordWrap
            }

            TextField {
                id: backupOperationPassword
                objectName: "dataBackupOperationPasswordField"
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: "كلمة مرور النسخ الاحتياطي"
                selectByMouse: true
                onAccepted: backupOperationRunButton.clicked()
            }

            Text {
                id: backupOperationError
                Layout.fillWidth: true
                visible: text.length > 0
                color: "#FF8B8B"
                font.pixelSize: 10
                wrapMode: Text.WordWrap
            }

            RowLayout {
                Layout.fillWidth: true
                Button {
                    Layout.fillWidth: true
                    text: "إلغاء"
                    onClicked: dataBackupPasswordDialog.close()
                }
                Button {
                    id: backupOperationRunButton
                    Layout.fillWidth: true
                    text: root.backupMode === "export" ? "تصدير" : "استيراد"
                    onClicked: {
                        if (!appController) {
                            backupOperationError.text = "محرك التطبيق غير متاح."
                            return
                        }
                        var password = backupOperationPassword.text
                        var ok = root.backupMode === "export"
                                 ? appController.exportDeviceHistoryBackup(password)
                                 : appController.importDeviceHistoryBackup(password)
                        if (ok) {
                            root.backupStatusText = root.backupMode === "export"
                                    ? "تم تصدير قاعدة الأجهزة وسجل النقل."
                                    : "تم استيراد قاعدة الأجهزة وسجل النقل."
                            backupOperationPassword.text = ""
                            dataBackupPasswordDialog.close()
                        } else {
                            backupOperationError.text = "لم تنجح العملية. تحقق من كلمة المرور أو اختر ملفاً صالحاً."
                        }
                    }
                }
            }
        }
    }

    Dialog {
        id: changeWindowPasswordDialog
        objectName: "changeWindowPasswordDialog"
        modal: true
        closePolicy: Popup.NoAutoClose
        width: Math.min(430, root.width - 36)
        height: Math.min(430, root.height - 32)
        anchors.centerIn: root
        standardButtons: Dialog.NoButton

        function submitPasswordChange() {
            if (newPasswordField.text.length < 6) {
                changePasswordError.text = "كلمة المرور الجديدة يجب أن تكون 6 أحرف أو أرقام على الأقل."
                changePasswordError.visible = true
                return false
            }
            if (newPasswordField.text !== confirmNewPasswordField.text) {
                changePasswordError.text = "تأكيد كلمة المرور غير مطابق."
                changePasswordError.visible = true
                return false
            }
            if (!appController
                    || !appController.changeWindowPassword(
                        currentPasswordField.text, newPasswordField.text)) {
                changePasswordError.text = "كلمة المرور الحالية غير صحيحة أو تعذر حفظ التغيير."
                changePasswordError.visible = true
                currentPasswordField.selectAll()
                currentPasswordField.forceActiveFocus()
                return false
            }
            changePasswordError.visible = false
            changeWindowPasswordDialog.close()
            return true
        }

        background: Rectangle {
            radius: 16
            color: "#101722"
            border.width: 1
            border.color: "#2C5870"
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 9

            Text {
                text: "تغيير كلمة سر التطبيق"
                color: "#F5F8FC"
                font.pixelSize: 17
                font.bold: true
            }

            TextField {
                id: currentPasswordField
                objectName: "currentWindowPasswordField"
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: "كلمة السر الحالية"
                onAccepted: newPasswordField.forceActiveFocus()
            }

            TextField {
                id: newPasswordField
                objectName: "newWindowPasswordField"
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: "كلمة السر الجديدة (6 أحرف أو أرقام على الأقل)"
                onAccepted: confirmNewPasswordField.forceActiveFocus()
            }

            TextField {
                id: confirmNewPasswordField
                objectName: "confirmWindowPasswordField"
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: "تأكيد كلمة السر الجديدة"
                onAccepted: changeWindowPasswordDialog.submitPasswordChange()
            }

            Text {
                id: changePasswordError
                Layout.fillWidth: true
                visible: false
                color: "#FF7777"
                font.pixelSize: 11
                wrapMode: Text.WordWrap
            }

            RowLayout {
                Layout.fillWidth: true
                Button {
                    Layout.fillWidth: true
                    text: "حفظ كلمة السر"
                    onClicked: changeWindowPasswordDialog.submitPasswordChange()
                }
                Button {
                    Layout.fillWidth: true
                    text: "إلغاء"
                    onClicked: changeWindowPasswordDialog.close()
                }
            }
        }
    }

    Dialog {
        id: confirmLogoutDialog
        objectName: "confirmLogoutDialog"
        modal: true
        width: Math.min(360, root.width - 36)
        anchors.centerIn: root
        standardButtons: Dialog.NoButton

        background: Rectangle {
            radius: 14
            color: "#101722"
            border.width: 1
            border.color: "#34465B"
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 12

            Text {
                Layout.fillWidth: true
                text: "هل تريد تسجيل الخروج؟ سيُطلب إدخال كلمة السر مرة أخرى."
                color: "#EAF1F8"
                font.pixelSize: 13
                wrapMode: Text.WordWrap
            }

            RowLayout {
                Layout.fillWidth: true
                Button {
                    Layout.fillWidth: true
                    text: "تسجيل الخروج"
                    onClicked: {
                        if (root.logoutAction && root.logoutAction())
                            confirmLogoutDialog.close()
                    }
                }
                Button {
                    Layout.fillWidth: true
                    text: "إلغاء"
                    onClicked: confirmLogoutDialog.close()
                }
            }
        }
    }
}

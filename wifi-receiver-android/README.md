# CN PlayHub WiFi Receiver — standalone test app

هذه نسخة تجريبية مستقلة لتجربة مستقبل الملفات على Android قبل ربطه ببرنامج CN PlayHub في Windows.

## ما الذي تنفذه النسخة 0.1.0؟

- خادم HTTP محلي على الهاتف عبر المنفذ TCP 43861.
- إعلان وجود الهاتف على الشبكة المحلية عبر Android NSD/mDNS بالخدمة _cnphrx._tcp.
- نقطة فحص عامة لا تعرض بيانات حساسة: GET /health.
- استقبال الملفات باستخدام POST /upload?name=...
- حماية الرفع برمز جلسة عشوائي جديد في كل مرة يتم فيها تشغيل الاستقبال.
- حفظ الملفات داخل مجلد التطبيق الخاص، والمسار الفعلي يعرضه التطبيق.

التطبيق لا يطلب USB debugging أو Wireless debugging أو Shizuku. ولا يتصل بمحرك ADB الحالي، ولا يكتب في مجلدات الألعاب المحمية.

## بناء APK على Windows

المتطلبات:
- Windows 10/11.
- Android Studio مع Android SDK Platform 36.
- JDK 17 أو أحدث. سكربت البناء يستخدم JBR المرفق مع Android Studio تلقائيًا إذا لم يكن JAVA_HOME مضبوطًا.
- اتصال إنترنت لأول مرة لتنزيل Gradle 8.13 ومكوّنات Android Gradle Plugin.

افتح PowerShell ثم نفّذ:

    cd D:\CNPlayHub-WiFiReceiver\wifi-receiver-android
    Set-ExecutionPolicy -Scope Process Bypass
    .\build-windows.ps1

ملف APK الناتج:

    app\build\outputs\apk\debug\app-debug.apk

أمر التثبيت على هاتف متصل عبر USB (لأغراض الاختبار فقط):

    & "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" install -r ".\app\build\outputs\apk\debug\app-debug.apk"

يمكن أيضًا نقل APK إلى الهاتف وتثبيته يدويًا.

## اختبار الاستقبال من Windows

1. افتح التطبيق على الهاتف واضغط «تشغيل الاستقبال».
2. تأكد أن الكمبيوتر والهاتف على نفس الشبكة المحلية، ثم انسخ عنوان IP ورمز الجلسة الظاهرين على شاشة الهاتف.
3. من مجلد المشروع على Windows شغّل:

    .\test-receiver-windows.ps1 -PhoneIp "192.168.1.50" -Token "ضع_رمز_الجلسة_هنا"

لاختبار ملف موجود على الكمبيوتر:

    .\test-receiver-windows.ps1 -PhoneIp "192.168.1.50" -Token "ضع_رمز_الجلسة_هنا" -FilePath "D:\Test\sample.bin"

بعد الرفع، يعرض التطبيق اسم الملف وحجمه. ويمكن فحص الملفات عبر GET /files مع ترويسة Authorization: Bearer SESSION_TOKEN.

## حدود الاختبار

- هذه نسخة اختبار لنقل الملفات إلى مجلد التطبيق فقط.
- الاتصال HTTP داخل الشبكة المحلية وليس TLS؛ استخدمها على شبكة موثوقة، وأوقف الاستقبال بعد الاختبار.
- لا توجد بعد واجهة Windows داخل CN PlayHub، ولا تنزيل APK تلقائي عبر QR، ولا اقتران تلقائي بجلسة النسخ.
- لا توجد صلاحية للكتابة إلى مجلدات الألعاب المحمية. سيتم بحث ذلك بشكل منفصل قبل دمج أي شيء مع محرك النقل.

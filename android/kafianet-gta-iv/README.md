# KafiaNet GTA IV — Private Storage Edition

هذا المشروع يضيف نسخة KafiaNet مستقلة من مشغّل Liberty Recompiled Android 0.5.9.3، ويتيح لتطبيق CN PlayHub على Windows نقل مصدري ISO وTitle Update 8 وتشغيل مثبّت اللعبة الداخلي.

## مصدر البناء المثبّت

- Upstream: https://github.com/vaduur/LibertyRecompAndroid
- Tag: `v0.5.9.3`
- Source commit: `e6a8b0a5a0092a94662066941fb1dce76f19cfcb`
- Official base APK SHA-256: `8444098e14fe22bf04e380a10a4e6c3c25bf731fc09c73deeae39dbecb41401d`
- SDL Android Java source commit: `0fb1177405bb4c35a6f0b7991744f98293ac27fc`

يطبّق CI ملف التصحيح `patches/kafianet-private-storage.patch` على المصدر المثبّت، ثم يستخدم المكتبات الأصلية وموارد اللعبة من APK المطوّر بعد التحقق من SHA-256. لا يعيد ترجمة محرك GTA IV الأصلي؛ بل يعيد بناء طبقة Android/Launcher المعدّلة فوق المكتبات الأصلية.

## مسارات البيانات

- اسم التطبيق: **KafiaNet GTA IV**.
- معرّف مستقل: `com.kafianet.libertyrecomp`، ولا يستبدل `com.libertyrecomp` الأصلي.
- جذر بيانات التطبيق واللعبة والحفظ والإعدادات والسجلات وShader Cache والتعريفات: `Context.getFilesDir()`.
- مسار اللعبة النهائي: `/data/user/0/com.kafianet.libertyrecomp/files/LibertyRecomp/game/`.
- مجلد المصادر المؤقتة: `/storage/emulated/0/Android/data/com.kafianet.libertyrecomp/files/install/`.
- ملف ISO وTitle Update 8 يبقيان في مجلد المصادر المؤقتة فقط؛ لا يُنسخان إلى مجلد اللعبة النهائي.

## التكامل مع CN PlayHub Windows

تضيف بطاقة `GTA IV` مساراً مستقلاً في محرك التثبيت:

1. يكتشف ملف ISO واحداً وحزمة Title Update 8 واحدة فقط من مجلد المصدر المحدد.
2. يفحص Android API وARM64 وAdreno والمساحة الحرة على الهاتف قبل نقل ISO.
3. إذا كان تطبيق KafiaNet غير مثبت، يثبت APK المضمّن. وإذا كان مثبتاً بالإصدار الصحيح، يستخدمه دون استبدال التطبيق أو بياناته. الإصدار المختلف يؤدي إلى إيقاف آمن.
4. يرسل ISO وTU8 إلى مجلد المصادر المؤقت باستخدام ADB ويتحقق من أحجام الملفات.
5. يشغّل واجهة KafiaNet GTA IV ويضغط زر Install بعد أن يؤكد التطبيق فحص المصدرين.
6. ينتظر تأكيد التطبيق نفسه أن GTA IV وTitle Update 8 أصبحا مثبتين في التخزين الخاص.
7. بعد النجاح فقط، يحذف ملفي المصدر المؤقتين المحددين؛ ولا يحذف أو يغيّر ملفات المصدر على الكمبيوتر.

لا يستخدم مسار GTA IV صلاحيات Shizuku لكتابة `/data/user/0`، ولا يكتب CN PlayHub مباشرة في التخزين الخاص. التطبيق نفسه هو من يستخرج اللعبة إلى `getFilesDir()`.

## فحص الجهاز والرسوميات

تُرفض الأجهزة التي لا تحقق Android 10/API 29 وARM64 وAdreno 6xx/7xx المعروفة. كما يشترط هامش مساحة احتياطياً. لوحة التطبيق تعرض الجهاز وSoC وGPU وABI والمساحة. `DriverBridge` يفحص Vulkan 1.2 قبل تحميل محرك اللعبة؛ اجتياز الفحص لا يضمن أداء اللعبة، ويلزم اختبار التشغيل الفعلي على الجهاز.

## حماية النسخ الأصلية

التطبيق يستخدم package ID منفصلاً. لا ينقل بيانات `com.libertyrecomp` القديمة ولا يحذفها. إذا كان تطبيق KafiaNet موجوداً بإصدار مختلف، يتوقف مسار التثبيت بدلاً من محاولة استبداله أو إزالة بياناته.

## البناء

يُبنى APK الخاص بـ KafiaNet داخل GitHub Actions ثم يُضمّن في مجلد `android_support` في حزمة Windows. لا يحتاج المستخدم إلى Android SDK أو Gradle على جهازه.

**ملاحظة:** APK يستخدم مفتاح Debug الخاص ببناء CI. لذلك لا يحدّث المثبّت تطبيقاً موجوداً بإصدار غير مطابق؛ يلزم إعداد مفتاح توقيع ثابت قبل اعتماد تحديثات Android المستقبلية.
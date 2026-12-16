# KafiaNet GTA IV — Private Storage Edition

هذا المشروع يضيف نسخة KafiaNet مستقلة من مشغّل Liberty Recompiled Android 0.5.9.3.

## مصدر البناء المثبّت

- Upstream: https://github.com/vaduur/LibertyRecompAndroid
- Tag: `v0.5.9.3`
- Source commit: `e6a8b0a5a0092a94662066941fb1dce76f19cfcb`
- Official base APK SHA-256: `8444098e14fe22bf04e380a10a4e6c3c25bf731fc09c73deeae39dbecb41401d`
- SDL Android Java source commit: `0fb1177405bb4c35a6f0b7991744f98293ac27fc`

يطبّق CI ملف التصحيح الموجود في `patches/kafianet-private-storage.patch` على نسخة المصدر المثبّتة، ثم يستخدم المكتبات الأصلية وموارد اللعبة من APK المطوّر بعد التحقق من SHA-256. لا يعيد ترجمة محرك GTA IV الأصلي؛ بل يعيد بناء طبقة Android/Launcher المعدّلة فوق المكتبات الأصلية.

## ما الذي تغيّر؟

- اسم التطبيق: **KafiaNet GTA IV**.
- معرّف مستقل: `com.kafianet.libertyrecomp`، حتى تبقى نسخة `com.libertyrecomp` الأصلية دون استبدال.
- بيانات اللعبة المثبتة والحفظ والإعدادات والسجلات وShader Cache وتعريفات الرسوميات تستخدم `Context.getFilesDir()`.
- جذر البيانات على الهاتف:
  `/data/user/0/com.kafianet.libertyrecomp/files/`
- ملفات اللعبة النهائية:
  `/data/user/0/com.kafianet.libertyrecomp/files/LibertyRecomp/game/`
- ملفات ISO وTitle Update 8 المصدرية تبقى خارج التخزين الخاص، في:
  `/storage/emulated/0/Android/data/com.kafianet.libertyrecomp/files/install/`
  أو تختارها من منتقي الملفات. لا يتم وضع ملف ISO داخل مجلد اللعبة النهائي.
- استيراد تعريف ZIP المخصص يتم من مجلد `files/drivers/` الخاص بالتطبيق.
- تظهر لوحة فحص الجهاز: الطراز، SoC، GPU المقروء من KGSL، ABI والمساحة المتاحة في التخزين الخاص.
- قبل تحميل محرك اللعبة، يفحص `DriverBridge` قابلية تشغيل تعريف Vulkan ويتطلب Vulkan 1.2. لا تعتبر لوحة الجهاز وحدها ضماناً للتوافق أو الأداء.

## التثبيت والبيانات القديمة

هذه نسخة تطبيق مستقلة؛ لا تنقل بيانات `com.libertyrecomp` القديمة تلقائياً ولا تلمسها. لن تُنشأ نسخة احتياطية تلقائية، ولن يُحذف التطبيق الأصلي أو بياناته ضمن بناء GitHub Actions. تثبيت KafiaNet يبدأ بمجلد بيانات خاص جديد؛ أعد اختيار ISO وTU8 لإجراء تثبيت جديد.

حذف التطبيق KafiaNet لاحقاً يحذف بياناته الداخلية. احتفظ بنسخة خارجية من ملفات الحفظ التي تريد الاحتفاظ بها.

## البناء

البناء يتم داخل GitHub Actions، وليس على كمبيوتر المستخدم.

Workflow:
`.github/workflows/kafianet-gta-iv-android.yml`

يُنشأ APK Release موقّع بمفتاح Debug الخاص بالبناء، ثم يتحقق من التوقيع ومعرّف الحزمة ويُرفع كـ Actions Artifact باسم `KafiaNet-GTA-IV-Android`.

**تنبيه:** حتى نجاح Action، لا يُعد APK جاهزاً للتثبيت. وبعد البناء يلزم اختبار التثبيت والتشغيل الفعلي على Note10+.

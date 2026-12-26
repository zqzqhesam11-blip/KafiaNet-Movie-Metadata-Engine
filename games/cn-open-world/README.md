# KafiaNet Open World — Al-Sunaynah, Sana'a

لعبة عالم مفتوح مستقلة ثلاثية الأبعاد من KafiaNet، وليست تعديلًا للعبة GTA أو حزمة تعتمد على ملفات Rockstar.

## محرك الرسوم

- **Godot 4.8** هو محرك المشروع القابل للبناء ضمن بيئة التطوير الحالية.
- محرر الكمبيوتر يستخدم **Forward+**، بينما APK أندرويد يستخدم **Mobile / Vulkan**، مع MSAA ‏2x وضغط خامات ETC2/ASTC.
- حزمة Android تستهدف ARM64 فقط، ومعرّفها `com.kafianet.cnopenworld`.
- هذا اختيار عملي لجودة عالية على الهاتف، وليس ادعاءً أن Godot هو أقوى محرك في السوق. محركات مثل Unreal Engine تتطلب محطة بناء أقوى بكثير من جهاز التطوير الحالي.

## العالم الحالي

- نطاق الاختبار الحالي قطره 600 متر (نصف قطر 300 متر) حول جامعة الناصر في السنينة، صنعاء. هذا نطاق عينة لمخطط شارع جامع الفتح، وليس ادعاءً بأنه يغطي حي السنينة كاملًا من شارع الخمسين إلى الستين.
- بصمات الطرق والمباني الأساسية تأتي من OpenStreetMap، مع حفظ معرّفات عناصر OSM والوسوم الأصلية.
- أثناء بناء اللعبة يُحمّل أحدث إصدار متاح من Overture Maps لأنواع building وbuilding_part وsegment، ثم تُربط البيانات ببصمات OSM بتداخل مكاني واضح. لا نستبدل حدود المبنى لمجرد وجود سجل قريب.
- تستخدم اللعبة ارتفاعات OSM الموسومة أولًا، ثم ارتفاعات Overture عند وجود تطابق. المباني التي لا تملك دليل ارتفاع تُعرض حاليًا كبصمة منخفضة فقط، ولا تُمنح طابقًا وهميًا.
- عندما تتوفر أجزاء BuildingPart بارتفاعات وارتفاعات بدء وتغطية هندسية كافية، تُرسم ككتل منفصلة على مستوياتها.
- لم تعد الواجهات غير المصوّرة تُملأ بنوافذ وشرفات ومظلات وأعمدة أو خزانات وألواح شمسية إجرائية؛ لا تُضاف هذه التفاصيل إلى نموذج مبنى إلا بعد توثيقها بمصدره.
- يفحص البناء صور الشوارع العامة في KartaView ويربط الإطارات القريبة بالمباني كمرجع بصري محتمل بحسب اتجاه التصوير والمسافة. الصور لا تُضمّن في APK تلقائيًا؛ يلزم فحص رخصة كل صورة ونسبتها قبل استخدامها.
- الشخصية: منظور ثالث، حركة ومشي وجري وقفز وكاميرا لمس.
- السيارة: قيادة أمامية وخلفية، توجيه وفرامل ودخول وخروج.
- واجهة لمس عربية مع أزرار قيادة وحركة.

## دقة المباني وحدودها

هذه خطوة نحو إعادة بناء موثقة، وليست ادعاءً بمطابقة 100% حاليًا. Overture يوفّر ارتفاعات وأجزاء لبعض المباني فقط، وقد تكون بقية السجلات مجرد بصمات ثنائية الأبعاد. كما قد لا تغطي صور الشوارع كل واجهة أو الشوارع الداخلية. لا يُوصف مبنى بأنه مطابق بصريًا إلا بعد توفر صور وقياسات كافية له. الوصول إلى المطابقة الكاملة يتطلب تصوير واجهات كل مبنى من زوايا متعددة أو مسح LiDAR/Photogrammetry مرخّص، ثم مراجعة النماذج مقابل الواقع.
## خط إعادة بناء السنينة القائم على المصادر — 0.5.0

- خامات PBR محايدة تُستخدم للكتل التي لها ارتفاع موثّق؛ المباني بلا ارتفاع تبقى بصمات منخفضة بلون محايد بدل اختراع شكل واجهة.
- مباني Overture ذات الأجزاء الكاملة وبيانات الارتفاع تُرسم كأجزاء منفصلة دون واجهات مولّدة.
- لا تُنشأ نوافذ أو أبواب أو شرفات أو مظلات أو حواجز أسطح أو معدات أسطح ما لم تُضف لها مراجع هندسية/بصرية موثقة.
- أُوقفت الأرصفة وخطوط المسارات العامة التي كانت تُرسم تلقائيًا؛ تُرسم الطرق بحسب وسم سطح OSM، بينما تبقى العروض غير الموسومة تقديرية ومعلّمة في سجل البناء.
- السماء والظلال ومحرك Vulkan Mobile وإعدادات الرسوم تبقى ضمن ملف الجودة العالي السابق.

## البناء

يتولى GitHub Actions:
1. اختبار محوّل بيانات OSM.
2. جلب شبكة الطرق ومضلعات المباني الحقيقية وتثبيتها داخل نسخة البناء.
3. استيراد مشروع Godot وتشغيل اختبار المشهد دون واجهة.
4. تصدير APK Android ARM64، وفحص الحزمة والتوقيع وحساب SHA-256.
5. نشر APK وبيانات الخريطة في Artifact باسم `CN-Open-World-Android-debug-<run>`.

ملف APK الناتج نسخة Debug للاختبار، وليس إصدار متجر نهائيًا. يجب قياس الأداء على هاتف فعلي قبل اعتماد إعدادات الرسوم العالية.

## الاختبارات المحلية

```bash
python -m unittest discover -s games/cn-open-world/tests -v
python games/cn-open-world/tools/fetch_osm_map.py --output games/cn-open-world/data/map_features.json --require-real-data
```

## ترخيص بيانات الخريطة

© OpenStreetMap contributors — Open Database License (ODbL 1.0):
https://www.openstreetmap.org/copyright


### Verified Al-Sunaynah project imagery (World Bank / UNOPS / PWP ESMP, 12 March 2023)

- PDF page 24 (viewer page index 23) contains exactly two photographs captioned for subproject **01-4-13411**, the branching street from Al-Siteen Road to Al-Fateh Mosque in Al-Sunaynah, Ma'een. The photographs are catalogued separately in `data/visual_sources_registry.json`.
- PDF page 15 (viewer page index 14) contains the aerial target-area plan for the same subproject and its 12-row survey/control schedule.
- The coordinate in the ESMP is a project location, not the camera position of either street photograph. Therefore the imagery audit reports both photos as contextual references and creates **zero per-building facade assignments** until camera location and viewing direction are verified.
- The following page includes photographs for other subprojects; those images are not used as Al-Sunaynah references.
- Neither the photos nor the aerial sheet is automatically copied into game textures or the APK. Rights review is required before reuse.

## Public local imagery and video evidence registry

The researched public-reference inventory is maintained at `data/visual_sources_registry.json`. It records the World Bank/UNOPS/PWP sanitation-project photographs for the branch street from 60th Street toward Al-Fateh Mosque, the 2012 Yemen Times Al-Sonaina photo essay, market and Street 12 photographs, and local video/property/project leads.

The build runs `tools/audit_local_visual_sources.py` and publishes `data/visual_source_audit.json` as an artifact. A neighborhood name, article caption, property-listing claim, market point or project coordinate is **not** treated as the camera position of a photograph. A frame can be linked to an individual OSM building only when its individual camera GPS, heading and horizontal field of view are verified. The current registry contains contextual references and place/project anchors, not per-frame camera poses, so it does not assert any individual building facade match.

Source URLs are research references only. Images and video frames are not copied into the repository or APK by this workflow. Obtain and record photo-specific reuse permission and attribution before baking images into textures or distributing them.

## Itemized visual observations — first evidence pass

The build now validates `data/sunaynah_visual_observations.json` as a separate, item-by-item evidence index. The initial index contains **16 contextual records**: the UNOPS/PWP aerial site plan and its two street photographs, the eight-photo Yemen Times 2012 essay, and five additional local press/property images. Three public video leads are listed separately as pending frame reviews, including a December 2024 title naming 50th Street in Al-Sunaynah.

The aerial plan is the report's page 15 and includes the published survey/control-point schedule; the two UNOPS street photographs appear on page 24. The descriptions record only what is visible and explicitly list what the source does not prove. The audit currently allows **zero individual-building assignments** from this collection because the photographs do not publish verified per-frame camera positions and headings. The videos are not yet frame-extracted.

This evidence pass does not change building geometry, bake source images into textures, or claim a 100% match. It creates a reproducible source-to-observation record so future measured frames can be linked to the correct OSM footprint without using an area label or a nearby landmark as a false camera position.


## ESMP survey-control points and aerial-plan registration

The World Bank/UNOPS/PWP ESMP page 15 publishes 12 Easting/Northing/elevation rows for subproject 01-4-13411. The raw values and row labels are preserved in `data/sunaynah_visual_observations.json`. The build converts them into candidate WGS84 points in `data/sunaynah_survey_control_points.geojson` and publishes a validation report.

The visible schedule does not state its UTM zone or datum. EPSG:32638 is a provisional hypothesis only: the transformed CP6 point is about 16 m from the ESMP's published project coordinate. This supports internal consistency but does not replace the original survey metadata. The 600 m study diameter contains all 12 candidate points. The aerial raster is **not georeferenced yet**: control-label pixel positions still need to be measured and fitted; the points are not camera locations or facade observations.

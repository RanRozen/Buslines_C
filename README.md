# דרך הבירה — Jerusalem Transit Routing & C-Engine Bus Sorting System

[קרא בעברית](#hebrew) | [Read in English](#english)

| Resource | Link |
| :--- | :--- |
| **GitHub Repository** | [GitHub repository link goes here] |
| **Project Presentation Video (2 min)** | [YouTube link goes here] |
| **Live Web App (Vercel)** | [Live Vercel deployment link goes here] |

---

<a id="hebrew"></a>
<div dir="rtl">

## דרך הבירה — מערכת תכנון מסלולים ומיון תחבורה ציבורית בירושלים (מנוע C)

> [!NOTE]
> פרויקט בונוס בקורס **אלגוריתמים מעשיים ב-C/C++ (67315)**, חורף 2026–2027 (האוניברסיטה העברית).  
> המערכת משלבת מנוע מיון מקורי ב-C99 (ללא שינוי בקובצי תרגיל 2), מעטפת Python (`ctypes`), המחשות זיכרון ומצביעים נפרדות, מטמון גיבוי ב-C (`libbuscache.so`), וממשק מפה אינטראקטיבי מלא בעברית (RTL) לכלל ירושלים כולל הרכבת הקלה (`כפיר`).

### תוכן עניינים (עברית)

- [סקירה כללית](#he-overview)
- [איפה המיון ומנוע ה-C באים לידי ביטוי?](#he-c-engine)
- [חלקי התרגיל (A, B, C) וכל הפיצ'רים במערכת](#he-features)
- [מבנה הפרויקט](#he-structure)
- [הרצה מקומית, המחשות CLI ופריסה ב-Vercel](#he-run-deploy)
- [בדיקות אוטומטיות וכיסוי (67 בדיקות)](#he-tests)

---

<a id="he-overview"></a>
### 1. סקירה כללית

האפליקציה מספקת חוויית ניווט בסגנון Moovit לכלל התחבורה הציבורית בירושלים — אוטובוסים והרכבת הקלה (`L1`, `L3`, `L4`) — על בסיס קובץ ה-GTFS הרשמי של משרד התחבורה (`jerusalem_transit.db`, בגודל `8.91 MB`) ועם גיבוי מובנה למסד נתונים מקומי של קמפוס גבעת רם (`jerusalem_givat_ram_transit.json`).

העיקרון ההנדסי המרכזי של הפרויקט הוא ש-**100% ממיון הקווים, התחנות והמסלולים המוצגים למשתמש מתבצע ישירות בספריית ה-C המקורית (`libbus.so`)**, בעוד שכבת ה-Python וה-JavaScript אינה מממשת מחדש אלגוריתמי מיון. בנוסף, במצב לא מקוון ובמצב שיבוש GPS, הנתונים נטענים ונקראים דרך ספריית המטמון בשפת C (`libbuscache.so`).

---

<a id="he-c-engine"></a>
### 2. איפה המיון ומנוע ה-C באים לידי ביטוי?

> [!IMPORTANT]
> **100% ממיון הנתונים המוצגים למשתמש רץ ב-C (`libbus.so`) — אפס מיון תוצאות ב-Python או ב-JavaScript.**  
> קובצי C המקוריים של תרגיל 2 (`sort_bus_lines.c`, `sort_bus_lines.h`, `main.c`) נשארו ללא כל שינוי. הגשר `bus_binding.py` מתרגם מבני `BusLine` בגודל `36` בתים אל הזיכרון של C ומריץ את `bus_quick_sort` ו-`bus_bubble_sort` ישירות.

| מסך / פיצ'ר במערכת | מה ממוין | פונקציית C המופעלת | ספריית C | פרטים טכניים |
| :--- | :--- | :--- | :--- | :--- |
| **טאב `קווים` (תצוגה מקובצת ושטוחה)** | בחירת כל התחנות הקרובות ברדיוס `500` מ' (עד 25 תחנות) + מיון הקווים לפי זמן (`DURATION`), מרחק (`DISTANCE`), תדירות (`FREQUENCY`) או שם קו (`NAME`) | `bus_quick_sort()` / `bus_bubble_sort()` | `libbus.so` | בתצוגה השטוחה מתבצע איחוד חכם (Smart Deduplication) לקו אחד לכל מספר קו, ואז מיון גלובלי ב-C לפי המרחק האמיתי לתחנה או המדד הנבחר. |
| **טאב `תחנה` (תחנה בודדת)** | מיון כל הקווים העוברים בתחנה הנבחרת לפי 4 קריטריונים + מיון תחנות לפי קרבה למשתמש | `bus_quick_sort()` / `bus_bubble_sort()` | `libbus.so` | `DURATION`, `DISTANCE` ו-`FREQUENCY` רצים ב-Quick Sort; `NAME` רץ ב-Bubble Sort (`strcmp`). |
| **טאב `מסלול` (תכנון מסלול דלת-לדלת)** | דירוג כל המסלולים המועמדים (ישירים + 1 החלפה + הליכה בלבד) לפי זמן כולל, מרחק הליכה או תדירות אפקטיבית | `bus_quick_sort()` | `libbus.so` | לאחר איחוד קווים שקולים (תדירות הרמונית) ופסילת פניות פרסה (Backtracking / U-Turn), כל המועמדים (עד 150) מועברים ל-C, ורק ה-Top 5 מוצגים (כולל הבטחת מסלול הליכה למרחק `< 1.5 ק"מ`). |
| **מצב `לא מקוון / שיבוש GPS`** | שמירת תמונת מצב היסטורית ב-`O(1)` במטמון C וקריאתה לפני מיון מחדש | `update_cache_from_network()`, `get_cached_buses()` + `bus_quick_sort()` / `bus_bubble_sort()` | `libbuscache.so` + `libbus.so` | עיכובים היסטוריים לפי מיקום התחנה במסלול (`תחילת מסלול` / `אמצע מסלול` / `סוף מסלול`), יום ושעה נטענים למאגר C קבוע (עד 64 רשומות) וממוינים מחדש ב-`libbus.so`. |
| **נרמול שמות קווים למנוע ה-C** | תאימות מלאה לקווים עם סיומת עברית ורכבת קלה מול הבדיקות הקשיחות ב-`bus_binding.py` | בדיקת `^[a-z0-9]{1,20}$` ב-`bus_binding.py` | `libbus.so` + `libbuscache.so` | נרמול דטרמיניסטי (`14א -> 14a`, `66א -> 66a`, `L1 -> 1`) ללא שינוי ב-C, תוך הצגת השמות המלאים (`14א`, `66א`, `L1`, `L3`, `L4`) בממשק. |

---

<a id="he-features"></a>
### 3. חלקי התרגיל (A, B, C) וכל הפיצ'רים במערכת

#### חלקי התרגיל המרכזיים
- **חלק A — חיבור Python ל-C (חובה):** עטיפת `ctypes` ב-`bus_binding.py` החושפת גם את `bus_quick_sort` וגם את `bus_bubble_sort` עם אימות טיפוסי C קשיח (`int` בגבולות 32-bit, דחיית `bool`/`float`, ושם קו ASCII באורך `< 21` בתים).
- **חלק B — המחשות זיכרון ומצביעים (בחירה):** שני כלי C99 עצמאיים (`visualize_bus_quick_sort.c` ו-`visualize_bus_bubble_sort.c` באריתמטיקת מצביעים בלבד) המציגים כתובות זיכרון מדומות (`0x1000 + k * 36`), קפיצות מצביעים, השוואות והחלפות בזיכרון ללא נגיעה בקוד המקורי.
- **חלק C — הרחבת בונוס (מערכת תחבורה מלאה לירושלים + מטמון C):**

#### כיסוי מלא של ירושלים (`jerusalem_transit.db`)
- נבנה בזרימה חסכונית בזיכרון (`build_jerusalem_db.py`) מקובץ ה-GTFS הרשמי של משרד התחבורה (`israel-public-transportation.zip`):
  - **2,920** תחנות פעילות בירושלים, מתוכן **118** תחנות רכבת קלה (`כפיר`).
  - **1,296** קווים (**7** מסלולי רכבת קלה: `L1`, `L3`, `L4`), **26,191** שיוכי תחנה-קו (`stop_lines`) עם תיוג `start` / `middle` / `end`, ו-**24,895** קשתות מסדרון (`corridor_edges`).
  - **1,295** גיאומטריות כביש ומסילה מפושטות מתוך `shapes.txt` בגודל מסד נתונים כולל של **`8.91 MB`** בלבד.

#### דיוק מפה, מסלולי הליכה אמיתיים, הנפשת מיון ו-UX מתקדם
- **מסלולים צמודי כביש ומסילה (`shapes.txt`):** פישוט Douglas-Peucker (`0.00015 deg`, דיוק ~15 מ') וחיתוך מקטע מדויק בין תחנת העלייה לתחנת הירידה עבור 5 המסלולים הסופיים בלבד — לשמירה על ביצועים מתחת לשנייה.
- **שבילי הליכה אמיתיים להולכי רגל (OSRM Foot Routing):** עבור המסלול הנבחר במפה, כל מקטע הליכה מצויר מיידית בקו מקווקו (0 מ"ש השהיה) ומשודרג במקביל למסלול מדרכות אמיתי דרך `routing.openstreetmap.de/routed-foot` עם Timeout של `2` שניות (`AbortController`). עד `50` מקטעי הליכה נשמרים ב-`localStorage` להצגה גם במצב לא מקוון, עם חזרה שקטה לקו מקווקו במקרה של ניתוק או Timeout.
- **מודל הנפשת מיון אינטראקטיבי ב-C + כפתור `"הנפשה"`:**
  - כפתור `"הנפשה"` בחלק העליון-שמאלי של הכותרת (`title="מנפיש את אלגוריתם המיון"`, ברירת מחדל כבוי באדום, פעיל בירוק) בצמוד לתגית מצב החיבור בשפת צבעים אחידה (ירוק למצב זמן אמת, אדום למצב לא מקוון).
  - כאשר `"הנפשה"` פעיל (ירוק), לחיצה על כל כפתור מיון (`זמן נסיעה`, `מרחק`, `תדירות`, `שם קו`) פותחת חלון מודלי המציג צעד-אחר-צעד את אלגוריתמי ה-C המדויקים מתוך `sort_bus_lines.c` — **Quick Sort** (`partition`, `pivot`, מצביעי `i` ו-`j`, טווח פעיל) או **Bubble Sort** (`strcmp`, `last`, `ptr`, `ptr+1`) — על הפריטים האמיתיים המוצגים על המסך, עם שליטת נגן/השהה, צעד קדימה/אחורה, הפעלה מחדש, מוני השוואות/החלפות ומחוון מהירות **`0.5x`–`4x`**. (כאשר `"הנפשה"` כבוי, המיון רץ ישירות ללא פתיחת חלון).
- **איחוד קווים שקולים ופסילת פניות פרסה (Backtracking / U-Turn):**
  - קווים חלופיים על אותן תחנות מתאחדים לאפשרות אחת (למשל `L3 / L4` או `66 / 66א`) עם זמן המתנה מינימלי ותדירות אפקטיבית הרמונית, כך שה-Top 5 מציגים 5 מסלולים שונים באמת.
  - הכללת שני הרציפים (צפון/דרום) של תחנת הרכבת הקלה הקרובה (`LIGHT_RAIL_SIBLING_RADIUS_M = 80m`) ופסילת החלפות שכוללות חזרה לתחנת המוצא (`120m`), פניית פרסה חדה (`cos < -0.5` הרחק מהיעד), או פינג-פונג מיותר בין רכבות קלות.
- **מפה נקייה, צבעי החלפה נפרדים וסנכרון מפה-כרטיס:** במצב `מסלול` מוסתרות תחנות הרקע הכלליות כדי להדגיש רק את המסלול הנבחר; מקטע ראשון בצהוב בוהק (`#FACC15`), מקטע שני בטורקיז (`#06B6D4`), שניהם מעל קו תיחום שחור (`#111827`), תחנות במסגרת שחורה, ותחנת החלפה מודגשת בעיגול לבן מוגדל.
- **כרטיסי קווים נקיים ובידוד כיווניות BiDi:**
  - סיכום מסלול מתומצת בעברית (`התחלה ← סוף`, כגון `הר הצופים ← גבעת רם` או `ת. מרכזית ← גבעת רם`) במקום שם המפעיל, עם הצגת המסלול המלא ושם המפעיל ב-Tooltip.
  - תגית זמן נסיעה עם אייקון מטרה ו-Tooltip `זמן לתחנה סופית`, הסרת תגיות מרחק כפולות, ובידוד `<bdi dir="ltr">` + Unicode LRI/PDI לכל מספר קו למניעת שיבושי כיווניות כמו `66א / 66` או `42א / 9`.

#### זמן אמת, מצב לא מקוון (PWA), שימור מיקום ואיתור GPS אמין
- **ספירה ירוקה מבוססת שעון ולו"ז GTFS:** חישוב הגעה קרובה דטרמיניסטי (`2'`, `עכשיו`) ללא קריאות רשת חיצוניות איטיות, כאשר התדירות (`תדירות: כל X דק'`) מופיעה ב-Tooltip במצב זמן אמת ובמקום הספירה במצב לא מקוון.
- **מתג דו-מצבי מאוחד (`זמן אמת` / `לא מקוון / שיבוש GPS`) + שימור מיקום:**
  - במעבר למצב `לא מקוון / שיבוש GPS`, אם המשתמש כבר הגדיר מיקום באמצעות GPS או נעיצה ידנית במפה — המיקום הנבחר נשמר במדויק (וחזרה לתחנה מרכזית `31.788481, 35.202605` מתבצעת רק כאשר לא נבחר מיקום אישי או בזיהוי שיבוש GPS מחוץ לגבולות ירושלים `31.68..31.86`, `35.10..35.30`).
  - כולל בורר יום וחלון זמן (`ראשון בבוקר` מול `שלישי בצהריים`), סנכרון מלא של תגית `"לא מקוון"`, תמיכת PWA לא מקוונת מלאה (`static/sw.js`, `static/manifest.json` עם מטמון App Shell, אריחי מפה ו-API), והיסטוריית Top 10 מסלולים המבוססת על מונה לחיצות (`route_history.json` + `localStorage`).
- **מיתוג ירושלמי (`דרך הבירה`) והדרכה אינטראקטיבית לביקור ראשון:** סמל ירושלים הרשמי (`static/Jerusalem_emblem.svg`), היסטוריית מסלולים נקייה בפורמט `<מקור> ← <יעד>` (שם תחנה/אזור קרוב או קואורדינטות, מונה לחיצות נקי וכפתור הסרה לכל מסלול), והדרכת Spotlight קצרה בת 4 שלבים ללא תלויות חיצוניות (נפתחת אוטומטית בביקור הראשון וניתנת להפעלה חוזרת מכפתור `?` בכותרת).
- **איתור GPS דו-שלבי + מניעת Cache במובייל:** בדיקת `window.isSecureContext`, ניסיון דיוק גבוה עם fallback אוטומטי ל-Wi-Fi/סלולר על שגיאות 2/3, הצגת קוד ושגיאה מדויקים, ו-cache-busting (`?v=<mtime>` + `Cache-Control: no-cache`) ל-Safari ו-Chrome במובייל.

---

<a id="he-structure"></a>
### 4. מבנה הפרויקט

| שכבה | קבצים | תפקיד |
| :--- | :--- | :--- |
| **שכבת C המקורית (תרגיל 2 — ללא שינוי)** | `sort_bus_lines.c`, `sort_bus_lines.h`, `test_bus_lines.c`, `test_bus_lines.h`, `main.c` | אלגוריתמי Quick Sort ו-Bubble Sort המקוריים ו-8 בדיקות C. |
| **חלק A — חיבור Python ל-C** | `bus_binding.py`, `test_bus_binding.py` | מעטפת `ctypes` ל-`libbus.so` + 26 בדיקות אוטומטיות. |
| **חלק B — המחשות מצביעים (C99)** | `visualize_bus_quick_sort.c`, `visualize_bus_bubble_sort.c` | עקיבת מצביעים וזיכרון חינוכית עצמאית ל-Quick Sort ול-Bubble Sort. |
| **חלק C — מטמון C ונתוני גבעת רם** | `bus_cache.c`, `bus_cache.h`, `cache_binding.py`, `jerusalem_givat_ram_transit.json`, `historical_transit_stats.json`, `generate_historical_stats.py` | מאגר מטמון C (עד 64 קווים), מסד הגיבוי של גבעת רם ופרופילים היסטוריים. |
| **חלק C — מסד ירושלים ומנוע ניתוב** | `build_jerusalem_db.py`, `transit_provider.py`, `route_engine.py`, `history_store.py` | בניית `jerusalem_transit.db` (עם `shapes.txt`), נרמול C, איחוד קווים, פסילת פרסות ומיון דרך `libbus.so`. |
| **חלק C — שרת Web, PWA וממשק מפה** | `web_app.py`, `templates/index.html`, `static/style.css`, `static/app.js`, `static/sw.js`, `static/manifest.json`, `static/Jerusalem_emblem.svg`, `requirements.txt`, `Dockerfile.vercel` | שרת Flask + ממשק עברי RTL (`דרך הבירה`) עם Leaflet/OSM, שבילי הליכה OSRM, מודל הנפשת מיון ב-C, הדרכה אינטראקטיבית ותמיכת PWA לא מקוונת. |
| **בדיקות אוטומטיות ו-CLI** | `test_web_routing.py`, `test_stage2_live_offline.py`, `test_jerusalem_db_and_realtime.py`, `simulate_routing.py`, `transit_loader.py` | 33 בדיקות אינטגרציה, ניתוב, לא מקוון, GTFS ו-BiDi + כלי הדמיה בשורת פקודה. |

---

<a id="he-run-deploy"></a>
### 5. הרצה מקומית, המחשות CLI ופריסה ב-Vercel

> [!WARNING]
> יש לקמפל את הספריות `libbus.so` ו-`libbuscache.so` בתיקיית השורש לפני הפעלת השרת או הבדיקות. כל קובצי ה-C מתקמפלים ללא אזהרות תחת דגלי C99 מחמירים (`-std=c99 -Wall -Wextra -Wvla`).

<div dir="ltr">

```powershell
# 1. Compile C99 shared libraries (Windows / GCC or Linux GCC)
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC sort_bus_lines.c -o libbus.so
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC bus_cache.c -o libbuscache.so

# 2. Install Python dependencies (Flask, Gunicorn)
pip install -r requirements.txt

# 3. (Optional) Build All-Jerusalem SQLite DB from official MoT GTFS zip (~8.91 MB)
python build_jerusalem_db.py

# 4. Run the web server locally
python web_app.py
# Open http://127.0.0.1:5000
```

</div>

#### המחשות מיון ומצביעים בשורת הפקודה (חלק B — CLI Sorting Visualizers)
לצד ההנפשה האינטראקטיבית בממשק ה-Web (`"הנפשה"`), הפרויקט כולל שני כלי CLI עצמאיים בשפת C99 המציגים כתובות זיכרון מדומות (`0x1000 + k * 36`), התקדמות מצביעים (`start`, `end`, `i`, `j`, `pivot` / `last`, `ptr`, `ptr + 1`), השוואות והחלפות בזיכרון ללא כל שינוי בקובצי תרגיל 2 המקוריים:

<div dir="ltr">

```powershell
# Quick Sort pointer & memory visualizer (Windows PowerShell)
gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_quick_sort.c -o visualize_bus_quick_sort.exe
.\visualize_bus_quick_sort.exe

# Bubble Sort pointer & memory visualizer (Windows PowerShell)
gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_bubble_sort.c -o visualize_bus_bubble_sort.exe
.\visualize_bus_bubble_sort.exe

# Linux / macOS equivalents:
# gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_quick_sort.c -o visualize_bus_quick_sort && ./visualize_bus_quick_sort
# gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_bubble_sort.c -o visualize_bus_bubble_sort && ./visualize_bus_bubble_sort

# Native Exercise 2 C test suite
gcc -std=c99 -Wall -Wextra -Wvla main.c sort_bus_lines.c test_bus_lines.c -o sort_lines.exe
"3`n68,120,24,8`n9,180,18,12`n14,180,22,10" | .\sort_lines.exe test
```

</div>

#### פריסה בענן (Vercel Container / `Dockerfile.vercel`)
מאחר שהמערכת מריצה ספריות C מקומפלות (`libbus.so` ו-`libbuscache.so`) מעל Linux, הפריסה מתבצעת באמצעות Container מבוסס Multi-Stage `Dockerfile.vercel`:
1. **שלב Builder:** קימפול `sort_bus_lines.c` ל-`libbus.so` ו-`bus_cache.c` ל-`libbuscache.so` עם `gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC`, והתקנת תלויות Python.
2. **שלב Runtime:** אימג' Python רזה הכולל את הספריות המקומפלות, האפליקציה (`web_app.py`), ומסד הנתונים `jerusalem_transit.db` (עם נפילה בטוחה ל-`jerusalem_givat_ram_transit.json`), מוגש מעל HTTPS מלא המאפשר הפעלת GPS ישירה במובייל (Safari / Chrome).

---

<a id="he-tests"></a>
### 6. בדיקות אוטומטיות וכיסוי (67 בדיקות עוברות)

| חבילת בדיקות | כמות | מה נבדק |
| :--- | :---: | :--- |
| `test_bus_binding.py` | **26** | `quick_sort` (`DISTANCE`, `DURATION`, `FREQUENCY`), `bubble_sort` (`NAME`), מקרי קצה, גלישת 32-bit, ולידציית `[a-z0-9]` ודחיית `bool`/`float`. |
| `test_web_routing.py` | **12** | Haversine, 4 מיוני C ב-`תחנה` וב-`קווים` (רדיוס 500 מ'), איחוד חכם בתצוגה השטוחה, סינון תחנות, Top 5, הבטחת מסלול הליכה `< 1.5 ק"מ`, PWA `/sw.js`, וכפתור/מודל `"הנפשה"` (`0.5x–4x`). |
| `test_stage2_live_offline.py` | **8** | פיזיקת עיכובים `start`/`middle`/`end`, טעינת `libbuscache.so` ללא דריסה, היסטוריית מסלולים, וזיהוי שיבוש GPS מחוץ לירושלים. |
| `test_jerusalem_db_and_realtime.py` | **13** | ספירת GTFS מבוססת שעון, נרמול עברית ל-C, `L1`/`L3`/`L4`, איחוד חלופות ותדירות הרמונית, קיצורי שמות בעברית, `shapes.txt` + Douglas-Peucker, בידוד BiDi (`66א / 66`, `42א / 9`), מניעת פניות פרסה + רציפי רכבת קלה מקבילים, והיסטוריית Top 10 מבוססת לחיצות + תגית לא מקוון. |
| `main.c` (`sort_lines.exe test`) | **8** | בדיקות C מקוריות לאימות סדר ושימור איברים (`is_equal`) בכל 4 המיונים. |
| **סה"כ** | **67** | **67 / 67 בדיקות עוברות (59 Python + 8 C)** |

<div dir="ltr">

```powershell
python test_bus_binding.py
python test_web_routing.py
python test_stage2_live_offline.py
python test_jerusalem_db_and_realtime.py
```

</div>

</div>

---

<a id="english"></a>

## דרך הבירה — Jerusalem Transit Routing & C-Engine Bus Sorting System (English)

> [!NOTE]
> Bonus Project for **Practical Algorithms in C/C++ (67315)**, Winter 2026–2027 (Hebrew University of Jerusalem).  
> Combines the unmodified Exercise 2 C99 sorting library (`libbus.so`), Python `ctypes` bindings, standalone C99 pointer/memory visualizations, a C-level offline backup cache (`libbuscache.so`), and a full Hebrew RTL Moovit-style interactive web map covering all of Jerusalem including the Light Rail (`Cfir`).

### Table of Contents (English)

- [Overview](#en-overview)
- [Where C Sorting & Caching Are Used](#en-c-engine)
- [Exercise Parts (A, B, C) & All System Features](#en-features)
- [Project Structure](#en-structure)
- [Local Setup, CLI Sorting Visualizers & Vercel Deployment](#en-run-deploy)
- [Automated Test Suite & Coverage (67 Tests)](#en-tests)

---

<a id="en-overview"></a>
### 1. Overview

This application delivers a Moovit-style transit explorer and door-to-door route planner for all Jerusalem bus lines and Light Rail lines (`L1`, `L3`, `L4`), built directly from the official Israeli Ministry of Transport GTFS feed (`jerusalem_transit.db`, `8.91 MB`) with automatic fallback to the Givat Ram campus JSON dataset (`jerusalem_givat_ram_transit.json`).

The core architectural invariant is that **100% of user-facing sorting runs natively inside the untouched Exercise 2 C library (`libbus.so`)** — no sorting of displayed lines, stops, or routes is rewritten in Python or JavaScript. In Offline / GPS Disruption mode, historical snapshots are stored in and retrieved from the C in-memory cache (`libbuscache.so`) before being sorted by `libbus.so`.

---

<a id="en-c-engine"></a>
### 2. Where C Sorting & Caching Are Used

> [!IMPORTANT]
> **100% of displayed sorting executes in compiled C99 (`libbus.so`) — zero Python/JS sorting of user results.**  
> Original Exercise 2 files (`sort_bus_lines.c`, `sort_bus_lines.h`, `main.c`) remain completely untouched. `bus_binding.py` marshals 36-byte `BusLine` structs across `ctypes` to invoke `bus_quick_sort` and `bus_bubble_sort` natively.

| UI Feature / Mode | What Is Ranked | C Function Executed | C Library | Implementation Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`קווים` Tab (500 m Nearby Stops — Grouped & Flat)** | Selects all stops within `500 m` (up to 25 stops) by Haversine distance + sorts lines by `DURATION`, `DISTANCE`, `FREQUENCY`, or `NAME` | `bus_quick_sort()` / `bus_bubble_sort()` | `libbus.so` | Flat view applies sort-aware smart deduplication (1 entry per unique bus/Light Rail line) and ranks globally in C using real walking distance on `DISTANCE`. |
| **`תחנה` Tab (Single Stop Explorer)** | Ranks all bus & Light Rail lines at any selected Jerusalem stop across all 4 criteria + ranks viewport stops by proximity | `bus_quick_sort()` / `bus_bubble_sort()` | `libbus.so` | Numeric criteria (`DURATION`, `DISTANCE`, `FREQUENCY`) use Quick Sort; `NAME` uses Bubble Sort (`strcmp`). |
| **`מסלול` Tab (Door-to-Door Route Planner)** | Ranks direct, 1-transfer, and walking-only candidates by total chained duration, total walking meters, or effective bottleneck frequency | `bus_quick_sort()` | `libbus.so` | After equivalent-line merging (harmonic headway) and backtracking/U-turn filtering, up to 150 candidates are passed to C `bus_quick_sort()`; Top 5 are displayed (with a guaranteed walking-only option when direct distance `< 1.5 km`). |
| **Unified `לא מקוון / שיבוש GPS` Mode** | Hydrates and reads back O(1) historical stop/line delay profiles from C memory before C re-sorting | `update_cache_from_network()`, `get_cached_buses()` + `bus_quick_sort()` / `bus_bubble_sort()` | `libbuscache.so` + `libbus.so` | Computes O(1) `start`/`middle`/`end` cumulative boarding delays by day & time window, stores stop-qualified snapshots (<= 64 entries) in `libbuscache.so`, and re-sorts in `libbus.so`. |
| **Deterministic C-Safe Line Normalization** | Bridges real Hebrew GTFS line names (`14א`, `66א`) and Light Rail (`L1`/`L3`/`L4`) into strict C validation without modifying Ex2 C code | `^[a-z0-9]{1,20}$` validation in `bus_binding.py` | `libbus.so` + `libbuscache.so` | Deterministic transliteration (`14א -> 14a`, `66א -> 66a`, `L1 -> 1`) for C structs while preserving original Hebrew/Light Rail display names in the UI. |

---

<a id="en-features"></a>
### 3. Exercise Parts (A, B, C) & All System Features

#### Mandatory & Elective Course Deliverables
- **Part A — Python `ctypes` Bindings (Mandatory):** `bus_binding.py` exposes both `quick_sort` (`DISTANCE`, `DURATION`, `FREQUENCY`) and `bubble_sort` (`NAME`) with explicit `argtypes`/`restype`, 36-byte `BusLine` struct alignment, strict 32-bit signed C `int` checks (rejecting `bool`/`float`), and strict `[a-z0-9]` (`< 21` bytes) name validation.
- **Part B — Standalone Memory Pointer Visualizations (Elective):** `visualize_bus_quick_sort.c` and `visualize_bus_bubble_sort.c` (pointer arithmetic only, zero `[]` subscripting in sort loops) trace simulated addresses (`0x1000 + k * 36`), pointer strides, comparisons, swaps, and `NULL`/empty guards without modifying original Exercise 2 code.
- **Part C — Bonus Extension (All-Jerusalem Web Map, Routing & Offline C Cache):**

#### All-Jerusalem GTFS Database (`jerusalem_transit.db`)
- Built via low-RAM streaming (`build_jerusalem_db.py`) from the official Ministry of Transport GTFS archive (`israel-public-transportation.zip`):
  - **2,920** active Jerusalem stops, including **118** Light Rail stations (`Cfir`).
  - **1,296** routes (**7** Light Rail routes displayed cleanly as `L1`, `L3`, `L4`), **26,191** `stop_lines` entries tagged with `route_position` (`start`/`middle`/`end`), and **24,895** `corridor_edges`.
  - **1,295** road- and rail-following GTFS shapes extracted from `shapes.txt` — total database size is **`8.91 MB`**.

#### Map Accuracy, Real Pedestrian Paths, Interactive C Sort Visualizer & UI Polish
- **Road-Hugging GTFS Shapes (`shapes.txt`):** Iterative Douglas-Peucker simplification (`0.00015 deg`, ~15 m tolerance) with forward boarding-to-alighting polyline slicing applied exclusively to the final Top 5 routes after C sorting (preserving sub-second routing).
- **Real Pedestrian Walking Paths (OSRM Foot Routing):** For the selected route on the map, each walking leg renders immediately as a dashed line (0 ms delay) and asynchronously upgrades to real sidewalk geometry via `routing.openstreetmap.de/routed-foot` with a `2`-second `AbortController` timeout. Up to `50` pedestrian legs are cached in `localStorage` for offline rendering, with a silent dashed-line fallback on timeout or offline state.
- **Interactive C Sorting Animation Modal & `"הנפשה"` Toggle:**
  - Top-left `"הנפשה"` toggle button (`title="מנפיש את אלגוריתם המיון"`, default OFF/Red, toggles ON/Green, fixed label text) paired with unified Green (Live) / Red (Offline) connection status badge colors.
  - When `"הנפשה"` is ON (Green), clicking any sort button (`DURATION`, `DISTANCE`, `FREQUENCY`, `NAME`) opens a centered modal animating step-by-step the exact `sort_bus_lines.c` algorithms — **Quick Sort** (`partition`, `pivot`, `i`, `j`, active range) or **Bubble Sort** (`strcmp`, `last`, `ptr`, `ptr+1`) — over the actual routes/lines currently on screen, with Play/Pause, Step Backward/Forward, Replay, live comparison/swap counters, and a **`0.5x`–`4x` speed slider**. When OFF (Red), sorting executes normally with no modal.
- **Equivalent Alternative Merging & Backtracking / U-Turn Prevention:**
  - Merges alternative lines sharing identical stop pairs into single combined options (e.g., `L3 / L4`, `66 / 66א`, capped at 4 displayed lines with `+N`) using minimum wait time and harmonic combined headway `max(1, round(1 / sum(1 / f_i)))`.
  - Automatically includes opposite-direction sibling Light Rail platforms (`LIGHT_RAIL_SIBLING_RADIUS_M = 80 m`) and rejects 1-transfer candidates that revisit origin stops (`120 m`), overshoot the destination, execute > 120° U-turns away from the destination (`cos < -0.5`), or ping-pong redundantly on the same Light Rail track.
- **Decluttered Map, Distinct Transfer Leg Colors & Card-to-Map Sync:** Route mode hides unrelated background transit stops so the selected route pops cleanly; Leg 1 renders in bright yellow (`#FACC15`) and Leg 2 in vivid cyan (`#06B6D4`), both over `#111827` dark casing with color-matched black-ringed station markers and a highlighted white-filled transfer station marker.
- **Compact Line Cards & Per-Token BiDi Isolation:**
  - Displays concise Hebrew origin-to-destination route summaries (`התחלה ← סוף`, e.g., `הר הצופים ← גבעת רם`, `ת. מרכזית ← גבעת רם`) next to each line badge instead of the operator name, placing the full untruncated route and operator inside the hover tooltip.
  - Adds a target/bullseye icon on duration badges with tooltip `זמן לתחנה סופית`, removes redundant line-level distance pills, and isolates every merged line token with `<bdi dir="ltr">` + Unicode LRI/PDI so mixed Hebrew/numeric labels like `66א / 66` and `42א / 9` never scramble visually.

#### Live Clock Countdown, Unified Offline/PWA Mode, Location Preservation & 2-Stage Geolocation
- **Clock-Based Green Live Countdown:** Deterministic GTFS headway countdown (`2'`, `עכשיו`) with zero slow external HTTP calls; frequency (`תדירות: כל X דק'`) appears on hover in Live mode and replaces the green badge in Offline mode.
- **Unified 2-State Mode Control (`זמן אמת` | `לא מקוון / שיבוש GPS`) + Location Preservation:**
  - Switching to `לא מקוון / שיבוש GPS` preserves the user's active GPS or manually pinned map location instead of resetting it (falling back to Central Station Light Rail `31.788481, 35.202605` only when no custom/GPS location has been set yet or when actual GPS coordinates fall outside the Jerusalem bounding box `31.68..31.86`, `35.10..35.30`).
  - Includes an inline day/time-window selector (`ראשון בבוקר` vs. `שלישי בצהריים`), always-synced `"לא מקוון"` status badge, true offline PWA Service Worker support (`static/sw.js`, `static/manifest.json` caching App Shell, map tiles, and API responses), and a click-counter Top 10 route history (`route_history.json` + `localStorage`).
- **"Derech HaBira" (`דרך הבירה`) Branding, Clean Route History & First-Visit Guided Tour:** Uses the official Jerusalem emblem SVG (`static/Jerusalem_emblem.svg`), clean `<Origin> ← <Destination>` Route History entries (nearby stop/area name or coordinates, plain click count, and per-item remove button), and a zero-dependency 4-step RTL spotlight tour that runs automatically once on first visit and can be replayed anytime via the `?` header button.
- **2-Stage Mobile Geolocation & Cache-Busting:** Checks `window.isSecureContext`, attempts high-accuracy GPS (`maximumAge: 30s`) with automatic Wi-Fi/network fallback on error codes 2/3, reports exact diagnostic error codes, and appends mtime-based `?v=` query strings plus `Cache-Control: no-cache` headers for reliable mobile Safari/Chrome updates.

---

<a id="en-structure"></a>
### 4. Project Structure

| Layer | Files | Responsibility |
| :--- | :--- | :--- |
| **Base C Layer (Ex2 — Unmodified)** | `sort_bus_lines.c`, `sort_bus_lines.h`, `test_bus_lines.c`, `test_bus_lines.h`, `main.c` | Original Exercise 2 Quick Sort, Bubble Sort, and 8 native C tests. |
| **Part A — Python C Bindings** | `bus_binding.py`, `test_bus_binding.py` | Strict `ctypes` wrapper for `libbus.so` + 26 automated unit tests. |
| **Part B — Pointer Visualizations** | `visualize_bus_quick_sort.c`, `visualize_bus_bubble_sort.c` | Standalone C99 memory/pointer traces for Quick Sort and Bubble Sort. |
| **Part C — C Cache & Givat Ram Data** | `bus_cache.c`, `bus_cache.h`, `cache_binding.py`, `jerusalem_givat_ram_transit.json`, `historical_transit_stats.json`, `generate_historical_stats.py` | 64-entry C snapshot cache (`libbuscache.so`), fallback Givat Ram GTFS JSON, and historical profile generator. |
| **Part C — All-Jerusalem DB & Routing** | `build_jerusalem_db.py`, `transit_provider.py`, `route_engine.py`, `history_store.py` | Streaming MoT GTFS builder (`shapes.txt`, `canonical_trips`), C normalization, equivalent-line merging, U-turn filtering, and C sorting orchestration. |
| **Part C — Flask Server, PWA & Web UI** | `web_app.py`, `templates/index.html`, `static/style.css`, `static/app.js`, `static/sw.js`, `static/manifest.json`, `static/Jerusalem_emblem.svg`, `requirements.txt`, `Dockerfile.vercel` | Flask REST API + 3-tab Hebrew RTL Leaflet/OSM UI (`דרך הבירה`), OSRM pedestrian routing, C sort visualizer modal, 4-step guided tour, and PWA offline support. |
| **Automated Tests & CLI Tools** | `test_web_routing.py`, `test_stage2_live_offline.py`, `test_jerusalem_db_and_realtime.py`, `simulate_routing.py`, `transit_loader.py` | 33 routing, offline, GTFS, shape, BiDi, history, and regression tests + CLI utilities. |

---

<a id="en-run-deploy"></a>
### 5. Local Setup, CLI Sorting Visualizers & Vercel Deployment

> [!WARNING]
> Both C shared libraries (`libbus.so` and `libbuscache.so`) must be compiled in the project root before starting `web_app.py` or running Python tests. All C sources compile cleanly with zero warnings under `-std=c99 -Wall -Wextra -Wvla`.

```powershell
# 1. Compile C99 shared libraries (Windows / GCC or Linux GCC)
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC sort_bus_lines.c -o libbus.so
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC bus_cache.c -o libbuscache.so

# 2. Install Python dependencies (Flask, Gunicorn)
pip install -r requirements.txt

# 3. (Optional) Rebuild All-Jerusalem SQLite DB from official MoT GTFS zip (~8.91 MB)
python build_jerusalem_db.py

# 4. Launch local Flask web server
python web_app.py
# Visit http://127.0.0.1:5000
```

#### CLI Sorting Visualizers (Part B — Standalone C99 Memory & Pointer Traces)
In addition to the browser's interactive `"הנפשה"` modal, two standalone C99 CLI visualizers demonstrate pointer arithmetic (`0x1000 + k * 36` simulated addresses, pointer positions, comparisons, swaps, and edge-case guards) without modifying any original Exercise 2 files:

```powershell
# Quick Sort pointer & memory visualizer (Windows PowerShell)
gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_quick_sort.c -o visualize_bus_quick_sort.exe
.\visualize_bus_quick_sort.exe

# Bubble Sort pointer & memory visualizer (Windows PowerShell)
gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_bubble_sort.c -o visualize_bus_bubble_sort.exe
.\visualize_bus_bubble_sort.exe

# Linux / macOS equivalents:
# gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_quick_sort.c -o visualize_bus_quick_sort && ./visualize_bus_quick_sort
# gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_bubble_sort.c -o visualize_bus_bubble_sort && ./visualize_bus_bubble_sort

# Exercise 2 native C test suite
gcc -std=c99 -Wall -Wextra -Wvla main.c sort_bus_lines.c test_bus_lines.c -o sort_lines.exe
"3`n68,120,24,8`n9,180,18,12`n14,180,22,10" | .\sort_lines.exe test
```

#### Cloud Deployment (Vercel Container / `Dockerfile.vercel`)
Because the backend executes natively compiled C99 shared libraries (`libbus.so` and `libbuscache.so`), cloud deployment uses a multi-stage Linux container (`Dockerfile.vercel`):
1. **Builder Stage:** Compiles `sort_bus_lines.c -> libbus.so` and `bus_cache.c -> libbuscache.so` with `gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC` and installs Python runtime dependencies.
2. **Runtime Stage:** Slim Python image bundling the compiled `.so` libraries, Flask application (`web_app.py`), and `jerusalem_transit.db` (with automatic fallback to `jerusalem_givat_ram_transit.json`), served over HTTPS so browser geolocation works natively on mobile Safari and Chrome.

---

<a id="en-tests"></a>
### 6. Automated Test Suite & Coverage (67 Passing Tests)

| Test Suite | Tests | Verified Coverage |
| :--- | :---: | :--- |
| `test_bus_binding.py` | **26** | `quick_sort` (`DISTANCE`, `DURATION`, `FREQUENCY`), `bubble_sort` (`NAME`), structural edge cases, 32-bit C `int` bounds, `[a-z0-9]` validation, `bool`/`float` rejection. |
| `test_web_routing.py` | **12** | Haversine proximity, all 4 C sorts in `תחנה`/`קווים` (500 m radius), flat smart deduplication & chip toggling, Top 5 limit, `< 1.5 km` walking-only guarantee, PWA `/sw.js`, `"הנפשה"` toggle & animation modal (`0.5x–4x`). |
| `test_stage2_live_offline.py` | **8** | `start`/`middle`/`end` cumulative delay physics, safe `libbuscache.so` single-buffer hydration, route history persistence/dedup/cap, Jerusalem bounding-box GPS disruption fallback. |
| `test_jerusalem_db_and_realtime.py` | **13** | Clock-based GTFS countdown (`16:13` + `freq=15 -> 2'`), Hebrew-to-C normalization, `L1`/`L3`/`L4` formatting, equivalent-line merging & harmonic headway, Hebrew route summary abbreviations, `shapes.txt` Douglas-Peucker slicing, per-token BiDi isolation (`66א / 66`, `42א / 9`), sibling Light Rail / U-turn backtracking regression, and click-counter Top 10 history + offline status badge. |
| `main.c` (`sort_lines.exe test`) | **8** | Native Exercise 2 C order & multiset preservation (`is_equal`) checks across all 4 sort modes. |
| **Total** | **67** | **67 / 67 passing (59 Python + 8 native C)** |

```powershell
python test_bus_binding.py
python test_web_routing.py
python test_stage2_live_offline.py
python test_jerusalem_db_and_realtime.py
```

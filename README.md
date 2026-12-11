# דרך הבירה — Jerusalem Transit Routing & C-Engine Bus Sorting System

[קרא בעברית](#hebrew) | [Read in English](#english)

| Resource / קישור | Link |
| :--- | :--- |
| **Live Web App (Vercel)** | https://buslines-878xsmq27-ranrozen.vercel.app/ |
| **GitHub Repository** | https://github.com/RanRozen/Buslines_C/tree/main |
| **Demo Video (YouTube)** | **[קישור לסרטון YouTube — יתווסף לפני הגשה]** / **[YouTube Demo Video — link to be added]** |

---

<a id="hebrew"></a>
<div dir="rtl">

## דרך הבירה — מערכת תכנון מסלולים ומיון תחבורה ציבורית בירושלים (מנוע C)

> **רקע:** פרויקט בונוס בקורס **אלגוריתמים מעשיים ב-C/C++ (67315)**, חורף 2026–2027 (האוניברסיטה העברית).  
> המערכת משלבת את מנוע המיון המקורי ב-C99 (ללא כל שינוי בקובצי תרגיל 2), מעטפת Python (`ctypes`), המחשות זיכרון ומצביעים עצמאיות (Quick Sort ו-Bubble Sort), מטמון גיבוי ב-C (`libbuscache.so`), ואפליקציית PWA אינטראקטיבית מלאה בעברית (RTL) לכלל ירושלים כולל הרכבת הקלה (`כפיר`).

### תוכן עניינים (עברית)

- [סקירה כללית וארכיטקטורה](#he-overview)
- [איפה המיון ומנוע ה-C באים לידי ביטוי?](#he-c-engine)
- [חלקי התרגיל (A, B, C) וההרחבות במערכת](#he-features)
- [מבנה הפרויקט](#he-structure)
- [הרצה מקומית, המחשות CLI ופריסה ב-Vercel](#he-run-deploy)
- [בדיקות אוטומטיות וכיסוי (67 בדיקות)](#he-tests)

---

<a id="he-overview"></a>
### 1. סקירה כללית וארכיטקטורה

האפליקציה **דרך הבירה** מספקת חוויית ניווט בסגנון Moovit לכלל התחבורה הציבורית בירושלים — אוטובוסים והרכבת הקלה (`L1`, `L3`, `L4`) — על בסיס קובץ ה-GTFS הרשמי של משרד התחבורה (`jerusalem_transit.db`, בגודל `8.91 MB`) ועם גיבוי מובנה למסד נתונים מקומי של קמפוס גבעת רם (`jerusalem_givat_ram_transit.json`).

העיקרון ההנדסי המרכזי של הפרויקט הוא ש-**100% ממיון הקווים, התחנות והמסלולים המוצגים למשתמש מתבצע ישירות בספריית ה-C המקורית (`libbus.so`)**, בעוד שכבת ה-Python וה-JavaScript אינה מממשת מחדש אלגוריתמי מיון. במצב לא מקוון ובמצב שיבוש GPS, הנתונים נטענים ונקראים דרך ספריית המטמון בשפת C (`libbuscache.so`).

#### תרשים ארכיטקטורה

<div dir="ltr">

```mermaid
flowchart TB
    subgraph Client["Frontend & PWA (Hebrew RTL)"]
        UI["templates/index.html + static/style.css + static/app.js"]
        Map["Leaflet / OpenStreetMap + OSRM Foot Routing"]
        PWA["static/sw.js (v6 Offline Cache) + manifest.json"]
        Tour["Interactive C Sort Modal + 6-Step Guided Tour"]
    end

    subgraph Backend["Flask Backend (Python)"]
        API["web_app.py (REST API + /health + /sw.js)"]
        Engine["route_engine.py (Direct / 1-Transfer / Merging / U-Turn Filter)"]
        Provider["transit_provider.py (GTFS Clock Countdown + O(1) Historical Delays)"]
        History["history_store.py (Click-Counter Top 10 History)"]
    end

    subgraph NativeC["Native C99 Core (via ctypes)"]
        BusBind["bus_binding.py -> libbus.so (sort_bus_lines.c: Quick Sort & Bubble Sort)"]
        CacheBind["cache_binding.py -> libbuscache.so (bus_cache.c: 64-Entry C Cache)"]
    end

    subgraph DataDeploy["Data & Cloud Runtime"]
        DB["SQLite: jerusalem_transit.db (MoT GTFS + shapes.txt) + Fallback JSON"]
        Cloud["Multi-Stage Dockerfile.vercel -> Vercel Container HTTPS"]
    end

    UI --> API
    Map --> UI
    PWA --> UI
    Tour --> UI
    API --> Engine
    API --> Provider
    API --> History
    Engine --> BusBind
    Provider --> BusBind
    Provider --> CacheBind
    Provider --> DB
    Cloud -. builds & serves .-> Backend
    Cloud -. compiles C99 .-> NativeC
```

</div>

---

<a id="he-c-engine"></a>
### 2. איפה המיון ומנוע ה-C באים לידי ביטוי?

> **עיקרון מרכזי:** **100% ממיון הנתונים המוצגים למשתמש רץ ב-C (`libbus.so`) — אפס מיון תוצאות ב-Python או ב-JavaScript.**  
> קובצי C המקוריים של תרגיל 2 (`sort_bus_lines.c`, `sort_bus_lines.h`, `main.c`) נשארו ללא כל שינוי מאז הקומיט הראשוני. הגשר `bus_binding.py` מתרגם מבני `BusLine` בגודל `36` בתים אל הזיכרון של C ומריץ את `bus_quick_sort` ו-`bus_bubble_sort` ישירות.

| מסך / פיצ'ר במערכת | מה ממוין | פונקציית C המופעלת | ספריית C | פרטים טכניים |
| :--- | :--- | :--- | :--- | :--- |
| **טאב `קווים` (תצוגה מקובצת ושטוחה)** | בחירת כל התחנות הקרובות ברדיוס `500` מ' (עד 25 תחנות) + מיון הקווים לפי זמן (`DURATION`), מרחק (`DISTANCE`), תדירות (`FREQUENCY`) או שם קו (`NAME`) | `bus_quick_sort()` / `bus_bubble_sort()` | `libbus.so` | בתצוגה השטוחה מתבצע איחוד חכם (Smart Deduplication) לקו אחד לכל מספר קו, ואז מיון גלובלי ב-C לפי המרחק האמיתי לתחנה או המדד הנבחר. |
| **טאב `תחנה` (תחנה בודדת)** | מיון כל הקווים העוברים בתחנה הנבחרת לפי 4 קריטריונים + מיון תחנות לפי קרבה למשתמש | `bus_quick_sort()` / `bus_bubble_sort()` | `libbus.so` | `DURATION`, `DISTANCE` ו-`FREQUENCY` רצים ב-Quick Sort; `NAME` רץ ב-Bubble Sort (`strcmp`). |
| **טאב `מסלול` (תכנון מסלול דלת-לדלת)** | דירוג כל המסלולים המועמדים (ישירים + 1 החלפה + הליכה בלבד) לפי זמן כולל, מרחק הליכה או תדירות אפקטיבית | `bus_quick_sort()` | `libbus.so` | לאחר איחוד קווים שקולים (תדירות הרמונית) ופסילת פניות פרסה (Backtracking / U-Turn), כל המועמדים (עד 150) מועברים ל-C, ורק ה-Top 5 מוצגים (כולל הבטחת מסלול הליכה למרחק `< 1.5 ק"מ`). |
| **מצב `לא מקוון / שיבוש GPS`** | שמירת תמונת מצב היסטורית ב-`O(1)` במטמון C וקריאתה לפני מיון מחדש | `update_cache_from_network()`, `get_cached_buses()` + `bus_quick_sort()` / `bus_bubble_sort()` | `libbuscache.so` + `libbus.so` | עיכובים היסטוריים לפי מיקום התחנה במסלול (`תחילת מסלול` / `אמצע מסלול` / `סוף מסלול`), יום ושעה נטענים למאגר C קבוע (עד 64 רשומות) וממוינים מחדש ב-`libbus.so`. |
| **נרמול שמות קווים למנוע ה-C** | תאימות מלאה לקווים עם סיומת עברית ורכבת קלה מול הבדיקות הקשיחות ב-`bus_binding.py` | בדיקת `^[a-z0-9]{1,20}$` ב-`bus_binding.py` | `libbus.so` + `libbuscache.so` | נרמול דטרמיניסטי (למשל `14א -> 14a`) ללא שינוי ב-C, תוך הצגת השם המקורי בממשק. |

---

<a id="he-features"></a>
### 3. חלקי התרגיל (A, B, C) וההרחבות במערכת

#### חלקי התרגיל שמומשו
- **חלק A — חיבור Python ל-C (חובה):** עטיפת `ctypes` ב-`bus_binding.py` החושפת גם את `bus_quick_sort` (`DISTANCE`, `DURATION`, `FREQUENCY`) וגם את `bus_bubble_sort` (`NAME`) עם הגדרת `argtypes`/`restype`, יישור מבנה `BusLine` בגודל `36` בתים, ולידציית `int` בגבולות 32-bit (דחיית `bool`/`float`), ושם קו ASCII באורך `< 21` בתים.
- **חלק B — המחשות זיכרון ומצביעים (בחירה):** שני כלי C99 עצמאיים (`visualize_bus_quick_sort.c` ו-`visualize_bus_bubble_sort.c`, באריתמטיקת מצביעים בלבד ללא אופרטור `[]` בלולאות המיון) המציגים כתובות זיכרון מדומות (`0x1000 + k * 36`), התקדמות מצביעים, השוואות והחלפות בזיכרון ללא כל שינוי בקוד המקורי.
- **חלק C — הרחבת בונוס (אפליקציית "דרך הבירה" — תחבורה ציבורית ירושלים + מטמון C + PWA):**

#### פירוט ההרחבות הכלולות בחלק C
- **כיסוי מלא של ירושלים (`jerusalem_transit.db`):** נבנה בזרימה חסכונית בזיכרון (`build_jerusalem_db.py`) מקובץ ה-GTFS הרשמי של משרד התחבורה (`israel-public-transportation.zip`):
  - **2,920** תחנות פעילות בירושלים (מתוכן **118** תחנות רכבת קלה `כפיר`), **1,296** קווים (**7** מסלולי רכבת קלה: `L1`, `L3`, `L4`), **26,191** שיוכי `stop_lines` (כולל תיוג `start` / `middle` / `end`), **24,895** קשתות מסדרון, ו-**1,295** גיאומטריות כביש ומסילה מתוך `shapes.txt` בגודל **`8.91 MB`** בלבד.
- **מסלולים צמודי כביש ושבילי הליכה אמיתיים (GTFS `shapes.txt` + OSRM):**
  - פישוט Douglas-Peucker (`0.00015 deg`, דיוק ~15 מ') וחיתוך מקטע מדויק בין תחנת העלייה לירידה עבור 5 המסלולים הסופיים.
  - כל מקטע הליכה מצויר מיידית בקו מקווקו (0 מ"ש) ומשודרג במקביל לשביל מדרכות אמיתי דרך `routing.openstreetmap.de/routed-foot` (Timeout של `2` שניות, מטמון של עד `50` מקטעים ב-`localStorage`, ונפילה שקטה לקו מקווקו במצב לא מקוון).
- **מודל הנפשת מיון אינטראקטיבי ב-C + כפתור `"הנפשה"`:**
  - כפתור `"הנפשה"` קבוע בראש הכותרת (`title="מנפיש את אלגוריתם המיון"`, כבוי באדום / פעיל בירוק) לצד סמן מצב החיבור בשפת צבעים אחידה (ירוק לזמן אמת, אדום ללא מקוון).
  - במצב פעיל (ירוק), לחיצה על כל כפתור מיון פותחת מודל הנפשה אינטראקטיבי של האלגוריתמים המדויקים מ-`sort_bus_lines.c` (**Quick Sort** / **Bubble Sort**) על הנתונים שעל המסך, עם נגן/השהה, צעד קדימה/אחורה, הפעלה מחדש, מוני השוואות/החלפות ומחוון מהירות **`0.5x`–`4x`**.
- **איחוד קווים שקולים, פסילת פרסות וצבעי החלפה נפרדים:**
  - איחוד קווים חלופיים על אותן תחנות (למשל `L3 / L4` או `66 / 66א`) עם תדירות אפקטיבית הרמונית, הכללת שני רציפי הרכבת הקלה (`80m`), פסילת פניות פרסה (Backtracking / U-Turn), הסתרת תחנות רקע במצב `מסלול`, וצבעי מקטעים נפרדים (צהוב `#FACC15` וטורקיז `#06B6D4` מעל תיחום שחור `#111827`).
- **כרטיסי קווים נקיים ובידוד כיווניות BiDi:** סיכום מסלול מתומצת בעברית (`התחלה ← סוף`), תגית זמן עם אייקון מטרה (`זמן לתחנה סופית`), ובידוד `<bdi dir="ltr">` + Unicode LRI/PDI למניעת שיבושי כיווניות במספרי קווים עבריים.
- **זמן אמת, מצב לא מקוון (PWA), פרופיל היסטורי, שימור מיקום והדרכה אינטראקטיבית:**
  - ספירה ירוקה מבוססת שעון ולו"ז GTFS (`2'`, `עכשיו`) עם תדירות ב-Tooltip במצב חי ובכרטיס במצב לא מקוון.
  - מתג מאוחד (`זמן אמת` / `לא מקוון / שיבוש GPS`) השומר את מיקום ה-GPS או הנעיצה הידנית של המשתמש (וחוזר לתחנה מרכזית `31.788481, 35.202605` רק אם לא נבחר מיקום או בזיהוי שיבוש מחוץ לירושלים), לצד בורר פרופיל היסטורי (יום `ראשון`–`שישי` + `בוקר` / `צהריים` / `ערב`).
  - תמיכת PWA לא מקוונת מלאה (`static/sw.js` גרסה `v6`, `static/manifest.json`, `static/Jerusalem_emblem.svg`), היסטוריית Top 10 נקייה ללא קואורדינטות גולמיות (`<מקור> ← <יעד>`, מונה לחיצות נקי וכפתור הסרה לכל מסלול), הדרכת Spotlight אינטראקטיבית בת 6 שלבים (נפתחת אוטומטית בביקור הראשון וניתנת להפעלה מכפתור `?`), ואיתור GPS דו-שלבי מאובטח למובייל.

---

<a id="he-structure"></a>
### 4. מבנה הפרויקט

| שכבה | קבצים | תפקיד |
| :--- | :--- | :--- |
| **שכבת C המקורית (תרגיל 2 — ללא שינוי)** | `sort_bus_lines.c`, `sort_bus_lines.h`, `test_bus_lines.c`, `test_bus_lines.h`, `main.c` | אלגוריתמי Quick Sort ו-Bubble Sort המקוריים ו-8 בדיקות C. |
| **חלק A — חיבור Python ל-C** | `bus_binding.py`, `test_bus_binding.py` | מעטפת `ctypes` ל-`libbus.so` + 26 בדיקות אוטומטיות. |
| **חלק B — המחשות מצביעים (C99)** | `visualize_bus_quick_sort.c`, `visualize_bus_bubble_sort.c` | עקיבת מצביעים וזיכרון חינוכית עצמאית ל-Quick Sort ול-Bubble Sort. |
| **חלק C — מטמון C ונתוני גבעת רם** | `bus_cache.c`, `bus_cache.h`, `cache_binding.py`, `jerusalem_givat_ram_transit.json`, `historical_transit_stats.json`, `generate_historical_stats.py` | מאגר מטמון C (עד 64 קווים), מסד הגיבוי של גבעת רם ופרופילים היסטוריים. |
| **חלק C — מסד ירושלים ומנוע ניתוב** | `build_jerusalem_db.py`, `transit_provider.py`, `route_engine.py`, `history_store.py`, `jerusalem_transit.db` | בניית `jerusalem_transit.db` (עם `shapes.txt`), נרמול C, איחוד קווים, פסילת פרסות ומיון דרך `libbus.so`. |
| **חלק C — שרת Web, PWA וממשק מפה** | `web_app.py`, `templates/index.html`, `static/style.css`, `static/app.js`, `static/sw.js`, `static/manifest.json`, `static/Jerusalem_emblem.svg`, `requirements.txt`, `Dockerfile.vercel` | שרת Flask + ממשק עברי RTL (`דרך הבירה`) עם Leaflet/OSM, שבילי הליכה OSRM, מודל הנפשת מיון ב-C, הדרכה בת 6 שלבים ותמיכת PWA לא מקוונת. |
| **בדיקות אוטומטיות ו-CLI** | `test_web_routing.py`, `test_stage2_live_offline.py`, `test_jerusalem_db_and_realtime.py`, `simulate_routing.py`, `transit_loader.py` | 33 בדיקות אינטגרציה, ניתוב, לא מקוון, GTFS ו-BiDi + כלי הדמיה בשורת פקודה. |

---

<a id="he-run-deploy"></a>
### 5. הרצה מקומית, המחשות CLI ופריסה ב-Vercel

> **שימו לב:** יש לקמפל את הספריות `libbus.so` ו-`libbuscache.so` בתיקיית השורש לפני הפעלת השרת או הבדיקות. כל קובצי ה-C מתקמפלים ללא אזהרות תחת דגלי C99 מחמירים (`-std=c99 -Wall -Wextra -Wvla`).

<div dir="ltr">

```powershell
# 1. Compile C99 shared libraries (Windows / GCC or Linux GCC)
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC sort_bus_lines.c -o libbus.so
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC bus_cache.c -o libbuscache.so

# 2. Install Python dependencies (Flask, Gunicorn)
pip install -r requirements.txt

# 3. (Optional) Rebuild All-Jerusalem SQLite DB from official MoT GTFS zip (~8.91 MB)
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
מאחר שהמערכת מריצה ספריות C מקומפלות (`libbus.so` ו-`libbuscache.so`) מעל Linux, הפריסה ב-https://buslines-878xsmq27-ranrozen.vercel.app/ מתבצעת באמצעות Container מבוסס Multi-Stage `Dockerfile.vercel`:
1. **שלב Builder:** קימפול `sort_bus_lines.c` ל-`libbus.so` ו-`bus_cache.c` ל-`libbuscache.so` עם `gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC`, והתקנת תלויות Python.
2. **שלב Runtime:** אימג' Python רזה הכולל את הספריות המקומפלות, האפליקציה (`web_app.py`), ומסד הנתונים `jerusalem_transit.db` (עם נפילה בטוחה ל-`jerusalem_givat_ram_transit.json`), מוגש מעל HTTPS מלא המאפשר הפעלת GPS ישירה במובייל (Safari / Chrome).

---

<a id="he-tests"></a>
### 6. בדיקות אוטומטיות וכיסוי (67 בדיקות עוברות)

| חבילת בדיקות | כמות | מה נבדק |
| :--- | :---: | :--- |
| `test_bus_binding.py` | **26** | `quick_sort` (`DISTANCE`, `DURATION`, `FREQUENCY`), `bubble_sort` (`NAME`), מקרי קצה, גלישת 32-bit, ולידציית `[a-z0-9]` ודחיית `bool`/`float`. |
| `test_web_routing.py` | **12** | Haversine, 4 מיוני C ב-`תחנה` וב-`קווים` (רדיוס 500 מ'), איחוד חכם בתצוגה השטוחה, סינון תחנות, Top 5, הבטחת מסלול הליכה `< 1.5 ק"מ`, מיתוג `דרך הבירה` + `Jerusalem_emblem.svg`, PWA `/sw.js` (`v6`), הדרכה בת 6 שלבים, וכפתור/מודל `"הנפשה"` (`0.5x–4x`). |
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

## דרך הבירה (Derech HaBira) — Jerusalem Transit Routing & C-Engine Bus Sorting System (English)

> [!NOTE]
> Bonus Project for **Practical Algorithms in C/C++ (67315)**, Winter 2026–2027 (Hebrew University of Jerusalem).  
> Combines the unmodified Exercise 2 C99 sorting library (`libbus.so`), Python `ctypes` bindings, standalone C99 pointer/memory visualizations, a C-level offline backup cache (`libbuscache.so`), and a full Hebrew RTL Moovit-style interactive web PWA covering all of Jerusalem including the Light Rail (`Cfir`).

### Table of Contents (English)

- [Overview & Architecture](#en-overview)
- [Where C Sorting & Caching Are Used](#en-c-engine)
- [Exercise Parts (A, B, C) & Extensions](#en-features)
- [Project Structure](#en-structure)
- [Local Setup, CLI Sorting Visualizers & Vercel Deployment](#en-run-deploy)
- [Automated Test Suite & Coverage (67 Tests)](#en-tests)

---

<a id="en-overview"></a>
### 1. Overview & Architecture

**Derech HaBira (`דרך הבירה`)** delivers a Moovit-style transit explorer and door-to-door route planner for all Jerusalem bus lines and Light Rail lines (`L1`, `L3`, `L4`), built directly from the official Israeli Ministry of Transport GTFS feed (`jerusalem_transit.db`, `8.91 MB`) with automatic fallback to the Givat Ram campus JSON dataset (`jerusalem_givat_ram_transit.json`).

The core architectural invariant is that **100% of user-facing sorting runs natively inside the untouched Exercise 2 C library (`libbus.so`)** — no sorting of displayed lines, stops, or routes is rewritten in Python or JavaScript. In Offline / GPS Disruption mode, historical snapshots are stored in and retrieved from the C in-memory cache (`libbuscache.so`) before being sorted by `libbus.so`.

#### System Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["Frontend & PWA (Hebrew RTL)"]
        UI["templates/index.html + static/style.css + static/app.js"]
        Map["Leaflet / OpenStreetMap + OSRM Foot Routing"]
        PWA["static/sw.js (v6 Offline Cache) + manifest.json"]
        Tour["Interactive C Sort Modal + 6-Step Guided Tour"]
    end

    subgraph Backend["Flask Backend (Python)"]
        API["web_app.py (REST API + /health + /sw.js)"]
        Engine["route_engine.py (Direct / 1-Transfer / Merging / U-Turn Filter)"]
        Provider["transit_provider.py (GTFS Clock Countdown + O(1) Historical Delays)"]
        History["history_store.py (Click-Counter Top 10 History)"]
    end

    subgraph NativeC["Native C99 Core (via ctypes)"]
        BusBind["bus_binding.py -> libbus.so (sort_bus_lines.c: Quick Sort & Bubble Sort)"]
        CacheBind["cache_binding.py -> libbuscache.so (bus_cache.c: 64-Entry C Cache)"]
    end

    subgraph DataDeploy["Data & Cloud Runtime"]
        DB["SQLite: jerusalem_transit.db (MoT GTFS + shapes.txt) + Fallback JSON"]
        Cloud["Multi-Stage Dockerfile.vercel -> Vercel Container HTTPS"]
    end

    UI --> API
    Map --> UI
    PWA --> UI
    Tour --> UI
    API --> Engine
    API --> Provider
    API --> History
    Engine --> BusBind
    Provider --> BusBind
    Provider --> CacheBind
    Provider --> DB
    Cloud -. builds & serves .-> Backend
    Cloud -. compiles C99 .-> NativeC
```

---

<a id="en-c-engine"></a>
### 2. Where C Sorting & Caching Are Used

> [!IMPORTANT]
> **100% of displayed sorting executes in compiled C99 (`libbus.so`) — zero Python/JS sorting of user results.**  
> Original Exercise 2 files (`sort_bus_lines.c`, `sort_bus_lines.h`, `main.c`) remain 100% untouched since the initial commit. `bus_binding.py` marshals 36-byte `BusLine` structs across `ctypes` to invoke `bus_quick_sort` and `bus_bubble_sort` natively.

| UI Feature / Mode | What Is Ranked | C Function Executed | C Library | Implementation Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`קווים` Tab (500 m Nearby Stops — Grouped & Flat)** | Selects all stops within `500 m` (up to 25 stops) by Haversine distance + sorts lines by `DURATION`, `DISTANCE`, `FREQUENCY`, or `NAME` | `bus_quick_sort()` / `bus_bubble_sort()` | `libbus.so` | Flat view applies sort-aware smart deduplication (1 entry per unique bus/Light Rail line) and ranks globally in C using real walking distance on `DISTANCE`. |
| **`תחנה` Tab (Single Stop Explorer)** | Ranks all bus & Light Rail lines at any selected Jerusalem stop across all 4 criteria + ranks viewport stops by proximity | `bus_quick_sort()` / `bus_bubble_sort()` | `libbus.so` | Numeric criteria (`DURATION`, `DISTANCE`, `FREQUENCY`) use Quick Sort; `NAME` uses Bubble Sort (`strcmp`). |
| **`מסלול` Tab (Door-to-Door Route Planner)** | Ranks direct, 1-transfer, and walking-only candidates by total chained duration, total walking meters, or effective bottleneck frequency | `bus_quick_sort()` | `libbus.so` | After equivalent-line merging (harmonic headway) and backtracking/U-turn filtering, up to 150 candidates are passed to C `bus_quick_sort()`; Top 5 are displayed (with a guaranteed walking-only option when direct distance `< 1.5 km`). |
| **Unified `לא מקוון / שיבוש GPS` Mode** | Hydrates and reads back O(1) historical stop/line delay profiles from C memory before C re-sorting | `update_cache_from_network()`, `get_cached_buses()` + `bus_quick_sort()` / `bus_bubble_sort()` | `libbuscache.so` + `libbus.so` | Computes O(1) `start`/`middle`/`end` cumulative boarding delays by day & time window, stores stop-qualified snapshots (<= 64 entries) in `libbuscache.so`, and re-sorts in `libbus.so`. |
| **Deterministic C-Safe Line Normalization** | Bridges real Hebrew GTFS line names and Light Rail into strict C validation without modifying Ex2 C code | `^[a-z0-9]{1,20}$` validation in `bus_binding.py` | `libbus.so` + `libbuscache.so` | Deterministic transliteration (e.g., `14א -> 14a`) for C structs while preserving the original display name in the UI. |

---

<a id="en-features"></a>
### 3. Exercise Parts (A, B, C) & Extensions

#### Mandatory & Elective Course Deliverables
- **Part A — Python `ctypes` Bindings (Mandatory):** `bus_binding.py` exposes both `quick_sort` (`DISTANCE`, `DURATION`, `FREQUENCY`) and `bubble_sort` (`NAME`) with explicit `argtypes`/`restype`, 36-byte `BusLine` struct alignment, strict 32-bit signed C `int` checks (rejecting `bool`/`float`), and strict `[a-z0-9]` (`< 21` bytes) name validation.
- **Part B — Standalone Memory Pointer Visualizations (Elective):** `visualize_bus_quick_sort.c` and `visualize_bus_bubble_sort.c` (pointer arithmetic only, zero `[]` subscripting in sort loops) trace simulated addresses (`0x1000 + k * 36`), pointer strides, comparisons, swaps, and `NULL`/empty guards without modifying original Exercise 2 code.
- **Part C — Bonus Extension ("Derech HaBira" All-Jerusalem Transit PWA, Routing & Offline C Cache):**

#### Extensions Breakdown (Part C)
- **All-Jerusalem GTFS Database (`jerusalem_transit.db`):** Built via low-RAM streaming (`build_jerusalem_db.py`) from the official Ministry of Transport GTFS archive (`israel-public-transportation.zip`):
  - **2,920** active Jerusalem stops (**118** Light Rail stations `Cfir`), **1,296** routes (**7** Light Rail routes displayed as `L1`, `L3`, `L4`), **26,191** `stop_lines` tagged with `route_position` (`start`/`middle`/`end`), **24,895** `corridor_edges`, and **1,295** road/rail shapes from `shapes.txt` in **`8.91 MB`**.
- **Road-Hugging GTFS Shapes & Real Pedestrian Walking Paths (OSRM):**
  - Iterative Douglas-Peucker simplification (`0.00015 deg`, ~15 m tolerance) with forward boarding-to-alighting polyline slicing on the final Top 5 routes.
  - Walking legs render immediately as dashed lines (`0 ms`) and upgrade asynchronously to real sidewalk paths via `routing.openstreetmap.de/routed-foot` (`2`-second `AbortController` timeout, `50`-leg `localStorage` offline cache, silent dashed fallback when offline).
- **Interactive C Sorting Animation Modal & `"הנפשה"` Toggle:**
  - Top-left `"הנפשה"` toggle (`title="מנפיש את אלגוריתם המיון"`, default OFF/Red, toggles ON/Green, fixed label) paired with unified Green (Live) / Red (Offline) connection status colors.
  - When ON (Green), clicking any sort button opens a centered modal animating the exact `sort_bus_lines.c` **Quick Sort** (`partition`, `pivot`, `i`, `j`) or **Bubble Sort** (`strcmp`, `last`, `ptr`, `ptr+1`) over the live on-screen items with Play/Pause, Step Backward/Forward, Replay, live counters, and a **`0.5x`–`4x` speed slider**.
- **Equivalent Line Merging, Backtracking / U-Turn Prevention & Transfer Colors:**
  - Merges alternative lines sharing identical stop pairs (e.g., `L3 / L4`, `66 / 66א`) with minimum wait time and harmonic combined headway, includes opposite-direction Light Rail platforms (`80 m`), rejects backtracking/U-turn transfers, declutters background stops in Route mode, and distinguishes transfer legs in bright yellow (`#FACC15`) and vivid cyan (`#06B6D4`) over `#111827` casing.
- **Compact Line Cards & Per-Token BiDi Isolation:** Concise Hebrew origin-to-destination route summaries (`התחלה ← סוף`), duration badges with a target icon (`זמן לתחנה סופית`), and `<bdi dir="ltr">` + Unicode LRI/PDI isolation for mixed Hebrew/numeric line names.
- **Live Clock Countdown, Unified Offline/PWA Mode, Historical Profile, Location Preservation & 6-Step Guided Tour:**
  - Deterministic GTFS headway countdown (`2'`, `עכשיו`) with frequency on hover in Live mode and inline in Offline mode.
  - Unified 2-state toggle (`זמן אמת` | `לא מקוון / שיבוש GPS`) preserving the user's active GPS or pinned location (falling back to Central Station `31.788481, 35.202605` only when unset or outside Jerusalem bounds), paired with the inline Historical Profile selector (day `sun`–`fri` + `morning` / `noon` / `evening`).
  - Full offline PWA Service Worker (`static/sw.js` `v6`, `static/manifest.json`, official `static/Jerusalem_emblem.svg`), coordinate-free `<Origin> ← <Destination>` Top 10 Route History (plain click count + per-item remove button), zero-dependency 6-step RTL spotlight tour (auto-runs once on first visit; replayable via `?`), and 2-stage mobile geolocation with cache-busting.

---

<a id="en-structure"></a>
### 4. Project Structure

| Layer | Files | Responsibility |
| :--- | :--- | :--- |
| **Base C Layer (Ex2 — Unmodified)** | `sort_bus_lines.c`, `sort_bus_lines.h`, `test_bus_lines.c`, `test_bus_lines.h`, `main.c` | Original Exercise 2 Quick Sort, Bubble Sort, and 8 native C tests. |
| **Part A — Python C Bindings** | `bus_binding.py`, `test_bus_binding.py` | Strict `ctypes` wrapper for `libbus.so` + 26 automated unit tests. |
| **Part B — Pointer Visualizations** | `visualize_bus_quick_sort.c`, `visualize_bus_bubble_sort.c` | Standalone C99 memory/pointer traces for Quick Sort and Bubble Sort. |
| **Part C — C Cache & Givat Ram Data** | `bus_cache.c`, `bus_cache.h`, `cache_binding.py`, `jerusalem_givat_ram_transit.json`, `historical_transit_stats.json`, `generate_historical_stats.py` | 64-entry C snapshot cache (`libbuscache.so`), fallback Givat Ram GTFS JSON, and historical profile generator. |
| **Part C — All-Jerusalem DB & Routing** | `build_jerusalem_db.py`, `transit_provider.py`, `route_engine.py`, `history_store.py`, `jerusalem_transit.db` | Streaming MoT GTFS builder (`shapes.txt`, `canonical_trips`), C normalization, equivalent-line merging, U-turn filtering, and C sorting orchestration. |
| **Part C — Flask Server, PWA & Web UI** | `web_app.py`, `templates/index.html`, `static/style.css`, `static/app.js`, `static/sw.js`, `static/manifest.json`, `static/Jerusalem_emblem.svg`, `requirements.txt`, `Dockerfile.vercel` | Flask REST API + 3-tab Hebrew RTL Leaflet/OSM UI (`דרך הבירה`), OSRM pedestrian routing, C sort visualizer modal, 6-step guided tour, and PWA offline support. |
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
Because the backend executes natively compiled C99 shared libraries (`libbus.so` and `libbuscache.so`), production deployment at https://buslines-878xsmq27-ranrozen.vercel.app/ uses a multi-stage Linux container (`Dockerfile.vercel`):
1. **Builder Stage:** Compiles `sort_bus_lines.c -> libbus.so` and `bus_cache.c -> libbuscache.so` with `gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC` and installs Python runtime dependencies.
2. **Runtime Stage:** Slim Python image bundling the compiled `.so` libraries, Flask application (`web_app.py`), and `jerusalem_transit.db` (with automatic fallback to `jerusalem_givat_ram_transit.json`), served over HTTPS so browser geolocation works natively on mobile Safari and Chrome.

---

<a id="en-tests"></a>
### 6. Automated Test Suite & Coverage (67 Passing Tests)

| Test Suite | Tests | Verified Coverage |
| :--- | :---: | :--- |
| `test_bus_binding.py` | **26** | `quick_sort` (`DISTANCE`, `DURATION`, `FREQUENCY`), `bubble_sort` (`NAME`), structural edge cases, 32-bit C `int` bounds, `[a-z0-9]` validation, `bool`/`float` rejection. |
| `test_web_routing.py` | **12** | Haversine proximity, all 4 C sorts in `תחנה`/`קווים` (500 m radius), flat smart deduplication & chip toggling, Top 5 limit, `< 1.5 km` walking-only guarantee, `"דרך הבירה"` branding + `Jerusalem_emblem.svg`, PWA `/sw.js` (`v6`), 6-step guided tour, `"הנפשה"` toggle & animation modal (`0.5x–4x`). |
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

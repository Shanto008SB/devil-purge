# Windows-এ চালানোর গাইড (step by step)

এই ফাইলটি অনুসরণ করলে "কেন কাজ করছে না" ধরনের ৯০% সমস্যা এড়ানো যাবে।

---

## ০. আগে জেনে নিন — কোন Windows-এ চলবে

| বিষয় | দরকার |
|---|---|
| Windows | Windows 10 (1903+) বা Windows 11 |
| Python | **3.10 বা তার বেশি** (3.12/3.13 সবচেয়ে ভালো) |
| Tkinter | Python-এর সাথে আসে (python.org ইনস্টলার) |
| Pillow | শুধু wallpaper-এর জন্য — না থাকলেও চলবে |
| winget | Windows 11-এ আগেই থাকে; Windows 10-এ **App Installer** (Microsoft Store থেকে) |
| অনুমতি | Administrator (HKLM, service, Program Files ক্লিনআপের জন্য) |
| জায়গা | ২ ঘণ্টার মধ্যে একবার System Restore point তৈরি হবে (~৩০০ MB) |

---

## ০.১ টার্মিনাল/কালো উইন্ডো একদমই দেখা যাবে না (এখন ডিফল্ট)

অ্যাপটি এখন **কনসোল-হীন**ভাবে চলে। কীভাবে:

| পরিস্থিতি | কী হয় |
|---|---|
| ডাবল-ক্লিক / Desktop shortcut | `pythonw.exe` দিয়ে চলে → **কোনো কনসোল নেই** |
| UAC elevation-এর পর নতুন প্রসেস | `pythonw.exe` দিয়ে রি-লঞ্চ হয় → **কোনো কনসোল নেই** |
| `winget` / `reg` / `taskkill` / `powershell` | `CREATE_NO_WINDOW` দিয়ে চলে → ঝলকও নেই |
| cmd-এ নিজে টাইপ করলে | আপনার নিজের টার্মিনালই থাকে (নতুন উইন্ডো খোলে না) |

আরও নিশ্চিত করতে একবার এই কমান্ডটি চালান — এটি Desktop-এ এমন একটি শর্টকাট বানাবে যা
সরাসরি `pythonw.exe` ব্যবহার করে:

```powershell
python devil_purge.py --install-shortcut
```

এরপর ডেস্কটপের **Devil Purge** আইকনে ডাবল-ক্লিক করুন — টার্মিনাল কখনো আসবে না।

> ⚠️ কনসোল না থাকায় error মেসেজ কোথাও প্রিন্ট হয় না। সব কিছু লেখা থাকে:
> `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log`
> আর মারাত্মক কোনো সমস্যা হলে অ্যাপ নিজেই একটি error ডায়ালগ দেখাবে।
>
> ডিবাগ করতে চাইলে: `python devil_purge.py --console`

---

## ০.২ 🛡 "Windows-এর কিছু মুছে যাবে না" — Kill-switch (নতুন)

আপনার VS Code আনইনস্টলের সময় পুরোনো ভার্সন (v1) Windows-এর জিনিস মুছে দিয়েছিল।
তার কারণ ছিল ৩টি, আর এখন তিনটিই বন্ধ:

| v1-এর বাগ | কেন বিপজ্জনক ছিল | এখন |
|---|---|---|
| `%TEMP%`-এর **সব** ফাইল মুছে দিত, এবং `TEMP` সেট না থাকলে `tempfile.gettempdir()` **চলমান ফোল্ডারে** নেমে আসত | ইনস্টল করা অ্যাপের ফোল্ডার/প্রোগ্রাম ফোল্ডার মুছে যেত | `check_temp_root()` — root-এর শেষ নাম `temp`/`tmp` না হলে **কিছুই মোছে না** |
| `Path(os.environ.get("APPDATA", ""))` → খালি হলে `Path("")` = **বর্তমান ডিরেক্টরি** | পুরো প্রোগ্রাম ফোল্ডার target হয়ে যেত | env খালি হলে নিরাপদ fallback; planner কখনো CWD প্রস্তাব করে না (টেস্টে যাচাই) |
| display name (`Microsoft VS Code`) থেকে path বানিয়ে **কোনো allow-list ছাড়া** `rmtree` | `C:\Program Files`, `C:\Windows` অবধি যাওয়া সম্ভব ছিল | নতুন `dp/guard.py` — প্রতিটি ডিলিটের আগে resolved path যাচাই |

**যা এখন কখনো ডিলিট হবে না (৪ স্তরে আটকানো):**

- `C:\Windows`, `System32`, `SysWOW64`, `WinSxS`, `drivers`, `Fonts`, `Windows\Temp`
- `C:\Program Files`, `Program Files (x86)`, `ProgramData`, `C:\Users`
- `Desktop`, `Documents`, `Downloads`, `Pictures`, `OneDrive`, `AppData\Roaming`, `AppData\Local`, `Temp`
- `Common Files`, `Microsoft`, `NVIDIA Corporation`, `Intel`, `Package Cache`, `node_modules`, `.git`
- রেজিস্ট্রি: `SYSTEM\*`, `Classes`, `Run/RunOnce`, `Windows NT`, `Policies`, Defender — এবং Add/Remove Programs-এর বাইরের **যেকোনো** কী
- সার্ভিস: `WinDefend`, `wuauserv`, `RpcSs`, `EventLog`, `BFD`, `Dnscache`, `AudioSrv` … Windows-এর নিজের সার্ভিস
- `.NET`, `Visual C++`, Windows SDK / Driver Package — "OS stack" এন্ট্রি

**কীভাবে কাজ করে (৩ স্তর, একটি ব্যর্থ হলেও অন্যটি ধরে):**

```
planner  →  validate_target()      (allowed roots + guard)
         →  assert_deletable()     (প্রতিটি rmtree-এর ঠিক আগে, raise করে)
         →  executor               (guard ব্যর্থ হলে ধাপটি failed হিসেবেই রিপোর্ট হয়)
```

একটি নকল/বাগি প্ল্যানও যদি `C:\Windows\System32` পাঠায়, executor সেটি **BLOCKED** লিখে
লগ করে এবং ফাইলটি অক্ষত থাকে — এটি টেস্টে প্রমাণিত (`tests/test_guard.py`,
`TestVSCodeIncidentReplay`)।

UI-তে হেডারে সবসময় **🛡 GUARD ON** ব্যাজ দেখা যাবে, আর preview ডায়ালগে safety লাইনটি থাকবে।

---

## ১. Python ইনস্টল (সবচেয়ে গুরুত্বপূর্ণ ধাপ)

1. https://www.python.org/downloads/windows/ থেকে **Windows installer (64-bit)** নামান।
2. ইনস্টলারের প্রথম স্ক্রিনে অবশ্যই টিক দিন:
   - ☑ **Add python.exe to PATH**
   - ☑ **Install launcher for all users**
3. **Customize installation** → Optional Features-এ ☑ **tcl/tk and IDLE** (এটাই Tkinter) নিশ্চিত করুন।
4. ইনস্টল শেষে **PowerShell** খুলে যাচাই করুন:

```powershell
python --version          # Python 3.12.x  (3.10+ হতে হবে)
python -c "import tkinter, sys; print('tk ok', sys.version)"
```

> ❌ **Microsoft Store-এর Python ব্যবহার করবেন না** —它在 sandboxed হয়, elevation ও registry অ্যাক্সেসে সমস্যা করে।

---

## ২. ফাইলগুলো রাখুন

পুরো `devil_purge_pro` ফোল্ডারটি এমন জায়গায় রাখুন যেখানে **আপনার write permission** আছে, এবং পাথে **স্পেস বা বাংলা অক্ষর** না রাখাই ভালো:

```
C:\Tools\devil_purge_pro\        ✅ ভালো
C:\Users\me\Desktop\devil_purge_pro\   ✅ ভালো
C:\Program Files\...\            ❌ এড়িয়ে চলুন (UAC + read-only)
```

> `Wallpaper.png` রাখলে splash-এ ব্যাকগ্রাউন্ড আসবে — না রাখলে কালোই থাকবে, সমস্যা নেই।

---

## ৩. প্রি-ফ্লাইট চেক (আসল যাচাই)

cmd/PowerShell-এ ফোল্ডারে গিয়ে:

```powershell
cd C:\Tools\devil_purge_pro
python -m dp.selfcheck
```

১৩টি চেকের ফল দেখাবে। **Blocking problems** কিছু থাকলে সেটি আগে ঠিক করুন। সাধারণত যা আসে:

| মেসেজ | মানে | সমাধান |
|---|---|---|
| `Running on Windows: FAIL` | Linux/Mac-এ চালাচ্ছেন | Windows-এ চালান |
| `winget present: FAIL` | winget নেই | Microsoft Store → “App Installer” ইনস্টল |
| `Administrator rights: FAIL` | elevated নয় | নিচের ধাপ ৪ |
| `Tkinter available: FAIL` | Tk ছাড়া Python | python.org ইনস্টলার দিয়ে পুনরায় ইনস্টল, tcl/tk টিক দিয়ে |
| `Pillow ...FAIL` | Pillow নেই | `pip install pillow` (blocking নয়) |

---

## ৪. চালানোর ক্রম (এই ক্রমটাই অনুসরণ করুন)

### ধাপ ১ — Demo (কিছুই বদলাবে না)
```powershell
python devil_purge.py --demo
```
* UI, লিস্ট, preview, রিপোর্ট সব ঘুরে দেখুন। কোনো ফাইল/রেজিস্ট্রি ছোঁয়া হয় না।

### ধাপ ২ — Dry run (আসল তালিকা, শূন্য পরিবর্তন)
```powershell
python devil_purge.py --dry-run
```
* আপনার আসল ইনস্টল করা অ্যাপ দেখাবে, প্ল্যান বানাবে, কিন্তু **কোনো পরিবর্তন করবে না**।
* এই ধাপে যাচাই করুন: আপনার পছন্দের অ্যাপটি `SAFE`, আর ড্রাইভারগুলো `PROTECTED` দেখাচ্ছে কি না।

### ধাপ ৩ — Administrator হিসেবে চালান
```powershell
# PowerShell (admin) খুলে:
cd C:\Tools\devil_purge_pro
python devil_purge.py
```

> যদি UAC প্রম্পট আসে — **Yes** দিন। "No" দিলে অ্যাপ চলবে কিন্তু limited mode-এ:
> HKLM এন্ট্রি, service, Program Files ক্লিনআপ কাজ করবে না (এবং রিপোর্টে তা স্পষ্ট লেখা থাকবে)।

### ধাপ ৪ — প্রথম আসল টেস্ট: একটি ছোট, নিরীহ অ্যাপ
**7-Zip** বা **VLC**-এর মতো একটি অ্যাপ বেছে নিন (আপনার দরকারি কিছু না), এবং:
- ☑ Restore point
- ☑ Leftover folders
- ☑ Registry
- ☐ Services / Tasks (প্রথমবার বন্ধ রাখুন)
- ☐ `--force` (কখনোই প্রথমবার নয়)

তারপর **PREVIEW PLAN ONLY** → সব ধাপ পড়ুন → **UNINSTALL + DEEP CLEAN**।
শেষে রিপোর্টে **VERIFIED** দেখলে বুঝবেন পুরো চেইন ঠিক কাজ করছে।

---

## ৪.১ কে কত জায়গা নিচ্ছে দেখা

```powershell
# টার্মিনালে (সবচেয়ে দ্রুত)
python devil_purge.py --size-report
python devil_purge.py --size-report --csv C:\Users\me\Desktop\sizes.csv
```

GUI-তে: উপরের **⚖ Sizes** বাটন → সব অ্যাপের ফোল্ডার মাপা হবে (প্রথমবার ১–২ মিনিট,
পরে cache থেকে তাৎক্ষণিক) → নিচে মোট জায়গা, পাশে সামারি ডায়ালগ।

> কয়েকটি অ্যাপে `~` চিহ্ন থাকবে — সেগুলো রেজিস্ট্রির অনুমান (ফোল্ডার পাওয়া যায়নি,
> যেমন MSIX/WindowsApps 앱)। `≥` মানে স্ক্যান time budget-এ থেমেছে।

## ৪.২ অ্যাপ না মুছে শুধু cache পরিষ্কার

```powershell
# ১) দেখুন কী কী আছে (কিছুই মোছেনা)
python devil_purge.py --clean-cache discord

# ২) নিশ্চিত হয়ে প্রয়োগ করুন
python devil_purge.py --clean-cache discord --apply
```

GUI: **🧹 CLEAN CACHE ONLY (keep the app)** বাটন → ফোল্ডার লিস্ট → টিক দিয়ে
**CLEAR CACHES**।

কী মোছে: `Cache`, `GPUCache`, `Code Cache`, `Crashpad`, `logs`, `tmp` …
কী মোছেনা: `User Data`, `profiles`, `Local Storage`, `Cookies`, `Login Data`,
`settings`, `config`, `Documents` … (allow-list ভিত্তিক, তাই ভুল হওয়ার সুযোগ নেই)

মোছার আগে অ্যাপটি **বন্ধ করে** রাখলে সবচেয়ে ভালো — চালু থাকলে কিছু ফাইল
"in use" হয়ে থাকবে, সেগুলো রিপোর্টে "could not be cleared" হিসেবে দেখাবে।

## ৫. সাধারণ সমস্যা ও সমাধান

| লক্ষণ | কারণ | সমাধান |
|---|---|---|
| ডাবল-ক্লিকে cmd উইন্ডো ঝলকিয়ে মিলিয়ে যায় | কোনো exception হয়েছে, কনসোল লুকানো ছিল | লগ দেখুন: `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log` |
| `python` চেনে না | PATH-এ নেই | `py -3 devil_purge.py` ব্যবহার করুন, অথবা Python পুনরায় ইনস্টল করে PATH টিক দিন |
| UI ঝাপসা/ব্লারি | DPI scaling | **আগে থেকেই ঠিক করা আছে** (SetProcessDpiAwareness); তবু হলে Windows Settings → Display → Scale 100% করুন |
| `UnicodeEncodeError` | কনসোল কোডপেজ | সব subprocess `encoding="utf-8", errors="replace"`; তবু হলে `chcp 65001` |
| ডাবল-ক্লিকে কিছুই হয় না | কনসোল নেই, তাই কোনো মেসেজ দেখা যায় না | লগ দেখুন: `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log`; অথবা `python devil_purge.py --console` দিয়ে চালান |
| কনসোল উইন্ডো এখনো একবার ঝলকায় | ডাবল-ক্লিকে `python.exe` ব্যবহৃত হচ্ছে | `--install-shortcut` চালিয়ে Desktop শর্টকাট (pythonw) ব্যবহার করুন |
| "already running" | আগের ইনস্ট্যান্স বন্ধ হয়নি | Task Manager → `python.exe` / `pythonw.exe` শেষ করুন (single-instance mutex এটাই আটকায়) |
| Elevation-এর পর "can't open file" | relative path | **ঠিক করা হয়েছে**: absolute script path + explicit cwd পাঠানো হয় |
| `PermissionError` ফোল্ডার মোছার সময় | read-only ফাইল | **ঠিক করা হয়েছে**: read-only বিট ক্লিয়ার করে আবার চেষ্টা (`robust_rmtree`) |
| Windows Defender অ্যাপটি ব্লক করে | unsigned script নিজে UAC চাইছে | PowerShell: `Add-MpPreference -ExclusionPath "C:\Tools\devil_purge_pro"` (শুধু ডেভেলপমেন্টে), অথবা PyInstaller দিয়ে `.exe` বানিয়ে code-sign করুন |
| অ্যাপ তালিকা খালি | ARP রেজিস্ট্রি পড়া যায়নি | admin হিসেবে চালান; `python -m dp.selfcheck` দেখুন |
| Unicode/বাংলা নাম ভাঙে | পুরোনো winget | ইনভেন্টরি রেজিস্ট্রি থেকে আসে, তাই সাধারণত সমস্যা হয় না |

---

## ৬. নিরাপত্তা সংক্রান্ত ৪টি নিয়ম

1. **প্রথমবার কখনোই `--force` দেবেন না।** এটি ভেন্ডরের নিজের safety prompt বাইপাস করে।
2. **PROTECTED লেখা অ্যাপ কখনো আনইনস্টল হবে না** — এটাই ডিজাইন (ড্রাইভার/রানটাইম/OS কম্পোনেন্ট)।
3. বড় কিছু করার আগে নিজে থেকেও একটি restore point নিন:
   ```powershell
   Checkpoint-Computer -Description "before devil purge" -RestorePointType MODIFY_SETTINGS
   ```
4. রেজিস্ট্রি কী মোছার আগে `.reg` ব্যাকআপ `%LOCALAPPDATA%\DevilPurge\backups\`-এ থাকে — ফিরাতে হলে ফাইলটি ডাবল-ক্লিক করুন।

---

## ৬.১ সহজ উপায়: রেডিমেড ইনস্টলার

যদি শুধু ইনস্টল করে ব্যবহার করতে চান — নিজে কিছু বিল্ড না করে:
`installer\output\DevilPurge-Setup-2.2.4.exe` ডাবল-ক্লিক → Install → শেষ।

নিজে ইনস্টলার বানাতে: **`installer\build_installer.bat`** ডাবল-ক্লিক
(বিস্তারিত: [`installer/README_INSTALLER.md`](installer/README_INSTALLER.md))।

## ৭. PyInstaller দিয়ে `.exe` বানাতে চাইলে

```powershell
pip install pyinstaller pillow
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name DevilPurge --icon Wallpaper.ico ^
  --add-data "Wallpaper.png;." ^
  devil_purge.py
```

* `--windowed` মানে কনসোল নেই — তাই লগ ফাইলই একমাত্র ডায়াগনস্টিক (`%LOCALAPPDATA%\DevilPurge\logs`).
* এক্সিকিউটেবল বিতরণ করলে **code signing** করুন, নাহলে SmartScreen/AV সতর্কতা দেবে।
* `--onefile` প্রথম চালুতে ২–৪ সেকেন্ড ধীর (unpack) — স্বাভাবিক।

---

## ৮. এক নজরে

```powershell
# ০) একবার: কনসোল-হীন Desktop শর্টকাট
python devil_purge.py --install-shortcut

# ১) যাচাই
python -m dp.selfcheck

# ২) নিরাপদে দেখা
python devil_purge.py --demo
python devil_purge.py --dry-run

# ৩) আসল (admin PowerShell-এ)
python devil_purge.py
```

কোনো ধাপে আটকে গেলে **লগ ফাইলটি** পাঠান —
`%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log`
(সেখানে প্রতিটি ধাপ, প্রতিটি subprocess কল আর ব্যর্থতার কারণ লেখা থাকে।)

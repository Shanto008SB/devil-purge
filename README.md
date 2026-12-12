# Devil Purge Pro v2.2.4

![Devil Purge](docs_screenshot.png)


**Safety-first Windows app uninstaller.** Lists every installed program
(registry + Microsoft Store), measures real disk usage, cleans caches without
uninstalling, and refuses to touch anything that belongs to Windows.

```
devil_purge_pro/
├── devil_purge.py            entry point (GUI + CLI)
├── dp/
│   ├── config.py             constants, CleanOptions, AppRecord
│   ├── logging_setup.py      rotating log + exception hooks
│   ├── winapi.py             all Windows/ctypes/winreg code, non-Windows-safe
│   ├── guard.py              kill-switch: protected path/registry/service refusals
│   ├── safety.py             path validation, risk engine, folder matching
│   ├── scanner.py            registry inventory + Microsoft Store/MSIX + demo data
│   ├── cleaner.py            cache-only clean (allow-list, user data protected)
│   ├── sizing.py             real disk usage + 7-day cache
│   ├── sizereport.py         size table, CSV/JSON export
│   ├── planner.py            Plan / PlannedAction — preview before touching anything
│   ├── executor.py           5-step engine, verification, single-flight lock
│   ├── selfcheck.py          pre-flight checks on the target machine
│   ├── ui.py                 main window
│   ├── preview.py            confirm-before-delete dialog
│   ├── report.py             verification report + backup browser (undo)
│   ├── i18n.py               English UI strings
│   └── widgets.py            theme, tooltip, splash, risk badge
├── tests/                    379 tests (pytest)
├── installer/
│   ├── devil_purge.iss       Inno Setup script
│   ├── devil_purge.spec      PyInstaller spec
│   ├── build_installer.bat   one-click build -> DevilPurge-Setup-2.2.4.exe
│   ├── check_iss.py          validates the .iss before compiling
│   ├── make_icon.py          regenerates the icon set
│   └── assets/               .ico (16-256 px) + .png
├── .github/workflows/        CI: tests on Python 3.11-3.13
├── DIAGNOSE.bat              collects a support report on a problem PC
├── WINDOWS_SETUP.md          install / build instructions
├── docs_screenshot.png       real screenshot of the running app
├── pytest.ini
└── LICENSE                   MIT
```

---

## 📦 ইনস্টলার (.exe) বানাবেন? → [`installer/README_INSTALLER.md`](installer/README_INSTALLER.md)

কোনো এরর এলে → [`installer/TROUBLESHOOTING.md`](installer/TROUBLESHOOTING.md)

আপনার PC-তে Inno Setup থাকলে — শুধু **`installer\build_installer.bat`** ডাবল-ক্লিক:

```
dist\DevilPurge.exe                        ← পোর্টেবল (কনসোল-হীন)
installer\output\DevilPurge-Setup-2.2.4.exe ← ডাবল-ক্লিকে ইনস্টল হয় এমন ইনস্টলার
```

আইকন: `installer/assets/devil_purge.ico` (১৬→২৫৬ px, প্রতিটি সাইজ আলাদা আঁকা) —
exe, ইনস্টলার, শর্টকাট, Taskbar ও ন্যাটিভ ডায়ালগ — সবখানে একই পরিচয় (`installer/assets/devil_purge.png`)।

ইনস্টলারে: Wizard, Start Menu + Desktop শর্টকাট, Add/Remove Programs এন্ট্রি,
সঠিক আনইনস্টল (ইউজার ডেটা রাখা/মোছা জিজ্ঞাসা করে), **ইনস্টলের জন্য admin লাগে না**।

## 🪟 Windows-এ চালাবেন? → [`WINDOWS_SETUP.md`](WINDOWS_SETUP.md)

ধাপে-ধাপে ইনস্টল, প্রি-ফ্লাইট চেক, চালানোর নিরাপদ ক্রম (`--demo` → `--dry-run` → আসল) এবং
সাধারণ সমস্যার সমাধান সেখানে আছে।

## দ্রুত শুরু

```bash
pip install pillow            # শুধু wallpaper-এর জন্য (optional)
python -m dp.selfcheck        # Windows-এ চালানোর আগে এই চেকটি চালান
python devil_purge.py --demo  # কোনো কিছু না ছুঁয়ে UI ঘুরে দেখুন
python devil_purge.py         # আসল ব্যবহার (admin হিসেবে চালালে বেশি ধাপ সক্রিয়)
```

CLI ফ্ল্যাগ: `--demo`, `--dry-run`, `--no-elevate`, `--verbose`, `--version`,
**`--no-console`** (কোনো টার্মিনাল নয়), `--console` (ডিবাগ), **`--install-shortcut`** (ডেস্কটপ শর্টকাট)

### 🔇 কোনো টার্মিনাল উইন্ডো দেখা যাবে না
- ডাবল-ক্লিক/শর্টকাট → `pythonw.exe` → কনসোলই নেই
- UAC elevation-এর পরও child প্রসেস `pythonw.exe` দিয়ে চলে
- `winget`/`reg`/`taskkill`/`powershell` সব `CREATE_NO_WINDOW`
- একবার: `python devil_purge.py --install-shortcut` → Desktop-এ কনসোল-হীন লঞ্চার

---

## রিপোর্টের সমস্যা → কীভাবে ঠিক হলো

### 🔴 Critical

| আইটেম | আগে | এখন |
|---|---|---|
| **C1** পুরো `%TEMP%` wipe | সব অ্যাপের temp মুছে যেত | শুধু `%TEMP%\DevilPurge_*` এবং **৭ দিনের পুরোনো** ফাইল; অন্য অ্যাপের temp কখনো ছোঁয়া হয় না, symlink skip |
| **C2** `ignore_errors=True` + সবসময় "Deleted" | মিথ্যা সফলতা | `shutil.rmtree()` ব্যর্থ হলে exception ধরা হয়, তারপর `target.exists()` দিয়ে **যাচাই** করে তবেই "deleted" |
| **C3** path traversal | `root / name` অসুরক্ষিত | `sanitize_component()` + `resolve()` + `relative_to()` + allowed-roots whitelist; ড্রাইভ রুট/`Windows`/`System32` refuse |
| **C4** রেজিস্ট্রি cleanup অচল | `DeleteKey` খালি কী ছাড়ে না | `reg delete /f` (recursive) + আগে `.reg` **backup** + `registry_key_exists()` verification |

### 🟠 High

| আইটেম | সমাধান |
|---|---|
| **H1** দুর্বল `PROTECTED` substring | নতুন `assess_risk()`: `SystemComponent` ফ্ল্যাগ, publisher, driver/runtime কীওয়ার্ড → **safe / caution / protected**; protected কখনো আনইনস্টল হয় না, caution-এ স্পষ্ট সম্মতি লাগে |
| **H2** display-name দিয়ে taskkill | `processes_under()` — install folder-এর ভেতরের `.exe` path মিলিয়ে PID বের করে kill; কিছু না মারলে "Processes terminated" বলা হয় না |
| **H3** কোনো verification ছাড়া "Success" | প্রতিটি ধাপ শেষে effect যাচাই; শেষে `winget list` + ARP key re-check → report: **VERIFIED / PARTIAL / INCOMPLETE** |
| **H4** undo/প্রিভিউ নেই | `create_restore_point()` (প্রথম ধাপ) + **plan preview dialog** + `.reg`/startup backup + "Restore from backup" ব্রাউজার |
| **H5** একসাথে দুটি uninstall | `Executor._lock` single-flight + চলাকালীন সব বাটন disabled |
| **H6** নীরব ক্র্যাশ | rotating log ফাইল + `sys.excepthook` + `threading.excepthook` + error dialog |

### 🟡 Medium

- **M1** — আর কোনো column-position parsing নেই: ইনভেন্টরি আসে **ARP রেজিস্ট্রি** থেকে (localized Windows-এও কাজ করে), winget শুধু `Id` ম্যাপিংয়ের জন্য JSON output দিয়ে।
- **M2** — `--accept-package-agreements` যোগ হয়েছে।
- **M3** — `time.sleep(3)` বাদ; exit code + verification ভিত্তিক।
- **M4** — `dir()` হ্যাক বাদ; selection সরাসরি record object-এ; rescan-এ নিরাপদে reset।
- **M5** — numeric version sort + `#` কলাম আর এলোমেলো হয় না।
- **M6** — elevation-এ সব argument ফরওয়ার্ড হয়; UAC decline করলে স্পষ্ট বার্তা ও limited-mode ব্যাজ।
- **M7** — admin না থাকলে destructive ধাপ (HKLM, services) skip হয়ে **রিপোর্টে দেখা যায়**, লুকানো থাকে না।
- **M8** — Python 3.10+ চেক + `--version`; README/selfcheck-এ স্পষ্ট।
- **M9** — Startup (Run/RunOnce), Scheduled tasks, Services cleanup যোগ হয়েছে।
- **M10** — emoji ফন্ট না থাকলে Consolas fallback।

### 🔵 Low / কোড কোয়ালিটি

- unused import সরানো, ডুপ্লিকেট `ttk.Style` এক জায়গায় (`widgets.style_treeview`), magic numbers → `config.py`
- একক ৯১১-লাইন ফাইল → ১২টি ছোট মডিউল; destructive logic OS-free ও **testable**
- `except Exception: pass` → লগিং সহ হ্যান্ডলিং
- প্রতি ধাপের `StepResult`/`ActionResult` — কেন ব্যর্থ হলো তা ইউজার দেখে

---

## 🧹 শুধু cache/data পরিষ্কার (অ্যাপ রাখুন!)

অনেক সময় অ্যাপ আনইনস্টল করতে হয় না — শুধু তার cache ফোল্ডার বিশাল হয়ে যায়।
**Clean cache only** ঠিক সেটাই করে; অ্যাপ ইনস্টলই থাকে।

**GUI:** উপরের **🧹 CLEAN CACHE ONLY (keep the app)** বাটন →
- স্ক্যান করে দেখায় কোন কোন ফোল্ডার কত জায়গা নিচ্ছে
- প্রতিটি ফোল্ডার আলাদা টিক দিয়ে বাছা যায় (All / None)
- **CLEAR CACHES** চাপলে কেবল টিক দেওয়া cache/log/temp ফোল্ডার মুছে
- শেষে: "Freed X MB — app still installed, caches rebuild on next launch"

**টার্মিনালে:**
```powershell
python devil_purge.py --clean-cache firefox            # দেখায় কী কী আছে (dry run)
python devil_purge.py --clean-cache firefox --apply     # জিজ্ঞাসা করে তারপর মোছে
python devil_purge.py --clean-cache discord --apply --yes
python devil_purge.py --clean-cache-all --apply         # সব অ্যাপের cache
```

### কী মোছে / কী মোছেনা (allow-list)

| মোছে (regenerable) | **কখনোই মোছে না** |
|---|---|
| `Cache`, `cache2`, `GPUCache`, `Code Cache`, `startupCache`, `ShaderCache` | `User Data`, `profiles`, `Local Storage`, `IndexedDB` |
| `Crashpad`, `crashreports`, `dumps`, `minidumps` | `Cookies`, `Login Data`, `Web Data`, `bookmarks` |
| `logs`, `tmp`, `temp`, `.cache`, `service worker`, `blob_storage` | `settings`, `config`, `extensions`, `keys`, `tokens` |
| | `Documents`, `saves`, `workspace`, `backups` |

- প্রতিটি ফোল্ডার **আগে `dp.guard` দিয়ে যাচাই** হয়, তারপর `robust_rmtree` দিয়ে মোছে
- অ্যাপের install folder বা তার parents কখনো target হয় না
- Chromium/Electron-এর গভীর লেআউট (`User Data\Default\Cache`) সাপোর্ট করে,
  কিন্তু `User Data` বা `Default` নিজে **কখনো** মোছে না
- `--apply` ছাড়া কিছুই মোছেনা (ডিফল্ট dry run)
- মোছার পরে যাচাই করা হয় **অ্যাপটি এখনো ইনস্টল আছে** (`app_still_installed`)

## 📊 কোন অ্যাপ কত জায়গা নিচ্ছে

দুটো উপায়ে দেখা যায়:

**১. GUI-তে:** `⚖ Sizes` বাটনে ক্লিক → প্রতিটি অ্যাপের আসল ফোল্ডার মাপা হয়
(install folder + `%LOCALAPPDATA%`/`%APPDATA%` leftovers), তারপর:
- টেবিলে **Disk usage** কলাম (`'~'` = রেজিস্ট্রি অনুমান, `'≥'` = আংশিক স্ক্যান)
- নিচে **মোট জায়গা** ও কতগুলো আসলেই মাপা হয়েছে
- **Disk usage** সামারি ডায়ালগ: র্যাঙ্ক, %, biggest publisher, Devil Purge-এর নিজের
  খরচ (temp sandbox / backups / logs), **Export CSV / JSON**, Copy list

**২. টার্মিনালে (কোনো UI ছাড়াই):**
```powershell
python devil_purge.py --size-report                 # টেবিল প্রিন্ট
python devil_purge.py --size-report --csv sizes.csv # + CSV
python devil_purge.py --size-report --json sizes.json --no-cache
```

উদাহরণ আউটপুট:
```
#  APPLICATION                                     PUBLISHER                   SIZE
1  NVIDIA Graphics Driver 560.94                   NVIDIA Corporation       ~1.0 GB
2  Microsoft Teams                                 Microsoft Corporation  ~500.0 MB
3  Discord                                         Discord Inc.           ~312.5 MB
```

নিরাপত্তা ও নির্ভুলতা:
- সিমলিংক/জাংশন **কখনো follow করা হয় না** (Windows junction লুপে সাইজ ফুলে যেত)
- প্রতি ফোল্ডারে ৬ সেকেন্ডের time budget — বিশাল ফোল্ডারেও UI আটকে যায় না,
  ফলাফলে `≥` চিহ্ন
- পারমিশন নেই এমন ফাইল `skipped` হিসেবে গোনা হয়, ক্র্যাশ নয়
- মাপা মান **৭ দিন cache** থাকে (`%LOCALAPPDATA%\DevilPurge\sizes.json`) —
  পরেরবার তাৎক্ষণিক
- purge শেষে রিপোর্ট দেখায় **কত জায়গা মুক্ত হলো** (`1.2 GB freed`)

## 🌐 ভাষা

UI পুরোপুরি **ইংরেজি**। (আগে বাংলা UI ছিল, কিন্তু Tk-এর fixed-width লেআউটে
কলাম প্রস্থ ও কিছু widget ভেঙে যাচ্ছিল — তাই ইংরেজিতেই রাখা হয়েছে।)

## নতুন ফিচার (রিপোর্টের বাইরে, কিন্তু দরকারি)

- **Preview → Backup → Execute → Verify** ফ্লো
- **Dry run** (কিছু না ছুঁয়ে পুরো প্ল্যান দেখা)
- **Risk badge** প্রতি অ্যাপে + `safe only` ফিল্টার
- **Estimated size** ও মোট tracked GB
- **Activity log** ফাইলে + UI-তে, `log`/`backups` বাটন
- **Demo mode** — Windows ছাড়াও UI চালানো যায়

---

## টেস্টিং

```
$ python -m pytest
273 passed
```

`tests/test_cleaner.py` প্রমাণ করে cache মুছে কিন্তু `profiles/`, `Cookies`,
`Local Storage`, `prefs.js`, `config.json` অক্ষত থাকে — Chromium ও Electron
লেআউট সহ (৩৫টি টেস্ট)।

`tests/test_guard.py` মূলত আপনার **VS Code ঘটনার পুনর্নির্মাণ**: ২৭টি বিপজ্জনক path
(Windows/System32/Desktop/AppData/temp/Common Files/ড্রাইভ রুট…) refuse হয়, ৮টি আসল
অ্যাপ-ফোল্ডার allow হয়, রেজিস্ট্রি ও সার্ভিস guard যাচাই হয়, এবং executor-এ জোর করে
`C:\Windows\System32` পাঠালেও ফাইল অক্ষত থাকে।

`tests/test_windows_paths.py` একটি **fake `winreg`** দিয়ে Windows কোড-পাথ আসলেই চালায়:
ARP রেজিস্ট্রি পড়া, HKLM/HKCU, Startup (Run) কী, `.reg` delete-এর success/absent/denied
ম্যাপিং, winget argv, `--force` পজিশন, `PROGRAMFILES(X86)` resolve, timeout/FileNotFound
হ্যান্ডলিং।

কভার করে: `sanitize_component`, `validate_target` (escaping/refusal), risk engine (driver/runtime/SystemComponent), uninstaller trust, folder look-alike matching, temp sandbox isolation (পুরোনো মোছে / নতুন থাকে / অন্য অ্যাপের ফাইল থাকে), folder delete refusal outside allowed roots, plan-এ কখনো `--force` ডিফল্টে না থাকা, dry-run কিছুই না করা, single-flight lock।

GUI হেডলেস টেস্ট: Xvfb-তে পুরো অ্যাপ + preview ডায়ালগ চালিয়ে স্ক্রিনশট নেওয়া হয়েছে (`docs_screenshot.png`)।

---

## যা এখনো বাকি (সৎ সীমাবদ্ধতা)

1. **Windows-এ রানটাইম টেস্ট করা হয়নি** — এই স্যান্ডবক্স Linux, তাই `winreg`, `Checkpoint-Computer`, `taskkill`, `reg export` পাথগুলো কোড-রিভিউ + মক লেভেলে যাচাই করা, বাস্তবে নয়। **প্রথমে একটি VM-এ চালান**, তারপর `python -m dp.selfcheck`।
2. winget JSON স্কিমা build-ভেদে বদলায় — fallback আছে, তবু পুরোনো winget-এ `Id` ম্যাপিং মিস হতে পারে (তখন vendor uninstaller ব্যবহার হয়, যা বেশি নিরাপদ)।
3. Unsigned Python স্ক্রিপ্ট হিসেবে UAC চাওয়া AV heuristic-এ flag হতে পারে — বিতরণ করলে PyInstaller + code signing করুন।
4. `EstimatedSize` রেজিস্ট্রি মান সব অ্যাপে থাকে না, তাই size আংশিক অনুমান।

---

## পরামর্শ

আগে `--demo`, তারপর `--dry-run`, তারপর VM-এ আসল একটি অ্যাপ (যেমন 7-Zip) দিয়ে যাচাই — সব ঠিক থাকলে তবেই নিয়মিত ব্যবহার।

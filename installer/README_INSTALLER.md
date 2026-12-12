# ইনস্টলার তৈরি ও ব্যবহার (Inno Setup)

লক্ষ্য: **একটি `.exe` ইনস্টলার** — ডাবল-ক্লিক করলে অন্য যেকোনো সফটওয়্যারের মতো
Wizard খুলবে, Install চাপলে অ্যাপ ইনস্টল হবে, Start Menu/Desktop-এ শর্টকাট
তৈরি হবে, এবং Add/Remove Programs থেকে ঠিকমতো আনইনস্টলও হবে।

---

## ০. এক নজরে ফ্লো

```
devil_purge.py  +  dp/
        │  PyInstaller (installer/devil_purge.spec)
        ▼
   dist/DevilPurge.exe            ← কনসোল-হীন, একক ফাইল, আইকন সহ
        │  Inno Setup (installer/devil_purge.iss)
        ▼
installer/output/DevilPurge-Setup-2.1.7.exe   ← বিতরণযোগ্য ইনস্টলার
```

---

## ১. যা লাগবে

| জিনিস | ভার্সন | নোট |
|---|---|---|
| Python | 3.10+ | python.org থেকে, **"Add python.exe to PATH"** টিক দিয়ে |
| PyInstaller | সর্বশেষ | বিল্ড স্ক্রিপ্ট নিজেই ইনস্টল করে |
| Pillow | সর্বশেষ | আইকন/wallpaper-এর জন্য (স্ক্রিপ্ট ইনস্টল করে) |
| **Inno Setup** | **6.0 বা তার বেশি** | https://jrsoftware.org/isdl.php — আপনার PC-তে আছে |

> ইনস্টল করার সময় Inno Setup-এ **"Install Inno Setup Preprocessor"** টিক থাকলে ভালো
> (আমাদের স্ক্রিপ্টে `#define` ব্যবহার হয়েছে)।

---

## ২. এক ধাপে বিল্ড (সবচেয়ে সহজ)

`installer\build_installer.bat`-এ **ডাবল-ক্লিক** করুন। অথবা PowerShell-এ:

```powershell
powershell -ExecutionPolicy Bypass -File installer\build_installer.ps1
```

স্ক্রিপ্টটি চারটি ধাপ করবে, প্রতিটি ব্যর্থতায় স্পষ্ট মেসেজ দিয়ে থামবে:
1. Python ও ইন্টারপ্রেটার যাচাই
2. `pyinstaller` + `pillow` ইনস্টল
3. `dist\DevilPurge.exe` বিল্ড
4. `iscc` দিয়ে `installer\output\DevilPurge-Setup-2.1.7.exe` তৈরি

---

## ৩. হাতে হাতে বিল্ড (নিয়ন্ত্রণ চাইলে)

```powershell
# প্রজেক্ট রুটে
pip install pyinstaller pillow
pyinstaller --noconfirm --clean installer\devil_purge.spec

# ইনস্টলার স্ক্রিপ্ট যাচাই (Windows ছাড়াই চলে, Python দিয়ে)
python installer\check_iss.py

# ইনস্টলার কম্পাইল
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\devil_purge.iss
```

আউটপুট: `installer\output\DevilPurge-Setup-2.1.7.exe`

---

## ৪. ইনস্টলার কী করে

| কাজ | বিস্তারিত |
|---|---|
| ফাইল কপি | `{autopf}\Devil Purge\` (ডিফল্ট: `C:\Program Files\Devil Purge`) |
| শর্টকাট | Start Menu + ঐচ্ছিক Desktop ও Quick Launch |
| Add/Remove Programs | আইকন ও ভার্সন সহ এন্ট্রি |
| Admin | **ইনস্টলের জন্য লাগে না** (`PrivilegesRequired=lowest`); অ্যাপ নিজেই দরকারমতো UAC চায় |
| আর্কিটেকচার | শুধু 64-bit Windows 10/11 |
| আনইনস্টল | `{app}` মুছে, কিন্তু **আপনার ডেটা রাখে কি না জিজ্ঞাসা করে** (`%LOCALAPPDATA%\DevilPurge` — লগ, ব্যাকআপ, সাইজ-ক্যাশ) |
| কনসোল | কখনোই খোলে না (`console=False` in the spec + pythonw-শৈলী লঞ্চ) |

`PrivilegesRequiredOverridesAllowed=dialog` থাকায় ইনস্টলার খোলার সময়
"Install for me only / for all users" — দুটোই বেছে নেওয়া যায়।

---

## ৪.১ আইকন কোথায় কোথায় দেখাবে

একই `.ico` (৭টি সাইজ) চার জায়গায় ব্যবহার হয়, তাই অ্যাপের পরিচয় সবখানে এক:

| জায়গা | কে সেট করে |
|---|---|
| `DevilPurge.exe` ফাইল আইকন | PyInstaller spec (`icon=`) |
| Installer ফাইল ও Add/Remove Programs | `SetupIconFile`, `UninstallDisplayIcon` |
| Start Menu / Desktop শর্টকাট | `[Icons]` → `IconFilename` |
| **চলমান অ্যাপের Taskbar / Alt-Tab / title bar** | `dp/ui.py` `_apply_window_icon()` |

> ⚠️ শেষটি আগে সেট করা ছিল না — ইনস্টল ঠিক থাকলেও Taskbar-এ Tk-এর পালক দেখাত।
> ১৬/২৪/৩২ px এন্ট্রি আলাদা করে আঁকা (ডাউনস্কেল নয়), তাই ছোট সাইজেও খুলি চেনা যায়।
> প্রিভিউ: `assets/devil_purge.png`

আইকন বদলাতে চাইলে: `dp/ui.py`-এর `_apply_window_icon`, `installer/make_icon.py`,
তারপর `python installer/make_icon.py`।

## ৫. বিল্ড যাচাই

```powershell
python installer\check_iss.py     # স্ক্রিপ্টের গঠন, GUID, পাথ, আইকন — সব চেক
python -m pytest tests\test_packaging.py   # ১৪টি প্যাকেজিং টেস্ট
```

`check_iss.py` যা ধরে:
- ভুল/অসম্পূর্ণ GUID (`AppId`) — ইনস্টল/আপগ্রেড ভেঙে দেয়
- অজানা `[Section]`, অনুপস্থিত বাধ্যতামূলক `[Setup]` ডিরেক্টিভ
- না-থাকা `Source:` ফাইল (skip ফ্ল্যাগ ছাড়া)
- `.ico` ছাড়া `SetupIconFile`
- `{#Define}` প্লেসহোল্ডার বাদ দিয়ে ব্রেস-ভারসাম্যহীনতা
- **spec আর iss-এর exe নাম মিলছে কি না** (`DevilPurge.exe`)

---

## ৬. সাধারণ সমস্যা

> পুরো তালিকা: [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md)

| সমস্যা | কারণ | সমাধান |
|---|---|---|
| `iscc` চেনে না | Inno Setup PATH-এ নেই | `build_installer.bat` ডিফল্ট পাথ খোঁজে; নাহলে Inno Setup পুনরায় ইনস্টল |
| `Unknown Bitness value "x64compatible"` | Inno 6.3-এর আগের ভার্সন | `.iss`-এ `ArchitecturesAllowed=x64` করা আছে — তবু হলে Inno Setup 6.4+ তে আপগ্রেড করুন |
| `Source file ... DevilPurge.exe does not exist` | PyInstaller আগে চালানো হয়নি | `build_installer.bat` দিয়ে করুন, বা `pyinstaller` ধাপটি আগে চালান |
| `Cannot find icon file` | `assets\devil_purge.ico` নেই | `python installer\make_icon.py` (বা রিপো থেকে ফাইলটি নিন) |
| SmartScreen/AV সতর্কতা | unsigned exe | কোড সাইন করুন, অথবা ইউজারকে "More info → Run anyway" বলুন; **UPX বন্ধ** রাখা হয়েছে যাতে false positive কমে |
| অ্যাপ খুলছে না, কিছুই দেখা যাচ্ছে না | কনসোল নেই, তাই error দেখা যায় না | `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log` দেখুন, বা `DevilPurge.exe` কে `--console` দিয়ে চালান |
| প্রথম চালুতে ২–৪ সেকেন্ড দেরি | onefile unpack | স্বাভাবিক। চাইলে spec-এ `ONEFILE = False` করে folder-build নিন |

---

## ৭. পরবর্তী সংস্করণ প্রকাশ

1. `dp/config.py` → `VERSION = "2.2.0"`
2. `installer/devil_purge.iss` → `#define MyAppVersion "2.2.0"`
3. `devil_purge.py` → `--version` স্ট্রিং
4. আবার বিল্ড।

> ⚠️ `AppId` **কখনো বদলাবেন না** — এটাই Windows-এর কাছে অ্যাপের পরিচয়;
> বদলালে পুরোনো ভার্সন আলাদা অ্যাপ হিসেবে থেকে যাবে।

`tests/test_packaging.py::test_version_matches_the_app` এই দুটি ভার্সন আলাদা হয়ে
গেলে টেস্ট ফেল করবে — তাই ভুলে যাওয়ার সুযোগ নেই।

---

## ৮. ফাইল তালিকা

```
installer/
├── devil_purge.iss          ← Inno Setup স্ক্রিপ্ট (মূল)
├── devil_purge.spec         ← PyInstaller spec
├── build_installer.bat      ← এক-ক্লিক বিল্ড (Windows)
├── build_installer.ps1      ← একই কাজ, PowerShell-এ
├── check_iss.py             ← কম্পাইলের আগে স্ক্রিপ্ট যাচাই (cross-platform)
└── assets/
    ├── devil_purge.ico      ← ১৬→২৫৬ px, ৭টি সাইজ
    └── devil_purge.png      ← Wizard/ডকুমেন্টেশনের জন্য
```

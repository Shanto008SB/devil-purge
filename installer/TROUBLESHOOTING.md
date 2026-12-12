# 🔧 বিল্ড এরর — যা যা হতে পারে ও সমাধান

`build_installer.bat` চালিয়ে যেকোনো ধাপে আটকালে এই ফাইলটা দেখুন।
এরর মেসেজের **শেষ লাইন কয়েকটা** খুঁজে নিন।

---

## ১. `SyntaxError: invalid syntax` → `installer\devil_purge.spec`
**কারণ:** spec ফাইলটা Python সোর্স; ভুল syntax থাকলে PyInstaller শুরুই করতে পারে না।
**সমাধান:** নতুন `installer\devil_purge.spec` ফাইলটা ব্যবহার করুন। (v2.1.1-এ ঠিক করা
হয়েছে; `tests/test_packaging.py::TestSpecCompiles` এখন এটা পাহারা দেয়।)

একই ধরনের এরর `.iss` বা `.bat`-এ **অদ্ভুত অক্ষর** (`ΓÇª`, `GÇö`) দেখলে —
ফাইলটার line ending বা encoding নষ্ট। রিপো থেকে ফাইলটা আবার কপি করুন।

---

## ১.১ `Parameter "Flags" includes an unknown flag` (Inno Setup)
**কারণ:** `[Icons]` সেকশনে `[Files]`/`[Run]`-এর ফ্ল্যাগ বসানো হয়েছে।
`[Icons]`-এ `shellexec`, `skipifsourcedoesntexist`, `isreadme` **চলে না**।

| সেকশন | ব্যবহারযোগ্য ফ্ল্যাগ |
|---|---|
| `[Files]` | `ignoreversion`, `skipifsourcedoesntexist`, `isreadme`, `recursesubdirs`, … |
| `[Icons]` | `createonlyiffileexists`, `runminimized`, `foldershortcut`, `preventpinning` |
| `[Run]` | `nowait`, `postinstall`, `skipifsilent`, `unchecked`, `shellexec`, … |

**সমাধান:** v2.1.7-এর `.iss` ব্যবহার করুন। `python installer\check_iss.py` চালালে
এখন **কম্পাইলের আগেই** এই ভুলটা ধরা পড়ে — কোন সেকশনে কোন ফ্ল্যাগ অবৈধ, নাম ধরে বলে দেয়।

---

## ২. `'python' is not recognized as an internal or external command`
Python PATH-এ নেই (অথবা শুধু `py` launcher আছে)।
- নতুন স্ক্রিপ্ট নিজেই `py -3` চেষ্টা করে, তাই সাধারণত ঠিক হয়ে যাবে।
- না হলে Python পুনরায় ইনস্টল করে **"Add python.exe to PATH"** টিক দিন।

---

## ৩. `ERROR: Could not find a version that satisfies the requirement pyinstaller`
ইন্টারনেট/প্রক্সি সমস্যা, অথবা পাইথন খুব পুরোনো।
```powershell
python -m pip install --upgrade pip
python -m pip install pyinstaller pillow
```
আউটপুট পাঠালে দেখে দেব।

---

## ৪. `ModuleNotFoundError: No module named 'PIL'`
Pillow ইনস্টল হয়নি। `python -m pip install pillow`

---

## ৫. `ERROR: Inno Setup 6 not found`
ইনস্টল করুন: https://jrsoftware.org/isdl.php
(ইনস্টলের সময় **"Install Inno Setup Preprocessor"** টিক রাখুন)।

---

## ৬. `Unknown Bitness value` / `Unknown ArchitecturesAllowed value`
আপনার Inno Setup ৬.৩-এর পুরোনো। `.iss`-এ `x64` দেওয়া আছে যা ৬.০+ বুঝতে পারে —
তবু এরর এলে Inno Setup ৬.৪+ এ আপগ্রেড করুন।

---

## ৭. `Source file "...\dist\DevilPurge.exe" does not exist`
PyInstaller ধাপ ব্যর্থ হয়েছে। উপরের এরর আগে পড়ুন। শুধু exe বিল্ড করতে:
```powershell
python -m PyInstaller --noconfirm --clean installer\devil_purge.spec
```

---

## ৮. `Cannot find icon file "assets\devil_purge.ico"`
আইকন ফাইলটা নেই বা পাথ ভুল। রিপো থেকে `installer\assets\` ফোল্ডারটা পুরোটা কপি
করুন, অথবা আবার তৈরি করুন:
```powershell
python installer\make_icon.py
```

---

## ৯. `iscc` চলল কিন্তু `output\` ফোল্ডারে কিছু নেই
`[Setup]`-এর `OutputDir=output` — পাথটা `installer\`-এর সাপেক্ষে।
`installer\output\` দেখুন, `dist\` নয়।

---

## ১০. SmartScreen / Antivirus ইনস্টলার আটকে দিল
স্বাভাবিক — exe unsigned। **More info → Run anyway**।
কোড সাইনিং সার্টিফিকেট থাকলে `SignTool` দিয়ে সাইন করুন।

---

## ১০.১ অ্যাপ খুলছে না — প্রথমে এটা করুন

রিপো ফোল্ডারে **`DIAGNOSE.bat`** ডাবল-ক্লিক করুন। এটা `DevilPurge-diagnose.txt`
তৈরি করে (exe আছে কি না, লগের শেষ ৬০ লাইন, কনসোল-সহ লঞ্চের exit code)।
ফাইলটা পাঠালেই সমস্যা ধরা যাবে।

v2.1.7 থেকে আর নীরব মৃত্যু নেই: স্টার্টআপে সমস্যা হলে **ডায়ালগ** দেখাবে এবং
`%LOCALAPPDATA%\DevilPurge\logs\startup-error.txt` লিখবে।

## ১০.২ অ্যাপ খুলছে না — লগে "re-launched with administrator rights" এরপর কিছু নেই

এর মানে: UAC দিয়ে নতুন করে চালু হওয়া কপিটাই মরে যাচ্ছিল, আর পুরোনো কপি নিজে বন্ধ
হয়ে যাচ্ছিল — তাই উইন্ডো নেই, এররও নেই।

**v2.1.7-এ ঠিক করা হয়েছে:** অ্যাপ আর স্টার্টআপে elevation চায় না, তাই সবসময় খুলবে।
admin দরকার হলে উপরের ডানের **○ LIMITED** ব্যাজে ক্লিক করুন (নিশ্চিতকরণের পর
elevated হয়ে আবার খুলবে)। CLI-তে জোর করে চাইতে: `DevilPurge.exe --elevate`।

## ১১. বিল্ড ঠিক হলো কিন্তু অ্যাপ খুলছে না (কিছুই হয় না)
কনসোল নেই, তাই এরর দেখা যায় না। এভাবে চালান:
```powershell
cd D:\dev\devil_purge_pro
python devil_purge.py --console
```
অথবা লগ দেখুন: `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log`

---

## ১২. `PermissionError: [WinError 5]` বিল্ডের সময়
`dist\` বা `build\` ফোল্ডার কোনো চলমান `DevilPurge.exe` আটকে রেখেছে।
Task Manager-এ DevilPurge বন্ধ করুন, নাহলে `build`/`dist` ফোল্ডার মুছে আবার চালান।

---

## 🧪 বিল্ডের আগে নিজে যা যাচাই করতে পারেন

```powershell
python installer\check_iss.py          # .iss স্ক্রিপ্ট
python -m pytest tests\test_packaging.py   # ২০টি প্যাকেজিং টেস্ট
```
দুটোতেই `OK` এলে বিল্ড প্রায় নিশ্চিতভাবে সফল হবে।

#!/usr/bin/env python3
"""
Static validator for devil_purge.iss — catches the mistakes that make iscc fail,
without needing Windows or Inno Setup installed.

    python installer/check_iss.py

Checks:
  * every [Section] is a real Inno Setup section
  * braces/ISPP directives are balanced; AppId is a valid GUID
  * every `Source:` path exists (or is flagged skipifsourcedoesntexist)
  * required [Setup] directives are present
  * layout: OUTPUT dir, icon, exe name consistency with the PyInstaller spec
Exit code 0 = ready to compile, 1 = problems found.
"""
from __future__ import annotations

import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ISS = HERE / "devil_purge.iss"
SPEC = HERE / "devil_purge.spec"

VALID_SECTIONS = {
    "setup", "types", "components", "tasks", "dirs", "files", "icons",
    "ini", "installdelete", "languages", "messages", "custommessages",
    "registry", "run", "uninstalldelete", "uninstallrun", "code",
}
REQUIRED_SETUP = {
    "appid", "appname", "appversion", "defaultdirname", "outputdir",
    "outputbasefilename",
}
# Flags each section accepts. Inno aborts the whole compile on a single
# unknown flag ("Parameter "Flags" includes an unknown flag"), so validate
# them here instead of on the user's machine.
VALID_FLAGS: dict[str, set[str]] = {
    "files": {
        "ignoreversion", "skipifsourcedoesntexist", "isreadme", "replacesameversion",
        "restartreplace", "uninsneveruninstall", "uninsrestartdelete", "onlyifdoesntexist",
        "recursesubdirs", "createallsubdirs", "comparetimestamp", "confirmoverwrite",
        "fontisnttruetype", "solidbreak", "touch", "external", "dontcopy", "nocompression",
        "32bit", "64bit", "gacinstall", "setntfscompression", "unsetntfscompression",
        "allowunsafefiles", "sortfilesbyextension", "sortfilesbyname", "noencryption",
        "noverify", "promptifolder", "deleteafterinstall", "regserver", "regtypelib",
        "sharedfile", "strongassemblyname", "ignoreversion",
    },
    "icons": {
        "createonlyiffileexists", "runminimized", "closeonexit", "dontcloseonexit",
        "foldershortcut", "useapppaths", "runascurrentuser", "preventpinning",
    },
    "run": {
        "nowait", "postinstall", "skipifsilent", "unchecked", "shellexec", "runhidden",
        "runminimized", "runascurrentuser", "waituntilterminated", "32bit", "64bit",
        "skipifdoesntexist", "logoutput", "logoutputannex", "dontlogparameters",
        "restartreplace", "verb", "description",
    },
    "tasks": {
        "checkedonce", "unchecked", "checked", "restart", "donotverify", "exclusive",
    },
    "dirs": {"uninsalwaysuninstall", "uninsneveruninstall", "deleteafterinstall"},
    "uninstalldelete": {"filesandordirs", "files", "dirifempty"},
    "uninstallrun": {"runhidden", "runminimized", "waituntilterminated", "skipifdoesntexist"},
    "registry": {"uninsdeletekey", "uninsdeletekeyifempty", "uninsdeletevalue",
                 "deletekey", "deletevalue", "createvalueifdoesntexist", "dontcreatekey",
                 "noerror", "preservestringtype", "uninsclearvalue"},
}

GUID_RE = re.compile(
    r"^\{?\{?[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
    r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}?$")

problems: list[str] = []
notes: list[str] = []


def fail(message: str) -> None:
    problems.append(message)


def note(message: str) -> None:
    notes.append(message)


def strip_comments(text: str) -> str:
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(";") or stripped.startswith("#") is False and False:
            if stripped.startswith(";"):
                continue
        out.append(line)
    return "\n".join(out)


def main() -> int:
    if not ISS.exists():
        print(f"ERROR: {ISS} not found")
        return 1
    raw = ISS.read_text(encoding="utf-8")
    text = strip_comments(raw)

    # ── 1. defines ───────────────────────────────────────────────
    defines = dict(re.findall(r'^#define\s+(\w+)\s+"(.*)"\s*$', text, re.M))
    for required in ("MyAppName", "MyAppVersion", "MyAppExeName", "MyAppId"):
        if required not in defines:
            fail(f"missing #define {required}")

    app_id = defines.get("MyAppId", "")
    if app_id and not GUID_RE.match(app_id.replace("{{", "{", 1)):
        fail(f"MyAppId is not a valid GUID: {app_id!r} "
             "(Inno needs hex GUID chars; use {{XXXXXXXX-XXXX-….})")
    if app_id and not app_id.startswith("{{"):
        fail("MyAppId must start with '{{' so the brace is escaped")

    app_version = defines.get("MyAppVersion", "0")
    exe_name = defines.get("MyAppExeName", "")
    if not exe_name.lower().endswith(".exe"):
        fail(f"MyAppExeName must end with .exe (got {exe_name!r})")

    # ── 2. sections ──────────────────────────────────────────────
    sections = re.findall(r"^\[(\w+)\]", text, re.M)
    if not sections:
        fail("no [Section] found")
    for section in sections:
        if section.lower() not in VALID_SECTIONS:
            fail(f"unknown section [{section}]")
    for needed in ("Setup", "Files", "Icons", "Languages"):
        if needed.lower() not in [s.lower() for s in sections]:
            fail(f"missing required section [{needed}]")

    # ── 3. [Setup] directives ────────────────────────────────────
    setup_block = re.search(r"^\[Setup\](.*?)(?=^\[\w+\]|\Z)", text, re.M | re.S)
    setup_keys: dict[str, str] = {}
    if setup_block:
        for line in setup_block.group(1).splitlines():
            line = line.strip()
            if not line or line.startswith((";", "#")) or "=" not in line:
                continue
            key, value = line.split("=", 1)
            setup_keys[key.strip().lower()] = value.strip()
    for key in REQUIRED_SETUP:
        if key not in setup_keys:
            fail(f"[Setup] is missing '{key}'")
    # ISPP conditionals mean one key can appear twice (x64 / x64compatible);
    # only the last assignment is compared, values are checked individually.
    for key in ("architecturesallowed", "architecturesinstallin64bitmode"):
        value = setup_keys.get(key, "")
        if value and value not in ("x64", "x86", "x64compatible", "arm64",
                                   "x86compatible", "arm64compatible"):
            fail(f"[Setup] {key}={value} is not a known token")

    output_base = setup_keys.get("outputbasefilename", "")
    if not output_base:
        fail("[Setup] OutputBaseFilename is empty")

    # ── 4. referenced files exist ────────────────────────────────
    for match in re.finditer(r"^Source:\s*\"([^\"]+)\"[^\n]*$", text, re.M):
        rel = match.group(1)
        if "{" in rel:            # constant, resolved at install time
            continue
        target = (HERE / rel.replace("\\", "/")).resolve()
        skip_ok = "skipifsourcedoesntexist" in match.group(0)
        if target.exists():
            continue
        if skip_ok:
            note(f"optional source not present yet: {rel}")
        elif "dist" in rel.lower():
            note(f"build artefact not present yet: {rel} "
                 "(run PyInstaller first — this is expected before the build)")
        else:
            fail(f"Source file missing (and no skip flag): {rel}")

    icon_line = re.search(r"^SetupIconFile=(.+)$", text, re.M)
    if icon_line:
        icon = (HERE / icon_line.group(1).strip().replace("\\", "/")).resolve()
        if not icon.exists():
            fail(f"SetupIconFile not found: {icon_line.group(1).strip()}")
        elif icon.suffix.lower() != ".ico":
            fail("SetupIconFile must be a .ico file")
    else:
        fail("SetupIconFile is missing (installer will look unfinished)")

    # ── 5. consistency with the PyInstaller spec ─────────────────
    if SPEC.exists():
        spec = SPEC.read_text(encoding="utf-8")
        spec_name = re.search(r'name\s*=\s*APP_NAME', spec)
        spec_app = re.search(r'APP_NAME\s*=\s*"([^"]+)"', spec)
        if spec_app and exe_name and spec_app.group(1) + ".exe" != exe_name:
            fail(f"spec builds {spec_app.group(1)}.exe but the installer expects "
                 f"{exe_name}")
        if not spec_name:
            note("spec uses a dynamic exe name — verify dist\\<name>.exe manually")
    else:
        note("devil_purge.spec not found next to the .iss")

    # ── 6. braces balance per directive line ─────────────────────
    # Strip ISPP placeholders ({#Name}) and escaped literals ({{ }}) first —
    # they legitimately contain braces.
    placeholder = re.compile(r"\{#[^}]+\}")
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith(";"):
            continue
        if not stripped.startswith(("Name:", "Source:", "Filename:", "Type:",
                                    "DestDir:", "IconFilename:", "Root:")):
            continue
        probe = placeholder.sub("", stripped)
        probe = probe.replace("{{", "").replace("}}", "")
        # remove quoted strings (paths/descriptions) before counting
        probe = re.sub(r'"[^"]*"', "", probe)
        if probe.count("{") != probe.count("}"):
            fail(f"line {number}: unbalanced {{ }} after removing constants: "
                 f"{stripped[:90]}")

    # ── 7. per-section Flags validation ──────────────────────────
    parts = re.split(r"^\[(\w+)\]", text, flags=re.M)
    # parts: ['', 'Setup', body, 'Files', body, ...]
    current_section = None
    for chunk in parts:
        if chunk.lower() in VALID_SECTIONS:
            current_section = chunk.lower()
            continue
        if current_section is None:
            continue
        allowed = VALID_FLAGS.get(current_section)
        if allowed is None:
            continue
        for line in chunk.splitlines():
            line = line.strip()
            if not line or line.startswith(";"):
                continue
            match = re.search(r"\bFlags:\s*([^;\r\n]+)", line)
            if not match:
                continue
            for flag in match.group(1).split():
                if flag.lower() not in allowed:
                    fail(f"[{current_section}] does not accept the flag "
                         f"'{flag}' (line: {line[:70]})")

    # ── report ───────────────────────────────────────────────────
    print(f"Checked {ISS.name}  (version {app_version})")
    for message in notes:
        print(f"  note : {message}")
    if problems:
        print()
        for message in problems:
            print(f"  FAIL : {message}")
        print(f"\n{len(problems)} problem(s) — iscc would very likely fail.")
        return 1
    print("  OK   : structure, GUID, sections, sources, icon and spec all consistent.")
    print("\nNext:  pyinstaller --noconfirm --clean installer/devil_purge.spec")
    print("       iscc installer/devil_purge.iss")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

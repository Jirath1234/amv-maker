"""ทำให้เว็บนี้เหมือนแอป: เปิดในหน้าต่างของตัวเอง และสร้างไอคอนบน Desktop (python desktop.py)"""
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"


def find_browser():
    """หา Edge/Chrome ในเครื่อง ใช้แค่ตัวแสดงผล ไม่แตะโปรไฟล์ที่ผู้ใช้ใช้อยู่"""
    if sys.platform == "win32":
        for sub in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
                    r"BraveSoftware\Brave-Browser\Application\brave.exe"):
            for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                path = Path(os.environ.get(base, "C:\\")) / sub
                if path.exists():
                    return str(path)
    elif sys.platform == "darwin":
        for name in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"):
            path = Path(f"/Applications/{name}.app/Contents/MacOS/{name}")
            if path.exists():
                return str(path)
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
            if shutil.which(name):
                return shutil.which(name)
    return None


def open_window(url):
    browser = find_browser()
    if browser:
        try:
            subprocess.Popen([browser, f"--app={url}", f"--user-data-dir={ROOT / '.window'}", "--window-size=1440,900",
                              "--no-first-run", "--no-default-browser-check", "--disable-background-mode", "--disable-extensions",
                              "--disable-sync"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)  # ไม่มี Edge/Chrome: เปิดในเบราว์เซอร์ปกติแทน


def make_shortcut():
    if sys.platform == "win32":
        # ส่งที่อยู่ไฟล์ผ่าน environment ชื่อโฟลเดอร์ภาษาไทยหรือมีเว้นวรรคจะได้ไม่พัง
        script = ("$ErrorActionPreference='Stop';$d=[Environment]::GetFolderPath('Desktop');"
                  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'AMV Maker.lnk'));"
                  "$s.TargetPath=$env:AMV_PY;$s.Arguments='\"'+$env:AMV_APP+'\"';$s.WorkingDirectory=$env:AMV_ROOT;"
                  "$s.IconLocation=$env:AMV_ICON;$s.Description='AMV Maker';$s.Save()")
        env = {**os.environ, "AMV_PY": str(Path(sys.executable).with_name("pythonw.exe")), "AMV_APP": str(ROOT / "app.py"),
               "AMV_ROOT": str(ROOT), "AMV_ICON": str(STATIC / "icon.ico")}
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], env=env, check=True)
    elif sys.platform == "darwin":
        app = Path.home() / "Desktop" / "AMV Maker.app" / "Contents"
        (app / "MacOS").mkdir(parents=True, exist_ok=True)
        (app / "Resources").mkdir(exist_ok=True)
        shutil.copy(STATIC / "icon.icns", app / "Resources" / "icon.icns")
        (app / "Info.plist").write_text(
            '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleName</key><string>AMV Maker</string>'
            '<key>CFBundleIdentifier</key><string>local.amv-maker</string><key>CFBundlePackageType</key><string>APPL</string>'
            '<key>CFBundleExecutable</key><string>run</string><key>CFBundleIconFile</key><string>icon</string></dict></plist>', "utf-8")
        run = app / "MacOS" / "run"
        run.write_text(f'#!/bin/bash\nexec "{sys.executable}" "{ROOT / "app.py"}" > "{ROOT / "app.log"}" 2>&1\n', "utf-8")
        run.chmod(0o755)
    else:
        text = ("[Desktop Entry]\nType=Application\nName=AMV Maker\n"
                f'Exec="{sys.executable}" "{ROOT / "app.py"}"\nIcon={STATIC / "icon.png"}\nTerminal=false\nCategories=AudioVideo;\n')
        menu = Path.home() / ".local/share/applications"
        menu.mkdir(parents=True, exist_ok=True)
        for folder in (menu, Path.home() / "Desktop"):
            if folder.is_dir():
                f = folder / "amv-maker.desktop"
                f.write_text(text, "utf-8")
                f.chmod(0o755)


if __name__ == "__main__":
    try:
        make_shortcut()
    except (OSError, subprocess.SubprocessError) as e:
        print("Could not create the desktop icon:", ascii(str(e)))  # ไม่ให้ล้มทั้งโปรแกรม
        sys.exit(1)

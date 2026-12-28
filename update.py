"""อัปเดตตัวเองจาก GitHub ใช้เฉพาะไลบรารีมาตรฐาน เพราะต้องทำงานได้แม้ส่วนประกอบอื่นพัง

app.py เรียก check() และ download() จากนั้นปิดตัวเอง แล้ว `update.py --apply` รับช่วงต่อ:
สำรองไฟล์เดิม -> วางไฟล์ใหม่ -> ลงส่วนประกอบ -> เปิดแอป ถ้าเปิดไม่ขึ้นจะคืนเวอร์ชันเดิมให้
"""
import io
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent
NEW, BACKUP = ROOT / ".update", ROOT / ".backup"
KEEP = {"projects", ".venv", ".window", ".update", ".backup", ".git", "app.log", "settings.json"}   # ห้ามแตะของผู้ใช้
VERSION_URL = "https://raw.githubusercontent.com/{repo}/main/VERSION"
ZIP_URL = "https://codeload.github.com/{repo}/zip/refs/heads/main"
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}


class UpdateError(Exception):
    pass


def current():
    return (ROOT / "VERSION").read_text("utf-8").strip()


def repo():
    f = ROOT / "REPO"
    name = f.read_text("utf-8").strip() if f.exists() else ""
    return name if re.fullmatch(r"[\w.-]+/[\w.-]+", name) else None


def number(v):
    if not re.fullmatch(r"\d+(\.\d+){1,3}", v):
        raise UpdateError("เลขเวอร์ชันบน GitHub ไม่ถูกต้อง")
    return tuple(int(x) for x in v.split("."))


def ssl_context():
    ctx = ssl.create_default_context()
    if sys.platform == "darwin":  # Python บน Mac บางตัวไม่มีใบรับรองมาให้
        from pip._vendor import certifi
        ctx.load_verify_locations(certifi.where())
    return ctx


def fetch(url, limit, timeout):
    with urllib.request.urlopen(url.format(repo=repo()), timeout=timeout, context=ssl_context() if url.startswith("https") else None) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("ไฟล์อัปเดตใหญ่ผิดปกติ")
    return data


def check():
    """คืนเลขเวอร์ชันใหม่ หรือ None ถ้าใช้ตัวล่าสุดอยู่"""
    if not repo():
        return None
    latest = fetch(VERSION_URL, 100, 8).decode("utf-8", "replace").strip()
    return latest if number(latest) > number(current()) else None


def download():
    """โหลดและตรวจไฟล์ใหม่ลง .update ยังไม่แตะไฟล์ที่ใช้อยู่"""
    if (ROOT / ".git").exists():
        raise UpdateError("โฟลเดอร์นี้เป็น git ให้ใช้ git pull แทน จะได้ไม่ทับโค้ดที่แก้ไว้")
    shutil.rmtree(NEW, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(fetch(ZIP_URL, 60_000_000, 60))) as z:
        for item in z.infolist():
            parts = PurePosixPath(item.filename).parts[1:]  # ชั้นแรกคือชื่อ repo
            if item.is_dir() or not parts or parts[0] in KEEP:
                continue
            path = NEW.joinpath(*parts)
            if ".." in parts or "\\" in item.filename or not path.resolve().is_relative_to(NEW.resolve()):
                raise UpdateError("ไฟล์อัปเดตมีที่อยู่ไฟล์แปลกปลอม")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(z.read(item))
    if not all((NEW / f).exists() for f in ("app.py", "update.py", "VERSION", "requirements.txt", "static/index.html")):
        raise UpdateError("ไฟล์อัปเดตไม่ครบ")
    if number((NEW / "VERSION").read_text("utf-8").strip()) <= number(current()):
        raise UpdateError("GitHub ยังส่งไฟล์เวอร์ชันเก่ามา รอสักครู่แล้วลองใหม่")


def spawn(args):
    with open(ROOT / "app.log", "ab") as log:
        return subprocess.Popen([sys.executable, *args], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **QUIET)


def hand_over(port):
    spawn([str(ROOT / "update.py"), "--apply", str(port)])


def listening(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def copy_tree(src, dst):
    for f in sorted(src.rglob("*")):
        if f.is_file():
            to = dst / f.relative_to(src)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, to)
            if to.suffix == ".sh":
                to.chmod(0o755)


def pip():
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", str(ROOT / "requirements.txt")],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True, **QUIET)


def start(port):
    """เปิดแอปแล้วรอจนตอบ คืน True ถ้าขึ้นจริง"""
    os.environ["AMV_PORT"] = str(port)
    app = spawn([str(ROOT / "app.py"), "--restarted"])
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(60):
        time.sleep(.5)
        if app.poll() is not None:
            return False
        try:
            with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
                if json.load(r).get("app") == "amv-maker":
                    return True
        except (OSError, ValueError):
            pass
    app.kill()
    app.wait()
    return False


def apply(port):
    for _ in range(60):
        if not listening(port):
            break
        time.sleep(.25)
    shutil.rmtree(BACKUP, ignore_errors=True)
    files = [f.relative_to(NEW) for f in NEW.rglob("*") if f.is_file()]
    for f in files:
        if (ROOT / f).exists():
            (BACKUP / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / f, BACKUP / f)
    needs = (NEW / "requirements.txt").read_bytes() != (ROOT / "requirements.txt").read_bytes()
    try:
        copy_tree(NEW, ROOT)
        if needs:
            pip()
        ok = start(port)
    except (OSError, subprocess.SubprocessError) as e:
        print("update failed:", ascii(str(e)))
        ok = False
    if not ok:
        print("rolling back")
        for f in files:
            if not (BACKUP / f).exists():
                (ROOT / f).unlink(missing_ok=True)
        copy_tree(BACKUP, ROOT)
        if needs:
            try:
                pip()
            except subprocess.SubprocessError:
                pass
        start(port)
    shutil.rmtree(NEW, ignore_errors=True)


if __name__ == "__main__" and sys.argv[1:2] == ["--apply"]:
    apply(int(sys.argv[2]))

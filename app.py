"""เว็บทำ AMV ที่รันบนเครื่องตัวเอง: python app.py แล้วจะเปิดหน้าต่างแอปให้เอง"""
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path

if sys.stdout is None or sys.stderr is None:  # เปิดจากไอคอน (pythonw) ไม่มีหน้าต่างข้อความ เขียนลงไฟล์แทน
    sys.stdout = sys.stderr = open(Path(__file__).with_name("app.log"), "a", encoding="utf-8", buffering=1)

import numpy as np
from flask import Flask, Response, abort, jsonify, request, send_file

import ai
import analyze
import command
import desktop
import edit
import media
import update

ROOT = Path(__file__).resolve().parent
PROJECTS = Path(os.environ.get("AMV_PROJECTS", ROOT / "projects"))
PORT = int(os.environ.get("AMV_PORT", 8770))
VIDEO_EXT = {".mkv", ".mp4", ".mov", ".avi", ".webm", ".m4v", ".ts", ".m2ts", ".wmv", ".flv"}
SONG_EXT = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".mp4", ".webm"}
DEFAULTS = {"pace": "normal", "order": "loose", "start": 0, "end": 0, "lyric_offset": 0, "skips": [], "focus": [], "blur": [], "blur_auto": True}

AI_FIELDS = {"openings": None, "ai_shots": {}, "ai_segs": [], "ai_moments": None, "ai_key": "", "ai_part": None, "translation": ""}

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.json.ensure_ascii = False
lock = threading.RLock()
jobs = {}   # (project, kind) -> {"state", "progress", "error", "cancel"}


@app.before_request
def local_only():
    # กันเว็บอื่นในเบราว์เซอร์แอบสั่งงานโปรแกรมนี้
    ok = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
    if request.host not in ok:
        abort(403)
    origin = request.headers.get("Origin")
    if request.method not in ("GET", "HEAD") and origin and origin.split("://")[-1] not in ok:
        abort(403)


@app.errorhandler(media.MediaError)
def media_error(e):
    return jsonify(error=str(e)), 400


def fail(msg, code=400):
    return jsonify(error=msg), code


def folder(pid):
    if not re.fullmatch(r"[0-9a-f]{12}", pid) or not (PROJECTS / pid / "project.json").exists():
        abort(404)
    return PROJECTS / pid


def load(pid):
    with lock:
        p = json.loads((folder(pid) / "project.json").read_text("utf-8"))
    # โปรเจกต์จากเวอร์ชันเก่ามีกรอบเบลอได้กรอบเดียว
    o = p["options"] = {**DEFAULTS, **p["options"]}
    if isinstance(o["blur"], dict):
        o["blur"] = [{"id": 1, **o["blur"]}]
    o["blur"] = o["blur"] or []
    for b in o["blur"]:   # บริเวณเริ่มต้นแบบเก่าแคบไป ไม่ถึงซับเพลงที่ชิดขอบจอ
        if (b["x"], b["w"]) == (.08, .84):
            b["x"], b["w"] = .02, .96
    for k, v in AI_FIELDS.items():
        p.setdefault(k, v)
    for c in p["clips"]:
        if c.get("noblur") is True:
            c["noblur"] = [b["id"] for b in o["blur"]]
    return p


def save(pid, **changes):
    with lock:
        p = load(pid)
        p.update(changes)
        tmp = PROJECTS / pid / "project.tmp"
        tmp.write_text(json.dumps(p, ensure_ascii=False), "utf-8")
        os.replace(tmp, PROJECTS / pid / "project.json")
        return p


def running(pid, kind):
    return jobs.get((pid, kind), {}).get("state") == "running"


def start_job(pid, kind, work):
    job = {"state": "running", "progress": 0, "error": None, "cancel": False}
    jobs[(pid, kind)] = job

    def go():
        try:
            work(job)
            job.update(state="done", progress=1)
        except (media.MediaError, ai.AIError) as e:
            job.update(state="error", error=str(e))
        except Exception as e:  # แสดงในหน้าเว็บ ไม่ให้งานค้างเงียบ ๆ
            app.logger.exception("job %s", kind)
            job.update(state="error", error=f"เกิดข้อผิดพลาด: {e}")

    threading.Thread(target=go, daemon=True).start()


def ai_key(p):
    """เปลี่ยนเมื่อเนื้อเพลงหรือคำแปลเปลี่ยน ใช้บอกว่าผลของ AI เก่าไปแล้ว"""
    return hashlib.sha1(json.dumps([[(l["t"], l["text"]) for l in p["lyrics"]], p["translation"], p["files"].get("song")]).encode()).hexdigest()


def public(p):
    out = {k: v for k, v in p.items() if k not in ("shots", "ai_part")}
    out["shots"] = [{k: s[k] for k in ("id", "a", "z", "rank")} for s in p["shots"]] if p["shots"] else None
    out["voice"] = (PROJECTS / p["id"] / "voice.m4a").exists()
    out["ai_stale"] = bool(p["ai_segs"]) and p["ai_key"] != ai_key(p)
    out["oped"] = sorted(edit.oped_ids(p)) if p["shots"] else []
    out["jobs"] = {k: {x: j[x] for x in ("state", "progress", "error", "note") if x in j} for (i, k), j in list(jobs.items()) if i == p["id"]}
    return out


@app.get("/")
def home():
    return send_file(ROOT / "static" / "index.html")


@app.get("/api/projects")
def projects():
    out = []
    for f in PROJECTS.glob("*/project.json"):
        try:
            p = json.loads(f.read_text("utf-8"))
            clips, shots = p.get("clips") or [], p.get("shots")
            c = clips[len(clips) // 3] if clips else None
            jobs_on = [k for (i, k), j in list(jobs.items()) if i == p["id"] and j["state"] == "running"]
            out.append({"id": p["id"], "name": p["name"], "created": p["created"], "changed": f.stat().st_mtime, "clips": len(clips),
                        "video": p["files"].get("video"), "song": p["files"].get("song"), "ready": bool(shots and p.get("song")),
                        "length": sum(x["frames"] for x in clips) / float(edit.Fraction(p["video"]["fps"])) if clips else 0,
                        "cover": c["src"] + c["frames"] // 2 if c else (shots[len(shots) // 3]["a"] + shots[len(shots) // 3]["z"]) // 2 if shots else None,
                        "output": bool(p.get("output")), "jobs": jobs_on})
        except (ValueError, KeyError, TypeError, OSError):
            continue
    return jsonify(sorted(out, key=lambda p: -p["changed"]))


def clean_name(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()[:80]


@app.put("/api/p/<pid>/name")
def rename(pid):
    name = clean_name((request.get_json(silent=True) or {}).get("name"))
    if not name:
        return fail("ใส่ชื่อโปรเจกต์ก่อน")
    return jsonify(public(save(pid, name=name, named=True)))


@app.post("/api/projects")
def create():
    pid = uuid.uuid4().hex[:12]
    (PROJECTS / pid / "thumbs").mkdir(parents=True)
    name = clean_name((request.get_json(silent=True) or {}).get("name"))
    p = {"id": pid, "name": name or "AMV ใหม่", "named": bool(name), "created": time.time(), "files": {}, "options": dict(DEFAULTS),
         "video": None, "shots": None, "song": None, "lyrics": [], "banned": [], "clips": [], "output": None, **AI_FIELDS}
    (PROJECTS / pid / "project.json").write_text(json.dumps(p, ensure_ascii=False), "utf-8")
    return jsonify(public(p))


@app.delete("/api/p/<pid>")
def remove(pid):
    d = folder(pid)
    if any(i == pid and j["state"] == "running" for (i, _), j in list(jobs.items())):
        return fail("ยังมีงานทำอยู่ รอให้เสร็จก่อนแล้วค่อยลบ", 409)
    shutil.rmtree(d, ignore_errors=True)
    return jsonify(ok=True)


@app.get("/api/p/<pid>")
def show(pid):
    return jsonify(public(load(pid)))


@app.put("/api/p/<pid>/file/<kind>")
def upload(pid, kind):
    d = folder(pid)
    name = Path(request.args.get("name", "").replace("\\", "/")).name
    ext = Path(name).suffix.lower()
    if kind == "lyrics":
        raw = request.stream.read(2_000_000)
        rows = analyze.parse_lyrics(analyze.decode_text(raw))
        if not rows:
            return fail("ไม่พบเวลาในไฟล์เนื้อเพลง ต้องเป็น .lrc, .srt, .ass หรือ .vtt ที่มีเวลากำกับ เช่น [00:12.50]เนื้อร้อง")
        p = load(pid)
        return jsonify(public(save(pid, lyrics=rows, files={**p["files"], "lyrics": name})))
    if kind not in ("video", "song"):
        abort(404)
    if ext not in (VIDEO_EXT if kind == "video" else SONG_EXT):
        return fail(f"ไม่รองรับไฟล์ {ext or 'ที่ไม่มีนามสกุล'}")
    if running(pid, kind) or running(pid, "render") or running(pid, "ai") or running(pid, "hear") or running(pid, "voice") or (kind == "video" and running(pid, "subs")):
        return fail("ไฟล์เดิมกำลังถูกใช้งานอยู่ รอสักครู่แล้วลองใหม่", 409)
    size = request.content_length or 0
    if shutil.disk_usage(d).free < size * 1.2 + 5e8:
        return fail("พื้นที่ดิสก์ไม่พอ")
    tmp = d / f"{kind}.{uuid.uuid4().hex[:6]}.part"
    try:
        with open(tmp, "wb") as f:
            shutil.copyfileobj(request.stream, f, 4 << 20)
        if tmp.stat().st_size != size:
            return fail("อัปโหลดไม่ครบ ลองใหม่อีกครั้ง")
        info = media.probe(tmp)
        if kind == "video" and (not info["video"] or info["duration"] < 2):
            return fail("เปิดไฟล์นี้เป็นวิดีโอไม่ได้")
        if kind == "song" and (not info["audio"] or info["duration"] < 5):
            return fail("ไม่พบเสียงเพลงในไฟล์นี้ หรือเพลงสั้นกว่า 5 วินาที")
        for old in d.glob(f"source_{kind}.*"):
            old.unlink()
        path = d / f"source_{kind}{ext}"
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    (d / "voice.m4a").unlink(missing_ok=True)
    p = load(pid)
    change = {"files": {**p["files"], kind: name}, "clips": [], "output": None, "openings": None, "ai_segs": [], "ai_moments": None, "ai_part": None}
    if kind == "video":
        shutil.rmtree(d / "thumbs", ignore_errors=True)
        (d / "thumbs").mkdir()
        (d / "subs.npz").unlink(missing_ok=True)
        save(pid, **change, video={**info["video"], "duration": info["duration"], "file": path.name}, shots=None, banned=[], ai_shots={})
        start_job(pid, "video", lambda job: scan(pid, job))
    else:
        save(pid, **change, song=None, song_file=path.name, **({} if p.get("named") else {"name": Path(name).stem[:80]}))
        start_job(pid, "song", lambda job: listen(pid))
    return jsonify(public(load(pid)))


def scan(pid, job):
    d, v = folder(pid), load(pid)["video"]
    data = media.scan_video(d / v["file"], d / "proxy.mp4", v["fps"], v["duration"], lambda x: job.update(progress=x))
    shots = analyze.find_shots(*data, float(edit.Fraction(v["fps"])))
    if not shots:
        raise media.MediaError("ไม่พบฉากที่ใช้ได้ในวิดีโอนี้ (ภาพมืดหรือนิ่งทั้งไฟล์)")
    save(pid, shots=shots)


def find_subs(pid, progress):
    d, v = folder(pid), load(pid)["video"]
    tmp = d / "subs.part.npz"
    media.scan_subs(d / "proxy.mp4", v["duration"] * float(edit.Fraction(v["fps"])), progress, tmp)
    os.replace(tmp, d / "subs.npz")
    (d / "subs.npy").unlink(missing_ok=True)   # แบบเก่าที่วัดหยาบ


def sub_spans(pid, p):
    grid, masks = media.load_subs(folder(pid) / "subs.npz")
    return {b["id"]: analyze.sub_times(grid, b, media.SUB_STEP, masks) for b in p["options"]["blur"]}


@app.get("/api/p/<pid>/subs")
def subs(pid):
    """ช่วงที่เจอซับในแต่ละกรอบ ครั้งแรกต้องสแกนก่อน (สั่งงานแล้วให้หน้าเว็บรอ)"""
    p = load(pid)
    if not p["shots"]:
        return fail("รอวิเคราะห์วิดีโอก่อน", 409)
    if not (folder(pid) / "subs.npz").exists():
        if jobs.get((pid, "subs"), {}).get("state") == "error" and "retry" not in request.args:
            return jsonify(boxes=None, error=jobs[(pid, "subs")]["error"])
        if not running(pid, "subs"):
            start_job(pid, "subs", lambda job: find_subs(pid, lambda x: job.update(progress=x)))
        return jsonify(boxes=None)
    return jsonify(boxes=sub_spans(pid, p))


def listen(pid):
    d = folder(pid)
    media.to_wav(d / load(pid)["song_file"], d / "song.wav")
    save(pid, song=analyze.analyze_song(media.read_mono(d / "song.wav")))


def openings(pid):
    """ช่วงที่เพลงนี้ดังในอนิเมะ คิดครั้งเดียวแล้วจำไว้"""
    p, d = load(pid), folder(pid)
    if p["openings"] is None:
        try:
            found = analyze.find_song(media.read_mono(d / "song.wav"), media.read_mono(d / p["video"]["file"]))
        except media.MediaError:   # วิดีโอไม่มีเสียง
            found = []
        p = save(pid, openings=found)
    return p["openings"]


# ---------- AI ----------
@app.get("/api/key")
def key_status():
    return jsonify(has=bool(ai.get_key()))


@app.put("/api/key")
def key_save():
    key = str(request.get_json().get("key", "")).strip()
    if not re.fullmatch(r"[\w.-]{20,200}", key):
        return fail("key ไม่ถูกต้อง ลองคัดลอกใหม่ให้ครบทั้งอัน")
    try:
        ai.models(key)
    except ai.AIError as e:
        return fail(str(e))
    ai.set_key(key)
    return jsonify(has=True)


@app.delete("/api/key")
def key_drop():
    ai.set_key(None)
    return jsonify(has=False)


@app.post("/api/p/<pid>/ai")
def ai_start(pid):
    key = ai.get_key()
    if not key:
        return fail("ใส่ key ของ Gemini ก่อน")
    if not ready(load(pid)):
        return fail("ต้องรอวิเคราะห์วิดีโอและเพลงให้เสร็จก่อน", 409)
    if running(pid, "ai"):
        return fail("AI กำลังทำงานอยู่แล้ว", 409)
    save(pid, translation=str(request.get_json().get("translation", "")).strip()[:8000])
    start_job(pid, "ai", lambda job: ask_ai(pid, key, job))
    return jsonify(ok=True)


@app.post("/api/p/<pid>/hear")
def hear_start(pid):
    key = ai.get_key()
    if not key:
        return fail("ใส่ key ของ Gemini ก่อน")
    if not ready(load(pid)):
        return fail("ต้องรอวิเคราะห์วิดีโอและเพลงให้เสร็จก่อน", 409)
    if running(pid, "hear"):
        return fail("AI กำลังฟังอยู่แล้ว", 409)
    start_job(pid, "hear", lambda job: ask_moments(pid, key, job))
    return jsonify(ok=True)


def ask_moments(pid, key, job):
    """ให้ AI ฟังเสียงทั้งตอน หาบทพูดที่ควรเปิดเสียง"""
    client = ai.Client(key, lambda: job["cancel"], lambda text: job.update(note=text))   # ตรวจ key ก่อนทำงานหนัก
    while running(pid, "voice"):
        time.sleep(.3)
    path = folder(pid) / "voice.m4a"
    if not path.exists():
        make_voice(pid)
    job.update(progress=.2)
    bad = [*openings(pid), *load(pid)["options"]["skips"]]
    p = load(pid)
    long = p["video"]["duration"]
    found = ai.hear(client, lambda a, n: media.speech_mp3(path, a, n), long, ai.segments(p["song"], p["lyrics"]), p["translation"],
                    lambda x: job.update(progress=.2 + .75 * x))
    y, out = media.read_mono(path), []
    for m in found:
        a, z = analyze.snap_speech(y, m["start"], m["end"])
        z = min(z, long)
        # ตัดบทพูดใน OP/ED ช่วงที่ไม่เอา และอันที่ซ้อนกับอันที่เด่นกว่า
        if z - a >= 1 and not any(a < v and u < z for u, v in [*bad, *((o["start"], o["end"]) for o in out)]):
            out.append({**m, "start": a, "end": z})
    save(pid, ai_moments=out[:8])


def ask_ai(pid, key, job):
    d, p = folder(pid), load(pid)
    fps = float(edit.Fraction(p["video"]["fps"]))
    oped = openings(pid)
    client = ai.Client(key, lambda: job["cancel"], lambda text: job.update(note=text))
    todo = [s for s in p["shots"] if str(s["id"]) not in p["ai_shots"]]
    if todo:
        near = lambda s, k: s["a"] + int((s["z"] - s["a"]) * k)
        frames = media.grab_frames(d / "proxy.mp4", [near(s, k) for s in todo for k in (.2, .8)], 240, 135)
        sheets = []
        for i in range(0, len(todo), ai.PER_SHEET):
            part = todo[i:i + ai.PER_SHEET]
            img = ai.make_sheet(part, np.array([[frames[near(s, .2)], frames[near(s, .8)]] for s in part]))
            sheets.append(([s["id"] for s in part], media.jpeg(img)))
        ai.describe(client, sheets, lambda found: save(pid, ai_shots={**load(pid)["ai_shots"], **found}),
                    lambda x: job.update(progress=.05 + .7 * x))
    job.update(progress=.75)
    p = load(pid)
    p["openings"] = oped
    stamp = ai_key(p)
    part = p["ai_part"] or {}
    segs = ai.match(client, p["files"]["song"], ai.segments(p["song"], p["lyrics"]), p["shots"], p["ai_shots"], edit.oped_ids(p),
                    p["translation"], fps, lambda x: job.update(progress=.75 + .24 * x),
                    part["done"] if part.get("key") == stamp else (), lambda out: save(pid, ai_part={"key": stamp, "done": out}))
    save(pid, ai_segs=segs, ai_key=stamp, ai_part=None)


@app.post("/api/p/<pid>/retry/<kind>")
def retry(pid, kind):
    """วิเคราะห์ต่อ กรณีปิดโปรแกรมไปกลางคัน"""
    p = load(pid)
    if kind not in p["files"] or kind not in ("video", "song"):
        abort(404)
    if not running(pid, kind):
        start_job(pid, kind, (lambda job: scan(pid, job)) if kind == "video" else (lambda job: listen(pid)))
    return jsonify(ok=True)


@app.delete("/api/p/<pid>/lyrics")
def drop_lyrics(pid):
    files = {k: v for k, v in load(pid)["files"].items() if k != "lyrics"}
    return jsonify(public(save(pid, lyrics=[], files=files)))


@app.put("/api/p/<pid>/lyrics")
def put_lyrics(pid):
    """เนื้อเพลงที่เคาะเวลาในแอป"""
    p = load(pid)
    if not p["song"]:
        return fail("ต้องใส่เพลงก่อน", 409)
    try:
        rows = [(float(r["t"]), float(r["end"]), str(r["text"]).strip()[:300]) for r in request.get_json()["rows"][:1000]]
        if not rows or any(not 0 <= a < z <= 86400 or not w for a, z, w in rows):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return fail("เวลาเนื้อเพลงไม่ถูกต้อง ลองเคาะบรรทัดที่เวลาสลับกันใหม่")
    rows = analyze.mark_hooks([{"t": a, "end": z, "text": w} for a, z, w in sorted(rows)])
    return jsonify(public(save(pid, lyrics=rows, files={**p["files"], "lyrics": "เนื้อเพลงที่เคาะในแอป"})))


@app.get("/api/p/<pid>/lyrics.srt")
def lyrics_srt(pid):
    p = load(pid)
    text = analyze.to_srt(p["lyrics"], p["options"]["lyric_offset"])
    return send_file(io.BytesIO(text.encode("utf-8-sig")), mimetype="application/x-subrip", as_attachment=True,
                     max_age=0, download_name=f"{p['name']}.srt")


def clean_box(r):
    b = {"id": int(r["id"]), **{k: float(r[k]) for k in "xywh"}}
    if not all(0 <= b[k] <= 1 for k in "xywh"):
        raise ValueError
    b["w"], b["h"] = max(.02, b["w"]), max(.02, b["h"])
    return {**b, "x": min(b["x"], 1 - b["w"]), "y": min(b["y"], 1 - b["h"])}


def clean_options(raw):
    def num(v, lo, hi):
        v = float(v or 0)
        if not lo <= v <= hi:
            raise ValueError
        return v
    o = {"pace": raw["pace"], "order": raw["order"], "start": num(raw["start"], 0, 86400), "end": num(raw["end"], 0, 86400),
         "lyric_offset": num(raw["lyric_offset"], -60, 60),
         "skips": [[num(a, 0, 86400), num(z, 0, 86400)] for a, z in raw["skips"]][:20],
         "focus": [[num(a, 0, 86400), num(z, 0, 86400)] for a, z in raw.get("focus") or []][:60], "blur": [], "blur_auto": bool(raw.get("blur_auto", True))}
    for r in (raw.get("blur") or [])[:6]:
        o["blur"].append(clean_box(r))
    if o["pace"] not in edit.PACE or o["order"] not in ("story", "loose", "mix"):
        raise ValueError
    return o


def ready(p):
    return p["shots"] and p["song"]


@app.post("/api/p/<pid>/plan")
def plan(pid):
    body = request.get_json()
    p = load(pid)
    if not ready(p):
        return fail("ต้องรอวิเคราะห์วิดีโอและเพลงให้เสร็จก่อน", 409)
    try:
        p["options"] = clean_options(body["options"])
        p["banned"] = [int(i) for i in body.get("banned", [])]
    except (KeyError, TypeError, ValueError):
        return fail("ค่าที่ตั้งไว้ไม่ถูกต้อง ลองตรวจเวลาที่กรอกอีกครั้ง")
    p["openings"] = openings(pid)
    clips = edit.make_edit(p)
    if not clips:
        return fail("ไม่เหลือฉากให้ใช้เลย ลองลดช่วงที่ข้าม หรือเลิกแบนบางฉาก")
    return jsonify(public(save(pid, options=p["options"], banned=p["banned"], clips=clips)))


def clean_clips(p, raw):
    """คลิปต้องต่อกันสนิทตั้งแต่เฟรม 0 ยาวเท่าช่วงเพลงที่เลือก และอ้างถึงฉากที่มีจริง"""
    byid, at, out = {s["id"]: s for s in p["shots"]}, 0, []
    for c in raw:
        c = {**{k: int(c[k]) for k in ("at", "frames", "shot", "src")}, **{k: [int(x) for x in c[k]][:20] for k in ("noblur", "doblur") if c.get(k)},
             **({"boxes": [clean_box(b) for b in c["boxes"][:8]]} if c.get("boxes") else {}),
             **({"sound": min(1.5, max(.1, float(c["sound"]))), "duck": min(1, max(0, float(c["duck"])))} if c.get("sound") else {}),
             **({"fade": min(48, max(3, int(c["fade"])))} if c.get("fade") and out else {})}
        s = byid[c["shot"]]
        if c["at"] != at or c["frames"] < 1 or not s["a"] <= c["src"] < s["z"]:
            raise ValueError
        at += c["frames"]
        out.append(c)
    a, z = edit.song_range(p)
    if not out or abs(at - (z - a) * float(edit.Fraction(p["video"]["fps"]))) > 1:
        raise ValueError
    return out


@app.put("/api/p/<pid>/clips")
def put_clips(pid):
    body = request.get_json()
    with lock:
        p = load(pid)
        try:
            p["options"] = clean_options(body["options"])
            save(pid, options=p["options"], clips=clean_clips(p, body["clips"]), banned=[int(i) for i in body["banned"]])
        except (KeyError, TypeError, ValueError):
            return fail("ข้อมูลไทม์ไลน์ไม่ตรงกัน ลองรีเฟรชหน้าเว็บ")
    return jsonify(ok=True)


@app.put("/api/p/<pid>/options")
def put_options(pid):
    """เก็บค่าที่ตั้งไว้ก่อนมีไทม์ไลน์ (หลังจากนั้นบันทึกพร้อมคลิป)"""
    if load(pid)["clips"]:
        return fail("ใช้ได้ก่อนจัดฉากเท่านั้น", 409)
    try:
        return jsonify(options=save(pid, options=clean_options(request.get_json()["options"]))["options"])
    except (KeyError, TypeError, ValueError):
        return fail("ค่าที่ตั้งไว้ไม่ถูกต้อง")


@app.post("/api/p/<pid>/command")
def do_command(pid):
    p, body = load(pid), request.get_json()
    if not ready(p):
        return fail("รอวิเคราะห์วิดีโอและเพลงให้เสร็จก่อน แล้วค่อยสั่ง", 409)
    try:
        o, reply, replan, action = command.run(str(body["text"])[:300], clean_options(body["options"]), p, int(body["clip"]))
        return jsonify(options=clean_options(o) if replan is not None else None, reply=reply, replan=bool(replan), action=action)
    except (KeyError, TypeError, ValueError):
        return fail("ค่าในคำสั่งไม่ถูกต้อง ลองตรวจตัวเลขอีกครั้ง")


@app.post("/api/p/<pid>/swap")
def swap(pid):
    body = request.get_json()
    p = load(pid)
    try:
        clips, i = clean_clips(p, body["clips"]), int(body["index"])
        p["banned"] = [int(x) for x in body["banned"]]
        if not 0 <= i < len(clips):
            raise ValueError
        got = edit.swap(p, clips, i, [int(x) for x in body["avoid"]])
    except (KeyError, TypeError, ValueError):
        return fail("ข้อมูลไทม์ไลน์ไม่ตรงกัน ลองรีเฟรชหน้าเว็บ")
    if got:  # ฉากใหม่ ไม่ใช้ค่าเบลอที่ตั้งไว้กับฉากเดิม
        got = {k: v for k, v in got.items() if k not in ("noblur", "doblur", "boxes", "sound", "duck")}
    return jsonify(got) if got else fail("ไม่มีฉากอื่นที่ยาวพอสำหรับช่องนี้ ลองแบ่งคลิปก่อน")


@app.post("/api/p/<pid>/suggest")
def suggest(pid):
    """ฉากที่น่าจะเข้ากับช่องนี้ ให้เลือกจากหลายอัน"""
    body = request.get_json()
    p = load(pid)
    try:
        clips, i = clean_clips(p, body["clips"]), int(body["index"])
        if not 0 <= i < len(clips):
            raise ValueError
        return jsonify(edit.suggest(p, clips, i, [int(x) for x in body["avoid"]]))
    except (KeyError, TypeError, ValueError):
        return fail("ข้อมูลไทม์ไลน์ไม่ตรงกัน ลองรีเฟรชหน้าเว็บ")


@app.post("/api/p/<pid>/events")
def events(pid):
    """เหตุการณ์อื่นที่ใส่แทนทั้งช่วงได้"""
    body = request.get_json()
    p = load(pid)
    try:
        clips, i = clean_clips(p, body["clips"]), int(body["index"])
        if not 0 <= i < len(clips):
            raise ValueError
        return jsonify(edit.events(p, clips, i, [int(x) for x in body["avoid"]]))
    except (KeyError, TypeError, ValueError):
        return fail("ข้อมูลไทม์ไลน์ไม่ตรงกัน ลองรีเฟรชหน้าเว็บ")


@app.get("/media/<pid>/<name>")
def serve(pid, name):
    if name not in ("proxy.mp4", "song.wav", "voice.m4a"):
        abort(404)
    path = folder(pid) / name
    if not path.exists():
        abort(404)
    return send_file(path, conditional=True, max_age=0)


thumb_slots = threading.Semaphore(4)


@app.get("/thumb/<pid>/<int:frame>.jpg")
def thumb(pid, frame):
    d = folder(pid)
    path = d / "thumbs" / f"{frame}.jpg"
    if not path.exists():
        if not (d / "proxy.mp4").exists():
            abort(404)
        with thumb_slots:
            tmp = d / "thumbs" / f"{frame}.{uuid.uuid4().hex[:6]}.jpg"
            fps = float(edit.Fraction(load(pid)["video"]["fps"]))
            try:
                media.grab_thumb(d / "proxy.mp4", (frame - .25) / fps, tmp)
                os.replace(tmp, path)
            except OSError:
                abort(404)
    return send_file(path, max_age=3600)


def make_voice(pid):
    d = folder(pid)
    tmp = d / "voice.part.m4a"
    try:
        media.make_voice(d / load(pid)["video"]["file"], d / "song.wav", tmp)
        os.replace(tmp, d / "voice.m4a")
    finally:
        tmp.unlink(missing_ok=True)


@app.post("/api/p/<pid>/voice")
def voice(pid):
    """เตรียมเสียงจากอนิเมะ ทำครั้งแรกที่เปิดเสียงฉาก"""
    if not ready(load(pid)):
        return fail("ต้องรอวิเคราะห์วิดีโอและเพลงให้เสร็จก่อน", 409)
    if not (folder(pid) / "voice.m4a").exists() and not running(pid, "voice"):
        start_job(pid, "voice", lambda job: make_voice(pid))
    return jsonify(ok=True)


@app.post("/api/p/<pid>/render")
def render(pid):
    height = request.get_json().get("height")
    if height not in (720, 1080, 2160):
        return fail("ความละเอียดไม่ถูกต้อง")
    p = load(pid)
    if not ready(p) or not p["clips"]:
        return fail("ยังไม่มีไทม์ไลน์ให้เรนเดอร์", 409)
    if running(pid, "render"):
        return fail("กำลังเรนเดอร์อยู่แล้ว", 409)
    d = folder(pid)

    def work(job):
        tmp = d / "output.part.mp4"
        spans = None
        if p["options"]["blur"] and p["options"]["blur_auto"]:
            while running(pid, "subs"):
                time.sleep(.3)
            if not (d / "subs.npz").exists():
                find_subs(pid, lambda x: None)
            spans = sub_spans(pid, p)
        song, start, mixed = d / "song.wav", edit.song_range(p)[0], d / "mix.part.wav"
        try:
            if any(c.get("sound") for c in p["clips"]):
                while running(pid, "voice"):
                    time.sleep(.3)
                if not (d / "voice.m4a").exists():
                    make_voice(pid)
                media.mix(song, d / "voice.m4a", p["clips"], edit.Fraction(p["video"]["fps"]), start, mixed)
                song, start = mixed, 0
            media.render(d / p["video"]["file"], song, tmp, p["video"], p["clips"], start,
                         height, lambda x: job.update(progress=x), lambda: job["cancel"], p["options"]["blur"], spans, edit.fades(p, p["clips"]))
            os.replace(tmp, d / "output.mp4")
        finally:
            tmp.unlink(missing_ok=True)
            mixed.unlink(missing_ok=True)
        save(pid, output={"at": time.time(), "height": media.output_size(p["video"], height)[1],
                          "size": (d / "output.mp4").stat().st_size})

    start_job(pid, "render", work)
    return jsonify(ok=True)


@app.post("/api/p/<pid>/cancel/<kind>")
def cancel(pid, kind):
    if (pid, kind) in jobs:
        jobs[(pid, kind)]["cancel"] = True
    return jsonify(ok=True)


@app.get("/api/p/<pid>/download")
def download(pid):
    path = folder(pid) / "output.mp4"
    if not path.exists():
        abort(404)
    return send_file(path, as_attachment=True, max_age=0, download_name=f"{load(pid)['name']} - AMV.mp4")


# ---------- เปิด/ปิดเหมือนแอป ----------
RUN = uuid.uuid4().hex   # เปลี่ยนทุกครั้งที่เปิดโปรแกรม
windows = {"open": 0, "seen": False, "left": 0.0}


@app.get("/api/ping")
def ping():
    return jsonify(app="amv-maker", version=update.current(), run=RUN)


@app.get("/api/update")
def update_check():
    try:
        return jsonify(current=update.current(), latest=update.check())
    except (OSError, ValueError, update.UpdateError) as e:  # ไม่มีเน็ตก็ใช้งานต่อได้ปกติ
        app.logger.info("update check: %s", e)
        return jsonify(current=update.current(), latest=None)


@app.post("/api/update")
def update_now():
    if any(j["state"] == "running" for j in list(jobs.values())):
        return fail("ยังมีงานทำอยู่ รอให้เสร็จก่อนแล้วค่อยอัปเดต", 409)
    try:
        update.download()
        update.hand_over(PORT)
    except update.UpdateError as e:
        return fail(str(e))
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        app.logger.warning("update: %s", e)
        return fail("โหลดอัปเดตไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้วลองใหม่")
    threading.Timer(1, os._exit, [0]).start()
    return jsonify(ok=True)


@app.get("/api/alive")
def alive():
    """หน้าต่างต่อค้างไว้ตลอด พอปิดหน้าต่าง สายหลุด โปรแกรมจะรู้ว่าปิดตัวเองได้แล้ว"""
    def beat():
        with lock:
            windows["open"] += 1
            windows["seen"] = True
        try:
            while True:
                yield ": ok\n\n"
                time.sleep(2)
        finally:
            with lock:
                windows["open"] -= 1
                windows["left"] = time.monotonic()
    return Response(beat(), mimetype="text/event-stream")


def quit_when_closed():
    while True:
        time.sleep(1)
        with lock:
            idle = windows["seen"] and not windows["open"] and time.monotonic() - windows["left"] > 8
            # ปิดหน้าต่างระหว่างเรนเดอร์: ทำให้เสร็จก่อนค่อยปิด
            if idle and not any(j["state"] == "running" for j in list(jobs.values())):
                os._exit(0)


def find_port():
    """คืน (พอร์ต, เปิดโปรแกรมอยู่แล้วไหม)"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port in range(PORT, PORT + 10):
        with socket.socket() as s:
            s.settimeout(1)
            if s.connect_ex(("127.0.0.1", port)):
                return port, False
        try:
            # หัว Host ต้องตรงพอร์ต โปรแกรมเราถึงจะตอบ
            with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
                if json.load(r).get("app") == "amv-maker":
                    return port, True
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass
    raise RuntimeError("หาพอร์ตว่างไม่ได้")


def main():
    global PORT
    PORT, already = find_port()
    url, show = f"http://localhost:{PORT}", "--no-browser" not in sys.argv
    if already:
        if show:
            desktop.open_window(url)
        return
    PROJECTS.mkdir(exist_ok=True)
    for left in PROJECTS.glob("*/*.part*"):
        left.unlink(missing_ok=True)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(f"\n  AMV Maker ทำงานที่ {url}\n  ปิดหน้าต่างแอปแล้วโปรแกรมจะปิดเอง\n")
    if show and "--restarted" not in sys.argv:  # หลังอัปเดต หน้าต่างเดิมยังเปิดอยู่
        threading.Timer(1, desktop.open_window, [url]).start()
    if show:
        threading.Thread(target=quit_when_closed, daemon=True).start()
    app.run("127.0.0.1", PORT, threaded=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"เปิดโปรแกรมไม่ได้: {e}", "AMV Maker", 16)
        raise

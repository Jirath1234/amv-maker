"""ให้ Gemini ช่วยดูว่าฉากไหนเข้ากับความหมายของเพลง

ใช้คำขอน้อยที่สุดเพราะแบบฟรีจำกัดต่อวัน:
1) describe()  รุ่น Flash-Lite ดูภาพย่อรวมเป็นแผ่น แผ่นละ 15 ฉาก แล้วบรรยายสั้น ๆ (ทำครั้งเดียวต่อวิดีโอ)
2) match()     รุ่น Flash อ่านเนื้อเพลง คำแปล และคำบรรยายฉาก แล้วให้คะแนนฉากของแต่ละประโยค
"""
import base64
import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

import update

BASE = "https://generativelanguage.googleapis.com/v1beta"
SETTINGS = Path(os.environ.get("AMV_SETTINGS", Path(__file__).with_name("settings.json")))
MOODS = ["happy", "sad", "love", "lonely", "hope", "tense", "angry", "epic", "calm", "funny", "mysterious", "nostalgic"]
PER_SHEET, SHEETS = 15, 4
SLOW, TOTAL = 150, 420   # วินาที: รอคำตอบหนึ่งครั้ง / รอรวมต่อหนึ่งงานย่อย
BUSY = "Gemini ตอบช้าหรือไม่ว่างตอนนี้ ส่วนที่ทำไปแล้วเก็บไว้ให้ รอสักพักแล้วกดทำต่อได้"


class AIError(Exception):
    """ข้อความที่แสดงให้ผู้ใช้อ่านได้เลย"""


class Slow(Exception):
    """รอนานเกินกำหนด"""


class Blocked(Exception):
    """ตอบไม่ได้เพราะตัวกรองหรือคำตอบยาวเกิน ลองแบ่งงานให้เล็กลงได้"""


# ---------- key ----------
def get_key():
    try:
        return json.loads(SETTINGS.read_text("utf-8")).get("gemini_key") or None
    except (OSError, ValueError):
        return None


def set_key(key):
    if key:
        SETTINGS.touch(mode=0o600)
        SETTINGS.write_text(json.dumps({"gemini_key": key}), "utf-8")
    else:
        SETTINGS.unlink(missing_ok=True)


# ---------- เรียก API ----------
def _http(path, key, body=None, timeout=240):
    req = urllib.request.Request(f"{BASE}/{path}", headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req, timeout=timeout, context=update.ssl_context() if BASE.startswith("https") else None) as r:
        return json.loads(r.read())


def _error(e):
    try:
        return json.loads(e.read())["error"]
    except (ValueError, KeyError, TypeError, OSError):
        return {}


def models(key):
    """เลือกรุ่นจากรายชื่อจริงตอนนั้น ชื่อรุ่นเปลี่ยนบ่อย จึงไม่เขียนตายตัว"""
    names, token = [], ""
    try:
        while True:
            r = _http("models?pageSize=1000" + (f"&pageToken={token}" if token else ""), key, timeout=30)
            names += [m["name"].split("/")[-1] for m in r.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
            token = r.get("nextPageToken")
            if not token:
                break
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            raise AIError("key นี้ใช้ไม่ได้ ลองคัดลอกใหม่ให้ครบทั้งอัน") from None
        raise AIError(f"Gemini ไม่ตอบ (รหัส {e.code}) ลองใหม่อีกครั้ง") from None
    except OSError:
        raise AIError("ติดต่อ Gemini ไม่ได้ ตรวจอินเทอร์เน็ต") from None

    def ranked(suffix):
        found = [(tuple(int(x) for x in m[1].split(".")), n) for n in names if (m := re.fullmatch(rf"gemini-(\d+(?:\.\d+)?)-{suffix}", n))]
        return [n for _, n in sorted(found, reverse=True)]
    flash, lite = ranked("flash")[:2], ranked("flash-lite")[:2]
    if not flash and not lite:
        raise AIError("key นี้ไม่มีรุ่น Flash ให้ใช้")
    return {"see": lite + flash, "think": flash + lite}


class Client:
    def __init__(self, key, cancelled, note):
        self.key, self.cancelled, self.note = key, cancelled, note
        self.models = models(key)
        self.spent = set()   # รุ่นที่โควตาวันนี้หมดหรือใช้ไม่ได้
        self.daily = False

    def wait(self, sec):
        end = time.monotonic() + sec
        while True:
            if self.cancelled():
                raise AIError("หยุดแล้ว ส่วนที่ทำไปแล้วเก็บไว้ให้ กดต่อได้")
            if time.monotonic() >= end:
                return
            time.sleep(.3)

    def send(self, path, body, limit):
        """ส่งคำขอในเธรดแยก กดหยุดได้ทันที และบอกให้เห็นว่ารอมานานแค่ไหน"""
        box, begin = {}, time.monotonic()

        def go():
            try:
                box["ok"] = _http(path, self.key, body, limit + 5)
            except Exception as e:
                box["error"] = e
        t = threading.Thread(target=go, daemon=True)
        t.start()
        try:
            while t.is_alive():
                t.join(.2)
                self.wait(0)
                took = time.monotonic() - begin
                if t.is_alive() and took > limit:
                    raise Slow
                if took >= 5:
                    self.note(f"รอ Gemini ตอบ {took:.0f} วินาที")
        finally:
            self.note("")
        if "error" in box:
            e = box["error"]
            raise Slow if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError) else e
        return box["ok"]

    def ask(self, kind, parts, schema, slow=None):
        """slow = รอคำตอบได้กี่วินาทีต่อคำขอ เกินนี้เปลี่ยนรุ่น ทุกรุ่นรวมกันไม่เกิน TOTAL"""
        body = {"contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema}}
        begin, limit = time.monotonic(), slow or SLOW
        for model in self.models[kind]:
            if model in self.spent:
                continue
            for attempt in range(4):
                self.wait(0)
                left = TOTAL - (time.monotonic() - begin)
                if left < min(20, limit):
                    raise AIError(BUSY)
                try:
                    return self.read(self.send(f"models/{model}:generateContent", body, min(limit, left)))
                except Slow:
                    self.spent.add(model)
                    break
                except urllib.error.HTTPError as e:
                    err = _error(e)
                    details = json.dumps(err.get("details", []))
                    if e.code == 429 and ("PerDay" in details or "limit: 0" in err.get("message", "") or attempt == 3):
                        self.spent.add(model)
                        self.daily = self.daily or "PerDay" in details
                        break
                    if e.code == 429:
                        m = re.search(r'"retryDelay": "([\d.]+)s"', details)
                        delay = min(70, float(m[1]) + 1 if m else 15 * (attempt + 1))
                        self.note(f"ใช้ถี่เกินโควตาฟรี รอ {delay:.0f} วินาทีแล้วทำต่อเอง")
                        self.wait(delay)
                        self.note("")
                    elif e.code >= 500 and attempt < 2:
                        self.note("Gemini ไม่ว่าง กำลังลองใหม่")
                        self.wait(4 * (attempt + 1))
                    elif e.code in (404, 403) or e.code >= 500:
                        self.spent.add(model)
                        break
                    elif "API_KEY_INVALID" in details:
                        raise AIError("key ใช้ไม่ได้แล้ว ใส่ key ใหม่อีกครั้ง") from None
                    else:
                        raise AIError(f"Gemini ไม่รับคำขอ: {err.get('message', e.code)}"[:300]) from None
                except (OSError, ValueError, http.client.HTTPException):
                    if attempt >= 2:
                        raise AIError("ติดต่อ Gemini ไม่สำเร็จ ส่วนที่ทำไปแล้วเก็บไว้ให้ กดต่อได้") from None
                    self.wait(3)
        raise AIError("โควตาฟรีของวันนี้หมดแล้ว ส่วนที่ทำไปแล้วเก็บไว้ให้ พรุ่งนี้กดต่อได้" if self.daily else BUSY)

    @staticmethod
    def read(r):
        cand = (r.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []) if not p.get("thought"))
        if not text or cand.get("finishReason") not in (None, "STOP"):
            raise Blocked(cand.get("finishReason") or r.get("promptFeedback", {}).get("blockReason") or "empty")
        try:
            return json.loads(text)
        except ValueError:
            raise Blocked("bad json") from None


# ---------- 1) ดูฉาก ----------
FONT = {c: [int(x) for x in v] for c, v in {
    "0": "75557", "1": "26227", "2": "71747", "3": "71717", "4": "55711", "5": "74717", "6": "74757", "7": "71122", "8": "75757", "9": "75717"}.items()}


def draw_number(img, n, x, y, k=4):
    """วาดเลขฉากด้วยฟอนต์จุด 3x5 จะได้ไม่ต้องพึ่งไลบรารีรูปภาพ"""
    text = str(n)
    img[y - 4:y + 5 * k + 4, x - 4:x + len(text) * 4 * k + 2] = 0
    for i, ch in enumerate(text):
        for r, bits in enumerate(FONT[ch]):
            for c in range(3):
                if bits >> (2 - c) & 1:
                    img[y + r * k:y + (r + 1) * k, x + (i * 4 + c) * k:x + (i * 4 + c + 1) * k] = (255, 230, 0)


def make_sheet(shots, frames):
    """แผ่นภาพ 3x5 ช่อง ช่องละหนึ่งฉาก (ภาพต้นฉากกับท้ายฉากคู่กัน)"""
    h, w = frames.shape[2:4]
    sheet = np.full((5 * (h + 6), 3 * (2 * w + 10), 3), 90, np.uint8)
    for i, s in enumerate(shots):
        y, x = (i // 3) * (h + 6), (i % 3) * (2 * w + 10)
        sheet[y:y + h, x:x + w], sheet[y:y + h, x + w:x + 2 * w] = frames[i]
        draw_number(sheet, s["id"], x + 8, y + 8)
    return sheet[:((len(shots) + 2) // 3) * (h + 6)]


SEE = """These contact sheets come from one anime episode. Each cell is one shot: its start frame (left) and end frame (right). The yellow number in the cell's corner is the shot id.
For every shot return:
- id: the yellow number
- d: what happens, in Thai, at most 12 words: who (appearance), action, expression, place
- moods: 1-3 moods the shot conveys
- credit: true if opening/ending credits or a show logo is written on the image (dialogue subtitles do not count)
- weird: true if it would look odd in a music video: transition or motion blur, title card, eyecatch, preview card, unreadable close-up, nearly empty frame
- new: true if the place or time has changed since the shot with the previous id, so a new scene of the story starts here. Cutting between people who are in the same conversation or action is NOT a new scene. For the first id in the list answer false
Return exactly one entry for each of these ids: """
SEE_SCHEMA = {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["id", "d", "moods", "credit", "weird", "new"], "properties": {
    "id": {"type": "INTEGER"}, "d": {"type": "STRING"}, "moods": {"type": "ARRAY", "items": {"type": "STRING", "enum": MOODS}},
    "credit": {"type": "BOOLEAN"}, "weird": {"type": "BOOLEAN"}, "new": {"type": "BOOLEAN"}}}}


def describe(client, sheets, save, progress):
    """sheets: [(รายการ id, jpeg)] ตัวไหนโดนบล็อกจะแบ่งครึ่งแล้วลองใหม่"""
    total, done = max(1, len(sheets)), 0
    stack = [sheets[i:i + SHEETS] for i in range(0, len(sheets), SHEETS)][::-1]
    while stack:
        group = stack.pop()
        ids = [i for g, _ in group for i in g]
        parts = [{"text": SEE + ", ".join(map(str, ids))}]
        parts += [{"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(j).decode()}} for _, j in group]
        try:
            rows = client.ask("see", parts, SEE_SCHEMA)
        except Blocked:
            if len(group) > 1:
                stack += [group[len(group) // 2:], group[:len(group) // 2]]
                continue
            rows = []   # แผ่นเดียวก็ยังไม่ได้: ข้าม ฉากพวกนี้จะเลือกด้วยวิธีเดิม
        found = {}
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict) and r.get("id") in ids:
                found[str(r["id"])] = {"d": str(r.get("d", ""))[:160], "moods": [m for m in r.get("moods") or [] if m in MOODS][:3],
                                       "credit": bool(r.get("credit")), "weird": bool(r.get("weird")),
                                       # ฉากแรกของชุดไม่มีฉากก่อนหน้าให้เทียบ ใช้โทนสีตัดสินแทน
                                       **({"new": r["new"]} if isinstance(r.get("new"), bool) and r["id"] != ids[0] else {})}
        for i in ids:
            found.setdefault(str(i), {"d": "", "moods": [], "credit": False, "weird": False})
        save(found)
        done += len(group)
        progress(done / total)


# ---------- 2) จับคู่กับเพลง ----------
THINK = """You are editing an anime music video. Choose shots whose content fits what the song is saying at each moment.
SEGMENTS are consecutive parts of the song: number|start|seconds|energy 0-10|chorus?|lyrics ("(instrumental)" = no singing).
SHOTS are available shots from one episode: id|time in episode|usable seconds|movement 0-10|moods|description. "OP/ED" marks opening/ending footage: use it rarely.
First understand the whole song (theme, who sings to whom, emotional arc), using the translation if it is given. Then for each segment return:
- k: segment number
- meaning: what the lyric means here, in Thai, at most 15 words (for instrumental: the feeling)
- moods: 1-2 moods
- picks: 8 different shots, best first, each with score 1-10 for how well it fits
Rules: prefer emotional or symbolic matches over literal words; match the movement to the energy; prefer shots at least as long as the segment or 3 seconds; the video follows the episode in its original order, so the shots of a later segment must come later in the episode: first divide the song into parts of 10-25 seconds, give each part one scene in story order, and pick that part's shots from that scene, close together in time; only the last few seconds before the song's climax may flash back to earlier shots; spread different shots over the song so that the same shot is not the top pick of several segments; never invent ids."""
THINK_SCHEMA = {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["k", "meaning", "moods", "picks"], "properties": {
    "k": {"type": "INTEGER"}, "meaning": {"type": "STRING"}, "moods": {"type": "ARRAY", "items": {"type": "STRING", "enum": MOODS}},
    "picks": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["id", "s"], "properties": {"id": {"type": "INTEGER"}, "s": {"type": "INTEGER"}}}}}}}


def segments(song, lyrics):
    """ประโยคร้อง + ช่วงดนตรีที่ยาวเกิน 4 วินาที (ซอยไม่เกินช่วงละ 10 วินาที)"""
    out, at = [], 0.0

    def music(a, z):
        if z - a > 4:
            n = int(np.ceil((z - a) / 10))
            out.extend({"t": a + (z - a) * i / n, "end": a + (z - a) * (i + 1) / n, "text": "", "hook": False} for i in range(n))
    for i, l in enumerate(lyrics):
        music(at, l["t"])
        out.append({"t": l["t"], "end": l["end"], "text": l["text"], "hook": l["hook"]})
        at = max(at, l["end"])
    music(at, song["duration"])
    for s in out:
        e = song["energy"][int(s["t"] * 2):max(int(s["t"] * 2) + 1, int(s["end"] * 2))]
        s["energy"] = round(float(np.mean(e)) * 10) if e else 5
        s["t"], s["end"] = round(s["t"], 3), round(s["end"], 3)
    return out


def match(client, song_name, segs, shots, info, oped, translation, fps, progress, done=(), save=lambda out: None):
    """done = ผลของช่วงแรก ๆ ที่ทำไว้รอบก่อน, save(ผลทั้งหมดถึงตอนนี้) ถูกเรียกทุกครั้งที่เสร็จหนึ่งส่วน"""
    clock = lambda t: f"{int(t // 60)}:{int(t % 60):02d}"
    rows = []
    for s in shots:
        x = info.get(str(s["id"])) or {}
        if x.get("d") and not x.get("weird"):
            rows.append(f"{s['id']}|{clock(s['a'] / fps)}|{(s['z'] - s['a'] - 4) / fps:.1f}|{round(s['rank'] * 10)}|{','.join(x['moods'])}|"
                        f"{'OP/ED ' if s['id'] in oped or x.get('credit') else ''}{x['d']}")
    if len(rows) < 3:
        raise AIError("AI อ่านฉากในวิดีโอนี้ไม่ได้ (อาจโดนตัวกรองของ Gemini) ยังจัดฉากแบบเดิมได้ตามปกติ")
    known = {s["id"] for s in shots}
    out, size, start = dict(enumerate(done)), 45, len(done)
    progress(start / max(1, len(segs)))
    while start < len(segs):
        part = range(start, min(len(segs), start + size))
        lines = [f"{k}|{clock(segs[k]['t'])}|{segs[k]['end'] - segs[k]['t']:.1f}|{segs[k]['energy']}|{'yes' if segs[k]['hook'] else ''}|{segs[k]['text'] or '(instrumental)'}"
                 for k in range(len(segs))]
        text = f"{THINK}\n\nSONG FILE: {song_name}\n\nSEGMENTS\n" + "\n".join(lines)
        if translation:
            text += f"\n\nTRANSLATION given by the user\n{translation[:8000]}"
        text += "\n\nSHOTS\n" + "\n".join(rows) + f"\n\nReturn segments {part[0]} to {part[-1]} only."
        try:
            got = client.ask("think", [{"text": text}], THINK_SCHEMA)
        except Blocked:
            if size <= 8:
                raise AIError("Gemini ไม่ยอมวิเคราะห์เนื้อเพลงนี้ ยังจัดฉากแบบเดิมได้ตามปกติ") from None
            size //= 2
            continue
        for r in got if isinstance(got, list) else []:
            if not isinstance(r, dict) or r.get("k") not in part:
                continue
            picks = {}
            for x in r.get("picks") or []:
                if isinstance(x, dict) and x.get("id") in known and x["id"] not in picks:
                    picks[x["id"]] = min(10, max(1, int(x.get("s") or 5)))
            out[r["k"]] = {"meaning": str(r.get("meaning", ""))[:200], "moods": [m for m in r.get("moods") or [] if m in MOODS], "picks": [[i, s] for i, s in picks.items()]}
        for k in part:
            out.setdefault(k, {"meaning": "", "moods": [], "picks": []})
        start = part[-1] + 1
        save([out[k] for k in range(start)])
        progress(min(1, start / len(segs)))
    return [{**s, **out.get(k, {"meaning": "", "moods": [], "picks": []})} for k, s in enumerate(segs)]


# ---------- 3) ฟังหาบทพูดที่ควรเปิดเสียง ----------
HEAR = """The audio is one part of an anime episode. An editor is making a music video of it and wants to let a few lines of original dialogue be heard over the lowered music.
Listen to all of it and pick up to 8 moments whose own sound gives the video its emotional peak: a confession, a farewell, a scream, a vow, a decisive or iconic line, a meaningful sob or silence broken by a word.
Skip opening/ending songs, narration, previews of the next episode, sponsor messages, small talk, and moments drowned by loud music.
For each moment return:
- start, end: when the line starts and ends in this audio, as MM:SS.s. The whole sentence must fit, 2 to 14 seconds
- quote: the words as spoken, in the original language
- thai: Thai translation
- why: in Thai, at most 15 words, why it suits this song
- k: the number of the song segment where it should play. Prefer instrumental segments, the quiet part before a chorus, or the climax. Avoid covering sung lines, and do not give two moments the same segment
- score: 1-10
SONG SEGMENTS: number|start|seconds|energy 0-10|chorus?|lyrics
"""
HEAR_SCHEMA = {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["start", "end", "quote", "thai", "why", "k", "score"], "properties": {
    **{k: {"type": "STRING"} for k in ("start", "end", "quote", "thai", "why")}, "k": {"type": "INTEGER"}, "score": {"type": "INTEGER"}}}}
PART = 1800   # ส่งเสียงทีละไม่เกิน 30 นาที


def seconds(text):
    m = re.fullmatch(r"(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)", str(text).strip())
    return int(m[1] or 0) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None


def hear(client, clip, duration, segs, translation, progress):
    """clip(เริ่ม, ยาว) คืนไฟล์ MP3 ของช่วงนั้น คืนบทพูดที่น่าเปิดเสียง เรียงจากเด่นสุด"""
    text = HEAR + "\n".join(f"{k}|{int(s['t'] // 60)}:{int(s['t'] % 60):02d}|{s['end'] - s['t']:.1f}|{s['energy']}|{'yes' if s['hook'] else ''}|{s['text'] or '(instrumental)'}"
                            for k, s in enumerate(segs))
    if translation:
        text += f"\n\nTRANSLATION of the song\n{translation[:8000]}"
    out, blocked, n = [], 0, max(1, int(np.ceil(duration / PART)))
    for i in range(n):
        a = i * PART
        long = min(PART, duration - a)
        try:
            rows = client.ask("think", [{"text": text}, {"inlineData": {"mimeType": "audio/mp3", "data": base64.b64encode(clip(a, long)).decode()}}], HEAR_SCHEMA, slow=240)
        except Blocked:
            rows, blocked = [], blocked + 1
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            x, z = seconds(r.get("start")), seconds(r.get("end"))
            if x is None or z is None or not 0 <= x < z <= long + 1 or z - x > 25:
                continue
            k = r.get("k") if r.get("k") in range(len(segs)) else 0
            out.append({"start": a + x, "end": a + z, "at": segs[k]["t"], "score": min(10, max(1, int(r.get("score") or 5))),
                        **{f: str(r.get(f, ""))[:300] for f in ("quote", "thai", "why")}})
        progress((i + 1) / n)
    if blocked == n:
        raise AIError("Gemini ไม่ยอมวิเคราะห์เสียงของตอนนี้ (อาจโดนตัวกรอง) ยังเลือกเปิดเสียงเองได้ตามปกติ")
    return sorted(out, key=lambda r: -r["score"])

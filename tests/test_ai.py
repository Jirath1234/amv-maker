"""ทดสอบส่วน AI และการหา OP/ED: python tests/test_ai.py"""
import os
import random
import sys
import tempfile
import time
from pathlib import Path

os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
os.environ["AMV_SETTINGS"] = str(Path(tempfile.mkdtemp()) / "settings.json")
sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
import numpy as np

import ai
import analyze
import edit
import fake_gemini as fake

ai.BASE = fake.start()
KEY = "good-key-0123456789abcdef"

# ---- key ----
try:
    ai.models("bad")
    raise SystemExit("key ผิดต้องไม่ผ่าน")
except ai.AIError as e:
    assert "key" in str(e)
assert ai.models(KEY) == {"see": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"],
                          "think": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]}
ai.set_key(KEY)
assert ai.get_key() == KEY and (os.name == "nt" or ai.SETTINGS.stat().st_mode & 0o77 == 0)
ai.set_key(None)
assert ai.get_key() is None

# ---- ดูฉาก: เจอโควตาต่อนาที ต่อวัน และโดนบล็อก แล้วยังครบทุกฉาก ----
rng = random.Random(1)
shots = [{"id": i, "a": i * 100, "z": i * 100 + 96, "rank": rng.random(), "sig": [rng.random() * 255 for _ in range(12)]} for i in range(150)]
sheets = [([s["id"] for s in shots[i:i + 15]], b"jpeg") for i in range(0, 150, 15)]
info, notes = {}, []
client = ai.Client(KEY, lambda: False, notes.append)
fake.trouble[:] = ["minute", None, "block", None, "day"]
ai.describe(client, sheets, info.update, lambda x: None)
assert sorted(map(int, info)) == list(range(150)) and all(v["d"] for v in info.values())
assert fake.log[-1][0] == "gemini-3.1-flash-lite" and any("รอ" in n for n in notes), fake.log
print("คำขอดูฉาก", fake.log)

# ---- หยุดกลางคัน / โควตาหมดทุกรุ่น ----
for stop, trouble, word in ((True, [], "หยุด"), (False, ["day"] * 4, "โควตา")):
    fake.trouble[:] = trouble
    try:
        ai.describe(ai.Client(KEY, lambda: stop, lambda t: None), sheets[:1], info.update, lambda x: None)
        raise SystemExit("ต้องแจ้งข้อผิดพลาด")
    except ai.AIError as e:
        assert word in str(e), e

# ---- จับคู่กับเพลง ----
dur = 90.0
song = {"duration": dur, "energy": [.5] * 180, "beats": [i * .5 for i in range(180)], "onsets": [i * .25 for i in range(360)], "downbeat": 0, "bpm": 120}
lyrics = [{"t": 10. + 5 * i, "end": 14. + 5 * i, "text": f"line {i}", "hook": False} for i in range(12)]
segs = ai.segments(song, lyrics)
assert segs[0]["text"] == "" and [s["text"] for s in segs if s["text"]] == [l["text"] for l in lyrics] and segs[-1]["end"] == dur
fake.trouble[:] = ["block"]
segs = ai.match(ai.Client(KEY, lambda: False, lambda t: None), "x.mp3", segs, shots, info, {0}, "คำแปล", 24, lambda x: None)
assert all(s["meaning"] and len(s["picks"]) == 8 and all(i < 150 for i, _ in s["picks"]) for s in segs)

# ---- Gemini ช้า: เปลี่ยนรุ่น จำกัดเวลารวม หยุดได้ทันที และทำต่อจากที่ค้าง ----
real = ai.SLOW, ai.TOTAL
again = lambda client, use, **kw: ai.match(client, "x.mp3", use, shots, info, {0}, "", 24, lambda x: None, **kw)
plain_segs = ai.segments(song, lyrics)
ai.SLOW = 1
fake.trouble[:], fake.log[:] = ["slow"], []
again(ai.Client(KEY, lambda: False, lambda t: None), plain_segs)
assert [m for m, *_ in fake.log] == ["gemini-3.8-flash", "gemini-3.6-flash"], fake.log
ai.TOTAL, fake.trouble[:] = 2.5, ["slow"] * 4
t0 = time.time()
try:
    again(ai.Client(KEY, lambda: False, lambda t: None), plain_segs)
    raise SystemExit("ช้าทุกรุ่นต้องแจ้ง")
except ai.AIError as e:
    assert "ช้า" in str(e) and time.time() - t0 < 4, (e, time.time() - t0)
ai.SLOW, ai.TOTAL = real
fake.trouble[:], t0 = ["slow"], time.time()
try:
    again(ai.Client(KEY, lambda: time.time() - t0 > .8, lambda t: None), plain_segs)
    raise SystemExit("กดหยุดต้องหยุด")
except ai.AIError as e:
    assert "หยุด" in str(e) and time.time() - t0 < 1.8, time.time() - t0
fake.trouble[:], fake.log[:], long, kept = [], [], (plain_segs * 5)[:60], []
again(ai.Client(KEY, lambda: False, lambda t: None), long, save=kept.append)
assert [len(k) for k in kept] == [45, 60] and len(fake.log) == 2
fake.log[:] = []
full = again(ai.Client(KEY, lambda: False, lambda t: None), long, done=kept[0])
assert len(fake.log) == 1 and [g["picks"] for g in full] == [g["picks"] for g in kept[1]]

p = {"video": {"fps": "24"}, "song": song, "lyrics": lyrics, "shots": shots, "banned": [], "openings": [[0, 90]], "ai_shots": {}, "ai_segs": [],
     "options": {"pace": "normal", "order": "loose", "start": 0, "end": 0, "lyric_offset": 0, "skips": [], "focus": [], "blur": []}}


def matched(q, clips):
    pk = edit.Picker(q)
    return np.mean([pk.fit(c["shot"], c["at"] / 24, (c["at"] + c["frames"]) / 24) >= .3 for c in clips])


smart = {**p, "ai_shots": info, "ai_segs": segs}
told = edit.make_edit(smart, 1)
gain = matched(smart, told), matched(smart, edit.make_edit(p, 1))
print("แบบเดินตามเรื่อง ฉากที่ AI เลือก ใช้ผล/ไม่ใช้", gain)
assert gain[0] > gain[1] + .1 and sum(b["src"] < a["src"] for a, b in zip(told, told[1:])) <= 1
p["options"]["order"] = smart["options"]["order"] = "mix"
plain, best = edit.make_edit(p, 1), edit.make_edit(smart, 1)
print(f"ฉากที่ AI เลือก: ไม่ใช้ผล {matched(smart, plain):.0%}  ใช้ผล {matched(smart, best):.0%}")
assert matched(smart, best) > .8 > matched(smart, plain) + .3
assert sum(c["frames"] for c in best) == 90 * 24

# ---- OP/ED ใช้ได้นิดหน่อย ----
ids = edit.oped_ids(p)
used = sum(c["shot"] in ids for c in plain)
print(f"ฉาก OP/ED {used} จาก {len(plain)} คลิป")
assert len(ids) == 22 and used <= max(1, round(.12 * len(plain)) + 1)
assert not edit.oped_ids({**p, "openings": [[0, 9999]]})   # ใส่มาแต่คลิป OP

# ---- เสนอฉากหลายตัว ----
got = edit.suggest(smart, best, 4)
more = edit.suggest(smart, best, 4, [x["shot"] for x in got])
assert len(got) == len(more) == 8 and not {x["shot"] for x in got} & {x["shot"] for x in more} | {best[4]["shot"]} & {x["shot"] for x in got}

# ---- หาเพลงในเสียงอนิเมะ: เบากว่า มีเสียงพูดทับ และเพลงอื่นต้องไม่ติด ----
sr, r = analyze.SR, np.random.default_rng(0)


def tune(seed, sec):
    g, y = np.random.default_rng(seed), np.zeros(sec * sr, np.float32)
    t = 0.
    while t < sec - 1:
        n = int(.25 * sr)
        k = np.arange(n) / sr
        i = int(t * sr)
        y[i:i + n] += (np.sin(2 * np.pi * g.uniform(150, 1500) * k) * np.exp(-k * 14) * g.uniform(.3, 1)).astype(np.float32)
        t += g.choice([.17, .34, .51])
    return y


mine = tune(1, 200)
ep = tune(2, 600) * .5 + r.normal(0, .02, 600 * sr).astype(np.float32)
ep[60 * sr:150 * sr] = mine[:90 * sr] * .4 + r.normal(0, .03, 90 * sr)
found = analyze.find_song(mine, ep)
print("พบเพลงในอนิเมะที่", found)
assert len(found) == 1 and abs(found[0][0] - 60) < 2 and abs(found[0][1] - 150) < 8
assert analyze.find_song(tune(3, 200), ep) == []

# ---- บทพูดที่ควรเปิดเสียง ----
fake.trouble[:] = ["minute"]
parts = []
got = ai.hear(ai.Client(KEY, lambda: False, lambda t: None), lambda a, n: parts.append((a, n)) or b"mp3", 2400, segs, "", lambda x: None)
assert parts == [(0, 1800), (1800, 600)] and [m["score"] for m in got] == [10, 10, 9, 9, 5, 5]
assert got[0]["start"] in (50, 1850) and all(m["at"] in [s["t"] for s in segs] for m in got)
fake.trouble[:] = ["block"]
try:
    ai.hear(ai.Client(KEY, lambda: False, lambda t: None), lambda a, n: b"", 60, segs, "", lambda x: None)
    raise SystemExit("โดนบล็อกต้องแจ้ง")
except ai.AIError:
    pass
talk = r.normal(0, .01, 10 * sr).astype(np.float32)
for a, z in ((1, 2.6), (3, 6), (6.6, 9)):      # สามประโยค เว้นวรรคสั้น ๆ
    talk[int(a * sr):int(z * sr)] += r.normal(0, .2, int(z * sr) - int(a * sr)).astype(np.float32)
a, z = analyze.snap_speech(talk, 3.2, 5.8)
print("ขอบบทพูด", a, z)
assert 2.6 <= a <= 3 and 6 <= z <= 6.6

# ---- เลขบนแผ่นภาพ ----
sheet = ai.make_sheet(shots[:15], np.zeros((15, 2, 135, 240, 3), np.uint8))
assert sheet.shape == (5 * 141, 3 * 490, 3) and (sheet == (255, 230, 0)).all(-1).any()
print("ผ่านทั้งหมด")

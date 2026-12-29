"""รัน: python tests/test_core.py  (ตรวจความแม่นของบีต คัต เนื้อเพลง และผลเรนเดอร์)"""
import json, subprocess, sys, tempfile, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parents[1]))
import analyze, edit, media

d = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())
if not (d / "truth.json").exists():
    subprocess.run([sys.executable, str(Path(__file__).with_name("make_fixture.py")), str(d)], check=True)
truth = json.loads((d / "truth.json").read_text())

media.to_wav(d / "song.wav", d / "conv.wav")
song = analyze.analyze_song(media.read_mono(d / "conv.wav"))
tb = np.array(truth["beats"]); B = [b for b in song["beats"] if tb[0] - .1 < b < tb[-1] + .1]
err = np.array([np.min(np.abs(tb - b)) for b in B])
off = np.array([(b - tb[np.argmin(np.abs(tb - b))]) for b in B])
print("bpm", song["bpm"], "beat err max ms", (err * 1000).max().round(1), "bias ms", round(off.mean() * 1000, 1))
assert err.max() < .035 and abs(off.mean()) < .012

info = media.probe(d / "episode.mkv"); v = info["video"]; fps = float(edit.Fraction(v["fps"]))
t0 = time.time(); data = media.scan_video(d / "episode.mkv", d / "proxy.mp4", v["fps"], info["duration"], lambda x: None)
shots = analyze.find_shots(*data, fps)
starts, true = {s["a"] for s in shots}, set(truth["cuts"])
inside = [c for c in true for s in shots if s["a"] < c < s["z"]]
print("frames", len(data[0]), truth["cuts"][-1], "shots", len(shots), "wrong starts", len(starts - true), "missed cuts", len(inside), "scan s", round(time.time() - t0, 1))
assert not inside and len(starts - true) <= 2

lyr = analyze.parse_lyrics((d / "lyrics.lrc").read_text("utf-8"))
assert [l["hook"] for l in lyr] == [False, False, True, True, False]
srt = analyze.parse_lyrics("1\r\n00:00:01,500 --> 00:00:03,000\r\n<i>สวัสดี</i>\r\nโลก\r\n\r\n2\r\n00:01:00,000 --> 00:01:02,250\r\nb\r\n")
assert srt[0]["t"] == 1.5 and srt[0]["text"] == "สวัสดี โลก" and srt[1]["end"] == 62.25, srt
assert [r["t"] for r in analyze.parse_lyrics("[offset:+500]\n[00:10.00][01:10.5]a")] == [9.5, 70.0]

P = {"video": v, "shots": shots, "song": song, "lyrics": lyr, "banned": [],
     "options": {"pace": "normal", "order": "loose", "start": 0, "end": 0, "lyric_offset": 0, "skips": [[0, 20]]}}
P["options"]["order"] = "mix"      # คละฉาก: ตัดทีละช่องตามบีตและคำร้อง
for pace in edit.PACE:
    P["options"]["pace"] = pace
    clips = edit.make_edit(P, seed=1)
    assert clips[0]["at"] == 0 and all(a["at"] + a["frames"] == b["at"] for a, b in zip(clips, clips[1:]))
    assert sum(c["frames"] for c in clips) == round(song["duration"] * fps)
    at = np.array([c["at"] / fps for c in clips])
    onbeat = np.mean([np.min(np.abs(tb - t)) < .045 for t in at[1:]])
    lyric = max(np.min(np.abs(at - t)) for t in truth["lyrics"])
    byid = {s["id"]: s for s in shots}
    assert all(byid[c["shot"]]["a"] <= c["src"] and c["src"] + c["frames"] <= byid[c["shot"]]["z"] for c in clips)
    assert all(byid[c["shot"]]["a"] >= 20 * fps - 1 for c in clips)
    L = [c["frames"] / fps for c in clips]
    calm = np.mean([l for l, t in zip(L, at) if t < 20]); hot = np.mean([l for l, t in zip(L, at) if 27 < t < 48])
    print(pace, "clips", len(clips), "unique", len({c["shot"] for c in clips}), "on-beat", round(onbeat, 2), "lyric gap max", round(lyric, 3), "calm/hot s", round(calm, 2), round(hot, 2))
    assert onbeat > .95 and lyric < .12 and (hot < calm or pace == "slow")
    if pace == "normal": assert 1.7 < hot < 3 and min(L[:-1]) > 1.2, (hot, min(L))
    n = edit.swap(P, clips, 3, []); assert n["shot"] != clips[3]["shot"] and n["at"] == clips[3]["at"]

P["options"]["order"] = "loose"
# ฉากที่สั่งเน้นต้องโผล่ และอยู่ในท่อนที่แรง (25-50 วิ)
import command
P["clips"] = edit.make_edit(P, seed=1)
base = {**P["options"], "pace": "normal", "focus": [], "blur": [], "blur_auto": True}
pickd = [s for s in shots if s["a"] > 500 and 1 < (s["z"] - s["a"]) / fps][5:8]
P["options"] = {**base, "focus": [[s["a"] / fps, s["z"] / fps] for s in pickd]}
for seed in range(5):
    clips = edit.make_edit(P, seed=seed)
    assert all(a["at"] + a["frames"] == b["at"] for a, b in zip(clips, clips[1:]))
    where = [c["at"] / fps for c in clips if c["shot"] in {s["id"] for s in pickd}]
    assert {s["id"] for s in pickd} <= {c["shot"] for c in clips} and all(23 < t < 51 for t in where), where
def cmd(t): return command.run(t, dict(base), P, 2)
ys = lambda r: [b["y"] for b in r[0]["blur"]]
assert ys(cmd("เบลอซับอังกฤษให้หน่อย")) == [.78] and ys(cmd("เบลอซับด้านบน")) == [.01] and len(ys(cmd("เบลอซับบนและล่าง"))) == 2
both = {**base, "blur": cmd("เบลอซับบนและล่าง")[0]["blur"]}
assert ys(command.run("เบลอซับบนด้วย", cmd("เบลอซับ")[0], P, 0)) == [.78, .01]
assert ys(command.run("เลิกเบลอ", both, P, 0)) == [] and ys(command.run("เลิกเบลอด้านบน", both, P, 0)) == [.78]
ass = analyze.parse_lyrics("[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:12.50,0:00:15.00,Default,,0,0,0,,{\\k20}夜空,に\\Nx\nDialogue: 1,0:00:12.50,0:00:15.00,Default,,0,0,0,,夜空,に\\Nx\nComment: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,no")
assert cmd("เบลอซับตลอด")[0]["blur_auto"] is False and cmd("เบลอเฉพาะที่มีซับ")[0]["blur_auto"] is True
assert cmd("แนะนำฉากที่ควรเปิดเสียง")[3] == cmd("เปิดเสียงฉากไคลแมกซ์")[3] == "hearopen"
assert cmd("เปิดเสียงฉากนี้")[3] == "sound" and cmd("ปิดเสียงคลิปนี้")[3] == cmd("ไม่เอาเสียงฉากนี้")[3] == "soundoff"
assert cmd("เบลอคลิปนี้")[3] == "addbox" and cmd("ไม่เบลอฉากนี้")[3] == "bluroff"
assert ass == [{"t": 12.5, "end": 15.0, "text": "夜空,に x", "hook": False}], ass
assert cmd("เน้นฉาก 1:20 ถึง 1:35")[0]["focus"] == [[80, 95]] and cmd("เน้นฉากนาทีที่ 2 เป็นพิเศษ")[0]["focus"] == [[120, 120.1]]
assert len(cmd("เน้นฉากต่อสู้")[0]["focus"]) == 10 and len(cmd("เน้นฉากนี้")[0]["focus"]) == 1 and len(cmd("เน้นคลิป 5")[0]["focus"]) == 1
assert cmd("เน้นฉากที่พระเอกร้องไห้")[2] is False and cmd("เน้นฉาก 99:00")[2] is False and cmd("ฮัลโหล")[2] is None
assert cmd("ไม่เอา 1:00-2:30")[0]["skips"][-1] == [60, 150] and cmd("ไม่ใช้ฉากนี้")[3] == "ban"
assert cmd("ตัดเร็วขึ้นและเรียงตามเรื่อง")[0]["pace"] == "fast" and cmd("ตัดเร็วขึ้นและเรียงตามเรื่อง")[0]["order"] == "story"
assert cmd("เริ่มเพลงที่ 0:20")[0]["start"] == 20 and cmd("เลื่อนเนื้อเพลง -0.3")[0]["lyric_offset"] == -.3
P["options"] = base

P["options"].update(start=20, end=45, pace="normal")
clips = edit.make_edit(P, seed=2); t0 = time.time()
media.render(d / "episode.mkv", d / "conv.wav", d / "out.mp4", v, clips, 20, 720, lambda x: None, lambda: False)
out = media.probe(d / "out.mp4")
# ตรวจภาพทุกเฟรมที่เรนเดอร์ เทียบกับเฟรมต้นฉบับที่ตั้งใจใช้
def small(path, matrix):
    r = subprocess.run([media.FFMPEG, "-loglevel", "error", "-i", str(path), "-vf", f"scale=64:36:flags=area:in_color_matrix={matrix},format=rgb24", "-f", "rawvideo", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, 36, 64, 3).astype(float)
R, S = small(d / "out.mp4", "bt709"), small(d / "episode.mkv", "bt601")
want = np.concatenate([np.arange(c["src"], c["src"] + c["frames"]) for c in clips])
e = np.abs(R - S[want]).mean((1, 2, 3))[:-26]
print("render", out["duration"], out["video"], "frames", len(R), len(want), "pixel err max", e.max().round(2), "sec", round(time.time() - t0, 1))
assert len(R) == len(want) and e.max() < 4 and abs(out["duration"] - 25) < .06
# เสียงในไฟล์ผลลัพธ์ต้องตรงกับเพลงต้นฉบับ
a, b = media.read_mono(d / "out.mp4"), media.read_mono(d / "conv.wav")[20 * 22050:]
x, y = np.abs(a[:22050 * 8]), np.abs(b[:22050 * 8]); N = 2 ** 19
lag = int(np.argmax(np.fft.irfft(np.fft.rfft(x - x.mean(), N) * np.conj(np.fft.rfft(y - y.mean(), N)))))
lag = lag - N if lag > N / 2 else lag
print("audio lag ms", round(lag / 22.05, 1)); assert abs(lag / 22.05) < 5
# เบลอ: ในกรอบเปลี่ยน นอกกรอบเหมือนเดิม คลิปที่ปิดเบลอไม่ถูกแตะ
sub_src = d / "sub.mkv"
if not sub_src.exists():
    subprocess.run([media.FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=24:d=4", "-crf", "12", str(sub_src)], check=True)
sv = media.probe(sub_src)["video"]
two = [{"at": 0, "frames": 24, "src": 0, "shot": 0}, {"at": 24, "frames": 48, "src": 24, "shot": 0, "noblur": [1]}]
def big(blur):
    media.render(sub_src, d / "conv.wav", d / "b.mp4", sv, two, 0, 720, lambda x: None, lambda: False, blur)
    r = subprocess.run([media.FFMPEG, "-loglevel", "error", "-i", str(d / "b.mp4"), "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, 720, 1280).astype(float)
A, B = big(None), big([{"id": 1, "x": .1, "y": .75, "w": .8, "h": .2}, {"id": 2, "x": .1, "y": .02, "w": .8, "h": .15}]); D = np.abs(A - B)
inside, above, skipped = D[5, 560:670, 160:1100].mean(), D[5, 130:530].mean(), D[30:45, 130:].mean()
top_on = D[5, 20:115, 160:1100].mean(), D[40, 20:115, 160:1100].mean()
print("top box", top_on)
assert min(top_on) > 3
print("blur inside", inside.round(1), "outside", above.round(2), "noblur clip", skipped.round(2))
assert inside > 5 and above < 1 and skipped < 1
# เบลออัตโนมัติ: เฉพาะช่วงเฟรมที่เจอซับ
media.render(sub_src, d / "conv.wav", d / "b.mp4", sv, [{**two[0]}, {"at": 24, "frames": 48, "src": 24, "shot": 0}], 0, 720, lambda x: None, lambda: False,
             [{"id": 1, "x": .1, "y": .75, "w": .8, "h": .2}], {1: [[36, 48, .1, .75, .8, .2]]})
r = subprocess.run([media.FFMPEG, "-loglevel", "error", "-i", str(d / "b.mp4"), "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True)
C = np.frombuffer(r.stdout, np.uint8).reshape(-1, 720, 1280).astype(float)
hit = np.flatnonzero(np.abs(A - C)[:46, 560:670, 160:1100].mean((1, 2)) > 3)
print("auto blur frames", hit.min(), hit.max()); assert (hit == np.arange(36, 46)).all()
media.render(sub_src, d / "conv.wav", d / "b.mp4", sv, [{**two[0], "boxes": [{"id": 1, "x": .1, "y": .75, "w": .8, "h": .2}]}, {"at": 24, "frames": 48, "src": 24, "shot": 0}],
             0, 720, lambda x: None, lambda: False, [], None)
r = subprocess.run([media.FFMPEG, "-loglevel", "error", "-i", str(d / "b.mp4"), "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True)
C = np.frombuffer(r.stdout, np.uint8).reshape(-1, 720, 1280).astype(float)
hit = np.flatnonzero(np.abs(A - C)[:46, 560:670, 160:1100].mean((1, 2)) > 3)
print("clip box frames", hit.min(), hit.max()); assert (hit == np.arange(24)).all()
srt = analyze.to_srt([{"t": 61.25, "end": 63.5, "text": "夜空"}], -.25)
assert srt == "1\n00:01:01,000 --> 00:01:03,250\n夜空\n" and analyze.parse_lyrics(srt)[0]["t"] == 61
g = np.zeros((40, 36, 40), np.uint8); g[10:20, 30:32, 15:22] = 20; g[30, 30:32, 15:22] = 20
spans = analyze.sub_times(g, {"x": .08, "y": .78, "w": .84, "h": .21}, 6)
assert len(spans) == 1 and spans[0][:2] == [54, 120] and spans[0][4] < .35 and spans[0][2] < 15 / 40 and spans[0][2] + spans[0][4] > 22 / 40, spans
g[:, 30:32, 15:22] = 20   # ลายที่อยู่นิ่งตลอดทั้งคลิป แล้วมีช่วงหายไปแวบเดียว ต้องไม่นับซ้ำเป็นหลายซับ
assert len(analyze.sub_times(g, {"x": .08, "y": .78, "w": .84, "h": .21}, 6)) <= 1
assert analyze.sub_times(g, {"x": .08, "y": .03, "w": .84, "h": .17}, 6) == []
# ขอบซับระดับพิกเซล: สองประโยคต่อกันสนิท ประโยคแรกสองบรรทัดชิดซ้าย ประโยคหลังบรรทัดเดียวกลางจอ มีลายฉากอยู่ไกล ๆ
frames = np.full((40, 360, 640), 60, np.uint8)
def words(i, j, x0, x1, y0, y1):
    for x in range(x0, x1 - 3, 8):
        frames[i:j, y0:y1, x:x + 3] = 235
words(6, 16, 30, 250, 20, 34); words(6, 16, 30, 130, 44, 58); words(16, 28, 260, 380, 20, 34)
frames[:, 10:70, 560:563] = 235
subprocess.run([media.FFMPEG, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "640x360", "-r", "24", "-i", "-", "-crf", "8", "-pix_fmt", "yuv420p", str(d / "w.mp4")],
               input=np.repeat(frames, 6, 0).tobytes(), check=True)
media.scan_subs(d / "w.mp4", 240, lambda x: None, d / "w.npz")
grid, masks = media.load_subs(d / "w.npz")
assert len(grid) == 40 and masks(0, 40).reshape(40, 36, 10, 40, 16).sum((2, 4)).max() == grid.max()
got = analyze.sub_times(grid, {"x": .02, "y": .01, "w": .96, "h": .19}, 6, masks)
def rects(f):
    return sorted((round(r[3] * 360), round(r[2] * 640), round((r[2] + r[4]) * 640), round((r[3] + r[5]) * 360)) for r in got if r[0] <= f < r[1])
print("กรอบซับ", rects(60), rects(130))
for have, want in ((rects(60), [(20, 30, 249, 34), (44, 30, 129, 58)]), (rects(130), [(20, 260, 379, 34)])):
    assert len(have) == len(want), have
    for (y0, x0, x1, y1), (t, l, r, b) in zip(have, want):
        assert 4 <= t - y0 <= 9 and 4 <= l - x0 <= 9 and 0 <= x1 - r <= 9 and 4 <= y1 - b <= 9, have
assert not rects(6) and not rects(200)
# เสียงฉาก: ตรงกับภาพ เพลงเบาลงเฉพาะช่วงนั้น และเลือกเสียงญี่ปุ่นจากไฟล์สองภาษา
sr = 44100
noise = np.random.default_rng(3).normal(0, .05, sr * 20).astype(np.float32)
song20 = (np.sin(np.arange(sr * 20) * 2 * np.pi * 220 / sr) * .4).astype(np.float32)
for name, y in (("ep", noise), ("eng", song20 * 0 + .001), ("s20", song20)):
    subprocess.run([media.FFMPEG, "-y", "-loglevel", "error", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", str(d / f"{name}.wav")], input=y.tobytes(), check=True)
subprocess.run([media.FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=20", "-i", str(d / "eng.wav"), "-i", str(d / "ep.wav"), "-map", "0", "-map", "1", "-map", "2",
                "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=jpn", "-c:a", "flac", str(d / "dual.mkv")], check=True)
assert media.probe(d / "dual.mkv")["voice"] == 1
media.make_voice(d / "dual.mkv", d / "s20.wav", d / "voice.m4a")
line = [{"at": 0, "frames": 72, "src": 240, "shot": 0}, {"at": 72, "frames": 48, "src": 120, "shot": 0, "sound": 1, "duck": .25},
        {"at": 120, "frames": 24, "src": 168, "shot": 0, "sound": 1, "duck": .25}, {"at": 144, "frames": 96, "src": 0, "shot": 0}]
media.mix(d / "s20.wav", d / "voice.m4a", line, edit.Fraction(24), 2.0, d / "mix.wav")
m = np.frombuffer(subprocess.run([media.FFMPEG, "-loglevel", "error", "-i", str(d / "mix.wav"), "-ac", "1", "-f", "f32le", "-"], capture_output=True).stdout, np.float32)
assert len(m) == 10 * sr
def tone(a, z):   # ความดังเพลงในช่วงนั้น
    t = np.arange(int(a * sr), int(z * sr)); return 2 * abs(np.mean(m[t] * np.exp(-2j * np.pi * 220 * t / sr)))
def lag_at(a, z, src):
    x, y = m[int(a * sr):int(z * sr)], noise[int(src * sr):int((src + z - a) * sr)]
    N = 2 ** 18; c = np.fft.irfft(np.fft.rfft(np.diff(x), N) * np.conj(np.fft.rfft(np.diff(y), N))); k = int(np.argmax(c)); return (k - N if k > N / 2 else k) / sr * 1000
print("เพลงดัง", [round(float(tone(*r)), 3) for r in ((.5, 2.5), (3.2, 5.8), (6.5, 9.5))], "เสียงฉากเหลื่อม ms", round(lag_at(3.2, 4.9, 5.2), 2), round(lag_at(5.1, 5.9, 7.1), 2))
assert abs(tone(.5, 2.5) - .4) < .02 and abs(tone(6.5, 9.5) - .4) < .02 and abs(tone(3.2, 5.8) - .1) < .02
assert abs(lag_at(3.2, 4.9, 5.2)) < 12 and abs(lag_at(5.1, 5.9, 7.1)) < 12
seam = np.abs(m[int(4.98 * sr):int(5.02 * sr)]).mean() / np.abs(m[int(4.5 * sr):int(4.9 * sr)]).mean()
assert seam > .7, seam   # คลิปที่ต่อเนื่องกันเสียงไม่สะดุดตรงรอยต่อ
# ไม่วนฉากเดิมถ้ายังมีฉากเหลือ
g = np.random.default_rng(5)
many = [{"id": i, "a": i * 100, "z": i * 100 + int(g.integers(24, 98)), "rank": float(g.random()), "sig": [float(x) for x in g.random(96) * 255]} for i in range(200)]
for pace in edit.PACE:
    q = {**P, "video": {**P["video"], "fps": "24"}, "shots": many, "lyrics": [], "banned": [], "openings": [], "ai_segs": [], "ai_shots": {}, "options": {**base, "pace": pace, "skips": []}}
    ids = [c["shot"] for c in edit.make_edit(q, 1)]; assert len(ids) == len(set(ids)), (pace, len(ids), len(set(ids)))
q["shots"] = many[:12]; got = edit.make_edit(q, 1); u, v = edit.song_range(q); print("ฉากน้อย", sum(c["frames"] for c in got), (v - u) * 24); assert abs(sum(c["frames"] for c in got) - (v - u) * 24) <= 1 and all(x["at"] + x["frames"] == y["at"] for x, y in zip(got, got[1:]))   # ฉากน้อยเกินไปก็ยังเต็มเพลง
# เดินหน้าตามต้นฉบับ: story ห้ามย้อน, loose ย้อนได้ครั้งเดียวและต้องอยู่ก่อนพีค
# ตอนจำลอง: 38 เหตุการณ์ เหตุการณ์ละ 10 ฉาก สีของแต่ละเหตุการณ์ต่างกัน
paint = [np.tile(g.random(3) * 200, 32) for _ in range(38)]
ep = [{"id": i, "a": i * 84, "z": i * 84 + 82, "rank": float(g.random()), "sig": [float(x) for x in paint[i // 10] + g.random(96) * 55]} for i in range(380)]
b = edit.borders(ep, {}, 24.); real = {i for i in range(380) if i % 10 == 0}
assert sum(b[i] > .5 for i in real) >= 30 and not any(b[i] > .5 for i in range(380) if i not in real), b.round(1).tolist()
assert edit.borders(ep, {"15": {"new": True}}, 24.)[15] == 1 and np.mean(edit.borders([{**s, "sig": [float(x) for x in g.random(96) * 255]} for s in ep], {}, 24.) > .5) < .3 and len(edit.borders([], {}, 24.)) == 0
hot = [.35] * 480
for u in range(300, 360): hot[u] = .95
tune4 = {"duration": 240, "bpm": 120, "downbeat": 0, "beats": [i * .5 for i in range(480)], "onsets": [i * .25 for i in range(960)], "energy": hot}
words = [{"t": 10. + 6 * i, "end": 14. + 6 * i, "text": f"w{i}", "hook": 150 <= 10 + 6 * i < 180} for i in range(36)]
for order, pace in (("story", "normal"), ("loose", "normal"), ("loose", "slow"), ("loose", "fast")):
    for seed in range(3):
        q = {**P, "video": {**P["video"], "fps": "24"}, "shots": ep, "song": tune4, "lyrics": words, "banned": [], "openings": [], "ai_segs": [], "ai_shots": {}, "options": {**base, "start": 0, "end": 0, "lyric_offset": 0, "pace": pace, "order": order, "skips": []}}
        c = edit.make_edit(q, seed)
        assert sum(x["frames"] for x in c) == 240 * 24 and all(x["at"] + x["frames"] == y["at"] for x, y in zip(c, c[1:])) and len({x["shot"] for x in c}) == len(c)
        jumps = [(y["at"] / 24, (y["src"] - x["src"] - x["frames"]) / 24) for x, y in zip(c, c[1:]) if y["src"] != x["src"] + x["frames"]]
        turns = [t for t, gap in jumps if gap < 0]
        # ไม่ข้ามไปเหตุการณ์อื่นกลางคัน และไม่มีฉากโผล่มาแวบเดียวตอนย้ายเหตุการณ์
        inside = [(x, y) for x, y in zip(c, c[1:]) if y["src"] == x["src"] + x["frames"]]
        assert sum(x["shot"] // 10 != y["shot"] // 10 for x, y in inside) <= 2, (order, pace)
        assert not any(x["frames"] < 24 for x in c), [x["frames"] for x in c if x["frames"] < 24]
        assert (not turns if order == "story" else len(turns) == 1 and 140 < turns[0] < 149), (order, turns)
        # ห้าม jump cut: ในเหตุการณ์เดียวกันต้องเล่นต่อเนื่อง จะข้ามก็ต้องข้ามไปเหตุการณ์อื่นเลย และข้ามตรงต้นประโยคหรือต้นห้องเพลง
        main = [(t, gap) for t, gap in jumps if not (order == "loose" and 140 < t < 156)]
        assert sum(gap < 15 for _, gap in main) <= len(main) * .1, (order, pace, main)
        assert len(jumps) < {"slow": 24, "normal": 34, "fast": 60}[pace], (pace, len(jumps))
        assert np.mean([min(min(abs(t - l["t"]) for l in words), abs(t / 2 - round(t / 2)) * 2) < .06 for t, _ in main]) > .9
        edge = {round(t * 24) for t, _ in jumps}
        assert all(("fade" in x) == (x["at"] in edge) for x in c[1:] if not (order == "loose" and abs(x["at"] / 24 - 154) < .1))
print("เดินตามเรื่อง", len(c), "คลิป ย้อนที่", turns, "ย้ายเหตุการณ์", len(jumps))
# เปลี่ยนทั้งเหตุการณ์: ยาวเท่าเดิม ไม่ทับของที่ใช้อยู่ อยู่ในเหตุการณ์เดียวกันของต้นฉบับ และกดดูชุดถัดไปแล้วไม่ซ้ำ
k = len(c) // 3; lo, hi = edit.event_span(c, k); span = c[hi - 1]["at"] + c[hi - 1]["frames"] - c[lo]["at"]; swaps = edit.events(q, c, k)
assert len(swaps) >= 5 and lo <= k < hi
for s in swaps:
    assert sum(x["frames"] for x in s["clips"]) == span and s["clips"][0]["at"] == c[lo]["at"] and all(x["src"] + x["frames"] == y["src"] for x, y in zip(s["clips"], s["clips"][1:]))
    assert all(ep[x["shot"]]["a"] <= x["src"] and x["src"] + x["frames"] <= ep[x["shot"]]["a"] + 84 for x in s["clips"])
    assert not any(x["src"] < s["src"] + span and s["src"] < x["src"] + x["frames"] for x in c)
again = edit.events(q, c, k, [s["src"] for s in swaps]); assert not {s["src"] for s in again} & {s["src"] for s in swaps}
i = len(c) // 2; n = edit.suggest(q, c, i, count=3)
near = [ep[x["shot"]]["a"] for x in n]; assert all(c[i - 1]["src"] - 60 * 24 < x < c[i + 1]["src"] + 60 * 24 for x in near), near
# ภาพจางเข้าหากัน: จอดำ -> จอขาว ค่อย ๆ สว่าง และจำนวนเฟรมไม่เปลี่ยน
subprocess.run([media.FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=24:d=4", "-f", "lavfi", "-i", "color=white:s=320x180:r=24:d=4", "-filter_complex", "concat=n=2", str(d / "bw.mp4")], check=True)
two = {**q, "shots": [{"id": 0, "a": 0, "z": 96}, {"id": 1, "a": 96, "z": 192}]}
for src in (40, 46):       # หางพอ / หางหมดกลางทาง
    line = [{"at": 0, "frames": 48, "src": src, "shot": 0}, {"at": 48, "frames": 48, "src": 110, "shot": 1, "fade": 12}]
    media.render(d / "bw.mp4", d / "s20.wav", d / "bwout.mp4", {**sv, "w": 320, "h": 180, "fps": "24"}, line, 0, 180, lambda x: None, lambda: False, None, None, edit.fades(two, line))
    raw = subprocess.run([media.FFMPEG, "-loglevel", "error", "-i", str(d / "bwout.mp4"), "-vf", "scale=1:1", "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    lum = list(raw); assert len(lum) == 96 and max(lum[:48]) < 20 and all(x < y for x, y in zip(lum[47:59], lum[48:60])) and min(lum[61:70]) > 230, lum[44:64]
print("ผ่านทั้งหมด")

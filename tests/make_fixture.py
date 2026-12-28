"""สร้างวิดีโอ/เพลงทดสอบที่รู้เวลาคัตและเวลาบีตแน่นอน: python tests/make_fixture.py <โฟลเดอร์>"""
import json, subprocess, sys, wave
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parents[1]))
import media

out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(3)
FPS, W, H = 24000 / 1001, 640, 360
cuts, frame = [0], 0
cmd = [media.FFMPEG, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "24000/1001",
       "-i", "-", "-f", "lavfi", "-i", "sine=300", "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", str(out / "episode.mkv")]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
yy, xx = np.mgrid[0:H, 0:W]
for s in range(110):
    n = int(rng.integers(14, 130)); speed = float(rng.choice([0, 1, 4, 12])); c1, c2 = rng.integers(20, 235, (2, 3)); r = rng.integers(40, 110)
    hold = int(rng.integers(1, 4))
    for k in range(n):
        x = (W * .2 + speed * (k // hold)) % W
        img = np.where((((xx - x) ** 2 + (yy - H / 2) ** 2) < r * r)[..., None], c2, c1 * (.6 + .4 * yy / H)[..., None]).astype(np.uint8)
        p.stdin.write(img.tobytes())
    frame += n; cuts.append(frame)
p.stdin.close(); p.wait()

sr, bpm, dur = 44100, 174.0, 70
t = np.arange(sr * dur) / sr
y = .03 * np.sin(2 * np.pi * 220 * t)
beats = np.arange(.31, dur - .3, 60 / bpm)
for i, b in enumerate(beats):
    a = int(b * sr); q = np.arange(int(.09 * sr)) / sr
    loud = .9 if 25 < b < 50 else .3
    y[a:a + len(q)] += loud * np.exp(-q * 45) * (np.sin(2 * np.pi * (60 if i % 4 == 0 else 180) * q) + .3 * rng.normal(size=len(q)))
y[(t > 25) & (t < 50)] += .15 * np.sign(np.sin(2 * np.pi * 330 * t[(t > 25) & (t < 50)]))
with wave.open(str(out / "song.wav"), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(y, -1, 1) * 32000).astype("<i2").tobytes())
lines = [(float(beats[i]) + d, x) for i, d, x in [(16, .05, "夜空に響く"), (32, -.06, "君の声"), (76, .02, "走り出せ 今"), (100, .0, "走り出せ 今"), (150, .04, "また明日")]]
(out / "lyrics.lrc").write_text("\n".join(f"[{int(a // 60):02d}:{a % 60:05.2f}]{x}" for a, x in lines), "utf-8")
(out / "truth.json").write_text(json.dumps({"cuts": cuts, "beats": beats.tolist(), "lyrics": [a for a, _ in lines]}))

"""วิเคราะห์เพลง (บีต ความแรง) เนื้อเพลง (LRC/SRT) และแบ่งฉากในวิดีโอ"""
import re

import numpy as np

SR, HOP, WIN = 22050, 256, 1024


# ---------- เพลง ----------
def _onset(y):
    """ค่าความแรงของ 'จุดเริ่มเสียง' ต่อเฟรม (รวมทุกย่าน และเฉพาะเสียงเบส)"""
    y = np.concatenate([np.zeros(WIN // 2, np.float32), y, np.zeros(WIN, np.float32)])
    n = 1 + (len(y) - WIN) // HOP
    edges = np.unique(np.round(np.geomspace(2, WIN // 2, 42)).astype(int))
    window = np.hanning(WIN).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(y, WIN)[::HOP][:n]
    bands = []
    for i in range(0, n, 2000):
        mag = np.abs(np.fft.rfft(frames[i:i + 2000] * window, axis=1))
        bands.append(np.log1p(10 * np.add.reduceat(mag, edges[:-1], axis=1) / np.diff(edges)))
    b = np.concatenate(bands)
    flux = np.maximum(0, np.diff(b, axis=0, prepend=b[:1]))
    env, low = flux.mean(1), flux[:, :6].mean(1)
    k = int(SR / HOP)
    env = np.maximum(0, env - np.convolve(env, np.ones(k) / k, "same"))
    return env / (env.std() + 1e-9), low


def _tempo(env):
    rate = SR / HOP
    size = 2 ** int(np.ceil(np.log2(2 * len(env))))
    ac = np.fft.irfft(np.abs(np.fft.rfft(env - env.mean(), size)) ** 2)[:len(env)]
    lags = np.arange(int(rate * 60 / 210), min(int(rate * 60 / 60), len(env) - 2))
    if len(lags) < 3:
        return rate * .5
    bpm = 60 * rate / lags
    score = ac[lags] * np.exp(-.5 * (np.log2(bpm / 130) / .7) ** 2)
    i = int(lags[np.argmax(score)])
    a, b, c = ac[i - 1:i + 2]
    d = a - 2 * b + c
    return i + (.5 * (a - c) / d if abs(d) > 1e-9 else 0)


def _beats(env, period):
    """หาบีตแบบ dynamic programming: จุดเสียงต้องแรง และระยะห่างต้องสม่ำเสมอ"""
    k = np.exp(-.5 * (np.arange(-4, 5) / 1.6) ** 2)
    local = np.convolve(env, k / k.sum(), "same")
    n = len(env)
    lo, hi = int(round(period * .6)), int(round(period * 1.7))
    gaps = np.arange(lo, hi + 1)
    cost = -120 * np.log(gaps / period) ** 2
    score, back = local.copy(), np.full(n, -1)
    for i in range(lo, n):
        g = gaps[:i - lo + 1] if i < hi else gaps
        s = score[i - g] + cost[:len(g)]
        j = int(np.argmax(s))
        if s[j] > 0:
            score[i] = local[i] + s[j]
            back[i] = i - g[j]
    i = n - hi + int(np.argmax(score[-hi:])) if n > hi else int(np.argmax(score))
    out = []
    while i >= 0:
        out.append(i)
        i = back[i]
    return np.array(out[::-1])


def analyze_song(y):
    env, low = _onset(y)
    dur = len(y) / SR
    period = _tempo(env)
    b = _beats(env, period)
    # เติมบีตต้น/ท้ายเพลงช่วงที่เงียบให้เต็ม
    step = float(np.median(np.diff(b))) if len(b) > 2 else period
    head = np.arange(b[0] - step, 0, -step)[::-1]
    tail = np.arange(b[-1] + step, len(env), step)
    b = np.concatenate([head, b, tail])
    gaps = np.diff(b)
    gaps = gaps[np.abs(gaps - step) < step * .1] if len(gaps) else np.array([step])
    idx = np.clip(np.round(b).astype(int), 0, len(env) - 1)
    peak = np.array([low[max(0, i - 3):i + 4].max() for i in idx])
    phase = int(np.argmax([peak[p::4].mean() if len(peak[p::4]) else 0 for p in range(4)]))

    # ความแรง 0..1 ทุก 0.5 วินาที = ความดัง + ความถี่ของจุดเสียง
    n = max(1, int(np.ceil(dur * 2)))
    half = SR // 2
    rms = np.array([np.sqrt(np.mean(y[i * half:(i + 1) * half] ** 2) + 1e-10) for i in range(n)])
    act = np.array([env[int(i * half / HOP):int((i + 1) * half / HOP) + 1].mean() if i * half / HOP < len(env) else 0
                    for i in range(n)])

    def norm(v):
        w = np.ones(9) / 9
        v = np.convolve(np.pad(v, 4, "edge"), w, "valid")
        a, z = np.percentile(v, [8, 92])
        return np.clip((v - a) / (z - a + 1e-9), 0, 1)

    loud = 20 * np.log10(rms)
    energy = .6 * norm(np.maximum(loud, loud.max() - 40)) + .4 * norm(act)
    if loud.max() - np.percentile(loud, 10) < 1:  # เพลงดังเท่ากันตลอด ไม่มีท่อนเด่น
        energy = np.full(n, .5)

    q = SR // 20
    m = len(y) // q
    peaks = np.abs(y[:m * q]).reshape(m, q).max(1)
    strong = [i for i in range(2, len(env) - 2) if env[i] > 1.5 and env[i] == env[i - 2:i + 3].max()]
    return {"duration": round(dur, 3), "bpm": round(60 * SR / HOP / float(np.mean(gaps)), 1),
            "beats": [round(float(i) * HOP / SR + .008, 3) for i in b],
            "downbeat": phase, "energy": [round(float(e), 3) for e in energy],
            "onsets": [round(i * HOP / SR + .008, 3) for i in strong],
            "peaks": [round(float(p / (peaks.max() + 1e-9)), 2) for p in peaks]}


# ---------- เนื้อเพลง ----------
def decode_text(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    for enc in ("utf-8-sig", "cp932", "cp874"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def parse_lyrics(text):
    """คืนรายการ {t, end, text, hook} เรียงตามเวลา รองรับ LRC / SRT / VTT / ASS"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    rows = []
    stamp = r"(?:(\d+):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})"

    def sec(h, m, s, f):
        return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(f) / 10 ** len(f)

    if re.search(r"^Dialogue:", text, re.M):
        seen = set()
        for m in re.finditer(r"^Dialogue:[^,]*,\s*(\d+):(\d+):(\d+)\.(\d+),\s*(\d+):(\d+):(\d+)\.(\d+),(?:[^,\n]*,){6}(.*)$", text, re.M):
            g = m.groups()
            words = "" if re.search(r"\\p[1-9]", g[8]) else re.sub(r"\{[^}]*\}", "", g[8])
            words = re.sub(r"\\[Nnh]", " ", words).strip()
            row = {"t": sec(*g[:4]), "end": sec(*g[4:8]), "text": words}
            # ซับที่มีเอฟเฟกต์มักซ้อนบรรทัดเดิมหลายชั้น
            if words and row["end"] - row["t"] > .3 and (row["t"], words) not in seen:
                seen.add((row["t"], words))
                rows.append(row)
        rows.sort(key=lambda r: r["t"])
    elif "-->" in text:
        for block in re.split(r"\n\s*\n", text):
            m = re.search(stamp + r"\s*-->\s*" + stamp + r"[^\n]*\n?(.*)", block, re.S)
            if m:
                g = m.groups()
                words = re.sub(r"<[^>]+>|\{[^}]+\}", "", g[8]).strip().replace("\n", " ")
                if words:
                    rows.append({"t": sec(*g[:4]), "end": sec(*g[4:8]), "text": words})
        rows.sort(key=lambda r: r["t"])
    else:
        off = re.search(r"\[offset:\s*([+-]?\d+)\s*\]", text, re.I)
        shift = int(off[1]) / 1000 if off else 0
        marks = []
        for line in text.split("\n"):
            tags = list(re.finditer(r"\[(\d+):(\d{1,2})(?:[.:](\d{1,3}))?\]", line))
            if not tags:
                continue
            words = re.sub(r"<[\d:.]+>", "", line[tags[-1].end():]).strip()
            for m in tags:
                marks.append((max(0, sec(0, m[1], m[2], m[3] or "0") - shift), words))
        marks.sort(key=lambda r: r[0])
        for i, (t, words) in enumerate(marks):
            if words:
                end = marks[i + 1][0] if i + 1 < len(marks) else t + 5
                rows.append({"t": t, "end": min(end, t + 12), "text": words})
    # ประโยคที่ร้องซ้ำ = น่าจะเป็นท่อนฮุก
    keys = [re.sub(r"[\W_]+", "", r["text"]).lower() for r in rows]
    for r, k in zip(rows, keys):
        r["hook"] = len(k) > 3 and keys.count(k) > 1
        r["t"], r["end"] = round(r["t"], 3), round(r["end"], 3)
    return rows


# ---------- แบ่งฉาก ----------
def find_shots(diffs, bright, contrast, tiny, fps):
    n = len(diffs)
    k = 8
    pad = np.pad(diffs, k, "reflect") if n > k else np.pad(diffs, k, "edge")
    win = np.lib.stride_tricks.sliding_window_view(pad, 2 * k + 1)
    around = (win.sum(1) - diffs) / (2 * k)
    # ตั้งให้ไวไว้ก่อน: ตัดเกินไม่เสียหาย แต่ตัดขาดจะมีคัตแปลก ๆ โผล่กลางคลิป
    cut = (diffs > 7) & (diffs > 2.5 * around + 2)
    cut[0] = False
    edges = [0] + [int(i) for i in np.flatnonzero(cut)] + [n]
    shots = []
    for a, z in zip(edges, edges[1:]):
        inner = diffs[a + 1:z]
        mid = slice(a, z)
        if z - a < .5 * fps or bright[mid].mean() < 16 or bright[mid].mean() > 247 or contrast[mid].mean() < 7:
            continue
        shots.append({"id": len(shots), "a": a, "z": z, "motion": float(np.mean(inner)),
                      "sig": [int(v) for v in tiny[(a + z) // 2]]})
    order = np.argsort(np.argsort([s["motion"] for s in shots]))
    for s, r in zip(shots, order):
        s["rank"] = round(float(r) / max(1, len(shots) - 1), 3)
        s["motion"] = round(s["motion"], 2)
    return shots

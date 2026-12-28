"""วิเคราะห์เพลง (บีต ความแรง) เนื้อเพลง (LRC/SRT) และแบ่งฉากในวิดีโอ"""
import re

import numpy as np

SR, HOP, WIN = 22050, 256, 1024
MATCH = .35   # เพลงเดียวกันได้ราว 0.5-1 เพลงอื่นไม่ถึง 0.25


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


def _colour(y):
    """สีเสียงแบบหยาบ: 24 ย่านความถี่ ราว 21 ครั้งต่อวินาที หักค่าเฉลี่ยรอบ ๆ ออก ความดังเบาจึงไม่มีผล"""
    hop, win = 1024, 2048
    y = np.concatenate([y, np.zeros(win, np.float32)])
    frames = np.lib.stride_tricks.sliding_window_view(y, win)[::hop]
    edges = np.unique(np.round(np.geomspace(6, win // 2, 25)).astype(int))
    window, out = np.hanning(win).astype(np.float32), []
    for i in range(0, len(frames), 2000):
        mag = np.abs(np.fft.rfft(frames[i:i + 2000] * window, axis=1))
        out.append(np.log(1e-3 + np.add.reduceat(mag, edges[:-1], axis=1) / np.diff(edges)))
    b = np.concatenate(out)
    k = 43
    total = np.cumsum(np.pad(b, ((k // 2 + 1, k // 2), (0, 0)), "edge"), axis=0)
    b = b - (total[k:] - total[:-k]) / k
    return b.astype(np.float32), SR / hop


def find_song(song_y, video_y):
    """หาว่าเพลงนี้ดังอยู่ช่วงไหนของอนิเมะ (คือ OP/ED นั่นเอง) คืน [[เริ่ม, จบ]] เป็นวินาที

    ไล่เทียบเพลงทีละ 10 วินาที ช่วงที่นับต้องตรงกันหลายท่อนติดกันที่ระยะเลื่อนเดียวกัน เพลงที่แค่จังหวะคล้ายจึงไม่ติด"""
    a, rate = _colour(song_y)
    v, _ = _colour(video_y)
    n = int(10 * rate)
    step = n // 2
    if len(v) < 2 * n or len(a) < n:
        return []
    fft = 2 ** int(np.ceil(np.log2(len(v) + n)))
    V = np.fft.rfft(v, fft, axis=0)
    power = np.cumsum(np.r_[0, (v.astype(np.float64) ** 2).sum(1)])
    power = np.sqrt(np.maximum(1e-3, power[n:] - power[:-n]))
    hits = {}
    for s in range(0, len(a) - n + 1, step):
        w = a[s:s + n]
        size = np.sqrt((w ** 2).sum())
        if size < 1:
            continue
        ncc = np.fft.irfft((V * np.conj(np.fft.rfft(w, fft, axis=0))).sum(1), fft)[:len(power)] / (size * power)
        for i in np.flatnonzero(ncc > MATCH):
            if ncc[i] == ncc[max(0, i - 40):i + 41].max():
                hits.setdefault(s // step, []).append(int(i))
    runs = []   # [ท่อนล่าสุด, ระยะเลื่อน, เริ่ม, จบ, จำนวนท่อน]
    for k in sorted(hits):
        for i in hits[k]:
            for r in runs:
                if 0 < k - r[0] <= 3 and abs(i - k * step - r[1]) <= 3:
                    r[0], r[3], r[4] = k, i + n, r[4] + 1
                    break
            else:
                runs.append([k, i - k * step, i, i + n, 1])
    out = []
    for x, z in sorted((r[2] / rate, r[3] / rate) for r in runs if r[4] >= 3):
        if out and x <= out[-1][1] + 10:
            out[-1][1] = max(out[-1][1], z)
        else:
            out.append([x, z])
    return [[round(float(x), 1), round(float(z), 1)] for x, z in out]


def snap_speech(y, start, end):
    """AI บอกเวลาคลาดได้ราวครึ่งวินาที: ขยับขอบไปจุดที่เสียงเงียบสุดแถวนั้น จะได้ไม่ตัดกลางคำ"""
    n = SR // 50
    def quiet(lo, hi):
        lo, hi = max(0, lo), max(0, hi)
        b = y[int(lo * SR):int(hi * SR)]
        b = b[:len(b) // n * n].reshape(-1, n)
        if len(b) < 10:
            return None
        rms = np.convolve(np.sqrt((b ** 2).mean(1)), np.ones(6) / 6, "valid")
        return lo + (int(np.argmin(rms)) + 3) / 50
    a, z = quiet(start - 1, start + .25), quiet(end - .25, end + 1)
    return round(start if a is None else a, 2), round(end if z is None else z, 2)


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
    return mark_hooks(rows)


def mark_hooks(rows):
    """ประโยคที่ร้องซ้ำ = น่าจะเป็นท่อนฮุก"""
    keys = [re.sub(r"[\W_]+", "", r["text"]).lower() for r in rows]
    for r, k in zip(rows, keys):
        r["hook"] = len(k) > 3 and keys.count(k) > 1
        r["t"], r["end"] = round(r["t"], 3), round(r["end"], 3)
    return rows


def to_srt(rows, offset=0):
    def clock(t):
        ms = max(0, round((t + offset) * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "\n".join(f"{i}\n{clock(r['t'])} --> {clock(r['end'])}\n{r['text']}\n" for i, r in enumerate(rows, 1))


# ---------- หาซับที่ฝังในภาพ ----------
def _text_box(line, box_mid, edges=None):
    """หาบรรทัดตัวหนังสือในหนึ่งภาพ คืน (คอลัมน์ซ้าย, ขวา, แถวบน, ล่าง) หรือ None"""
    best = None
    for need, k in ((9, 3), (18, 2)):                  # ประโยคปกติติดกัน 3 ช่อง หรือคำสั้น ๆ ที่เส้นชัด 2 ช่อง
        for r in np.flatnonzero((line >= need).sum(1) >= k):
            cols = np.flatnonzero(line[r] >= 5)
            for group in np.split(cols, np.flatnonzero(np.diff(cols) > 3) + 1):   # เว้นวรรคได้ไม่เกิน 2 ช่อง
                strong = line[r, group] >= need
                run = max((len(x) for x in "".join("x" if v else " " for v in strong).split()), default=0)
                # ซับบทพูดอยู่กึ่งกลางจอ ซับเพลงชอบชิดขอบซ้ายหรือขวา (ต้องยาวและแน่นกว่า) ลายฉากหลังมักไม่ใช่ทั้งสองแบบ
                centred = abs((group[0] + group[-1] + 1) / 2 - box_mid) <= 3
                if edges:
                    ok = not centred and run >= 4 and strong.mean() > .5 and (edges[0] <= group[0] <= edges[0] + 4 or edges[1] - 4 <= group[-1] <= edges[1])
                else:
                    ok = centred and run >= k
                if not ok:
                    continue
                if best is None or line[r, group].sum() > best[0]:
                    best = (line[r, group].sum(), int(group[0]), int(group[-1]), int(r))
    if best is None:
        return None
    _, a, z, r = best
    # ซับสองบรรทัด: รวมแถวติดกันที่มีเส้นตัวหนังสือในแนวเดียวกัน
    solid = (line[:, a:z + 1] >= 9).sum(1) >= 2
    top = bottom = r
    while top > 0 and solid[max(0, top - 3):top].any():
        top -= 1
    while bottom < len(line) - 1 and solid[bottom + 1:bottom + 4].any():
        bottom += 1
    wide = np.flatnonzero((line[top:bottom + 1] >= 9).any(0))
    wide = wide[(wide >= a - 8) & (wide <= z + 8)]
    return min(a, int(wide.min(initial=a))), max(z, int(wide.max(initial=z))), top, bottom + 2


def _looks_like_sub(grid, i, j, x0, y0, x1, y1):
    """แยกซับออกจากลายฉาก (หญ้า ไม้ อิฐ): ซับโผล่มาและหายไปทันที เส้นแน่น และไม่ขยับ"""
    _, rows, cols = grid.shape
    area = (slice(int(y0 * rows), int(np.ceil(y1 * rows))), slice(int(x0 * cols), int(np.ceil(x1 * cols))))
    here = grid[(slice(i, j + 1), *area)].astype(float)
    ink = here.sum((1, 2)).mean()
    if ink / here[0].size < 2:
        return False
    for k in (i - 3, j + 3):
        if 0 <= k < len(grid):
            side = grid[(k, *area)].astype(float)
            # ลายเดิมอยู่ตรงนี้อยู่แล้ว: ผ่านได้ต่อเมื่อมีเส้นเพิ่มขึ้นมาชัดเจน
            if side.sum() / ink > .55 and np.clip(here.mean(0) - side, 0, None).mean() < 1.6:
                return False
    share = ink / (grid[i:j + 1].sum() / (j - i + 1) + 1)
    jitter = here.std(0).sum() / (here.mean(0).sum() + 1)
    return not (share < .35 and jitter > .2 and j - i < 12)


PAD = 6   # เผื่อขอบดำของตัวหนังสือและขอบฟุ้งของเบลอ (พิกเซล ที่ภาพสูง 360)


def _tight(masks, area):
    """วัดขอบซับจริงทีละบรรทัดจากภาพขาวดำของช่วงที่ซับประโยคเดียวค้างอยู่ คืน [(x0, y0, x1, y1)] เป็นพิกเซล"""
    x0, y0, x1, y1 = area
    ink = masks[:, y0:y1, x0:x1].mean(0) >= .5          # ซับค้างที่เดิมตลอด ลายฉากหลังส่วนใหญ่ไม่
    rows = ink.sum(1)
    if rows.max(initial=0) < 4:
        return []
    # แยกบรรทัดตรงร่องที่แทบไม่มีเส้น (หางตัว g y อาจยื่นลงมานิดหน่อย)
    on = rows > max(1, .12 * np.percentile(rows[rows > 0], 85))
    ys = np.flatnonzero(on)
    bands = [b for b in np.split(ys, np.flatnonzero(np.diff(ys) > 2) + 1) if len(b) >= 5]
    lines = []
    for i, b in enumerate(bands):
        # กินพื้นที่ถึงครึ่งร่อง เพื่อเก็บหางตัวหนังสือและวรรณยุกต์
        lo = max(b[0] - 7, (bands[i - 1][-1] + b[0]) // 2 if i else 0, 0)
        hi = min(b[-1] + 8, (b[-1] + bands[i + 1][0]) // 2 + 1 if i + 1 < len(bands) else len(rows))
        part = ink[lo:hi]
        cols = np.flatnonzero(part.any(0))
        words = np.split(cols, np.flatnonzero(np.diff(cols) > 22) + 1)
        main = max(words, key=lambda c: part[:, c].sum())
        ys = np.flatnonzero(part[:, main[0]:main[-1] + 1].sum(1) >= 2)
        if main[-1] - main[0] >= 8 and len(ys):
            lines.append((x0 + int(main[0]), y0 + lo + int(ys[0]), x0 + int(main[-1]) + 1, y0 + lo + int(ys[-1]) + 1, int(part[:, main].sum())))
    most = max((l[4] for l in lines), default=0)
    return [l[:4] for l in lines if l[4] > .12 * most]


def _sentences(grid, i, j, area):
    """แบ่งช่วงที่ซับต่อกันสนิทออกเป็นประโยค ดูจากหน้าตาซับที่เปลี่ยนไป"""
    x0, y0, x1, y1 = area
    g = grid[i:j + 1, y0:y1, x0:x1].astype(float)
    change = np.abs(np.diff(g, axis=0)).sum((1, 2)) / (np.maximum(g[1:].sum((1, 2)), g[:-1].sum((1, 2))) + 1)
    cuts = [0] + [int(k) + 1 for k in np.flatnonzero(change > .55)] + [len(g)]
    return [(i + a, i + z - 1) for a, z in zip(cuts, cuts[1:])]


def sub_times(grid, box, step, masks=None):
    """คืน [เฟรมเริ่ม, เฟรมจบ, x, y, w, h] ของซับแต่ละช่วง กรอบคลุมแค่ตัวหนังสือ

    ถ้ามี masks จะวัดขอบระดับพิกเซลและแยกกรอบทีละบรรทัด"""
    out = _find_times(grid, box, step, masks, False)
    # ซับชิดขอบหาแยกอีกรอบ จะได้ไม่แย่งกับซับกลางจอ ตัดอันที่ซ้ำกับของเดิม
    for s in _find_times(grid, box, step, masks, True):
        x, y = s[2] + s[4] / 2, s[3] + s[5] / 2
        if not any(r[0] <= s[0] and s[1] <= r[1] and r[2] <= x <= r[2] + r[4] and r[3] <= y <= r[3] + r[5] for r in out):
            out.append(s)
    return sorted(out)


def _find_times(grid, box, step, masks, side):
    _, rows, cols = grid.shape
    r0, r1 = int(box["y"] * rows), min(rows, int(np.ceil((box["y"] + box["h"]) * rows)))
    c0, c1 = int(box["x"] * cols), int(np.ceil((box["x"] + box["w"]) * cols))
    g = grid[:, r0:r1, c0:c1].astype(np.int32)
    if g.shape[1] < 3:
        g = np.pad(g, ((0, 0), (0, 3 - g.shape[1]), (0, 0)))
    line = g[:, :-2] + g[:, 1:-1] + g[:, 2:]           # หนึ่งบรรทัดสูงราว 3 ช่อง
    # กรอบที่ลากไว้นอกกลางจอ ให้ยึดกลางกรอบแทน
    mid = box["x"] + box["w"] / 2
    mid = (.5 if abs(mid - .5) < .15 else mid) * cols - c0
    edges = side and (max(0, .02 * cols - c0), min(c1, .98 * cols) - c0 - 1)
    found = [(int(i), b) for i in np.flatnonzero((line >= 9).sum(2).max(1) >= 2) if (b := _text_box(line[i], mid, edges))]
    groups = []
    for i, b in found:
        if groups and i - groups[-1][-1][0] <= 3:
            groups[-1].append((i, b))
        else:
            groups.append([(i, b)])
    out = []
    for grp in groups:
        if len(grp) < 3:                               # ซับจริงค้างอยู่เกินครึ่งวินาที
            continue
        a, z, top, bottom = (np.array([b[k] for _, b in grp]) for k in range(4))
        # ใช้ขอบที่กว้างเกือบสุด ไม่ให้ภาพเดียวที่จับเกินมาขยายกรอบ
        x0, x1 = np.percentile(a, 8) + c0 - 1.5, np.percentile(z, 92) + c0 + 2.5
        y0, y1 = np.percentile(top, 8) + r0 - .7, np.percentile(bottom, 92) + r0 + 1.7
        x0, y0, x1, y1 = max(0, x0 / cols), max(0, y0 / rows), min(1, x1 / cols), min(1, y1 / rows)
        first, last = grp[0][0] * step, grp[-1][0] * step
        if not _looks_like_sub(grid, grp[0][0], grp[-1][0], x0, y0, x1, y1):
            continue
        if masks:
            H, W = masks(0, 1).shape[1:]
            cells = (max(0, int(x0 * cols) - 1), max(0, int(y0 * rows) - 1), min(cols, int(np.ceil(x1 * cols)) + 1), min(rows, int(np.ceil(y1 * rows)) + 1))
            area = cells[0] * W // cols, cells[1] * H // rows, cells[2] * W // cols, cells[3] * H // rows
            parts = _sentences(grid, grp[0][0], grp[-1][0], cells)
            # นับเฉพาะประโยคที่นิ่งเกินครึ่งวินาที และแต่ละบรรทัดสูงแบบตัวหนังสือ ไม่งั้นคือลายฉาก
            fine = [[l for l in _tight(masks(i, j + 1), area) if l[3] - l[1] <= .14 * H] if j - i >= 2 else [] for i, j in parts]
            for n, (i, j) in enumerate(parts):
                # ช่วงเปลี่ยนประโยคสั้น ๆ วัดไม่ได้: ใช้กรอบของประโยคที่ติดกัน
                lines = fine[n] or (j - i < 2 and (n and fine[n - 1] or n + 1 < len(fine) and fine[n + 1])) or []
                for lx, ly, rx, ry in lines:
                    lx, ly, rx, ry = max(0, lx - PAD) / W, max(0, ly - PAD) / H, min(W, rx + PAD) / W, min(H, ry + PAD) / H
                    out.append([max(0, i * step - step), j * step + step, *(round(float(v), 4) for v in (lx, ly, rx - lx, ry - ly))])
            continue
        out.append([max(0, first - step), last + step, *(round(float(v), 4) for v in (x0, y0, x1 - x0, y1 - y0))])
    return out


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

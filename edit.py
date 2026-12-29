"""สมองของการตัดต่อ: วางจุดตัดบนเพลง แล้วเลือกฉากมาใส่ทีละช่อง"""
import random
from bisect import bisect_left
from fractions import Fraction

import numpy as np

PACE = {"slow": 1.6, "normal": 1.0, "fast": .5}
ALIKE = 6    # ภาพต่างกันไม่ถึงเท่านี้ (จาก 255) ถือว่าเป็นมุมเดิมที่ตัดกลับมา
TONE = 5., 12.   # โทนสีต่างกันเท่านี้ (จาก 255) เริ่มสงสัย / มั่นใจ ว่าเป็นคนละสถานที่
MARGIN = 2   # เว้นขอบฉากกี่เฟรม กันภาพฉากข้าง ๆ แลบเข้ามา


def _near(xs, t):
    i = bisect_left(xs, t)
    return min(xs[max(0, i - 1):i + 1], key=lambda x: abs(x - t), default=None)


def energy_at(song, lyrics, a, z):
    """ความแรงของเพลงช่วง a-z มองกว้างออกไปอีกข้างละ 2 วินาที จังหวะตัดจะได้เปลี่ยนตามท่อน ไม่แกว่งทุกบีต"""
    e = song["energy"]
    lo, hi = max(0, int((a - 2) * 2)), int(np.ceil((z + 2) * 2))
    part = e[lo:max(lo + 1, hi)]
    v = float(np.mean(part)) if part else .5
    mid = (a + z) / 2
    if any(l["hook"] and l["t"] <= mid < l["end"] for l in lyrics):
        v = max(.7, min(1, v + .2))
    return v


def must_cut(song, lyrics, start, end, shortest):
    """จุดที่ต้องตัดแน่ ๆ: ต้นประโยคร้อง และท้ายท่อนที่ตามด้วยดนตรียาว ๆ"""
    hard = [start, end]
    marks = [l["t"] for l in lyrics]
    marks += [l["end"] for l, nxt in zip(lyrics, lyrics[1:] + [None]) if nxt is None or nxt["t"] - l["end"] > 2]
    every = [b for b in song["beats"] if start < b < end]
    for t in marks:
        if not start + .4 < t < end - .4:
            continue
        b, o = _near(every, t), _near(song["onsets"], t)
        if b is not None and abs(b - t) <= .2:
            t = b
        elif o is not None and abs(o - t) <= .12:
            t = o
        if min(abs(t - h) for h in hard) >= shortest:
            hard.append(t)
    return sorted(hard)


def wanted_length(song, lyrics, t, z, speed, cap):
    return min(cap, 5.2 * .38 ** energy_at(song, lyrics, t, min(z, t + 4)) * speed)   # ท่อนเบา ~5 วิ ท่อนแรง ~2 วิ


def plan_cuts(song, lyrics, start, end, pace, cap):
    """คืนเวลาจุดตัด: ต้นประโยคร้องมาก่อน ที่เหลือเติมที่ต้นห้องหรือกลางห้องเพลง

    cap = ความยาวฉากที่หาได้จริงในอนิเมะ (วินาที) วางช่องยาวกว่านี้ไปก็ต้องโดนผ่าอยู่ดี"""
    speed = PACE[pace]
    # บีต 1 ของห้องสำคัญสุด รองมาคือบีต 3 บีตอื่นใช้เฉพาะโหมดเร็ว
    rank = {b: {0: 0, 2: 1}.get((i - song["downbeat"]) % 4, 2) for i, b in enumerate(song["beats"])}
    beats = [b for b in song["beats"] if start < b < end and (rank[b] < 2 or pace == "fast")]
    points = must_cut(song, lyrics, start, end, 1.3 * speed)
    cuts = [start]
    for a, z in zip(points, points[1:]):
        t = a
        while True:
            want = wanted_length(song, lyrics, t, z, speed, cap)
            if z - t < 1.6 * want:
                break
            opts = [b for b in beats if t + .65 * want <= b <= min(t + 1.5 * want, z - .6 * want)]
            if not opts:
                break
            t = min(opts, key=lambda b: abs(b - t - want) / want + .3 * rank[b])
            cuts.append(t)
        cuts.append(z)
    return cuts


def oped_ids(p):
    """ฉากจาก OP/ED: ช่วงที่เพลงนี้ดังในอนิเมะ รวมกับฉากที่ AI เห็นเครดิต"""
    fps = float(Fraction(p["video"]["fps"]))
    info = p.get("ai_shots") or {}
    ids = {s["id"] for s in p["shots"] if info.get(str(s["id"]), {}).get("credit")
           or any(a * fps <= (s["a"] + s["z"]) / 2 <= z * fps for a, z in p.get("openings") or [])}
    return ids if len(ids) < .6 * len(p["shots"]) else set()   # ใส่มาแต่คลิป OP: ใช้ได้เต็มที่


class Picker:
    def __init__(self, project, clips=(), seed=None):
        self.p = project
        self.fps = Fraction(project["video"]["fps"])
        o = project["options"]
        banned = set(project.get("banned", []))
        skips = [(a * self.fps, z * self.fps) for a, z in o["skips"]]
        self.shots = [s for s in project["shots"] if s["id"] not in banned
                      and not any(a < s["z"] and s["a"] < z for a, z in skips)]
        self.byid = {s["id"]: s for s in project["shots"]}
        self.pos = {s["id"]: i / max(1, len(self.shots) - 1) for i, s in enumerate(self.shots)}
        self.story = {"story": 2.5, "loose": .8, "mix": 0}[o["order"]]
        self.rng = random.Random(seed)
        self.used = {}
        self.info = project.get("ai_shots") or {}
        shift = o["lyric_offset"]
        self.segs = [{**g, "t": g["t"] + shift, "end": g["end"] + shift, "scores": {i: v for i, v in g["picks"]}}
                     for g in project.get("ai_segs") or []]
        self.oped = oped_ids(project)
        self.oped_used, self.oped_max = 0, 10 ** 6
        self.row = {s["id"]: k for k, s in enumerate(project["shots"])}
        self.sigs = np.array([s["sig"] for s in project["shots"]], np.float32)
        self.looks = None
        self.border = borders(project["shots"], self.info, float(self.fps))
        light = self.sigs.reshape(len(self.sigs), -1, 3)
        glow, tint = light.mean((1, 2)), (light.max(2) - light.min(2)).mean(1)
        self.dull = .6 * np.clip((45 - glow) / 30, 0, 1) + 1. * np.clip((20 - glow) / 10, 0, 1) + .3 * np.clip((25 - tint) / 25, 0, 1)    # มืดมองไม่ออก หรือสีซีด
        self.alike = np.zeros(len(self.sigs), bool)      # หน้าตาเหมือนฉากที่ใช้ไปแล้ว
        for c in clips:
            self.use(c)

    def use(self, c):
        a, z = c["src"], c["src"] + c["frames"]
        for s in self.byid.values():     # คลิปที่เล่นต่อเนื่องอาจกินหลายฉาก
            if s["id"] == c["shot"] or (s["a"] < z - MARGIN and a + MARGIN < s["z"]):
                self.used.setdefault(s["id"], []).append((a, z))
                self.alike |= np.abs(self.sigs - self.sigs[self.row[s["id"]]]).mean(1) < ALIKE
        self.oped_used += c["shot"] in self.oped

    def alikes(self, x, y):
        """ภาพต่างกันแค่ไหน ระหว่างฉากแถว x กับแถว y ทุกคู่"""
        if self.looks is None:
            self.looks = np.stack([np.abs(self.sigs - v).mean(1) for v in self.sigs])
        return self.looks[np.ix_(x, y)]

    def window(self, shot, need, energy):
        """หาช่วงว่างในฉากที่ยังไม่ถูกใช้ คืนเฟรมเริ่ม หรือ None"""
        lo, hi = shot["a"] + MARGIN, shot["z"] - MARGIN - need
        if hi < lo:
            return None
        spots, at = [], lo
        for a, z in sorted(self.used.get(shot["id"], [])):
            if a - at >= need:
                spots.append((at, a - need))
            at = max(at, z)
        if hi >= at:
            spots.append((at, hi))
        if not spots:
            return None
        a, z = spots[0]
        # ฉากเร็ว: ข้ามช่วงตั้งท่าไปเล็กน้อย
        return min(z, a + int((z - a) * .35 * energy))

    def fit(self, sid, a, z):
        """0..1 ฉากนี้เข้ากับความหมายเพลงช่วงวินาที a-z แค่ไหน ตามที่ AI ให้คะแนน"""
        best, share = None, 0
        for g in self.segs:
            o = min(z, g["end"]) - max(a, g["t"])
            if o > share:
                best, share = g, o
        if best is None:
            return 0
        score = best["scores"].get(sid)
        if score is not None:
            return score / 10
        return .25 if set(best["moods"]) & set(self.info.get(str(sid), {}).get("moods", [])) else 0

    def rank(self, need, energy, where, near=(), avoid=(), when=None, count=1, fresh=False, between=None):
        """เรียงฉากที่เหมาะกับช่องนี้ near = ฉากข้างเคียง, avoid = ฉากที่ไม่เอา, when = ช่วงวินาทีในเพลง

        ฉากที่ยังไม่เคยใช้มาก่อนเสมอ fresh = ถ้าไม่เหลือฉากใหม่ ให้คืนว่าง ไม่เอาของซ้ำ"""
        smart = bool(self.segs) and when is not None
        tiers = [[] for _ in range(5)]
        for s in self.shots:
            sid = s["id"]
            if sid in avoid:
                continue
            used, src = sid in self.used, self.window(s, need, energy)
            if src is not None and not used:
                # 0 ฉากใหม่, 1 ฉากใหม่แต่ภาพเหมือนฉากที่ใช้แล้ว, 2 ฉาก OP/ED เกินโควตา
                tier = 2 if sid in self.oped and self.oped_used >= self.oped_max else int(self.alike[self.row[sid]])
            elif fresh:
                continue
            elif src is not None:
                tier = 3          # ฉากเดิมแต่คนละช่วง
            elif usable_frames(s) >= need and sid not in near:
                tier, src = 4, s["a"] + MARGIN
            else:
                continue
            cost = abs(s["rank"] - energy) * (.5 if smart else 1)
            cost += self.story * (.4 if smart else 1) * abs(self.pos[sid] - where)
            cost += .35 * len(self.used.get(sid, [])) + self.rng.random() * (.1 if smart else .2)
            info = self.info.get(str(sid), {})
            cost += 1.5 * bool(info.get("weird")) + .8 * bool(info.get("credit")) + .4 * (sid in self.oped)
            fit = self.fit(sid, *when) if smart else 0
            cost -= 1.8 * fit
            if between:      # เปลี่ยนฉากแล้วเรื่องยังเดินต่อ: เอาฉากที่อยู่ระหว่างคลิปก่อนหน้ากับถัดไป
                lo, hi = between
                off = max(0, lo - s["a"], s["a"] - hi) if lo <= hi else min(abs(s["a"] - lo), abs(s["a"] - hi))
                cost += min(2.5, float(off / self.fps) / 40)
            for n in near:
                if n == sid:
                    cost += 1.5
                elif n in self.row:
                    gap = np.abs(self.sigs[self.row[sid]] - self.sigs[self.row[n]]).mean()
                    cost += max(0, 1 - gap / 14) * .8
            tiers[tier].append((cost, sid, int(src), fit))
        got = [x for t in tiers for x in sorted(t)][:count]
        return [{"shot": i, "src": src, "fit": round(f, 2)} for _, i, src, f in got]

    def pick(self, *args, **kw):
        got = self.rank(*args, **kw)
        return {k: got[0][k] for k in ("shot", "src")} if got else None


def focus_shots(shots, ranges, fps):
    """ฉากที่อยู่ในช่วงเวลาที่สั่งเน้น (ดูจากกึ่งกลาง จะได้ไม่ติดฉากข้าง ๆ มา)"""
    return [s for s in shots if any(a * fps <= (s["a"] + s["z"]) / 2 <= z * fps or s["a"] <= (a + z) / 2 * fps < s["z"]
                                    for a, z in ranges)]


def usable_frames(shot):
    return shot["z"] - shot["a"] - 2 * MARGIN


def song_range(p):
    dur = p["song"]["duration"]
    o = p["options"]
    a = min(max(0, o["start"] or 0), max(0, dur - 1))
    z = min(dur, o["end"]) if o["end"] else dur
    return (a, z) if z - a >= 1 else (a, dur)


def shifted_lyrics(p):
    d = p["options"]["lyric_offset"]
    return [{**l, "t": l["t"] + d, "end": l["end"] + d} for l in p["lyrics"]]


def place_focus(p, pk, slots, beat_frames, lyrics, start):
    """จองช่องที่เพลงแรงที่สุดให้ฉากที่สั่งเน้นก่อน ฉากอื่นค่อยเติมทีหลัง"""
    fps, fixed = float(pk.fps), {}
    wanted = focus_shots(pk.shots, p["options"].get("focus") or [], fps)
    wanted = sorted((s for s in wanted if usable_frames(s) >= 6), key=lambda s: -s["rank"])
    for s in wanted:
        def heat(slot):
            a, z = slot
            near = any(c["shot"] == s["id"] and abs(c["at"] - a) < 6 * fps for c in fixed.values())
            return energy_at(p["song"], lyrics, start + a / fps, start + z / fps) - (1 if near else 0)
        free = [x for x in slots if x[0] not in fixed]
        fit = [x for x in free if pk.window(s, x[1] - x[0], 0) is not None]
        if not fit and not any(c["shot"] == s["id"] for c in fixed.values()):
            # ฉากสั้นกว่าทุกช่อง: ผ่าช่องที่แรงที่สุดตรงบีต
            for a, z in sorted(free, key=heat, reverse=True):
                b = max((b for b in beat_frames if a + 6 <= b <= min(z - 6, a + usable_frames(s))), default=None)
                if b:
                    slots = sorted([x for x in slots if x[0] != a] + [(a, b), (b, z)])
                    fit = [(a, b)]
                    break
        if not fit:
            continue
        a, z = max(fit, key=heat)
        fixed[a] = {"at": a, "frames": z - a, "shot": s["id"], "src": pk.window(s, z - a, .5)}
        pk.use(fixed[a])
    return slots, fixed


# ---------- เล่าเรื่อง: คิดทั้งเพลงพร้อมกัน ให้ภาพเดินหน้าตามต้นฉบับ ----------
def find_peak(song, lyrics, start, end):
    """คืน (เริ่มช่วงย้อนความหลัง, เริ่มท่อนพีค) หรือ None ถ้าเพลงสั้นไป"""
    if end - start < 45:
        return None
    downs = [b for i, b in enumerate(song["beats"]) if (i - song["downbeat"]) % 4 == 0]
    hooks = [l["t"] for prev, l in zip([None] + lyrics, lyrics) if l["hook"] and (prev is None or not prev["hook"] or l["t"] - prev["end"] > 6)]
    def level(a, z):
        part = song["energy"][int(max(0, a) * 2):int(z * 2)]
        return float(np.mean(part)) if part else 0
    room = [t for t in (hooks or downs) if start + .4 * (end - start) < t < end - 10]
    room = room or [t for t in downs if start + .4 * (end - start) < t < end - 10]
    if not room:
        return None
    peak = max(room, key=lambda t: level(t, t + 10) + .6 * (level(t, t + 6) - level(t - 6, t)) + .3 * (t - start) / (end - start))
    # ชิดต้นประโยคร้องก็ใช้ต้นประโยคเลย จะได้ไม่เสียจุดตัดที่ตรงคำร้อง
    sung = [l["t"] for l in lyrics if start < l["t"] < end - 10]
    peak = _near(sung, peak) if sung and abs(_near(sung, peak) - peak) < 2.1 else peak
    peak = _near(song["beats"], peak) if abs(_near(song["beats"], peak) - peak) <= .2 else peak
    back = [t for t in downs + sung if peak - 13 <= t <= peak - 5.9 and t > start]
    return (min(back, key=lambda t: abs(peak - 9 - t) - 4 * (t in sung)), peak) if back else None


def borders(shots, info, fps):
    """0..1 ต่อฉาก: ฉากนี้ขึ้นเหตุการณ์ใหม่หรือเปล่า (สถานที่หรือเวลาเปลี่ยนไปจากฉากก่อนหน้า)

    เทียบโทนสีของฉากก่อนหน้ากับฉากถัดไปฝั่งละไม่เกิน 8 ฉากใน 20 วินาที ถ้าไม่มีคู่ไหนสีใกล้กันเลยคือคนละที่
    (คุยกันแล้วตัดสลับหน้าไปมาจึงยังนับเป็นเหตุการณ์เดียว) ถ้า AI ดูฉากไว้แล้วจะเชื่อ AI ด้วย"""
    n, far = len(shots), np.zeros(len(shots))
    if not n:
        return far
    sig = np.array([s["sig"] for s in shots], np.float32).reshape(n, -1, 3)
    tone = np.sort(np.stack([sig[..., 0] - sig[..., 1], sig[..., 1] - sig[..., 2]], -1), 1).reshape(n, -1)
    for k in range(1, n):
        left = [i for i in range(max(0, k - 8), k) if i == k - 1 or shots[k - 1]["z"] - shots[i]["a"] < 20 * fps]
        right = [i for i in range(k, min(n, k + 8)) if i == k or shots[i]["z"] - shots[k]["a"] < 20 * fps]
        far[k] = np.abs(tone[left][:, None] - tone[right][None]).mean(-1).min()
    # เรื่องที่สีจัดทุกฉาก เกณฑ์ต้องสูงขึ้นตาม ไม่งั้นทุกคัตกลายเป็นเหตุการณ์ใหม่
    low, high = max(TONE[0], np.percentile(far, 70)), max(TONE[1], np.percentile(far, 90))
    out = np.clip((far - low) / (high - low + 1e-6), 0, 1)
    for k in range(1, n):
        if shots[k]["a"] - shots[k - 1]["z"] > .8 * fps:      # จอดำหรือขาวคั่นอยู่
            out[k] = 1
        x = info.get(str(shots[k]["id"]), {})
        if "new" in x:
            out[k] = 1 if x["new"] else .4 * out[k]
    out[0] = 1
    return out


class Reel:
    """ต้นฉบับทั้งม้วนในรูปผลรวมสะสมต่อเฟรม คิดคะแนนของช่วงไหน ยาวเท่าไหร่ ได้ทันทีทีละหลายพันช่วง"""
    def __init__(self, p, pk, shots, lyrics, start):
        self.p, self.pk, self.shots, self.lyrics, self.start = p, pk, shots, lyrics, start
        fps = self.fps = float(pk.fps)
        self.a, self.z = np.array([s["a"] for s in shots]), np.array([s["z"] for s in shots])
        size = self.size = int(self.z[-1]) + 1
        ban, own, poor, heat, edge = np.ones(size), np.zeros(size, int), np.zeros(size), np.zeros(size), np.zeros(size)
        fits = [np.zeros(size) for _ in pk.segs]
        border = pk.border
        for k, s in enumerate(shots):
            x, row = pk.info.get(str(s["id"]), {}), pk.row[s["id"]]
            # ฉากแวบสั้น ๆ ที่ไม่อยู่ในรายการ เล่นผ่านไปได้ ไม่ต้องตัดออก
            stop = shots[k + 1]["a"] if k + 1 < len(shots) and shots[k + 1]["a"] - s["z"] < .5 * fps else s["z"]
            w = slice(s["a"], stop)
            ban[w], own[w], heat[w], edge[s["a"]] = 0, row, s["rank"], border[row]
            poor[w] = (1.5 * bool(x.get("weird")) + .8 * bool(x.get("credit")) + .5 * (s["id"] in pk.oped) + pk.dull[row]
                       + .4 * pk.rng.random())
            for f, g in zip(fits, pk.segs):
                f[w] = g["scores"][s["id"]] / 10 if s["id"] in g["scores"] else .25 if set(g["moods"]) & set(x.get("moods", [])) else 0
        run = lambda v: np.concatenate([[0], np.cumsum(v)])
        self.own, self.story = own, run(1 - ban) / max(1, (1 - ban).sum())
        self.ban, self.poor, self.heat, self.edge, self.fits = run(ban), run(poor), run(heat), run(edge), [run(f) for f in fits]
        self.cuts = np.append(self.a, 10 ** 9)
        self.beats = np.array(p["song"]["beats"] or [0.])

    def frame(self, t):
        return round((t - self.start) * self.fps)

    def cost(self, x, y, u, q):
        """ต้นทุนของการเล่นต้นฉบับเฟรม x ถึง y (หลายช่วงพร้อมกัน) ในเพลงวินาที u ถึง q: (ต่อเวลา, ครั้งเดียว)"""
        fps, cuts, need = self.fps, self.cuts, int(y[0] - x[0])
        mean = lambda v: (v[y] - v[x]) / need
        rate = mean(self.poor) + 1.2 * np.abs(mean(self.heat) - energy_at(self.p["song"], self.lyrics, u, q))
        for f, g in zip(self.fits, self.pk.segs):
            s0, s1 = max(u, g["t"]), min(q, g["end"])
            if s1 > s0:
                i, j = x + self.frame(s0) - self.frame(u), x + self.frame(s1) - self.frame(u)
                rate = rate - 2.5 * (f[j] - f[i]) / need
        once = 7 * (self.edge[y] - self.edge[x + 1])                      # ข้ามไปเหตุการณ์อื่นกลางคัน
        n = np.searchsorted(cuts, x, "right")
        uncut, before = np.zeros(len(x)), x
        for k in range(12):                                               # คัตของต้นฉบับที่อยู่ข้างในควรลงใกล้บีต
            c = cuts[np.minimum(n + k, len(cuts) - 1)]
            inside = c < y
            uncut, before = np.maximum(uncut, np.minimum(c, y) - before), np.minimum(c, y)
            if not inside.any():
                break
            t = u + (np.where(inside, c, x) - x) / fps
            near = self.beats[np.clip(np.searchsorted(self.beats, t)[..., None] + [-1, 0], 0, len(self.beats) - 1)]
            once = once + np.where(inside, np.minimum(.25, np.abs(near - t[..., None]).min(-1)), 0)
        once = once + .5 * np.maximum(0, uncut / fps - 7)                 # ฉากเดียวแช่ยาวเกินไป เช่นเครดิต
        # เข้าและออกตรงรอยคัตของต้นฉบับเนียนที่สุด ห้ามโผล่มาแวบเดียวแล้วโดนตัด
        head = x - cuts[n - 1]
        once = once + 1.2 * (head > MARGIN) + 4 * (np.minimum(cuts[n], y) - x < 1.3 * fps)
        last = y - cuts[np.searchsorted(cuts, y, "right") - 1]
        once = once + np.where(last == 0, -.4, np.where(last < 1.2 * fps, 4, 0))
        return rate, once

    def clips(self, at, n, src):
        """แยกช่วงที่เล่นต่อเนื่องเป็นคลิปตามคัตของต้นฉบับ"""
        edges = [src] + [int(c) for c in self.a if src + 8 <= c <= src + n - 8] + [src + n]
        return [{"at": at + x - src, "frames": y - x, "shot": self.shots[int(np.searchsorted(self.a, x, "right")) - 1]["id"], "src": x}
                for x, y in zip(edges, edges[1:])]


def story_runs(p, pk, lyrics, points, soft, shots, where, start):
    """เล่นต้นฉบับยาวต่อเนื่องเป็นช่วง ๆ แล้วค่อยย้ายเหตุการณ์ เวลาในต้นฉบับเดินหน้าเสมอ

    points = จุดที่ย้ายเหตุการณ์ได้ (วินาทีในเพลง), soft = {จุด: ต้นทุน}, shots = ฉากที่ใช้ได้
    ลองทุกความยาวและทุกจุดเริ่มพร้อมกัน (dynamic programming) คืน [คลิป] แยกตามคัตของต้นฉบับ หรือ None ถ้าวางไม่ได้"""
    if not shots or len(points) < 2:
        return None
    reel = Reel(p, pk, shots, lyrics, start)
    song, fps, speed, frame = p["song"], reel.fps, PACE[p["options"]["pace"]], reel.frame
    a, z = reel.a, reel.z
    # ตาราง: จบเหตุการณ์ที่จุดนี้ได้แบบไหนบ้าง (เฟรมที่จบ, ต้นทุน, มาจากจุดไหน, แถวไหน, เฟรมที่เริ่ม)
    table = {0: (np.array([-10 ** 9]), np.zeros(1), None, None, None)}
    pend = {k: [] for k in range(len(points))}
    for pi, u in enumerate(points[:-1]):
        if pi not in table:
            continue
        # เริ่มที่ต้นฉาก หรือเลื่อนให้คัตแรกของต้นฉบับลงตรงจังหวะพอดี
        begins = [a + MARGIN]
        for b in [b for b in song["beats"] if u + 1.5 <= b <= u + 6][::2]:
            x = z - (frame(b) - frame(u))
            begins.append(x[x >= a + MARGIN])
        begins = np.unique(np.concatenate(begins))
        ends, costs = table[pi][:2]
        gap = (begins[None] - ends[:, None]) / fps
        far = np.where(gap < 0, np.inf, 5 * np.maximum(0, 1 - gap / 25))
        if pi:   # ต้องเป็นคนละเหตุการณ์ และหน้าตาต่างจากภาพก่อนหน้า
            other = np.minimum(1, reel.edge[begins + 1][None] - reel.edge[ends][:, None])
            far = far + 2.5 * (1 - other) + 4 * np.maximum(0, 1 - pk.alikes(reel.own[ends - 1], reel.own[begins]) / 14)
        reach = far + costs[:, None]
        came, reach = reach.argmin(0), reach.min(0)
        good = np.isfinite(reach)
        begins, came, reach = begins[good], came[good], reach[good]
        for qi in range(pi + 1, len(points)):
            q = points[qi]
            long, need = q - u, frame(q) - frame(u)
            want = min(16, 19 * .4 ** energy_at(song, lyrics, u, min(q, u + 10))) * speed      # ท่อนเบา ~14 วิ ท่อนแรง ~8 วิ
            if long > max(1.8 * want, 16) and qi > pi + 1:
                break
            stop = begins + need
            ok = stop < reel.size
            ok[ok] = reel.ban[stop[ok]] - reel.ban[begins[ok]] == 0
            if not ok.any() or long < .8:
                continue
            x, y = begins[ok], stop[ok]
            rate, once = reel.cost(x, y, u, q)
            rate = rate + 4 * np.abs((reel.story[x] + reel.story[y]) / 2 - where((u + q) / 2))
            cost = rate * (long / want) + once + 3 * np.log(long / want) ** 2 + 4 * (long < 3 * speed) + soft.get(q, 1.2)
            pend[qi].append((y, cost + reach[ok], np.full(len(x), pi), came[ok], x))
        if pend[pi + 1]:
            cols = [np.concatenate(c) for c in zip(*pend.pop(pi + 1))]
            order = np.lexsort((cols[1], cols[0] // int(fps)))        # เก็บตัวที่ดีที่สุดของแต่ละวินาที
            key = (cols[0] // int(fps))[order]
            table[pi + 1] = tuple(c[order][np.append(True, key[1:] != key[:-1])] for c in cols)
            top = np.argsort(table[pi + 1][1])[:150]                  # ตัดทางที่แพงมากทิ้ง ไม่งั้นช้า
            table[pi + 1] = tuple(c[top] for c in table[pi + 1])
    end = len(points) - 1
    if end not in table:
        return None
    path, k, j = [], end, int(table[end][1].argmin())
    while k:
        _, _, frm, row, begin = table[k]
        path.append((frame(points[int(frm[j])]), frame(points[k]), int(begin[j])))
        k, j = int(frm[j]), int(row[j])
    return [c for at, stop, src in path[::-1] for c in reel.clips(at, stop - at, src)]


def event_span(clips, i):
    """ช่วงคลิปที่เล่นต่อเนื่องกันเป็นเหตุการณ์เดียวกับคลิป i: (ตัวแรก, ตัวถัดจากตัวสุดท้าย)"""
    joined = lambda k: clips[k - 1]["src"] + clips[k - 1]["frames"] == clips[k]["src"] and not clips[k].get("fade")
    a, z = i, i + 1
    while a > 0 and joined(a):
        a -= 1
    while z < len(clips) and joined(z):
        z += 1
    return a, z


def events(p, clips, i, avoid=(), count=8):
    """เหตุการณ์อื่นที่ใส่แทนทั้งช่วงของคลิป i ได้: [{src, clips, fit}] เรียงจากเหมาะสุด ไม่ทับกับที่ใช้ไปแล้ว"""
    lo, hi = event_span(clips, i)
    pk = Picker(p)
    lyrics, (start, _) = shifted_lyrics(p), song_range(p)
    if not pk.shots:
        return []
    reel = Reel(p, pk, pk.shots, lyrics, start)
    fps, at = reel.fps, clips[lo]["at"]
    n = clips[hi - 1]["at"] + clips[hi - 1]["frames"] - at
    x = np.unique(np.concatenate([reel.a + MARGIN, *(reel.z - round(k * fps) for k in (2, 3, 4.5))]))
    x = x[(x >= MARGIN) & (x + n < reel.size)]
    x = x[reel.ban[x + n] - reel.ban[x] == 0]
    for c in clips:                                    # รวมของเดิมด้วย จะได้ไม่เสนอซ้ำ
        x = x[(x + n <= c["src"]) | (x >= c["src"] + c["frames"])]
    if not len(x):
        return []
    u, q = start + at / fps, start + (at + n) / fps
    rate, once = reel.cost(x, x + n, u, q)
    cost = rate * 1.5 + once
    if p["options"]["order"] != "mix":                 # เรื่องยังเดินหน้าต่อ
        low = clips[lo - 1]["src"] + clips[lo - 1]["frames"] if lo else 0
        high = clips[hi]["src"] - n if hi < len(clips) else reel.size
        off = np.maximum(0, np.maximum(low - x, x - high)) if low <= high else np.minimum(np.abs(x - low), np.abs(x - high))
        cost = cost + np.minimum(3, off / fps / 40)
    out, seen = [], [int(v) for v in avoid]
    for k in np.argsort(cost, kind="stable"):
        src = int(x[k])
        if all(abs(src - v) >= max(6 * fps, .6 * n) for v in seen):
            seen.append(src)
            fit = max([pk.fit(c["shot"], start + c["at"] / fps, start + (c["at"] + c["frames"]) / fps) for c in reel.clips(at, n, src)])
            out.append({"src": src, "fit": round(fit, 2), "clips": reel.clips(at, n, src)})
            if len(out) == count:
                break
    return out


def story_path(p, pk, lyrics, points, hard, shots, where, start, cap, focus=()):
    """ร้อยฉากสั้น ๆ คนละเหตุการณ์ต่อกัน (ช่วงย้อนความหลัง และฉากที่สั่งเน้น) เวลาในต้นฉบับเดินหน้าเสมอ

    points = จุดที่ตัดได้ (วินาทีในเพลง), hard = จุดที่ต้องตัด
    คืน [(เฟรมเริ่ม, เฟรมจบ, ฉาก)] หรือ None ถ้าวางไม่ได้"""
    if not shots:
        return None
    song, fps, speed = p["song"], float(pk.fps), PACE[p["options"]["pace"]]
    beat = {b: {0: 0, 2: .1}.get((i - song["downbeat"]) % 4, .3 if speed < 1 else .8) for i, b in enumerate(song["beats"])}
    n, sig = len(shots), pk.sigs[[pk.row[s["id"]] for s in shots]]
    a, z = np.array([s["a"] for s in shots]), np.array([s["z"] for s in shots])
    usable = z - a - 2 * MARGIN
    rank, pos = np.array([s["rank"] for s in shots]), np.array([pk.pos[s["id"]] for s in shots])
    info = [pk.info.get(str(s["id"]), {}) for s in shots]
    base = np.array([1.5 * bool(x.get("weird")) + .8 * bool(x.get("credit")) + .4 * (s["id"] in pk.oped) + .6 * pk.rng.random() for x, s in zip(info, shots)])
    star = np.array([s["id"] in focus for s in shots])
    smart = bool(pk.segs)
    fits = [np.array([g["scores"][s["id"]] / 10 if s["id"] in g["scores"] else .25 if set(g["moods"]) & set(x.get("moods", [])) else 0
                      for s, x in zip(shots, info)]) for g in pk.segs]
    gap = (a[None, :] - z[:, None]) / fps                    # จบฉากแถว -> เริ่มฉากคอลัมน์
    look = np.stack([np.abs(sig - x).mean(1) for x in sig])
    same = 4 * np.maximum(0, 1 - look / 14)                  # มุมเดิมต่อกันคือ jump cut
    turn = np.where(gap < -.5, np.inf, same)                 # ห้ามย้อน
    np.fill_diagonal(turn, np.inf)
    frame = lambda t: round((t - start) * fps)
    best, back, cut = {points[0]: np.zeros(n)}, {}, set(hard)
    reach = {}
    for k, q in enumerate(points[1:], 1):
        total, frm = np.full(n, np.inf), np.full((n, 2), -1)
        for pi in range(k - 1, -1, -1):
            u = points[pi]
            long, need = q - u, frame(q) - frame(u)
            if u in best and need > 0:
                if u not in reach:
                    if pi == 0:
                        reach[u] = best[u], np.full(n, -1)
                    else:
                        m = best[u][:, None] + turn
                        reach[u] = m.min(0), m.argmin(0)
                want = wanted_length(song, lyrics, u, q, speed, cap) * 1.3
                energy = energy_at(song, lyrics, u, q)
                cost = base + np.abs(rank - energy) * (.5 if smart else 1) + (2 if smart else 3) * np.abs(pos - where((u + q) / 2))
                if smart:
                    g = max(range(len(fits)), key=lambda i: min(q, pk.segs[i]["end"]) - max(u, pk.segs[i]["t"]))
                    cost = cost - 1.8 * fits[g]
                # คิดตามเวลาที่อยู่บนจอ ไม่งั้นคลิปน้อยแต่ยาวจะได้เปรียบ
                cost = cost * (long / want) + 3 * np.log(long / want) ** 2 + 3 * (long < 1.3 * speed - .02) + (0 if q in cut else beat.get(q, .5))
                cost = np.where(usable >= need, cost - 25 * star, np.inf) + reach[u][0]
                better = cost < total
                total = np.where(better, cost, total)
                frm[better, 0], frm[better, 1] = pi, reach[u][1][better]
            if u in cut or q - u > 12:
                break
        if np.isfinite(total).any():
            best[q], back[q] = total, frm
    if points[-1] not in best:
        return None
    out, k, j = [], len(points) - 1, int(np.argmin(best[points[-1]]))
    while k:
        pi, i = back[points[k]][j]
        out.append((frame(points[pi]), frame(points[k]), shots[j]))
        k, j = int(pi), int(i)
    return out[::-1]


def make_story(p, pk, lyrics, start, end, cap):
    """เล่นต้นฉบับยาวต่อเนื่องท่อนละเหตุการณ์ เดินหน้าตลอด แบบ loose จะย้อนความหลังสั้น ๆ หนึ่งครั้งก่อนเข้าท่อนพีค"""
    song, fps, speed = p["song"], float(pk.fps), PACE[p["options"]["pace"]]
    focus = {s["id"] for s in focus_shots(pk.shots, p["options"].get("focus") or [], fps)}
    # ฉาก OP/ED มีได้นิดหน่อย: เปิดให้ใช้แค่ช่วงต่อเนื่องช่วงเดียว
    oped = [s for s in pk.shots if s["id"] in pk.oped and s["id"] not in focus]
    keep, room, k = set(), .1 * (end - start) * fps, pk.rng.randrange(len(oped)) if oped else 0
    while k < len(oped) and room >= oped[k]["z"] - oped[k]["a"]:
        keep.add(oped[k]["id"])
        room -= oped[k]["z"] - oped[k]["a"]
        k += 1
    drop = {s["id"] for s in oped} - keep
    shots = [s for s in pk.shots if s["id"] not in drop]
    stars = [s for s in shots if s["id"] in focus]
    shots = [s for s in shots if s["id"] not in focus]
    every = sorted({*song["beats"], *(l["t"] for l in lyrics)})
    peak = find_peak(song, lyrics, start, end) if p["options"]["order"] == "loose" else None
    show = None                     # ช่วงของฉากที่สั่งเน้น: ต่อกันเป็นชุดเดียวในท่อนที่แรงที่สุด
    if stars:
        length = min(.35 * (end - start), sum(min(usable_frames(s) / fps * .95, 5.2 * .38 ** .8 * speed) for s in stars))
        heat = lambda t: np.mean([energy_at(song, lyrics, x, x + 1) for x in np.arange(t, t + length, 1.)])
        begin = peak[1] if peak else max((t for t in every if start < t < end - length - 1), key=heat, default=None)
        stop = [t for t in every if begin is not None and begin + .4 < t <= min(end - 1, begin + length + .05)]
        if not stop:
            return None
        show = begin, stop[-1]
    fixed = sorted({*(peak or ()), *(show or ())})
    hard = [t for t in must_cut(song, lyrics, start, end, 1.3 * speed)
            if t in fixed or t in (start, end) or not fixed or min(abs(t - x) for x in fixed) >= 1.3 * speed]
    hard = sorted(set(hard) | set(fixed))
    points = sorted(set(hard) | {b for b in song["beats"] if start < b < end and min(abs(b - h) for h in hard) >= min(.3, .6 * speed)})
    frame = lambda t: round((t - start) * fps)

    def solve(lo, hi, pool, where, must):
        """ช่วงย้อนความหลังและฉากที่เน้น: คลิปสั้น ๆ"""
        got = story_path(p, pk, lyrics, [t for t in points if lo <= t <= hi], must, pool, where, start, cap, focus)
        return got and [{"at": x, "frames": y - x, "shot": s["id"], "src": s["a"] + MARGIN + int((usable_frames(s) - (y - x)) * .3)} for x, y, s in got]

    chosen = []
    if show:
        # ฉากที่เน้นไม่กี่ฉาก ไม่บังคับตัดทุกประโยค ไม่งั้นฉากไม่พอ
        chosen = solve(*show, stars, lambda t: .5, show)
        if not chosen or len(chosen) < min(len(stars), (show[1] - show[0]) / (2.6 * speed)):
            return None
    # ย้ายเหตุการณ์ตรงต้นประโยคร้องดีที่สุด รองมาต้นห้องเพลง ต้นท่อนฮุกยิ่งดี
    downs = [b for i, b in enumerate(song["beats"]) if (i - song["downbeat"]) % 4 == 0]
    soft = {**{b: .5 for b in downs}, **{t: 0. for t in hard}}
    for prev, l in zip([None] + lyrics, lyrics):
        t = _near(hard, l["t"])
        if l["hook"] and not (prev and prev["hook"]) and abs(t - l["t"]) <= .2:
            soft[t] = -1.
    spots = sorted(set(hard) | {b for b in downs if start < b < end and min(abs(b - h) for h in hard) >= 1})
    for a, z in zip(spots, spots[1:]):       # ช่วงที่ไม่มีบีตเลย
        spots = spots + [a + (z - a) * k / int((z - a) / 3) for k in range(1, int((z - a) / 3))]
    spots = sorted(set(spots))
    free = [s for s in shots if s["id"] not in focus]
    total = sum(s["z"] - s["a"] for s in free)
    wobble = pk.rng.uniform(-.04, .04)

    def runs(lo, hi, pool, x, y):
        """เส้นหลัก: เพลงช่วง lo-hi เล่าเรื่องจากสัดส่วน x ถึง y ของฉากใน pool"""
        return story_runs(p, pk, lyrics, [t for t in spots if lo <= t <= hi], soft, pool, lambda t: x + (y - x) * (t - lo) / (hi - lo), start)

    if not fixed:
        clips = runs(start, end, free, max(0, wobble), min(1, 1 + wobble))
    else:
        a, z = fixed[0], fixed[-1]             # เส้นหลักหยุดที่ a แล้วเดินต่อที่ z
        turn = min(.97, max(.03, (a - start) / (end - start - (z - a)) + wobble / 2))
        k = int(np.searchsorted(np.cumsum([s["z"] - s["a"] for s in free]), turn * total))
        one, two = runs(start, a, free[:k], 0, 1), runs(z, end, free[k:], 0, 1)
        back = []
        if one and two and peak:
            seen = [(c["src"], c["src"] + c["frames"]) for c in one]
            told = [s for s in free[:k] if s["id"] not in pk.oped and usable_frames(s) >= 6 and s["z"] < one[-1]["src"] - 20 * fps
                    and not any(x < s["z"] and s["a"] < y for x, y in seen)]
            back = solve(*peak, told, lambda t: turn * .9 * (t - peak[0]) / (peak[1] - peak[0]), hard)
        clips = one + back + chosen + two if one and two and back is not None else None
    if not clips and peak:                      # ยังไม่มีเรื่องให้ย้อน: เดินหน้าอย่างเดียว
        return make_story({**p, "options": {**p["options"], "order": "story"}}, pk, lyrics, start, end, cap)
    if not clips:
        return None
    top = frame(peak[1]) if peak else None
    for prev, c in zip(clips, clips[1:]):
        # ย้ายเหตุการณ์ให้ภาพจางเข้าหากัน ยกเว้นวินาทีที่เข้าท่อนพีค ตัดตรงให้กระแทก
        if prev["src"] + prev["frames"] != c["src"] and c["at"] != top:
            t = start + c["at"] / fps
            c["fade"] = round((.25 if energy_at(song, lyrics, t, t + 2) > .7 else .5) * fps)
    return clips


def fades(p, clips):
    """[(จำนวนเฟรมที่ภาพจางเข้า, หางที่ยังเล่นต่อได้ในฉากของคลิปก่อนหน้า)] หางหมดก่อนก็ค้างเฟรมสุดท้ายไว้ (หน้าเว็บคิดแบบเดียวกัน)"""
    out = []
    for prev, c in zip([None] + clips, clips):
        n = min(c.get("fade", 0), c["frames"]) if prev else 0
        tail = 0
        if n:
            e = prev["src"] + prev["frames"]
            home = next((s for s in p["shots"] if s["a"] < e <= s["z"]), None)
            tail = min(n, max(0, home["z"] - MARGIN - e)) if home else 0
        out.append((n, tail))
    return out


def make_edit(p, seed=None):
    """สร้างไทม์ไลน์ทั้งเพลง: [{'at': เฟรมเริ่ม, 'frames', 'shot', 'src'}] นับเฟรมจากต้น AMV"""
    pk = Picker(p, seed=seed)
    if not pk.shots:
        return []
    start, end = song_range(p)
    lyrics = shifted_lyrics(p)
    fps = float(pk.fps)
    cap = max(1.5, float(np.percentile([usable_frames(s) for s in pk.shots], 75)) / fps)
    if p["options"]["order"] != "mix":
        got = make_story(p, pk, lyrics, start, end, cap)
        if got:
            return got
    # คละฉาก หรือมีฉากน้อยเกินกว่าจะเดินหน้าอย่างเดียวได้: เลือกทีละช่อง
    cuts = plan_cuts(p["song"], lyrics, start, end, p["options"]["pace"], cap)
    grid = sorted({round((t - start) * fps) for t in cuts})
    beat_frames = [round((b - start) * fps) for b in p["song"]["beats"]]
    pk.oped_max = max(1, round(.12 * len(grid)))   # มีฉาก OP/ED ได้นิดหน่อย
    slots, fixed = place_focus(p, pk, [(a, z) for a, z in zip(grid, grid[1:])], beat_frames, lyrics, start)
    placed = dict(fixed)                    # เฟรมเริ่ม -> คลิป
    todo = [x for x in slots if x[0] not in fixed]
    while todo:
        # ช่องยาวเลือกก่อน เพราะฉากยาวมีน้อย ไม่งั้นช่องสั้นแย่งไปแล้วต้องวนฉากเดิม
        a, z = todo.pop(max(range(len(todo)), key=lambda k: (todo[k][1] - todo[k][0], -todo[k][0])))
        n = z - a
        when = start + a / fps, start + z / fps
        around = sorted(placed)
        k = bisect_left(around, a)
        near = [placed[x]["shot"] for x in around[max(0, k - 2):k + 2] if abs(x - a) < 12 * fps]
        args = n, energy_at(p["song"], lyrics, *when), (a + z) / 2 / grid[-1], near
        got = pk.pick(*args, when=when, fresh=True)
        if got is None and n > 1.6 * fps:
            # ไม่เหลือฉากใหม่ที่ยาวพอ: แบ่งช่องที่บีตใกล้กึ่งกลางที่สุด ดีกว่าวนฉากเดิม
            mid = _near([b for b in beat_frames if a + n * .25 <= b <= z - n * .25], (a + z) / 2) or (a + z) // 2
            todo += [(a, mid), (mid, z)]
            continue
        if got is None:
            got = pk.pick(*args, when=when)
        if got is None:
            s = max(pk.shots, key=usable_frames)
            got = {"shot": s["id"], "src": s["a"] + MARGIN}
        placed[a] = {"at": a, "frames": n, **got}
        pk.use(placed[a])
    return [placed[a] for a in sorted(placed)]


def suggest(p, clips, i, avoid=(), count=8):
    """ฉากที่เข้ากับช่องที่ i เรียงจากเหมาะสุด ไม่เอาฉากเดิมและฉากใน avoid"""
    c = clips[i]
    pk = Picker(p, clips[:i] + clips[i + 1:])
    fps, (start, _) = float(pk.fps), song_range(p)
    a, z = start + c["at"] / fps, start + (c["at"] + c["frames"]) / fps
    near = [x["shot"] for x in clips[max(0, i - 2):i] + clips[i + 1:i + 3]]
    total = clips[-1]["at"] + clips[-1]["frames"]
    args = (c["frames"], energy_at(p["song"], shifted_lyrics(p), a, z), (c["at"] + c["frames"] / 2) / total, near)
    between = None
    if p["options"]["order"] != "mix" and len(clips) > 1:
        lo = clips[i - 1]["src"] if i else 0
        between = lo, clips[i + 1]["src"] if i + 1 < len(clips) else max(lo, max(s["z"] for s in p["shots"]))
    # ฉากใหม่ก่อน ถ้าดูครบแล้ววนรอบใหม่ ไม่เหลือจริง ๆ ค่อยเสนอฉากที่ใช้แล้ว
    return (pk.rank(*args, avoid=set(avoid) | {c["shot"]}, when=(a, z), between=between, count=count, fresh=True)
            or pk.rank(*args, avoid={c["shot"]}, when=(a, z), between=between, count=count, fresh=True)
            or pk.rank(*args, avoid={c["shot"]}, when=(a, z), between=between, count=count))


def swap(p, clips, i, avoid):
    """เปลี่ยนคลิปที่ i เป็นฉากที่เหมาะที่สุด"""
    got = suggest(p, clips, i, avoid, 1)
    return {**clips[i], "shot": got[0]["shot"], "src": got[0]["src"]} if got else None

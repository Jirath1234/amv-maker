"""สมองของการตัดต่อ: วางจุดตัดบนเพลง แล้วเลือกฉากมาใส่ทีละช่อง"""
import random
from bisect import bisect_left
from fractions import Fraction

import numpy as np

PACE = {"slow": 1.6, "normal": 1.0, "fast": .5}
ALIKE = 6    # ภาพต่างกันไม่ถึงเท่านี้ (จาก 255) ถือว่าเป็นมุมเดิมที่ตัดกลับมา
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


def passages(song, lyrics, hard, start, end, fixed, speed):
    """แบ่งเพลงเป็นท่อนใหญ่ ๆ ท่อนละ 10-24 วินาที เปลี่ยนตรงที่เพลงเปลี่ยน แต่ละท่อนจะอยู่กับเหตุการณ์เดียว"""
    downs = [b for i, b in enumerate(song["beats"]) if (i - song["downbeat"]) % 4 == 0 and start < b < end]
    shortest = 1.3 * speed
    points = sorted(set(hard) | set(fixed) | {b for b in downs if min(abs(b - h) for h in [*hard, *fixed]) >= shortest})
    def news(t):
        level = lambda a, z: float(np.mean(song["energy"][int(max(0, a) * 2):max(int(max(0, a) * 2) + 1, int(z * 2))] or [0]))
        sung = lambda x: next((1 + l["hook"] for l in lyrics if l["t"] - .3 <= x < l["end"]), 0)
        return 2 * abs(level(t, t + 6) - level(t - 6, t)) + .5 * (sung(t + .5) != sung(t - .5)) + .2 * (t in hard)
    score = {t: news(t) for t in points}
    best = {points[0]: (0, None)}
    for k, t in enumerate(points[1:], 1):
        options = []
        for u in points[:k]:
            if u not in best or any(u < f < t for f in fixed):
                continue
            off = max(0, 10 - (t - u), (t - u) - 24) / 5
            options.append((best[u][0] + score[t] - .4 - off, u))
        best[t] = max(options)
    out, t = [], points[-1]
    while t is not None:
        out.append(t)
        t = best[t][1]
    return out[::-1]


def story_path(p, pk, lyrics, points, hard, bounds, shots, where, start, cap, focus=(), memory=False):
    """หาทางที่ดีที่สุดของทั้งช่วงพร้อมกัน (dynamic programming): จะตัดตรงไหน และใช้ฉากไหน โดยเวลาในต้นฉบับเดินหน้าเสมอ

    points = จุดที่ตัดได้ (วินาทีในเพลง), hard = จุดที่ต้องตัด, bounds = จุดเปลี่ยนเหตุการณ์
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
    flow = turn if memory else turn + np.minimum(5, np.maximum(0, gap - 1) / 9)   # ในเหตุการณ์เดียวกัน ข้ามได้นิดเดียว
    frame = lambda t: round((t - start) * fps)
    best, back, cut = {points[0]: np.zeros(n)}, {}, set(hard) | set(bounds)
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
                        m = best[u][:, None] + (turn if u in bounds else flow)
                        reach[u] = m.min(0), m.argmin(0)
                want = wanted_length(song, lyrics, u, q, speed, cap) * (.8 if memory else 1)
                energy = energy_at(song, lyrics, u, q)
                cost = base + np.abs(rank - energy) * (.5 if smart else 1) + (2 if smart else 3) * np.abs(pos - where((u + q) / 2))
                if smart:
                    g = max(range(len(fits)), key=lambda i: min(q, pk.segs[i]["end"]) - max(u, pk.segs[i]["t"]))
                    cost = cost - 1.8 * fits[g]
                # คิดตามเวลาที่อยู่บนจอ ไม่งั้นคลิปน้อยแต่ยาวจะได้เปรียบ
                cost = cost * (long / want) + 3 * np.log(long / want) ** 2 + 3 * (long < 1.3 * speed - .02) + (0 if q in cut else beat.get(q, .5))
                if q in bounds:
                    cost = cost + 1. * (usable < need + .5 * fps)       # เผื่อหางไว้ให้ภาพจางเข้าหากัน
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
    """เดินหน้าตามต้นฉบับ ท่อนละเหตุการณ์ แบบ loose จะย้อนความหลังสั้น ๆ หนึ่งครั้งก่อนเข้าท่อนพีค"""
    song, fps, speed = p["song"], float(pk.fps), PACE[p["options"]["pace"]]
    focus = {s["id"] for s in focus_shots(pk.shots, p["options"].get("focus") or [], fps)}
    # ฉาก OP/ED มีได้นิดหน่อย
    few = sorted((s for s in pk.shots if s["id"] in pk.oped and s["id"] not in focus), key=lambda s: -s["rank"] - pk.rng.random())
    drop = {s["id"] for s in few[max(1, round(.12 * (end - start) / (3.3 * speed))):]}
    shots = [s for s in pk.shots if s["id"] not in drop and usable_frames(s) >= 6]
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
    bounds = passages(song, lyrics, hard, start, end, fixed, speed)
    hard = sorted(set(hard) | set(bounds))
    points = sorted(set(hard) | {b for b in song["beats"] if start < b < end and min(abs(b - h) for h in hard) >= min(.3, .6 * speed)})
    for a, z in zip(points, points[1:]):       # ช่วงที่ไม่มีบีตเลย (อินโทรลอย ๆ): ให้ตัดตามเสียงที่เด่น หรือทุกราว 2 วินาที
        for k in range(1, int((z - a) / 2)):
            t = a + (z - a) * k / int((z - a) / 2)
            o = _near(song["onsets"], t)
            points = points + [o if o is not None and abs(o - t) < .6 else t]
    points = sorted(set(points))
    part = lambda lo, hi: [t for t in points if lo <= t <= hi]

    def solve(lo, hi, pool, where, **kw):
        return story_path(p, pk, lyrics, part(lo, hi), kw.pop("hard", hard), bounds, pool, where, start=start, cap=cap, focus=focus, **kw)

    chosen = []
    if show:
        # ฉากที่เน้นไม่กี่ฉาก ไม่บังคับตัดทุกประโยค ไม่งั้นฉากไม่พอ
        chosen = solve(*show, stars, lambda t: .5, hard=show, memory=True)
        if not chosen or len(chosen) < min(len(stars), (show[1] - show[0]) / (2.6 * speed)):
            return None
    wobble = pk.rng.uniform(-.04, .04)
    if not fixed:
        path = solve(start, end, shots, lambda t: (t - start) / (end - start) + wobble)
    else:
        a, z = fixed[0], fixed[-1]             # เส้นหลักหยุดที่ a แล้วเดินต่อที่ z
        turn = min(.97, max(.03, (a - start) / (end - start - (z - a)) + wobble / 2))
        split = min((s for s in shots), key=lambda s: abs(pk.pos[s["id"]] - turn), default={"a": 0})["a"]
        first = [s for s in shots if s["a"] < split]
        one = solve(start, a, first, lambda t: turn * (t - start) / (a - start))
        two = solve(z, end, [s for s in shots if s["a"] >= split], lambda t: turn + (1 - turn) * (t - z) / (end - z))
        if not one or not two:
            path = None
        else:
            back = []
            if peak:
                taken = {s["id"] for _, _, s in one}
                told = [s for s in first if s["id"] not in taken and s["id"] not in pk.oped and s["z"] < one[-1][2]["a"] - 20 * fps]
                back = solve(*peak, told, lambda t: turn * .9 * (t - peak[0]) / (peak[1] - peak[0]), memory=True)
            path = one + back + chosen + two if back is not None else None
    if not path and peak:                      # ยังไม่มีเรื่องให้ย้อน: เดินหน้าอย่างเดียว
        return make_story({**p, "options": {**p["options"], "order": "story"}}, pk, lyrics, start, end, cap)
    if not path:
        return None
    clips, edge = [], {round((t - start) * fps) for t in bounds}
    top = round((peak[1] - start) * fps) if peak else None
    memory = range(round((peak[0] - start) * fps), top) if peak else ()
    near = lambda s, t: 0 <= t["a"] - s["z"] <= .5 * fps
    for k, (a, z, s) in enumerate(path):
        prev, nxt = path[k - 1][2] if k else None, path[k + 1][2] if k + 1 < len(path) else None
        n, energy = z - a, energy_at(song, lyrics, start + a / fps, start + z / fps)
        def soft(x, y, at):
            """เปลี่ยนเหตุการณ์ไกล ๆ ให้ภาพจางเข้าหากัน ยกเว้นวินาทีที่เข้าท่อนพีค ตัดตรงให้กระแทก"""
            far = y["a"] < x["a"] or y["a"] - x["z"] > (8 if at in edge else 20) * fps
            return round((.25 if energy_at(song, lyrics, start + at / fps, start + at / fps + 2) > .7 and at not in memory else .5) * fps) if far and at != top else 0
        lo, hi = s["a"] + MARGIN, s["z"] - MARGIN - n
        if nxt and near(s, nxt):
            src = hi                     # ฉากถัดไปต่อกันในต้นฉบับ: เล่นไปจนจบฉาก ภาพจะไหลต่อกันพอดี
        elif prev and near(prev, s):
            src = lo
        else:
            src = lo + int((hi - lo) * .35 * energy)
        if nxt and soft(s, nxt, z):
            src = max(lo, min(src, hi - soft(s, nxt, z)))
        fade = soft(prev, s, a) if prev else 0
        clips.append({"at": a, "frames": n, "shot": s["id"], "src": int(src), **({"fade": fade} if fade else {})})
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

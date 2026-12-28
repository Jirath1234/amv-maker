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


def plan_cuts(song, lyrics, start, end, pace, cap):
    """คืนเวลาจุดตัด: ต้นประโยคร้องมาก่อน ที่เหลือเติมที่ต้นห้องหรือกลางห้องเพลง

    cap = ความยาวฉากที่หาได้จริงในอนิเมะ (วินาที) วางช่องยาวกว่านี้ไปก็ต้องโดนผ่าอยู่ดี"""
    speed = PACE[pace]
    # บีต 1 ของห้องสำคัญสุด รองมาคือบีต 3 บีตอื่นใช้เฉพาะโหมดเร็ว
    rank = {b: {0: 0, 2: 1}.get((i - song["downbeat"]) % 4, 2) for i, b in enumerate(song["beats"])}
    beats = [b for b in song["beats"] if start < b < end and (rank[b] < 2 or pace == "fast")]
    shortest = 1.3 * speed
    hard = [start, end]
    # ต้นประโยคก่อน แล้วค่อยท้ายท่อนที่ตามด้วยดนตรียาว ๆ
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
    points = sorted(hard)
    cuts = [start]
    for a, z in zip(points, points[1:]):
        t = a
        while True:
            want = 5.2 * .38 ** energy_at(song, lyrics, t, min(z, t + 4)) * speed   # ท่อนเบา ~5 วิ ท่อนแรง ~2 วิ
            want = min(want, cap)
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

    def rank(self, need, energy, where, near=(), avoid=(), when=None, count=1, fresh=False):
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


def make_edit(p, seed=None):
    """สร้างไทม์ไลน์ทั้งเพลง: [{'at': เฟรมเริ่ม, 'frames', 'shot', 'src'}] นับเฟรมจากต้น AMV"""
    pk = Picker(p, seed=seed)
    if not pk.shots:
        return []
    start, end = song_range(p)
    lyrics = shifted_lyrics(p)
    fps = float(pk.fps)
    cap = max(1.5, float(np.percentile([usable_frames(s) for s in pk.shots], 75)) / fps)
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
    # ฉากใหม่ก่อน ถ้าดูครบแล้ววนรอบใหม่ ไม่เหลือจริง ๆ ค่อยเสนอฉากที่ใช้แล้ว
    return (pk.rank(*args, avoid=set(avoid) | {c["shot"]}, when=(a, z), count=count, fresh=True)
            or pk.rank(*args, avoid={c["shot"]}, when=(a, z), count=count, fresh=True)
            or pk.rank(*args, avoid={c["shot"]}, when=(a, z), count=count))


def swap(p, clips, i, avoid):
    """เปลี่ยนคลิปที่ i เป็นฉากที่เหมาะที่สุด"""
    got = suggest(p, clips, i, avoid, 1)
    return {**clips[i], "shot": got[0]["shot"], "src": got[0]["src"]} if got else None

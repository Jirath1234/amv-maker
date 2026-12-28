"""แปลงคำสั่งภาษาไทยเป็นการตั้งค่า ทำงานในเครื่องทั้งหมด ไม่ใช้ AI ภายนอก
อยากเพิ่มคำสั่งใหม่: เพิ่ม if อีกก้อนใน run()"""
import re

from edit import focus_shots

T = r"(?:\d+:)?\d+:\d{1,2}(?:\.\d+)?"
BOTTOM = {"x": .02, "y": .78, "w": .96, "h": .21}
TOP = {"x": .02, "y": .01, "w": .96, "h": .19}
HELP = ("ยังไม่เข้าใจคำสั่งนี้ ลองพิมพ์แบบนี้: เบลอซับบนและล่าง, เน้นฉาก 5:20-5:35, เน้นฉากนี้, เน้นฉากแอ็กชัน, "
        "ไม่เอา 1:00-2:30, ตัดเร็วขึ้น, เรียงตามเรื่อง, เริ่มเพลงที่ 0:30")


def sec(s):
    v = 0
    for x in s.split(":"):
        v = v * 60 + float(x)
    return v


def show(t):
    return f"{int(t // 60)}:{int(t % 60):02d}"


def times(text):
    """อ่านทั้งช่วง 5:20-5:35 และเวลาเดี่ยว 5:20 หรือ นาทีที่ 5"""
    text = re.sub(r"นาที(?:ที่)?\s*(\d+)(?![\d:])", r"\1:00", text)
    out = []
    for m in re.finditer(rf"({T})(?:\s*(?:-|–|ถึง|to)\s*({T}))?", text):
        a = sec(m[1])
        out.append([a, sec(m[2])] if m[2] else [a, a + .1])
    if any(z <= a for a, z in out):
        raise ValueError
    return out


def run(text, o, p, clip):
    """คืน (options ใหม่, ข้อความตอบ, ต้องจัดฉากใหม่ไหม, ปุ่มที่ต้องกดแทนผู้ใช้)"""
    s = re.sub(r"\s+", " ", text.strip().lower())
    o = {**o}
    off = bool(re.search(r"เลิก|ยกเลิก|ไม่ต้อง|อย่า|เอา.*ออก|ปิด", s))
    try:
        ts = times(s)
    except ValueError:
        return o, "เวลาจบต้องมากกว่าเวลาเริ่ม ลองพิมพ์แบบ 5:20-5:35", False, None
    fps_a, _, fps_b = p["video"]["fps"].partition("/")
    fps = float(fps_a) / float(fps_b or 1)
    byid = {x["id"]: x for x in p["shots"]}

    if "เสียง" in s and re.search(r"แนะนำ|เสนอ|หาฉาก|ไคล|สำคัญ", s):
        return o, "เปิดหน้าให้ AI หาบทพูดที่ควรเปิดเสียงแล้ว", False, "hearopen"
    if "เสียง" in s and re.search(r"เปิด|ปิด|เอา|ใส่|ขอ", s):
        if re.search(r"ปิด|ไม่เอา|เอา.*ออก", s.replace("เปิด", "")):
            return o, "ปิดเสียงฉากของคลิปที่เลือกแล้ว", False, "soundoff"
        return o, "เปิดเสียงฉากของคลิปที่เลือกแล้ว ถ้าบทพูดยังไม่จบ กด ให้ฉากนี้เล่นต่อในคลิปถัดไป", False, "sound"

    if re.search(r"เบลอ|blur|ซับ", s):
        if "เบลอ" in s and re.search(r"(คลิป|ฉาก)นี้", s):
            if off or "ไม่เบลอ" in s:
                return o, "คลิปนี้จะไม่เบลอ", False, "bluroff"
            return o, "วางกรอบเบลอในคลิปนี้แล้ว ลากให้ตรงจุดได้เลย คลิปอื่นไม่มีผล", False, "addbox"
        if re.search(r"ตลอด|ทุกคลิป|ทั้งเพลง", s):
            o["blur_auto"] = False
        elif re.search(r"อัตโนมัติ|ออโต้|auto|เฉพาะ|มีซับ", s):
            o["blur_auto"] = True
        up, low = "บน" in s, "ล่าง" in s
        boxes = list(o["blur"] or [])
        is_top = lambda b: b["y"] + b["h"] / 2 < .5
        if off and "เบลอ" in s:
            o["blur"] = [b for b in boxes if up != low and is_top(b) != up]
            return o, "เลิกเบลอ" + ("ด้านบน" if up and not low else "ด้านล่าง" if low and not up else "") + "แล้ว", False, None
        for want, box in ((up, TOP), (low or not up, BOTTOM)):
            if want and not any(is_top(b) == (box is TOP) for b in boxes):
                boxes.append({"id": max([b["id"] for b in boxes], default=0) + 1, **box})
        o["blur"] = boxes
        return o, ("จะเบลอเฉพาะตอนที่เจอซับ" if o["blur_auto"] else "เบลอตลอดทุกคลิป") + " ถ้าคลิปไหนพลาด กด + เบลอจุดในคลิปนี้ เพื่อวางเองได้", False, None

    if re.search(r"เน้น|ไฮไลต์|ไฮไลท์|โฟกัส", s):
        if off:
            o["focus"] = []
            return o, "เลิกเน้นทุกฉากแล้ว", True, None
        if re.search(r"ต่อสู้|แอ[็]?คชั่?น|แอ[็]?กชั่?น|เคลื่อนไหว|มันส์?|action|บู๊", s):
            skips = o["skips"]
            pool = [x for x in p["shots"] if x["z"] - x["a"] > .8 * fps and x["id"] not in p["banned"]
                    and not any(a * fps < x["z"] and x["a"] < z * fps for a, z in skips)]
            top = sorted(pool, key=lambda x: -x["rank"])[:10]
            new, what = [[x["a"] / fps, x["z"] / fps] for x in top], f"{len(top)} ฉากที่ภาพเคลื่อนไหวเยอะที่สุด (ดูจากการเคลื่อนไหว ไม่ได้เข้าใจเนื้อเรื่อง)"
        elif ts:
            new = ts
            hit = focus_shots(p["shots"], new, fps)
            if not hit:
                return o, "ไม่พบฉากที่ใช้ได้ในเวลานั้น ลองเช็กเวลาในอนิเมะอีกครั้ง", False, None
            what = f"{len(hit)} ฉาก ({', '.join(show(a) for a, _ in ts)})"
        elif re.search(r"นี้|คลิป", s):
            m = re.search(r"คลิป(?:ที่)?\s*(\d+)", s)
            i = int(m[1]) - 1 if m else clip
            if not 0 <= i < len(p["clips"]):
                return o, "ไม่พบคลิปนั้น เลือกคลิปในไทม์ไลน์ก่อน", False, None
            x = byid[p["clips"][i]["shot"]]
            new, what = [[x["a"] / fps, x["z"] / fps]], f"ฉากของคลิป {i + 1}"
        else:
            return o, "โปรแกรมยังดูเนื้อหาในฉากไม่ออก ช่วยบอกเป็นเวลา เช่น เน้นฉาก 5:20-5:35 หรือกดดาวในคลังฉาก", False, None
        o["focus"] = (o["focus"] + [r for r in new if r not in o["focus"]])[-60:]
        return o, f"เน้น {what} โดยวางไว้ในท่อนฮุกหรือท่อนที่เพลงแรงที่สุด", True, None

    if ts and re.search(r"เริ่มเพลง|เพลงเริ่ม|จบเพลง|เพลงจบ|เริ่มที่|จบที่|ใช้เพลง", s):
        ranged = [t for t in ts if t[1] - t[0] > .2]
        if ranged:
            o["start"], o["end"] = ranged[0]
        elif "จบ" in s and "เริ่ม" in s and len(ts) > 1:
            o["start"], o["end"] = ts[0][0], ts[1][0]
        elif "จบ" in s:
            o["end"] = ts[0][0]
        else:
            o["start"] = ts[0][0]
        if o["start"] > p["song"]["duration"] - 1 or (o["end"] and o["end"] - o["start"] < 1):
            return o, "ช่วงเพลงไม่ถูกต้อง เพลงยาว " + show(p["song"]["duration"]), None, None
        return o, f"ใช้เพลงช่วง {show(o['start'])} ถึง {show(o['end'] or p['song']['duration'])}", True, None

    if re.search(r"เนื้อ", s) and (m := re.search(r"([+-]?\d+(?:\.\d+)?)", s)):
        v = float(m[1])
        if re.search(r"เร็วขึ้น|ขึ้นก่อน", s):
            v = -abs(v)
        if abs(v) > 60:
            return o, "เลื่อนเนื้อเพลงได้ไม่เกิน 60 วินาที", None, None
        o["lyric_offset"] = v
        return o, f"เลื่อนเนื้อเพลง {v:+g} วินาที", True, None

    if re.search(r"ไม่เอา|ไม่ใช้|ข้าม|ตัดออก|ตัดช่วง|ตัดฉาก|ลบ", s):
        ranges = [t for t in ts if t[1] - t[0] > .2]
        if ranges:
            o["skips"] = (o["skips"] + ranges)[-20:]
            return o, "จะไม่ใช้ช่วง " + ", ".join(f"{show(a)}-{show(z)}" for a, z in ranges), True, None
        if "นี้" in s:
            return o, "เอาฉากนี้ออกแล้ว", False, "ban"
        return o, "บอกช่วงเวลาด้วย เช่น ไม่เอา 1:00-2:30", False, None

    if re.search(r"เรนเดอร์|ส่งออก|export|render", s):
        return o, "กำลังสั่งเรนเดอร์", False, "render"
    if re.search(r"ย้อนกลับ|undo", s):
        return o, "ย้อนกลับแล้ว", False, "undo"
    if re.search(r"(เปลี่ยน|สุ่ม|สลับ).*(นี้)", s):
        return o, "เลือกฉากที่ชอบจากแถวด้านล่างได้เลย", False, "swap"

    done = []
    if "เร็ว" in s:
        o["pace"] = {"slow": "normal"}.get(o["pace"], "fast") if "ขึ้น" in s else "fast"
        done.append("ตัดเร็วขึ้น")
    elif "ช้า" in s:
        o["pace"] = {"fast": "normal"}.get(o["pace"], "slow") if "ลง" in s else "slow"
        done.append("ตัดช้าลง")
    elif "ความเร็วปกติ" in s or "ตัดปกติ" in s:
        o["pace"] = "normal"
        done.append("ตัดความเร็วปกติ")
    if "ตามเรื่อง" in s or "ตามลำดับ" in s:
        o["order"] = "story"
        done.append("เรียงฉากตามเรื่อง")
    elif re.search(r"ย้อน(ความหลัง|ก่อน|อดีต)", s):
        o["order"] = "loose"
        done.append("เรียงตามเรื่อง แล้วย้อนความหลังก่อนท่อนพีค")
    elif "คละ" in s or "มั่ว" in s:
        o["order"] = "mix"
        done.append("คละฉาก")
    if done:
        return o, " และ".join(done) + "ให้แล้ว", True, None
    if re.search(r"จัด(ฉาก)?ใหม่|สุ่มใหม่|เรียงใหม่|จัดฉาก", s):
        return o, "จัดฉากใหม่ให้แล้ว", True, None
    return o, HELP, None, None

"""ทุกอย่างที่ต้องเรียก FFmpeg: อ่านข้อมูลไฟล์, แปลงเพลง, สแกนฉาก, เรนเดอร์"""
import os
import re
import subprocess
import tempfile
import wave
import zlib
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import imageio_ffmpeg
import numpy as np

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
SCAN_W, SCAN_H = 64, 36
# Windows: ไม่ให้หน้าต่างดำของ FFmpeg เด้งขึ้นมา
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
BASE = [FFMPEG, "-hide_banner", "-nostdin", "-y"]


class MediaError(Exception):
    """ข้อผิดพลาดที่แสดงให้ผู้ใช้อ่านได้เลย"""


def _run(args, what):
    r = subprocess.run(**QUIET, args=BASE + ["-loglevel", "error"] + args, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise MediaError(f"{what}ไม่สำเร็จ: {r.stderr.strip()[-400:]}")


def _snap_fps(v):
    for num, den in ((24000, 1001), (24, 1), (25, 1), (30000, 1001), (30, 1), (50, 1), (60000, 1001), (60, 1)):
        if abs(v - num / den) < 0.012:
            return Fraction(num, den)
    if not 10 <= v <= 60:
        return Fraction(24000, 1001)
    return Fraction(v).limit_denominator(1001)


def probe(path):
    r = subprocess.run(**QUIET, args=[FFMPEG, "-hide_banner", "-nostdin", "-i", str(path)], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    info = {"duration": 0.0, "video": None, "audio": False, "voice": 0}
    tracks = 0
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    if m:
        info["duration"] = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    for line in r.stderr.splitlines():
        if "Stream #" not in line:
            continue
        if "Audio:" in line:
            info["audio"] = True
            if re.search(r"\((jpn|ja)\)", line) and not info.get("jpn"):   # ไฟล์สองภาษา: เอาเสียงญี่ปุ่น
                info["voice"], info["jpn"] = tracks, True
            tracks += 1
        elif "Video:" in line and "attached pic" not in line and info["video"] is None:
            size = re.search(r"[ ,](\d{2,5})x(\d{2,5})", line)
            rate = re.search(r"([\d.]+) fps", line) or re.search(r"([\d.]+) tbr", line)
            if size:
                fps = _snap_fps(float(rate[1]) if rate else 23.976)
                info["video"] = {"w": int(size[1]), "h": int(size[2]), "fps": str(fps),
                                 "bt2020": "bt2020" in line, "bt709": "bt709" in line, "bt601": "smpte170m" in line or "bt470bg" in line}
    return info


def to_wav(src, dst):
    # ใช้ WAV ไฟล์เดียวกันทั้งวิเคราะห์ พรีวิว และเรนเดอร์ จังหวะจะได้ไม่เหลื่อมจาก encoder delay ของ MP3
    _run(["-i", str(src), "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(dst)], "อ่านไฟล์เพลง")


def read_mono(wav, sr=22050):
    r = subprocess.run(**QUIET, args=BASE + ["-loglevel", "error", "-i", str(wav), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       stdin=subprocess.DEVNULL, capture_output=True)
    if r.returncode or len(r.stdout) < sr * 4:
        raise MediaError("อ่านเสียงเพลงไม่ได้ หรือเพลงสั้นเกินไป")
    return np.frombuffer(r.stdout, np.float32)


def _loud(y, sr=22050):
    """ระดับเสียงของท่อนที่ดัง (RMS ทีละ 0.4 วินาที)"""
    n = int(.4 * sr)
    b = y[:len(y) // n * n].reshape(-1, n)
    return float(np.percentile(np.sqrt((b ** 2).mean(1)), 90))


def make_voice(src, song_wav, dst):
    """เสียงจากอนิเมะทั้งตอน เวลาตรงกับภาพ ปรับความดังให้พอกับเพลงไว้แล้ว (พรีวิวและเรนเดอร์ใช้ไฟล์เดียวกัน)"""
    info = probe(src)
    if not info["audio"]:
        raise MediaError("วิดีโอไฟล์นี้ไม่มีเสียง")
    track = ["-map", f"0:a:{info['voice']}", "-vn"]
    r = subprocess.run(**QUIET, args=BASE + ["-loglevel", "error", "-i", str(src), *track, "-ac", "1", "-ar", "22050", "-f", "f32le", "-"],
                       stdin=subprocess.DEVNULL, capture_output=True)
    y = np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], np.float32)
    if len(y) < 22050:
        raise MediaError("อ่านเสียงจากวิดีโอไม่ได้")
    gain = min(8, max(.3, _loud(read_mono(song_wav)) / max(1e-4, _loud(y))))
    _run(["-i", str(src), *track, "-ac", "2", "-af", f"aresample=44100:async=1:first_pts=0,volume={gain:.3f},alimiter=limit=0.9:level=false",
          "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", "-f", "mp4", str(dst)], "เตรียมเสียงจากวิดีโอ")


def speech_mp3(voice, start, length):
    """เสียงช่วงหนึ่งแบบย่อเล็ก (พอฟังรู้เรื่อง) สำหรับส่งให้ AI"""
    r = subprocess.run(**QUIET, args=BASE + ["-loglevel", "error", "-ss", f"{start:.3f}", "-i", str(voice), "-t", f"{length:.3f}", "-ac", "1", "-ar", "16000",
                                             "-c:a", "libmp3lame", "-b:a", "32k", "-f", "mp3", "-"], stdin=subprocess.DEVNULL, capture_output=True)
    if r.returncode or not r.stdout:
        raise MediaError("ย่อเสียงสำหรับส่งให้ AI ไม่สำเร็จ")
    return r.stdout


RAMP, EDGE = .3, .08    # วินาทีที่เพลงค่อย ๆ เบาลง และขอบเสียงฉาก (หน้าเว็บใช้ค่าเดียวกัน)


def mix(song_wav, voice, clips, fps, start, dst, sr=44100):
    """ผสมเพลงกับเสียงฉากของคลิปที่เปิดเสียงไว้ เพลงเบาลงระหว่างนั้น"""
    def pcm(path, a, n):
        r = subprocess.run(**QUIET, args=BASE + ["-loglevel", "error", "-ss", f"{a:.6f}", "-i", str(path), "-t", f"{n / sr + .1:.6f}", "-ac", "2",
                                                 "-ar", str(sr), "-f", "f32le", "-"], stdin=subprocess.DEVNULL, capture_output=True)
        y = np.frombuffer(r.stdout[:len(r.stdout) // 8 * 8], np.float32).reshape(-1, 2)[:n]
        return np.pad(y, ((0, n - len(y)), (0, 0)))
    at = lambda f: round(float(f / fps) * sr)
    n = at(sum(c["frames"] for c in clips))
    duck, voices = np.ones(n, np.float32), np.zeros((n, 2), np.float32)
    k, e = int(RAMP * sr), int(EDGE * sr)
    for i, c in enumerate(clips):
        if not c.get("sound"):
            continue
        a, z = at(c["at"]), min(n, at(c["at"] + c["frames"]))
        low = c["duck"]
        shape = np.full(z - a, low, np.float32)
        duck[a:z] = np.minimum(duck[a:z], shape)
        down, up = np.linspace(1, low, k, dtype=np.float32), np.linspace(low, 1, k, dtype=np.float32)
        lo, hi = max(0, a - k), min(n, z + k)
        duck[lo:a] = np.minimum(duck[lo:a], down[k - (a - lo):])
        duck[z:hi] = np.minimum(duck[z:hi], up[:hi - z])
        y = pcm(voice, float(c["src"] / fps), z - a) * c["sound"]
        m = min(e, (z - a) // 2)
        if not joined(clips, i - 1):
            y[:m] *= np.linspace(0, 1, m, dtype=np.float32)[:, None]
        if not joined(clips, i):
            y[len(y) - m:] *= np.linspace(1, 0, m, dtype=np.float32)[:, None]
        voices[a:z] += y
    out = pcm(song_wav, start, n) * duck[:, None] + voices
    over = np.abs(out) > .9        # กันเสียงแตก
    out[over] = np.sign(out[over]) * (.9 + .1 * np.tanh((np.abs(out[over]) - .9) / .1))
    with wave.open(str(dst), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes((out * 32767).astype("<i2").tobytes())


def joined(clips, i):
    """คลิปที่ i กับถัดไปเป็นเสียงต่อเนื่องกัน ไม่ต้องเฟดตรงรอยต่อ"""
    if not 0 <= i < len(clips) - 1:
        return False
    a, b = clips[i], clips[i + 1]
    return bool(a.get("sound") and b.get("sound") and a["src"] + a["frames"] == b["src"])


def scan_video(src, proxy, fps, duration, progress):
    """ถอดรหัสวิดีโอรอบเดียว ได้ทั้งไฟล์พรีวิวขนาดเล็ก และค่าการเปลี่ยนแปลงของทุกเฟรม"""
    chain = (f"[0:v:0]fps=fps={fps}:start_time=0,split=2[a][b];"
             "[a]scale=-2:360,setsar=1,format=yuv420p[p];"
             f"[b]scale={SCAN_W}:{SCAN_H}:flags=area,format=rgb24[s]")
    cmd = BASE + ["-loglevel", "error", "-i", str(src), "-filter_complex", chain,
                  "-map", "[p]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-g", "12",
                  "-bf", "0", "-movflags", "+faststart", str(proxy),
                  "-map", "[s]", "-f", "rawvideo", "-"]
    fb = SCAN_W * SCAN_H * 3
    total = max(1, duration * float(Fraction(fps)))
    diffs, bright, contrast, tiny = [], [], [], []
    prev, count = None, 0
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(**QUIET, args=cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err)
        try:
            while True:
                buf = p.stdout.read(fb * 240)
                n = len(buf) // fb
                if not n:
                    break
                f = np.frombuffer(buf[:n * fb], np.uint8).reshape(n, SCAN_H, SCAN_W, 3).astype(np.float32)
                seq = np.concatenate([f[:1] if prev is None else prev, f])
                diffs.append(np.abs(np.diff(seq, axis=0)).mean((1, 2, 3)))
                luma = f @ np.array([.299, .587, .114], np.float32)
                bright.append(luma.mean((1, 2)))
                contrast.append(luma.std((1, 2)))
                # ภาพย่อ 8x4 ใช้เทียบว่าสองฉากหน้าตาคล้ายกันแค่ไหน
                tiny.append(f.reshape(n, 4, 9, 8, 8, 3).mean((2, 4)).reshape(n, -1).astype(np.uint8))
                prev = f[-1:]
                count += n
                progress(min(.99, count / total))
            code = p.wait()
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        if code or count < 2:
            err.seek(0)
            raise MediaError("อ่านวิดีโอไม่สำเร็จ: " + err.read().decode("utf-8", "replace")[-400:])
    return tuple(np.concatenate(x) for x in (diffs, bright, contrast, tiny))


BLUR, SOFT = 1 / 60, 1 / 120   # ความเข้มและความฟุ้งของขอบเบลอ เทียบกับความสูงภาพ (หน้าเว็บใช้ค่าเดียวกัน)
SUB_STEP = 6            # ตรวจซับทุกกี่เฟรม
SUB_ROWS, SUB_COLS = 36, 40
SUB_W, SUB_H = 640, 360


def _strokes(f):
    """จุดที่เป็นเส้นตัวหนังสือ: สว่าง และมีขอบมืดประกบทั้งซ้ายและขวาในระยะไม่กี่พิกเซล"""
    f = f.astype(np.int16)
    left, right = np.full_like(f, 255), np.full_like(f, 255)
    for k in range(1, 7):
        left[..., k:] = np.minimum(left[..., k:], f[..., :-k])
        right[..., :-k] = np.minimum(right[..., :-k], f[..., k:])
    dark = np.maximum(left, right)
    return (f > 140) & (dark < 115) & (f - dark > 75)


def scan_subs(proxy, frames, progress, dst):
    """หาจุดตัวหนังสือทั้งเรื่อง เก็บสองแบบ: ตารางหยาบไว้หาว่ามีซับตอนไหน และภาพขาวดำบีบอัดไว้วัดขอบซับจริง

    ย้ายบริเวณที่หาซับทีหลังได้โดยไม่ต้องสแกนใหม่"""
    w, h, n = SUB_W, SUB_H, 48
    p = subprocess.Popen(**QUIET, args=BASE + ["-loglevel", "error", "-i", str(proxy), "-an", "-vf",
                         f"select='not(mod(n,{SUB_STEP}))',scale={w}:{h},format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    grids, packed, sizes, tail = [], [], [0], None

    def keep(still):
        grids.append(still.reshape(len(still), SUB_ROWS, h // SUB_ROWS, SUB_COLS, w // SUB_COLS).sum((2, 4)).astype(np.uint8))
        for f in still:
            packed.append(zlib.compress(np.packbits(f).tobytes(), 1))
            sizes.append(len(packed[-1]))
    try:
        while buf := p.stdout.read(w * h * n):
            m = _strokes(np.frombuffer(buf, np.uint8)[:len(buf) // (w * h) * w * h].reshape(-1, h, w))
            old = 0 if tail is None else len(tail)
            if old:
                m = np.concatenate([tail, m])
            # ซับอยู่นิ่ง ภาพเคลื่อนไหวไม่นิ่ง: นับเฉพาะจุดที่ค้างที่เดิมสองครั้งติดกัน
            same = m[1:] & m[:-1]
            still = np.zeros_like(m)
            still[1:] |= same
            still[:-1] |= same
            keep(still[max(0, old - 1):-1])          # ภาพสุดท้ายรอดูภาพถัดไปก่อน
            tail = m[-2:]
            progress(min(.99, (len(sizes) - 1) * SUB_STEP / max(1, frames)))
        if tail is not None:
            keep((tail[:1] & tail[1:]) if len(tail) == 2 else np.zeros_like(tail))
        code = p.wait()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    if code or not grids:
        raise MediaError("ตรวจหาซับไม่สำเร็จ")
    with open(dst, "wb") as f:
        np.savez(f, grid=np.concatenate(grids), at=np.cumsum(sizes), data=np.frombuffer(b"".join(packed), np.uint8))


def load_subs(path):
    """คืน (ตารางหยาบ, ฟังก์ชันเปิดภาพขาวดำของตัวอย่างที่ i ถึง j)"""
    with np.load(path) as f:
        grid, at, data = f["grid"], f["at"], f["data"]

    def masks(i, j):
        return np.stack([np.unpackbits(np.frombuffer(zlib.decompress(data[at[k]:at[k + 1]].tobytes()), np.uint8)).reshape(SUB_H, SUB_W)
                         for k in range(i, j)])
    return grid, masks


def grab_frames(proxy, wanted, w, h):
    """ดึงหลายเฟรมจากไฟล์พรีวิวในรอบเดียว คืน array ตามลำดับเฟรม"""
    want = sorted(set(wanted))
    out = {}
    for i in range(0, len(want), 60):      # แบ่งชุด กันคำสั่งยาวเกินที่ Windows รับได้
        part = want[i:i + 60]
        pick = "+".join(f"eq(n,{f - part[0]})" for f in part)
        r = subprocess.run(**QUIET, args=BASE + ["-loglevel", "error", "-i", str(proxy), "-an", "-vf",
                           f"trim=start_frame={part[0]}:end_frame={part[-1] + 1},select='{pick}',scale={w}:{h}:force_original_aspect_ratio=decrease,"
                           f"pad={w}:{h}:-1:-1,setsar=1,format=rgb24", "-fps_mode", "passthrough", "-frames:v", str(len(part)), "-f", "rawvideo", "-"],
                           stdin=subprocess.DEVNULL, capture_output=True)
        got = np.frombuffer(r.stdout, np.uint8)
        got = got[:len(got) // (w * h * 3) * w * h * 3].reshape(-1, h, w, 3)
        if not len(got):
            raise MediaError("ดึงภาพจากวิดีโอไม่สำเร็จ")
        out.update({f: got[min(k, len(got) - 1)] for k, f in enumerate(part)})
    return out


def jpeg(img):
    h, w = img.shape[:2]
    r = subprocess.run(**QUIET, args=[FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-i", "-",
                                      "-frames:v", "1", "-q:v", "4", "-f", "mjpeg", "-"], input=img.tobytes(), capture_output=True)
    if r.returncode or not r.stdout:
        raise MediaError("สร้างแผ่นภาพไม่สำเร็จ")
    return r.stdout


def grab_thumb(proxy, t, dst):
    _run(["-ss", f"{max(0, t):.3f}", "-i", str(proxy), "-frames:v", "1", "-vf", "scale=-2:120", "-q:v", "5", str(dst)], "สร้างภาพย่อ")


def output_size(video, height):
    h = min(height, max(360, video["h"]))
    h -= h % 2
    w = round(h * 16 / 9)
    return w + w % 2, h


def render(src, wav, dst, video, clips, song_start, height, progress, cancelled, blur=None, subs=None, fades=None):
    """clips: [{'frames': จำนวนเฟรม, 'src': เฟรมเริ่มในต้นฉบับ}] ส่งภาพดิบเข้าตัวเข้ารหัสตัวเดียว จำนวนเฟรมจึงตรงเป๊ะ

    fades = [(เฟรมที่จางเข้า, หางของคลิปก่อนหน้าที่เล่นต่อได้)] ต่อคลิป"""
    fades = fades or [(0, 0)] * len(clips)
    tails = [f[1] for f in fades[1:]] + [0]
    fps = Fraction(video["fps"])
    w, h = output_size(video, height)
    # ไฟล์ที่ไม่ระบุชุดสี: HD ถือเป็น bt709, SD ถือเป็น bt601 (ไม่งั้นสีจะเพี้ยน)
    matrix = "auto" if video["bt2020"] else "bt709" if video["bt709"] or (video["h"] >= 720 and not video["bt601"]) else "bt601"
    vf = (f"fps=fps={fps}:start_time=0,"
          f"scale='trunc(min({w},{h}*dar)/2)*2':'trunc(min({h},{w}/dar)/2)*2':flags=lanczos:in_color_matrix={matrix}"
          f":out_color_matrix=bt709:out_range=tv,setsar=1,format=yuv420p")
    pad = (f",pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,format=yuv420p")
    def blurred(clip):
        """เบลอซับ (สัดส่วนเทียบกับภาพจริง ไม่รวมขอบดำ)

        subs = ช่วงเฟรมและตำแหน่งตัวหนังสือที่เจอในแต่ละกรอบ (None = เบลอเต็มกรอบตลอดคลิป)"""
        a, z, areas = clip["src"], clip["src"] + clip["frames"], []
        areas += [(b["x"], b["y"], b["w"], b["h"], "") for b in clip.get("boxes") or []]   # วางเองเฉพาะคลิปนี้
        for box in blur or []:
            if box["id"] in (clip.get("noblur") or []):
                continue
            if subs is None or box["id"] in (clip.get("doblur") or []):
                areas.append((*(box[k] for k in "xywh"), ""))
                continue
            for s, e, x, y, bw, bh in subs[box["id"]]:
                if s < z and e > a:
                    t0, t1 = float((max(a, s) - a - .5) / fps), float((min(z, e) - a - .5) / fps)
                    areas.append((x, y, bw, bh, f":enable='between(t,{t0:.4f},{t1:.4f})'"))
        out = ""
        for i, (x, y, bw, bh, when) in enumerate(areas):
            # ขอบค่อย ๆ จางเข้าหาภาพ จะได้ไม่เห็นเป็นแผ่นสี่เหลี่ยม
            soft = f"255*min(1,min(min(X+1,W-X),min(Y+1,H-Y))/{h * SOFT:.1f})"
            out += (f",split[m{i}][n{i}];[n{i}]crop='max(4,trunc(iw*{bw:.4f}/2)*2)':'max(4,trunc(ih*{bh:.4f}/2)*2)'"
                    f":'trunc(iw*{x:.4f}/2)*2':'trunc(ih*{y:.4f}/2)*2',gblur=sigma={h * BLUR:.1f}:steps=3,split[c{i}][d{i}];"
                    f"[d{i}]format=gray,geq=lum='{soft}'[e{i}];[c{i}][e{i}]alphamerge[b{i}];"
                    f"[m{i}][b{i}]overlay='trunc(W*{x:.4f}/2)*2':'trunc(H*{y:.4f}/2)*2'{when}")
        return out

    size = w * h * 3 // 2
    total = sum(c["frames"] for c in clips)
    length = float(total / fps)
    fade = min(1.0, length / 4)

    def decode(clip):
        if cancelled():
            return b""
        ss = max(0.0, float((clip["src"] - Fraction(1, 4)) / fps))
        r = subprocess.run(**QUIET, args=BASE + ["-loglevel", "error", "-ss", f"{ss:.6f}", "-i", str(src), "-map", "0:v:0",
                                   "-an", "-sn", "-vf", vf + blurred(clip) + pad, "-frames:v", str(clip["frames"]), "-f", "rawvideo", "-"],
                           stdin=subprocess.DEVNULL, capture_output=True)
        need, data = clip["frames"] * size, r.stdout
        if len(data) < size:
            raise MediaError(f"อ่านฉากที่วินาที {ss:.1f} ไม่ได้: " + r.stderr.decode("utf-8", "replace")[-300:])
        data = data[:need]
        if len(data) < need:  # ชนท้ายไฟล์: ค้างเฟรมสุดท้ายไว้
            whole = len(data) // size
            data = data[:whole * size] + data[(whole - 1) * size:whole * size] * (clip["frames"] - whole)
        return data

    afilter = (f"atrim=start={song_start:.6f}:duration={length:.6f},asetpts=PTS-STARTPTS,"
               f"afade=t=out:st={length - fade:.3f}:d={fade:.3f},apad=whole_dur={length:.6f}")
    cmd = BASE + ["-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
                  "-i", str(wav), "-map", "0:v", "-map", "1:a",
                  "-vf", "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709,"
                  f"fade=t=out:st={length - fade:.3f}:d={fade:.3f}", "-af", afilter,
                  "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
                  "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                  "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", str(dst)]
    cmd.remove("-nostdin")
    # ถอดรหัสล่วงหน้าแค่ไม่กี่คลิป กันแรมเต็ม
    with tempfile.TemporaryFile() as err, ThreadPoolExecutor(2) as pool:
        p = subprocess.Popen(**QUIET, args=cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err)
        try:
            queue, todo, done, after = [], iter(zip(clips, fades, tails)), 0, b""
            while True:
                while len(queue) < 2 and (item := next(todo, None)) is not None:
                    c, (n, _), tail = item
                    queue.append((c, n, pool.submit(decode, {**c, "frames": c["frames"] + tail})))
                if not queue:
                    break
                c, n, fut = queue.pop(0)
                data = fut.result()
                if cancelled():
                    raise MediaError("ยกเลิกการเรนเดอร์แล้ว")
                whole = c["frames"] * size
                if n and after:
                    new = np.frombuffer(data[:n * size], np.uint8).reshape(n, size)
                    for k in range(n):
                        old = np.frombuffer(after, np.uint8, size, min(k, len(after) // size - 1) * size)
                        w1 = round(256 * (k + 1) / (n + 1))
                        p.stdin.write(((old.astype(np.uint16) * (256 - w1) + new[k].astype(np.uint16) * w1 + 128) >> 8).astype(np.uint8).tobytes())
                    p.stdin.write(memoryview(data)[n * size:whole])
                else:
                    p.stdin.write(memoryview(data)[:whole])
                after = data[whole:] or data[whole - size:whole]   # หางไว้จางกับคลิปถัดไป
                done += c["frames"]
                progress(min(.99, done / total))
            p.stdin.close()
            code = p.wait()
        except (BrokenPipeError, OSError):
            code = p.wait() or 1
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        if code:
            err.seek(0)
            raise MediaError("เรนเดอร์ไม่สำเร็จ: " + err.read().decode("utf-8", "replace")[-400:])

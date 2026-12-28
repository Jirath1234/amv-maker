"""Gemini จำลองสำหรับทดสอบ ตอบตามรูปแบบของ API จริง ไม่ต่อเน็ต"""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log, trouble = [], []   # trouble: รายการปัญหาที่จะตอบก่อนหนึ่งครั้งต่อหนึ่งคำขอ


def reply(body):
    parts = body["contents"][0]["parts"]
    text = parts[0]["text"]
    if len(parts) > 1 and parts[1]["inlineData"]["mimeType"] == "audio/mp3":
        row = {"quote": "さよなら", "thai": "ลาก่อน", "why": "เข้ากับท่อนนี้"}
        return [{**row, "start": "00:20.4", "end": "00:26.2", "k": 3, "score": 9}, {**row, "start": "00:22.0", "end": "00:25.0", "k": 4, "score": 5},   # ซ้อนกับอันแรก
                {**row, "start": "00:50", "end": "00:53.5", "k": 2, "score": 10}, {**row, "start": "xx", "end": "00:05", "k": 0, "score": 9},
                {**row, "start": "99:00", "end": "99:05", "k": 0, "score": 9}]
    if len(parts) > 1:
        ids = [int(x) for x in text.rsplit(": ", 1)[1].split(", ")]
        return [{"id": i, "d": f"ฉากจำลอง {i}", "moods": ["sad" if i % 2 else "happy"], "credit": i == 0, "weird": False} for i in ids]
    a, z = map(int, re.search(r"Return segments (\d+) to (\d+)", text).groups())
    ids = [int(x) for x in re.findall(r"^(\d+)\|", text.split("\nSHOTS\n")[1], re.M)]
    return [{"k": k, "meaning": f"ความหมาย {k}", "moods": ["sad"],
             "picks": [{"id": ids[(30 + k * 5 + j) % len(ids)], "s": 10 - j} for j in range(8)] + [{"id": 99999, "s": 10}]} for k in range(a, z + 1)]


class Handler(BaseHTTPRequestHandler):
    def send(self, code, data):
        raw = json.dumps(data, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:
            pass

    def error(self, code, message, details=()):
        self.send(code, {"error": {"code": code, "message": message, "details": list(details)}})

    def good(self):
        if self.headers["x-goog-api-key"] != "good-key-0123456789abcdef":
            self.error(400, "API key not valid.", [{"reason": "API_KEY_INVALID"}])
            return False
        return True

    def do_GET(self):
        if self.good():
            names = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash-lite-tts", "gemini-9-pro"]
            self.send(200, {"models": [{"name": "models/" + n, "supportedGenerationMethods": ["generateContent"]} for n in names]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self.good():
            return
        model = self.path.split("/")[-1].split(":")[0]
        images = len(body["contents"][0]["parts"]) - 1
        what = trouble.pop(0) if trouble else None
        log.append((model, images, what))
        if what == "slow":
            time.sleep(4)
        if what == "minute":
            self.error(429, "quota", [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}, {"retryDelay": "0.2s"}])
        elif what == "day":
            self.error(429, "quota", [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}, {"retryDelay": "30s"}])
        elif what == "busy":
            self.error(503, "overloaded")
        elif what == "block":
            self.send(200, {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}})
        else:
            self.send(200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "คิด", "thought": True}, {"text": json.dumps(reply(body))}]}}]})

    def log_message(self, *a):
        pass


def start():
    s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}/v1beta"

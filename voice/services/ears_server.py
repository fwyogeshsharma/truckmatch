"""Ears service: IndicConformer (AI4Bharat, Hindi) speech-to-text over HTTP. Runs in the tm-nemo image.

POST /stt   body: raw 16-bit mono PCM at 16 kHz   ->  {"text": "...", "seconds": 0.31}
GET  /health
Env: EARS_DECODER = rnnt (more accurate, default) | ctc (faster); EARS_PORT (8701).
Stdlib HTTP only, so the image needs nothing new.
"""
import json, os, tempfile, time, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

import torch
from nemo.collections.asr.models import EncDecHybridRNNTCTCBPEModel

MODEL = os.environ.get("EARS_MODEL", "/models/indicconformer/weights/indicconformer_stt_hi_hybrid_rnnt_large.nemo")
torch.set_num_threads(int(os.environ.get("EARS_THREADS", "4")))
model = EncDecHybridRNNTCTCBPEModel.restore_from(MODEL, map_location="cpu").eval()
model.cur_decoder = os.environ.get("EARS_DECODER", "rnnt")
lock = Lock()                                   # one transcription at a time per process


def transcribe(pcm: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        path = f.name
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm)
    try:
        with lock, torch.inference_mode():
            res = model.transcribe([path], batch_size=1, language_id="hi", verbose=False)
        t = res[0][0] if isinstance(res, tuple) else res[0]
        return str(getattr(t, "text", t)).strip()
    finally:
        os.unlink(path)


class H(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        self._json(200, {"ok": True, "decoder": model.cur_decoder}) if self.path == "/health" else self._json(404, {})

    def do_POST(self):
        if self.path != "/stt":
            return self._json(404, {})
        pcm = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if len(pcm) < 3200:                                    # under 0.1 s
            return self._json(200, {"text": "", "seconds": 0})
        t = time.perf_counter()
        text = transcribe(pcm)
        self._json(200, {"text": text, "seconds": round(time.perf_counter() - t, 3)})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    transcribe(b"\0\0" * 16000)                                   # warm-up
    port = int(os.environ.get("EARS_PORT", "8701"))
    print(f"ears ready on :{port} (decoder {model.cur_decoder})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()

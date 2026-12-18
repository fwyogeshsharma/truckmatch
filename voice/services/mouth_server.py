"""Mouth service: Hindi text-to-speech over HTTP.

POST /tts   json {"text": "...", "voice": "female", "sample_rate": 16000}  ->  raw 16-bit mono PCM at sample_rate
            (headers X-Seconds = synthesis time, X-Audio-Seconds)
GET  /health
Engines (MOUTH_ENGINE):
  tiny   = indic-tiny-tts-hindi, CPU, laptop stand-in (tm-maya image, /tts mounted)       [default]
  parler = AI4Bharat Indic Parler-TTS (the chosen voice; needs a GPU; server only)        [same API]
Laptop and server run the same agent; only this service changes.
"""
import io, json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

import numpy as np
import torch
from scipy.signal import resample_poly

ENGINE = os.environ.get("MOUTH_ENGINE", "tiny")
torch.set_num_threads(int(os.environ.get("MOUTH_THREADS", "4")))
lock = Lock()

if ENGINE == "tiny":
    sys.path.insert(0, "/tts/indic-tiny-tts-hindi")
    from indic_tiny_tts import TinyTTS
    _tts = TinyTTS.from_pretrained("/tts/indic-tiny-tts-hindi")
    NATIVE_SR = 24000

    def synth(text, voice):
        a = _tts.synthesize(text, voice=voice if voice in ("female", "male") else "female", seed=0)
        return np.asarray(a.numpy() if hasattr(a, "numpy") else a, dtype=np.float32)

elif ENGINE == "parler":
    from parler_tts import ParlerTTSForConditionalGeneration
    from transformers import AutoTokenizer
    REPO = os.environ.get("PARLER_MODEL", "ai4bharat/indic-parler-tts")
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    _m = ParlerTTSForConditionalGeneration.from_pretrained(REPO).to(dev)
    _tok = AutoTokenizer.from_pretrained(REPO)
    _desc_tok = AutoTokenizer.from_pretrained(_m.config.text_encoder._name_or_path)
    NATIVE_SR = _m.config.sampling_rate
    SPEAKER = {"female": "Divya", "male": "Rohit"}

    def synth(text, voice):
        d = (f"{SPEAKER.get(voice, 'Divya')} speaks at a moderate pace with a clear, close-sounding voice "
             "and very clear audio, no background noise.")
        di = _desc_tok(d, return_tensors="pt").to(dev); pi = _tok(text, return_tensors="pt").to(dev)
        out = _m.generate(input_ids=di.input_ids, attention_mask=di.attention_mask,
                          prompt_input_ids=pi.input_ids, prompt_attention_mask=pi.attention_mask)
        return out.cpu().numpy().squeeze().astype(np.float32)
else:
    raise SystemExit(f"unknown MOUTH_ENGINE {ENGINE}")


def to_pcm(a: np.ndarray, sr: int) -> bytes:
    if sr != NATIVE_SR:
        g = np.gcd(sr, NATIVE_SR)
        a = resample_poly(a, sr // g, NATIVE_SR // g)
    a = 0.89 * a / (np.abs(a).max() + 1e-9)                       # about -1 dBFS peak
    return (np.clip(a, -1, 1) * 32767).astype("<i2").tobytes()


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        b = json.dumps({"ok": True, "engine": ENGINE}).encode()
        self.send_response(200 if self.path == "/health" else 404); self.end_headers(); self.wfile.write(b)

    def do_POST(self):
        if self.path != "/tts":
            self.send_response(404); self.end_headers(); return
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        sr = int(req.get("sample_rate", 16000))
        t = time.perf_counter()
        with lock, torch.inference_mode():
            a = synth(req["text"], req.get("voice", "female"))
        pcm = to_pcm(a, sr)
        self.send_response(200); self.send_header("Content-Type", "application/octet-stream")
        self.send_header("X-Seconds", f"{time.perf_counter() - t:.3f}")
        self.send_header("X-Audio-Seconds", f"{len(pcm) / 2 / sr:.2f}")
        self.send_header("Content-Length", str(len(pcm))); self.end_headers(); self.wfile.write(pcm)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    synth("नमस्ते", "female")                                      # warm-up
    port = int(os.environ.get("MOUTH_PORT", "8702"))
    print(f"mouth ready on :{port} (engine {ENGINE})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()

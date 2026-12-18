"""SPARE door: real phone calls through our Asterisk test exchange (Linphone over Wi-Fi). Not used now:
the chosen test path is Plivo + Linphone (voice/agent/plivo_call.py), the same path as live calls.

    python -m voice.agent.phone [--script "नहीं|सत्तर हज़ार लगेगा|ठीक है|हाँ पक्का"]
    then call extension 400 from Linphone (extensions.conf needs: exten => 400,1,AudioSocket(<uuid>,<laptop>:9092))

AudioSocket protocol: 1-byte type, 2-byte big-endian length, payload.
  0x00 hang up · 0x01 call UUID · 0x10 audio (16-bit signed linear, 8 kHz, mono) · 0xff error
"""
import argparse
import asyncio
import struct
import sys

from loguru import logger

from voice.agent.call import run_call
from voice.agent.clients import Ears, Mouth

KIND_HANGUP, KIND_UUID, KIND_AUDIO, KIND_ERROR = 0x00, 0x01, 0x10, 0xFF


class Server:
    def __init__(self, a):
        self.a, self.busy = a, False
        self.ears, self.mouth = Ears(), Mouth()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        if self.busy:                                     # one call at a time (decided 17 Dec 2026)
            writer.write(bytes([KIND_HANGUP, 0, 0])); await writer.drain(); writer.close()
            return
        self.busy = True
        lock = asyncio.Lock()

        async def chunks():
            while True:
                head = await reader.readexactly(3)
                kind, n = head[0], struct.unpack(">H", head[1:])[0]
                payload = await reader.readexactly(n) if n else b""
                if kind == KIND_AUDIO:
                    yield payload
                elif kind in (KIND_HANGUP, KIND_ERROR):
                    return

        async def send(pcm: bytes):
            async with lock:
                writer.write(bytes([KIND_AUDIO]) + struct.pack(">H", len(pcm)) + pcm)
                await writer.drain()

        async def clear():
            pass                                          # Asterisk plays what it gets; nothing queued far side

        try:
            await reader.readexactly(3 + 16)              # call UUID packet
            script = [x.strip() for x in self.a.script.split("|") if x.strip()]
            await run_call(chunks(), send, clear, self.ears, self.mouth, mode="phone (Linphone -> Asterisk)",
                           script=script, barge_in=not self.a.no_barge_in)
        except Exception as e:
            logger.exception(f"call failed: {e}")
        finally:
            try:
                writer.write(bytes([KIND_HANGUP, 0, 0])); await writer.drain()
            except Exception:
                pass
            writer.close()
            self.busy = False


async def main(a):
    server = await asyncio.start_server(Server(a).handle, a.host, a.port)
    print(f"Agent listening for Asterisk on {a.host}:{a.port}.", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=9092)
    p.add_argument("--script", default="")
    p.add_argument("--no-barge-in", action="store_true")
    a = p.parse_args()
    logger.remove(); logger.add(sys.stderr, level="INFO")
    try:
        asyncio.run(main(a))
    except KeyboardInterrupt:
        pass

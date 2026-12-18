"""CallTrace: records everything about one call, turn by turn, for testing and review.

For each owner turn:  what the owner said (script text in simulations + audio clip) -> what the ears heard ->
turn-taking details -> what the rules / LLM understood -> what the ML and Coordinator decided and why ->
what the agent said back (text + audio clip + how long it took to make).

Output: logs/calls/<date>/<call_id>/
    trace.md        readable report
    trace.json      everything, machine-readable
    audio/owner_NN.wav, audio/agent_NN.wav     each turn's audio
    call.wav        whole call, stereo (left owner, right agent) in simulations
No database (decided 17 Dec 2026). logs/ is git-ignored: it holds phone numbers and prices.
"""
import json
import time
import wave
from datetime import datetime
from pathlib import Path

from truckmatch.hindi import amounts, normalize
from truckmatch.llm import classify_reply
from voice import call_settings as cfg


def _wav(path: Path, pcm: bytes, sr: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm)


def _same(a: str, b: str) -> bool:
    """Loose match of script text and heard text: punctuation, ज़/ज, nukta and spaces ignored."""
    def k(t):
        t = normalize(t or "").replace("…", " ").replace("़", "")
        return "".join(ch for ch in t if ch.isalnum())
    return k(a) == k(b)


class CallTrace:
    def __init__(self, call_id: str, meta: dict):
        self.t0 = time.time()
        self.dir = Path(cfg.CALL_LOG_DIR) / datetime.now().strftime("%Y-%m-%d") / call_id
        (self.dir / "audio").mkdir(parents=True, exist_ok=True)
        self.data = {"call_id": call_id, "started": datetime.now().isoformat(timespec="seconds"), **meta,
                     "setup": [], "turns": [], "agent": [], "events": []}
        self._pending_turn = None          # turn-taking info waiting for its transcription
        self._said: list[str] = []         # simulation: script lines started since the last turn

    def now(self):
        return round(time.time() - self.t0, 2)

    # -------------------------------------------------------------- events
    def add(self, who: str, text: str, **extra):          # simple timeline (also used for system events)
        self.data["events"].append({"t": self.now(), "who": who, "text": text, **extra})

    def setup(self, coordinator_trace: list[dict]):
        self.data["setup"] += coordinator_trace

    def owner_said(self, line: str):                       # simulation ground truth
        self._said.append(line)

    def turn_audio(self, text: str, info: dict, pcm: bytes, sr: int):
        n = len(self.data["turns"]) + 1
        name = f"audio/owner_{n:02d}.wav"
        _wav(self.dir / name, pcm, sr)
        self._pending_turn = {"audio": name, "turn_taking": info}

    def owner_turn(self, heard: str, coordinator_trace: list[dict], state_after: dict):
        n = len(self.data["turns"]) + 1
        said = " / ".join(self._said) if self._said else None
        self._said = []
        decision, amount = classify_reply(heard) if heard.strip() else ("empty", None)
        turn = {"n": n, "t": self.now(), "owner_said": said,
                "heard": heard, "heard_matches_said": None if said is None else _same(said, heard),
                **(self._pending_turn or {}),
                "understood": {"decision": decision, "amount": amount,
                               "amounts_found": [{k: a.get(k) for k in ("value", "negated", "context")}
                                                 for a in amounts(heard)] if heard.strip() else []},
                "coordinator": coordinator_trace, "state_after": state_after, "agent_replies": []}
        self._pending_turn = None
        self.data["turns"].append(turn)
        self.add("owner", heard)
        return turn

    def agent_line(self, text: str, why: str = ""):
        rec = {"n": len(self.data["agent"]) + 1, "t": self.now(), "text": text, "why": why,
               "sentences": [], "audio": None}
        self.data["agent"].append(rec)
        if self.data["turns"]:
            self.data["turns"][-1]["agent_replies"].append(rec["n"])
        self.add("agent", text, **({"why": why} if why else {}))

    def agent_audio(self, full_text: str, sentence: str, secs: float, pcm: bytes, sr: int):
        rec = next((a for a in reversed(self.data["agent"]) if a["text"] == full_text), None)
        if rec is None:
            return
        rec["sentences"].append({"text": sentence, "make_secs": round(secs, 2), "audio_secs": round(len(pcm) / 2 / sr, 2)})
        rec.setdefault("_pcm", bytearray()).extend(pcm)
        rec["_sr"] = sr

    # -------------------------------------------------------------- save
    def save(self, outcome: dict) -> Path:
        self.data.update(outcome, duration_secs=round(time.time() - self.t0, 1),
                         ended=datetime.now().isoformat(timespec="seconds"))
        for a in self.data["agent"]:
            pcm = a.pop("_pcm", None)
            sr = a.pop("_sr", None)
            if pcm:
                a["audio"] = f"audio/agent_{a['n']:02d}.wav"
                _wav(self.dir / a["audio"], bytes(pcm), sr)
        (self.dir / "trace.json").write_text(json.dumps(self.data, ensure_ascii=False, indent=2, default=str),
                                             encoding="utf-8")
        (self.dir / "trace.md").write_text(self.report(), encoding="utf-8")
        return self.dir

    # -------------------------------------------------------------- readable report
    def report(self) -> str:
        d = self.data
        L = [f"# Call {d['call_id']}", "",
             f"Mode **{d.get('mode')}**, {d.get('sample_rate')} Hz, started {d['started']}, "
             f"{d.get('duration_secs')} s. Result: **{'BOOKED' if d.get('booked') else d.get('thread_state')}**"
             + (f" at ₹{d['price']:,.0f}" if d.get("price") else ""), ""]
        if d.get("settings"):
            L += ["Settings: " + ", ".join(f"{k} {v}" for k, v in d["settings"].items()), ""]
        L += ["## Before the call (ML + Coordinator)", ""]
        for s in d["setup"]:
            L.append("- " + _fmt_step(s))
        agent = {a["n"]: a for a in d["agent"]}
        opening = [a for a in d["agent"] if a["why"] == "opening"]
        L += ["", "## Opening", ""] + [_fmt_agent(a) for a in opening]
        for t in d["turns"]:
            tt = t.get("turn_taking", {})
            mark = "" if t["heard_matches_said"] is None else (" ✅ match" if t["heard_matches_said"] else " ❌ DIFFERENT")
            L += ["", f"## Turn {t['n']} ({t['t']} s)", ""]
            if t["owner_said"] is not None:
                L.append(f"- **Owner said (script):** {t['owner_said']}")
            L.append(f"- **Ears heard:** {t['heard'] or '(nothing)'}{mark}  ·  audio `{t.get('audio')}`")
            if tt:
                L.append(f"- **Turn-taking:** spoke {tt.get('speech_secs')} s; Smart Turn {tt.get('smart_turn_p')}; "
                         f"sounds unfinished: {tt.get('sounds_unfinished')}; words complete: {tt.get('text_complete')}; "
                         f"waited {tt.get('wait_after_speech')} s (rule {tt.get('hold_secs')} s); "
                         f"ears took {tt.get('stt_secs')} s; interrupted agent: {tt.get('interrupted')}")
            u = t["understood"]
            L.append(f"- **Understood (rules):** {u['decision']}" + (f", ₹{u['amount']:,.0f}" if u["amount"] else "")
                     + (f"  ·  amounts found: {u['amounts_found']}" if u["amounts_found"] else ""))
            for s in t["coordinator"]:
                if s["step"] in ("understood",) and s.get("by", "").startswith("rules"):
                    continue
                L.append("- " + _fmt_step(s))
            st = t["state_after"]
            L.append("- **State after:** " + ", ".join(f"{k} {v:,.0f}" if isinstance(v, (int, float)) and v and k != "round"
                                                      else f"{k} {v}" for k, v in st.items()))
            for n in t["agent_replies"]:
                L.append(_fmt_agent(agent[n]))
        rest = [a for a in d["agent"] if a["why"] in ("silence", "max call length", "empty transcript",
                                                       "thread closed without a message")
                and not any(a["n"] in t["agent_replies"] for t in d["turns"])]
        if rest:
            L += ["", "## Other agent lines", ""] + [_fmt_agent(a) for a in rest]
        sys_events = [e for e in d["events"] if e["who"] == "system"]
        if sys_events:
            L += ["", "## Call events", ""] + [f"- {e['t']} s: {e['text']}" for e in sys_events]
        heard = [t for t in d["turns"] if t["heard_matches_said"] is not None]
        if heard:
            ok = sum(t["heard_matches_said"] for t in heard)
            L += ["", f"**Ears accuracy this call:** {ok}/{len(heard)} turns heard exactly as said."]
        return "\n".join(L) + "\n"


def _fmt_step(s: dict) -> str:
    step = s["step"]
    if step == "price_band":
        return (f"**ML price:** ₹{s['low']:,.0f} – ₹{s['fair']:,.0f} (fair) – ₹{s['high']:,.0f}, {s['km']:.0f} km "
                f"· source: {s['source']}")
    if step == "ceiling":
        return f"**Ceiling:** ₹{s['ceiling']:,.0f} ({s['why']})"
    if step == "opening_offer":
        return (f"**Opening offer:** ₹{s['offer']:,.0f} ({s['rule']}) · owner acceptance chance "
                f"{s['accept_probability']:.0%} ({s['accept_source']}) · match score {s['match_score']}")
    if step == "understood":
        return f"**Understood ({s['by']}):** {s['decision']}" + (f", ₹{s['amount']:,.0f}" if s.get("amount") else "")
    if step == "llm_skipped":
        return f"**LLM:** not used ({s['why']})"
    if step == "state_before":
        return ("**State before:** offer ₹{:,.0f}, round {}, read-back pending {}, last ask {}, ceiling ₹{:,.0f}"
                .format(s["offer"], s["round"], s["pending"], s["last_ask"], s["ceiling"]))
    if step == "guard":
        return f"**Safety check `{s['name']}`:** {s['why']} → {s['effect']}"
    if step == "rule":
        return f"**Coordinator rule `{s['name']}`:** {s['why']} → {s['action']}"
    return f"{step}: {s}"


def _fmt_agent(a: dict) -> str:
    made = ", ".join(f"{x['make_secs']} s" for x in a["sentences"])
    return (f"- **Agent said:** {a['text']}  ·  audio `{a['audio']}`"
            + (f"  ·  made per sentence: {made}" if made else ""))

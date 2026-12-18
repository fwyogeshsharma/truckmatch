# SIM call test: how it works (Windows tested, Mac planned)

In this test the AI agent talks to a real person over a **real mobile call (SIM)**, with no Plivo involved.
It is for **testing only**: automated calls from an ordinary SIM to strangers can get the number blocked (TRAI).

Status as of 18 Dec 2026:
- **Windows: working.** Call `20261218-4e65d0` booked ₹65,600 end to end.
- **Mac: not built yet.** Section B explains what would change.

To run the website and backend, see **[run-app.md](run-app.md)**. The phone test doesn't need them.

---

## How the call flows

```
You (truck owner, Phone 2)
      │  normal mobile call over the SIM
      ▼
Phone 1 (Galaxy S21, has the SIM)  ── Bluetooth ──  Laptop (Phone Link)
                                                       │
     what the owner says ─► laptop speaker ─► agent listens ("loopback" recording)
     what the agent says ─► virtual cable "CABLE Input" ─► "CABLE Output" = Phone Link's mic ─► owner hears
```

Inside the agent:
1. It **listens** to the call audio and converts it to phone quality (8 kHz).
2. **Silero VAD** and the turn-taker decide when the owner has finished speaking.
3. **Ears** (IndicConformer, port 8701) turn the speech into Hindi text.
4. **Hindi rules + Coordinator** decide the reply and the price. The price never goes outside the allowed limits.
5. **Mouth** (indic-tiny voice, port 8702) turns the reply into speech, which goes back into the call.

---

## A. Windows (tested and working)

### A1. One-time setup

| # | What | Details |
|---|---|---|
| 1 | Python env | `D:\truckmatch\.venv` with the project packages. The SIM test uses `pyaudiowpatch` (Windows audio with loopback recording), `scipy`, `numpy`, `loguru` and `pipecat`. |
| 2 | Docker Desktop | Must be **running**. It hosts the ears and mouth containers (`tm-ears` from image `tm-nemo`, `tm-mouth` from image `tm-maya`). |
| 3 | Models on disk | Ears model in `D:\stt-models`, voice models in `D:\tts-models` |
| 4 | VB-Audio Virtual Cable | Free driver. It adds **"CABLE Input"** (the agent speaks here) and **"CABLE Output"** (a microphone that carries the agent's voice). |
| 5 | Phone Link | Phone 1 (Galaxy S21 5G) is paired over **Bluetooth** and linked in Phone Link, with **Calls** set up. |
| 6 | Phone Link microphone | Must be **CABLE Output**. Make CABLE Output the Windows default mic for all 3 roles (default, communications, console). |
| 7 | Turn off the laptop's own mic | Disable **"Microphone Array"** (built-in mic) so Phone Link can only use CABLE Output. Without this, the **owner can't hear the agent** (calls `0f5720` and earlier failed this way). |
| 8 | Speaker | The Windows default output is **"Speaker (Realtek)"**. The agent records what plays there. Don't change the default speaker during a test. |

To disable or re-enable the built-in mic, run as **admin**:
```
pnputil /disable-device "SWD\MMDEVAPI\{0.0.1.00000000}.{649736C2-BDA2-40A5-A283-CBC162D934F8}"
pnputil /enable-device  "SWD\MMDEVAPI\{0.0.1.00000000}.{649736C2-BDA2-40A5-A283-CBC162D934F8}"
```
⚠️ **Re-enable the built-in mic after testing**, or Zoom, Meet and other apps will have no mic.

### A2. Before every test (checklist)

1. Start Docker Desktop and wait until it shows "running".
2. Start the ears and mouth (Git Bash):
   ```
   bash voice/start_services.sh
   ```
   Wait for `ready: ears ... | mouth ...` (up to 3 min). To stop them later: `bash voice/start_services.sh stop`.
3. Check both are healthy: http://127.0.0.1:8701/health and http://127.0.0.1:8702/health
4. Make sure Phone 1 shows **connected** in Phone Link (Bluetooth on).
5. In Phone Link's call settings, the mic is **CABLE Output** and the speaker is **Speaker (Realtek)**.
6. Close other heavy apps. The laptop has only 8 GB RAM, and Claude Code stops background programs when memory runs low.

### A3. Start the test (pick one)

**Option 1: launcher window (stays ready for call after call)**
```
powershell -ExecutionPolicy Bypass -File voice\run_sim_test.ps1
```
- It checks ears and mouth first and stops with a red message if they aren't running.
- It then waits for a call. After each call it restarts by itself ("Ready for the next call").
- To stop it, close the window.

**Option 2: background run (most reliable; separate windows kept dying)**
```
.venv\Scripts\python.exe -X utf8 -X faulthandler -m voice.agent.sim_call --script - > logs\sim_call_debug.out
```
To watch it live in another window:
```
Get-Content logs\sim_call_debug.out -Wait -Encoding utf8
```

**Options of `voice.agent.sim_call`**

| Option | Meaning |
|---|---|
| *(none)* | Scripted test: the lines for you to say are shown on screen. Each line has an English reading hint after `~`: नहीं / सत्तर हज़ार लगेगा / बहत्तर हज़ार से कम नहीं होगा / ठीक है / हाँ पक्का |
| `--script -` | **Free talk**: say whatever you want (used for the successful calls) |
| `--script "a\|b\|c"` | Your own lines, separated by `\|` |
| `--route fallback` | Default. Speaker loopback + virtual cable. **This is the route that works.** |
| `--route direct` | Uses the phone's own Bluetooth "Hands-Free" call devices. In our tests these never showed up, so don't use it for now. |
| `--route auto` | Tries direct for up to 10 min, then falls back |
| `--no-barge-in` | The owner can't interrupt the agent while it is speaking |

### A4. Making the call

1. Start the test (A3). Wait for the device lines, e.g. `agent hears : Speaker (Realtek)…` and `agent speaks: CABLE Input…`.
2. While starting, the agent warms up the ears and prepares the **opening offer** in advance, so it can reply at once.
3. Place the call between the two phones (from Phone Link → Calls, or from either phone).
4. **The call audio must be on the laptop.** If it plays on the phone, switch the audio to the PC in Phone Link.
5. Owner says **"हेलो"**. The agent starts after it hears more than 0.25 s of speech followed by 0.5 s of quiet, like a real outgoing call.
6. Talk normally. Example of the call that worked:
   - Agent: "नमस्ते जी… पुणे से चेन्नई… भाड़ा पैंसठ हज़ार छह सौ रुपये… चलेगा?"
   - Owner: "हाँ, चलेगा"
   - Agent reads back: "पैंसठ हज़ार छह सौ रुपये, पक्का? हाँ या नहीं बोलिए।"
   - Owner: "हाँ चलेगा"
   - Agent: "बुकिंग पक्की हो गई…" → **BOOKED**
7. When the agent says goodbye, **hang up the phone**.
8. If the owner stays silent, the agent asks again a few times and then ends the call itself.

### A5. What gets saved (every call)

Folder: `logs\calls\<date>\<call_id>\`

| File | What it shows |
|---|---|
| `trace.md` | **Main report.** Every turn: what the agent said, what the ears heard, how long each step took, and the result (booked / price) |
| `trace.json` | The same, in a form programs can read |
| `audio\` | The owner's voice, one clip per turn |
| `call.wav` / `call_stereo.wav` | The whole call (mono mix; stereo has the agent and owner on separate sides) |
| `line_raw.wav` | Raw sound as received from the laptop speaker |
| `vad.csv` | Every 32 ms: loudness, speech score, whether a turn was open, whether the agent was speaking |
| `owner_track.md` | Loose check: everything that sounded like the owner talking, heard again by the ears. It catches words the turn-taker missed. |

Logs:
- `logs\sim_call_last.log`: everything the window showed, plus crash details.
- `logs\sim_call_debug.out`: output of the background run.

### A6. Problems we hit and the fixes

| Problem | Cause | Fix |
|---|---|---|
| Agent can't hear the owner | Call audio was playing on the phone | Switch the call audio to the laptop in Phone Link |
| Owner can't hear the agent | Phone Link was using the built-in mic | CABLE Output as default mic and **built-in mic disabled** |
| Agent's timing drifted ~5 s | Windows sends no loopback sound during silence | Silence is filled in by wall-clock time (code fix, done) |
| Test window closed with no log | Window closed or Ctrl+C (likely) | Use the background run (Option 2) and watch with `Get-Content -Wait` |
| Servers stopped on their own | Laptop low on memory (8 GB) | Close other apps, or run servers in your own terminal |
| "Hands-Free" devices never appear | Windows audio library can't see the phone's call devices | Use `--route fallback` (default) |
| Short "हाँ" sometimes not counted as speech | Silero scored a loud हाँ low (0.05–0.6) | Open item: use loudness as a backup, or a lower threshold |

### A7. After testing

1. Close the launcher window, or let the background run finish.
2. Stop the services: `bash voice/start_services.sh stop`
3. **Re-enable the built-in mic** (A1 command, as admin) and set it back as the default mic.

---

## B. Mac (not built yet: what would change)

The agent itself (turn-taking, Hindi rules, Coordinator, call reports) is the same on a Mac.
Only the **audio wiring** in `voice/agent/sim_call.py` is Windows-only, and it needs a Mac version.

| Part | Windows (now) | Mac (planned) |
|---|---|---|
| Phone on the laptop | Phone Link (Android, Bluetooth) | **iPhone + "Calls from iPhone"** (Continuity: iPhone and Mac on the same Apple ID and Wi-Fi). Phone Link has no Mac version, so an Android SIM phone needs a hardware audio cable instead (see B4). |
| Agent hears the call | Loopback of "Speaker (Realtek)" via `pyaudiowpatch` | Free **BlackHole 2ch** virtual device: set FaceTime's speaker to a Multi-Output Device (built-in speakers + BlackHole 2ch); the agent records from BlackHole 2ch |
| Agent speaks into the call | VB-Audio "CABLE Input" → "CABLE Output" | **BlackHole 16ch** (a second, separate device): the agent plays into it, and FaceTime's mic is set to BlackHole 16ch |
| Audio library | `pyaudiowpatch` (Windows only) | `sounddevice` or plain `pyaudio` (no loopback needed, since BlackHole is a normal input) |
| Stop the real mic leaking in | Disable "Microphone Array" with `pnputil` | Choose BlackHole 16ch as the mic in FaceTime (and in System Settings → Sound → Input); nothing to disable |
| Ears + mouth | Docker on the laptop (indic-tiny voice) | Docker Desktop for Mac, same `start_services.sh` with Mac paths, or run them natively. On an M-series Mac, the **Parler** voice could be tried instead of indic-tiny. |
| Launcher | `voice\run_sim_test.ps1` | A small `voice/run_sim_test.sh` doing the same: check health, then loop |

### B1. Mac one-time setup (planned)
1. Install BlackHole 2ch and BlackHole 16ch (free, `brew install blackhole-2ch blackhole-16ch`).
2. Audio MIDI Setup → create a **Multi-Output Device**: built-in speakers + BlackHole 2ch.
3. iPhone: Settings → Phone → Calls on Other Devices → allow the Mac. Mac: FaceTime → Settings → "Calls from iPhone".
4. FaceTime → Video menu: **Microphone = BlackHole 16ch**, **Output = Multi-Output Device**.
5. Python env with the project packages plus `sounddevice`, and Docker Desktop for Mac (or the native services).

### B2. Code changes needed (not done yet)
- In `sim_call.py`, swap the Windows device search (`find_devices`, `pick_route`) for a Mac one: hear from "BlackHole 2ch", speak into "BlackHole 16ch".
- Drop the loopback silence-fill. BlackHole sends sound all the time, so it isn't needed (keeping it does no harm).
- Keep everything else the same: the 8 kHz conversion, the hello gate, `run_call`, and the reports.

### B3. Running it on Mac (once built)
Same steps as Windows A2–A7: start the services → start the test → call → owner says "हेलो" → talk → hang up → read `trace.md`.

### B4. Android phone with a Mac
There is no Phone Link on Mac. Use a cheap **USB audio adapter + 3.5 mm cable** from the phone's headset port (or a USB-C audio dongle) into the Mac.
The agent then hears from the adapter's input and speaks to its output. It is the same idea, just wired by cable.

---

## Safety notes (both systems)
- One call at a time.
- SIM testing only: use a Plivo number for real calls.
- Never put tokens or passwords in chat or in these docs. They stay in `.env` and `voice/asterisk/pjsip.conf`, which git ignores.

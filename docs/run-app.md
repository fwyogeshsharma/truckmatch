# Running the app: backend and frontend

TruckMatch has two parts that run **at the same time**, each in its own window:

| Part | What it is | Address | Started with |
|---|---|---|---|
| **Backend** | FastAPI (Python): matching, prices, chat, deals | http://localhost:8000 (API pages: http://localhost:8000/docs) | `uvicorn` |
| **Frontend** | React website (Vite + TypeScript) | http://localhost:5173 | `npx vite` |

The website gets all its data from the backend, so **start the backend first**.
Last checked working: 18 Dec 2026 (both responded normally; the website opened in the browser).

---

## How they talk to each other

```
Browser (http://localhost:5173)
   │  register / login ──► POST /register, GET /me
   │  deals list       ──► GET  /deals
   │  live chat        ──► WebSocket /ws?token=...
   ▼
Backend (http://localhost:8000)  ──► Coordinator + Matcher (truckmatch/agents.py, matcher.py)
   │                                    prices: ML models if trained, otherwise the price formula
   └── users saved in data/users.db (90-day free trial per user)
```

- The website finds the backend through `VITE_API_URL`. If that isn't set, it uses `http://localhost:8000` (`frontend/src/api.ts`).
- The backend only accepts the website from `http://localhost:5173` or `http://127.0.0.1:5173` (CORS in `truckmatch/api.py`).
  - **Keep the website on port 5173.** On any other port, the browser blocks its requests.

---

## A. Backend (FastAPI)

### One-time setup
```
cd D:\truckmatch
python -m venv .venv                      # already exists on this laptop
.venv\Scripts\pip install -r requirements.txt
```

### Run
```
cd D:\truckmatch
.venv\Scripts\python.exe -m uvicorn truckmatch.api:app --port 8000
```
- Add `--reload` while editing code, so it restarts on every save.
- It is ready when it prints `Uvicorn running on http://127.0.0.1:8000`.
- Check it: open http://localhost:8000/docs, where every endpoint can be tried in the browser.
- Stop it: press `Ctrl+C` in that window.

### What happens when it starts
1. It loads the trained price/acceptance models from the models folder (`price.pkl`, `accept.pkl`).
   - If they are missing or can't be read, it prints a WARNING and uses the **price formula and rules** instead. It does not crash.
   - To train the models: `python -m truckmatch.cli train data/history`
2. It creates the **Coordinator** (negotiation, kept inside the shipper's approved limit) and the **Matcher**.
3. It opens the endpoints below.

### Endpoints
| Endpoint | What it does |
|---|---|
| `POST /register` | Sign up: phone, name, role (`load_provider` or `vehicle_provider`), company. Returns a login token and trial info. |
| `GET /me` | Who is logged in (token in the `Authorization` header) |
| `WS /ws?token=…` | Live chat with the agent (the website's chat window) |
| `POST /message` | Send one message in as text (same brain as the chat) |
| `POST /upload` | Upload a loads/trucks file (CSV, XLSX, JSON, WhatsApp export) |
| `GET /deals` | All deals |
| `GET /deals/{load_id}` | One deal |
| `GET /ratings/{phone}` | Ratings for a truck owner |
| `GET/POST /webhook/whatsapp` | WhatsApp Cloud API hook (only used when WhatsApp is set up) |

### Optional settings (environment variables, kept in `.env`, never in chat)
| Variable | Used for | If missing |
|---|---|---|
| `ANTHROPIC_API_KEY` | Claude reads free text and polishes wording (**never decides the price**) | Rules-only understanding, still works |
| `TRUCKMATCH_LLM` | `ollama`, `claude` or `off`. `ollama` uses a local model to read replies only (no rewording) | Claude if a key is set, else rules only |
| `OLLAMA_MODEL` / `OLLAMA_URL` | Which local model, and where Ollama runs | `qwen3.5:4b` at `http://127.0.0.1:11434` |
| `WA_TOKEN`, `WA_PHONE_ID` | Sending WhatsApp messages | Messages stay in the outbox, nothing is sent |
| `WA_VERIFY_TOKEN` | WhatsApp webhook check | Defaults to `change-me`; **set a real value before going live** |

---

## B. Frontend (React + Vite)

### One-time setup
```
cd D:\truckmatch\frontend
npm install                               # done on 18 Dec 2026; repeat only if package.json changes
```
Needs Node.js (with npm).

### Run
```
cd D:\truckmatch\frontend
npx vite --port 5173                      # same as: npm run dev
```
- It is ready when it prints `Local: http://localhost:5173/`.
- Open http://localhost:5173 in the browser.
- Code changes show up instantly (hot reload); no restart needed.
- Stop it: press `Ctrl+C` in that window.

### What's on the page
| Part | File |
|---|---|
| Sign-up form (phone, name, role, company) | `src/components/Registration.tsx` |
| Top bar | `src/components/Header.tsx` |
| Free-trial days left | `src/components/TrialBanner.tsx` |
| Chat with the agent (live, over WebSocket) | `src/components/ChatWindow.tsx`, `MessageBubble.tsx`, `src/hooks/useChat.ts` |
| Deals list | `src/components/DealsList.tsx` |
| Login token kept in the browser | `src/hooks/useAuth.ts` |
| All calls to the backend | `src/api.ts` |

### Other frontend commands
| Command | What it does |
|---|---|
| `npm run build` | Type-check and build the final site into `frontend/dist/` (for a real server) |
| `npm run preview` | Serve that built site locally to check it |
| `npm run lint` | Check the code style (oxlint) |

To point the website at a different backend (e.g. a server), create `frontend/.env.local` with:
```
VITE_API_URL=https://your-server-address
```
Then also add the website's address to `allow_origins` in `truckmatch/api.py`.

---

## C. Quick start (copy-paste, two windows)

**Window 1: backend**
```
cd D:\truckmatch
.venv\Scripts\python.exe -m uvicorn truckmatch.api:app --port 8000 --reload
```

**Window 2: frontend**
```
cd D:\truckmatch\frontend
npx vite --port 5173
```

Then open **http://localhost:5173**.

---

## D. Problems and fixes

| Problem | Cause | Fix |
|---|---|---|
| Page loads but nothing works / "failed to fetch" | Backend not running | Start the backend (window 1) |
| Browser console shows a CORS error | Website not on port 5173 | Run vite with `--port 5173`, or add the port to `allow_origins` |
| `Port 8000/5173 already in use` | An old copy is still running | Close the old window, or find it: `netstat -ano \| findstr :8000` and end that process |
| `vite` not found | Packages not installed | `npm install` in `frontend` |
| Both stopped on their own | Laptop low on memory (8 GB), and Claude Code stops background programs then | Close heavy apps (e.g. stop the Docker voice services when not testing calls); run the two windows yourself |
| WARNING about `price.pkl` / `accept.pkl` | Models trained with a newer numpy/scikit-learn | Ignore (the formula is used) or retrain: `python -m truckmatch.cli train data/history` |

---

## E. How this relates to the voice agent
The website and backend above are the **text/chat** side. The **phone voice agent** runs separately:
- the ears and mouth run in Docker (ports 8701/8702);
- the call test is in `voice/agent/sim_call.py`.

Both use the same Coordinator for prices and limits. The voice test doesn't need the website or backend running.
For the phone test, see **[sim-call-test.md](sim-call-test.md)**.

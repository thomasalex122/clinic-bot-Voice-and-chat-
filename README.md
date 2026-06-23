# Clinic Voice Agent 🏥

An AI-powered voice assistant for clinic reception — patients can **book**, **modify**, and **check appointments** by speaking naturally, either through a browser or the terminal. No paid voice API needed.

---

## Table of Contents

- [About the Project](#about-the-project)
- [Features](#features)
- [Architecture](#architecture)
- [Tech Stack](#tech-stack)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Running the Project](#running-the-project)
- [Project Structure](#project-structure)

---

## About the Project

Graviton Clinic Voice Agent replaces a human receptionist for routine scheduling tasks. A patient calls in (or visits the web page), speaks naturally, and the agent handles the full booking lifecycle — collecting details, checking Google Calendar availability, saving to a local database, sending an SMS confirmation, and creating a calendar invite — all without human involvement.

The agent is built on a **state machine** with three conversation flows:

| Flow | What it does |
|---|---|
| **BOOKING** | Collects name, phone, email, reason, date & time → books appointment |
| **MODIFYING** | Authenticates patient → reschedules or cancels with policy enforcement |
| **RETRIEVING** | Looks up appointment details → confirms attendance |

If the patient is frustrated or requests something outside the agent's scope, the conversation **escalates** to a human staff member automatically.

---

## Features

- **Natural voice conversation** — speak to book, no typing required
- **Free STT** — Google Web Speech API (browser-native, no key needed)
- **High-quality TTS** — Microsoft neural voice via `edge-tts` (free)
- **Smart intent routing** — keyword fast-path + Gemini LLM fallback
- **Local data extraction** — regex handles phone/email/date/time without burning API quota
- **Google Calendar integration** — checks real-time availability, creates events
- **SMS confirmation** — Twilio sends booking confirmation on success
- **Reschedule policy** — enforces max 2 reschedules per appointment
- **Cancellation policy** — requires 24-hour notice, enforced automatically
- **Escalation logic** — detects frustration and hands off to human staff
- **Web UI** — clean dark-themed browser interface (no terminal required)
- **Terminal mode** — classic CLI mode still available with `--voice` flag

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        Browser (Web UI)                         │
│   Web Speech API (STT) → fetch /chat → play MP3 (edge-tts)     │
└──────────────────────────────┬──────────────────────────────────┘
                               │ HTTP POST
┌──────────────────────────────▼──────────────────────────────────┐
│                     server.py  (Flask)                          │
│   Intent Detection → State Machine → ClinicAgent → edge-tts    │
└────┬──────────────┬──────────────────┬───────────────┬──────────┘
     │              │                  │               │
  agent.py      database.py      availability.py  reminders.py
  (Gemini LLM)  (SQLite)         (Google Calendar) (Twilio SMS)
```

**Alternate terminal mode** (`main.py --voice`):

```
Microphone → SpeechRecognition → agent logic → edge-tts → Speaker
```

---

## Tech Stack

### AI & Language
| Library | Purpose |
|---|---|
| `google-genai` | Gemini 2.5 Flash Lite — intent detection & data extraction |
| `pydantic` | Structured JSON response schemas for Gemini |

### Voice I/O
| Library | Purpose |
|---|---|
| `edge-tts` | Microsoft neural TTS — free, streams MP3 audio |
| `SpeechRecognition` | Wraps Google Web Speech API for mic capture |
| `pyaudio` | Microphone audio stream (terminal mode) |
| `pygame` | Plays TTS audio in terminal mode |

### Web
| Library | Purpose |
|---|---|
| `flask` | HTTP server serving the web UI and `/chat` endpoint |
| Web Speech API | Browser-native STT — no library, no key |

### Integrations
| Library | Purpose |
|---|---|
| `twilio` | SMS booking confirmation to patient's phone |
| `google-api-python-client` | Google Calendar — availability check + event creation |
| `google-auth-oauthlib` | OAuth2 flow for Google Calendar access |

### Data
| Tool | Purpose |
|---|---|
| SQLite (`clinic.db`) | Local appointment database — zero setup |
| `python-dotenv` | Loads secrets from `.env` |

---

## Prerequisites

- **Python 3.10+** (3.12 or 3.13 recommended)
- **Google Chrome or Microsoft Edge** — required for the Web Speech API (mic input in browser)
- **Internet connection** — for Gemini API calls and edge-tts (TTS is streamed from Microsoft servers)

### External accounts needed (optional integrations)

| Service | Used for | Free tier? |
|---|---|---|
| [Google AI Studio](https://aistudio.google.com) | Gemini API keys | Yes — free tier available |
| [Google Cloud Console](https://console.cloud.google.com) | Calendar API OAuth | Free |
| [Twilio](https://twilio.com) | SMS confirmations | Trial account available |

> The agent works without Twilio and Google Calendar — those integrations are optional and fail gracefully.

---

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/your-username/clinic-voice-agent.git
cd clinic-voice-agent
```

### 2. Create a virtual environment

```bash
python -m venv .venv
```

### 3. Activate the virtual environment

**Windows:**
```bash
.venv\Scripts\activate
```

**macOS / Linux:**
```bash
source .venv/bin/activate
```

### 4. Install dependencies

```bash
pip install google-genai pydantic python-dotenv flask \
            edge-tts SpeechRecognition pyaudio pygame \
            twilio google-api-python-client google-auth-oauthlib
```

---

## Configuration

### 1. Create your `.env` file

Copy the example and fill in your keys:

```bash
cp .env.example .env
```

Open `.env` and set:

```env
# Gemini API Keys (add as many as you like for free-tier load balancing)
GEMINI_API_KEY_1=your_gemini_key_here
GEMINI_API_KEY_2=your_second_gemini_key_here   # optional

# Twilio (optional — skip if you don't want SMS)
TWILIO_ACCOUNT_SID=your_twilio_sid
TWILIO_AUTH_TOKEN=your_twilio_token
TWILIO_PHONE_NUMBER=+1xxxxxxxxxx
MY_PERSONAL_NUMBER=+91xxxxxxxxxx
```

> **Get a free Gemini API key** → [aistudio.google.com](https://aistudio.google.com)  
> To stay within free limits, add multiple keys as `GEMINI_API_KEY_1`, `GEMINI_API_KEY_2`, etc. — the agent round-robins across them automatically.

### 2. Google Calendar setup (optional)

If you want real availability checking and calendar event creation:

1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Create a project → enable the **Google Calendar API**
3. Create **OAuth 2.0 credentials** (Desktop App type)
4. Download `credentials.json` and place it in the project root
5. On first run, a browser window will open for you to authorise — a `token.json` will be saved automatically

---

## Running the Project

### Option A — Web UI (recommended)

Start the Flask server:

```bash
python server.py
```

Then open your browser and go to:

```
http://localhost:5000
```

- The agent greets you with voice automatically
- Click the **microphone button** and speak
- The mic re-opens automatically after each agent response

> Requires **Google Chrome or Microsoft Edge** for mic access via Web Speech API

---

### Option B — Terminal with voice

```bash
python main.py --voice
```

- Speak when you see `[Listening…]`
- The agent responds through your speakers
- Press **Ctrl+C** to exit

---

### Option C — Terminal text only (debugging)

```bash
python main.py
```

- Type your messages and press Enter
- Agent replies are printed to the terminal

---

## Project Structure

```
clinic-voice-agent/
│
├── server.py          # Flask web server — serves UI, handles /chat + /reset
├── main.py            # Terminal entry point — text mode or --voice mode
│
├── agent.py           # Core agent logic — all three conversation flows
├── memory.py          # Conversation history + customer context store
│
├── availability.py    # Google Calendar integration (availability + event creation)
├── database.py        # SQLite CRUD — insert, update, cancel appointments
├── reminders.py       # Twilio SMS — booking confirmations
├── auth.py            # Patient authentication by phone or confirmation code
├── validators.py      # Phone and email format validators
│
├── voice.py           # Terminal voice I/O (edge-tts + SpeechRecognition + pygame)
├── schema.sql         # SQLite table definitions
│
├── static/
│   └── index.html     # Web UI — dark-themed voice chat interface
│
├── .env               # Your API keys (never commit this)
├── credentials.json   # Google OAuth credentials (never commit this)
├── token.json         # Google OAuth token (auto-generated)
└── clinic.db          # SQLite database (auto-created on first run)
```

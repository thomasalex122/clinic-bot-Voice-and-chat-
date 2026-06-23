"""
server.py — Flask web server for the Clinic Voice Agent.

Serves the browser UI and exposes two endpoints:
  POST /reset  → initialise a fresh session, returns greeting + audio
  POST /chat   → send patient text, returns agent reply + audio (base64 mp3)

TTS is handled server-side with edge-tts (Microsoft neural voice) so the
browser just plays back a base64-encoded mp3 — no TTS library needed in JS.
"""

import os
import sys
import json
import asyncio
import base64
from itertools import cycle

from flask import Flask, request, jsonify, send_from_directory
from dotenv import load_dotenv
from pydantic import BaseModel
from google import genai
from google.genai import types
import edge_tts

import database
from memory import MemoryManager
from agent import ClinicAgent

load_dotenv()

# ── Gemini clients (load-balanced across keys, same as main.py) ───────────────
_RAW_KEYS = [v for k, v in sorted(os.environ.items())
             if k.startswith("GEMINI_API_KEY_") and v]
_intent_clients = [genai.Client(api_key=k) for k in _RAW_KEYS]
_intent_cycle   = cycle(_intent_clients)
MODEL_ID        = "gemini-2.5-flash-lite"

# ── State definitions ─────────────────────────────────────────────────────────
class State:
    IDLE       = "IDLE"
    BOOKING    = "BOOKING"
    MODIFYING  = "MODIFYING"
    RETRIEVING = "RETRIEVING"
    ESCALATED  = "ESCALATED"

class IntentResponse(BaseModel):
    intent: str

# ── Session (single-user; one conversation at a time) ─────────────────────────
_memory        : MemoryManager | None = None
_agent         : ClinicAgent   | None = None
_current_state : str                  = State.IDLE

def _reset_session():
    global _memory, _agent, _current_state
    _memory        = MemoryManager()
    _agent         = ClinicAgent(_memory)
    _current_state = State.IDLE


# ── Intent detection (mirrored from main.py) ──────────────────────────────────
def _detect_intent_fast(text: str) -> str | None:
    t = text.lower()
    if any(w in t for w in ["book", "schedule", "new appointment", "make an appointment",
                             "set up an appointment", "set up", "visit",
                             "see a doctor", "see the doctor", "come in",
                             "need an appointment", "want an appointment"]):
        return State.BOOKING
    if any(w in t for w in ["cancel", "reschedule", "change", "modify",
                             "move my appointment", "move it", "push back",
                             "postpone", "update my"]):
        return State.MODIFYING
    if any(w in t for w in ["check", "when is", "confirm", "my appointment",
                             "look up", "what time", "status",
                             "find my", "details", "do i have"]):
        return State.RETRIEVING
    return None

def _detect_intent(text: str) -> str:
    fast = _detect_intent_fast(text)
    if fast:
        return fast

    prompt = f"""Classify the patient's intent into EXACTLY ONE of these categories:
    - BOOKING: wants to schedule a new appointment.
    - MODIFYING: wants to change, reschedule, update, or cancel an existing appointment.
    - RETRIEVING: wants to check their schedule, confirm attendance, or ask when their appointment is.
    - IDLE: just saying hello, asking general questions, or unclear.

    Patient: "{text}"
    """
    try:
        resp = next(_intent_cycle).models.generate_content(
            model=MODEL_ID,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=IntentResponse,
            )
        )
        result = json.loads(resp.text)
        intent = result.get("intent", "").strip().upper()
        if intent in (State.BOOKING, State.MODIFYING, State.RETRIEVING):
            return intent
    except Exception as e:
        print(f"[Intent error: {e}]")

    return State.IDLE


# ── Farewell detection ────────────────────────────────────────────────────────
_FAREWELL_PHRASES = [
    "no", "nope", "nothing", "nothing else", "nothing left", "no thanks",
    "no thank you", "that's all", "that's it", "thats all", "thats it",
    "i'm good", "im good", "all done", "all good", "i'm done", "im done",
    "bye", "goodbye", "good bye", "see you", "see ya", "take care",
    "no more", "not really", "not right now", "i'm fine", "im fine",
    "no need", "no other", "done", "finished", "exit", "quit",
]

def _detect_farewell(text: str) -> bool:
    """Returns True if the patient is wrapping up / saying goodbye."""
    t = text.strip().lower()
    # Exact match first (catches short replies like "no", "bye")
    if t in _FAREWELL_PHRASES:
        return True
    # Partial match for slightly longer phrases
    return any(phrase in t for phrase in _FAREWELL_PHRASES if len(phrase) > 4)


# ── TTS helper ────────────────────────────────────────────────────────────────
TTS_VOICE = "en-US-AriaNeural"
TTS_RATE  = "+5%"

async def _tts_bytes(text: str) -> bytes:
    communicate = edge_tts.Communicate(text, voice=TTS_VOICE, rate=TTS_RATE)
    chunks = []
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            chunks.append(chunk["data"])
    return b"".join(chunks)

def _to_audio_b64(text: str) -> str:
    """Generate speech audio and return as base64-encoded mp3 string."""
    if not text.strip():
        return ""
    try:
        audio_bytes = asyncio.run(_tts_bytes(text))
        return base64.b64encode(audio_bytes).decode()
    except Exception as e:
        print(f"[TTS error: {e}]")
        return ""


# ── Flask app ─────────────────────────────────────────────────────────────────
app = Flask(__name__, static_folder="static")

@app.route("/")
def index():
    return send_from_directory("static", "index.html")

@app.route("/reset", methods=["POST"])
def reset():
    _reset_session()
    greeting = ("Hello! I am the clinic's virtual assistant. "
                "Would you like to book a new appointment, "
                "or check or modify an existing one?")
    return jsonify({
        "text":      greeting,
        "audio":     _to_audio_b64(greeting),
        "state":     _current_state,
        "escalated": False,
    })

@app.route("/chat", methods=["POST"])
def chat():
    global _current_state

    data      = request.get_json(force=True)
    user_text = (data.get("text") or "").strip()

    if not user_text:
        return jsonify({"text": "", "audio": "", "state": _current_state, "escalated": False})

    _memory.add_user_message(user_text)

    # ── State machine (same logic as main.py) ─────────────────────────────────
    response = ""

    if _current_state == State.IDLE:
        # Check for farewell BEFORE intent detection so "no" / "bye" etc.
        # don't get misrouted or hit the confusing fallback message.
        if _detect_farewell(user_text):
            farewell = ("Thank you for calling Graviton Clinic. "
                        "Have a great day and take care!")
            _memory.add_agent_message(farewell)
            return jsonify({
                "text":    farewell,
                "audio":   _to_audio_b64(farewell),
                "state":   _current_state,
                "escalated": False,
                "ended":   True,
            })

        detected = _detect_intent(user_text)
        if detected != State.IDLE:
            _current_state = detected
            _agent.set_system_prompt_for_flow(_current_state)
        else:
            response = ("Is there anything else I can help you with? "
                        "I can help you book, modify, or check an appointment.")
            _memory.add_agent_message(response)
            return jsonify({
                "text":      response,
                "audio":     _to_audio_b64(response),
                "state":     _current_state,
                "escalated": False,
                "ended":     False,
            })

    if _current_state == State.BOOKING:
        response = _agent.handle_booking_turn()
    elif _current_state == State.MODIFYING:
        response = _agent.handle_modifying_turn()
    elif _current_state == State.RETRIEVING:
        response = _agent.handle_retrieving_turn()
    else:
        response = ("I'm not sure how to help with that. "
                    "Would you like to book, modify, or check an appointment?")

    _memory.add_agent_message(response)

    # Escalation / flow-complete / cross-flow updates
    if _memory.needs_escalation():
        _current_state = State.ESCALATED

    if _memory.customer_context.get("flow_complete"):
        _current_state = State.IDLE
        _memory.update_context("flow_complete", False)
        _memory.update_context("flow", "IDLE")

    updated_flow = _memory.customer_context.get("flow")
    if updated_flow and updated_flow != _current_state and updated_flow != "IDLE":
        _current_state = updated_flow

    escalated = (_current_state == State.ESCALATED)
    if escalated:
        response = ("I understand. I am transferring you to our human staff "
                    "right away. Please hold.")

    return jsonify({
        "text":      response,
        "audio":     _to_audio_b64(response),
        "state":     _current_state,
        "escalated": escalated,
    })


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("Initialising database...")
    database.init_db()
    _reset_session()
    print("Clinic Agent Server running at  http://localhost:5000")
    app.run(host="0.0.0.0", port=5000, debug=False)

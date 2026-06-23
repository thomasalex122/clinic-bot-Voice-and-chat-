import os
import sys
import json
import argparse
from google import genai
from google.genai import types
from pydantic import BaseModel
from itertools import cycle
from dotenv import load_dotenv

import database
from memory import MemoryManager
from agent import ClinicAgent

load_dotenv()

# Clients for intent detection LLM fallback
_RAW_KEYS = [v for k, v in sorted(os.environ.items()) if k.startswith("GEMINI_API_KEY_") and v]
_intent_clients = [genai.Client(api_key=k) for k in _RAW_KEYS]
_intent_cycle = cycle(_intent_clients)

MODEL_ID = "gemini-2.5-flash-lite"


class State:
    IDLE       = "IDLE"
    BOOKING    = "BOOKING"
    MODIFYING  = "MODIFYING"
    RETRIEVING = "RETRIEVING"
    ESCALATED  = "ESCALATED"


class IntentResponse(BaseModel):
    intent: str


def detect_intent_fast(user_input: str) -> str | None:
    """
    Zero-latency keyword-based intent router (~0ms, no API cost).
    Returns None for ambiguous inputs that need LLM fallback.
    """
    text = user_input.lower()
    if any(w in text for w in ["book", "schedule", "new appointment", "make an appointment",
                                "set up an appointment", "set up", "visit",
                                "see a doctor", "see the doctor", "come in",
                                "need an appointment", "want an appointment"]):
        return State.BOOKING
    if any(w in text for w in ["cancel", "reschedule", "change", "modify",
                                "move my appointment", "move it", "push back",
                                "postpone", "update my"]):
        return State.MODIFYING
    if any(w in text for w in ["check", "when is", "confirm", "my appointment",
                                "look up", "what time", "status",
                                "find my", "details", "do i have"]):
        return State.RETRIEVING
    return None


def detect_intent(user_input: str) -> str:
    """
    Intent router: keyword fast-path first, LLM fallback for ambiguous inputs.
    """
    fast_result = detect_intent_fast(user_input)
    if fast_result:
        print(f"[System Log: Fast-path intent detected -> {fast_result}]")
        return fast_result

    prompt = f"""Classify the patient's intent into EXACTLY ONE of these categories:
    - BOOKING: wants to schedule a new appointment.
    - MODIFYING: wants to change, reschedule, update, or cancel an existing appointment.
    - RETRIEVING: wants to check their schedule, confirm attendance, or ask when their appointment is.
    - IDLE: just saying hello, asking general questions, or unclear.

    Patient: "{user_input}"
    """

    try:
        response = next(_intent_cycle).models.generate_content(
            model=MODEL_ID,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=IntentResponse,
            )
        )
        result = json.loads(response.text)
        intent = result.get("intent", "").strip().upper()
        if intent in [State.BOOKING, State.MODIFYING, State.RETRIEVING]:
            return intent
    except Exception as e:
        print(f"[System Error - Intent Detection Failed: {e}]")

    return State.IDLE


# ── Voice-mode helpers ────────────────────────────────────────────────────────
def _make_io(voice_mode: bool):
    """
    Returns (say, hear) callables.
    voice_mode=True  → edge-tts speaker + mic listener
    voice_mode=False → plain print + input  (original text behaviour)
    """
    if voice_mode:
        import voice as _v
        return _v.speak, _v.listen
    else:
        def _say(text):  print(f"\nAgent: {text}")
        def _hear(_=""): return input("\nPatient: ").strip()
        return _say, _hear


def main():
    parser = argparse.ArgumentParser(description="Clinic Voice Agent")
    parser.add_argument(
        "--voice", action="store_true",
        help="Enable voice mode (mic input + neural TTS output)"
    )
    args = parser.parse_args()

    say, hear = _make_io(args.voice)
    mode_label = "VOICE" if args.voice else "TEXT"
    print(f"--- Clinic Voice Agent Starting [{mode_label} mode] ---")

    try:
        database.init_db()
        print("Database initialized successfully.")
    except Exception as e:
        print(f"Error initializing database: {e}")
        sys.exit(1)

    memory = MemoryManager()
    agent = ClinicAgent(memory)
    current_state = State.IDLE

    print("\nSystem: Agent is ready. Type 'quit' to exit (text mode) or Ctrl+C (voice mode).")
    print("-" * 40)
    greeting = "Hello! I am the clinic's virtual assistant. Would you like to book a new appointment, or check or modify an existing one?"
    say(greeting)

    while current_state != State.ESCALATED:
        try:
            user_input = hear("Speak now").strip()

            if user_input.lower() in ['quit', 'exit']:
                print("System: Shutting down agent.")
                break

            memory.add_user_message(user_input)

            if current_state == State.IDLE:
                detected_state = detect_intent(user_input)

                if detected_state != State.IDLE:
                    print(f"[System Log: Transitioning to {detected_state} flow]")
                    current_state = detected_state
                    agent.set_system_prompt_for_flow(current_state)
                else:
                    response = "I'm sorry, I didn't quite catch that. Would you like to book, modify, or check an appointment?"
                    memory.add_agent_message(response)
                    say(response)
                    continue

            if current_state == State.BOOKING:
                response = agent.handle_booking_turn()
            elif current_state == State.MODIFYING:
                response = agent.handle_modifying_turn()
            elif current_state == State.RETRIEVING:
                response = agent.handle_retrieving_turn()
            else:
                response = "I'm not sure how to help with that. Would you like to book, modify, or check an appointment?"

            memory.add_agent_message(response)
            say(response)

            # Escalation check (highest priority)
            if memory.needs_escalation():
                print("\n[System Log: Escalation Triggered]")
                current_state = State.ESCALATED
                continue

            # Reset to IDLE after a flow completes
            if memory.customer_context.get("flow_complete"):
                print("[System Log: Flow complete — resetting to IDLE]")
                current_state = State.IDLE
                memory.update_context("flow_complete", False)
                memory.update_context("flow", "IDLE")

            # Sync cross-flow jumps (e.g., RETRIEVING -> MODIFYING)
            updated_flow = memory.customer_context.get("flow")
            if updated_flow and updated_flow != current_state and updated_flow != "IDLE":
                print(f"[System Log: Cross-Flow Jump Detected -> {updated_flow}]")
                current_state = updated_flow

        except KeyboardInterrupt:
            print("\nSystem: Shutting down agent.")
            break
        except Exception as e:
            print(f"\nSystem Error: {e}")

    if current_state == State.ESCALATED:
        say("I understand. I am transferring you to our human staff right away. Please hold.")
        print("--- Conversation Escalated ---")


if __name__ == "__main__":
    main()
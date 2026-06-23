import os
import re
import json
import datetime
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from typing import Optional
from itertools import cycle
from dotenv import load_dotenv

import database
import auth
import availability
import reminders
from validators import validate_phone, validate_email

load_dotenv()

MODEL_ID = "gemini-2.5-flash-lite"

# Build one client per API key — rotate them for free-tier load balancing.
# The new SDK uses Client objects instead of a global genai.configure() call.
_RAW_KEYS = [v for k, v in sorted(os.environ.items()) if k.startswith("GEMINI_API_KEY_") and v]
_clients = [genai.Client(api_key=k) for k in _RAW_KEYS]
_client_cycle = cycle(_clients)

BASE_SYSTEM_PROMPT = """You are a receptionist for Graviton System clinic.
You are friendly, concise, and professional.

STRICT RULES:
- You are NOT a doctor. NEVER ask about symptoms, severity, duration, or medical history.
- NEVER confirm an appointment change, booking, or cancellation yourself. Python handles database updates.
- Keep every response under 2 sentences. No small talk.
- No markdown, no bullet points, no asterisks in your response.
"""

CONSENT_PHRASES = ["yes", "confirm", "book it", "go ahead", "sure", "sounds good", "correct", "that's right", "please book", "do it", "confirmed", "yep", "yeah"]
NO_SHOW_RISK_PHRASES = ["maybe", "not sure", "might not", "probably can't", "let me check", "i don't know", "unsure", "possibly not"]
# Pure acknowledgements with zero extractable data — safe to skip API call.
# Date/time words deliberately excluded so they reach the LLM for extraction.
SKIP_EXTRACTION = {
    "yes", "no", "ok", "okay", "sure", "correct", "confirmed",
    "go ahead", "do it", "cancel", "reschedule", "yep", "yeah",
    "please", "thanks", "thank you", "fine", "great", "alright",
    "hello", "hi", "hey", "nope", "right", "absolutely",
    "that works", "sounds good", "perfect", "got it",
}


# ---------------------------------------------------------------------------
# SCHEMAS
# ---------------------------------------------------------------------------
class PatientDetails(BaseModel):
    purpose: Optional[str] = Field(default=None, description="Short medical reason for visit.")
    name: Optional[str] = Field(default=None, description="Patient's full name, properly capitalized.")
    phone: Optional[str] = Field(default=None, description="10-digit phone number formatted strictly as XXX-XXX-XXXX.")
    email: Optional[str] = Field(default=None, description="Valid email address.")
    appointment_date: Optional[str] = Field(default=None, description="Date strictly in YYYY-MM-DD format.")
    appointment_time: Optional[str] = Field(default=None, description="Time strictly in HH:MM format (24-hour).")

class ExtractionOnly(BaseModel):
    """Lightweight schema for the booking flow — no reply field needed."""
    extracted: PatientDetails

class CombinedResponse(BaseModel):
    """Full schema for flows where the agent must generate a freeform reply."""
    extracted: PatientDetails
    reply: str = Field(description="Your spoken response to the patient. Max 2 sentences. Natural language only.")


class ClinicAgent:
    def __init__(self, memory):
        self.memory = memory
        # No model instance stored — clients live at module level and are rotated per call.

    def set_system_prompt_for_flow(self, flow: str):
        self.memory.update_context("flow", flow)
        if flow == "MODIFYING":
            self.memory.update_context("appointment_date", None)
            self.memory.update_context("appointment_time", None)
            self.memory.update_context("modification_intent", None)

    def detect_consent(self, text: str) -> bool:
        return any(phrase in text.lower() for phrase in CONSENT_PHRASES)

    def detect_no_show_risk(self, text: str) -> bool:
        return any(phrase in text.lower() for phrase in NO_SHOW_RISK_PHRASES)

    # -----------------------------------------------------------------------
    # LOCAL EXTRACTION (zero API cost)
    # -----------------------------------------------------------------------
    def _try_local_extract(self, user_input: str, missing_field: str) -> dict | None:
        """
        Attempt to extract a single known-missing field using regex/heuristics.
        Returns a dict like {"phone": "555-123-4567"} on success, or None to
        fall back to the API.  Only called in the scripted booking flow where
        we know exactly which field we just asked for.
        """
        text = user_input.strip()

        if missing_field == "purpose":
            # Only treat the reply as purpose if the agent's LAST message was
            # specifically asking for it.  This prevents the initial booking
            # trigger ("hello I want an appointment") from being mis-captured.
            last_agent_msg = ""
            for msg in reversed(self.memory.history):
                if msg["role"] == "agent":
                    last_agent_msg = msg["content"].lower()
                    break

            purpose_was_asked = (
                "reason for your visit" in last_agent_msg
                or "main reason" in last_agent_msg
                or "reason for" in last_agent_msg
            )

            if purpose_was_asked:
                clean = text
                if (1 <= len(clean.split()) <= 20
                        and not re.search(r'\d{7,}', clean)   # not a phone number
                        and "@" not in clean                   # not an email
                        and not re.search(r'\d{4}-\d{2}-\d{2}', clean)):  # not a date
                    return {"purpose": clean}

        elif missing_field == "phone":
            # Standard formats: 555-123-4567, +1-555-123-4567, 5551234567
            m = re.search(r'(\+?\d{1,2}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}', text)
            if m:
                return {"phone": m.group(0)}

        elif missing_field == "email":
            m = re.search(r'[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}', text)
            if m:
                return {"email": m.group(0)}

        elif missing_field == "appointment_date":
            lower = text.lower()
            today = datetime.date.today()

            # Exact YYYY-MM-DD
            m = re.search(r'\d{4}-\d{2}-\d{2}', text)
            if m:
                return {"appointment_date": m.group(0)}

            # Relative keywords
            if "day after tomorrow" in lower:
                d = today + datetime.timedelta(days=2)
                return {"appointment_date": d.strftime("%Y-%m-%d")}
            if "tomorrow" in lower:
                d = today + datetime.timedelta(days=1)
                return {"appointment_date": d.strftime("%Y-%m-%d")}
            if "today" in lower:
                return {"appointment_date": today.strftime("%Y-%m-%d")}

            # Day-of-week names: "Monday", "next Friday", "this Wednesday" etc.
            DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday",
                         "friday", "saturday", "sunday"]
            for i, day_name in enumerate(DAY_NAMES):
                if day_name in lower:
                    days_ahead = (i - today.weekday()) % 7
                    if days_ahead == 0:
                        days_ahead = 7          # "Monday" when today is Monday → next Monday
                    if "next" in lower:
                        days_ahead += 7         # "next Monday" → skip to the one after
                    d = today + datetime.timedelta(days=days_ahead)
                    return {"appointment_date": d.strftime("%Y-%m-%d")}

            # Ordinal day in current/next month: "the 5th", "25th", "3rd"
            m = re.search(r'\b(\d{1,2})(?:st|nd|rd|th)\b', lower)
            if m:
                day_num = int(m.group(1))
                candidate = today.replace(day=day_num)
                if candidate <= today:           # already past → next month
                    if today.month == 12:
                        candidate = candidate.replace(year=today.year + 1, month=1)
                    else:
                        candidate = candidate.replace(month=today.month + 1)
                return {"appointment_date": candidate.strftime("%Y-%m-%d")}

        elif missing_field == "appointment_time":
            # 24h  "14:30"  or  "9:00"
            m = re.search(r'\b(\d{1,2}):(\d{2})\b', text)
            if m:
                return {"appointment_time": f"{int(m.group(1)):02d}:{m.group(2)}"}
            # Natural  "2 pm", "10am", "2:30 pm"
            m = re.search(r'\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b', text, re.IGNORECASE)
            if m:
                h = int(m.group(1))
                mins = m.group(2) or "00"
                if m.group(3).lower() == "pm" and h != 12:
                    h += 12
                if m.group(3).lower() == "am" and h == 12:
                    h = 0
                return {"appointment_time": f"{h:02d}:{mins}"}

        elif missing_field == "name":
            # If we just asked "what is your name?" and the reply is short,
            # treat the whole input as the name.  Skip if it looks like a
            # phone/email/date to avoid mis-classification.
            if (len(text.split()) <= 5
                    and not re.search(r'\d{3}', text)
                    and "@" not in text):
                # Title-case the name
                return {"name": text.title()}

        return None   # couldn't parse locally → fall back to API

    # -----------------------------------------------------------------------
    # INTERNAL HELPERS
    # -----------------------------------------------------------------------
    def _build_prompt_base(self) -> str:
        """Builds the shared prompt header used by all API calls."""
        system_context = self.memory.get_prompt_context()
        recent_chat = "\n".join(
            f"{msg['role'].capitalize()}: {msg['content']}"
            for msg in self.memory.history[-6:]
        )
        today = datetime.date.today().strftime("%Y-%m-%d")
        return (
            f"{BASE_SYSTEM_PROMPT}\n"
            f"Today is {today}.\n\n"
            f"[SYSTEM CONTEXT]\n{system_context}\n\n"
            f"[RECENT CHAT]\n{recent_chat}\n\n"
        )

    def _apply_extracted(self, extracted: dict):
        """Merges extracted fields into context, only filling empty slots."""
        ctx = self.memory.customer_context
        if not ctx.get("purpose") and extracted.get("purpose"):
            self.memory.update_context("purpose", extracted["purpose"])
        if not ctx.get("name") and extracted.get("name"):
            self.memory.update_context("name", extracted["name"])
        if not ctx.get("phone") and extracted.get("phone"):
            if validate_phone(extracted["phone"]):
                self.memory.update_context("phone", extracted["phone"])
        if not ctx.get("email") and extracted.get("email"):
            if validate_email(extracted["email"]):
                self.memory.update_context("email", extracted["email"])
        if not ctx.get("appointment_date") and extracted.get("appointment_date"):
            self.memory.update_context("appointment_date", extracted["appointment_date"])
        if not ctx.get("appointment_time") and extracted.get("appointment_time"):
            self.memory.update_context("appointment_time", extracted["appointment_time"])

    def _extract_data(self, user_input: str) -> dict:
        """
        Extraction-only API call using the minimal ExtractionOnly schema.
        Used in the booking and modifying flows where we compose the reply ourselves.
        Separating extraction from reply generation eliminates the contradiction where
        the old code asked 'What is the reason?' while the patient had already stated it,
        causing the LLM to leave the field null.
        """
        prompt = (
            self._build_prompt_base()
            + "[TASK]\n"
            "Extract any appointment details (purpose, name, phone, email, date, time) "
            "from the patient's messages above. Only extract what was explicitly stated — "
            "do not invent or infer missing fields.\n"
        )
        try:
            response = next(_client_cycle).models.generate_content(
                model=MODEL_ID,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ExtractionOnly,
                )
            )
            result = json.loads(response.text)
            return result.get("extracted", {})
        except Exception as e:
            print(f"[Extraction ERROR: {e}]")
            return {}

    def process_turn(self, user_input: str, force_extract: bool = False) -> str:
        """
        Extraction + natural reply in a single API call.
        Used when the agent must generate a freeform conversational response
        (e.g., fallback turns in MODIFYING and RETRIEVING flows).
        """
        clean_input = user_input.strip().lower()
        if not force_extract and clean_input in SKIP_EXTRACTION:
            return ""

        prompt = (
            self._build_prompt_base()
            + "[TASK]\n"
            "1. Extract any appointment details from the patient's messages.\n"
            "2. Reply naturally to the patient's last message.\n"
        )
        try:
            response = next(_client_cycle).models.generate_content(
                model=MODEL_ID,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=CombinedResponse,
                )
            )
            result = json.loads(response.text)
            self._apply_extracted(result.get("extracted", {}))
            return result.get("reply", "Could you repeat that?")
        except Exception as e:
            print(f"[API ERROR: {e}]")
            return "I am having trouble connecting right now. Please try again."

    def _enforce_calendar_availability(self) -> str | None:
        ctx = self.memory.customer_context
        if not ctx.get("appointment_date"):
            return None

        # ── Sunday block (clinic is closed on Sundays) ──────────────────────
        try:
            year, month, day = map(int, ctx["appointment_date"].split("-"))
            weekday = datetime.date(year, month, day).weekday()  # 6 = Sunday
            if weekday == 6:
                self.memory.update_context("appointment_date", None)
                self.memory.update_context("appointment_time", None)
                return ("I'm sorry, we are closed on Sundays. "
                        "Could you pick a date from Monday to Saturday?")
        except ValueError:
            pass

        try:
            available_slots = availability.check_availability(ctx["appointment_date"])
        except Exception as e:
            print(f"[System: Calendar check failed -> {e}]")
            return None

        if not available_slots:
            unavailable_date = ctx["appointment_date"]
            self.memory.update_context("appointment_date", None)
            self.memory.update_context("appointment_time", None)
            return (f"I'm sorry, there are no open slots on {unavailable_date}. "
                    "Could you choose a different date?")

        if ctx.get("appointment_time"):
            hour_slot = f"{int(ctx['appointment_time'].split(':')[0]):02d}:00"
            if hour_slot not in available_slots:
                bad_time = ctx["appointment_time"]
                appt_date = ctx["appointment_date"]
                self.memory.update_context("appointment_time", None)
                slots_str = ", ".join(available_slots)
                return (f"I'm sorry, {bad_time} is taken on {appt_date}. "
                        f"Available times are: {slots_str}. Which works for you?")
        return None

    # -----------------------------------------------------------------------
    # FLOW 1: BOOKING
    # -----------------------------------------------------------------------
    def handle_booking_turn(self) -> str:
        user_msg = self.memory.get_last_user_message()
        ctx = self.memory.customer_context
        clean_input = user_msg.strip().lower()

        if ctx.get("awaiting_consent"):
            if not self.detect_consent(user_msg):
                return "Please say 'yes' or 'confirm' to finalize your booking, or tell me what you'd like to change."
        else:
            if clean_input not in SKIP_EXTRACTION:
                # Determine the FIRST missing field so we can try local regex first.
                missing_field = None
                for field in ["purpose", "name", "phone", "email", "appointment_date", "appointment_time"]:
                    if not ctx.get(field):
                        missing_field = field
                        break

                extracted = None
                if missing_field:
                    extracted = self._try_local_extract(user_msg, missing_field)

                if extracted:
                    # Local regex succeeded — no API call needed
                    print(f"[System: Local extract -> {extracted}]")
                    self._apply_extracted(extracted)
                else:
                    # Fall back to the API for complex/ambiguous input
                    extracted = self._extract_data(user_msg)
                    self._apply_extracted(extracted)

            # Determine what to ask AFTER extraction has updated ctx
            if not ctx.get("purpose"):
                return "What is the main reason for your visit today?"
            if not ctx.get("name"):
                return "Could I please get your full name?"
            if not ctx.get("phone"):
                return "What is the best phone number to reach you at?"
            if not ctx.get("email"):
                return "Could I get your email address for the appointment details?"
            if not ctx.get("appointment_date"):
                return "What day would you like to come in? You can say something like tomorrow, Monday, or the 5th."
            if not ctx.get("appointment_time"):
                return "What time works for you? We are open from 9 AM to 6 PM, Monday to Saturday."

        calendar_block = self._enforce_calendar_availability()
        if calendar_block:
            return calendar_block

        if not ctx.get("awaiting_consent"):
            self.memory.update_context("awaiting_consent", True)
            return (
                f"Just to confirm — I have {ctx['name']}, for a {ctx['purpose']} "
                f"on {ctx['appointment_date']} at {ctx['appointment_time']}. Shall I go ahead and book this?"
            )

        # All data collected and consent given → save to database
        try:
            code = database.insert_appointment(
                name=ctx["name"], phone=ctx["phone"], email=ctx["email"],
                date=ctx["appointment_date"], time=ctx["appointment_time"], purpose=ctx["purpose"]
            )
            self.memory.update_context("confirmation_code", code)
            self.memory.update_context("flow_complete", True)
            print(f"[System: DB Saved -> {code}]")

            try:
                availability.add_to_calendar(
                    name=ctx["name"], email=ctx["email"],
                    date_str=ctx["appointment_date"], time_str=ctx["appointment_time"],
                    purpose=ctx["purpose"]
                )
            except Exception:
                pass

            try:
                # Strip formatting chars (dashes, spaces) so Twilio always
                # receives a clean digit string before +91 is prepended.
                raw_phone = ctx["phone"].replace("-", "").replace(" ", "").replace("(", "").replace(")", "")
                reminders.send_booking_confirmation(
                    name=ctx["name"], phone=raw_phone,
                    date_str=ctx["appointment_date"], time_str=ctx["appointment_time"]
                )
            except Exception as sms_err:
                print(f"[SMS Error: {sms_err}]")

            self.memory.update_context("awaiting_consent", False)
            return (
                f"Your appointment is booked! Your confirmation code is {code}. "
                "I've sent you an SMS and a calendar invite. Is there anything else I can help you with?"
            )

        except Exception as e:
            print(f"[System Error - Booking failed: {e}]")
            return "I'm sorry, I was unable to complete the booking. Please try again."

    # -----------------------------------------------------------------------
    # FLOW 2: MODIFYING
    # -----------------------------------------------------------------------
    def handle_modifying_turn(self) -> str:
        user_msg = self.memory.get_last_user_message()
        ctx = self.memory.customer_context
        text_lower = user_msg.lower()

        if not ctx.get("authenticated"):
            appointment = auth.authenticate(user_msg)
            if appointment:
                if appointment.get("status", "").lower() == "cancelled":
                    return "I found your record, but this appointment has already been cancelled. Is there anything else I can help you with?"

                self.memory.update_context("authenticated", True)
                self.memory.update_context("appointment", appointment)
                return (
                    f"I found your appointment, {appointment['name']}. "
                    f"You are scheduled for {appointment['appointment_date']} at {appointment['appointment_time']}. "
                    "Would you like to reschedule or cancel?"
                )
            else:
                return "Could you please provide your phone number or confirmation code so I can pull up your appointment?"

        # Extract any new date/time data for reschedule
        # Use local extraction first for date/time, fall back to API only if needed.
        # Only extract when we're already in the reschedule flow and actually
        # need date/time — avoids a wasted API call on the first "reschedule"
        # keyword turn or when the user hasn't picked an intent yet.
        _did_extract = False
        if user_msg.strip().lower() not in SKIP_EXTRACTION:
            if ctx.get("modification_intent") == "reschedule":
                local_result = None
                if not ctx.get("appointment_date"):
                    local_result = self._try_local_extract(user_msg, "appointment_date")
                elif not ctx.get("appointment_time"):
                    local_result = self._try_local_extract(user_msg, "appointment_time")
                if local_result:
                    print(f"[System: Local extract -> {local_result}]")
                    self._apply_extracted(local_result)
                    _did_extract = True

                if not _did_extract:
                    extracted = self._extract_data(user_msg)
                    self._apply_extracted(extracted)
                    _did_extract = True

        appointment = ctx.get("appointment", {})

        # -------------------------------------------------------------------
        # STRICT RESCHEDULE FLOW  (checked FIRST — higher priority)
        # Prevents "I don't want to cancel, just reschedule" from triggering
        # the cancel branch because the word "cancel" appears in the text.
        # reschedule_count is incremented so the 2-reschedule policy actually fires.
        # -------------------------------------------------------------------
        if any(word in text_lower for word in ["reschedule", "change", "move"]) or ctx.get("modification_intent") == "reschedule":
            if appointment.get("reschedule_count", 0) >= 2:
                self.memory.update_context("escalate", True)
                return "I'm sorry, you have reached the maximum number of reschedules for this appointment. Let me connect you with our staff."

            self.memory.update_context("modification_intent", "reschedule")
            new_date = ctx.get("appointment_date")
            new_time = ctx.get("appointment_time")

            if not new_date:
                return "What new date would you like to reschedule to? (e.g., tomorrow, or YYYY-MM-DD)"
            if not new_time:
                return f"Got it, for {new_date}. What time works best for you? We are open from 9 AM to 6 PM."

            calendar_block = self._enforce_calendar_availability()
            if calendar_block:
                return calendar_block

            if not self.detect_consent(user_msg):
                return f"Just to confirm, you want to reschedule your appointment to {new_date} at {new_time}. Shall I update this for you?"

            try:
                database.update_field(appointment["confirmation_code"], "appointment_date", new_date)
                database.update_field(appointment["confirmation_code"], "appointment_time", new_time)
                database.update_field(
                    appointment["confirmation_code"],
                    "reschedule_count",
                    appointment.get("reschedule_count", 0) + 1
                )
                database.log_audit(appointment["id"], "rescheduled", f"New date: {new_date} at {new_time}")

                self.memory.update_context("modification_intent", None)
                self.memory.update_context("appointment", None)
                self.memory.update_context("authenticated", False)
                self.memory.update_context("appointment_date", None)
                self.memory.update_context("appointment_time", None)
                self.memory.update_context("flow_complete", True)

                return f"Perfect! Your appointment has been successfully rescheduled to {new_date} at {new_time}. Is there anything else I can do for you?"
            except Exception as e:
                print(f"[System Error - Reschedule failed: {e}]")
                return "I ran into an issue saving your changes. Could you please try confirming one more time?"

        # -------------------------------------------------------------------
        # STRICT CANCEL FLOW  (checked SECOND — with negation guard)
        # The negation regex prevents "I don't want to cancel" from matching.
        # First mention of "cancel" always triggers the confirmation prompt.
        # Consent is only checked on the NEXT turn.
        # -------------------------------------------------------------------
        elif (("cancel" in text_lower and not re.search(r"(don'?t|not|no)\s+(want\s+to\s+)?cancel", text_lower))
              or ctx.get("modification_intent") == "cancel"):
            if ctx.get("modification_intent") != "cancel":
                self.memory.update_context("modification_intent", "cancel")
                return "Are you sure you would like to cancel your appointment? Please say 'yes' to confirm."

            try:
                clean_time = appointment['appointment_time'][:5]
                appt_dt = datetime.datetime.strptime(
                    f"{appointment['appointment_date']} {clean_time}", "%Y-%m-%d %H:%M"
                )
                hours_until = (appt_dt - datetime.datetime.now()).total_seconds() / 3600

                if 0 < hours_until < 24:
                    self.memory.update_context("escalate", True)
                    return "I'm sorry, our strict policy requires at least 24 hours notice for cancellations. I am escalating you to our staff."
                elif hours_until <= 0:
                    return "This appointment time has already passed and cannot be cancelled."
            except Exception:
                pass

            if self.detect_consent(user_msg):
                try:
                    database.cancel_appointment(appointment["confirmation_code"])
                    database.log_audit(appointment["id"], "cancelled", "Patient requested cancellation")

                    self.memory.update_context("modification_intent", None)
                    self.memory.update_context("appointment", None)
                    self.memory.update_context("authenticated", False)
                    self.memory.update_context("flow_complete", True)

                    return f"Your appointment on {appointment['appointment_date']} has been officially cancelled. Is there anything else I can help you with?"
                except Exception as e:
                    print(f"[System Error - Cancel failed: {e}]")
                    return "I encountered an error while trying to cancel that in our system. Please try again."

            return "Are you sure you would like to cancel your appointment? Please say 'yes' to confirm."

        # Only call the API for a freeform reply if we haven't already used an
        # extraction call this turn — avoids the double-call problem.
        if not _did_extract:
            return self.process_turn(user_msg)
        return "Would you like to reschedule or cancel your appointment?"

    # -----------------------------------------------------------------------
    # FLOW 3: RETRIEVING
    # -----------------------------------------------------------------------
    def handle_retrieving_turn(self) -> str:
        user_msg = self.memory.get_last_user_message()
        ctx = self.memory.customer_context
        text_lower = user_msg.lower()

        if not ctx.get("authenticated"):
            appointment = auth.authenticate(user_msg)
            if appointment:
                self.memory.update_context("authenticated", True)
                self.memory.update_context("appointment", appointment)
                return (
                    f"I found your appointment. You are scheduled for "
                    f"{appointment['appointment_date']} at {appointment['appointment_time']}. "
                    "Can you confirm you will be attending?"
                )
            else:
                return "Could you please provide your phone number or confirmation code to look up your details?"

        appointment = ctx.get("appointment", {})

        # No-show risk check runs AFTER authentication to avoid false escalations
        if self.detect_no_show_risk(user_msg):
            self.memory.update_context("escalate", True)
            return "Let me connect you with one of our staff members who can assist you further."

        if any(word in text_lower for word in ["reschedule", "change", "move", "cancel"]):
            self.memory.update_context("flow", "MODIFYING")
            return "I can certainly help you modify this. Would you like to reschedule or cancel?"

        if self.detect_consent(user_msg):
            database.log_confirmation(appointment["id"], "confirmed")
            database.log_audit(appointment["id"], "confirmed", "Patient confirmed attendance")
            self.memory.update_context("flow_complete", True)
            return f"Perfect, your attendance is confirmed. We look forward to seeing you on {appointment['appointment_date']}."

        return self.process_turn(user_msg)
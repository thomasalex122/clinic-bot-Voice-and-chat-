import os
from dotenv import load_dotenv
from twilio.rest import Client

# Load variables from the .env file
load_dotenv()

TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_PHONE = os.getenv("TWILIO_PHONE_NUMBER")
TEST_PHONE = os.getenv("MY_PERSONAL_NUMBER")

def send_sms(to_phone: str, message: str):
    """Sends an SMS message using the Twilio API."""
    try:
        client = Client(TWILIO_SID, TWILIO_TOKEN)
        
        # Defaulting to +91 so local numbers pass through correctly
        formatted_phone = to_phone if to_phone.startswith("+") else f"+91{to_phone}"
        
        msg = client.messages.create(
            body=message,
            from_=TWILIO_PHONE,
            to=formatted_phone
        )
        print(f"[SMS OK] Message SID: {msg.sid}")
        return True
    except Exception as e:
        print(f"[SMS FAILED] {e}")
        return False

def send_booking_confirmation(name: str, phone: str, date_str: str, time_str: str):
    """Sends an immediate confirmation SMS as soon as the appointment is booked."""
    message = f"Hi {name}, your clinic appointment on {date_str} at {time_str} is confirmed! See you then."
    print("[SMS] Sending booking confirmation...")
    send_sms(phone, message)

# --- TEST BLOCK ---
if __name__ == "__main__":
    print("--- Testing Twilio SMS Integration ---")
    
    if not TWILIO_SID or TWILIO_SID == "your_account_sid_here":
        print("[WARNING] Please update your .env file with Twilio credentials before testing.")
    else:
        print(f"Attempting to send a test message to {TEST_PHONE}...")
        send_booking_confirmation("Test Patient", TEST_PHONE, "2026-06-25", "10:00")
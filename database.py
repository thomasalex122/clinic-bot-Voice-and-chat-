import sqlite3
import random

DB_NAME = "clinic.db"

def init_db():
    """Reads the schema.sql file and builds the database tables.
    Raises on failure so the caller (main.py) can handle it cleanly.
    """
    with sqlite3.connect(DB_NAME) as conn:
        with open("schema.sql", "r") as f:
            schema_script = f.read()
        conn.executescript(schema_script)
        # No print here — main.py owns the startup messaging.

def generate_confirmation_code(date_str):
    clean_date = date_str.replace("-", "")
    random_number = f"{random.randint(0,9999):04d}"
    return f"APP-{clean_date}-{random_number}"

def insert_appointment(name, phone, email, date, time, purpose):
    """Saves a new appointment to the database and returns the confirmation code."""
    code = generate_confirmation_code(date)
    
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO appointments 
            (confirmation_code, name, phone, email, appointment_date, appointment_time, purpose)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (code, name, phone, email, date, time, purpose))
        
        # Also log this action in the audit_log
        appt_id = cursor.lastrowid
        cursor.execute('''
            INSERT INTO audit_log (appointment_id, action, details)
            VALUES (?, ?, ?)
        ''', (appt_id, 'booked', 'Initial appointment booked'))

    return code

def get_by_code(confirmation_code):
    """Retrieves an appointment using the exact confirmation code."""
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row  
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM appointments WHERE confirmation_code = ?", (confirmation_code,))
        
        result = cursor.fetchone()
        return dict(result) if result else None
    
def get_by_phone(phone):
    """Retrieves the most recent appointment using a phone number."""
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM appointments WHERE phone = ? ORDER BY created_at DESC", (phone,))
        result = cursor.fetchone()
        return dict(result) if result else None

def update_field(confirmation_code: str, field: str, value):
    """Updates a single field on an appointment securely."""
    # STRICT WHITELIST: Only allow these exact columns to be modified
    allowed_fields = {"name", "phone", "email", "appointment_date", "appointment_time", "purpose", "status", "reschedule_count"}
    
    if field not in allowed_fields:
        raise ValueError(f"Security Error: Attempted to update restricted or non-existent field: {field}")

    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            f"UPDATE appointments SET {field} = ? WHERE confirmation_code = ?",
            (value, confirmation_code)
        )

def cancel_appointment(confirmation_code: str):
    """Sets appointment status to cancelled."""
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "UPDATE appointments SET status = 'cancelled' WHERE confirmation_code = ?",
            (confirmation_code,)
        )

def log_confirmation(appointment_id: int, status: str):
    """Logs patient attendance confirmation."""
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO confirmations (appointment_id, status) VALUES (?, ?)",
            (appointment_id, status)
        )

def log_audit(appointment_id: int, action: str, details: str):
    """Logs any action taken on an appointment."""
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO audit_log (appointment_id, action, details) VALUES (?, ?, ?)",
            (appointment_id, action, details)
        )

# --- TEST BLOCK MOVED TO BOTTOM ---
if __name__ == "__main__":
    init_db()
    
    print("\n--- Testing Database Inserts & Lookups ---")
    new_code = insert_appointment(
        name="Sarah Johnson",
        phone="555-123-4567",
        email="sarah.j@email.com",
        date="2026-06-18",
        time="15:00",
        purpose="Dental Consultation"
    )
    print(f"✅ Inserted Sarah's appointment! Code: {new_code}")
    
    found_by_code = get_by_code(new_code)
    print(f"🔍 Lookup by Code result: {found_by_code['name']} at {found_by_code['appointment_time']}")
    
    found_by_phone = get_by_phone("555-123-4567")
    print(f"📞 Lookup by Phone result: {found_by_phone['name']} for {found_by_phone['purpose']}")
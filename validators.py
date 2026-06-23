import re

def validate_phone(phone: str) -> bool:
    """
    Validates phone numbers to ensure they have 10-15 digits.
    Allows optional country codes (+), spaces, dashes, and parentheses.
    """
    # Step 1: Strip out common formatting characters (spaces, dashes, parentheses)
    cleaned = re.sub(r'[\s\-\(\)]', '', phone)
    
    # Step 2: Check if what is left is an optional '+' followed by 10 to 15 digits
    pattern = r"^\+?\d{10,15}$"
    return bool(re.match(pattern, cleaned))


def validate_email(email: str) -> bool:
    """
    Validates standard email address formats.
    """
    pattern = r"^[\w\.-]+@[\w\.-]+\.\w+$"
    return bool(re.match(pattern, email))

# --- TEST BLOCK ---
if __name__ == "__main__":
    print("--- Testing Phone Validation ---")
    print(f"555-123-4567:       {validate_phone('555-123-4567')}")     # True
    print(f"+1-555-123-4567:    {validate_phone('+1-555-123-4567')}")  # True
    print(f"5551234567:         {validate_phone('5551234567')}")       # True (Fixed!)
    print(f"+91 987 654 3210:   {validate_phone('+91 987 654 3210')}") # True (Fixed!)
    print(f"123:                {validate_phone('123')}")              # False (Too short)
    
    print("\n--- Testing Email Validation ---")
    print(f"sarah.j@email.com:  {validate_email('sarah.j@email.com')}")  # True
    print(f"sarah@com:          {validate_email('sarah@com')}")          # False
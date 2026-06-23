import re
import database
from validators import validate_phone

def authenticate(user_input: str):
    """
    Tries to find an appointment using what the patient provided.
    First tries confirmation code, then phone number.
    Returns the appointment dict if found, None if not.
    """
    text = user_input.strip()

    # 1. Try confirmation code first
    # This regex looks for 'APP-' followed by digits and dashes, ignoring periods or commas at the end.
    code_match = re.search(r'(APP-\d{8}-\d{4})', text.upper())
    if code_match:
        clean_code = code_match.group(1)
        result = database.get_by_code(clean_code)
        if result:
            return result

    # 2. Try phone number
    # This regex pulls out standard phone formats (+1-555-123-4567 or 555-123-4567) 
    # out of a full sentence so we don't accidentally concatenate other numbers.
    phone_match = re.search(r'(\+?\d{1,2}-?)?\d{3}-\d{3}-\d{4}', text)
    if phone_match:
        extracted_phone = phone_match.group(0)
        
        # We still run it through your validator just to be safe
        if validate_phone(extracted_phone):
            result = database.get_by_phone(extracted_phone)
            if result:
                return result

    return None
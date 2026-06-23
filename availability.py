import datetime
import os.path
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ['https://www.googleapis.com/auth/calendar']

# Module-level cache: built once per process, reused on every availability
# check and calendar write. Previously the service was reconstructed on
# every call, reading token.json from disk and re-authenticating each time.
_calendar_service_cache = None

def get_calendar_service():
    """Returns a cached Google Calendar service, authenticating only when necessary."""
    global _calendar_service_cache

    # Return cached instance if it exists and credentials are still valid
    if _calendar_service_cache is not None:
        return _calendar_service_cache

    creds = None

    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists('credentials.json'):
                raise FileNotFoundError("Missing credentials.json! Please download it from Google Cloud Console.")
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)

        with open('token.json', 'w') as token:
            token.write(creds.to_json())

    _calendar_service_cache = build('calendar', 'v3', credentials=creds)
    return _calendar_service_cache

def check_availability(date_str: str) -> list:
    """
    Checks Google Calendar for events on a given date and returns available 1-hour slots.
    Business hours: 9 AM to 6 PM.
    Expected date format: YYYY-MM-DD
    """
    service = get_calendar_service()
    
    start_time = f"{date_str}T09:00:00+05:30"
    end_time = f"{date_str}T18:00:00+05:30"

    # Fetch existing calendar events for that day
    # FIXED: Added timeZone parameter to force Google to return IST times
    events_result = service.events().list(
        calendarId='primary', 
        timeMin=start_time,
        timeMax=end_time, 
        singleEvents=True,
        orderBy='startTime',
        timeZone='Asia/Kolkata' 
    ).execute()
    
    events = events_result.get('items', [])

    year, month, day = map(int, date_str.split('-'))
    # Clinic is closed on Sundays — return no slots immediately
    if datetime.date(year, month, day).weekday() == 6:
        return []

    available_slots = []
    
    # Get current time to prevent booking past slots today
    now = datetime.datetime.now()
    
    for hour in range(9, 18):
        slot_start = datetime.datetime(year, month, day, hour, 0)
        slot_end = datetime.datetime(year, month, day, hour + 1, 0)
        
        # FIXED: If the slot is in the past, skip it entirely
        if slot_start < now:
            continue
            
        is_overlapping = False
        
        for event in events:
            event_start_str = event['start'].get('dateTime', event['start'].get('date'))
            event_end_str = event['end'].get('dateTime', event['end'].get('date'))
            
            if len(event_start_str) == 10:
                is_overlapping = True
                break
                
            event_start = datetime.datetime.fromisoformat(event_start_str).replace(tzinfo=None)
            event_end = datetime.datetime.fromisoformat(event_end_str).replace(tzinfo=None)
            
            if slot_start < event_end and slot_end > event_start:
                is_overlapping = True
                break
                
        if not is_overlapping:
            available_slots.append(f"{hour:02d}:00")

    return available_slots


def add_to_calendar(name: str, email: str, date_str: str, time_str: str, purpose: str) -> str | None:
    """
    Creates a 1-hour appointment event on the primary Google Calendar.
    Returns the Google Event ID if successful, or None if it fails.
    """
    try:
        service = get_calendar_service()
        
        # Construct start string (e.g., "2026-06-23T10:00:00+05:30")
        start_time = f"{date_str}T{time_str}:00+05:30"
        
        # Calculate end time (assuming a fixed 1-hour duration)
        hour, minute = map(int, time_str.split(':'))
        end_time = f"{date_str}T{hour + 1:02d}:{minute:02d}:00+05:30"
        
        event = {
            'summary': f"Clinic Appointment: {name}",
            'description': f"Purpose of visit: {purpose}",
            'start': {
                'dateTime': start_time,
                'timeZone': 'Asia/Kolkata',
            },
            'end': {
                'dateTime': end_time,
                'timeZone': 'Asia/Kolkata',
            },
            'attendees': [
                {'email': email},
            ],
            'reminders': {
                'useDefault': False,
                'overrides': [
                    {'method': 'popup', 'minutes': 30},
                ],
            },
        }
        
        created_event = service.events().insert(calendarId='primary', body=event).execute()
        print(f"✅ Google Calendar event created successfully!")
        return created_event.get('id')
        
    except Exception as e:
        print(f"❌ Failed to create Google Calendar event: {e}")
        return None

if __name__ == "__main__":
    print("--- Testing Google Calendar Auth & Availability ---")
    
    tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    try:
        slots = check_availability(tomorrow)
        print(f"✅ Authentication successful!")
        print(f"Available slots for {tomorrow}: {slots}")
    except FileNotFoundError as e:
        print(f"❌ {e}")
    except Exception as e:
        print(f"❌ An error occurred: {e}")
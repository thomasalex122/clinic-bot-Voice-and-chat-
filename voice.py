"""
voice.py — Voice I/O layer for the clinic agent.

STT : SpeechRecognition + Google Web Speech API  (free, no key needed)
TTS : edge-tts — Microsoft neural voices          (free, streams in-memory)
Play: pygame mixer                                (no temp files → no disk lag)
"""

import asyncio
import io
import sys

import speech_recognition as sr
import edge_tts
import pygame

# ── TTS Config ────────────────────────────────────────────────────────────────
# en-US-AriaNeural  → warm, natural female voice
# en-US-GuyNeural   → natural male voice
# Change VOICE to swap speakers.
VOICE             = "en-US-AriaNeural"
RATE              = "+5%"    # tiny speed-up feels more responsive
PITCH             = "+0Hz"

# ── STT Config ────────────────────────────────────────────────────────────────
LISTEN_TIMEOUT    = 10    # seconds to wait for speech to start
PHRASE_TIME_LIMIT = 20    # max seconds per utterance
AMBIENT_DURATION  = 0.4   # ambient-noise calibration window (shorter = faster)

# ─────────────────────────────────────────────────────────────────────────────
# INTERNAL: pygame init (once, lazily)
# ─────────────────────────────────────────────────────────────────────────────
_pygame_ready = False

def _init_pygame():
    global _pygame_ready
    if not _pygame_ready:
        # 24 kHz mono, 512-sample buffer → minimal playback latency
        pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512)
        _pygame_ready = True


# ─────────────────────────────────────────────────────────────────────────────
# INTERNAL: async edge-tts → raw MP3 bytes
# ─────────────────────────────────────────────────────────────────────────────
async def _tts_bytes(text: str) -> bytes:
    communicate = edge_tts.Communicate(text, voice=VOICE, rate=RATE, pitch=PITCH)
    chunks = []
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            chunks.append(chunk["data"])
    return b"".join(chunks)


# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC: speak
# ─────────────────────────────────────────────────────────────────────────────
def speak(text: str):
    """
    Convert *text* to speech with Microsoft neural TTS and play it.
    Blocks until the audio has finished playing.
    Always mirrors output to stdout so terminal logs stay readable.
    """
    print(f"\nAgent: {text}", flush=True)
    if not text.strip():
        return
    try:
        _init_pygame()
        audio_data = asyncio.run(_tts_bytes(text))
        audio_stream = io.BytesIO(audio_data)
        # pygame.mixer.music.load() accepts file-like objects (pygame ≥ 2.0)
        pygame.mixer.music.load(audio_stream, "mp3")
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            pygame.time.wait(30)
    except Exception as e:
        print(f"[Voice TTS Error: {e}]", file=sys.stderr)


# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC: listen
# ─────────────────────────────────────────────────────────────────────────────
_recognizer = sr.Recognizer()
_recognizer.energy_threshold         = 300
_recognizer.dynamic_energy_threshold = True
_recognizer.pause_threshold          = 1.4  # 1.4 s of silence = end of phrase (moderate)


def listen(prompt: str = "Listening…") -> str:
    """
    Capture one utterance from the microphone and return the transcribed text.
    Returns an empty string on silence, unintelligible audio, or network error.
    Prints '[Listening...]' so the user knows the mic is open.
    """
    print(f"\n[🎙  {prompt}]", flush=True)
    try:
        with sr.Microphone() as source:
            _recognizer.adjust_for_ambient_noise(source, duration=AMBIENT_DURATION)
            audio = _recognizer.listen(
                source,
                timeout=LISTEN_TIMEOUT,
                phrase_time_limit=PHRASE_TIME_LIMIT,
            )
        text = _recognizer.recognize_google(audio)
        print(f"Patient (heard): {text}", flush=True)
        return text

    except sr.WaitTimeoutError:
        print("[Voice: No speech detected — timed out]", file=sys.stderr)
        return ""
    except sr.UnknownValueError:
        print("[Voice: Could not understand audio]", file=sys.stderr)
        return ""
    except sr.RequestError as e:
        print(f"[Voice STT network error: {e}]", file=sys.stderr)
        return ""
    except Exception as e:
        print(f"[Voice Error: {e}]", file=sys.stderr)
        return ""

# Jmj
"""
Audio routing setup and teardown for Dhvani application.
On Windows with Voicemeeter, this primarily verifies devices are present.
"""

import sounddevice as sd
from .config import CAPTURE_DEVICE_CANDIDATES, TTS_DEVICE_CANDIDATES

def check_device_availability(candidates: list[str]) -> bool:
    """Check if any of the candidate devices are available."""
    try:
        devices = sd.query_devices()
        device_names = [d['name'] for d in devices]
        
        for candidate in candidates:
            for name in device_names:
                if candidate.lower() in name.lower():
                    print(f"Found audio device: {name}")
                    return True
        return False
    except Exception as e:
        print(f"Error querying audio devices: {e}")
        return False

def setup_audio_routing():
    """
    Verify Voicemeeter setup.
    Unlike PulseAudio, we don't create virtual devices programmatically.
    We just check if the user has Voicemeeter running/installed.
    """
    print("Checking audio routing configuration...")

    capture_found = check_device_availability(CAPTURE_DEVICE_CANDIDATES)
    if not capture_found:
        print("WARNING: Voicemeeter Output device not found. Audio capture may fail.")
        print(f"  Expected one of: {CAPTURE_DEVICE_CANDIDATES}")
        print("  Please ensure Voicemeeter Banana is installed and running.")

    tts_found = check_device_availability(TTS_DEVICE_CANDIDATES)
    if not tts_found:
        print("WARNING: Voicemeeter Aux Input device not found. TTS playback may fail.")
        print(f"  Expected one of: {TTS_DEVICE_CANDIDATES}")
    
    if capture_found and tts_found:
        print("Audio routing checks passed. Voicemeeter devices detected.")

def restore_audio_settings():
    """
    Restore original audio settings.
    No-op on Windows/Voicemeeter as we don't change system settings.
    """
    print("Audio settings cleanup (no-op on Windows).")

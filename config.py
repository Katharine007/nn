# Jmj
"""
Configuration and constants for Dhvani application.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# =============================================================================
# API Configuration
# =============================================================================

API_KEY = os.getenv("GROQ_API_KEY")
if not API_KEY:
    # Non-blocking warning for now to allow import
    print("WARNING: Missing GROQ_API_KEY in .env")

# =============================================================================
# Path Configuration
# =============================================================================

ROOT_DIR = Path(__file__).resolve().parent.parent

# =============================================================================
# Audio Device Configuration (Voicemeeter Banana)
# =============================================================================

VIRTUAL_TTS_DEVICE_NAME = "VoiceMeeter Aux Input (VB-Audio VoiceMeeter AUX VAIO)"
VIRTUAL_CAPTURE_DEVICE_NAME = "VoiceMeeter Output (VB-Audio VoiceMeeter VAIO)"

CAPTURE_DEVICE_CANDIDATES = [
    VIRTUAL_CAPTURE_DEVICE_NAME,
    "VoiceMeeter Output",
    "CABLE Output",
    "Microsoft Sound Mapper - Input" 
]

TTS_DEVICE_CANDIDATES = [
    VIRTUAL_TTS_DEVICE_NAME,
    "VoiceMeeter Aux Input",
    "CABLE Input",
    "Microsoft Sound Mapper - Output"
]

# =============================================================================
# VAD & Audio Pipeline Support
# =============================================================================

VAD_SAMPLE_RATE = 16000
VAD_FRAME_MS = 30      # 30ms frames
VAD_WINDOW_MS = 500    # 500ms sliding window
VAD_THRESHOLD = 0.5    # Confidence threshold

# Audio chunks per VAD frame (assuming 16kHz)
# 16000 * 0.030 = 480 samples
VAD_FRAME_SAMPLES = int(VAD_SAMPLE_RATE * VAD_FRAME_MS / 1000)

# Ring buffer size
# 16000 * 0.500 = 8000 samples
VAD_WINDOW_SAMPLES = int(VAD_SAMPLE_RATE * VAD_WINDOW_MS / 1000)

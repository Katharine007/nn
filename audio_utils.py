# Jmj
"""
Audio utilities for Dhvani application.
Handles device discovery, virtual capture, and audio playback.
"""

import os
import io
import wave
import time
import queue
import base64
import threading

import numpy as np
import sounddevice as sd

from .config import (
    CAPTURE_DEVICE_CANDIDATES,
    TTS_DEVICE_CANDIDATES
)


# =============================================================================
# Global State for Virtual Capture
# =============================================================================

virtual_capture_active = False
virtual_capture_queue = queue.Queue()
virtual_capture_thread = None
virtual_audio_buffer = []
websocket_clients = []
websocket_lock = threading.Lock()

# Global throttled logging for virtual capture callback
_last_virtual_rms_log_time = 0


# =============================================================================
# Device Discovery
# =============================================================================

from typing import Optional

def get_device_index(device_name: str) -> Optional[int]:
    """Get device index by name, returns None if not found."""
    try:
        devices = sd.query_devices()
        for i, device in enumerate(devices):
            # Check safely if name exists
            d_name = device.get('name', '') if isinstance(device, dict) else str(device)
            if device_name.lower() in d_name.lower():
                return i
    except Exception as e:
        print(f"Error querying devices: {e}")
    return None


def resolve_capture_device() -> tuple[Optional[int], Optional[str]]:
    """
    Determine capture device preference order and return (device_index, device_name).
    """
    for candidate in CAPTURE_DEVICE_CANDIDATES:
        idx = get_device_index(candidate)
        if idx is not None:
            print(f"Using capture device '{candidate}' (index {idx})")
            return idx, candidate

    if CAPTURE_DEVICE_CANDIDATES:
        print(
            f"Capture devices {CAPTURE_DEVICE_CANDIDATES} not detected; "
            f"attempting to use default input."
        )
    
    return None, None


def resolve_tts_device() -> tuple[Optional[int], Optional[str]]:
    """
    Determine TTS output device (Virtual Microphone Input) preference.
    """
    for candidate in TTS_DEVICE_CANDIDATES:
        idx = get_device_index(candidate)
        if idx is not None:
            return idx, candidate
    return None, None


# =============================================================================
# Audio Playback
# =============================================================================

def play_to_virtual_mic(pcm_data: bytes, sample_rate: int):
    """
    Play TTS audio to the virtual microphone (Voicemeeter Aux Input).
    """
    audio_np = np.frombuffer(pcm_data, dtype=np.int16)
    if audio_np.ndim > 1:
        audio_np = audio_np.mean(axis=1)
    audio_np = audio_np.astype(np.float32) / 32768.0

    sd.default.latency = (0.1, 0.2)
    # sd.default.blocksize = 2048 # Optional

    device_index, device_name = resolve_tts_device()

    print(f"Playing TTS to {device_name or 'Default'} at {sample_rate} Hz")

    try:
        if device_index is not None:
            sd.play(audio_np, samplerate=sample_rate, device=device_index)
        else:
            sd.play(audio_np, samplerate=sample_rate) # Play to default if not found
        sd.wait()
        print(f"TTS audio playback complete")
    except Exception as e:
        print(f"Error playing TTS: {e}")
        try:
            print(f"Available audio devices: {sd.query_devices()}")
        except:
            pass


# =============================================================================
# Virtual Capture Callback
# =============================================================================

def capture_from_virtual_mic_callback(indata, frames, time_info, status):
    """Audio capture callback for virtual microphone."""
    global virtual_capture_active, _last_virtual_rms_log_time

    if status:
        print(f"Audio capture status: {status}")
    if virtual_capture_active:
        # Calculate RMS for debug logging
        rms = np.sqrt(np.mean(indata[:, 0] ** 2))
        curr_time = time.time()

        if curr_time - _last_virtual_rms_log_time > 5.0:  # Throttled further
            print(f"DEBUG [Virtual Capture]: Audio RMS={rms:.6f}")
            _last_virtual_rms_log_time = curr_time

        # Early AGC to preserve precision for quiet signals
        if rms > 0 and rms < 0.03:
            gain = min(0.05 / rms, 300.0)
            indata = indata * gain

        # Safe convert to int16 with clipping to prevent wrap-around noise
        audio_clipped = np.clip(indata[:, 0], -1.0, 1.0)
        audio_int16 = (audio_clipped * 32767).astype(np.int16)
        audio_bytes = audio_int16.tobytes()
        virtual_capture_queue.put(audio_bytes)

        # Send to all WebSocket clients
        chunk_base64 = base64.b64encode(audio_bytes).decode('utf-8')
        with websocket_lock:
            for client in websocket_clients:
                try:
                    client['queue'].put_nowait(chunk_base64)
                except:
                    pass


# =============================================================================
# Capture Control Functions
# =============================================================================

def start_virtual_capture(sample_rate: int = 44100, channels: int = 1) -> dict:
    """Start capturing audio from the virtual microphone."""
    global virtual_capture_active, virtual_capture_thread, virtual_audio_buffer

    if virtual_capture_active:
        return {"status": "already_active"}

    virtual_capture_active = True
    virtual_audio_buffer = []

    def capture_thread():
        global virtual_capture_active, virtual_audio_buffer
        try:
            # Capture from configured virtual monitor
            device_index, resolved_device = resolve_capture_device()

            stream_kwargs = {
                'channels': channels,
                'samplerate': sample_rate,
                'dtype': 'float32',
                'callback': capture_from_virtual_mic_callback,
                'blocksize': 2048
            }

            if device_index is not None:
                stream_kwargs['device'] = device_index
                print(f"Starting capture on device index {device_index} ({resolved_device})")
            else:
                print("Starting capture on default input device")

            with sd.InputStream(**stream_kwargs) as stream:
                while virtual_capture_active:
                    try:
                        chunk = virtual_capture_queue.get(timeout=0.1)
                        virtual_audio_buffer.append(chunk)
                    except:
                        continue
        except Exception as e:
            print(f"Capture thread error: {e}")
            virtual_capture_active = False

    virtual_capture_thread = threading.Thread(target=capture_thread, daemon=True)
    virtual_capture_thread.start()
    time.sleep(0.2)

    return {"status": "started"} if virtual_capture_active else {"status": "error", "message": "Failed to start capture"}


def stop_virtual_capture() -> Optional[bytes]:
    """Stop capturing audio and return the captured data as WAV."""
    global virtual_capture_active, virtual_audio_buffer

    if not virtual_capture_active:
        return None

    virtual_capture_active = False
    time.sleep(0.3)

    if not virtual_audio_buffer:
        return None

    audio_data = b''.join(virtual_audio_buffer)

    # Write WAV file in memory
    wav_buffer = io.BytesIO()
    sample_rate = 48000 # Usually 44100 or 48000, ensure consistency if important
    with wave.open(wav_buffer, 'wb') as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(audio_data)

    wav_buffer.seek(0)
    virtual_audio_buffer = []
    return wav_buffer.read()


def add_websocket_client(client_info: dict):
    """Add a WebSocket client to receive audio chunks."""
    with websocket_lock:
        websocket_clients.append(client_info)


def remove_websocket_client(client_info: dict):
    """Remove a WebSocket client."""
    with websocket_lock:
        if client_info in websocket_clients:
            websocket_clients.remove(client_info)

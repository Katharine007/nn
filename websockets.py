# Jmj
"""
WebSocket handlers for Dhvani application.
"""

import json
import time
import base64
import asyncio
from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from core.audio_utils import (
    start_virtual_capture,
    stop_virtual_capture,
    add_websocket_client,
    remove_websocket_client,
)
from services.transcription import transcribe_pcm_stream
from services.translation import translate_to_target
from services.tts import generate_tts, tts_semaphore
from services.client_speech import (
    ensure_client_transcript_service,
    client_transcript_lock,
    client_transcript_subscribers,
)


async def websocket_audio_stream(websocket: WebSocket):
    """Audio stream WebSocket (for virtual capture)."""
    await websocket.accept()
    print(f"WebSocket connected: {websocket.client}")

    client_queue = asyncio.Queue()
    client_info = {'queue': client_queue}
    add_websocket_client(client_info)

    async def send_chunks():
        try:
            while True:
                chunk = await client_queue.get()
                await websocket.send_json({"type": "audio_chunk", "chunk": chunk})
        except Exception as e:
            print(f"Error sending chunk: {e}")

    send_task = asyncio.create_task(send_chunks())

    try:
        while True:
            data = await websocket.receive_text()
            if data == "start":
                result = start_virtual_capture()
                await websocket.send_json(result)
            elif data == "stop":
                audio_data = stop_virtual_capture()
                await asyncio.sleep(0.2)
                if audio_data:
                    audio_base64 = base64.b64encode(audio_data).decode('utf-8')
                    await websocket.send_json({"status": "stopped", "audio": audio_base64, "format": "wav"})
                else:
                    await websocket.send_json({"status": "stopped", "error": "No audio captured"})
                break
    except WebSocketDisconnect:
        print(f"WebSocket disconnected: {websocket.client}")
    finally:
        send_task.cancel()
        remove_websocket_client(client_info)
        try:
            await send_task
        except asyncio.CancelledError:
            pass
        print(f"WebSocket connection closed: {websocket.client}")


async def websocket_tel_asr(websocket: WebSocket):
    """Pseudo-streaming ASR for Tel user captured in the browser."""
    await websocket.accept()
    print(f"Tel ASR WebSocket connected: {websocket.client}")

    session = {
        "buffer": bytearray(),
        "last_transcript": "",
        "target_language": "ja",
        "sample_rate": 48000,
        "spoken_len": 0,
        "last_spoken_translation": "",
        "last_speak_ts": 0.0,
        "closing": False,
    }
    asr_interval = 1.5
    last_asr_ts = 0.0
    processing_lock = asyncio.Lock()

    async def safe_send(payload: dict):
        if websocket.application_state != WebSocketState.CONNECTED:
            return False
        try:
            await websocket.send_json(payload)
            return True
        except Exception as exc:
            print(f"Failed to send Tel ASR update: {exc}")
            return False

    async def speak_delta(translation: str, *, flush: bool = False):
        if not translation:
            return

        last_spoken = session.get("last_spoken_translation", "")
        
        common_len = 0
        min_len = min(len(last_spoken), len(translation))
        for i in range(min_len):
            if last_spoken[i] != translation[i]:
                break
            common_len = i + 1
            
        is_rewritten = common_len < len(last_spoken)
        
        if is_rewritten:
            if not flush:
                session["last_spoken_translation"] = translation
                session["last_speak_ts"] = time.monotonic() 
                return
            else:
                new_segment = translation.strip()
                session["last_spoken_translation"] = translation
                session["last_speak_ts"] = time.monotonic()
                
                if new_segment:
                    try:
                        async with tts_semaphore:
                            await asyncio.get_running_loop().run_in_executor(
                                None, lambda: generate_tts(new_segment, language=session["target_language"])
                            )
                    except Exception as exc:
                        print(f"Tel ASR incremental TTS error (rewrite flush): {exc}")
                return

        new_segment = translation[common_len:].strip()
        now = time.monotonic()
        min_gap = 0.8
        
        if not flush and (now - session.get("last_speak_ts", 0.0)) < min_gap:
             return

        if not new_segment:
             session["last_spoken_translation"] = translation
             return
             
        if len(new_segment) < 3 and not flush:
            return

        session["last_spoken_translation"] = translation
        session["last_speak_ts"] = now
        
        try:
            async with tts_semaphore:
                await asyncio.get_running_loop().run_in_executor(
                    None, lambda: generate_tts(new_segment, language=session["target_language"])
                )
        except Exception as exc:
            print(f"Tel ASR incremental TTS error: {exc}")

    async def run_asr(flush: bool = False):
        nonlocal last_asr_ts
        now = time.monotonic()
        if not flush and (now - last_asr_ts) < asr_interval:
            return
        last_asr_ts = now

        async with processing_lock:
            if (session["closing"] and not flush) or websocket.application_state != WebSocketState.CONNECTED:
                return

            pcm_bytes = bytes(session["buffer"])
            if not flush and len(pcm_bytes) < 64000:
                return

            try:
                transcript = await asyncio.get_running_loop().run_in_executor(
                    None, lambda: transcribe_pcm_stream(pcm_bytes, session["sample_rate"])
                )
            except Exception as exc:
                print(f"Tel ASR transcription error: {exc}")
                return

            if not transcript:
                return
            if not flush and transcript == session["last_transcript"]:
                return

            session["last_transcript"] = transcript
            translation = translate_to_target(transcript, session["target_language"])
            message_type = "final" if flush else "partial"

            if not flush:
                await speak_delta(translation, flush=False)

            await safe_send(
                {
                    "type": message_type,
                    "transcription": transcript,
                    "translation": translation,
                    "language": session["target_language"],
                }
            )

            if flush and translation:
                await speak_delta(translation, flush=True)

    try:
        while True:
            message = await websocket.receive()
            if "bytes" in message and message["bytes"] is not None:
                session["buffer"].extend(message["bytes"])
                await run_asr()
            elif "text" in message and message["text"] is not None:
                try:
                    data = json.loads(message["text"])
                except Exception:
                    continue
                msg_type = data.get("type")
                if msg_type == "start":
                    session["target_language"] = data.get("targetLanguage", "ja")
                    session["sample_rate"] = int(data.get("sampleRate", 48000))
                    session["buffer"].clear()
                    session["last_transcript"] = ""
                    await safe_send({"status": "ready"})
                elif msg_type == "stop":
                    session["closing"] = True
                    await run_asr(flush=True)
                    await asyncio.sleep(0.5)
                    await safe_send({"status": "stopped"})
                    break
    except WebSocketDisconnect:
        print(f"Tel ASR WebSocket disconnected: {websocket.client}")
    finally:
        session["closing"] = True
        try:
            if websocket.application_state == WebSocketState.CONNECTED:
                await websocket.close()
        except Exception:
            pass
        print(f"Tel ASR WebSocket closed: {websocket.client}")


async def websocket_client_transcripts(websocket: WebSocket):
    """WebSocket endpoint for real-time client transcript streaming."""
    await websocket.accept()
    print(f"Client transcript WebSocket connected: {websocket.client}")

    service = ensure_client_transcript_service()

    client_queue = asyncio.Queue()
    loop = asyncio.get_event_loop()
    client_info = {'queue': client_queue, 'loop': loop}

    with client_transcript_lock:
        client_transcript_subscribers.append(client_info)

    async def send_transcripts():
        try:
            while True:
                payload = await client_queue.get()
                await websocket.send_json(payload)
        except Exception as e:
            print(f"Error sending transcript: {e}")

    send_task = asyncio.create_task(send_transcripts())

    try:
        while True:
            try:
                message = await websocket.receive_text()
                data = json.loads(message)
                if data.get("action") == "start":
                    print("Received remote START command for Client Speech Service")
                    service.reset()
                    if not service.active:
                         service.start()
                elif data.get("action") == "stop":
                     print("Received remote STOP command for Client Speech Service")
                     service.stop()
            except json.JSONDecodeError:
                 pass
            except WebSocketDisconnect:
                break
            except Exception as e:
                print(f"WS Error: {e}")
                break
    except WebSocketDisconnect:
        print(f"Client transcript WebSocket disconnected: {websocket.client}")
    finally:
        send_task.cancel()
        with client_transcript_lock:
            if client_info in client_transcript_subscribers:
                client_transcript_subscribers.remove(client_info)
        try:
            await send_task
        except asyncio.CancelledError:
            pass
        print(f"Client transcript WebSocket connection closed: {websocket.client}")

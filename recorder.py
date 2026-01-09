#!/usr/bin/env python3
# jarvis_assistant.py

import os
import time
import json
import queue
import threading
from datetime import datetime
from typing import List, Dict, Optional

import requests
import speech_recognition as sr
import pyttsx3
from dotenv import load_dotenv
import sqlite3

# =========================
# Configuration & Constants
# =========================

load_dotenv()

API_BASE_URL = os.getenv("API_BASE_URL", "").strip()  # e.g., https://your-render-app.onrender.com
API_KEY = os.getenv("API_KEY", "").strip()            # optional if you secure your API
WAKE_WORDS = ["recorder", "recorda"]                  # add variants for accent tolerance
ASSISTANT_NAME = "Jarvis"
VOICE_RATE = int(os.getenv("VOICE_RATE", "170"))      # adjust for pacing
VOICE_VOLUME = float(os.getenv("VOICE_VOLUME", "1.0"))
VOICE_ID = os.getenv("VOICE_ID", "")                  # optional: set a specific voice id

LOCAL_DB = os.getenv("LOCAL_DB", "jarvis_cache.db")

# =========================
# TTS (Text-to-Speech)
# =========================

tts = pyttsx3.init()
tts.setProperty("rate", VOICE_RATE)
tts.setProperty("volume", VOICE_VOLUME)
if VOICE_ID:
    try:
        tts.setProperty("voice", VOICE_ID)
    except Exception:
        pass  # fallback to default voice

def speak(text: str):
    """Cinematic voice output."""
    tts.say(text)
    tts.runAndWait()

# =========================
# Speech Recognition Setup
# =========================

recognizer = sr.Recognizer()
recognizer.dynamic_energy_threshold = True
recognizer.pause_threshold = 0.8
recognizer.non_speaking_duration = 0.5

def calibrate_microphone(seconds: float = 1.0):
    """Calibrate for ambient noise to reduce false triggers."""
    with sr.Microphone() as source:
        recognizer.adjust_for_ambient_noise(source, duration=seconds)

def listen_once(timeout: Optional[float] = None, phrase_time_limit: Optional[float] = None) -> str:
    """Listen for a single phrase and return recognized text (lowercased)."""
    with sr.Microphone() as source:
        audio = recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
    try:
        text = recognizer.recognize_google(audio).lower()
        return text
    except sr.UnknownValueError:
        return ""
    except sr.RequestError:
        # If Google API fails, return empty; you can swap to Vosk for offline later
        return ""

# =========================
# Local Cache (SQLite)
# =========================

def init_local_db():
    conn = sqlite3.connect(LOCAL_DB)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            tag TEXT,
            created_at TEXT NOT NULL,
            synced INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    conn.close()

def cache_note(text: str, tag: Optional[str] = None, synced: int = 0):
    conn = sqlite3.connect(LOCAL_DB)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO notes (text, tag, created_at, synced) VALUES (?, ?, ?, ?)",
        (text, tag, datetime.utcnow().isoformat(), synced)
    )
    conn.commit()
    conn.close()

def get_cached_notes() -> List[Dict]:
    conn = sqlite3.connect(LOCAL_DB)
    cur = conn.cursor()
    cur.execute("SELECT id, text, tag, created_at, synced FROM notes ORDER BY id ASC")
    rows = cur.fetchall()
    conn.close()
    return [
        {"id": r[0], "text": r[1], "tag": r[2], "created_at": r[3], "synced": r[4]}
    for r in rows
    ]

def delete_cached_note(note_id: int):
    conn = sqlite3.connect(LOCAL_DB)
    cur = conn.cursor()
    cur.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    conn.commit()
    conn.close()

def mark_note_synced(note_id: int):
    conn = sqlite3.connect(LOCAL_DB)
    cur = conn.cursor()
    cur.execute("UPDATE notes SET synced = 1 WHERE id = ?", (note_id,))
    conn.commit()
    conn.close()

# =========================
# Remote Sync (Render API)
# =========================

def api_headers():
    headers = {"Content-Type": "application/json"}
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"
    return headers

def api_available() -> bool:
    if not API_BASE_URL:
        return False
    try:
        r = requests.get(f"{API_BASE_URL}/health", timeout=5)
        return r.status_code == 200
    except Exception:
        return False

def push_note_remote(text: str, tag: Optional[str] = None) -> Optional[Dict]:
    if not API_BASE_URL:
        return None
    payload = {"text": text, "tag": tag}
    try:
        r = requests.post(f"{API_BASE_URL}/notes", headers=api_headers(), json=payload, timeout=10)
        if r.status_code == 201:
            return r.json()
        return None
    except Exception:
        return None

def fetch_notes_remote() -> List[Dict]:
    if not API_BASE_URL:
        return []
    try:
        r = requests.get(f"{API_BASE_URL}/notes", headers=api_headers(), timeout=10)
        if r.status_code == 200:
            return r.json()
        return []
    except Exception:
        return []

def delete_note_remote(note_id: str) -> bool:
    if not API_BASE_URL:
        return False
    try:
        r = requests.delete(f"{API_BASE_URL}/notes/{note_id}", headers=api_headers(), timeout=10)
        return r.status_code == 200
    except Exception:
        return False

def sync_local_to_remote():
    """Push unsynced local notes to remote archive."""
    if not api_available():
        return
    cached = get_cached_notes()
    for note in cached:
        if note["synced"] == 0:
            res = push_note_remote(note["text"], note["tag"])
            if res:
                mark_note_synced(note["id"])

def sync_remote_to_local():
    """Pull remote notes and ensure local cache contains them."""
    if not api_available():
        return
    remote_notes = fetch_notes_remote()
    local = get_cached_notes()
    local_texts = {(n["text"], n["tag"], n["created_at"]) for n in local}
    # naive merge: if remote text not in local_texts, add it as synced
    for rn in remote_notes:
        key = (rn.get("text", ""), rn.get("tag", None), rn.get("created_at", ""))
        if key not in local_texts:
            cache_note(rn.get("text", ""), rn.get("tag", None), synced=1)

# =========================
# Assistant Logic
# =========================

def summarize_text(text: str, max_sentences: int = 3) -> str:
    """Simple heuristic summarizer: split by sentences and take first few."""
    sentences = [s.strip() for s in text.replace("\n", " ").split(".") if s.strip()]
    summary = ". ".join(sentences[:max_sentences])
    return summary + ("." if summary and not summary.endswith(".") else "")

def parse_tag_from_command(cmd: str) -> Optional[str]:
    """
    Extract tag from commands like:
    'take a note for trading bot project' -> tag='trading bot project'
    """
    if "for " in cmd:
        idx = cmd.find("for ")
        tag = cmd[idx + 4:].strip()
        return tag if tag else None
    return None

def take_note_flow(initial_tag: Optional[str] = None):
    speak("Ready when you are, sir.")
    collected = []
    while True:
        phrase = listen_once(phrase_time_limit=8)
        if not phrase:
            continue
        if "that's all" in phrase or "that is all" in phrase:
            break
        collected.append(phrase)
    note_text = " ".join(collected).strip()
    if not note_text:
        speak("No content detected. Nothing archived.")
        return

    # Cache locally first
    cache_note(note_text, initial_tag, synced=0)

    # Attempt remote sync
    if api_available():
        res = push_note_remote(note_text, initial_tag)
        if res:
            # mark latest unsynced as synced
            local_notes = get_cached_notes()
            if local_notes:
                mark_note_synced(local_notes[-1]["id"])
            speak("Entry archived. Unified archive synchronized.")
        else:
            speak("Entry archived locally. Remote archive unreachable at the moment.")
    else:
        speak("Entry archived locally. I will synchronize when connection is restored.")

def read_notes_flow(filter_tag: Optional[str] = None):
    # Sync remote to local first
    sync_remote_to_local()
    notes = get_cached_notes()
    if filter_tag:
        notes = [n for n in notes if (n["tag"] or "").lower() == filter_tag.lower()]
    if not notes:
        speak("No entries found in the archive.")
        return
    speak("Accessing archives...")
    for i, n in enumerate(notes, start=1):
        prefix = f"Note {i}"
        if n["tag"]:
            prefix += f" in {n['tag']}"
        speak(f"{prefix}: {n['text']}")

def delete_last_note_flow():
    notes = get_cached_notes()
    if not notes:
        speak("No entries to delete.")
        return
    last = notes[-1]
    # Try remote delete if synced and remote has an ID mapping (optional)
    # If your API returns IDs and you store them locally, you can delete remotely too.
    delete_cached_note(last["id"])
    speak("Last entry removed from the archive.")

def summarize_today_flow():
    # naive: summarize all notes created today
    today = datetime.utcnow().date().isoformat()
    notes = get_cached_notes()
    today_notes = [n for n in notes if (n["created_at"] or "").startswith(today)]
    if not today_notes:
        speak("No entries found for today.")
        return
    combined = " ".join(n["text"] for n in today_notes)
    summary = summarize_text(combined, max_sentences=5)
    speak("Compiling today's briefing...")
    speak(summary if summary else "No content to summarize.")

def calculator_flow(command: str):
    # very simple: extract numbers and operator words
    # e.g., "calculate 17 times 42"
    ops = {
        "plus": "+", "add": "+",
        "minus": "-", "subtract": "-",
        "times": "*", "multiply": "*",
        "divided by": "/", "divide": "/"
    }
    expr = command.replace("calculate", "").strip()
    for k, sym in ops.items():
        expr = expr.replace(k, sym)
    # keep digits, dots, operators, spaces
    safe = "".join(ch for ch in expr if ch.isdigit() or ch in "+-*/. ")
    try:
        result = eval(safe)
        speak(f"The result is {result}.")
    except Exception:
        speak("I couldn't compute that expression, sir.")

def timer_flow(command: str):
    # "set a timer for 10 minutes" or "set a timer for 30 seconds"
    units = {"second": 1, "seconds": 1, "minute": 60, "minutes": 60}
    words = command.split()
    duration = 0
    for i, w in enumerate(words):
        if w.isdigit():
            val = int(w)
            if i + 1 < len(words) and words[i + 1] in units:
                duration = val * units[words[i + 1]]
                break
    if duration <= 0:
        speak("Please specify a valid duration, sir.")
        return

    def timer_thread():
        time.sleep(duration)
        speak("Timer complete.")

    speak("Timer set.")
    threading.Thread(target=timer_thread, daemon=True).start()

def handle_command(cmd: str):
    """Route commands after wake word."""
    if not cmd:
        return

    # Notes: take, read, delete, summarize
    if "take a note" in cmd:
        tag = parse_tag_from_command(cmd)
        take_note_flow(tag)
        return

    if "read my notes" in cmd or "read notes" in cmd:
        tag = parse_tag_from_command(cmd)
        read_notes_flow(tag)
        return

    if "delete last note" in cmd:
        delete_last_note_flow()
        return

    if "summarize today" in cmd or "daily digest" in cmd:
        summarize_today_flow()
        return

    # Utilities: calculator, timer
    if "calculate" in cmd:
        calculator_flow(cmd)
        return

    if "set a timer" in cmd:
        timer_flow(cmd)
        return

    # Sync commands
    if "sync archive" in cmd or "synchronize archive" in cmd:
        speak("Synchronizing archives across all systems...")
        sync_local_to_remote()
        sync_remote_to_local()
        speak("Unified archive synchronized.")
        return

    # Exit
    if "exit" in cmd or "shutdown" in cmd or "go dark" in cmd:
        speak("System going dark. Until next time.")
        raise SystemExit

    # Fallback
    speak("Command not recognized, sir. You may say: take a note, read notes, delete last note, summarize today, calculate, set a timer, or synchronize archive.")

def main():
    init_local_db()
    calibrate_microphone(1.0)
    speak(f"{ASSISTANT_NAME} online. Awaiting instructions.")
    while True:
        # Passive listening for wake word
        phrase = listen_once(phrase_time_limit=5)
        if not phrase:
            continue
        if any(w in phrase for w in WAKE_WORDS):
            speak("Yes, sir?")
            # Await command
            cmd = listen_once(phrase_time_limit=7)
            handle_command(cmd)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        speak("System going dark. Until next time.")
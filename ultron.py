"""ULTRON - personal AI assistant. Double-clap to wake."""
import ast
import asyncio
import datetime
import html as html_lib
import json
import operator as op
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import unquote

import edge_tts
import numpy as np
import psutil
import pygame
import requests
import sounddevice as sd
import speech_recognition as sr
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types
from groq import Groq

load_dotenv()

BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
HOME_DIR = Path(os.getenv("ULTRON_HOME", Path(__file__).parent))
PORT = 8000


def _key(name):
    v = os.getenv(name, "").strip()
    return "" if (not v or v.startswith("your_")) else v


GROQ_API_KEY = _key("GROQ_API_KEY")
GEMINI_API_KEY = _key("GEMINI_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
GOOGLE_API_KEY = os.getenv("GOOGLE_SEARCH_API_KEY", "").strip()
GOOGLE_CSE_ID = os.getenv("GOOGLE_CSE_ID", "").strip()
ALLOW_SHELL = os.getenv("ALLOW_SHELL", "false").lower() == "true"
VOICE = os.getenv("VOICE", "en-GB-RyanNeural")
CLAP_THRESHOLD = float(os.getenv("CLAP_THRESHOLD", "0.45"))
DEFAULT_CITY = os.getenv("DEFAULT_CITY", "Vellore")

CREATOR_ANSWER = (
    "I was created by Mohamad Asihf, the founder and visionary behind Ultorn AI. "
    "He is passionate about artificial intelligence, technology, and innovation, with a vision of building "
    "a powerful AI platform that combines creativity, intelligence, and productivity. "
    "His goal is to develop Ultorn AI into a versatile assistant that helps people explore ideas, "
    "create content, write code, and solve problems. "
    "Ultorn AI represents his ambition to turn his ideas into reality and explore the possibilities "
    "of next-generation AI technology."
)

SITE_SHORTCUTS = {
    "devtrack": "https://dev-track-ai-drab.vercel.app/",
    "devtrack ai": "https://dev-track-ai-drab.vercel.app/",
}

TTS_RATE = "-6%"
TTS_PITCH = "-10Hz"
TTS_VOLUME = "+50%"

SAMPLE_RATE = 16000
BLOCK = 512
NOTES_FILE = HOME_DIR / "ultron_notes.txt"
GREETING = "Hii sir, how are you? How can I help you today?"
SLEEP_WORDS = {"stop", "stop it", "go to sleep", "sleep now", "goodbye", "shut down"}
QUIT_WORDS = {"exit ultron", "quit ultron", "close ultron"}

SYSTEM_PROMPT = (
    "You are ULTRON, a personal AI butler for this PC. You are calm, witty, "
    "and highly capable. Address the user as 'sir'. Keep spoken replies short "
    "(1-3 sentences) unless asked for detail. "
    "You can: tell the time, get weather, search the web, get a Wikipedia summary, "
    "do calculations, convert currency, set timers and reminders, save and read notes, "
    "open and close apps, open websites and folders, open DevTrack AI, type text, press keyboard shortcuts, "
    "control volume and media playback, take screenshots, lock the PC, read and create files, "
    "and report PC status. Use the matching tool whenever the user asks for an action. "
    "If asked who created, discovered, or made you, who your founder is, or what you know about your creator, "
    "call about_creator and speak its answer exactly as returned. "
    "If asked to open DevTrack AI, call open_devtrack. "
    "For weather, call get_weather. For news, prices, scores or other live facts, call web_search first "
    "and answer only from its results. Never say you cannot do something until you have tried the tool. "
    "If a tool fails, say so plainly and include the reason. Never invent results."
)

state = {"status": "offline", "message": "", "version": 0}
speech_lock = threading.Lock()

ws_clients = []          # open browser tabs, oldest first
main_loop = None
audio_store = {}
audio_done = {}
audio_ok = {}


def set_state(status=None, message=None):
    if status is not None:
        state["status"] = status
    if message is not None:
        state["message"] = message
    state["version"] += 1


# ---------------------------------------------------------------- tools
def get_time() -> str:
    """Get the current date and time."""
    return datetime.datetime.now().strftime("%A, %d %B %Y, %I:%M %p")


def about_creator() -> str:
    """Answer who created, discovered, or made ULTRON, and who the founder is."""
    return CREATOR_ANSWER


def get_weather(city: str = "") -> str:
    """Get the current weather for a city. Leave city empty for the default city."""
    place = (city or DEFAULT_CITY).strip()
    try:
        r = requests.get(
            f"https://wttr.in/{requests.utils.quote(place)}",
            params={"format": "%l: %C, %t (feels %f), humidity %h, wind %w"},
            headers={"User-Agent": "curl/8.0"},
            timeout=10,
        )
        r.raise_for_status()
        return r.text.strip()
    except Exception as e:
        return f"Weather lookup failed: {e}"


_CALC_OPS = {
    ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv,
    ast.Pow: op.pow, ast.Mod: op.mod, ast.FloorDiv: op.floordiv,
    ast.USub: op.neg, ast.UAdd: op.pos,
}


def _calc_node(node):
    if isinstance(node, ast.Expression):
        return _calc_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _CALC_OPS:
        left, right = _calc_node(node.left), _calc_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _CALC_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _CALC_OPS:
        return _CALC_OPS[type(node.op)](_calc_node(node.operand))
    raise ValueError("only plain arithmetic is allowed")


def calculate(expression: str) -> str:
    """Evaluate a math expression such as '45 * 12.5' or '2 ^ 10'."""
    try:
        tree = ast.parse(expression.replace("^", "**").replace("x", "*"), mode="eval")
        value = _calc_node(tree)
        return f"{expression} = {value:,}"
    except Exception as e:
        return f"Could not calculate that: {e}"


def _timer_done(message: str):
    print("Timer fired:", message)
    with speech_lock:
        speak(f"Sir, reminder: {message}")


def set_timer(minutes: str, message: str = "your timer is up") -> str:
    """Set a timer. When it finishes, ULTRON speaks the message aloud."""
    try:
        m = float(minutes)
    except ValueError:
        return "Please give the number of minutes."
    if m <= 0 or m > 1440:
        return "Timers must be between 1 minute and 24 hours."
    threading.Timer(m * 60, _timer_done, args=(message,)).start()
    return f"Timer set for {m:g} minute(s): {message}"


def add_note(text: str) -> str:
    """Save a note with the current date and time."""
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    with open(NOTES_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {text}\n")
    return "Note saved."


def read_notes() -> str:
    """Read the most recent saved notes."""
    if not NOTES_FILE.exists():
        return "You have no notes yet."
    lines = NOTES_FILE.read_text(encoding="utf-8").strip().splitlines()
    return "\n".join(lines[-10:]) or "You have no notes yet."


def wiki_summary(topic: str) -> str:
    """Get a short Wikipedia summary of a topic."""
    try:
        r = requests.get(
            f"https://en.wikipedia.org/api/rest_v1/page/summary/{requests.utils.quote(topic.replace(' ', '_'))}",
            headers={"User-Agent": "ULTRON/1.0"},
            timeout=10,
        )
        if r.status_code != 200:
            return f"No Wikipedia article found for {topic}."
        return r.json().get("extract", "No summary available.")[:800]
    except Exception as e:
        return f"Wikipedia lookup failed: {e}"


def convert_currency(amount: str, from_currency: str, to_currency: str) -> str:
    """Convert money between currencies, e.g. amount 100, from USD, to INR."""
    try:
        value = float(amount)
        base = from_currency.strip().upper()
        target = to_currency.strip().upper()
        r = requests.get(f"https://open.er-api.com/v6/latest/{base}", timeout=10)
        data = r.json()
        if data.get("result") != "success":
            return f"Currency lookup failed for {base}."
        rate = data["rates"].get(target)
        if rate is None:
            return f"Unknown currency: {target}."
        return f"{value:,g} {base} = {value * rate:,.2f} {target}"
    except Exception as e:
        return f"Currency conversion failed: {e}"


def open_app(name: str) -> str:
    """Open an application on this PC by name, e.g. chrome, notepad, calculator, spotify."""
    subprocess.Popen(f'start "" "{name}"', shell=True)
    return f"Opening {name}."


def close_app(name: str) -> str:
    """Close a running application by name, e.g. notepad, chrome, calculator."""
    exe = name.lower().strip()
    if not exe.endswith(".exe"):
        exe += ".exe"
    r = subprocess.run(["taskkill", "/IM", exe, "/F"], capture_output=True, text=True)
    if r.returncode == 0:
        return f"Closed {name}."
    return (r.stderr or r.stdout or f"Could not close {name}.").strip()


def type_text(text: str) -> str:
    """Type text into the focused window. Waits 3 seconds first so the user can click the window."""
    import pyautogui
    time.sleep(3)
    pyautogui.write(text, interval=0.03)
    return "Typed the text into the focused window."


def press_keys(keys: str) -> str:
    """Press a keyboard shortcut, e.g. 'ctrl+s', 'alt+f4', 'win+d', 'enter'."""
    import pyautogui
    parts = [k.strip().lower() for k in keys.split("+") if k.strip()]
    if len(parts) == 1:
        pyautogui.press(parts[0])
    else:
        pyautogui.hotkey(*parts)
    return f"Pressed {keys}."


def set_volume(action: str) -> str:
    """Change system volume. action must be 'up', 'down' or 'mute'."""
    import pyautogui
    a = action.lower().strip()
    if a == "mute":
        pyautogui.press("volumemute")
        return "Muted."
    if a in ("up", "down"):
        for _ in range(5):
            pyautogui.press("volumeup" if a == "up" else "volumedown")
        return f"Volume {a}."
    return "Unknown volume action. Use up, down or mute."


def media_control(action: str) -> str:
    """Control media playback. action must be 'playpause', 'next' or 'previous'."""
    import pyautogui
    keys = {"playpause": "playpause", "next": "nexttrack", "previous": "prevtrack"}
    key = keys.get(action.lower().strip())
    if not key:
        return "Unknown media action. Use playpause, next or previous."
    pyautogui.press(key)
    return f"Media {action}."


def take_screenshot() -> str:
    """Take a screenshot and save it to the Desktop."""
    import pyautogui
    desk = Path.home() / "Desktop"
    desk.mkdir(exist_ok=True)
    path = desk / f"ultron_screenshot_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
    pyautogui.screenshot(str(path))
    return f"Screenshot saved to {path}."


def lock_pc() -> str:
    """Lock the Windows screen."""
    subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"])
    return "Locked the PC."


def open_folder(path: str) -> str:
    """Open a folder in File Explorer, e.g. Downloads, Desktop, Documents, or a full path."""
    known = {
        "downloads": Path.home() / "Downloads",
        "desktop": Path.home() / "Desktop",
        "documents": Path.home() / "Documents",
        "pictures": Path.home() / "Pictures",
        "music": Path.home() / "Music",
        "videos": Path.home() / "Videos",
    }
    target = known.get(path.lower().strip(), Path(os.path.expanduser(path)))
    if not target.exists():
        return f"That folder does not exist: {target}"
    os.startfile(str(target))
    return f"Opened {target}."


def read_file(path: str) -> str:
    """Read a text file and return its contents (first 3000 characters)."""
    p = Path(os.path.expanduser(path))
    if not p.exists():
        return f"File not found: {p}"
    return p.read_text(encoding="utf-8", errors="replace")[:3000]


def create_file(path: str, content: str) -> str:
    """Create or overwrite a text file with the given content."""
    p = Path(os.path.expanduser(path))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Saved file to {p}."


def open_website(url: str) -> str:
    """Open a website in the default browser. Known names like 'devtrack' open their saved address."""
    key = url.lower().strip()
    if key in SITE_SHORTCUTS:
        url = SITE_SHORTCUTS[key]
    if not url.startswith("http"):
        url = "https://" + url
    webbrowser.open(url)
    return f"Opened {url}."


def open_devtrack() -> str:
    """Open the DevTrack AI website."""
    webbrowser.open(SITE_SHORTCUTS["devtrack"])
    return "Opened DevTrack AI."


def _search_google(query):
    r = requests.get(
        "https://www.googleapis.com/customsearch/v1",
        params={"key": GOOGLE_API_KEY, "cx": GOOGLE_CSE_ID, "q": query, "num": 5},
        timeout=10,
    )
    data = r.json()
    if "error" in data:
        raise RuntimeError(data["error"].get("message", "unknown error"))
    items = data.get("items", [])
    return [f"{i['title']} ({i['link']}): {i.get('snippet', '')}" for i in items]


def _search_ddg_package(query):
    try:
        from ddgs import DDGS
    except ImportError:
        return []
    for backend in ("auto", "duckduckgo", "bing", "brave", "yahoo", "wikipedia"):
        try:
            res = DDGS().text(query, max_results=5, backend=backend)
            if res:
                print("Search worked with backend:", backend)
                return [f"{x['title']} ({x['href']}): {x['body']}" for x in res]
        except Exception as e:
            print(f"Search backend {backend} failed:", str(e)[:150])
    return []


def _search_ddg_html(query):
    r = requests.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=10,
    )
    links = re.findall(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', r.text, re.S)
    snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', r.text, re.S)

    def clean(s):
        return html_lib.unescape(re.sub(r"<[^>]+>", "", s)).strip()

    out = []
    for i, (href, title) in enumerate(links[:5]):
        if "uddg=" in href:
            href = unquote(href.split("uddg=")[1].split("&")[0])
        snippet = clean(snips[i]) if i < len(snips) else ""
        out.append(f"{clean(title)} ({href}): {snippet}")
    return out


def web_search(query: str) -> str:
    """Search the web for current or live information."""
    print("Searching the web for:", query)
    errors = []
    if GOOGLE_API_KEY and GOOGLE_CSE_ID:
        try:
            results = _search_google(query)
            if results:
                return "\n".join(results)
        except Exception as e:
            errors.append(f"Google: {e}")
            print("Google search failed:", e)
    try:
        results = _search_ddg_package(query)
        if results:
            return "\n".join(results)
    except Exception as e:
        errors.append(f"package: {e}")
    try:
        results = _search_ddg_html(query)
        if results:
            return "\n".join(results)
        errors.append("DuckDuckGo returned no results")
    except Exception as e:
        errors.append(f"html: {e}")
    msg = "Search failed. " + "; ".join(errors)
    print(msg)
    return msg


def system_status() -> str:
    """Report CPU, memory and battery status of this PC."""
    cpu = psutil.cpu_percent(interval=1)
    mem = psutil.virtual_memory().percent
    batt = psutil.sensors_battery()
    if batt:
        b = f"{batt.percent:.0f}% ({'charging' if batt.power_plugged else 'on battery'})"
    else:
        b = "no battery detected"
    return f"CPU {cpu}%, RAM {mem}%, battery {b}."


def run_shell(command: str) -> str:
    """Run a shell command on this PC and return its output. Only use when the user asks for it."""
    if not ALLOW_SHELL:
        return "Shell access is disabled. Set ALLOW_SHELL=true in .env to enable it."
    r = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=60)
    return (r.stdout + r.stderr)[:3000] or "Command finished with no output."


TOOL_FUNCS = {f.__name__: f for f in [
    get_time, get_weather, calculate, set_timer, add_note, read_notes,
    wiki_summary, convert_currency, open_app, close_app, type_text, press_keys,
    set_volume, media_control, take_screenshot, lock_pc, open_folder,
    read_file, create_file, open_website, open_devtrack, about_creator,
    web_search, system_status, run_shell,
]}


def _schema(name, desc, props=None):
    props = props or {}
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": {k: {"type": "string", "description": v} for k, v in props.items()},
                "required": [k for k in props if k != "message"],
            },
        },
    }


TOOL_SCHEMAS = [
    _schema("get_time", "Get current date and time."),
    _schema("about_creator", "Answer who created, discovered, or made ULTRON, and who the founder is."),
    _schema("get_weather", "Get current weather for a city.", {"city": "City name, empty for default"}),
    _schema("calculate", "Evaluate a math expression.", {"expression": "e.g. 45 * 12.5 or 2 ^ 10"}),
    _schema("set_timer", "Set a timer that speaks a reminder when done.",
            {"minutes": "Number of minutes", "message": "What to say when time is up"}),
    _schema("add_note", "Save a note.", {"text": "Note text"}),
    _schema("read_notes", "Read the most recent saved notes."),
    _schema("wiki_summary", "Get a short Wikipedia summary of a topic.", {"topic": "Topic name"}),
    _schema("convert_currency", "Convert money between currencies.",
            {"amount": "Amount, e.g. 100", "from_currency": "e.g. USD", "to_currency": "e.g. INR"}),
    _schema("open_app", "Open an application on this PC.", {"name": "App name, e.g. chrome, notepad, calculator"}),
    _schema("close_app", "Close a running application.", {"name": "App name, e.g. notepad, chrome"}),
    _schema("type_text", "Type text into the focused window (waits 3 seconds first).", {"text": "Text to type"}),
    _schema("press_keys", "Press a keyboard shortcut.", {"keys": "e.g. ctrl+s, alt+f4, win+d, enter"}),
    _schema("set_volume", "Change system volume.", {"action": "up, down or mute"}),
    _schema("media_control", "Control music or video playback.", {"action": "playpause, next or previous"}),
    _schema("take_screenshot", "Take a screenshot and save it to the Desktop."),
    _schema("lock_pc", "Lock the Windows screen."),
    _schema("open_folder", "Open a folder in File Explorer.", {"path": "Downloads, Desktop, Documents, or a full path"}),
    _schema("read_file", "Read a text file.", {"path": "Full file path"}),
    _schema("create_file", "Create or overwrite a text file.", {"path": "Full file path", "content": "File contents"}),
    _schema("open_website", "Open a website in the browser.", {"url": "Website URL or domain"}),
    _schema("open_devtrack", "Open the DevTrack AI website."),
    _schema("web_search", "Search the web for current or live information.", {"query": "Search query"}),
    _schema("system_status", "Get CPU, RAM and battery status."),
    _schema("run_shell", "Run a shell command on the PC.", {"command": "Command to run"}),
]

# ---------------------------------------------------------------- brains
groq = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
gemini = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
groq_model = None
history = [{"role": "system", "content": SYSTEM_PROMPT}]

GROQ_PREFERRED = [
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-20b",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
]


def choose_groq_model() -> bool:
    """Find a Groq model that supports tool calling. Returns True if one was found."""
    global groq_model
    if not groq:
        return False
    try:
        ids = {m.id for m in groq.models.list().data}
    except Exception as e:
        print("Could not reach Groq yet:", str(e)[:150])
        ids = set()
    candidates = [GROQ_MODEL] + GROQ_PREFERRED
    if ids:
        candidates = [m for m in candidates if m in ids]
    for m in dict.fromkeys(candidates):
        try:
            groq.chat.completions.create(
                model=m,
                messages=[{"role": "user", "content": "Say ok."}],
                tools=TOOL_SCHEMAS,
                tool_choice="auto",
                max_tokens=5,
            )
            groq_model = m
            print("Groq model in use:", m)
            return True
        except Exception as e:
            print("Skipping Groq model", m, "-", str(e)[:120])
    return False


def ask_groq() -> str:
    for _ in range(6):
        resp = groq.chat.completions.create(
            model=groq_model, messages=history, tools=TOOL_SCHEMAS, tool_choice="auto"
        )
        msg = resp.choices[0].message
        if not msg.tool_calls:
            return msg.content or ""
        history.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [
                {"id": tc.id, "type": "function",
                 "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in msg.tool_calls
            ],
        })
        for tc in msg.tool_calls:
            args = json.loads(tc.function.arguments or "{}")
            print("Tool called:", tc.function.name, args)
            try:
                result = TOOL_FUNCS[tc.function.name](**args)
            except Exception as e:
                result = f"Error: {e}"
            print("Tool result:", str(result)[:200])
            history.append({"role": "tool", "tool_call_id": tc.id, "content": str(result)})
    return "I got tangled in my own tool calls, sir. Could you rephrase?"


def ask_gemini() -> str:
    recent = "\n".join(
        f"{m['role']}: {m['content']}"
        for m in history[-10:]
        if m["role"] in ("user", "assistant") and m.get("content")
    )
    resp = gemini.models.generate_content(
        model=GEMINI_MODEL,
        contents=recent,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=list(TOOL_FUNCS.values()),
        ),
    )
    return resp.text or ""


def trim_history():
    if len(history) > 40:
        users = [i for i in range(len(history) - 30, len(history)) if history[i]["role"] == "user"]
        if users:
            del history[1:users[0]]


def think(text: str) -> str:
    history.append({"role": "user", "content": text})
    checkpoint = len(history)
    reply = None
    if groq and groq_model:
        try:
            reply = ask_groq()
        except Exception as e:
            print("Groq failed, switching to Gemini:", str(e)[:200])
            del history[checkpoint:]
    if reply is None and gemini:
        try:
            reply = ask_gemini()
        except Exception as e:
            print("Gemini failed:", str(e)[:200])
    reply = reply or "My brains are offline, sir. Please check the API keys."
    history.append({"role": "assistant", "content": reply})
    trim_history()
    return reply


def brain_watchdog():
    """Keeps trying to connect to the AI brain until it works (handles slow logins and Wi-Fi)."""
    while groq and groq_model is None:
        print("Connecting to the AI brain...")
        if choose_groq_model():
            break
        time.sleep(15)


# ---------------------------------------------------------------- voice output
try:
    pygame.mixer.init()
except Exception as e:
    print("Audio output init failed:", e)


async def _synthesize_bytes(text: str) -> bytes:
    comm = edge_tts.Communicate(text, VOICE, rate=TTS_RATE, pitch=TTS_PITCH, volume=TTS_VOLUME)
    chunks = []
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            chunks.append(chunk["data"])
    return b"".join(chunks)


async def _send_to_active_tab(msg) -> bool:
    """Send audio to ONE browser tab only (the most recently opened), so the voice never doubles."""
    while ws_clients:
        ws = ws_clients[-1]
        try:
            await ws.send_json(msg)
            return True
        except Exception:
            if ws in ws_clients:
                ws_clients.remove(ws)
    return False


def _speak_in_browser(data: bytes) -> bool:
    aid = uuid.uuid4().hex
    done = threading.Event()
    audio_store[aid] = data
    audio_done[aid] = done
    audio_ok[aid] = False
    try:
        sent = asyncio.run_coroutine_threadsafe(
            _send_to_active_tab({"type": "audio", "id": aid, "url": f"/audio/{aid}"}), main_loop
        ).result(timeout=5)
        if not sent:
            return False
        done.wait(timeout=len(data) / 3000 + 8)
        return audio_ok.get(aid, False)
    except Exception as e:
        print("Browser audio error:", e)
        return False
    finally:
        audio_store.pop(aid, None)
        audio_done.pop(aid, None)
        audio_ok.pop(aid, None)


def _speak_with_pygame(data: bytes):
    path = os.path.join(tempfile.gettempdir(), f"ultron_{time.time_ns()}.mp3")
    with open(path, "wb") as f:
        f.write(data)
    pygame.mixer.music.set_volume(1.0)
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        time.sleep(0.05)
    pygame.mixer.music.unload()
    os.remove(path)


def speak(text: str):
    """Speak once: through the browser if it plays, otherwise through the PC speakers."""
    set_state("speaking", text)
    try:
        data = asyncio.run(_synthesize_bytes(text))
        played = False
        if ws_clients and main_loop:
            played = _speak_in_browser(data)
        if not played:
            _speak_with_pygame(data)
    except Exception as e:
        print("Speech error:", e)
    finally:
        set_state("standby")


# ---------------------------------------------------------------- listening
def wait_for_double_clap():
    last_clap = 0.0
    first_clap = 0.0
    count = 0
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, blocksize=BLOCK, dtype="float32") as stream:
        while True:
            data, _ = stream.read(BLOCK)
            peak = float(np.max(np.abs(data)))
            now = time.time()
            if peak > CLAP_THRESHOLD and now - last_clap > 0.2:
                if count == 0 or now - first_clap > 1.2:
                    count = 0
                    first_clap = now
                count += 1
                last_clap = now
                if count == 2:
                    return


recognizer = sr.Recognizer()


def listen():
    with sr.Microphone(sample_rate=SAMPLE_RATE) as source:
        recognizer.adjust_for_ambient_noise(source, duration=0.4)
        try:
            audio = recognizer.listen(source, timeout=8, phrase_time_limit=20)
        except sr.WaitTimeoutError:
            return None
    try:
        return recognizer.recognize_google(audio, language="en-IN")
    except sr.UnknownValueError:
        return ""


def respond(user_text: str) -> str:
    with speech_lock:
        set_state("thinking", "Processing, sir...")
        reply = think(user_text)
        speak(reply)
    return reply


def open_ultron_page():
    """Open the ULTRON page after a clap, and wait for it to connect so the greeting is heard."""
    if ws_clients:
        return
    webbrowser.open(f"http://127.0.0.1:{PORT}")
    for _ in range(30):
        if ws_clients:
            break
        time.sleep(0.2)


def voice_loop():
    while True:
        try:
            set_state("standby", "Double-clap to wake me, sir.")
            wait_for_double_clap()
            with speech_lock:
                open_ultron_page()
                speak(GREETING)
            while True:
                set_state("awake", "Listening, sir...")
                heard = listen()
                if heard is None:
                    break
                if not heard:
                    continue
                phrase = heard.lower().strip(" .!?,")
                if phrase in QUIT_WORDS:
                    with speech_lock:
                        speak("Shutting down, sir. Goodbye.")
                    os._exit(0)
                if phrase in SLEEP_WORDS:
                    with speech_lock:
                        speak("Standing down, sir. Clap twice when you need me.")
                    break
                respond(phrase if False else heard)
        except Exception as e:
            print("Voice loop error:", e)
            set_state("standby", f"Voice error: {e}")
            time.sleep(2)


# ---------------------------------------------------------------- web UI server
app = FastAPI()


@app.get("/audio/{aid}")
def get_audio(aid: str):
    data = audio_store.get(aid)
    if data is None:
        return Response(status_code=404)
    return Response(content=data, media_type="audio/mpeg")


@app.websocket("/ws")
async def websocket_endpoint(socket_conn: WebSocket):
    global main_loop
    main_loop = asyncio.get_running_loop()
    await socket_conn.accept()
    ws_clients.append(socket_conn)
    last_version = -1

    async def push_state():
        nonlocal last_version
        while True:
            if state["version"] != last_version:
                last_version = state["version"]
                await socket_conn.send_json(dict(state))
            await asyncio.sleep(0.05)

    pusher = asyncio.create_task(push_state())
    try:
        while True:
            msg = await socket_conn.receive_json()
            if msg.get("type") == "audio_done":
                aid = msg.get("id")
                if aid in audio_done:
                    audio_ok[aid] = bool(msg.get("ok"))
                    audio_done[aid].set()
    except Exception:
        pass
    finally:
        if socket_conn in ws_clients:
            ws_clients.remove(socket_conn)
        pusher.cancel()


app.mount("/", StaticFiles(directory=BASE_DIR / "static", html=True), name="static")


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def run():
    print("ULTRON starting:", time.strftime("%Y-%m-%d %H:%M:%S"))
    if _port_in_use(PORT):
        print("ULTRON is already running, or port 8000 is busy. Exiting.")
        return
    threading.Thread(target=brain_watchdog, daemon=True).start()
    threading.Thread(target=voice_loop, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    run()
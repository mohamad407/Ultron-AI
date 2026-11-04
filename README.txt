ULTRON - Setup and Run
======================

1. Install Python 3.10 or newer (tick "Add Python to PATH" during install).
2. Open this folder in a terminal.
3. Install dependencies:
       pip install -r requirements.txt
   If pyaudio fails on Windows:
       pip install pipwin
       pipwin install pyaudio
4. Open .env in a text editor and paste your Groq and Gemini API keys.
5. Run:
       python ultron.py
   The interface opens at http://127.0.0.1:8000
6. Clap twice. ULTRON greets you and starts listening.
   Say "goodbye" to put it back on standby.

Tips
- Wakes by accident? Raise CLAP_THRESHOLD in .env (e.g. 0.6).
- Misses claps? Lower it (e.g. 0.3).
- Hears its own voice? Use headphones.
- Shell commands are off. Set ALLOW_SHELL=true only if you need them.
- Never share your .env file, it contains your API keys.

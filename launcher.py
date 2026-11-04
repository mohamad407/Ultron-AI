"""ULTRON launcher: first-run setup, auto-start at login, then runs the assistant."""
import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from dotenv import dotenv_values

APPDATA = Path(os.getenv("APPDATA", str(Path.home())))
HOME = APPDATA / "ULTRON"
HOME.mkdir(parents=True, exist_ok=True)
ENV_FILE = HOME / ".env"
LOG_FILE = HOME / "ultron.log"
STARTUP_BAT = APPDATA / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "ULTRON.bat"

# A windowed app has no console, so write output to a log file instead
if getattr(sys, "frozen", False) or sys.stdout is None:
    sys.stdout = sys.stderr = open(LOG_FILE, "a", encoding="utf-8", buffering=1)

os.environ["ULTRON_HOME"] = str(HOME)


def load_settings():
    if ENV_FILE.exists():
        for k, v in dotenv_values(ENV_FILE).items():
            if v:
                os.environ[k] = v


def has_keys() -> bool:
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY"):
        value = os.environ.get(name, "").strip()
        if value and not value.startswith("your_"):
            return True
    return False


def command_to_run() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pyw}" "{Path(__file__).resolve()}"'


def ensure_startup():
    """Start ULTRON automatically at every Windows login (no admin rights needed)."""
    if STARTUP_BAT.exists():
        return
    try:
        STARTUP_BAT.parent.mkdir(parents=True, exist_ok=True)
        STARTUP_BAT.write_text(f'@echo off\r\nstart "" {command_to_run()}\r\n', encoding="utf-8")
        print("Auto-start at login enabled.")
    except Exception as e:
        print("Could not enable auto-start:", e)


def setup_wizard() -> bool:
    root = tk.Tk()
    root.title("ULTRON Setup")
    root.geometry("580x360")
    root.configure(bg="#0b0b0b")
    root.resizable(False, False)

    tk.Label(root, text="Welcome to ULTRON", font=("Segoe UI", 16, "bold"),
             bg="#0b0b0b", fg="#ffb300").pack(pady=(18, 4))
    tk.Label(root, text="Paste at least one free API key below.\n"
                        "You can change them later in:\n" + str(ENV_FILE),
             font=("Segoe UI", 9), bg="#0b0b0b", fg="#ffd27a", justify="center").pack()

    fields = {}
    for label, name in (("Groq API key (recommended)", "GROQ_API_KEY"),
                        ("Gemini API key (optional backup)", "GEMINI_API_KEY")):
        tk.Label(root, text=label, bg="#0b0b0b", fg="#ffd27a").pack(anchor="w", padx=40, pady=(12, 0))
        entry = tk.Entry(root, width=64, show="*")
        entry.pack(padx=40)
        fields[name] = entry

    saved = {"ok": False}

    def save():
        groq_key = fields["GROQ_API_KEY"].get().strip()
        gemini_key = fields["GEMINI_API_KEY"].get().strip()
        if not groq_key and not gemini_key:
            messagebox.showerror("ULTRON", "Please paste at least one key.")
            return
        ENV_FILE.write_text(
            f"GROQ_API_KEY={groq_key}\n"
            f"GEMINI_API_KEY={gemini_key}\n"
            "GROQ_MODEL=llama-3.3-70b-versatile\n"
            "GEMINI_MODEL=gemini-3.8-flash\n"
            "VOICE=en-GB-RyanNeural\n"
            "CLAP_THRESHOLD=0.45\n"
            "DEFAULT_CITY=Vellore\n"
            "ALLOW_SHELL=false\n",
            encoding="utf-8",
        )
        saved["ok"] = True
        root.destroy()

    tk.Button(root, text="Save and start ULTRON", command=save, bg="#ff9800", fg="black",
              font=("Segoe UI", 10, "bold"), padx=14, pady=6).pack(pady=24)
    root.mainloop()
    return saved["ok"]


def main():
    load_settings()
    if not has_keys():
        if not setup_wizard():
            return
        load_settings()
    ensure_startup()
    import ultron  # imported only after the keys are loaded
    ultron.run()


if __name__ == "__main__":
    main()
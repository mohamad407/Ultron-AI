@echo off
cd /d "%~dp0"
pip install -r requirements.txt
schtasks /create /tn "ULTRON" /tr "\"%~dp0start_ultron.bat\"" /sc onlogon /rl highest /f
start "" "%~dp0start_ultron.bat"
echo.
echo ULTRON is installed and will start automatically when you log in.
pause
@echo off
cd /d "%~dp0"
py -m pip install "Jinja2>=3.1.6,<4"
if errorlevel 1 goto error
py app.py
pause
exit /b
:error
echo Python or dependency installation failed. Install Python 3.11 or newer and retry.
pause

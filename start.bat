@echo off
cd /d "%~dp0"
python -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>nul
if errorlevel 1 (
  echo Python 3.11 or newer is needed. Install it from python.org, tick "Add python.exe to PATH", then start this again.
  pause
  exit /b 1
)
where ollama >nul 2>nul
if errorlevel 1 (
  echo Ollama is not on this computer, so the chat cannot read messages yet. The forms work without it.
  echo To use the chat, install it from ollama.com and start this again.
  goto open
)
rem shortcut: if you choose another model in Settings, change its name here too
ollama list 2>nul | find "qwen3.5:0.8b" >nul
if errorlevel 1 (
  echo The AI model that reads your messages is not on this computer yet. Without it only the forms work.
  choice /m "Download it now, about 1 GB"
  if not errorlevel 2 ollama pull qwen3.5:0.8b
)
:open
python app.py --open
pause

@echo off
title Aider Local Coding Agent -> localhost:8080 (qwen4)
cd /d "%~dp0"

netstat -ano | findstr "127.0.0.1:8080.*LISTENING" >nul
if errorlevel 1 (
    echo [Launcher] Starting Local AI Router...
    start "Local AI Router" cmd.exe /k "E:\_TOOLS\llama-swap\start_llama_swap.bat"
    timeout /t 2 /nobreak >nul
)

set OPENAI_API_BASE=http://localhost:8080/v1
set OPENAI_API_KEY=sk-local

"E:\_TOOLS\aider\venv\Scripts\python.exe" -m aider --model openai/qwen4 --weak-model openai/qwen4 --edit-format diff --no-auto-commits --show-diffs --map-tokens 1024 --no-check-update --no-analytics --no-show-model-warnings --no-detect-urls

pause

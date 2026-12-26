@echo off
title Claude Code Relay - Port 8091
cd /d A:\AlexaAIBridge

echo Checking Flask...
py -c "import flask" 2>nul || (
    echo Flask not found, installing...
    py -m pip install flask
)

set CODE_DEFAULT_ROOT=C:\Users\marce

echo.
echo Starting Claude Code Relay on http://127.0.0.1:8091
echo Projects: see projects.json
echo Default root: %CODE_DEFAULT_ROOT%
echo Press Ctrl+C to stop.
echo.
py claude_relay.py
pause

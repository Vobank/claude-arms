@echo off
rem Launcher for the claude-arms MCP server on Windows: prefers the py launcher, then python.
set "PYTHONPATH=%~dp0..;%PYTHONPATH%"
where py >nul 2>nul && (py -3 -m claude_arms %* & exit /b)
python -m claude_arms %*

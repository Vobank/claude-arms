@echo off
rem Launcher for the claude-arms MCP server on Windows: prefers the py launcher, then python (3.9+).
rem It changes into the plugin folder first: "python -m" puts the working directory first on sys.path,
rem and Claude Code starts servers inside the user's (possibly untrusted) project.
setlocal
rem The folder Claude Code started us in is shown in the host-consent dialog (always overwritten here).
set "ARMS_LAUNCH_CWD=%CD%"
cd /d "%~dp0.." || exit /b 1
set "PYTHONPATH=%CD%;%PYTHONPATH%"
where py >nul 2>nul || goto python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul || goto python
py -3 -m claude_arms %*
exit /b %ERRORLEVEL%
:python
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul || goto nopython
python -m claude_arms %*
exit /b %ERRORLEVEL%
:nopython
echo claude-arms: Python 3.9+ not found (install it from https://www.python.org/downloads/) 1>&2
exit /b 127

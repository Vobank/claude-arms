@echo off
rem Launcher for the claude-arms MCP server on Windows: prefers the py launcher, then python (3.9+).
rem It changes into the plugin folder first: "python -m" puts the working directory first on sys.path,
rem and Claude Code starts servers inside the user's (possibly untrusted) project.
setlocal
rem Python runs with -E -s: PYTHON* variables (PYTHONPATH, PYTHONSTARTUP, ...), which a project's
rem .claude/settings.json can inject, and the user site-packages are ignored; "-m" finds the package in the
rem plugin folder (the working directory).
rem The folder Claude Code started us in is shown in the host-consent dialog. It is always overwritten here,
rem and the server trusts it only together with --from-launcher.
set "ARMS_LAUNCH_CWD=%CD%"
cd /d "%~dp0.." || exit /b 1
where py >nul 2>nul || goto python
py -3 -E -s -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul || goto python
py -3 -E -s -m claude_arms --from-launcher %*
exit /b %ERRORLEVEL%
:python
python -E -s -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul || goto nopython
python -E -s -m claude_arms --from-launcher %*
exit /b %ERRORLEVEL%
:nopython
echo claude-arms: Python 3.9+ not found (install it from https://www.python.org/downloads/) 1>&2
exit /b 127

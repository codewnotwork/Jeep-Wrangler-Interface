@echo off
rem Screen tap: keeps recording the gauge's LCD wires with the logic analyzer and keeps
rem Documents\jeep-data\lcd\screen\screen.png up to date. Only listens. Ctrl+C to stop.
cd /d "%~dp0"
set PYTHONPATH=%~dp0src
where python >nul 2>nul && (python -m wrangler_obd lcd-watch & goto done)
where py >nul 2>nul && (py -m wrangler_obd lcd-watch & goto done)
echo Python was not found. Install it from python.org and tick "Add python.exe to PATH".
:done
echo.
pause

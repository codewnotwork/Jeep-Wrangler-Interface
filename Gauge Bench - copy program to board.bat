@echo off
rem Copies the bench program onto the Feather (its CIRCUITPY drive must be showing in File Explorer).
cd /d "%~dp0"
set PYTHONPATH=%~dp0src
where python >nul 2>nul && (python -m wrangler_obd bench-files & goto done)
where py >nul 2>nul && (py -m wrangler_obd bench-files & goto done)
echo Python was not found. Install it from python.org and tick "Add python.exe to PATH".
:done
echo.
pause

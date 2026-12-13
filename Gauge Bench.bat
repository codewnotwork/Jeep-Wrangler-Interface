@echo off
rem Gauge test bench: answers the UltraGauge as the Jeep's engine computer and logs what it asks.
rem Bench only. Never plug the bench board into the truck.
cd /d "%~dp0"
set PYTHONPATH=%~dp0src
where python >nul 2>nul && (python -m wrangler_obd bench & goto done)
where py >nul 2>nul && (py -m wrangler_obd bench & goto done)
echo Python was not found. Install it from python.org and tick "Add python.exe to PATH".
:done
echo.
pause

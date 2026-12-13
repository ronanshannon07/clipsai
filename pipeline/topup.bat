@echo off
rem Keeps Buffer topped up: schedules waiting approved clips whenever a slot
rem has freed up, for every campaign settings file (config*.toml, not the
rem *.example.toml ones). Windows Task Scheduler runs this every 30 minutes.
cd /d "%~dp0"
echo ---- %date% %time% >> topup.log
for %%f in (config*.toml) do (
  echo %%f | findstr /i "example" >nul || (
    echo [%%f] >> topup.log
    python -m clip_pipeline schedule --config %%f >> topup.log 2>&1
  )
)

@echo off
rem Keeps Buffer topped up: schedules waiting approved clips whenever a slot
rem has freed up. Windows Task Scheduler runs this every 30 minutes (see SETUP.md).
cd /d "%~dp0"
echo ---- %date% %time% >> topup.log
python -m clip_pipeline schedule >> topup.log 2>&1
if exist config-core.toml python -m clip_pipeline schedule --config config-core.toml >> topup.log 2>&1

@echo off
rem Runs the video agent once. Task Scheduler starts this file every morning.
cd /d "%~dp0"
if not exist logs mkdir logs
echo ===== %date% %time% ===== >> logs\daily.log
python run_agent.py --language English --count 1 >> logs\daily.log 2>&1

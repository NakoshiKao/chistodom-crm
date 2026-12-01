@echo off
rem Start CRM locally. Options: -Seed (recreate demo data), -Bulk 10000
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run_local.ps1" %*
pause

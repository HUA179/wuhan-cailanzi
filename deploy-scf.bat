@echo off
chcp 65001 >nul
title Wuhan Cailanzi - SCF Deploy
cd /d "%~dp0"
echo ============================================
echo  Wuhan Cailanzi  SCF deploy  (upload + cron)
echo ============================================
echo.
".venv\Scripts\python.exe" "scf_deploy_api.py" --apply --invoke
echo.
echo --------------------------------------------
echo  Done. Press any key to close this window.
pause >nul

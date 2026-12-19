@echo off
chcp 65001 >nul
title Wuhan Cailanzi - SCF Deploy
cd /d "%~dp0"
echo ============================================
echo  Wuhan Cailanzi  SCF deploy  (upload + cron)
echo ============================================
echo.
echo [1/2] Repacking SCF zip from root sources...
".venv\Scripts\python.exe" -B "build_scf_zip.py" --fast
if errorlevel 1 (
  echo [ERROR] build_scf_zip.py failed, aborting deploy.
  pause >nul
  exit /b 1
)
echo.
echo [2/2] Deploying to SCF and invoking verification...
".venv\Scripts\python.exe" -B "scf_deploy_api.py" --apply --invoke
echo.
echo --------------------------------------------
echo  Done. Press any key to close this window.
pause >nul

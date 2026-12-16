@echo off
cd /d "%~dp0"
docker compose up -d --build --wait studio
if errorlevel 1 (
  echo Verifique o Docker Desktop, a porta 8765 e os logs do Studio.
  pause
  exit /b 1
)
start "" "http://127.0.0.1:8765"

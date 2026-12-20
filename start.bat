@echo off
REM MangaSub laptop mode - ek double-click me backend + frontend.
REM Windows: start.bat par double-click karo. Band karna: dono window band karo.
setlocal
cd /d "%~dp0"
title MangaSub

echo === MangaSub laptop mode ===

REM --- Python check (py launcher pehle, fir python) ---
set "PY="
where py >nul 2>nul && set "PY=py"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo Python nahi mila. Pehle https://www.python.org/downloads/ se Python 3.11+ lagao.
  echo Lagate waqt "Add python.exe to PATH" par tick zaroor karna. Fir start.bat dobara chalao.
  pause
  exit /b 1
)
REM --- Node check ---
where npm >nul 2>nul
if errorlevel 1 (
  echo Node.js/npm nahi mila. Pehle https://nodejs.org/ se LTS version lagao, fir start.bat dobara chalao.
  pause
  exit /b 1
)

REM --- Backend: pehli baar venv + packages khud lag jayenge ---
if not exist ".venv\Scripts\python.exe" (
  echo [1/4] Pehli baar hai - Python venv bana raha hoon...
  %PY% -m venv .venv
  if errorlevel 1 ( echo Venv nahi bana. Upar wala error dekho. & pause & exit /b 1 )
)
if not exist ".venv\.mangasub-installed" (
  echo [2/4] Backend packages laga raha hoon ^(pehli baar kuch minute lag sakte hain^)...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt
  if errorlevel 1 ( echo Backend packages nahi lage. Internet check karke dobara chalao. & pause & exit /b 1 )
  type nul > ".venv\.mangasub-installed"
) else (
  echo [2/4] Backend packages pehle se lage hain.
)

REM --- Frontend: pehli baar npm install khud ho jayega ---
if not exist "frontend\node_modules" (
  echo [3/4] Pehli baar hai - frontend packages laga raha hoon ^(npm install^)...
  pushd frontend
  call npm install
  if errorlevel 1 ( echo Frontend packages nahi lage. Internet check karke dobara chalao. & popd & pause & exit /b 1 )
  popd
) else (
  echo [3/4] Frontend packages pehle se lage hain.
)

REM --- Dono chalao: backend alag window me, frontend isi window me ---
echo [4/4] Backend ^(port 8000^) + Frontend ^(port 5173^) chalu kar raha hoon...
start "MangaSub Backend - band karne ke liye ye window band karo" cmd /k "cd /d %~dp0backend && ..\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000"

REM Backend ko jaagne ka time do, fir browser kholo
timeout /t 5 /nobreak >nul
start "" "http://localhost:5173"
echo.
echo Browser me kholo: http://localhost:5173
echo Band karna ho to ye window aur "MangaSub Backend" wali window, dono band kar do.
echo.
cd frontend
call npm run dev
pause

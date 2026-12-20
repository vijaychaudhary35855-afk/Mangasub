#!/usr/bin/env bash
# MangaSub laptop mode — ek command me backend + frontend.
# Mac/Linux:  ./start.sh      (pehli baar: chmod +x start.sh)
# Band karna: Ctrl+C (dono band ho jayenge)
set -e
cd "$(dirname "$0")"
ROOT="$(pwd)"

echo "=== MangaSub laptop mode ==="

# --- Python check ---
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 nahi mila. Pehle https://www.python.org/downloads/ se Python 3.11+ lagao, fir dobara chalao."
  exit 1
fi
# --- Node check ---
if ! command -v npm >/dev/null 2>&1; then
  echo "Node.js/npm nahi mila. Pehle https://nodejs.org/ se LTS version lagao, fir dobara chalao."
  exit 1
fi

# --- Backend: pehli baar venv + packages khud lag jayenge ---
if [ ! -x ".venv/bin/python" ]; then
  echo "[1/4] Pehli baar hai — Python venv bana raha hoon..."
  python3 -m venv .venv
fi
if [ ! -f ".venv/.mangasub-installed" ] || [ backend/requirements.txt -nt ".venv/.mangasub-installed" ]; then
  echo "[2/4] Backend packages laga raha hoon (pehli baar kuch minute lag sakte hain)..."
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r backend/requirements.txt
  touch .venv/.mangasub-installed
else
  echo "[2/4] Backend packages pehle se lage hain."
fi

# --- Frontend: pehli baar npm install khud ho jayega ---
if [ ! -d "frontend/node_modules" ]; then
  echo "[3/4] Pehli baar hai — frontend packages laga raha hoon (npm install)..."
  (cd frontend && npm install)
else
  echo "[3/4] Frontend packages pehle se lage hain."
fi

# --- Dono chalao ---
echo "[4/4] Backend (port 8000) + Frontend (port 5173) chalu kar raha hoon..."
(cd backend && "$ROOT/.venv/bin/python" -m uvicorn main:app --host 127.0.0.1 --port 8000) &
BACKEND_PID=$!
cleanup() {
  echo ""
  echo "MangaSub band kar raha hoon..."
  kill "$BACKEND_PID" 2>/dev/null || true
  kill "$FRONTEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Backend taiyaar hone ka intezaar (zyada se zyada ~30 second)
for _ in $(seq 1 30); do
  if .venv/bin/python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)" 2>/dev/null; then
    echo "Backend taiyaar hai."
    break
  fi
  sleep 1
done

(cd frontend && npm run dev) &
FRONTEND_PID=$!

sleep 3
echo ""
echo "Browser me kholo: http://localhost:5173"
echo "Band karne ke liye is window me Ctrl+C dabao."
# Browser khud kholo (Mac: open, Linux: xdg-open) — na khule to upar wala link khud khol lena
if command -v open >/dev/null 2>&1; then open "http://localhost:5173" >/dev/null 2>&1 || true
elif command -v xdg-open >/dev/null 2>&1; then xdg-open "http://localhost:5173" >/dev/null 2>&1 || true
fi

wait "$FRONTEND_PID"

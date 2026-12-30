#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"

if [ ! -x "$BACKEND_DIR/.venv/bin/uvicorn" ]; then
  echo "Error: no se encontró $BACKEND_DIR/.venv/bin/uvicorn" >&2
  exit 1
fi

if [ ! -d "$FRONTEND_DIR/node_modules" ]; then
  echo "Error: no se encontró $FRONTEND_DIR/node_modules (ejecuta 'cd frontend && npm install')" >&2
  exit 1
fi

read_env_var() {
  local file="$1" key="$2" fallback="$3" val=""
  if [ -f "$file" ]; then
    val="$(grep -E "^${key}=" "$file" | tail -n1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
  fi
  printf '%s' "${val:-$fallback}"
}

BACKEND_HOST="${BACKEND_HOST:-$(read_env_var "$BACKEND_DIR/.env" BACKEND_HOST 0.0.0.0)}"
BACKEND_PORT="${BACKEND_PORT:-$(read_env_var "$BACKEND_DIR/.env" BACKEND_PORT 8000)}"
FRONTEND_HOST="${FRONTEND_HOST:-$(read_env_var "$FRONTEND_DIR/.env" FRONTEND_HOST 0.0.0.0)}"
FRONTEND_PORT="${FRONTEND_PORT:-$(read_env_var "$FRONTEND_DIR/.env" FRONTEND_PORT 3100)}"
API_URL="$(read_env_var "$FRONTEND_DIR/.env" NEXT_PUBLIC_API_URL "http://localhost:${BACKEND_PORT}")"

echo "Iniciando SargazoRD..."
echo "  Backend : http://${BACKEND_HOST}:${BACKEND_PORT}  (docs: /docs)"
echo "  Frontend: http://${FRONTEND_HOST}:${FRONTEND_PORT}  (API: ${API_URL})"
echo "  Presiona Ctrl+C para detener ambos servicios."
echo ""

BACKEND_PGID=""
FRONTEND_PGID=""

cleanup() {
  trap - EXIT INT TERM
  echo ""
  echo "Deteniendo servicios..."
  [ -n "$FRONTEND_PGID" ] && kill -TERM -- "-$FRONTEND_PGID" 2>/dev/null || true
  [ -n "$BACKEND_PGID" ] && kill -TERM -- "-$BACKEND_PGID" 2>/dev/null || true
  wait 2>/dev/null || true
  echo "Servicios detenidos."
}
trap cleanup EXIT INT TERM

# Cada servicio corre en su propio grupo de procesos (setsid) para que Ctrl+C
# cierre limpiamente tanto uvicorn --reload como npm/next dev y sus subprocesos.
setsid bash -c "cd \"$BACKEND_DIR\" && exec .venv/bin/uvicorn app.main:app --host \"$BACKEND_HOST\" --port \"$BACKEND_PORT\" --reload" > >(sed -u 's/^/[backend]  /') 2>&1 &
BACKEND_PGID=$!

setsid bash -c "cd \"$FRONTEND_DIR\" && exec npm run dev -- --hostname \"$FRONTEND_HOST\" --port \"$FRONTEND_PORT\"" > >(sed -u 's/^/[frontend] /') 2>&1 &
FRONTEND_PGID=$!

wait -n "$BACKEND_PGID" "$FRONTEND_PGID"

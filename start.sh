#!/usr/bin/env bash
# Enciende o apaga BuscadorMusicXML_Movil en Termux.
#   bash start.sh           encender
#   bash start.sh detener   apagar
cd "$(dirname "$0")" || exit 1
URL="http://127.0.0.1:8765"

# Muestra el número de proceso si NUESTRO servidor ya está respondiendo.
pid_activo() {
  python - "$URL/api/health" 2>/dev/null <<'PY'
import json, sys, urllib.request as u
abridor = u.build_opener(u.ProxyHandler({}))
d = json.load(abridor.open(sys.argv[1], timeout=2))
if d.get("app") == "BuscadorMusicXML_Movil":
    print(int(d["pid"]))
PY
}

if ! command -v python >/dev/null; then
  echo "Falta Python. Escribe:  pkg install python"
  exit 1
fi

PID="$(pid_activo)"

if [ "$1" = "detener" ]; then
  if [ -n "$PID" ]; then kill "$PID" && echo "Servidor apagado."; else echo "No estaba encendido."; fi
  if command -v termux-wake-unlock >/dev/null; then termux-wake-unlock; fi
  exit 0
fi

# Evita que Android duerma a Termux mientras el servidor trabaja.
if command -v termux-wake-lock >/dev/null; then termux-wake-lock; fi

if [ -n "$PID" ]; then
  echo "Ya estaba encendido."
else
  # Token opcional: variable de entorno o archivo ~/.github_token
  if [ -z "$GITHUB_TOKEN" ] && [ -r "$HOME/.github_token" ]; then
    GITHUB_TOKEN="$(tr -d '[:space:]' < "$HOME/.github_token")"
  fi
  export GITHUB_TOKEN
  nohup python servidor.py > servidor.log 2>&1 < /dev/null &
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    sleep 0.5
    PID="$(pid_activo)"
    [ -n "$PID" ] && break
  done
  if [ -z "$PID" ]; then
    echo "No se pudo encender. Detalle:"
    cat servidor.log
    exit 1
  fi
fi

[ -d "$HOME/storage/downloads" ] || echo "Aviso: escribe termux-setup-storage para guardar en Descargas."
echo "Abre en el navegador:  $URL"
if command -v termux-open-url >/dev/null; then termux-open-url "$URL"; fi

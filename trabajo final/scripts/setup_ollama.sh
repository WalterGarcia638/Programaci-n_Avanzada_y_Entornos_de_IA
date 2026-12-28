#!/usr/bin/env sh
# Prepara el modelo local del agente: comprueba Ollama, lo arranca si hace falta y
# descarga el modelo configurado. Uso: make ollama  (o sh scripts/setup_ollama.sh)
set -eu

# Modelo: variable de entorno, después .env y, si no, el valor por defecto de la app.
MODEL="${RAILCONTROL_OLLAMA_MODEL:-}"
if [ -z "$MODEL" ] && [ -f .env ]; then
  MODEL="$(sed -n 's/^RAILCONTROL_OLLAMA_MODEL=//p' .env | tail -1 | tr -d '"'"'"' ')"
fi
MODEL="${MODEL:-qwen3:8b}"
URL="${RAILCONTROL_OLLAMA_BASE_URL:-http://localhost:11434}"

if ! command -v ollama >/dev/null 2>&1; then
  echo "Ollama no está instalado."
  echo "  macOS:   brew install ollama   (o el instalador de https://ollama.com/download)"
  echo "  Linux:   curl -fsSL https://ollama.com/install.sh | sh"
  echo "  Windows: instalador de https://ollama.com/download"
  echo "Después, vuelve a ejecutar: make ollama"
  exit 1
fi

if ! curl -fs "$URL/api/version" >/dev/null 2>&1; then
  echo "Arrancando Ollama en segundo plano (registro en .ollama.log)..."
  nohup ollama serve >.ollama.log 2>&1 &
  i=0
  until curl -fs "$URL/api/version" >/dev/null 2>&1; do
    i=$((i + 1))
    if [ "$i" -ge 30 ]; then
      echo "Ollama no ha arrancado; revisa .ollama.log"
      exit 1
    fi
    sleep 1
  done
fi

echo "Descargando el modelo $MODEL (solo la primera vez; qwen3:8b ocupa unos 5 GB)..."
ollama pull "$MODEL"
echo "Listo: el agente usará $MODEL. Arranca la API (make api) y la UI (make ui)."

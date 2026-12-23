#!/data/data/com.termux/files/usr/bin/bash
# Optional Qwen3-TTS engine for OMNIX. No private voice files are downloaded, uploaded or stored here.
set -euo pipefail
umask 077
if [[ "$(uname -m)" != "aarch64" ]]; then
  echo "Esta configuración requiere Android ARM64." >&2; exit 1
fi
ROOT="$HOME/.omnix-tts"
SRC="$ROOT/llama.cpp"
MODELS="$ROOT/models"
KEY="$ROOT/api-key"
SERVER="$SRC/build-omnix-tts/bin/llama-server"
mkdir -p "$ROOT" "$MODELS"
chmod 700 "$ROOT" "$MODELS"
for cmd in git cmake ninja clang curl python sha256sum; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "Falta $cmd. Ejecutá: pkg install git cmake ninja clang curl python coreutils" >&2; exit 1
  fi
done
if [[ ! -d "$SRC/.git" ]]; then
  git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "$SRC"
fi
# Do not modify the llama.cpp and model already used for OMNIX chat.
if [[ ! -x "$SERVER" ]]; then
  echo "Compilando motor de voz separado (puede tardar varios minutos)..."
  cmake -S "$SRC" -B "$SRC/build-omnix-tts" -G Ninja -DCMAKE_BUILD_TYPE=Release -DGGML_OPENMP=OFF -DGGML_NATIVE=OFF -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TOOLS=ON -DLLAMA_BUILD_SERVER=ON
  cmake --build "$SRC/build-omnix-tts" --target llama-server -j 2
fi
# llama-server receives the speaker reference in POST /tts, not on its CLI.
# --tts-speaker-file belongs to llama-tts; --tts-lang is supported by the server.
if ! HELP_TEXT=$("$SERVER" --help 2>&1); then
  echo "No se pudo ejecutar el servidor ya compilado. No se recompilará automáticamente." >&2
  printf '%s\n' "$HELP_TEXT" >&2
  exit 1
fi
if ! grep -Fq -- "--tts-lang" <<< "$HELP_TEXT"; then
  echo "El servidor compilado no anuncia --tts-lang. No se recompilará automáticamente." >&2
  exit 1
fi
echo "Motor de voz compilado y reconocido. Reutilizando el binario existente."
BASE="https://huggingface.co/mradermacher/Qwen3-TTS-12Hz-0.6B-Base-GGUF/resolve/main"
TALKER="Qwen3-TTS-12Hz-0.6B-Base.Q4_K_M.gguf"
PROJ="Qwen3-TTS-12Hz-0.6B-Base.mmproj-Q8_0.gguf"
download(){
  local file="$1" hash="$2" path="$MODELS/$1"
  if [[ -f "$path" ]] && echo "$hash  $path" | sha256sum -c --status; then return; fi
  echo "Descargando $file (solo modelo público, ningún audio personal)..."
  curl --fail --location --retry 3 --continue-at - --output "$path.part" "$BASE/$file"
  if ! echo "$hash  $path.part" | sha256sum -c --status; then echo "Descarga no válida: $file. Borrá el archivo .part y reintentá." >&2; exit 1; fi
  mv "$path.part" "$path"
}
download "$TALKER" "2dec66bcf1595f48a6dfb64c14e7e8437315e1606eba03094ed7372e60a4b9af"
download "$PROJ" "202c1fbf3a0f00b7586ca45b8328d696cc6cd980c3798979eaa4fefe8efd8320"
if [[ ! -f "$KEY" ]]; then python -c 'import secrets; print(secrets.token_hex(16))' > "$KEY"; fi
chmod 600 "$KEY"
echo ""
echo "Pegá esta clave SOLO en la configuración de voz de OMNIX:"
cat "$KEY"
echo "Iniciando voz local en 127.0.0.1:8083. Dejá esta sesión abierta. La primera carga puede tardar."
echo "No compartas la clave. Ctrl+C detiene solo el motor de voz."
exec "$SERVER" -m "$MODELS/$TALKER" --mmproj "$MODELS/$PROJ" --host 127.0.0.1 --port 8083 --api-key-file "$KEY" --tts-lang es --log-disable --no-webui --cors-origins localhost -t 4 -c 2048 -np 1

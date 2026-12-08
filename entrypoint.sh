#!/bin/sh
# Prepara o arduino-cli (config, cores) e arranca a interface web.
set -e

CFG="$DATA_DIR/arduino-cli.yaml"
A="arduino-cli --config-file $CFG"
mkdir -p "$DATA_DIR/arduino15" "$DATA_DIR/Arduino/libraries" "$DATA_DIR/projects"

if [ ! -f "$CFG" ]; then
  cat > "$CFG" <<EOF
board_manager:
  additional_urls: []
directories:
  data: $DATA_DIR/arduino15
  downloads: $DATA_DIR/arduino15/staging
  user: $DATA_DIR/Arduino
library:
  enable_unsafe_install: true
EOF
fi

for url in $BOARD_URLS; do
  grep -qF "$url" "$CFG" || $A config add board_manager.additional_urls "$url"
done

echo ">> A atualizar índices de placas e bibliotecas…"
$A update || echo "!! Não foi possível atualizar (sem internet?). Continua."

for c in $CORES; do
  if ! $A core list | grep -q "^${c%%@*} "; then
    echo ">> A instalar o core $c — na 1.ª vez o ESP32 demora vários minutos (~1-2 GB)…"
    $A core install "$c" || echo "!! Falhou a instalação do core $c"
  fi
done

for l in $LIBS; do
  $A lib install "$l" >/dev/null 2>&1 && echo ">> Biblioteca $l ok" || echo "!! Biblioteca $l falhou"
done

echo ">> Arduino Web pronto em http://0.0.0.0:${PORT}"
exec gunicorn --chdir /app -w 1 --threads 8 --timeout 300 -b "0.0.0.0:${PORT}" app:app

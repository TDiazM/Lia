#!/usr/bin/env bash
# Deja programado el respaldo diario (usa systemd). Ejecutar una vez:  sudo bash deploy/instalar_respaldo.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Ejecuta con sudo." >&2; exit 1; }
AQUI="$(cd "$(dirname "$0")" && pwd)"
chmod +x "$AQUI/respaldo_pg.sh" "$AQUI/restaurar_pg.sh"
sed "s#/home/ubuntu/Lia/deploy#$AQUI#" "$AQUI/lia-respaldo.service" > /etc/systemd/system/lia-respaldo.service
cp "$AQUI/lia-respaldo.timer" /etc/systemd/system/lia-respaldo.timer
systemctl daemon-reload
systemctl enable --now lia-respaldo.timer
systemctl list-timers lia-respaldo.timer --no-pager
echo "Listo. Prueba ahora mismo con:  sudo systemctl start lia-respaldo.service  y revisa:  sudo ls -lh /var/backups/lia"

#!/usr/bin/env bash
# Restaura un respaldo de Lia (.dump) en la base que tú indiques.
#   Uso:  restaurar_pg.sh ARCHIVO.dump URL_DE_LA_BASE_DESTINO
# Por seguridad NO restaura sobre la base en uso (la de DATABASE_URL) a menos que agregues  --sobre-produccion
# (en ese caso detén antes el servicio:  sudo systemctl stop lia).
# Para PROBAR un respaldo usa una base aparte (ver README: «Respaldo diario y cómo restaurar»).
set -euo pipefail
ARCHIVO="${1:-}"; DESTINO_URL="${2:-}"; BANDERA="${3:-}"
[ -n "$ARCHIVO" ] && [ -n "$DESTINO_URL" ] || { echo "Uso: $0 ARCHIVO.dump URL_DESTINO [--sobre-produccion]" >&2; exit 2; }
[ -r "$ARCHIVO" ] || { echo "No puedo leer $ARCHIVO" >&2; exit 1; }
command -v pg_restore >/dev/null || { echo "pg_restore no está instalado (sudo apt install postgresql-client)." >&2; exit 1; }

ENTORNO="${LIA_ENTORNO_ARCHIVO:-/etc/lia.env}"
EN_USO="${DATABASE_URL:-}"
if [ -z "$EN_USO" ] && [ -r "$ENTORNO" ]; then
  EN_USO="$(grep -m1 '^DATABASE_URL=' "$ENTORNO" | cut -d= -f2- | tr -d '\r' || true)"
fi
if [ -n "$EN_USO" ] && [ "$DESTINO_URL" = "$EN_USO" ] && [ "$BANDERA" != "--sobre-produccion" ]; then
  echo "Esa es la base en uso. Para restaurar sobre ella agrega --sobre-produccion (con el servicio detenido)." >&2
  exit 1
fi

pg_restore --list "$ARCHIVO" >/dev/null || { echo "El archivo no es un respaldo válido." >&2; exit 1; }
# --clean --if-exists deja la base destino igual al respaldo (reemplaza lo que haya)
pg_restore --clean --if-exists --no-owner --no-privileges --exit-on-error --dbname="$DESTINO_URL" "$ARCHIVO"
echo "Restauración terminada en la base indicada."

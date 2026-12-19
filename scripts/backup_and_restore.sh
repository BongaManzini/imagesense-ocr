#!/usr/bin/env bash
set -euo pipefail

# ImageSense-OCR Metadata Backup & Restore Verification Script
# Supports SQLite (default: processed/imagesense.db) and PostgreSQL (DATABASE_URL).

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_PATH="${IMAGESENSE_DB_PATH:-$ROOT_DIR/processed/imagesense.db}"
BACKUP_DIR="${BACKUP_DIR:-$ROOT_DIR/backups}"
mkdir -p "$BACKUP_DIR"

if [[ "${1:-}" == "--restore" ]]; then
  ARCHIVE="${2:?Usage: $0 --restore <backup_file>}"
  if [[ -n "${DATABASE_URL:-}" && "${DATABASE_URL}" == postgres* ]]; then
    psql "$DATABASE_URL" < "$ARCHIVE"
    echo "[OK] Restored PostgreSQL from $ARCHIVE"
  else
    cp "$ARCHIVE" "$DB_PATH"
    sqlite3 "$DB_PATH" "PRAGMA integrity_check;"
    echo "[OK] Restored and verified SQLite DB at $DB_PATH"
  fi
  exit 0
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

if [[ -n "${DATABASE_URL:-}" && "${DATABASE_URL}" == postgres* ]]; then
  OUT="$BACKUP_DIR/imagesense_pg_${STAMP}.sql"
  pg_dump "$DATABASE_URL" > "$OUT"
  test -s "$OUT"
  echo "[OK] PostgreSQL backup written to $OUT"
else
  if [[ ! -f "$DB_PATH" ]]; then
    echo "[ERROR] SQLite DB not found at $DB_PATH" >&2
    exit 1
  fi
  OUT="$BACKUP_DIR/imagesense_sqlite_${STAMP}.db"
  sqlite3 "$DB_PATH" ".backup '$OUT'"
  # Verify restore integrity in a temp copy
  TMP_VERIFY="$(mktemp)"
  cp "$OUT" "$TMP_VERIFY"
  RES="$(sqlite3 "$TMP_VERIFY" "PRAGMA integrity_check;")"
  rm -f "$TMP_VERIFY"
  if [[ "$RES" != "ok" ]]; then
    echo "[ERROR] Backup integrity_check failed: $RES" >&2
    exit 1
  fi
  echo "[OK] SQLite backup verified ($RES): $OUT"
fi

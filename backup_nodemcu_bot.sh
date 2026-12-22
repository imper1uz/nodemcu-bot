#!/usr/bin/env bash
set -euo pipefail
DIR="/home/evgen/nodemcu-bot"
BACKUP_DIR="$DIR/backups/auto"
mkdir -p "$BACKUP_DIR"
ts=$(date +%Y%m%d-%H%M%S)
cp -a "$DIR/mcu_bot.py" "$BACKUP_DIR/mcu_bot.py.$ts" 2>/dev/null || true
cp -a "$DIR/users.db" "$BACKUP_DIR/users.db.$ts" 2>/dev/null || true
cp -a "$DIR/temperature.db" "$BACKUP_DIR/temperature.db.$ts" 2>/dev/null || true
cp -a "$DIR/mcu_bot.db" "$BACKUP_DIR/mcu_bot.db.$ts" 2>/dev/null || true
find "$BACKUP_DIR" -type f -name 'mcu_bot.py.*' -mtime +30 -delete 2>/dev/null || true
find "$BACKUP_DIR" -type f -name 'users.db.*' -mtime +30 -delete 2>/dev/null || true
find "$BACKUP_DIR" -type f -name 'temperature.db.*' -mtime +30 -delete 2>/dev/null || true
find "$BACKUP_DIR" -type f -name 'mcu_bot.db.*' -mtime +30 -delete 2>/dev/null || true
echo "backup_ok $ts"
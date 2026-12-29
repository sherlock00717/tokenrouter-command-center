#!/bin/sh
# Root helper called by udev after a hwmon device appears or changes.
# Usage: trcc-fan-perms <target-user> <device-path>
# It changes ownership and mode of fan pwm controls only (pwmN, pwmN_enable).
set -u

TARGET_USER="${1:-}"
DEV_PATH="${2:-}"

case "$TARGET_USER" in
  ""|*[!A-Za-z0-9._-]*) exit 0 ;;
esac
id -u "$TARGET_USER" >/dev/null 2>&1 || exit 0

case "$DEV_PATH" in
  /devices/*) ;;
  *) exit 0 ;;
esac
case "$DEV_PATH" in
  *".."*) exit 0 ;;
esac

# TRCC_FAN_SYS_ROOT exists only so tests can use a temporary tree.
SYS_ROOT="${TRCC_FAN_SYS_ROOT:-/sys}"
HWMON_DIR="${SYS_ROOT}${DEV_PATH}"
[ -d "$HWMON_DIR" ] || exit 0

for f in "$HWMON_DIR"/pwm[0-9]*; do
  [ -e "$f" ] || continue
  base="${f##*/}"
  case "$base" in
    pwm[0-9]|pwm[0-9][0-9]|pwm[0-9]_enable|pwm[0-9][0-9]_enable) ;;
    *) continue ;;
  esac
  chown "$TARGET_USER" "$f" 2>/dev/null || true
  chmod 0644 "$f" 2>/dev/null || true
done

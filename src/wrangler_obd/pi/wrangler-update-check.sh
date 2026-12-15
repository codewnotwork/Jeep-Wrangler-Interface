#!/bin/sh
# Runs before every start of the logger (ExecStartPre in wrangler-logger.service).
# After the Pi updated its own logger from the PC (wrangler_obd/piupdate.py), the
# new version gets 3 starts to prove itself: once it has run for a minute it
# removes the trial marker. If it never gets that far, the previous version is
# put back here and that build is not tried again. Always exits 0, so the
# logger starts whatever happens here.
STATE=${WRANGLER_STATE:-/var/lib/wrangler}
ROOT=${WRANGLER_ROOT:-/opt/wrangler}
TRIAL="$STATE/update-trial.json"
COUNT="$STATE/update-trial.count"
SRC="$ROOT/src/wrangler_obd"
PREV="$ROOT/prev/wrangler_obd"

[ -f "$TRIAL" ] || exit 0
N=$(cat "$COUNT" 2>/dev/null || echo 0)
case "$N" in ''|*[!0-9]*) N=0 ;; esac
N=$((N + 1))
echo "$N" > "$COUNT"
if [ "$N" -gt 3 ] && [ -d "$PREV" ]; then
  echo "wrangler: the updated logger did not stay running; putting the previous version back"
  rm -rf "$ROOT/failed"
  mkdir -p "$ROOT/failed"
  mv "$SRC" "$ROOT/failed/" && mv "$PREV" "$SRC"
  mv "$TRIAL" "$STATE/update-rolled-back.json"
  rm -f "$COUNT"
  sync
fi
exit 0

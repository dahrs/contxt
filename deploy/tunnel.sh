#!/usr/bin/env bash
# No-signup Cloudflare quick tunnel exposing the local contxt app at a public URL - swapped from
# localhost.run's SSH tunnel (see git history) after that proved to rotate its URL every ~10
# minutes even on a stable connection, unusable for handing a link to a real tester. This is
# still not a permanent URL - it can change on restart/reconnect - but the same mechanism has run
# for lingdiff (a sibling project on this same Pi) for multiple days straight without rotating.
# The actual permanent fix is a named Cloudflare Tunnel bound to a real domain (tracked
# separately, pending a free is-a.dev subdomain). The URL is logged here and in the systemd
# journal (`journalctl -u contxt-tunnel -f`) - look for the "https://....trycloudflare.com" line.
set -euo pipefail

LOG_DIR="/home/dahrs/contxt/logs"
mkdir -p "$LOG_DIR"

/home/dahrs/.local/bin/cloudflared tunnel --url http://127.0.0.1:8001 2>&1 | tee -a "$LOG_DIR/tunnel.log"

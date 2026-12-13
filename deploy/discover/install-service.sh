#!/usr/bin/env bash
# Install the lp-discover API as a systemd user service: `make discover-install`.
# Points the unit at this checkout, writes a starter config if there is none,
# and starts the service. Run it on the machine that has the music.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
checkout="$(cd "$here/../.." && pwd)"
units="$HOME/.config/systemd/user"
conf="${LP_DISCOVER_CONFIG:-$HOME/.config/lp-discover/config.yml}"

if [ ! -x "$checkout/.venv/bin/python" ]; then
    echo "no $checkout/.venv: create it first (python -m venv .venv && .venv/bin/pip install -r requirements.txt)" >&2
    exit 1
fi

if [ ! -f "$conf" ]; then
    mkdir -p "$(dirname "$conf")"
    cat > "$conf" <<'EOF'
# lp-discover settings; see lpdiscover/config.py for every key.
music_path: ~/Music
# 0.0.0.0 so a web front end elsewhere (a cluster) can reach the API.
host: 0.0.0.0
port: 8420
EOF
    echo "wrote $conf: set music_path, then run this again"
    exit 0
fi

mkdir -p "$units"
sed "s|@CHECKOUT@|$checkout|g" "$here/lp-discover.service" > "$units/lp-discover.service"
systemctl --user daemon-reload
systemctl --user enable --now lp-discover.service
systemctl --user restart lp-discover.service
echo "installed $units/lp-discover.service (checkout: $checkout, config: $conf)"
echo "logs: journalctl --user -u lp-discover -f"

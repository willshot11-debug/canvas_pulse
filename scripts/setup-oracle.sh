#!/usr/bin/env bash
# Canvas Pulse — Oracle Cloud Always Free setup script.
#
# Run ONCE on the VM, as the ubuntu user, AFTER cloning the repo:
#   git clone https://github.com/willshot11-debug/canvas_pulse.git ~/canvas-pulse
#   cd ~/canvas-pulse
#   DOMAIN=canvaspulse.duckdns.org ./scripts/setup-oracle.sh
#
# What it does:
#   1. Installs Python 3.12, git, and Caddy (HTTPS reverse proxy).
#   2. Creates the venv and installs the app's requirements.
#   3. Creates /etc/canvas-pulse.env with generated secrets
#      (CANVAS_PULSE_KEY + CRON_SECRET) — edit it to add GEMINI_API_KEY.
#   4. Installs + starts the systemd service (app on 127.0.0.1:8000).
#   5. Installs the Caddyfile for $DOMAIN and starts Caddy (auto HTTPS).
#   6. Opens ports 80/443 in the VM's own firewall and sets the
#      timezone to America/Los_Angeles (so the 8:00 AM cron is PT).
#   7. Adds a daily 8:00 AM PT cron job that builds everyone's briefing.
#
# It does NOT do the Oracle console steps — create the VM and open
# ports 80/443 in the VCN security list first (see ORACLE_DEPLOY.md).
# Safe to re-run: it skips what already exists and restarts services.
set -euo pipefail

DOMAIN="${DOMAIN:-}"
if [ -z "$DOMAIN" ]; then
    echo "Usage: DOMAIN=your-domain ./scripts/setup-oracle.sh"
    echo "  e.g. DOMAIN=canvaspulse.duckdns.org ./scripts/setup-oracle.sh"
    exit 1
fi

APP_DIR="$HOME/canvas-pulse/app"
ENV_FILE="/etc/canvas-pulse.env"

echo "== Canvas Pulse setup for $DOMAIN =="

# --- 1. System packages -------------------------------------------------
sudo apt-get update -qq
sudo apt-get install -y -qq python3.12 python3.12-venv git curl \
    debian-keyring debian-archive-keyring apt-transport-https cron \
    iptables-persistent >/dev/null

# Caddy (official repo) — automatic HTTPS.
if ! command -v caddy >/dev/null 2>&1; then
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
        | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
        | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
    sudo apt-get update -qq
    sudo apt-get install -y -qq caddy >/dev/null
fi

# --- 2. App venv --------------------------------------------------------
cd "$APP_DIR"
if [ ! -d .venv ]; then
    python3.12 -m venv .venv
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
# Icons generate on first server start (see static/icons.py).

# --- 3. Secrets ---------------------------------------------------------
# Generated once, stored root-owned 600. Losing CANVAS_PULSE_KEY means
# every user must re-sign-in (tokens become unreadable) — back this
# file up somewhere safe, never into the repo.
if [ ! -f "$ENV_FILE" ]; then
    echo "Creating $ENV_FILE (generated secrets)..."
    FERNET_KEY=$(.venv/bin/python -c \
        "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
    CRON_SECRET=$(.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(32))")
    sudo tee "$ENV_FILE" >/dev/null <<EOF
CANVAS_PULSE_KEY=$FERNET_KEY
CRON_SECRET=$CRON_SECRET
SESSION_COOKIE_SECURE=1
CANVAS_HOST=https://sdsu.instructure.com
SCHOOL_NAME=San Diego State University
# GEMINI_API_KEY=   # optional: free key from aistudio.google.com
EOF
    sudo chmod 600 "$ENV_FILE"
    echo "Secrets saved. Your CRON_SECRET (keep it private):"
    echo "  $CRON_SECRET"
else
    echo "$ENV_FILE already exists — keeping it (edit to add GEMINI_API_KEY)."
fi

# --- 4. systemd service -------------------------------------------------
sudo cp "$APP_DIR/canvas-pulse.service" /etc/systemd/system/canvas-pulse.service
sudo systemctl daemon-reload
sudo systemctl enable --now canvas-pulse.service

# --- 5. Caddy (HTTPS) ---------------------------------------------------
sudo sed "s/YOUR_DOMAIN/$DOMAIN/" "$APP_DIR/Caddyfile" \
    | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo systemctl enable --now caddy.service
sudo systemctl reload caddy.service || sudo systemctl restart caddy.service

# --- 6. Firewall + timezone ---------------------------------------------
# Oracle Ubuntu images block everything except SSH (22) in iptables.
sudo iptables -C INPUT -p tcp --dport 80 -j ACCEPT 2>/dev/null \
    || sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
sudo iptables -C INPUT -p tcp --dport 443 -j ACCEPT 2>/dev/null \
    || sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save >/dev/null 2>&1 || true
sudo timedatectl set-timezone America/Los_Angeles

# --- 7. Daily briefing cron (8:00 AM PT, pre-builds every report) ------
CRON_LINE='0 8 * * * set -a; . /etc/canvas-pulse.env; set +a; curl -s -X POST -H "X-Cron-Secret: $CRON_SECRET" http://127.0.0.1:8000/run-daily >/dev/null 2>&1'
( crontab -l 2>/dev/null | grep -v "run-daily" ; echo "$CRON_LINE" ) | crontab -

echo ""
echo "== Done =="
echo "  App:      systemctl status canvas-pulse"
echo "  HTTPS:    https://$DOMAIN  (certificate takes a minute)"
echo "  Logs:     journalctl -u canvas-pulse -f"
echo "  Update:   bash scripts/update-oracle.sh  (git pull + restart)"
echo "  Secrets:  sudo cat /etc/canvas-pulse.env  (back it up, keep it private)"

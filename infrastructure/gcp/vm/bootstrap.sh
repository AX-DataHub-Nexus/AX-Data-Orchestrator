#!/usr/bin/env bash
# UNTESTED: not run on a real e2-micro yet. One-time host setup for the production VM (ADR-0015 §1·§5, review C1·H7·M1).
# Debian 12, run as root from the repo checkout at /opt/udcp:   sudo /opt/udcp/infrastructure/gcp/vm/bootstrap.sh
# Idempotent. It does NOT start the app, touch GCP resources or read secrets. The GCP side (VM, service account,
# firewall 80/443 + IAP-only SSH, OS Login) is the gcloud sheet in docs/operations/deploy.md §1.
# Never add `set -x`.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "bootstrap: run as root" >&2; exit 1; }
REPO=${REPO:-/opt/udcp}
NIC=${NIC:-$(ip -o route show default | awk '{print $5; exit}')}  # GCE Debian: usually ens4
[ -d "$REPO/infrastructure/gcp/secrets" ] || { echo "bootstrap: repo not at $REPO" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive

echo "== packages: Docker Engine (docker.com apt repo), zram, unattended-upgrades"
apt-get update -q
apt-get install -yq ca-certificates curl gnupg zram-tools unattended-upgrades apt-listchanges iptables
install -m 0755 -d /etc/apt/keyrings
if [ ! -s /etc/apt/keyrings/docker.asc ]; then
  curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
fi
# shellcheck disable=SC1091  # os-release exists on Debian
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $VERSION_CODENAME stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update -q
apt-get install -yq docker-ce docker-ce-cli containerd.io docker-compose-plugin

echo "== logs: journald driver, capped at 300M on disk (ADR-0015 §5: logs stay on the VM, nothing is shipped)"
mkdir -p /etc/docker /etc/systemd/journald.conf.d
cat > /etc/docker/daemon.json <<'JSON'
{"log-driver": "journald", "live-restore": true}
JSON
printf '[Journal]\nSystemMaxUse=300M\n' > /etc/systemd/journald.conf.d/udcp.conf
systemctl restart systemd-journald

echo "== memory: zram 512M (zstd, used first) + 1G swap file (ADR-0015 §1, P0 측정 결과)"
printf 'ALGO=zstd\nSIZE=512\nPRIORITY=100\n' > /etc/default/zramswap
systemctl enable --now zramswap.service || systemctl restart zramswap.service
if [ ! -f /swapfile ]; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null
fi
grep -qx /swapfile <<< "$(swapon --show=NAME --noheadings)" || swapon -p 10 /swapfile
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw,pri=10 0 0' >> /etc/fstab
# No core dumps anywhere: the KEK is in api/worker memory (review C1.5). Disk swap can still hold it (documented risk).
cat > /etc/sysctl.d/90-udcp.conf <<'SYS'
vm.swappiness=100
kernel.core_pattern=|/bin/false
fs.suid_dumpable=0
SYS
sysctl -q --system

echo "== security updates: unattended-upgrades with reboot at 19:00 UTC (04:00 KST), review H7"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT
cat > /etc/apt/apt.conf.d/52udcp-unattended <<'APT'
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "19:00";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
APT
systemctl enable --now unattended-upgrades.service

echo "== SSH: keys only (GCP side: OS Login + IAP range 35.235.240.0/20 only, deploy.md §1)"
printf 'PasswordAuthentication no\nPermitRootLogin no\nKbdInteractiveAuthentication no\n' > /etc/ssh/sshd_config.d/90-udcp.conf
sshd -t && systemctl reload ssh

echo "== host units: metadata block (C1), KEK fetch (P1), NIC tx counter (ADR-0015 §8.1)"
install -m 0644 "$REPO/infrastructure/gcp/secrets/udcp-metadata-block.service" /etc/systemd/system/
install -m 0644 "$REPO/infrastructure/gcp/secrets/udcp-secrets.service" /etc/systemd/system/
cat > /etc/systemd/system/udcp-nic.service <<UNIT
[Unit]
Description=UDCP: host NIC tx_bytes for the free-tier egress counter
[Service]
Type=oneshot
ExecStart=/bin/sh -c 'mkdir -p /run/udcp-nic && cat /sys/class/net/$NIC/statistics/tx_bytes > /run/udcp-nic/.tx && mv /run/udcp-nic/.tx /run/udcp-nic/tx_bytes'
UNIT
cat > /etc/systemd/system/udcp-nic.timer <<'UNIT'
[Timer]
OnBootSec=10
OnUnitActiveSec=30
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now docker.service udcp-metadata-block.service udcp-nic.timer
systemctl enable udcp-secrets.service  # starts at boot; needs /etc/udcp/secrets.env (GCP_PROJECT) first, deploy.md §2
if [ -f /etc/udcp/secrets.env ]; then systemctl start udcp-secrets.service; else echo "bootstrap: /etc/udcp/secrets.env missing, KEK not fetched yet"; fi

echo "== check: a container must NOT reach the metadata server, but DNS must still work"
"$REPO/infrastructure/gcp/vm/check-metadata.sh" || { echo "bootstrap: FAIL" >&2; exit 1; }
echo "swap:"; swapon --show
echo "Re-run 'make verify-prod' after a reboot and after 'systemctl restart docker' (review C1.3)."

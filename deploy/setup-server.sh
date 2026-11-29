#!/usr/bin/env bash
# Prepare the Ubuntu EC2 host. Run once as the administrator with sudo.
set -euo pipefail

if [[ "$EUID" -ne 0 ]]; then
    echo "Run this script with sudo." >&2
    exit 1
fi

# Docker publishes a separate package suite for each Ubuntu release.
source /etc/os-release
architecture="$(dpkg --print-architecture)"
case "${ID:-}:${VERSION_ID:-}:${VERSION_CODENAME:-}:$architecture" in
    ubuntu:24.04:noble:amd64 | ubuntu:26.04:resolute:amd64) ;;
    *)
        echo "Warmline host setup expects Ubuntu 24.04 or 26.04 on x86-64." >&2
        exit 1
        ;;
esac

# Add 2 GiB of swap before package installation on the 1 GiB instance.
# Build it in a private temporary file so an interrupted write can be retried.
if [[ ! -e /swapfile ]]; then
    swap_tmp="$(mktemp /swapfile.warmline.XXXXXX)"
    trap 'rm -f -- "$swap_tmp"' EXIT
    dd if=/dev/zero of="$swap_tmp" bs=1M count=2048 status=progress
    mkswap "$swap_tmp"
    mv -- "$swap_tmp" /swapfile
    trap - EXIT
fi
if ! swapon --show=NAME --noheadings --raw | grep -Fxq /swapfile; then
    swapon /swapfile
fi
if ! grep -Eq '^[[:space:]]*/swapfile[[:space:]]' /etc/fstab; then
    printf '\n/swapfile none swap sw 0 0\n' >> /etc/fstab
fi

# Install the host tools and add Docker's signed Ubuntu package repository.
apt-get update
apt-get install -y ca-certificates curl unzip certbot unattended-upgrades
install -d -m 0755 /etc/apt/keyrings
curl -fsSL --retry 3 https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod 0644 /etc/apt/keyrings/docker.asc
cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $VERSION_CODENAME
Components: stable
Architectures: $architecture
Signed-By: /etc/apt/keyrings/docker.asc
EOF

# Cap Docker logs at three 10 MiB files per container. Preserve unrelated settings.
install -d -m 0755 /etc/docker
docker_config_changed="$(python3 - <<'PY'
import json
from pathlib import Path

path = Path('/etc/docker/daemon.json')
before = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
options = before.get('log-opts', {}) if before.get('log-driver', 'json-file') == 'json-file' else {}
after = {
    **before,
    'log-driver': 'json-file',
    'log-opts': {**options, 'max-size': '10m', 'max-file': '3'},
}
if after != before:
    temporary = path.with_suffix('.warmline.tmp')
    temporary.write_text(json.dumps(after, indent=2) + '\n', encoding='utf-8')
    temporary.chmod(0o600)
    temporary.replace(path)
    print('yes')
PY
)"
if [[ "$docker_config_changed" == yes ]] && systemctl is-active --quiet docker.service; then
    systemctl restart docker.service
fi
apt-get update
apt-get install -y --no-install-recommends docker-ce docker-ce-cli containerd.io docker-compose-plugin
systemctl enable --now docker.service

# Use the same official AWS CLI installer on both releases for the backup scripts.
if ! command -v aws >/dev/null; then
    (
        install_dir="$(mktemp -d)"
        trap 'rm -rf -- "$install_dir"' EXIT
        curl -fsSL --retry 3 https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip \
            -o "$install_dir/awscliv2.zip"
        unzip -q "$install_dir/awscliv2.zip" -d "$install_dir"
        "$install_dir/aws/install"
    )
fi

# Keep the deployment and backup directories private to root.
# The deploy user starts without sudo or Docker group access.
if ! id warmline-deploy >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash warmline-deploy
fi
install -d -o root -g root -m 0700 /opt/warmline /var/backups/warmline
install -d -o root -g root -m 0755 /opt/warmline/webroot

# Require SSH keys and keep root login disabled. Validate before reloading sshd.
cat > /etc/ssh/sshd_config.d/00-warmline.conf <<'EOF'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
EOF
sshd -t
if systemctl is-active --quiet ssh.service; then
    systemctl reload ssh.service
fi

# Allow daily Ubuntu security updates and schedule Certbot's renewal checks.
cat > /etc/apt/apt.conf.d/52warmline-auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
systemctl enable --now apt-daily.timer apt-daily-upgrade.timer certbot.timer

# Print the host checks without reading secrets or contacting the AWS API.
echo 'Warmline host setup checks'
docker version --format 'Docker Engine {{.Server.Version}}'
docker compose version
docker info --format 'Docker log driver: {{.LoggingDriver}}'
certbot --version
aws --version
swapon --show
systemctl is-active apt-daily.timer apt-daily-upgrade.timer certbot.timer
sshd -T | grep -E '^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication) '
id warmline-deploy
stat -c '%a %U:%G %n' /opt/warmline /var/backups/warmline

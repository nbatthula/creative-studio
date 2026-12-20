#!/bin/bash
# EC2 first-boot script (paste into Advanced details -> User data).
# Installs Creative Studio and enables the service. Does NOT start it:
# the service needs /opt/studio/.env (API keys) first. Keys never go in user data.
set -euxo pipefail

REPO_URL="https://github.com/nbatthula/creative-studio.git"
BRANCH="main"

dnf install -y git python3.11 python3.11-pip

# t2.micro/small: give the build some swap.
if [ ! -f /swapfile ]; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
fi

cd /opt
rm -rf studio
git clone --depth 1 --branch "$BRANCH" "$REPO_URL" studio
chown -R ec2-user:ec2-user /opt/studio

sudo -u ec2-user bash -c '
  set -e
  cd /opt/studio
  python3.11 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -e .
  # Template for the secrets file. Fill it in by hand over SSH, then start the service.
  [ -f .env ] || cp .env.example .env
  chmod 600 .env
'

cp /opt/studio/deploy/ec2/creative-studio.service /etc/systemd/system/creative-studio.service
systemctl daemon-reload
systemctl enable creative-studio

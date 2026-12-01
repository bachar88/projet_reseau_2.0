#!/usr/bin/env bash
# Installation reproductible (ENF6) - a lancer UNE fois sur une VM Ubuntu 22.04 ou 24.04 :
#   sudo bash infra/install.sh
# - outils systeme via apt (Mininet, Open vSwitch, iperf3, tcpdump, tshark)
# - Ryu dans un venv Python 3.9 isole (.venv-ryu), car Ryu 4.34 ne tourne pas
#   avec le Python 3.10/3.12 du systeme (conflit eventlet).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)

echo "== 1/4 Paquets systeme"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    mininet openvswitch-switch iperf3 tcpdump tshark iputils-ping \
    iproute2 ethtool curl git python3-pip python3-pandas python3-matplotlib
systemctl enable --now openvswitch-switch 2>/dev/null || \
    /usr/share/openvswitch/scripts/ovs-ctl start --system-id=random

echo "== 2/4 uv (gestionnaire Python) + Python 3.9"
if ! command -v uv >/dev/null; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi
uv python install 3.9

echo "== 3/4 Venv Ryu (.venv-ryu)"
rm -rf .venv-ryu
uv venv -q -p 3.9 .venv-ryu
export VIRTUAL_ENV="$ROOT/.venv-ryu"
# setuptools ancien obligatoire pour construire ryu (pbr)
uv pip install -q "setuptools==58.0.4" "pbr<6" wheel
uv pip install -q --no-build-isolation -r infra/requirements-ryu.txt
# le depot appartient a l'utilisateur, pas a root
[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER": .venv-ryu

echo "== 4/4 Verification"
bash infra/check_env.sh

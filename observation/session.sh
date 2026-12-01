#!/usr/bin/env bash
# Semaine 4 - Capture OpenFlow + reseau SDN en une commande.
#
# Demarre tcpdump (lo, port 6653) PUIS lance "./run.sh sdn" : le controleur
# et les commutateurs se connectent alors que la capture ecoute deja, donc
# le handshake est bien enregistre.
#
# Usage (depuis la racine du depot) :
#   sudo ./observation/session.sh [etiquette] [options de topo_sdn.py]
#   sudo ./observation/session.sh session --pingall    (pingAll avant la CLI)
#   USERSPACE=1 sudo -E ./observation/session.sh [etiquette]   (datapath userspace)
#
# Quand vous quittez la CLI Mininet, run.sh arrete le controleur et ce script
# arrete la capture. Resultat : observation/captures/of_<etiquette>.pcap

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ $EUID -ne 0 ]]; then
    echo "Lancer avec sudo depuis la racine du depot." >&2
    exit 1
fi

LABEL="${1:-session}"
[[ $# -gt 0 ]] && shift   # le reste est transmis a topo_sdn.py
mkdir -p observation/captures
OUT="observation/captures/of_${LABEL}.pcap"

tcpdump -i lo -U -Z root -w "$OUT" "tcp port 6653" >/dev/null 2>&1 &
TPID=$!

finish() {
    kill "$TPID" 2>/dev/null
    wait "$TPID" 2>/dev/null
    if [[ -n "${SUDO_USER:-}" && -f "$OUT" ]]; then
        chown "$SUDO_USER":"$SUDO_USER" "$OUT" || true
    fi
    echo
    echo "[session] capture : $OUT"
}
trap finish EXIT

sleep 1   # laisser tcpdump s'initialiser avant le controleur
echo "[session] capture en cours -> $OUT"
./run.sh sdn "$@"

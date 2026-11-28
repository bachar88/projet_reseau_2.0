#!/usr/bin/env bash
# Semaine 4 - Resume lisible d'une capture OpenFlow : un message par ligne.
# Sert a reperer les numeros de trames avant d'annoter dans Wireshark.
#
# Usage : ./observation/summarize_pcap.sh <fichier.pcap> [filtre] [--count]
#   ex. : ./observation/summarize_pcap.sh observation/captures/of_session.pcap
#         ./observation/summarize_pcap.sh observation/captures/of_session.pcap \
#               "openflow_v4 && !lldp"
#         ./observation/summarize_pcap.sh observation/captures/of_session.pcap \
#               "openflow_v4" --count
#
# Lecture du sens : port source 6653 = controleur -> commutateur,
#                   port destination 6653 = commutateur -> controleur.
# Necessite tshark : sudo apt install -y tshark

set -euo pipefail

PCAP="${1:-}"
FILTER="${2:-openflow_v4}"
MODE="${3:-}"

if [[ -z "$PCAP" || ! -f "$PCAP" ]]; then
    echo "Usage : $0 <fichier.pcap> [filtre] [--count]" >&2
    exit 1
fi
if ! command -v tshark >/dev/null 2>&1; then
    echo "tshark absent : sudo apt install -y tshark" >&2
    exit 1
fi

if [[ "$MODE" == "--count" ]]; then
    # Nombre de messages par type (colonne Info de Wireshark)
    tshark -r "$PCAP" -Y "$FILTER" -T fields -e _ws.col.Info 2>/dev/null \
        | sed 's/ *$//' | sort | uniq -c | sort -rn
else
    tshark -r "$PCAP" -Y "$FILTER" -T fields \
        -e frame.number -e frame.time_relative \
        -e tcp.srcport -e tcp.dstport -e _ws.col.Info \
        -E separator=' | ' -E header=y 2>/dev/null
fi

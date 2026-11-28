#!/usr/bin/env bash
# Semaine 4 - Capture du canal OpenFlow (controleur <-> commutateurs).
#
# Les commutateurs OVS et Ryu dialoguent en TCP sur 127.0.0.1:6653,
# donc on capture sur l'interface de bouclage "lo".
#
# IMPORTANT : lancer ce script AVANT le controleur et AVANT la topologie,
# sinon le handshake (Hello, Features) est deja passe et n'est pas capture.
# Avec le depot : demarrer ce script, puis dans un autre terminal
# "sudo ./run.sh sdn". (Raccourci : sudo ./observation/session.sh fait les deux.)
#
# Usage : sudo ./observation/capture_openflow.sh <etiquette>
#   ex. : sudo ./observation/capture_openflow.sh session
# Arret : Ctrl+C. Resultat : observation/captures/of_<etiquette>.pcap

set -euo pipefail

LABEL="${1:-}"
if [[ -z "$LABEL" ]]; then
    echo "Usage : sudo $0 <etiquette>" >&2
    exit 1
fi
if [[ $EUID -ne 0 ]]; then
    echo "Ce script doit etre lance avec sudo (capture sur lo)." >&2
    exit 1
fi

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/captures"
mkdir -p "$DIR"
OUT="$DIR/of_${LABEL}.pcap"

# A la sortie, rendre le fichier a l'utilisateur qui a lance sudo
# (pour pouvoir l'ouvrir dans Wireshark et le commiter sans sudo).
fix_owner() {
    if [[ -n "${SUDO_USER:-}" && -f "$OUT" ]]; then
        chown "$SUDO_USER":"$SUDO_USER" "$OUT" || true
    fi
    echo
    echo "[capture] fichier : $OUT"
}
trap fix_owner EXIT

echo "[capture] ecoute sur lo, tcp port 6653 -> $OUT"
echo "[capture] lancer maintenant le controleur, puis la topologie. Ctrl+C pour arreter."

# -U : ecriture paquet par paquet (rien n'est perdu si on coupe)
# -Z root : ne pas abandonner les privileges (evite "Permission denied" a l'ecriture)
tcpdump -i lo -U -Z root -w "$OUT" "tcp port 6653"

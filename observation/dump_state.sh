#!/usr/bin/env bash
# Semaine 4 - Releve de l'etat OpenFlow des 4 commutateurs.
#
# Pour chaque commutateur : ports (show), regles (dump-flows),
# compteurs de ports (dump-ports) et groupes (dump-groups).
# A lancer pendant que la topologie tourne (Mininet ouvert).
#
# Usage : sudo ./observation/dump_state.sh <etiquette>
#   ex. : sudo ./observation/dump_state.sh apres_pingall
#         sudo ./observation/dump_state.sh pendant_iperf
# Resultat : observation/dumps/state_<etiquette>.txt (et affichage ecran)

set -uo pipefail

LABEL="${1:-}"
if [[ -z "$LABEL" ]]; then
    echo "Usage : sudo $0 <etiquette>" >&2
    exit 1
fi
if [[ $EUID -ne 0 ]]; then
    echo "Ce script doit etre lance avec sudo (ovs-ofctl)." >&2
    exit 1
fi

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/dumps"
mkdir -p "$DIR"
OUT="$DIR/state_${LABEL}.txt"

SWITCHES="s1 s2 s3 s4"
OF="ovs-ofctl -O OpenFlow13"

{
    echo "=== $(date '+%F %T') | etiquette : $LABEL ==="
    echo
    echo "### ovs-vsctl show (les 4 commutateurs doivent etre connectes au controleur)"
    ovs-vsctl show

    for s in $SWITCHES; do
        echo
        echo "##################### $s #####################"
        echo "--- show (numerotation des ports : comparer au tableau 3 du rapport)"
        $OF show "$s"
        echo
        echo "--- dump-flows (priorites, cookies, compteurs n_packets)"
        $OF dump-flows "$s"
        echo
        echo "--- dump-ports (trafic par lien)"
        $OF dump-ports "$s"
        echo
        echo "--- dump-groups (vide tant que le fast-failover n'est pas realise)"
        $OF dump-groups "$s"
    done
} 2>&1 | tee "$OUT"

# Journaux cote controleur (results/ a la racine du depot) : ils permettent de
# recouper la capture (switch_connected, arp_flood, arp_proxy_reply, temps
# d'installation des regles...).
RES="$(dirname "$(dirname "${BASH_SOURCE[0]}")")/results"
RES="$(cd "$RES" 2>/dev/null && pwd || echo "$RES")"
for f in events.csv topology_state.json controller.log; do
    if [[ -f "$RES/$f" ]]; then
        cp "$RES/$f" "$DIR/${f%.*}_${LABEL}.${f##*.}"
        echo "[dump] copie de results/$f -> dumps/${f%.*}_${LABEL}.${f##*.}"
    fi
done

if [[ -n "${SUDO_USER:-}" ]]; then
    chown -R "$SUDO_USER":"$SUDO_USER" "$DIR" || true
fi
echo
echo "[dump] fichier : $OUT"

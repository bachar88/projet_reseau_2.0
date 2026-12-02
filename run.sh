#!/usr/bin/env bash
# Lanceur en une commande (EF12). A lancer avec sudo depuis la racine du depot.
#
#   sudo ./run.sh sdn        reseau SDN + controleur Ryu, puis CLI Mininet
#   sudo ./run.sh classic    reseau classique (STP), puis CLI Mininet
#   sudo ./run.sh t1         test T1 (ports + debits/delais) sur les deux reseaux
#   sudo ./run.sh t2t4       controleur + tests T2, T3, T4
#   sudo ./run.sh baseline       mesures de reference STP (ping, iperf3, reconvergence)
#   sudo ./run.sh campaign       campagne SC0-SC3 complete (STP + SDN)
#   sudo ./run.sh campaign-tracked campagne complete + archive dans report/campaign_raw/
#   sudo ./run.sh campaign-quick campagne courte pour verification locale
#   sudo ./run.sh eval           benchmark SDN complet SC0-SC6 + metriques transversales
#   ./run.sh report-week78      rapports, graphiques et matrice ENF1-ENF9
#   sudo ./run.sh demo           demo live SC0/SC1/SC2
#   sudo ./run.sh stop           arrete tout (controleur + nettoyage Mininet)
#
# Option : USERSPACE=1 sudo -E ./run.sh ...  (datapath OVS userspace, sans
# module noyau openvswitch). Les autres arguments sont transmis au script Python.
set -uo pipefail
cd "$(dirname "$0")"
ROOT=$(pwd)
RYU="$ROOT/.venv-ryu/bin/ryu-manager"
PY=/usr/bin/python3
LOG="$ROOT/results/controller.log"
PIDFILE=/tmp/sdn_ryu.pid
UOPT=""; [ "${USERSPACE:-0}" = "1" ] && UOPT="--userspace"
mkdir -p results

cmd=${1:-help}; shift || true
if [ "$cmd" = report-week78 ]; then
  [ "$(id -u)" -ne 0 ] || {
    echo "Ne pas utiliser sudo pour générer les rapports (évite les fichiers appartenant à root)."
    exit 1
  }
  $PY measurements/plot_comparison.py; rc1=$?
  $PY measurements/verify_enf.py; rc2=$?
  exit $(( rc1 || rc2 ))
fi

[ "$(id -u)" -eq 0 ] || { echo "Lancer cette commande avec sudo"; exit 1; }

cleanup_mn() { mn -c >/dev/null 2>&1; }

stop_ctrl() {
  if [ -f "$PIDFILE" ]; then kill "$(cat $PIDFILE)" 2>/dev/null; rm -f "$PIDFILE"; fi
  pkill -f "ryu-manager.*sdn_controller.py" 2>/dev/null || true
}

start_ctrl() {
  stop_ctrl
  rm -f results/topology_state.json
  # Le controleur doit ecouter AVANT la connexion des commutateurs (rapport 9.1)
  "$RYU" --observe-links --ofp-tcp-listen-port 6653 \
         controller/sdn_controller.py >"$LOG" 2>&1 &
  echo $! > "$PIDFILE"
  for _ in $(seq 1 40); do
    ss -ltn 2>/dev/null | grep -q ':6653 ' && { echo "*** Controleur Ryu pret (log : $LOG)"; return 0; }
    sleep 0.25
  done
  echo "*** ERREUR : le controleur n'ecoute pas sur 6653, voir $LOG"; tail -20 "$LOG"; return 1
}

trap 'stop_ctrl' EXIT

case "$cmd" in
  sdn)      cleanup_mn; start_ctrl || exit 1
            $PY topo/topo_sdn.py $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  classic)  cleanup_mn; $PY topo/topo_classique.py $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  t1)       cleanup_mn; $PY tests/t1_topology.py --mode classic $UOPT "$@"; r1=$?
            cleanup_mn; start_ctrl || exit 1
            $PY tests/t1_topology.py --mode sdn $UOPT "$@"; r2=$?
            cleanup_mn; exit $(( r1 || r2 )) ;;
  t2t4)     cleanup_mn; start_ctrl || exit 1
            $PY tests/t2_t4_controller.py $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  t5)       cleanup_mn; start_ctrl || exit 1
            $PY tests/t5_stats.py $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  failure)  cleanup_mn; start_ctrl || exit 1
            $PY tests/failure_injection.py $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  baseline) cleanup_mn; $PY measurements/baseline_stp.py $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  campaign) cleanup_mn; start_ctrl || exit 1
            $PY measurements/campaign.py --mode both $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  campaign-tracked)
            cleanup_mn; start_ctrl || exit 1
            $PY measurements/campaign.py --mode both $UOPT "$@"; rc=$?
            cleanup_mn
            TRACK_DIR="$ROOT/report/campaign_raw"
            mkdir -p "$TRACK_DIR"
            [ -f "$ROOT/results/campaign/summary.csv" ] && cp "$ROOT/results/campaign/summary.csv" "$TRACK_DIR/summary.csv"
            [ -f "$ROOT/results/events.csv" ] && cp "$ROOT/results/events.csv" "$TRACK_DIR/events.csv"
            [ -f "$ROOT/results/env_versions.txt" ] && cp "$ROOT/results/env_versions.txt" "$TRACK_DIR/env_versions.txt"
            [ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER": "$TRACK_DIR"
            echo "*** Archive versionnable ecrite dans $TRACK_DIR"
            exit $rc ;;
  campaign-quick) cleanup_mn; start_ctrl || exit 1
            $PY measurements/campaign.py --quick --mode both $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  eval)     cleanup_mn; start_ctrl || exit 1
            $PY measurements/eval_sdn.py $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  demo) cleanup_mn; start_ctrl || exit 1
            $PY demo_live.py $UOPT "$@"; rc=$?; cleanup_mn; exit $rc ;;
  stop)     stop_ctrl; cleanup_mn ;;
  *)        sed -n '2,13p' "$0"; exit 1 ;;
esac

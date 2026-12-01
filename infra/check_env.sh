#!/usr/bin/env bash
# Affiche et enregistre les versions des outils (lecture seule).
# Sortie : results/env_versions.txt (a joindre au rapport, ENF6).
cd "$(dirname "$0")/.."
OUT=results/env_versions.txt
mkdir -p results
{
  echo "date: $(date -Iseconds)"
  echo "os: $(. /etc/os-release; echo "$PRETTY_NAME")"
  echo "kernel: $(uname -r)"
  echo "mininet: $(mn --version 2>&1)"
  echo "ovs: $(ovs-vsctl --version | head -1)"
  echo "iperf3: $(iperf3 --version | head -1)"
  echo "tcpdump: $(tcpdump --version 2>&1 | head -1)"
  echo "tshark: $(tshark --version 2>/dev/null | head -1)"
  echo "python-systeme: $(/usr/bin/python3 -V 2>&1)"
  echo "python-ryu: $(.venv-ryu/bin/python -V 2>&1)"
  echo "ryu: $(.venv-ryu/bin/ryu-manager --version 2>&1 | tail -1)"
  echo "eventlet: $(.venv-ryu/bin/python -c 'import eventlet;print(eventlet.__version__)' 2>&1)"
  echo "module-noyau-openvswitch: $(lsmod 2>/dev/null | grep -q '^openvswitch' && echo oui || echo 'non (utiliser --userspace)')"
} | tee "$OUT"
# Test de demarrage de Ryu (3 s), detecte les conflits Python/eventlet
if timeout 3 .venv-ryu/bin/ryu-manager --ofp-tcp-listen-port 16653 \
        ryu.app.simple_switch_13 >/tmp/ryu_check.log 2>&1; [ $? -eq 124 ]; then
  echo "ryu-demarrage: OK" | tee -a "$OUT"
else
  echo "ryu-demarrage: ECHEC (voir /tmp/ryu_check.log)" | tee -a "$OUT"; exit 1
fi

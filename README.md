# Projet 7 — Réseau SDN et routage programmable (GL3 Réseaux, INSAT)

Mininet + Open vSwitch + Ryu (OpenFlow 1.3). Comparaison réseau classique (STP) / réseau SDN
sur la topologie en losange s1–s4 avec lien transversal s2–s3 (voir le rapport de conception).

## Arborescence

```
config/topology.json        source unique : hôtes, ports, débits, délais, chemins A–D
infra/install.sh            installation figée (apt + Ryu dans .venv-ryu en Python 3.9)
infra/check_env.sh          versions -> results/env_versions.txt + test de démarrage de Ryu
infra/requirements-ryu.txt  versions Python figées du contrôleur
topo/topo_common.py         construction Mininet commune (lit topology.json)
topo/topo_classique.py      réseau de référence : OVS standalone + STP
topo/topo_sdn.py            réseau SDN : OVS OpenFlow13 secure + RemoteController
controller/                 application Ryu (un fichier par module du rapport)
  sdn_controller.py         point d'entrée, aiguillage des événements
  topology_manager.py       graphe LLDP + attributs de topology.json
  host_tracker.py           table des hôtes, ARP par procuration
  flow_programmer.py        règles de base / de chemin, Barrier, cookies
  metrics_logger.py         results/events.csv
measurements/baseline_stp.py  mesures de référence STP (latence, débit, reconvergence)
tests/t1_topology.py        T1 : ports + paramètres tc + mesure de bout en bout
tests/t2_t4_controller.py   T2, T3, T4
run.sh                      lanceur en une commande (EF12)
results/                    sorties (CSV, journaux) — non versionnées sauf .gitkeep
report/                     rapport technique final
docs/semaines-2-3.md        ce qui a été fait en S2–S3, résultats, points ouverts
```

## Installation (une fois, VM Ubuntu 22.04 ou 24.04)

```bash
sudo bash infra/install.sh
```

Ryu 4.34 ne fonctionne **qu'avec Python 3.9 + eventlet 0.30.2** : le script crée donc un venv
`.venv-ryu` en Python 3.9 (via `uv`), indépendant du Python du système utilisé par Mininet.

## Utilisation

```bash
sudo ./run.sh classic          # réseau STP + CLI Mininet
sudo ./run.sh sdn              # contrôleur + réseau SDN + CLI Mininet
sudo ./run.sh t1               # test T1 sur les deux réseaux
sudo ./run.sh t2t4             # tests T2, T3, T4
sudo ./run.sh t5               # mesure d'utilisation SDN et T5
sudo ./run.sh failure          # coupure/restauration d'un lien et reroutage
sudo ./run.sh baseline         # mesures de référence STP (~35 min ; --quick : ~4 min)
sudo ./run.sh stop             # arrêt + nettoyage
```

Sans module noyau `openvswitch` (WSL, conteneur) : `USERSPACE=1 sudo -E ./run.sh ...`

## Règles d'équipe

- Une branche par tâche, fusion dans `main` après passage des tests de la semaine.
- Toute modification de topologie passe par `config/topology.json`, jamais en dur dans le code.
- Si un paramètre de conception change, mettre à jour le rapport de conception dans la même PR.

## Semaines 5–6

`controller/stats_monitor.py` mesure les débits de ports et de flux. `controller/path_engine.py`
choisit le chemin offrant la plus grande capacité résiduelle, puis le plus court. Les seuils,
les tests et le comportement de reroutage sont décrits dans [docs/semaine-5-6.md](docs/semaine-5-6.md).

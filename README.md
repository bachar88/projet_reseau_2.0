# Projet 7 — Réseau SDN et routage programmable

Mininet + Open vSwitch + Ryu 4.34, comparaison réseau classique STP / SDN OpenFlow 1.3.

## 1. Prérequis

- VM Ubuntu 22.04 ou 24.04. L'installation a aussi été vérifiée sur Ubuntu 26.04.1 avec le module noyau Open vSwitch.
- Accès sudo pour Mininet, OVS et tc.
- Python 3 avec les outils du dépôt.
- Ryu installé dans `.venv-ryu` avec les versions figées du dépôt.

## 2. Installation reproductible

Depuis la racine du dépôt :

```bash
sudo bash infra/install.sh
bash infra/check_env.sh
sudo mn -c
```

`infra/check_env.sh` écrit `results/env_versions.txt`. Les versions sont celles à conserver dans les résultats finaux.

## 3. Architecture des fichiers

- `config/topology.json` : source unique de toute la topologie.
- `topo/` : construction commune Mininet, réseau STP et réseau SDN.
- `controller/` : modules Ryu TopologyManager, HostTracker, FlowProgrammer, StatsMonitor, PathEngine, EventManager, MetricsLogger.
- `tests/` : validation T1 à T5, injection de panne et tests complémentaires.
- `measurements/` : campagne SC0–SC3, graphiques et matrice ENF1–ENF9.
- `observation/` : scripts Wireshark/OpenFlow, captures annotées et dumps.
- `report/` : rapport final, matrice ENF1–ENF9 et figures.
- `run.sh` : lanceur unique demandé par EF12.

## 4. Utilisation rapide

Toutes les commandes sont lancées depuis la racine avec sudo :

```bash
sudo ./run.sh classic       # topologie STP + CLI Mininet
sudo ./run.sh sdn           # contrôleur Ryu + topologie SDN + CLI
sudo ./run.sh t1            # ports, tc, ping et iperf3
sudo ./run.sh t2t4          # T2, T3, T4
sudo ./run.sh t5            # statistiques vs trafic réel
sudo ./run.sh failure       # lien, flapping, partition, congestion
sudo ./run.sh baseline      # mesure STP complète (~35 min)
sudo ./run.sh campaign      # campagne SC0-SC3 complète
sudo ./run.sh campaign-quick # campagne courte pour essai local
./run.sh report-week78      # rapports, figures et vérification ENF1-ENF9
sudo ./run.sh demo          # démo live SC0/SC1/SC2
sudo ./run.sh stop          # arrêt du contrôleur et nettoyage
```

Pour un système sans module noyau OVS, ajouter `USERSPACE=1` :

```bash
USERSPACE=1 sudo -E ./run.sh sdn
USERSPACE=1 sudo -E ./run.sh campaign-quick
```

## 5. Réplication complète des semaines 7–8

1. Nettoyer l’environnement : `sudo mn -c`.
2. Vérifier les versions : `bash infra/check_env.sh`.
3. Exécuter les gates précédentes : `sudo ./run.sh t1`, `t2t4`, `t5`, `failure`.
4. Exécuter les mesures STP : `sudo ./run.sh baseline --quick` pour un essai ou sans `--quick` pour la campagne complète.
5. Démarrer et vérifier une campagne SDN : `sudo ./run.sh campaign-quick`.
6. Exécuter la campagne complète : `sudo ./run.sh campaign --repetitions 10 --duration 60`.
7. Générer les figures et la matrice, sans privilèges root : `./run.sh report-week78`.
8. Répéter la campagne sur une VM neuve puis comparer les moyennes ± écarts-types.

Le nombre de répétitions est configurable. Le lancement ci-dessus utilise 10 répétitions et 60 secondes d’iperf3 par scénario. Les fichiers JSON bruts et les métadonnées sont conservés dans `results/campaign/raw/`. Une collecte iperf3 incomplète arrête la campagne avec une erreur explicite au lieu d’enregistrer un débit vide comme s’il était valide.

## 6. Résultats attendus

Les sorties sont écrites sous `results/` :

- `results/campaign/summary.csv` : données normalisées des mesures.
- `results/campaign/*_ping.txt` : sorties ping brutes.
- `results/campaign/raw/<run_id>/` : JSON iperf3, codes de sortie et métadonnées.
- `results/events.csv` : événements Ryu, reroutages, statistiques et déviations.
- `results/env_versions.txt` : versions figées.
- `report/figures/` : graphiques matplotlib; `throughput_failure_timeline.png` aligne le débit iperf3 sur la coupure (t=0) lorsque les JSON d’intervalles sont disponibles.
- `report/ENF1-ENF9.md` et `.csv` : matrice vérifiée/à mesurer.
- `report/rapport_semaine7-8.md`, `.html` et `.pdf` : rapport recalculé depuis le dernier CSV.

## 7. Captures OpenFlow

Avec le réseau SDN actif dans un premier terminal, ouvrir un second terminal :

```bash
sudo tcpdump -i lo -U -w observation/captures/demo.pcap port 6653
```

Puis exécuter une panne ou la démo. Arrêter tcpdump avec Ctrl+C. Ajouter les captures Wireshark pertinentes et les traductions d’état `ovs-ofctl dump-flows` au rapport.

## 8. Démo live obligatoire

Durée recommandée : 15 minutes.

1. Lancer `sudo ./run.sh sdn`.
2. Montrer `pingAll`, les 5 liens et les règles initiales.
3. Lancer `sudo ./run.sh demo` pour SC0, puis SC1 avec deux flux.
4. Garder la démo sur SC2 : couper s2–s4, attendre le reroutage, montrer `events.csv`, restaurer le lien.
5. Conclure avec `ENF1-ENF9.md` et les graphiques réels.

## 9. Règles de cohérence

- Toute modification de topologie passe par `config/topology.json`.
- STP utilise les priorités fixes du rapport et 45 s de convergence.
- SDN utilise OpenFlow 1.3, `failMode=secure` et le contrôleur externe sur 6653.
- Ne pas remplacer une mesure non exécutée par une valeur simulée.
- Tous les résultats doivent être associés à l’environnement et aux versions enregistrées.

# Projet 7 — Routage Dynamique et Résilient dans les Réseaux Définis par Logiciel (SDN)

**INSAT GL3** — Conception, implémentation sous **Ryu 4.34 / OpenFlow 1.3** et évaluation comparative face au protocole **Spanning Tree (STP)** sur **Mininet / Open vSwitch**.  
_Encadrant : Pr. Kamel Karoui_

---

## 1. Prérequis

- VM Ubuntu 22.04, 24.04 ou 26.04.1 LTS (vérifiée sur noyau `7.0.0-44-generic` avec module noyau `openvswitch`).
- Accès `sudo` pour Mininet, Open vSwitch et `tc`.
- Python 3 système (`3.14.4` sur Ubuntu 26.04) pour Mininet et les scripts de mesure/tracé.
- Ryu `4.34` et `eventlet` `0.30.2` isolés dans `.venv-ryu` (Python `3.9.25`).

## 2. Installation reproductible

Depuis la racine du dépôt :

```bash
sudo bash infra/install.sh
bash infra/check_env.sh
sudo mn -c
```

`infra/check_env.sh` vérifie les versions installées, le module noyau `openvswitch` et le démarrage de Ryu, puis écrit `results/env_versions.txt`.

## 3. Architecture du dépôt

- `config/topology.json` : source unique de la topologie (4 commutateurs `s1`–`s4`, 4 hôtes `h1`–`h4`, 5 liens de cœur dont le lien transversal `s2–s3`, capacités `100 / 10 / 5 Mb/s` et délais `1 / 5 ms`).
- `topo/` : construction Mininet partagée (`topo_common.py`, `topo_classique.py`, `topo_sdn.py`).
- `controller/` : contrôleur modulaire Ryu (`SDNController`, `TopologyManager`, `HostTracker`, `StatsMonitor`, `PathEngine`, `FlowProgrammer`, `EventManager`, `MetricsLogger`).
- `tests/` : 27 tests unitaires (`test_week5.py`, `test_campaign_utils.py`, `test_report_generation.py`) et tests Mininet (`t1_topology.py`, `t2_t4_controller.py`, `t5_stats.py`, `failure_injection.py`).
- `measurements/` : référence STP (`baseline_stp.py`), campagne multi-répétitions (`campaign.py`), évaluation complète SC0–SC6 (`eval_sdn.py`), vérification ENF1–ENF9 (`verify_enf.py`) et tracés (`plot_comparison.py`, `plot_eval.py`).
- `observation/` : scripts de capture OpenFlow (`session.sh`, `capture_openflow.sh`, `dump_state.sh`, `summarize_pcap.sh`) et captures annotées.
- `report/` : rapport technique (`rapport_semaine7-8.{md,html,pdf}`), matrice (`ENF1-ENF9.{md,csv}`) et figures (`report/figures/`).
- `article_sdn_stp.tex`, `references.bib`, `article_sdn_stp.pdf` : article scientifique IEEEtran (double colonne, français, 4 pages).
- `demo_live.py` & `run.sh` : script de démonstration live et lanceur unique.

## 4. Commandes principales

### Tests unitaires (sans `sudo`)

```bash
.venv-ryu/bin/python -m unittest discover -s tests -p "test_*.py" -v
```

### Tests Mininet/OVS et campagnes (avec `sudo`)

```bash
sudo ./run.sh classic          # topologie STP + CLI Mininet
sudo ./run.sh sdn              # contrôleur Ryu + topologie SDN + CLI
sudo ./run.sh t1               # ports, tc (htb/netem), ping et iperf3
sudo ./run.sh t2t4             # T2 (0% perte, sans tempête), T3 (5/5 liens), T4 (12/12 couples < 100 ms)
sudo ./run.sh t5               # statistiques StatsMonitor vs trafic réel
sudo ./run.sh failure --scenario all  # lien, flapping, partition, congestion
sudo ./run.sh demo             # démo live SC0 / SC1 / SC2
sudo ./run.sh eval             # évaluation complète SC0-SC6 + Flow-Mod + tshark
sudo ./run.sh baseline         # mesure de référence STP complète
sudo ./run.sh campaign         # campagne SC0-SC3 (STP + SDN)
sudo ./run.sh campaign-quick   # campagne courte (1 répétition)
sudo ./run.sh campaign-tracked # campagne complète archivée dans report/campaign_raw/
sudo ./run.sh stop             # arrêt du contrôleur et nettoyage Mininet
```

Pour un système sans module noyau OVS, préfixer par `USERSPACE=1 sudo -E ./run.sh ...`.

### Génération des graphiques, rapports et article LaTeX (sans `sudo`)

```bash
./run.sh report-week78
python3 measurements/plot_eval.py

pdflatex -interaction=nonstopmode article_sdn_stp.tex
bibtex article_sdn_stp
pdflatex -interaction=nonstopmode article_sdn_stp.tex
pdflatex -interaction=nonstopmode article_sdn_stp.tex
```

## 5. Synthèse des résultats vérifiés

| Scénario / Métrique                              |               Classique (STP) |                            SDN (Ryu / OF 1.3) | Source                      |
| ------------------------------------------------ | ----------------------------: | --------------------------------------------: | --------------------------- |
| SC0 flux unique `h1->h3` (`n=1`)                 |                  `9,421 Mb/s` |                `9,533 Mb/s` (RTT `25,139 ms`) | `baseline_stp` / `eval_sdn` |
| SC1 débit agrégé (`n=10`)                        |          `9,258 ± 0,260 Mb/s` | `13,136 ± 2,961 Mb/s` (`87,6 %` de `15 Mb/s`) | `report/figures/stats.csv`  |
| SC1 débit agrégé `eval` (`n=1`)                  |                  `9,403 Mb/s` |     `13,335 Mb/s` (`88,9 %`, réaction `4 ms`) | `eval_sdn_summary.json`     |
| SC2 coupure `s2–s4` (`n=8/10` STP, `n=9/10` SDN) |            `30,236 ± 0,478 s` |          `0,0365 ± 0,0057 s` (`24,9 ms` ctrl) | `stats.csv` / `events`      |
| SC3 coupure `s1–s2` (`n=10/10`)                  |            `43,182 ± 6,189 s` |          `0,0510 ± 0,0067 s` (`12,3 ms` ctrl) | `stats.csv` / `events`      |
| SC2/SC3 pertes ICMP (`ping -i 0.01`, `n=1`)      | `1 689` paquets (`~58 pkt/s`) |                                   `4` paquets | `baseline_stp` / `eval_sdn` |
| SC4 stabilité 30 s après reprise (`n=1`)         |                             — |               `0` oscillation (`0,0 %` perte) | `eval_sdn_summary.json`     |
| SC5 arrêt contrôleur (`failMode=secure`, `n=1`)  |                             — |                                 `0,0 %` perte | `eval_sdn_summary.json`     |
| Latence `Flow-Mod` (`n=36`)                      |                             — |      méd. `8,83 ms` (max `20,08 ms < 100 ms`) | `events_sc0_sc4.csv`        |

## 6. Règles de cohérence

- Toute modification de topologie passe par `config/topology.json`.
- STP utilise les priorités fixes (`4096 / 8192 / 12288 / 32768`) et `45 s` de convergence.
- SDN utilise OpenFlow `1.3`, `failMode='secure'` et le contrôleur externe sur `127.0.0.1:6653`.
- Les sorties temporaires sont écrites dans `results/` (ignoré par Git) ; les livrables finaux et figures sont dans `report/` et à la racine (`article_sdn_stp.pdf`).

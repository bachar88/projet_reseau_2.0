# Semaines 2 et 3 — ce qui a été fait

Feuille de route : S2 « Déployer le réseau », S3 « Contrôleur et règles de base ».
Tout a été exécuté dans un environnement de test Ubuntu 24.04 (Mininet 2.3.0, OVS 3.3.9,
iperf3 3.16, Ryu 4.34). Résultats bruts : `docs/resultats-bac-a-sable/`.

**Limite de cet environnement** : pas de module noyau `openvswitch` (datapath userspace utilisé)
et pas de qdisc `netem` (le **délai** des liens n'y est pas appliqué ; le débit `htb` l'est).
Les tests et mesures qui dépendent du délai doivent être **relancés sur la VM de l'équipe**
(voir « À faire sur la VM » en bas).

## Semaine 2

| Rôle | Tâche | Livrable | État |
|---|---|---|---|
| Infra | Installer et figer les versions ; vérifier Ryu | `infra/install.sh`, `infra/requirements-ryu.txt`, `infra/check_env.sh` | ✅ |
| Infra | `topology.json` + `topo_sdn.py` dérivé de `topo_classique.py` | `config/topology.json`, `topo/` | ✅ |
| R&M | Mesures de référence STP | `measurements/baseline_stp.py` | ✅ (à relancer sur VM) |
| Chef | Dépôt Git + arborescence | ce dépôt, `README.md` | ✅ (à pousser sur GitHub) |
| Tous / Infra | **T1** ports et débits | `tests/t1_topology.py` | ✅ ports, ✅ débits, ⏳ délais (VM) |

### Conflit Python / eventlet (point signalé par la feuille de route)
Vérifié en pratique :
- Ryu 4.34 + eventlet ≥ 0.31 : Ryu plante (`ALREADY_HANDLED` supprimé d'eventlet) ;
- eventlet 0.30.2 + Python ≥ 3.10 : plante à l'import (`TimeoutError` immuable) ;
- **Python 3.9 + eventlet 0.30.2 : fonctionne.** La construction du paquet `ryu` exige aussi
  `setuptools==58.0.4`.

Décision : Ryu tourne dans un venv Python 3.9 (`.venv-ryu`, créé avec `uv`), Mininet reste sur le
Python du système. Les deux ne communiquent que par OpenFlow (TCP 6653) et par fichiers.

### Source unique de la topologie
`topology.json` reprend les tableaux 1 à 3 du rapport. Il est lu par `topo_common.py`
(donc par les **deux** réseaux, classique et SDN) et par le contrôleur. `topo_classique.py`
garde le comportement du rapport (STP, priorités 4096/8192/12288, attente 45 s) mais ne contient
plus de valeurs en dur → la comparaison est équitable par construction.

### T1 — résultat (bac à sable)
- Numérotation des ports : **14/14 conformes** au tableau 3 sur les deux réseaux.
- Débit `htb` de chaque extrémité de lien : **conforme** (100 / 10 / 5 Mb/s).
- Délai `netem` : non vérifiable ici (qdisc absent) → à valider sur la VM.
- Mesure h1→h3 : **9,43 Mb/s** (goulot du chemin A à 10 Mb/s) ✅ ; RTT attendu ≈ 24 ms sur la VM.

Pourquoi pas « iperf3 sur chaque lien » : les hôtes ne sont que sur s1 et s4, un iperf3 mesure
donc toujours le goulot d'un chemin, pas un lien. T1 vérifie donc chaque lien par sa
configuration `tc` (débit + délai, des deux côtés), puis confirme par une mesure de bout en bout
que `tc` limite réellement le trafic.

### Mesures de référence STP (`--quick`, 1 répétition, bac à sable)

| Métrique | Valeur | Lien avec le rapport |
|---|---|---|
| Débit h1→h3 seul | 9,42 Mb/s | chemin A seul (10 Mb/s) |
| Débit agrégé h1→h3 + h2→h4 | **9,40 Mb/s** (4,70 + 4,70) | **L4** : STP n'utilise que A, B (5 Mb/s) reste inutilisé |
| Interruption après coupure s2–s4 | **28,97 s** | **L3** : listening + learning = 2 × 15 s |
| Paquets perdus pendant la panne | 1689 (ping toutes les 10 ms) | — |
| RTT h1→h3 | non significatif ici (pas de netem) | attendu ≈ 24 ms sur la VM |

La campagne complète (`sudo ./run.sh baseline`) applique les répétitions du tableau 15 :
latence ×5 (100 pings), débit ×5 (30 s), reconvergence ×10.

## Semaine 3

| Rôle | Tâche | Livrable | État |
|---|---|---|---|
| Contrôleur | TopologyManager, HostTracker, FlowProgrammer, MetricsLogger | `controller/` | ✅ |
| Infra | Lanceur en une commande (EF12) | `run.sh` | ✅ |
| Tous / Contrôleur | **T2, T3, T4** | `tests/t2_t4_controller.py` | ✅ **tous réussis** |

### Fonctionnement (conforme aux sections 9.1–9.3 et à la figure 8)
1. À la connexion d'un commutateur : effacement de **nos** règles, puis table-miss (0),
   ARP→contrôleur (100), abandon IPv6 (5). La règle LLDP de `ryu.topology` est conservée.
2. ARP sur un port d'accès → apprentissage de l'hôte. Cible inconnue → diffusion sur les
   **ports d'accès uniquement** (jamais sur le cœur, donc aucune boucle sans STP).
   Cible connue → règles du couple installées, puis réponse ARP par procuration.
3. Règles IPv4 `priority=50` pour chaque sens, installées **aval → amont** avec un **Barrier
   attendu après chaque commutateur** ; durée du premier Flow-Mod à la dernière Barrier Reply
   journalisée dans `events.csv`.
4. Paquet IPv4 arrivé en table-miss (ex. règles effacées) : installation, puis réinjection du
   paquet dans la table (`OFPP_TABLE`).

### Choix d'implémentation à reporter dans le rapport de conception
- **Cookie** : `0x5D << 56 | id_couple << 8 | id_chemin`. L'octet de tête `0x5D` marque les
  règles du contrôleur pour pouvoir les effacer sans toucher la règle LLDP de `ryu.topology`.
  `id_couple = (index_src << 4) | index_dst`, `id_chemin` : A=1, B=2, C=3, D=4, 0 si non nommé.
  Suppression d'un couple : masque `0xFF0000000000FF00`.
- **Attente des Barrier** : un gestionnaire d'événement Ryu ne peut pas attendre une réponse
  (elle arriverait dans la même file → blocage). Les installations tournent donc dans un
  *green thread* (`hub.spawn`) qui attend un `hub.Event` débloqué par la Barrier Reply.
- **Chemin provisoire** : plus court chemin en sauts (BFS, voisins triés par DPID) → chemin A.
  Il sera remplacé par `PathEngine.select()` en S5 sans toucher aux autres modules (ENF7).
- **Détection de fin de découverte** : le contrôleur écrit `results/topology_state.json` à chaque
  changement du graphe ; `topo_sdn.py` attend les 5 liens de cœur avant de rendre la main (T3).
- **Option `--userspace`** : datapath OVS en espace utilisateur si le module noyau manque. Dans ce
  mode, l'offload de checksum TX des hôtes doit être coupé (sinon ping passe mais TCP échoue) :
  fait automatiquement par `fix_userspace_offload()`.

### T2–T4 — résultat (bac à sable)
- T3 : 5/5 liens de cœur, 4/4 commutateurs, aucun écart avec `topology.json`.
- T2 : pingAll 0 % de perte ; 44 paquets sur l'ensemble des ports de cœur pendant le pingAll
  (seuil 2000) → pas de tempête.
- T4 : 12/12 couples orientés — chaque chaîne de règles a été suivie port par port dans
  `dump-flows` (h1→h3 : s1-s2-s4, h1→h2 : s1). Temps d'installation : médiane 1,8 ms,
  max 2,7 ms (objectif ENF2 < 100 ms).

## À faire sur la VM de l'équipe
1. `sudo bash infra/install.sh` → joindre `results/env_versions.txt` au rapport (ENF6).
2. `sudo ./run.sh t1` → doit être entièrement vert (délais `netem` + RTT ≈ 24 ms).
3. `sudo ./run.sh classic` → captures `stp/show` des 4 commutateurs avec les trois priorités :
   remplace les figures 3 et 4 et supprime le marqueur « [À FAIRE …] » de la section 6.2.
4. `sudo ./run.sh baseline` (≈ 35 min) → reporter `results/baseline_stp/stats.csv`
   (moyenne ± écart-type) dans la section 6 du rapport.
5. `sudo ./run.sh t2t4` → doit afficher `RESULTAT T2-T4: REUSSI`.
6. Pousser le dépôt sur GitHub et y inviter l'équipe et l'encadrant.

## Points laissés pour les semaines suivantes (volontairement)
- S5 : `StatsMonitor`, `PathEngine.select()` (le plus large puis le plus court, hystérésis 20 % / 5 s).
- S6 : `EventManager` (réaction à `link_down` / `link_up`, déjà journalisés), make-before-break,
  nouvelle tentative après `of_error`, limitation des Packet-In.

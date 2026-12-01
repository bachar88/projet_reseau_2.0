# Projet 7 — Rapport technique, semaines 7–8

## 1. Objet et méthode

Comparaison du réseau classique/STP et du contrôleur SDN Ryu sur les scénarios SC0–SC3. Les conclusions ci-dessous sont calculées depuis `results/campaign/summary.csv`; les résultats incomplets restent explicitement partiels.

- Dernière mesure enregistrée : 2026-12-01T02:41:34+01:00.
- Répétitions attendues : 10.
- Topologie : losange s1–s4 avec lien transversal s2–s3; source : `config/topology.json`.
- Réseau classique : OVS standalone avec STP; SDN : Ryu OpenFlow 1.3, OVS `failMode=secure`.
- SC0/SC1 : deux flux TCP parallèles, h1→h3 et h2→h4.
- SC2/SC3 : ping horodaté h1→h3 pendant la coupure; une reprise n’est calculée que si un saut de séquence ICMP est observé.

## 2. Vérifications antérieures T1–T4

Ces mesures proviennent des exécutions précédentes, pas du CSV courant.

| Test | Classique / STP | SDN | Conclusion antérieure |
|---|---:|---:|---|
| T1 débit h1→h3 | 9,48 Mb/s | 9,48 Mb/s | Conforme au test de base |
| T1 RTT h1→h3 | 25,695 ms | 24,923 ms | Mesuré |
| T2 pingAll / compteurs cœur | — | 0 % perte / 73 paquets | Réussi |
| T3 topologie | — | 4/4 commutateurs, 5/5 liens | Réussi |
| T4 installation | — | 12/12 couples; médiane 2,73 ms, max 3,43 ms | Sous le seuil de 100 ms |

## 3. Mesures de campagne disponibles

| Scénario | Mode | Mesure | Moyenne | Écart-type | CV | n valide / attendu |
|---|---|---|---:|---:|---:|---:|
| SC0 | classic | Débit agrégé (Mb/s) | 9.372 | 0.280 | 2.99 % | 10/10 |
| SC1 | classic | Débit agrégé (Mb/s) | 9.258 | 0.260 | 2.81 % | 10/10 |
| SC0 | sdn | Débit agrégé (Mb/s) | 12.523 | 2.755 | 22.00 % | 10/10 |
| SC1 | sdn | Débit agrégé (Mb/s) | 13.136 | 2.961 | 22.54 % | 10/10 |
| SC0 | classic | RTT moyen (ms) | 42.230 | 32.068 | 75.94 % | 10/10 |
| SC0 | sdn | RTT moyen (ms) | 30.681 | 19.217 | 62.63 % | 10/10 |
| SC2 | classic | Reprise mesurée (s) | 30.236 | 0.478 | 1.58 % | 8/10 |
| SC3 | classic | Reprise mesurée (s) | 43.182 | 6.189 | 14.33 % | 10/10 |
| SC2 | sdn | Reprise mesurée (s) | 0.037 | 0.006 | 15.58 % | 9/10 |
| SC3 | sdn | Reprise mesurée (s) | 0.051 | 0.007 | 13.13 % | 10/10 |
| SC2 | classic | Débit TCP pendant la panne (Mb/s) | 1.980 | 0.198 | 10.01 % | 10/10 |
| SC3 | classic | Débit TCP pendant la panne (Mb/s) | 0.695 | 0.937 | 134.82 % | 10/10 |
| SC2 | sdn | Débit TCP pendant la panne (Mb/s) | 6.824 | 0.017 | 0.25 % | 10/10 |
| SC3 | sdn | Débit TCP pendant la panne (Mb/s) | 6.838 | 0.034 | 0.50 % | 10/10 |

Les agrégats de débit ne sont présents que lorsque les deux clients iperf3 ont terminé avec un JSON complet. Les enregistrements incomplets et les interruptions sans perte de ping ne contribuent pas aux moyennes.

## 4. Comparaison classique / SDN

| Scénario | STP (Mb/s, n/N) | SDN (Mb/s, n/N) | Écart SDN–STP (Mb/s) |
|---|---:|---:|---:|
| SC0 | 9.372 (10/10) | 12.523 (10/10) | 3.150 |
| SC1 | 9.258 (10/10) | 13.136 (10/10) | 3.878 |

Les échantillons incomplets sont signalés par n/N; un écart de moyenne sur des tailles d’échantillon différentes reste indicatif et ne valide pas à lui seul une exigence.

## 5. État ENF1–ENF9

La matrice détaillée, générée depuis les mesures disponibles, est dans [`ENF1-ENF9.md`](ENF1-ENF9.md). ENF2 et ENF9 s’appuient sur les essais T2–T4 antérieurs et ne sont pas de nouveaux résultats de la campagne.

## 6. Débit pendant les pannes

![Débit reçu pendant les pannes, coupure à t=0](figures/throughput_failure_timeline.png)

## 7. Reproduction

```bash
sudo ./run.sh t1
sudo ./run.sh t2t4
sudo ./run.sh campaign --repetitions 10 --duration 60
./run.sh report-week78
```

Les clients iperf3 et leurs fichiers JSON bruts sont conservés dans `results/campaign/raw/<run_id>/`. Un client incomplet provoque une erreur explicite et laisse un CSV partiel pour diagnostic.

## 8. Limites actuelles

- ENF3 et ENF8 nécessitent de corréler les événements horodatés du contrôleur aux fenêtres SC1.
- ENF5 nécessite une capture et un calcul du trafic de contrôle.
- Le fast-failover OpenFlow n’est pas implémenté.
- Dans cette campagne, certaines pointes du graphe de panne dépassent les capacités configurées du cœur (5/10 Mb/s); vérifier les mesures et la mise en forme HTB avant de les interpréter comme débit soutenu.
- Les anciens résultats de reprise sans champ `missed_replies` ne sont pas considérés comme preuve de panne.

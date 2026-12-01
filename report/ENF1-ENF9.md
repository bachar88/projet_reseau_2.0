# Vérification comparative ENF1–ENF9

Statuts générés à partir des mesures disponibles; les résultats historiques sont explicitement signalés.

| Exigence | Objectif | Preuve / mesure | Résultat | Justification |
|---|---|---|---|---|
| ENF1 | Reprise <1 s réactif / <100 ms fast-failover | SC2: SDN 0.037 s (max 0.048 s, n=9/10); SC3: SDN 0.051 s (max 0.062 s, n=10/10) | À confirmer : données de reprise valides incomplètes | Le fast-failover OpenFlow n’est pas implémenté; seules les mesures avec perte de séquences ping sont valides. |
| ENF2 | Installation des règles <100 ms | Essai T2–T4 antérieur : médiane 2,73 ms, maximum 3,43 ms; 12/12 couples. | Réussi dans l’essai T2–T4 antérieur | À reconfirmer si une nouvelle mesure T2–T4 est demandée. |
| ENF3 | Réaction à la congestion ≤3 périodes | Le journal results/events.csv est horodaté, mais ses événements ne sont pas corrélés aux répétitions SC1 dans ce rapport. | Non mesuré | Le délai entre congestion et reroutage doit être calculé à partir des événements associés à chaque répétition SC1. |
| ENF4 | Débit agrégé cible : 15 Mb/s | SC0 classic: 9.372 Mb/s (n=10/10); SC0 sdn: 12.523 Mb/s (n=10/10); SC1 classic: 9.258 Mb/s (n=10/10); SC1 sdn: 13.136 Mb/s (n=10/10) | Objectif de 15 Mb/s non atteint sur la campagne complète | Les agrégats sont calculés uniquement quand les deux flux ont un JSON iperf3 complet. |
| ENF5 | Surcharge contrôle <1 % du plus petit lien | Aucune capture/calcul du trafic OpenFlow associée à cette campagne. | Non mesuré | Une capture sur le canal de contrôle et le débit correspondant sont nécessaires. |
| ENF6 | Variation répétée <10 % | classic SC0: CV 2.99 %; classic SC1: CV 2.81 %; sdn SC0: CV 22.00 %; sdn SC1: CV 22.54 % | Échec : CV ≥10 % dans au moins une série complète | Le coefficient de variation est calculé sur les mesures agrégées valides. |
| ENF7 | PathEngine remplaçable | Séparation PathEngine / EventManager / FlowProgrammer dans le contrôleur. | Vérifié par inspection de l’architecture | Cette vérification est structurelle, pas une mesure de campagne. |
| ENF8 | Stabilité sans oscillation | Le journal results/events.csv contient des événements horodatés, mais aucune série de changements de chemin n’est corrélée à SC1 ici. | Non mesuré | Il faut corréler les changements de chemin à la durée de SC1 pour vérifier l’absence d’oscillation. |
| ENF9 | Absence de boucle/tempête | Essai T2–T4 antérieur : pingAll 0 % de perte; compteurs cœur 73 paquets. | Réussi dans l’essai T2–T4 antérieur | À reconfirmer après les changements de campagne. |

## Règles de conclusion

- Une répétition manquante ou un JSON iperf3 incomplet n’est jamais converti en débit nul.
- Une reprise n’est validée que si une perte de séquences ICMP est observée autour de la coupure.
- « Non mesuré » et « À confirmer » ne sont pas comptés comme réussis.
- Le niveau 2 fast-failover n’est pas implémenté.

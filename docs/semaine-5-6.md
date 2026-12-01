# Semaines 5–6 : statistiques, sélection et reroutage

## Implémentation

- `StatsMonitor` interroge chaque seconde les statistiques de ports et de flux OpenFlow.
- Le débit d'un port est calculé avec le delta des octets transmis et le delta de `duration_sec` / `duration_nsec`.
- L'EMA utilise alpha 0,3. Une mesure non renouvelée pendant 3 secondes devient périmée.
- La capacité des ports provient de `config/topology.json`; l'utilisation est calculée séparément pour chaque sens.
- Les statistiques de flux sont calculées sur le commutateur d'entrée à partir du cookie du contrôleur.
- `PathEngine` maximise la capacité résiduelle minimale du chemin, puis choisit le chemin ayant le moins de sauts.
- Une route de congestion n'est remplacée que si l'alternative améliore la capacité résiduelle d'au moins 20 %, avec un délai de 5 secondes entre les changements. Une panne de lien contourne ce délai.
- `EventManager` réagit aux changements de lien et d'utilisation. Sur congestion, il ne reroute que si au moins deux flux actifs mesurés (débit récent ≥0,5 Mb/s) partagent le lien; il déplace le plus petit de ces flux et ne déclenche pas de nouveau choix quand la congestion est levée. Cela évite de dégrader un flux isolé vers un chemin de capacité plus faible et de déplacer simultanément tout le trafic vers le même chemin alternatif. Les pannes restent prioritaires et reroutent tous les flux concernés.
- L'installation conserve le make-before-break et retente une fois une installation qui échoue.

## Validation

```bash
python tests/test_week5.py
sudo ./run.sh t5
sudo ./run.sh failure
```

T5 envoie un flux UDP iperf3 limité à 5 Mb/s sur le chemin sélectionné, puis compare le débit reçu à la mesure du port de sortie avec une tolérance de 30 %.

Après correction de l'oscillation observée en SC1, exécuter `python tests/test_week5.py`,
`sudo ./run.sh t1`, `sudo ./run.sh t2t4`, puis `sudo ./run.sh campaign-quick`.
Le résultat historique (un seul flux passant de A à B puis retour) reste un échec
ENF8 tant que cette nouvelle validation n'a pas confirmé la correction.

L'injection de panne prend `--scenario link`, `flap`, `partition`, `congestion` ou `all`. Elle teste ces cas génériques et ne prétend pas les attribuer aux scénarios SC1–SC5; leurs définitions restent à confirmer par l'équipe.

Les résultats sont écrits sous `results/validation_t5.txt` et `results/validation_failure_injection.txt`.

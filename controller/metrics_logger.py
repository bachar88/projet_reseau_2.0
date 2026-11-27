"""MetricsLogger : journal d'evenements horodates (events.csv) et compteurs.

Tous les modules l'utilisent. Une ligne = un evenement ; les colonnes inutiles
restent vides. L'horodatage est time.time() : meme horloge que les scripts de
mesure (regle d'equite du rapport, section 9.8).
"""
import csv
import os
import time
from collections import Counter

FIELDS = ['t', 'event', 'dpid', 'port', 'src', 'dst', 'path', 'duration_ms',
          'detail']


class MetricsLogger:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self._f = open(path, 'w', newline='')
        self._w = csv.DictWriter(self._f, fieldnames=FIELDS)
        self._w.writeheader()
        self._f.flush()
        self.counters = Counter()

    def log(self, event, **fields):
        row = {k: fields.get(k, '') for k in FIELDS}
        row['t'] = f'{time.time():.6f}'
        row['event'] = event
        if isinstance(row['duration_ms'], float):
            row['duration_ms'] = f"{row['duration_ms']:.3f}"
        self._w.writerow(row)
        self._f.flush()          # visible immediatement par les tests
        self.counters[event] += 1

    def close(self):
        self._f.close()

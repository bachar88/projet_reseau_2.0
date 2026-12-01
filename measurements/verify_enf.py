#!/usr/bin/env python3
"""Generate the ENF matrix and reports from the latest campaign CSV."""
import csv
import datetime
import html
import json
import os
import re
import shutil
import statistics
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORT = os.path.join(ROOT, 'report')
CAMPAIGN_DIR = os.path.join(ROOT, 'results', 'campaign')
SUMMARY = os.path.join(CAMPAIGN_DIR, 'summary.csv')


def load_rows():
    if not os.path.exists(SUMMARY):
        raise FileNotFoundError(f'Campaign results are missing: {SUMMARY}')
    rows = []
    with open(SUMMARY, newline='') as source:
        for row in csv.DictReader(source):
            try:
                row['rep'] = int(row['rep'])
                row['timestamp'] = float(row['timestamp'])
                row['_value'] = float(row['value']) if row['value'] else None
            except (KeyError, TypeError, ValueError):
                row['_value'] = None
            rows.append(row)
    if not rows:
        raise ValueError(f'Campaign results contain no measurements: {SUMMARY}')
    return rows


def expected_repetitions(rows):
    latest = None
    raw_root = os.path.join(CAMPAIGN_DIR, 'raw')
    if os.path.isdir(raw_root):
        metadata_files = [
            os.path.join(raw_root, folder, 'metadata.json')
            for folder in os.listdir(raw_root)
        ]
        metadata_files = [path for path in metadata_files if os.path.isfile(path)]
        if metadata_files:
            metadata_path = max(metadata_files, key=os.path.getmtime)
            try:
                with open(metadata_path) as source:
                    latest = json.load(source).get('repetitions')
            except (OSError, ValueError):
                latest = None
    return int(latest) if latest else max(
        int(row['rep']) for row in rows if isinstance(row.get('rep'), int)
    )


def measurements(rows, metric, only_valid_recovery=False):
    result = {}
    for row in rows:
        if row.get('metric') != metric or row.get('_value') is None:
            continue
        if only_valid_recovery:
            detail = row.get('detail', '')
            if 'missed_replies=' not in detail or 'invalid=' in detail:
                continue
        result.setdefault((row.get('mode'), row.get('scenario')), []).append(row)
    return result


def stats(records):
    values = [row['_value'] for row in records]
    mean = statistics.mean(values)
    deviation = statistics.stdev(values) if len(values) > 1 else None
    variation = 100 * deviation / abs(mean) if deviation is not None and mean else None
    return mean, deviation, variation


def number(value, digits=3):
    return '—' if value is None else f'{value:.{digits}f}'


def campaign_evidence(rows, expected):
    table = []
    for metric, label in (
        ('aggregate_mbps', 'Débit agrégé (Mb/s)'),
        ('latency_avg_ms', 'RTT moyen (ms)'),
        ('recovery_s', 'Reprise mesurée (s)'),
        ('failure_throughput_mbps', 'Débit TCP pendant la panne (Mb/s)'),
    ):
        grouped = measurements(
            rows, metric, only_valid_recovery=(metric == 'recovery_s')
        )
        for (mode, scenario), records in sorted(grouped.items()):
            mean, deviation, variation = stats(records)
            table.append({
                'mode': mode,
                'scenario': scenario,
                'metric': label,
                'mean': mean,
                'deviation': deviation,
                'variation': variation,
                'valid': len(records),
                'expected': expected,
            })
    return table


def build_enf(rows, expected):
    throughput = measurements(rows, 'aggregate_mbps')
    recovery = measurements(rows, 'recovery_s', only_valid_recovery=True)
    all_recovery = measurements(rows, 'recovery_s')
    unrecovered = {
        scenario: [
            row for row in rows
            if row.get('mode') == 'sdn'
            and row.get('scenario') == scenario
            and row.get('metric') == 'recovery_s'
            and 'unrecovered_after_s=' in row.get('detail', '')
        ]
        for scenario in ('SC2', 'SC3')
    }

    recovery_text = []
    sdn_recovery_complete = expected >= 2
    sdn_recovery_fast = True
    for scenario in ('SC2', 'SC3'):
        values = recovery.get(('sdn', scenario), [])
        if len(values) < expected:
            sdn_recovery_complete = False
        if unrecovered[scenario]:
            unrecovered_seconds = [
                re.search(r'unrecovered_after_s=(\d+)', row['detail']).group(1)
                for row in unrecovered[scenario]
            ]
            recovery_text.append(
                f'{scenario}: aucune reprise SDN dans {", ".join(unrecovered_seconds)} s '
                f'pour {len(unrecovered[scenario])} répétition(s)'
            )
        if values and max(row['_value'] for row in values) >= 1:
            sdn_recovery_fast = False
        if values:
            recovery_text.append(
                f"{scenario}: SDN {statistics.mean(r['_value'] for r in values):.3f} s "
                f"(max {max(r['_value'] for r in values):.3f} s, n={len(values)}/{expected})"
            )
        else:
            legacy_count = len(all_recovery.get(('sdn', scenario), []))
            recovery_text.append(
                f'{scenario}: aucune mesure validée '
                f'(lignes historiques présentes: {legacy_count})'
            )
    if any(unrecovered.values()):
        enf1_status = 'Échec : aucune reprise observée dans la fenêtre de mesure'
    elif sdn_recovery_complete and sdn_recovery_fast:
        enf1_status = 'Réussi pour le SDN réactif'
    elif sdn_recovery_complete:
        enf1_status = 'Échec : reprise SDN supérieure ou égale à 1 s'
    else:
        enf1_status = 'À confirmer : données de reprise valides incomplètes'
    enf1_evidence = '; '.join(recovery_text)

    throughput_text = []
    throughput_complete = expected >= 2
    throughput_meets_target = True
    for scenario in ('SC0', 'SC1'):
        for mode in ('classic', 'sdn'):
            records = throughput.get((mode, scenario), [])
            if len(records) < expected:
                throughput_complete = False
            mean = statistics.mean(r['_value'] for r in records) if records else None
            if mean is None or mean < 15:
                throughput_meets_target = False
            throughput_text.append(
                f'{scenario} {mode}: {number(mean)} Mb/s (n={len(records)}/{expected})'
            )
    if not throughput_complete:
        enf4_status = 'À confirmer : données de débit incomplètes'
    elif throughput_meets_target:
        enf4_status = 'Objectif atteint sur la campagne complète'
    else:
        enf4_status = 'Objectif de 15 Mb/s non atteint sur la campagne complète'

    variation_rows = []
    variation_complete = True
    variation_within_limit = True
    for key in (('classic', 'SC0'), ('classic', 'SC1'),
                ('sdn', 'SC0'), ('sdn', 'SC1')):
        records = throughput.get(key, [])
        if len(records) < expected:
            variation_complete = False
        if len(records) > 1:
            _, _, cv = stats(records)
            variation_rows.append(f'{key[0]} {key[1]}: CV {number(cv, 2)} %')
            if cv is not None and cv >= 10:
                variation_within_limit = False
        else:
            variation_rows.append(f'{key[0]} {key[1]}: échantillon insuffisant')
            variation_within_limit = False
    if not variation_complete:
        enf6_status = 'À confirmer : séries de débit incomplètes'
    elif variation_within_limit:
        enf6_status = 'Réussi : CV <10 % pour toutes les séries'
    else:
        enf6_status = 'Échec : CV ≥10 % dans au moins une série complète'

    matrix = [
        ('ENF1', 'Reprise <1 s réactif / <100 ms fast-failover',
         enf1_evidence, enf1_status,
         'Le fast-failover OpenFlow n’est pas implémenté; seules les mesures avec perte de séquences ping sont valides.'),
        ('ENF2', 'Installation des règles <100 ms',
         'Essai T2–T4 antérieur : médiane 2,73 ms, maximum 3,43 ms; 12/12 couples.',
         'Réussi dans l’essai T2–T4 antérieur',
         'À reconfirmer si une nouvelle mesure T2–T4 est demandée.'),
        ('ENF3', 'Réaction à la congestion ≤3 périodes',
         'Le journal results/events.csv est horodaté, mais ses événements ne sont pas corrélés aux répétitions SC1 dans ce rapport.',
         'Non mesuré',
         'Le délai entre congestion et reroutage doit être calculé à partir des événements associés à chaque répétition SC1.'),
        ('ENF4', 'Débit agrégé cible : 15 Mb/s',
         '; '.join(throughput_text), enf4_status,
         'Les agrégats sont calculés uniquement quand les deux flux ont un JSON iperf3 complet.'),
        ('ENF5', 'Surcharge contrôle <1 % du plus petit lien',
         'Aucune capture/calcul du trafic OpenFlow associée à cette campagne.',
         'Non mesuré',
         'Une capture sur le canal de contrôle et le débit correspondant sont nécessaires.'),
        ('ENF6', 'Variation répétée <10 %',
         '; '.join(variation_rows), enf6_status,
         'Le coefficient de variation est calculé sur les mesures agrégées valides.'),
        ('ENF7', 'PathEngine remplaçable',
         'Séparation PathEngine / EventManager / FlowProgrammer dans le contrôleur.',
         'Vérifié par inspection de l’architecture',
         'Cette vérification est structurelle, pas une mesure de campagne.'),
        ('ENF8', 'Stabilité sans oscillation',
         'Le journal results/events.csv contient des événements horodatés, mais aucune série de changements de chemin n’est corrélée à SC1 ici.',
         'Non mesuré',
         'Il faut corréler les changements de chemin à la durée de SC1 pour vérifier l’absence d’oscillation.'),
        ('ENF9', 'Absence de boucle/tempête',
         'Essai T2–T4 antérieur : pingAll 0 % de perte; compteurs cœur 73 paquets.',
         'Réussi dans l’essai T2–T4 antérieur',
         'À reconfirmer après les changements de campagne.'),
    ]
    return matrix


def format_enf(matrix):
    md = [
        '# Vérification comparative ENF1–ENF9',
        '',
        'Statuts générés à partir des mesures disponibles; les résultats historiques sont explicitement signalés.',
        '',
        '| Exigence | Objectif | Preuve / mesure | Résultat | Justification |',
        '|---|---|---|---|---|',
    ]
    md.extend(f'| {a} | {b} | {c} | {d} | {e} |' for a, b, c, d, e in matrix)
    md += [
        '',
        '## Règles de conclusion',
        '',
        '- Une répétition manquante ou un JSON iperf3 incomplet n’est jamais converti en débit nul.',
        '- Une reprise n’est validée que si une perte de séquences ICMP est observée autour de la coupure.',
        '- « Non mesuré » et « À confirmer » ne sont pas comptés comme réussis.',
        '- Le niveau 2 fast-failover n’est pas implémenté.',
    ]
    return '\n'.join(md) + '\n'


def format_report(rows, evidence, expected):
    last_epoch = max(float(row['timestamp']) for row in rows)
    timestamp = datetime.datetime.fromtimestamp(last_epoch).astimezone().isoformat(
        timespec='seconds'
    )
    throughput = measurements(rows, 'aggregate_mbps')
    comparisons = []
    for scenario in ('SC0', 'SC1'):
        classic = throughput.get(('classic', scenario), [])
        sdn = throughput.get(('sdn', scenario), [])
        classic_mean = statistics.mean(row['_value'] for row in classic) if classic else None
        sdn_mean = statistics.mean(row['_value'] for row in sdn) if sdn else None
        delta = sdn_mean - classic_mean if sdn_mean is not None and classic_mean is not None else None
        comparisons.append(
            f"| {scenario} | {number(classic_mean)} ({len(classic)}/{expected}) | "
            f"{number(sdn_mean)} ({len(sdn)}/{expected}) | {number(delta)} |"
        )

    md = [
        '# Projet 7 — Rapport technique, semaines 7–8',
        '',
        '## 1. Objet et méthode',
        '',
        'Comparaison du réseau classique/STP et du contrôleur SDN Ryu sur les scénarios SC0–SC3. '
        'Les conclusions ci-dessous sont calculées depuis `results/campaign/summary.csv`; '
        'les résultats incomplets restent explicitement partiels.',
        '',
        f'- Dernière mesure enregistrée : {timestamp}.',
        f'- Répétitions attendues : {expected}.',
        '- Topologie : losange s1–s4 avec lien transversal s2–s3; source : `config/topology.json`.',
        '- Réseau classique : OVS standalone avec STP; SDN : Ryu OpenFlow 1.3, OVS `failMode=secure`.',
        '- SC0/SC1 : deux flux TCP parallèles, h1→h3 et h2→h4.',
        '- SC2/SC3 : ping horodaté h1→h3 pendant la coupure; une reprise n’est calculée que si un saut de séquence ICMP est observé.',
        '',
        '## 2. Vérifications antérieures T1–T4',
        '',
        'Ces mesures proviennent des exécutions précédentes, pas du CSV courant.',
        '',
        '| Test | Classique / STP | SDN | Conclusion antérieure |',
        '|---|---:|---:|---|',
        '| T1 débit h1→h3 | 9,48 Mb/s | 9,48 Mb/s | Conforme au test de base |',
        '| T1 RTT h1→h3 | 25,695 ms | 24,923 ms | Mesuré |',
        '| T2 pingAll / compteurs cœur | — | 0 % perte / 73 paquets | Réussi |',
        '| T3 topologie | — | 4/4 commutateurs, 5/5 liens | Réussi |',
        '| T4 installation | — | 12/12 couples; médiane 2,73 ms, max 3,43 ms | Sous le seuil de 100 ms |',
        '',
        '## 3. Mesures de campagne disponibles',
        '',
        '| Scénario | Mode | Mesure | Moyenne | Écart-type | CV | n valide / attendu |',
        '|---|---|---|---:|---:|---:|---:|',
    ]
    if evidence:
        for item in evidence:
            md.append(
                f"| {item['scenario']} | {item['mode']} | {item['metric']} | "
                f"{number(item['mean'])} | {number(item['deviation'])} | "
                f"{number(item['variation'], 2)} % | "
                f"{item['valid']}/{item['expected']} |"
            )
    else:
        md.append('| — | — | Aucune mesure valide | — | — | — | 0/0 |')
    md += [
        '',
        'Les agrégats de débit ne sont présents que lorsque les deux clients iperf3 ont terminé avec un JSON complet. '
        'Les enregistrements incomplets et les interruptions sans perte de ping ne contribuent pas aux moyennes.',
        '',
        '## 4. Comparaison classique / SDN',
        '',
        '| Scénario | STP (Mb/s, n/N) | SDN (Mb/s, n/N) | Écart SDN–STP (Mb/s) |',
        '|---|---:|---:|---:|',
        *comparisons,
        '',
        'Les échantillons incomplets sont signalés par n/N; un écart de moyenne sur des tailles d’échantillon différentes '
        'reste indicatif et ne valide pas à lui seul une exigence.',
        '',
        '## 5. État ENF1–ENF9',
        '',
        'La matrice détaillée, générée depuis les mesures disponibles, est dans [`ENF1-ENF9.md`](ENF1-ENF9.md). '
        'ENF2 et ENF9 s’appuient sur les essais T2–T4 antérieurs et ne sont pas de nouveaux résultats de la campagne.',
        '',
        '## 6. Débit pendant les pannes',
        '',
    ]
    failure_plot = os.path.join(REPORT, 'figures', 'throughput_failure_timeline.png')
    if os.path.isfile(failure_plot):
        md.append('![Débit reçu pendant les pannes, coupure à t=0](figures/throughput_failure_timeline.png)')
    else:
        md.append(
            'Non généré : le CSV courant ne contient pas encore les séries iperf3 par seconde '
            'et les horodatages des coupures.'
        )
    md += [
        '',
        '## 7. Reproduction',
        '',
        '```bash',
        'sudo ./run.sh t1',
        'sudo ./run.sh t2t4',
        'sudo ./run.sh campaign --repetitions 10 --duration 60',
        './run.sh report-week78',
        '```',
        '',
        'Les clients iperf3 et leurs fichiers JSON bruts sont conservés dans `results/campaign/raw/<run_id>/`. '
        'Un client incomplet provoque une erreur explicite et laisse un CSV partiel pour diagnostic.',
        '',
        '## 8. Limites actuelles',
        '',
        '- ENF3 et ENF8 nécessitent de corréler les événements horodatés du contrôleur aux fenêtres SC1.',
        '- ENF5 nécessite une capture et un calcul du trafic de contrôle.',
        '- Le fast-failover OpenFlow n’est pas implémenté.',
        '- Dans cette campagne, certaines pointes du graphe de panne dépassent les capacités configurées du cœur (5/10 Mb/s); vérifier les mesures et la mise en forme HTB avant de les interpréter comme débit soutenu.',
        '- Les anciens résultats de reprise sans champ `missed_replies` ne sont pas considérés comme preuve de panne.',
    ]
    return '\n'.join(md) + '\n'


def inline_html(text):
    text = html.escape(text)
    text = re.sub(r'`([^`]+)`', r'<code>\1</code>', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', r'<img src="\2" alt="\1">', text)
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', text)
    return text


def markdown_html(markdown_text):
    output = []
    lines = markdown_text.splitlines()
    index = 0
    in_list = False
    in_table = False
    in_code = False
    while index < len(lines):
        line = lines[index]
        if line.startswith('```'):
            if in_list:
                output.append('</ul>')
                in_list = False
            output.append('<pre><code>' if not in_code else '</code></pre>')
            in_code = not in_code
        elif in_code:
            output.append(html.escape(line))
        elif line.startswith('|'):
            if in_list:
                output.append('</ul>')
                in_list = False
            cells = [cell.strip() for cell in line.strip('|').split('|')]
            if all(re.fullmatch(r':?-{3,}:?', cell) for cell in cells):
                index += 1
                continue
            if not in_table:
                output.append('<table>')
                in_table = True
            tag = 'th' if not any('<tr>' in part for part in output[-1:]) else 'td'
            output.append('<tr>' + ''.join(
                f'<{tag}>{inline_html(cell)}</{tag}>' for cell in cells
            ) + '</tr>')
            if index + 1 == len(lines) or not lines[index + 1].startswith('|'):
                output.append('</table>')
                in_table = False
        elif line.startswith('#'):
            if in_list:
                output.append('</ul>')
                in_list = False
            level = len(line) - len(line.lstrip('#'))
            output.append(f'<h{level}>{inline_html(line[level:].strip())}</h{level}>')
        elif line.startswith('- '):
            if not in_list:
                output.append('<ul>')
                in_list = True
            output.append(f'<li>{inline_html(line[2:])}</li>')
        elif re.match(r'\d+\. ', line):
            if in_list:
                output.append('</ul>')
                in_list = False
            output.append(f'<p>{inline_html(line)}</p>')
        else:
            if in_list:
                output.append('</ul>')
                in_list = False
            if line.strip():
                output.append(f'<p>{inline_html(line)}</p>')
        index += 1
    if in_list:
        output.append('</ul>')
    if in_code:
        output.append('</code></pre>')
    return '\n'.join(output)


def write_report_files(rows, expected):
    os.makedirs(REPORT, exist_ok=True)
    evidence = campaign_evidence(rows, expected)
    matrix = build_enf(rows, expected)
    enf_md = format_enf(matrix)
    report_md = format_report(rows, evidence, expected)

    with open(os.path.join(REPORT, 'ENF1-ENF9.md'), 'w') as output:
        output.write(enf_md)
    with open(os.path.join(REPORT, 'ENF1-ENF9.csv'), 'w', newline='') as output:
        writer = csv.writer(output)
        writer.writerow(['id', 'requirement', 'evidence', 'result', 'justification'])
        writer.writerows(matrix)
    report_md_path = os.path.join(REPORT, 'rapport_semaine7-8.md')
    with open(report_md_path, 'w') as output:
        output.write(report_md)

    html_path = os.path.join(REPORT, 'rapport_semaine7-8.html')
    html_doc = (
        '<!doctype html><html lang="fr"><head><meta charset="utf-8">'
        '<title>Rapport technique — semaines 7–8</title>'
        '<style>body{font:16px/1.5 Arial,sans-serif;max-width:1100px;margin:2em auto;padding:0 2em}'
        'table{border-collapse:collapse;width:100%;margin:1em 0}th,td{border:1px solid #bbb;'
        'padding:.4em;text-align:left}th{background:#eee}img{max-width:100%;height:auto}'
        'code,pre{background:#f4f4f4}'
        'code{padding:.1em .25em}pre{padding:1em;overflow:auto}@media print{body{margin:0}}</style>'
        '</head><body>' + markdown_html(report_md) + '</body></html>'
    )
    with open(html_path, 'w') as output:
        output.write(html_doc)

    browser = next((shutil.which(name) for name in
                    ('google-chrome', 'chromium', 'chromium-browser')
                    if shutil.which(name)), None)
    if browser:
        pdf_path = os.path.join(REPORT, 'rapport_semaine7-8.pdf')
        try:
            subprocess.run(
                [browser, '--headless', '--no-sandbox', '--disable-gpu',
                 f'--print-to-pdf={pdf_path}', 'file://' + html_path],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f'Could not regenerate report PDF: {exc}') from exc
    else:
        print('WARNING: aucun navigateur Chromium/Chrome trouvé; le PDF n’a pas été régénéré.')

    print('Updated:', report_md_path)
    print('Updated:', os.path.join(REPORT, 'ENF1-ENF9.md'))
    print('Updated:', os.path.join(REPORT, 'ENF1-ENF9.csv'))
    print('Updated:', html_path)
    if browser:
        print('Updated:', os.path.join(REPORT, 'rapport_semaine7-8.pdf'))


def main():
    rows = load_rows()
    expected = expected_repetitions(rows)
    write_report_files(rows, expected)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Erreur génération rapport: {exc}', file=sys.stderr)
        sys.exit(1)

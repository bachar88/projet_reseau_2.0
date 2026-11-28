# Semaine 4 : Observation des flux OpenFlow

Projet 7 : Réseau SDN et routage programmable (OpenFlow, Open vSwitch, Ryu).

## Objectif

Observer concrètement ce que le contrôleur et les commutateurs s'échangent, et le prouver par des **captures annotées**. Trois livrables obligatoires :

1. le **handshake** contrôleur / commutateur (connexion) ;
2. le **premier échange ARP** (ARP par procuration) ;
3. l'**installation des règles** (Packet-In, Packet-Out, Flow-Mod, Barrier).

À cela s'ajoutent les relevés `dump-flows` et `dump-ports` (état des tables et compteurs).

Pas de test de validation cette semaine. Prérequis : S2 + S3 validées (T1 à T4).

## Fichiers de la semaine

| Fichier | Rôle |
|---|---|
| `observation/session.sh` | Démarre la capture puis `./run.sh sdn` (ordre correct garanti) |
| `observation/capture_openflow.sh` | Capture `tcpdump` sur `lo`, port 6653 (version manuelle) |
| `observation/dump_state.sh` | Relevé `show`, `dump-flows`, `dump-ports`, `dump-groups` des 4 commutateurs, plus copie de `results/events.csv`, `topology_state.json` et `controller.log` |
| `observation/summarize_pcap.sh` | Liste lisible des messages d'une capture (repérer les numéros de trames) |
| `observation/captures/` | Fichiers `.pcap` et captures d'écran annotées (`.png`) |
| `observation/dumps/` | Sorties de `dump_state.sh` |
| `docs/semaine-4.md` | Ce document : procédure et analyse |

## Procédure

**L'ordre est critique.** `run.sh sdn` démarre le contrôleur puis la topologie : si la capture démarre après, le handshake est perdu.

`topo_sdn.py` ne lance **aucun** `pingall` tout seul (seulement avec `--pingall`), et il attend la connexion des commutateurs puis la découverte LLDP avant d'ouvrir la CLI. Le premier ARP n'a donc lieu que quand tu le déclenches.

### Option A : une commande (recommandée)

| Étape | Terminal | Commande |
|---|---|---|
| 1 | T1 | `sudo ./observation/session.sh session` (capture + `run.sh sdn`) |
| 2 | T1 | Attendre la ligne « Commutateurs vus par le contrôleur : 4/4, liens de cœur : 5/5 » et le prompt `mininet>` |
| 3 | T1 (CLI Mininet) | `h1 ping -c 1 h3` : premier ARP vers une destination inconnue (cas A) |
| 4 | T1 (CLI Mininet) | `h3 ping -c 1 h1` puis `pingall` : ARP vers des destinations connues (cas B) |
| 5 | T2 | `sudo ./observation/dump_state.sh apres_pingall` |
| 6 | T1 (CLI Mininet) | `h3 iperf3 -s &` puis `h1 iperf3 -c 10.0.0.3 -t 15` |
| 7 | T2 | Pendant l'iperf3 : `sudo ./observation/dump_state.sh pendant_iperf` |
| 8 | T1 (CLI Mininet) | `exit` : `run.sh` arrête le contrôleur, `session.sh` arrête la capture |

Variantes : `USERSPACE=1 sudo -E ./observation/session.sh session` (datapath userspace) ; `sudo ./observation/session.sh session --pingall` (un `pingall` automatique avant la CLI, mais le premier ARP se mélange alors au démarrage).

### Option B : manuelle

T1 : `sudo ./observation/capture_openflow.sh session`, puis T2 : `sudo ./run.sh sdn`, puis les étapes 2 à 7 ci-dessus. Arrêter la capture avec Ctrl+C après avoir quitté la CLI.

Une seule capture (`session`) couvre les trois livrables : on la découpe ensuite avec des filtres Wireshark.

## Lire la capture

Ouvrir `observation/captures/of_session.pcap` dans Wireshark, ou en texte :

```bash
./observation/summarize_pcap.sh observation/captures/of_session.pcap
./observation/summarize_pcap.sh observation/captures/of_session.pcap "openflow_v4" --count
```

Sens des messages : port source 6653 = contrôleur vers commutateur ; port destination 6653 = commutateur vers contrôleur.

Types OpenFlow 1.3 utiles (champ `openflow_v4.type`) :

| Type | Message | Type | Message |
|---|---|---|---|
| 0 | Hello | 13 | Packet-Out |
| 5 | Features Request | 14 | Flow-Mod |
| 6 | Features Reply | 18 | Multipart Request |
| 9 | Set Config | 19 | Multipart Reply |
| 10 | Packet-In | 20 | Barrier Request |
| 12 | Port-Status | 21 | Barrier Reply |

Filtres Wireshark par livrable :

| Livrable | Filtre |
|---|---|
| Handshake | `openflow_v4 && !lldp && openflow_v4.type != 2 && openflow_v4.type != 3` (puis zoomer sur le début de la capture) |
| Premier ARP | `openflow_v4 && arp` |
| Installation des règles | `openflow_v4 && (openflow_v4.type == 10 \|\| openflow_v4.type == 13 \|\| openflow_v4.type == 14 \|\| openflow_v4.type == 20 \|\| openflow_v4.type == 21) && !lldp && !ipv6` |
| Réduire le bruit | ajouter `&& !lldp && !ipv6 && openflow_v4.type != 2 && openflow_v4.type != 3` (LLDP, IPv6 et Echo) |

## Ce que font réellement le contrôleur et `FlowProgrammer`

Comportement lu dans `sdn_controller.py` et `flow_programmer.py` ; il sert à prévoir ce qu'on doit voir dans la capture.

| Événement | Réaction |
|---|---|
| Features Reply d'un commutateur | `install_base_rules(dp)` aussitôt : **1 Flow-Mod de suppression** (toutes les règles portant le tag de l'application, la règle LLDP de `ryu.topology` est épargnée), puis **3 Flow-Mod d'ajout** : priorité 0 (table-miss vers contrôleur), priorité 100 (ARP vers contrôleur), priorité 5 (IPv6, aucune action = abandon). **Pas de Barrier** après les règles de base. Événement `base_rules`. |
| Packet-In LLDP | Ignoré (traité par `ryu.topology`) |
| Packet-In sur un port de cœur | Ignoré : on n'apprend jamais un hôte sur le cœur |
| ARP Request, destination **inconnue** | Apprend l'hôte source, puis **diffuse en Packet-Out sur les ports d'accès seulement** (événement `arp_flood`) |
| ARP Request, destination **connue** | Installe les règles du couple (`_ensure_pair`), puis **construit lui-même la réponse ARP** et l'envoie en Packet-Out au demandeur (événement `arp_proxy_reply`) |
| ARP Reply | Apprend l'hôte, installe les règles du couple, puis transmet la réponse au demandeur en Packet-Out |
| IPv4 en table-miss | Cas rare (couple sans règle, par exemple après redémarrage) : installe le couple, puis réinjecte le paquet avec Packet-Out vers `OFPP_TABLE` |
| Port-Status | Journalisé seulement (la réaction aux pannes vient en S6) |

Le chemin d'un couple est choisi pour l'instant par `topo.shortest_path` (nombre de sauts). Les chemins A et B font tous deux deux sauts dans le cœur : relever lequel est réellement utilisé. C'est le comportement de référence avant le `PathEngine` de S5.

## Livrable 1 : handshake

À identifier pour chaque commutateur (4 connexions TCP vers 127.0.0.1:6653) :

Correspondance connexion TCP / commutateur (confirmée par le `datapath_id` des Features Reply, trames 17, 40, 66, 98) :

| Port TCP source | 41232 | 41246 | 41258 | 41270 |
|---|---|---|---|---|
| Commutateur | s1 (DPID 1) | s2 (DPID 2) | s3 (DPID 3) | s4 (DPID 4) |

| N° trame (s1 / s2 / s3 / s4) | Sens | Message | Ce que cela montre |
|---|---|---|---|
| 10-11 / 34-36 / 60-62 / 92-94 | Les deux | Hello | Négociation de la version : OpenFlow 1.3. Pour s1 à s3 le commutateur parle en premier, pour s4 c'est le contrôleur (échange simultané, l'ordre n'a pas d'importance) |
| 14 / 38 / 64 / 96 | Contrôleur vers commutateur | Features Request | Le contrôleur demande l'identité du commutateur |
| 16 / - / - / 97 | Commutateur vers contrôleur | Port-Status (s1 et s4 seulement) | `OFPPR_MODIFY` sur le port interne LOCAL du pont (`s1` trame 16, `s4` trame 97), pas sur un lien. Non prévu dans le tableau initial : voir « Observations » |
| 17 / 40 / 66 / 98 | Commutateur vers contrôleur | Features Reply | Datapath ID (1 à 4), nombre de tables, capacités |
| 19 / 41 / 67 / 100 | Contrôleur vers commutateur | Multipart Request (`OFPMP_PORT_DESC`) | Émis par `ryu.topology` (`--observe-links`) pour connaître les ports |
| 20-23 / 42-45 / 68-71 / 101-104 | Contrôleur vers commutateur | 4 Flow-Mod consécutifs : 1 suppression puis 3 ajouts (priorités 0, 100, 5) | `install_base_rules` : efface les règles de l'application (cookie `0x5d00000000000000`, masque sur l'octet de poids fort), puis table-miss, ARP vers contrôleur, abandon IPv6. Aucun Barrier |
| 24 / 46 / 72 / 105 | Commutateur vers contrôleur | Multipart Reply (`OFPMP_PORT_DESC`) | Description des ports (numéros et adresses MAC) |
| 25 / 47 / 73 / 106 | Contrôleur vers commutateur | 5e Flow-Mod | Règle LLDP de `ryu.topology`, confirmée dans la trame 25 : priorité 65535, `eth_type 0x88cc`, MAC destination `01:80:c2:00:00:0e`, cookie `0x0` |

Chaque commutateur reçoit ses 4 Flow-Mod de base dans les 15 µs qui suivent le Multipart Request, soit environ 1 ms après la Features Reply : `install_base_rules` est appelée dès la Features Reply, sans attendre la description des ports. Pas de Set Config dans cette version de Ryu (aucun message de type 9 dans la capture).

Selon la version de Ryu, un Set Config peut aussi apparaître : le noter s'il est présent. Les Packet-Out LLDP périodiques (découverte des liens) apparaissent aussi : les masquer avec `!lldp`, mais en citer un comme exemple.

Recoupement : `results/events.csv` contient `switch_connected` puis `base_rules` pour chaque commutateur, avec l'horodatage côté contrôleur.

Capture d'écran annotée : `observation/captures/handshake_annote.png`

## Livrable 2 : premier échange ARP

Deux cas à distinguer, selon que le contrôleur connaît déjà la destination.

### Cas A : destination inconnue (premier `h1 ping -c 1 h3`)

| N° trame | Sens | Message | Ce que cela montre |
|---|---|---|---|
| 7191 | s1 vers contrôleur | Packet-In (ARP Request de h1, `in_port` 1) | La règle ARP (priorité 100) envoie la requête au contrôleur, qui apprend h1 (10.0.0.1, 00:00:00:00:00:01, s1 port 1) |
| 7193 | Contrôleur vers s1 | Packet-Out (1 seul : port d'accès 2) | Diffusion contrôlée sur les ports d'accès, sauf l'entrée (`arp_flood`) |
| 7195, 7197 | Contrôleur vers s4 | 2 Packet-Out (ports d'accès 1 et 2) | Même diffusion côté s4 ; aucune trame diffusée sur le cœur, donc pas de boucle |
| 7199 | s4 vers contrôleur | Packet-In (ARP Reply de h3, `in_port` 1) | Le contrôleur apprend h3 (10.0.0.3, 00:00:00:00:00:03, s4 port 1) |
| 7201 à 7226 | Contrôleur vers s1, s2, s4 | 6 Flow-Mod, 6 Barrier Request, 6 Barrier Reply (voir livrable 3) | Les règles du couple sont installées **avant** la réponse |
| 7227 | Contrôleur vers s1 | Packet-Out (ARP Reply vers h1, port 1) | h1 reçoit la réponse, 0,8 ms après la dernière Barrier Reply |

Délais : 7191 à 7199 = 7,2 ms (diffusion et réponse de h3) ; 7199 à 7227 = 13,1 ms (installation + réponse) ; 7191 à 7227 = 20,3 ms au total.

### Cas B : destination connue (ex. `h3 ping -c 1 h1`)

| N° trame | Sens | Message | Ce que cela montre |
|---|---|---|---|
| 7503 | s4 vers contrôleur | Packet-In (ARP Request de h3 pour 10.0.0.1, `in_port` 1) | Le contrôleur reconnaît la destination. Cette requête n'est pas un ping : c'est la re-vérification unicast que Linux émet environ 5 s après le premier échange (événement `arp_proxy_reply` à 141,16 s) |
| 7505 | Contrôleur vers s4 | Packet-Out (ARP Reply fabriquée par le contrôleur) | **ARP par procuration** : la requête n'atteint jamais h1, aucune diffusion. Les règles du couple existent déjà : **aucun Flow-Mod** entre les deux trames (7,3 ms) |

Variante B' (destination connue mais **couple sans règles**), à citer pour être complet : pendant `pingall`, trame 12455 (Packet-In de s1, h2 demande h3), le contrôleur installe d'abord les règles du couple (trames 12456 et suivantes : Flow-Mod et Barrier dans l'ordre s4, s2, s1, puis sens inverse), et seulement ensuite envoie la réponse en Packet-Out. Le « aucun Flow-Mod » du cas B n'est donc vrai que lorsque le couple est déjà installé (cas 7503/7505).

Relever dans les Packet-In : `in_port`, adresse MAC source, adresse IP source (ce que le `HostTracker` apprend).

Captures d'écran annotées : `observation/captures/arp_cas_a_annote.png` (cas A, trames 7191 à 7227) et `observation/captures/arp_cas_b_annote.png` (cas B, trames 7503 et 7505)

## Livrable 3 : installation des règles

`_install_pair` installe les deux sens du couple l'un après l'autre. Pour chaque sens, `install_path` parcourt les commutateurs **de l'aval vers l'amont** et, pour chacun : un Flow-Mod (priorité 50), un Barrier Request, puis **attente** du Barrier Reply avant de passer au suivant. Un paquet ne rencontre donc jamais un commutateur sans règle.

Séquence **observée** pour h1 et h3 sur le chemin A (18 messages au total). La première passe est celle du sens de la réponse ARP (h3 vers h1), pas celle de h1 vers h3 comme annoncé dans la version précédente de ce document :

| Passe | Sens | Ordre d'installation | Messages par commutateur |
|---|---|---|---|
| 1 | h3 vers h1 (cookie `…3101`) | s1, puis s2, puis s4 (aval vers amont pour ce sens) | Flow-Mod, Barrier Request, Barrier Reply |
| 2 | h1 vers h3 (cookie `…1301`) | s4, puis s2, puis s1 | Flow-Mod, Barrier Request, Barrier Reply |

| N° trame | Commutateur | Message | Ce que cela montre |
|---|---|---|---|
| 7201 / 7203 / 7205 | s1 | Flow-Mod / Barrier Request / Barrier Reply | Passe 1, règle `nw_src=10.0.0.3, nw_dst=10.0.0.1`, priorité 50, cookie `0x5d00000000003101`, `output:1` |
| 7206 / 7208 / 7210 | s2 | Flow-Mod / Barrier Request / Barrier Reply | Même règle, `output:1` |
| 7211 / 7212 / 7214 | s4 | Flow-Mod / Barrier Request / Barrier Reply | Même règle, `output:3` ; fin de la passe 1 |
| 7215 / 7216 / 7218 | s4 | Flow-Mod / Barrier Request / Barrier Reply | Passe 2, règle `nw_src=10.0.0.1, nw_dst=10.0.0.3`, cookie `0x5d00000000001301`, `output:1` |
| 7219 / 7220 / 7222 | s2 | Flow-Mod / Barrier Request / Barrier Reply | Même règle, `output:2` |
| 7223 / 7224 / 7226 | s1 | Flow-Mod / Barrier Request / Barrier Reply | Même règle, `output:3` ; fin de la passe 2 |
| 7227 | s1 | Packet-Out (ARP Reply) | Envoyé 0,8 ms après la dernière Barrier Reply : les règles précèdent bien la réponse |

Chaque Barrier Reply arrive 0,2 à 0,4 ms après la Barrier Request (loopback) et chaque commutateur est traité en 1 à 2 ms. Les numéros de port de sortie sont conformes au tableau 3 : s1 port 3 vers s2, s2 port 2 vers s4, s4 port 1 vers h3 (chemin A).

Mesures sur la capture, comparées à `events.csv` :

| Passe | Trames | Durée Wireshark | `duration_ms` du contrôleur |
|---|---|---|---|
| h3 vers h1 | 7201 à 7214 | 4,25 ms | 5,906 ms |
| h1 vers h3 | 7215 à 7226 | 4,79 ms | 5,828 ms |
| h4 vers h1 (autre couple) | 12420 à 12434 | 11,21 ms | 15,542 ms |
| h1 vers h4 | 12435 à 12446 | 3,70 ms | 4,944 ms |

La durée du contrôleur est de 1 à 4 ms plus grande que celle de Wireshark : elle inclut la préparation et l'envoi des messages côté Python avant que la première trame ne soit visible sur `lo`. Les deux restent très inférieures à 100 ms (ENF2) ; le maximum de `events.csv` est 15,5 ms. Aucun événement `barrier_timeout` ni `rules_failed` dans `events.csv`.

Contrôle de cohérence : la capture contient 48 Flow-Mod, soit 20 de base (5 par commutateur) + 28 de chemin ; 28 Barrier Request et 28 Barrier Reply. Les 28 règles de chemin sont 4 couples de 3 commutateurs x 2 sens x 3 = 24, plus 2 couples locaux (h1-h2 sur s1, h3-h4 sur s4) x 2 sens x 1 = 4. Cela correspond aux 28 règles `priority=50` du relevé `dump-flows` (s1 : 10, s2 : 8, s3 : 0, s4 : 10) et aux 12 événements `rules_installed` (6 couples x 2 sens).

**Écart avec la conception à signaler dans le rapport :** la figure 8 montre un seul Flow-Mod par commutateur couvrant les deux sens (h1 vers h3 et h3 vers h1). Le code envoie deux passes séparées, une par sens, chacune dans son propre ordre aval vers amont. Le principe (aval d'abord, Barrier après chaque installation) est respecté ; seule la granularité diffère.

**Détail observé de l'écart (pour le rapport)** : le dump montre 28 Flow-Mod de chemin pour 12 couples orientés, soit un Flow-Mod par commutateur et par sens (6 pour un couple à trois commutateurs : trames 7201, 7206, 7211, 7215, 7219, 7223), au lieu de 3 dans la figure 8. De plus, l'ordre dépend du déclencheur : après une ARP Reply (h3 répond à h1), la passe 1 installe le sens h3 vers h1 (s1, s2, s4) ; après une ARP Request vers une destination connue (trame 12455, h2 demande h3), la passe 1 installe h2 vers h3 (s4, s2, s1). Dans les deux cas, l'installation se fait de l'aval vers l'amont pour chaque sens, avec un Barrier après chaque Flow-Mod.

Vérifié sur la capture réelle : le chemin utilisé est le chemin A (s1 port 3, s2 port 2, s4 port 1) et les Flow-Mod (trames 7201 à 7226) précèdent bien le Packet-Out de la réponse ARP (trame 7227).

Recoupement : `results/events.csv` contient un événement `rules_installed` **par sens** (donc deux par couple), avec `duration_ms`, `path`, et dans le détail `switches=3 cookie=0x5d…`. Cette durée va du premier Flow-Mod à la dernière Barrier Reply de **cette passe** : elle doit être proche du délai mesuré dans Wireshark entre ces deux trames (objectif ENF2 : moins de 100 ms). Des événements `barrier_timeout` ou `rules_failed` ne doivent pas apparaître.

Capture d'écran annotée : `observation/captures/regles_annote.png`

## Relevé des tables de flux

Fichier : `observation/dumps/state_apres_pingall.txt`.

Règles attendues sur chaque commutateur, à confirmer avec `dump-flows` :

| Priorité | Correspondance | Action | Cookie |
|---|---|---|---|
| 100 | `arp` | vers le contrôleur | `0x5d00000000000000` |
| 50 | `ip, nw_src, nw_dst` | `output:<port>` (une règle par commutateur traversé et par sens) | `0x5d0000000000PPCC` |
| 5 | `ipv6` | `drop` | `0x5d00000000000000` |
| 0 | tout | vers le contrôleur (table-miss) | `0x5d00000000000000` |
| 65535 | `dl_dst=01:80:c2:00:00:0e, dl_type=0x88cc` (LLDP) | vers le contrôleur | `0x0` (installée par `ryu.topology`, pas de tag `0x5d`) |

Structure du cookie : `0x5D` (octet de poids fort, marque l'application), puis `PP` = identifiant du couple orienté (bits 8 à 15) et `CC` = identifiant du chemin (bits 0 à 7). Valeurs observées : `PP` s'écrit avec le numéro de l'hôte source puis celui de l'hôte destination (`0x13` = h1 vers h3, `0x31` = h3 vers h1) ; `CC` vaut `01` pour le chemin A et `00` pour un couple situé sur un seul commutateur (h1 vers h2). Décodage dans un terminal :

```bash
c=0x5d00000000001301
printf 'couple=0x%x chemin=%d\n' $(( (c >> 8) & 0xFF )) $(( c & 0xFF ))
```

Le cookie de chaque règle de chemin apparaît aussi dans `events.csv` (détail de `rules_installed`) ; comparer avec le libellé `path` pour savoir à quel chemin correspond chaque identifiant.

Points à contrôler et à commenter :

| Point | Ce qu'il faut relever |
|---|---|
| Numéros de port des règles IPv4 | Cohérents avec le tableau 3 du rapport (s1 port 3 = chemin A, s1 port 4 = chemin B) |
| Chemin choisi | A ou B (résultat de `shortest_path` sur une égalité) : à noter comme référence avant S5 |
| Compteurs `n_packets` | Quelles règles ont réellement servi pendant `pingall` |
| Règles de base | Présentes sur les 4 commutateurs avec le même cookie `0x5d00000000000000` |
| Nombre de règles IPv4 | 12 couples orientés au total (T4) |

## Résultat observé après `pingall`

Relevé réel (`state_apres_pingall.txt`, après `h1 ping -c 1 h3`, `h3 ping -c 1 h1` puis `pingall` : 0 % de perte, 12/12).

| Observation | Valeur relevée | Interprétation |
|---|---|---|
| Règles de base | Sur s1 à s4 : ARP vers contrôleur (priorité 100), IPv6 `drop` (priorité 5), table-miss (priorité 0), toutes avec le cookie `0x5d00000000000000` | Conforme à `install_base_rules` |
| Règle LLDP | Cookie `0x0`, priorité 65535, `dl_dst=01:80:c2:00:00:0e`, `dl_type=0x88cc`, vers le contrôleur ; entre 692 et 1039 paquets en 316 s selon le commutateur | Installée par `ryu.topology` : découverte permanente des liens |
| Chemin choisi | s1 : h1 vers h3 sort par le port 3 (vers s2) ; s2 : sortie port 2 (vers s4) ; s4 : sortie port 1 (vers h3) ; **s3 n'a aucune règle de chemin** | Tous les flux gauche-droite empruntent le chemin A ; le chemin B reste inutilisé, comme avec STP |
| Règles de chemin | s1 : 10 règles ; s2 : 8 règles ; s3 : 0 | s2 ne porte que les 4 couples qui traversent le cœur (h1h3, h1h4, h2h3, h2h4, dans les deux sens) |
| Cookies | `0x…1301` = h1 vers h3, `0x…3101` = h3 vers h1, `0x…1200` = h1 vers h2 | `CC=01` : chemin A ; `CC=00` : couple local à s1 |
| Compteurs de chemin | Couple h1/h3 : 4 paquets par sens ; tous les autres : 2 par sens ; 98 octets par paquet | 2 par sens = la requête et la réponse du `pingall` ; 4 pour h1/h3 = les 2 pings manuels en plus ; 98 octets = 84 (IP) + 14 (Ethernet) |
| ARP remontés au contrôleur | s1 : 8 ; s4 : 9 ; s2 et s3 : 0 | L'ARP n'est traité qu'aux commutateurs d'accès |
| Table-miss | `n_packets=0` sur les commutateurs relevés | Aucun paquet n'a eu besoin du recours : ARP, IPv6, LLDP et IPv4 étaient tous couverts par une règle |
| Âge des règles | Règles de base : 316 s ; règles h1/h3 : 180 s ; autres couples : 82 s | Chronologie : démarrage, puis premier ping, puis `pingall` |

## Observations complémentaires sur la capture

| Observation | Valeur | Interprétation |
|---|---|---|
| Composition de la capture | 14 645 Packet-Out + 10 455 Packet-In sur environ 25 300 messages OpenFlow (plus de 99 %) | Presque tout est du LLDP de découverte de liens (et quelques ARP). Les messages « utiles » (Flow-Mod, Barrier) sont très peu nombreux. À retenir pour l'indicateur de surcharge de contrôle (ENF5) : il faudra filtrer le LLDP |
| Port-Status | 19 au total : 2 pendant la connexion (trames 16 et 97) + 17 à l'arrêt | Les 17 de l'arrêt correspondent à la fermeture de Mininet, pas à une panne. Les 2 du début (trames 16 et 97) sont des `OFPPR_MODIFY` sur le port interne LOCAL de s1 et s4 : sans conséquence pour le routage |
| `events.csv` à l'arrêt | `link_down`, `switch_disconnected`, `switch_leave` à 1795862290 | Artefact de `exit` dans Mininet : ne pas le compter comme panne dans les mesures de S6 |
| `port_status` dans `events.csv` | Le détail vaut `UP` même quand les ports sont supprimés à l'arrêt | Le journal ne distingue pas ADD, DELETE et MODIFY : à corriger en S6 (journaliser `reason` et l'état du lien) |
| Chemin choisi | A pour les 4 couples gauche-droite ; aucune règle de chemin sur s3 | `shortest_path` départage l'égalité A/B en faveur de A. Référence avant le `PathEngine` de S5 |
| Echo Request / Reply | Absents de la liste filtrée (types 2 et 3 exclus) | Le filtre les masque volontairement |


## Compteurs de ports pendant iperf3

Fichier : `observation/dumps/state_pendant_iperf.txt`. Dans `dump-ports`, repérer les compteurs `tx pkts` / `tx bytes` du port du chemin utilisé : ils doivent croître alors que ceux de l'autre chemin restent presque immobiles.

Ces compteurs sont ceux que le `StatsMonitor` lira en S5 : noter leur format pour préparer le calcul de débit.

### Résultat observé pendant iperf3

Relevé réel (`state_pendant_iperf.txt`, `duration` des ports d'environ 726 s, comparé au relevé `apres_pingall` à 316 s). `h1 iperf3 -c 10.0.0.3` : tout le trafic passe par le chemin A.

| Port | Compteur | À 316 s | Pendant iperf3 | Écart |
|---|---|---|---|---|
| s1 port 1 (depuis h1) | rx | 26 pkts / 2 108 o | 2 655 pkts / 7 699 652 o | +7,70 Mo |
| s1 port 3 (vers s2, chemin A) | tx | 370 pkts / 22 796 o | 3 319 pkts / 7 359 378 o | +7,34 Mo |
| s2 port 2 (vers s4, chemin A) | tx | 369 pkts / 22 736 o | 3 326 pkts / 7 380 112 o | +7,36 Mo |
| s4 port 1 (vers h3) | tx | 375 pkts / 22 996 o | 3 344 pkts / 7 418 818 o | +7,40 Mo |
| s1 port 4, s3 ports 1 et 2, s4 port 4 (chemin B) | tx | 359 à 360 pkts / environ 21 800 o | 811 à 812 pkts / 48 886 à 48 946 o | environ +27 Ko |
| s2 port 3 (transversal s2-s3) | tx | 360 pkts / 21 816 o | 812 pkts / 48 946 o | environ +27 Ko |

Points à retenir :

- Le chemin A a vu passer environ 7,3 Mo ; le chemin B et le lien transversal sont restés pratiquement immobiles. Leurs compteurs sont tous identiques (811 ou 812 paquets, environ 48,9 Ko) : c'est le seul LLDP, environ 1,1 paquet/s, soit 0,5 kbit/s par lien, négligeable devant 5 ou 10 Mb/s.
- Les compteurs de règles confirment : sur s1, `…1301` (h1 vers h3) est passé de 4 à 2 510 paquets et `…3101` (acquittements) de 4 à 2 347 ; sur s3, aucune règle de chemin.
- Le chemin « retour » (s4 port 3, tx : 3 304 pkts / 213 764 o) est constitué d'acquittements TCP d'environ 65 octets.
- Format à exploiter en S5 : `dump-ports` donne des compteurs **cumulatifs** (`rx/tx pkts`, `bytes`, `drop`, `errs`) et `duration`. Le débit se calcule par différence entre deux relevés : `delta_tx_bytes x 8 / delta_t`. Utiliser les **octets** et non les paquets : sur le chemin A, 7 421 580 o pour 3 340 pkts donne 2 222 o par paquet, supérieur à la MTU de 1 500, ce qui indique une segmentation matérielle (GSO/GRO) sur les interfaces virtuelles.
- Les relevés des quatre commutateurs sont pris l'un après l'autre : les valeurs croissent légèrement de s1 à s4 (par exemple 7,36 Mo en sortie de s1, 7,38 Mo en entrée de s2). Il ne faut pas comparer les compteurs de deux commutateurs différents, seulement les deltas d'un même port avec son propre `duration`.
- Hypothèse à vérifier : le rx de s1 port 1 (7,70 Mo) dépasse le tx de s1 port 3 (7,36 Mo) d'environ 340 Ko. Les liens d'accès à 100 Mb/s remplissent probablement la file d'attente du limiteur `tc` du lien de cœur à 10 Mb/s. Cette file introduit de la latence en cas de saturation, à garder en tête pour S5 et S6.
- Les `drop=1` isolés sur certains ports sont déjà présents au relevé de 316 s et n'ont pas changé : ils ne sont pas liés à iperf3.

## Checklist des livrables

- [ ] `of_session.pcap` committé
- [x] Capture annotée du handshake
- [x] Captures annotées du premier ARP (cas A et cas B)
- [x] Capture annotée de l'installation des règles
- [ ] `state_apres_pingall.txt` et `state_pendant_iperf.txt` committés (avec `events_*.csv`)
- [x] Tableaux de ce document remplis avec les vrais numéros de trames
- [x] Écart conception / implémentation (une passe par sens) noté dans ce document ; à reporter dans le rapport

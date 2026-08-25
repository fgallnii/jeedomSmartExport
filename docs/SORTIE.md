# Contenu d'un export

Ce document décrit **où se trouve quoi**. Pour ce que ces fichiers permettent de faire et
comment les lire, voir [FONCTIONNEL.md](FONCTIONNEL.md).

Description de chaque fichier produit, à quoi il sert et ce qu'on y trouve. Les
chiffres entre parenthèses viennent de l'installation de référence (198
équipements, 49 nœuds Z-Wave, 40 équipements Zigbee, 72 scénarios).

## Racine

| Fichier | Contenu |
|---|---|
| `README.md` | point d'entrée : source, date, tableau de statut des étapes, liens vers les sections, liste des zones non masquées |
| `MANIFEST.json` | tous les fichiers produits avec leur taille, le statut et le détail de chaque étape, la durée totale |
| `logs/export.log` | journal horodaté de l'exécution |

## `00-systeme/` — l'installation et son hôte

| Fichier | Contenu |
|---|---|
| `jeedom.md` | version du cœur, nom, fuseau, coordonnées, compteurs, clés de configuration du cœur |
| `materiel.md` | modèle de machine, OS, noyau, processeur, mémoire, disques, réseau, **dongles radio et leurs chemins `/dev/serial/by-id`**, services actifs, containers, paquets clés, cron système |
| `plugins.md` | tableau des plugins : version locale et distante, source, nombre d'équipements, nombre de clés de configuration, plus les configurations résiduelles de plugins désinstallés |
| `plugins/<plugin>.md` | une page par plugin hors cœur (37) : métadonnées, **configuration complète**, liste de ses équipements |
| `taches-planifiees.md` | table `cron` (26 tâches) avec planification et cible résolue, et écouteurs d'évènements avec les commandes écoutées nommées |
| `interfaces.md` | Design et vues : plans, dimensions, types d'éléments placés, zones, widgets et CSS personnalisés |
| `utilisateurs.md` | comptes, profils, état ; les empreintes vont dans le fichier de secrets |
| `php-personnalise/<fichier>.md` | fonctions PHP personnalisées appelables depuis les scénarios, reproduites intégralement |
| `configuration.json` | table `config` complète, groupée par plugin (536 clés) |
| `raw/materiel.json`, `raw/interfaces.json` | données brutes correspondantes |

## `01-lieux/` — les pièces

| Fichier | Contenu |
|---|---|
| `README.md` | arborescence des objets avec le nombre d'équipements, puis vue tabulaire avec le chemin complet |
| `<piece>.md` | une page par pièce (22) : équipements rattachés avec marque, modèle, état et nombre de commandes, liens vers les fiches |

## `02-equipements/` — le cœur de la documentation

| Fichier | Contenu |
|---|---|
| `README.md` | index des 198 équipements : pièce, plugin, protocole, marque, modèle, état, commandes |
| `par-plugin.md`, `par-protocole.md`, `par-marque.md` | mêmes équipements regroupés selon trois axes, avec répartition chiffrée |
| `<piece>/<equipement>.md` | **la fiche** (voir ci-dessous) |
| `<piece>/raw/<equipement>.json` | équipement et commandes bruts |

Une fiche contient :

- un en-tête YAML (`type`, `nom`, `piece`, `plugin`, `protocole`, `marque`, `modele`, `actif`) ;
- l'identité : pièce et chemin complet, plugin, identifiant logique, marque,
  modèle, référence, type générique, visibilité, timeout, tags, catégories, dates ;
- la configuration Jeedom, paramètre par paramètre ;
- les commandes : nom, type, sous-type, identifiant logique, unité, type
  générique, historisation, valeur courante, puis la configuration de chacune ;
- le **croisement protocole** :
  - Zigbee : lien vers la fiche Zigbee, IEEE, marque et modèle du convertisseur,
    rôle réseau, alimentation, firmware, nombre de capacités, **options
    configurées** et **options réglables** avec leur description ;
  - Z-Wave : lien vers la fiche du nœud, fabricant, produit, description,
    sécurité, état, lien vers la base de compatibilité, puis le **tableau complet
    des paramètres de configuration du module** (numéro, libellé, valeur,
    signification, défaut, plage, description) et les groupes d'association.

## `03-scenarios/` — la logique

| Fichier | Contenu |
|---|---|
| `README.md` | index des 72 scénarios : groupe, objet, mode, déclencheurs, état, dernier lancement, et répartition par mode |
| `<scenario>.md` | paramètres, options, puis la **logique** : arbre des blocs, conditions et actions, code PHP dans des blocs `php`, avec les références résolues (`scenario_id = 18 (Exterieur Smart Off)`, identifiants de commande en `[Pièce][Équipement][Commande]`) |
| `raw/<scenario>.json` | scénario et export brut |

## `04-variables/`

`variables.md` liste les variables Jeedom avec leur valeur au moment de l'export
et sa taille. Le tableau abrège au-dela de 120 caractères, pour rester lisible :
les valeurs concernées sont reprises entières sous « Valeurs completes », en bloc
de code, réindentées quand il s'agit de JSON. `variables.json` donne les mêmes
valeurs sous forme exploitable par un programme, et c'est ce fichier que relit
l'analyse.

## `05-interactions/`

Produit seulement si des interactions vocales existent : requêtes, réponses, état.

## `06-zwave/` — le réseau Z-Wave

| Fichier | Contenu |
|---|---|
| `README.md` | contrôleur et clé USB (matériel réel, état, versions SDK et zwave-js-server, port série, clés de sécurité, passerelle MQTT), section **sauvegarde NVM** (pour chaque image : format réel, réseau, nombre de nœuds réellement contenus et verdict de restaurabilité, puis procédure), section **« la NVM suffit-elle ? »** détaillant élément par élément ce qu'elle couvre, tableau des 49 nœuds, synthèse des interviews |
| `noeuds/<id>-<nom>.md` | identification (fabricant, produit, description, firmware, classe d'appareil, fichier de configuration, lien base de compatibilité), réseau et alimentation, **état et qualité radio** (RTT, RSSI, route et répéteurs, voisins), sécurité et classes actives, **paramètres de configuration** avec valeurs possibles détaillées, groupes d'association nommés, associations, endpoints et classes de commande, valeurs courantes |
| `raw/nvm/*.bin` | toutes les sauvegardes NVM du contrôleur |
| `raw/nvm/*.bin.json` | chaque image convertie par `@zwave-js/nvmedit` : format, home ID, table des nœuds avec voisins et routes. Sans clé de chiffrement. Absent si l'outil n'est pas disponible |
| `raw/store/*.jsonl` | cache du driver zwave-js |
| `raw/settings.json`, `raw/nodes-names.json`, `raw/users.json` | réglages de Zwave-JS-UI, noms des nœuds, comptes de l'interface |
| `raw/noeuds/<id>.json` | modèle complet de chaque nœud |

## `07-zigbee/` — le réseau Zigbee

| Fichier | Contenu |
|---|---|
| `README.md` | coordinateur (type, IEEE, firmware, adaptateur, port série), paramètres réseau (canal, PAN ID, extended PAN ID), configuration Z2M, tableau des 40 équipements, répartition par marque, rôle et alimentation |
| `sauvegarde-cle.md` | **sauvegarde de la clé** : qualification du `coordinator_backup.json` (format, date, réseau, périphériques inclus), limites propres à l'adaptateur, rôle de chaque fichier, convertisseurs externes, procédure de remplacement d'une clé morte, avertissement de confidentialité |
| `peripheriques/<nom>.md` | identité matérielle (marque, modèle, référence, IEEE, adresse réseau, rôle, alimentation, date code, firmware, OTA, interview), capacités exposées avec accès et bornes, endpoints et clusters, **bindings** et **reportings configurés**, options configurées, **options réglables**, dernier état connu |
| `raw/store/` | `configuration.yaml` et ses versions antérieures, `coordinator_backup.json`, `database.db`, `state.json` |
| `raw/converters/` | convertisseurs externes référencés par la configuration |
| `raw/bridge-*.json`, `raw/equipements/*.json`, `raw/etats-retenus.json` | données MQTT brutes |

## `08-base-de-donnees/`

| Fichier | Contenu |
|---|---|
| `jeedom-config.sql.gz` | dump de toutes les tables sauf l'historique (165 Ko) |
| `jeedom-history.sql.gz` | dump de `history` et `historyArch` si `dump_history` (20 Mo) |
| `schema.md` | moteur, taille, inventaire des 32 tables avec lignes et taille, appartenance au dump de configuration, et commandes de restauration |
| `raw/tables.json` | inventaire brut |

## `09-filesystem/`

| Fichier | Contenu |
|---|---|
| `backup-Jeedom-<version>-<date>.tar.gz` | sauvegarde native Jeedom, la plus récente disponible (203 Mo) |
| `config-et-plugins.tar.gz` | archive ciblée : configuration du cœur, `data/`, données et configuration de chaque plugin, convertisseurs, `/etc/mosquitto` (47 Mo) |
| `inventaire.md` | contenu, âge de la sauvegarde native, avertissement de confidentialité, procédures de restauration |

## `10-reprovisioning/`

| Fichier | Contenu |
|---|---|
| `GUIDE.md` | **table de couverture** de la sauvegarde et hors-périmètre assumé, restauration à l'identique, procédure « la clé Z-Wave a grillé », procédure « la clé Zigbee a grillé », migration vers une autre solution, points de vigilance |
| `equipements.csv` | inventaire machine : pièce, chemin, équipement, identifiant, plugin, protocole, marque, modèle, référence, identifiant logique, IEEE Zigbee, nom Zigbee, node Z-Wave, nom Z-Wave, commandes, état, chemin de la fiche |
| `mapping-jeedom-zwave-zigbee.json` | mêmes données en JSON |

## L'analyse croisée (optionnelle)

Produite par `python jeedom_smart_export.py analyse`, hors ligne, depuis les `raw/` de
l'export. Elle **enrichit les fiches existantes** plutôt que d'en créer d'autres.

### Blocs injectés dans les fiches

Chaque fiche d'équipement (`02-equipements/**`) et de scénario (`03-scenarios/*`)
reçoit, juste après son titre, un bloc encadré par `<!-- analyse:debut -->` et
`<!-- analyse:fin -->`. Une nouvelle exécution le remplace au lieu de l'empiler.

| Fiche | Bloc ajouté |
|---|---|
| équipement | « À quoi sert cet équipement » : rôle (intention saisie, rédaction Claude, ou déduction avec ses indices), **Sous-modules** — ce dont il dérive, **Utilisé par** — qui en dépend et pour quoi faire, **Chaîne fonctionnelle** amont et aval |
| scénario | « Ce que fait ce scénario » : description, ce qui le lance, **Équipements impliqués** avec la référence complète, variables lues et écrites, scénarios appelés, références non résolues |
| variables | « Rôle de chaque variable » : qui l'écrit, qui la lit, à quoi elle sert |

### Fichiers ajoutés

| Fichier | Contenu |
|---|---|
| `00-systeme/comprehension.md` | compréhension d'ensemble rédigée par le modèle : organisation, sous-systèmes, conventions, dépendances critiques, à reproduire en priorité. Présent seulement avec `--enrichir` |
| `11-analyse/README.md` | ce qui a été relié, l'architecture en étages, où regarder, limites assumées |
| `11-analyse/chaines-fonctionnelles.md` | les étages, puis pour chaque équipement matériel la chaîne jusqu'aux scénarios |
| `11-analyse/points-attention.md` | équipements sans consommateur, variables orphelines ou inexistantes, références construites à l'exécution, scénarios inactifs |
| `11-analyse/graphe.json` | graphe complet : nœuds typés avec leur nom, arêtes qualifiées, expressions traduites |
| `11-analyse/dependances.csv` | les mêmes arêtes à plat, avec identifiants **et** noms |
| `11-analyse/intentions.example.yaml` | gabarit pré-amorcé de tous les identifiants, à copier en `intentions.yaml` |

Convention de référence dans tous les blocs :

```
Nom de commande, `#[Pièce][Équipement][Commande]#`, `#1234#`
```

Les liens entre fiches sont relatifs et vérifiés : la documentation reste lisible
telle quelle si elle est déplacée ou hébergée ailleurs.

## Exploitation par un outil ou une IA

- chaque fiche porte un en-tête YAML permettant de filtrer sans analyser le corps ;
- `MANIFEST.json` donne l'inventaire complet et le statut de chaque étape, ce qui
  permet de savoir si une section manque par échec ou par configuration ;
- les sous-dossiers `raw/` font foi en cas de doute sur une valeur ;
- `equipements.csv` et `mapping-jeedom-zwave-zigbee.json` sont les points d'entrée
  pour un traitement automatique ;
- les identifiants réseau (IEEE Zigbee, node ID Z-Wave) sont les clés de jointure
  entre les trois sources.

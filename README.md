# jeedomSmartExport

[![Licence MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Jeedom 4.4+](https://img.shields.io/badge/jeedom-4.4%2B-green.svg)](https://www.jeedom.com/)
[![Analyse locale](https://img.shields.io/badge/LLM-local%20possible-orange.svg)](docs/LLM-LOCAL.md)

Sauvegarde **et** documentation d'une installation domotique Jeedom : base de
données, filesystem, et export Markdown exploitable par un humain comme par une
IA — inventaire des équipements, scénarios, variables, pièces, plus la
configuration réelle des modules Z-Wave et Zigbee lue dans Zwave-JS-UI et
Zigbee2MQTT.

L'objectif n'est pas seulement de restaurer à l'identique, mais de pouvoir
**reprovisionner** une autre solution domotique avec le même matériel et le même
fonctionnel — y compris après la perte d'une clé USB, grâce à la sauvegarde NVM
du contrôleur Z-Wave et à l'identité réseau du coordinateur Zigbee.

Un export complet prend environ trente secondes et produit près de 900 fichiers.

## Installation

Prérequis : **Python 3.9 ou plus récent**, et un accès SSH + API à une installation
**Jeedom 4.4 ou plus récente**. Rien d'autre — pas de serveur à installer, pas de compte
à créer.

```bash
git clone https://github.com/fgallnii/jeedomSmartExport.git
cd jeedomSmartExport
python -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -r requirements.txt
cp config.example.yaml config.yaml
```

`requirements.txt` couvre la sauvegarde, l'export, l'analyse, et la rédaction par
**modèle local**. Le paquet `anthropic` n'est nécessaire que pour l'API Claude ou Bedrock :
`pip install -r requirements-anthropic.txt`.

Fonctionne sous **Windows, Linux et macOS** : l'accès SSH passe par paramiko, aucun
client `ssh` n'est requis. Il peut aussi tourner **directement sur la machine qui
héberge Jeedom** — laisser `ssh.host` vide bascule en exécution locale, sans SSH vers
soi-même.

Puis renseigner `config.yaml` — le seul fichier contenant des secrets, ignoré par
Git et à laisser en `0600`. Trois valeurs suffisent pour démarrer : la clé API
Jeedom, l'accès SSH au serveur, et les identifiants de l'interface Zwave-JS-UI.
Voir la [référence de configuration](docs/CONFIGURATION.md).

## Utilisation

```bash
# Découverte : teste les accès, détecte la topologie. Ne modifie rien.
python jeedom_smart_export.py probe

# Export complet
python jeedom_smart_export.py export

# Une ou plusieurs étapes seulement (option répétable)
python jeedom_smart_export.py export --only zwave --only zigbee

# Analyse croisée : qui dépend de quoi. Hors ligne, sur un export existant.
python jeedom_smart_export.py analyse

# Documentation fonctionnelle rédigée par un modèle local : rien ne sort de la
# machine, aucun coût. Compter ~3 h pour 270 éléments sur un portable.
python jeedom_smart_export.py analyse --enrichir --fournisseur ollama
```

`probe` écrit `probe/probe-report.json` et `probe/suggested-config.yaml`, qui
contient les valeurs détectées à recopier dans `config.yaml` : chemins des
données des plugins, nom des containers, version de Jeedom. `--output <dossier>`
change leur destination.

### Étapes

| Clé | Produit | Prérequis |
|---|---|---|
| `systeme` | `00-systeme/materiel.md`, fonctions PHP personnalisées | SSH |
| `zigbee` | `07-zigbee/` | MQTT (+ SSH pour la clé réseau et le backup coordinateur) |
| `zwave` | `06-zwave/` | SSH (+ identifiants Zwave-JS-UI pour les données enrichies) |
| `jeedom` | `00-` à `05-` | clé API (+ SSH pour variables, interactions, configuration des plugins) |
| `base` | `08-base-de-donnees/` | SSH |
| `filesystem` | `09-filesystem/` | SSH |
| `reprovisioning` | `10-reprovisioning/` | étape `jeedom` |

Les étapes sont indépendantes : l'échec de l'une est consigné dans
`MANIFEST.json` et n'empêche pas les autres. Les dépendances sont ajoutées
automatiquement quand on utilise `--only`.

## Analyse croisée

`analyse` est une commande **optionnelle** qui travaille hors ligne sur un export
existant et **enrichit les fiches Markdown déjà produites**. Là où l'export répond
« quels équipements existe-t-il », l'analyse répond « à quoi sert celui-ci, qui en
dépend, et qu'est-ce qui casse si je le retire ».

```bash
python jeedom_smart_export.py analyse
```

Elle reconstitue un graphe de dépendances depuis toutes les formes de référence que
Jeedom mélange : identifiants `#1234#`, noms conviviaux
`#[Pièce][Équipement][Commande]#`, appels `cmd::byString`, `setData`/`getData` pour
les variables, déclencheurs, écouteurs, tâches et interfaces. Le sens de chaque lien
vient du **type de la commande citée** — une commande d'information est lue, une
commande d'action est actionnée — ce qui distingue lecture et écriture sans
interpréter le PHP.

Chaque fiche d'équipement et de scénario reçoit un bloc délimité, remplacé et non
empilé à chaque exécution :

```markdown
<!-- analyse:debut -->
## À quoi sert cet équipement
…rôle, sous-modules, utilisé par, chaîne fonctionnelle…
<!-- analyse:fin -->
```

Les productions transverses vont dans `11-analyse/` : `graphe.json`,
`dependances.csv`, `points-attention.md`, `chaines-fonctionnelles.md`.

Sur l'installation de référence : **1 188 dépendances**, **271 fiches enrichies**,
**43 points d'attention**, et une architecture en cinq étages qu'aucune donnée
Jeedom ne déclare — 89 équipements matériels, 48 abstractions, 29 agrégats, jusqu'à
sept niveaux de dérivation.

### Rédaction assistée par un LLM

Le graphe établit les faits ; il ne les met pas en mots. Avec un modèle accessible,
`analyse` fait rédiger la documentation fonctionnelle, en deux passes : un premier
appel voit l'inventaire complet et produit une compréhension d'ensemble
(`00-systeme/comprehension.md`), puis chaque équipement, scénario et variable est
rédigé avec cette compréhension en contexte.

```bash
python jeedom_smart_export.py analyse --simuler              # chiffre le coût, n'appelle rien
python jeedom_smart_export.py analyse --enrichir --limite 3  # essai à petite échelle
python jeedom_smart_export.py analyse --enrichir             # tout
python jeedom_smart_export.py analyse --enrichir --forcer   # tout à neuf, cache ignoré
```

Trois garde-fous, parce que cela consomme des jetons :

- `--simuler` construit tous les prompts et chiffre la dépense sans appeler l'API —
  **4,29 $** pour les 270 éléments de l'installation de référence, **0,23 $** pour un
  essai à trois ;
- la compréhension d'ensemble sert de préfixe commun aux 275 appels et porte
  `cache_control`, ce qui réduit son coût de 90 % — d'où le chiffre ci-dessus ;
- chaque réponse est mise en cache sur disque, indexée par les faits envoyés :
  relancer sur un export inchangé ne coûte rien et ne fait pas varier les textes.

Le modèle peut aussi être **local**, et c'est le mode recommandé pour une installation
domestique : `llm.provider: ollama` avec `qwen2.5:7b` n'envoie **rien** à l'extérieur, ne
coûte **rien** et ne demande aucun compte — contre environ 3 à 5 h pour l'installation de
référence et une prose plus générique. Le guide pas à pas, d'Ollama non installé jusqu'à
la passe complète, est dans **[docs/LLM-LOCAL.md](docs/LLM-LOCAL.md)** ; la référence des
clés dans [docs/CONFIGURATION.md](docs/CONFIGURATION.md#modèle-local-avec-ollama).

Le modèle ne reçoit que des faits établis par l'analyse statique, et la consigne de
ne pas en inventer d'autres. Sans clé, l'analyse reste utilisable : elle produit les
dépendances et un rôle **déduit** de quatre signaux convergents, restitué avec ses
indices et un niveau de confiance — Jeedom ne renseigne `generic_type` que sur trois
équipements sur 198.

Avant transmission, les dossiers de faits sont **expurgés** : valeurs chiffrées
`crypt:`, chaînes hexadécimales et blocs base64 de 24 caractères ou plus, numéros de
téléphone, plus les règles `privacy` de la configuration. Vérifié sur l'installation
de référence : un jeton d'API en base64 dans un scénario et une empreinte dans une
valeur de variable étaient bien retirés, les identifiants légitimes préservés. Le
détail de ce qui sort — et de ce qui reste — est dans
[docs/SECURITE.md](docs/SECURITE.md).

Un fichier `intentions.yaml`, pré-amorcé par la commande, permet enfin d'écrire à la
main ce que ni le graphe ni le modèle ne peuvent savoir. Il a priorité sur tout le
reste, et se désigne au besoin avec `--intentions <fichier>`.

## Ce qui est collecté

| Source | Accès | Contenu |
|---|---|---|
| Jeedom | API JSON-RPC | objets, équipements, commandes, scénarios avec leur logique, plugins, utilisateurs |
| Jeedom | SQL via SSH | variables, interactions, table `config` complète, tâches cron, Design et vues |
| Jeedom | SSH | sauvegarde native, `core/config`, `data`, données et configuration de chaque plugin, fonctions PHP personnalisées |
| Zwave-JS-UI | socket.io authentifié | nœuds avec fabricant, produit et description réels, état et qualité radio, paramètres de configuration avec libellés, groupes d'association nommés, déclenchement de sauvegarde NVM |
| Zwave-JS-UI | fichiers du plugin | cache du driver, réglages, clés S0/S2, toutes les sauvegardes NVM — **chacune validée** par `@zwave-js/nvmedit` : format, réseau, nombre de nœuds réellement contenus |
| Zigbee2MQTT | MQTT | coordinateur, réseau, équipements (endpoints, clusters, bindings, reportings, capacités, options configurées et réglables) |
| Zigbee2MQTT | fichiers du plugin | `configuration.yaml`, `coordinator_backup.json`, `database.db`, convertisseurs externes |
| Hôte | SSH | matériel, OS, mémoire, disques, réseau, **dongles radio et leurs chemins stables**, services, containers, paquets |
| Broker MQTT | SSH | configuration, ACL, certificats |

> Ni Zwave-JS-UI ni Zigbee2MQTT n'exposent d'API REST utilisable de l'extérieur :
> le premier sert son SPA avant ses routes et ne dialogue qu'en socket.io, le
> second passe par MQTT. Sur une installation Jeedom standard, les deux sont
> **embarqués dans les plugins** (`plugins/zwavejs`, `plugins/z2m`) et non
> conteneurisés. Le détail de ces interfaces est consigné dans
> [docs/PROTOCOLES.md](docs/PROTOCOLES.md).

## Arborescence produite

```
export/2026-08-18_2144/            # ou export/current/ selon output.layout
├── README.md                      # statut des étapes, index, zones non masquées
├── MANIFEST.json                  # fichiers produits, statut et détail de chaque étape
├── 00-systeme/                    # cœur, matériel, plugins, tâches, interfaces, PHP
├── 01-lieux/                      # pièces et arborescence
├── 02-equipements/                # une fiche par équipement, Jeedom + protocole fusionnés
├── 03-scenarios/                  # déclencheurs, conditions, actions, code
├── 04-variables/
├── 05-interactions/               # si des interactions existent
├── 06-zwave/                      # réseau, nœuds, paramètres, sauvegardes NVM
├── 07-zigbee/                     # réseau, périphériques, sauvegarde de la clé
├── 08-base-de-donnees/            # dumps configuration et historique séparés
├── 09-filesystem/                 # sauvegarde native + archive ciblée
├── 10-reprovisioning/             # guide, equipements.csv, mapping JSON
├── 11-analyse/                    # optionnel : dépendances, rôles, chaînes
└── logs/export.log
```

Le détail de chaque fichier est décrit dans [docs/SORTIE.md](docs/SORTIE.md).

Chaque fiche croise les trois sources : identité Jeedom (nom, pièce, plugin,
commandes, seuils, actions), identité matérielle (marque, modèle, fabricant,
référence) et configuration réelle du module — paramètres Z-Wave avec leur
libellé et leur description, associations, options Zigbee, qualité de liaison.

## Confidentialité

`secrets.mode` pilote le traitement des clés API, mots de passe, clés Z-Wave S0/S2
et clé réseau Zigbee :

- `separate` (défaut) — masqués dans les documents produits, valeurs réelles
  regroupées dans `secrets/<horodatage>-secrets.yaml` en `0600`, hors du dossier
  d'export ;
- `clear` — aucun masquage ;
- `masked` — aucun secret exporté, au prix d'un reprovisionnement incomplet.

**Les copies de fichiers sources et les archives binaires restent en clair** :
c'est la condition pour qu'elles soient restaurables. Un dossier d'export entier
se traite donc comme le fichier de secrets. Les emplacements concernés sont
listés dans le `README.md` de chaque export et dans
[docs/SECURITE.md](docs/SECURITE.md), qui décrit aussi les règles de masquage et
comment vérifier qu'un export ne fuit rien.

## Documentation

Le dossier [docs/](docs/README.md) a son propre index, avec des parcours de lecture par
besoin — découvrir, lire un export, configurer, contribuer, auditer.

| Document | Contenu |
|---|---|
| [docs/FONCTIONNEL.md](docs/FONCTIONNEL.md) | **ce que l'outil produit et à quoi ça sert** : le problème traité, les trois usages, le vocabulaire, l'architecture en couches, les dépendances typées. Sans implémentation |
| [docs/index.html](docs/index.html) | **synthèse consultable au navigateur** : flux d'un export en schéma, constats de terrain, jointure des sources, procédures de perte de clé. Page autonome, à ouvrir directement depuis le disque |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | référence de toutes les clés de `config.yaml` |
| [docs/LLM-LOCAL.md](docs/LLM-LOCAL.md) | **rédaction par modèle local, pas à pas** : Ollama, essai à trois fiches, réglages qui comptent, lecture du résultat, pannes courantes |
| [docs/SORTIE.md](docs/SORTIE.md) | description de chaque fichier produit |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | modules, flux d'un export, **invariants**, extension, choix techniques |
| [docs/PROTOCOLES.md](docs/PROTOCOLES.md) | fonctionnement réel des interfaces Jeedom, Zwave-JS-UI, Zigbee2MQTT et SQL |
| [docs/SECURITE.md](docs/SECURITE.md) | masquage, zones en clair, vérifications, constats de sécurité |
| [docs/DEPANNAGE.md](docs/DEPANNAGE.md) | symptômes rencontrés et leurs causes |
| [CHANGELOG.md](CHANGELOG.md) | historique des versions |
| [CONTRIBUTING.md](CONTRIBUTING.md) | comment contribuer : environnement, invariants, conventions, vérifications attendues |
| [SECURITY.md](SECURITY.md) | signaler une vulnérabilité, et ce que ce projet manipule de sensible |
| [docs/jeedomSmartExport-presentation.pdf](docs/jeedomSmartExport-presentation.pdf) | **présentation en cinq pages** à faire circuler : ce que l'outil apporte, sans prérequis technique. Source dans `docs/presentation.html`, régénérable |

## Faire circuler la présentation

`docs/presentation.html` se régénère en PDF sans autre outil qu'un Chrome :

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless \
  --no-pdf-header-footer --print-to-pdf=docs/jeedomSmartExport-presentation.pdf \
  "file://$PWD/docs/presentation.html"
```

Elle est volontairement anonymisée : ni nom de commune, ni prénom, ni adresse réseau.

## État

Toutes les étapes sont implémentées et validées sur une installation réelle :
Jeedom 4.6.1 sur Raspberry Pi 5 (Debian 12), 198 équipements, 2374 commandes,
72 scénarios, 49 nœuds Z-Wave avec 1299 paramètres de configuration,
40 équipements Zigbee, et 536 clés de configuration réparties sur
37 plugins plus le cœur.

La rédaction assistée a été éprouvée de bout en bout avec un modèle **local**
(`qwen2.5:7b` via Ollama, sur un portable 16 Go) : 275 appels, 2 h 53, aucun coût,
**0 échec**, 288 textes sur 290 possibles — deux fiches écartées pour rédaction
dégénérée, qui conservent leur rôle déduit. Le cache est réutilisable d'une exécution à
l'autre : 273 entrées resservies sur 275 au contrôle suivant.

Pistes ouvertes :

- planification (cron sur le poste ou sur la box avec rapatriement) ;
- `output.git_commit` pour versionner la documentation d'un export à l'autre ;
- restauration assistée à partir d'un export.

## Contribuer

Le projet n'a été éprouvé que sur **une** installation : le premier service à lui rendre
est de le confronter à une autre. Rapports de panne, plugin non couvert, matériel
différent — tout est bienvenu, y compris sans écrire une ligne de code.

Contribuer à l'analyse ne demande d'ailleurs **pas** d'installation Jeedom : `analyse`
relit les `raw/` d'un export existant, hors ligne. Voir
[CONTRIBUTING.md](CONTRIBUTING.md) pour l'environnement, les quatre invariants à connaître
avant toute modification structurante, et les vérifications attendues.

Une faille de sécurité se signale en privé, pas par une issue : voir
[SECURITY.md](SECURITY.md).

## Licence

[MIT](LICENSE) — Copyright (c) 2026 François Gallienne.

Faites-en ce que vous voulez, y compris commercialement, en conservant la notice. Aucune
garantie : c'est un outil qui lit votre installation domotique et écrit sur votre disque,
vérifiez vos sauvegardes comme vous le feriez de n'importe quelle autre.

# Protocoles et interfaces

Ce document consigne le fonctionnement réel des interfaces utilisées, tel
qu'établi par observation sur une installation Jeedom 4.6.1 (Raspberry Pi 5,
Debian 12) le 18 août 2026. Plusieurs points contredisent la documentation
publique ou ce qu'on suppose spontanément : ils sont signalés.

## Vue d'ensemble

| Source | Transport | Authentification | Ce qu'on en tire |
|---|---|---|---|
| Jeedom | JSON-RPC sur HTTP | clé API en paramètre | objets, équipements, commandes, scénarios, plugins, utilisateurs |
| Jeedom | SQL via client `mysql` en SSH | identifiants lus dans `common.config.php` | variables, interactions, table `config`, cron, Design, vues |
| Jeedom | SSH/SFTP | clé ou mot de passe | dumps, archives, fichiers des plugins, inventaire matériel |
| Zwave-JS-UI | socket.io | JWT via `POST /api/authenticate` | nœuds enrichis, groupes, statistiques, sauvegarde NVM |
| Zwave-JS-UI | fichiers du store (SSH) | — | cache du driver, réglages, clés, sauvegardes NVM |
| Zigbee2MQTT | MQTT (topics retenus) | anonyme ou identifiants du broker | coordinateur, réseau, équipements, définitions |
| Zigbee2MQTT | fichiers du plugin (SSH) | — | clé réseau, backup coordinateur, base des appairages |

## API Jeedom (JSON-RPC)

Point d'entrée unique : `POST {url}/core/api/jeeApi.php`, corps JSON-RPC 2.0 avec
la clé API passée **dans les paramètres**, pas en en-tête :

```json
{"jsonrpc": "2.0", "id": 1, "method": "eqLogic::all", "params": {"apikey": "…"}}
```

### Méthodes disponibles

Testées une par une ; la liste varie selon la version de Jeedom.

| Méthode | Retour | Remarque |
|---|---|---|
| `version`, `ping`, `datetime` | scalaire | utile pour valider l'accès |
| `jeeObject::full` | 22 objets avec leurs `eqLogics` | `object::full` est l'ancien alias, identique |
| `eqLogic::all` | 198 équipements | contient `configuration`, pas les commandes |
| `eqLogic::fullById` | équipement + `cmds` | inutile si l'on récupère `cmd::all` en une fois |
| `cmd::all` | 2374 commandes | à regrouper par `eqLogic_id` : 1 appel au lieu de 198 |
| `scenario::all` | 72 scénarios | `scenarioElement` n'y contient que des identifiants |
| `scenario::export` | `{humanName, export}` | **l'arbre des éléments est sous `export.elements`**, pas à la racine |
| `plugin::listPlugin` | 17 plugins | pas de version installée : la prendre dans `update::all` |
| `update::all` | 22 lignes | `localVersion`, `remoteVersion`, `source` |
| `user::all` | 2 comptes | contient les empreintes de mots de passe |
| `summary::global` | compteurs domotiques | |
| `config::byKey` | une valeur | pas de méthode pour lire toute la table |

### Méthodes inexistantes

`dataStore::all`, `variable::all`, `interactDef::all`, `config::all`,
`backup::list`, `cache::all`, `scenario::fullById`, `plugin::listDependencies`.

Piège : `interactQuery::all` et `message::all` **répondent `"ok"`** au lieu de
lever une erreur. Une réponse scalaire `"ok"` là où une liste est attendue
signifie donc « méthode non implémentée », pas « aucune donnée ».

### Conséquence

Variables, interactions, table `config`, tâches cron, Design et vues ne sont
accessibles qu'en SQL. Sans SSH, l'export du cœur reste incomplet.

## Base de données Jeedom

Identifiants dans `{install}/core/config/common.config.php`. Le format de ce
fichier a changé selon les versions : plutôt que de l'analyser, on demande à PHP
de l'évaluer, ce qui est insensible au format :

```bash
php -r 'require "/var/www/html/core/config/common.config.php"; echo json_encode($CONFIG["db"]);'
```

Les lignes sont récupérées en JSON, pas en TSV — le code des scénarios et les
configurations contiennent tabulations et retours à la ligne :

```sql
SELECT JSON_OBJECT('id', id, 'name', name, …) FROM `eqLogic`;
```

Deux précautions indispensables :

- `mysql --raw` : sans cette option le client double les échappements du JSON,
  qui devient illisible ;
- exécution via `bash -c` : le code de retour de `mysqldump` derrière un pipe
  vers `gzip` se lit avec `${PIPESTATUS[0]}`, absent de `dash`. Sans cela, un
  échec de dump passe inaperçu et produit une archive tronquée.

### Table `config` : attention aux collisions

536 clés réparties sur 38 entrées (37 plugins plus `core`), et la même clé est réutilisée par des dizaines
de plugins : `active` apparaît 35 fois, `api` 19 fois, `deamonAutoMode` 17 fois.
**Indexer cette table par nom de clé seul perd 90 valeurs sur 536.** Il faut
grouper par `(plugin, key)`.

Jeedom y stocke aussi des secrets en clair, sous des noms que les motifs
génériques ne repèrent pas : `s0key`, `s2key_access`, `s2key_auth`,
`s2key_unauth` et leurs variantes `_long` contiennent les clés de chiffrement
Z-Wave. Les valeurs chiffrées par Jeedom sont préfixées `crypt:`.

## Zwave-JS-UI

Sur une installation Jeedom standard, le service n'est **pas conteneurisé** : il
est embarqué dans le plugin, à
`{install}/plugins/zwavejs/resources/zwave-js-ui/`, et ses données sont dans
`{install}/plugins/zwavejs/data/store/`.

### L'API REST est inutilisable de l'extérieur

Les routes existent (`/api/settings`, `/api/store`, `/api/exportConfig`…) mais un
middleware `express.static` sert le SPA avant elles : **tout GET sur `/api/*`
renvoie `index.html` avec un code 200**. Le piège est qu'aucune erreur n'est
levée — on croit interroger une API et on analyse une page HTML.

Test de détection : comparer l'empreinte de la réponse avec celle de `/`. Si
elles sont identiques, c'est le SPA.

### Authentification

Quand `gateway.authEnabled` est vrai (`settings.json`) :

```
POST /api/authenticate   {"username": "...", "password": "..."}
→ 200 {"success": true, "user": {..., "token": "<JWT>"}}
```

La route est `/api/authenticate` — **pas** `/api/auth/login`, qui n'existe pas et
renvoie une page d'erreur Express révélant au passage le chemin d'installation du
serveur.

Le jeton se trouve dans `user.token`. Un cookie de session est également posé,
mais il ne sert à rien pour les GET, bloqués par le SPA.

### socket.io : le seul canal exploitable

```python
sio.connect(url, auth={"token": jwt})     # JWT dans handshake.auth.token
state = sio.call("INITED", {}, timeout=45)
```

Deux pièges consécutifs :

1. sans le JWT, le handshake réussit (`/socket.io/?EIO=4` renvoie un `sid`) mais
   la connexion au namespace échoue avec un message opaque
   (`One or more namespaces failed to connect: /`) ;
2. les gestionnaires ont la signature `(data, cb = noop)` et répondent **par
   acquittement**, pas en émettant un évènement. Appeler sans argument fait
   passer l'acquittement pour la charge utile : le serveur ne répond jamais et le
   client expire. Il faut donc toujours envoyer un payload, quitte à ce qu'il
   soit vide.

Évènements entrants : `INITED` (état complet), `ZWAVE_API` (appel d'API),
`MQTT_API`, `HASS_API`, `SUBSCRIBE`.

### Ce que l'API apporte face au cache

Le cache du store suffit à documenter le réseau, mais ne contient que des
identifiants numériques. L'API ajoute : `manufacturer` (« Fibargroup »),
`productLabel` (« FGRM222 »), `productDescription` (« Roller Shutter »),
`status` (`Alive`/`Asleep`), `security` en clair, `groups` avec leur intitulé
(« Momentary click », lifeline), `statistics` (RTT, RSSI, répéteurs de la route),
`neighbors`, `dbLink` vers la base de compatibilité, `deviceConfig`, et des
valeurs de configuration enrichies d'un libellé et d'une description.

### Sauvegarde NVM

`backupNVMRaw` figure dans la liste blanche `allowedApis` du client Z-Wave :

```python
sio.call("ZWAVE_API", {"api": "backupNVMRaw", "args": []}, timeout=300)
```

Le fichier est déposé par le serveur dans `store/backups/nvm/NVM_<horodatage>.bin`.
L'opération lit la mémoire du contrôleur : la radio est indisponible quelques
secondes. La taille dépend de la génération du contrôleur — 49 152 octets pour
une 700/800 series, 262 144 pour une 500 series — et **une image ne se restaure
que sur une clé de même génération**.

### Formats d'image NVM, et comment les vérifier

La taille d'une image ne dit pas ce qu'elle contient — elle dit seulement de quelle
génération de contrôleur elle provient :

| Format | Taille | Reconnaissable à | Remplissage observé |
|---|---|---|---|
| NVM3 (700/800 series) | 49 152 octets (0xC000) | octets 2-3 = `9a b2`, signature de page NVM3 en petit-boutien | 45 à 52 % de `0xFF` |
| Brut (500 series) | 262 144 octets (256 Ko) | dump de flash sans signature de page | ~95 % de `0xFF` |

Sur l'installation de référence, **le fichier le plus gros contient le moins
d'information** : 262 Ko dont 94,6 % de flash vierge, contre 49 Ko denses. Raisonner
sur la taille conduit donc à des conclusions fausses.

La vérification se fait avec `@zwave-js/nvmedit`, livré avec le plugin
(`plugins/zwavejs/resources/zwave-js-ui/node_modules/@zwave-js/nvmedit/build/cjs/cli.js`) :

```bash
node .../nvmedit/build/cjs/cli.js nvm2json --in image.bin --out /tmp/image.json
```

- **Aucun accès au contrôleur.** Le code de `cli.js` 15.24.0 ne contient aucune
  référence à `serialport`, `/dev/tty`, au pilote Z-Wave ni à l'ouverture d'un
  périphérique ; le gestionnaire de `nvm2json` commence par `fs.readFile`. La radio
  n'est jamais interrompue. Seule `nvm2json` doit être employée — `json2nvm`,
  `convert` et les restaurations, elles, écrivent.
- Le JSON expose `format` (`5` pour NVM3, `500` pour le dump brut), le home ID et la
  table des nœuds. Attention au nom du champ : `controller.homeId` en NVM3,
  **`controller.ownHomeId`** au format 500.
- Il ne contient **aucune clé de chiffrement** — vérifié : zéro champ `*Key*` — mais
  il porte le maillage : voisins, dernière route utilisée (`lwr`), route de secours
  (`nlwr`), type de chaque nœud.
- `nvmedit` sait convertir un dump 500 series vers 700 series (`500to700`), ce qui
  explique qu'un réseau conserve son home ID à travers un changement de clé.

### Format du cache

`store/<homeid sans 0x>.jsonl` et ses variantes `.values.jsonl` / `.metadata.jsonl`
sont des journaux clé/valeur à rejouer dans l'ordre : `{"k": clé, "v": valeur}`,
la dernière écriture gagne, **une entrée sans champ `v` est une suppression**.

- fichier principal : clés `node.<id>.<attribut>` et
  `node.<id>.endpoint.<n>.commandClass.<cc>` ;
- `.values.jsonl` : la clé est un identifiant de valeur encodé en JSON
  (`{"nodeId":20,"commandClass":112,"endpoint":0,"property":22}`) ;
- `.metadata.jsonl` : mêmes clés, valeurs = libellé, bornes, défaut, états.

Classes de commande utiles : 112 configuration, 133 association, 142 association
multi-canal, 134 version, 114 identification constructeur, 89 intitulés de
groupes.

`nodes.json` associe les noms donnés aux nœuds, indexés par homeId.
`settings.json` porte le port série, les clés S0/S2 et la configuration de la
passerelle MQTT.

## Zigbee2MQTT

Également embarqué dans un plugin : données dans `{install}/plugins/z2m/data/`
(noter que le répertoire du plugin est `z2m`, pas `zigbee2mqtt`).

### Le frontend n'expose pas d'API HTTP

Tous les chemins `/api/*` renvoient 404 ; le frontend dialogue en WebSocket. La
collecte passe donc par MQTT.

### MQTT : tout est en topics retenus

Souscrire à `<base_topic>/#` suffit : les messages retenus arrivent
immédiatement, sans rien déclencher.

| Topic | Contenu |
|---|---|
| `bridge/info` | version, coordinateur, réseau (canal, PAN ID), configuration complète dont les options par équipement |
| `bridge/devices` | tous les équipements : identité, endpoints, clusters, bindings, reportings, `definition.exposes` et `definition.options` |
| `bridge/groups` | groupes Zigbee |
| `bridge/health` | mémoire, uptime, compteurs MQTT |
| `bridge/state` | état du démon |
| `bridge/definitions` | catalogue de tous les équipements supportés (~350 ko, non spécifique à l'installation) |
| `<équipement>` | dernier état retenu |

Distinction importante dans les fiches produites :

- **options configurées** : `bridge/info` → `config.devices[<ieee>]`, ce qui est
  réellement en place (`occupancy_timeout: 30`) ;
- **options réglables** : `bridge/devices` → `definition.options`, ce que le
  convertisseur accepte pour ce modèle (`temperature_calibration`,
  `debounce_ignore`…). Une option n'apparaît que si le convertisseur du modèle la
  propose.

### La clé réseau n'est pas publiée en MQTT

Elle est dans `configuration.yaml`, accessible seulement par SSH. Idem pour
`coordinator_backup.json`.

### Sauvegarde du coordinateur

`coordinator_backup.json` (format `zigpy/open-coordinator-backup`) contient la
clé réseau, le PAN ID, l'extended PAN ID, le canal, l'IEEE du coordinateur et le
compteur de trames. Il est réécrit à chaque démarrage de l'adaptateur : sa date
reflète le dernier redémarrage du démon.

Sur adaptateur **deconz (ConBee)**, la table `devices` du backup est vide : seule
l'identité réseau est sauvegardée, pas les clés de liaison par équipement. La
restauration fonctionne quand même — les équipements rejoignent puisque PAN ID,
canal et clé réseau sont identiques, et Zigbee2MQTT retrouve leurs définitions
dans `database.db` — sauf pour un équipement appairé avec un install code.

### Convertisseurs externes

`configuration.yaml` peut référencer des fichiers JavaScript hors du dossier de
données, par exemple
`{install}/plugins/z2m/core/config/converters/<Marque>/<fichier>.js`. Sans eux
l'installation n'est pas reproductible : ils sont suivis et copiés.

## API Claude (rédaction assistée)

Seule interface **sortante**, et seulement si `analyse --enrichir` est demandé — et
seulement avec un fournisseur distant : `llm.provider: ollama` remplace cet appel par
un `POST http://localhost:11434/api/chat`, décrit plus bas.

- SDK officiel `anthropic`, modèle `claude-opus-5`, `thinking: {"type": "adaptive"}`,
  `output_config: {"effort": …}` ;
- **streaming obligatoire en pratique** : les rédactions longues dépasseraient le
  délai HTTP par défaut. La réponse complète est récupérée par
  `stream.get_final_message()` ;
- **sorties structurées** plutôt que du texte libre à découper :
  `output_config.format = {"type": "json_schema", "schema": …}` garantit un objet
  JSON valide dans le premier bloc de contenu ;
- **mise en cache du préfixe** : la consigne, l'inventaire et la compréhension
  d'ensemble forment le `system`, marqué `cache_control: {"type": "ephemeral"}`. Ce
  préfixe est identique pour les 275 appels, ce qui fait payer 8 537 jetons une fois
  et 2,34 millions à un dixième du prix. Le minimum cacheable est d'environ 1 000
  jetons, et **toute donnée volatile dans le préfixe annule le gain** ;
- `usage.cache_read_input_tokens` est le seul moyen fiable de vérifier que le cache
  fonctionne : s'il reste nul d'un appel à l'autre, quelque chose varie dans le
  préfixe ;
- un refus éventuel arrive en HTTP 200 avec `stop_reason: "refusal"` : il faut le
  tester avant de lire le contenu, sans quoi on documente une chaîne vide.

## API Ollama (rédaction locale)

Alternative à la précédente, sur la machine même. Rien ne sort du réseau.

- `POST /api/chat` avec `"stream": false` — inutile de streamer, le client attend de
  toute façon une réponse complète et la génération est le facteur limitant ;
- **sorties structurées** par le champ `format`, qui accepte directement le même
  schéma JSON que `output_config.format` de l'API Anthropic. C'est ce qui permet aux
  deux fournisseurs de partager schémas, cache disque et code de rendu ;
- `thinking` et `effort` n'existent pas ici : `capacites()` les désactive dès que le
  modèle n'est pas un Claude, sans quoi l'API distante renverrait une 400 et Ollama
  ignorerait le paramètre en silence ;
- **`options.num_ctx` est décisif**. Ollama ne refuse pas un prompt trop long : il en
  tronque le début et répond quand même. La réponse est plausible et fausse. Le client
  compare donc `prompt_eval_count + eval_count` à `num_ctx` et signale la saturation ;
- **`keep_alive` conditionne la vitesse.** Ollama réutilise le contexte déjà ingéré
  tant que le préfixe est identique et que le modèle reste chargé — l'équivalent
  fonctionnel de `cache_control`, obtenu sans rien déclarer. Mesuré : 114 s d'ingestion
  pour 11 000 jetons au premier appel, 3 à 5 s ensuite. Un déchargement entre deux
  appels fait repayer les 114 s à chaque fiche, d'où un défaut à `30m` ;
- `prompt_eval_count` et `eval_count` remplacent `usage` pour la comptabilité, et
  `prompt_eval_duration` / `eval_duration` donnent les débits réels ;
- `GET /api/tags` avant toute chose, pour distinguer un service arrêté d'un modèle non
  téléchargé — deux erreurs qui n'appellent pas la même correction.

## Fichiers bruts ajoutés à l'export pour l'analyse hors ligne

L'analyse croisée relit l'export sans toucher au serveur ; deux jeux de données ne
transitaient que par du Markdown et ont donc été ajoutés en JSON :

| Fichier | Contenu | Pourquoi |
|---|---|---|
| `01-lieux/raw/objets.json` | identité et arborescence des pièces | résoudre le nom d'une pièce depuis un `object_id` |
| `00-systeme/raw/taches.json` | table `cron` et écouteurs | relier tâches et écouteurs au graphe |

`objets.json` ne reprend que l'identité et le chemin : `jeeObject::full` embarque
tous les équipements imbriqués, soit 2 Mo inutiles à cet usage.

## Correspondance entre les trois sources

| Jeedom | Clé de jointure | Cible |
|---|---|---|
| `eqLogic.eqType_name == "z2m"` | `logicalId` = IEEE au format `00:15:8d:…` → `0x00158d…` | équipement Zigbee2MQTT |
| `eqLogic.eqType_name == "zwavejs"` | `logicalId` = node ID | nœud Z-Wave |

Le `logicalId` Jeedom est donc l'identifiant réseau : il reste valide après
restauration d'une NVM ou d'un backup coordinateur, ce qui explique qu'une
restauration radio suffise à retrouver le fonctionnel côté Jeedom.

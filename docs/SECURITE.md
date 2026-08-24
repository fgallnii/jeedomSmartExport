# Confidentialité et sécurité

Un export contient de quoi reprendre le contrôle de l'installation domotique :
clés de chiffrement radio, mots de passe des plugins, certificats. Ce document
dit précisément ce qui est masqué, ce qui ne l'est pas, et pourquoi.

## Ce que le masquage couvre

Le `Redactor` traite les documents **produits** par l'export — les `.md` de
documentation et les `.json` de synthèse. Il repère un secret sur trois critères :

- le **nom de la clé** : `password`, `passwd`, `secret`, `token`, `apikey`,
  `network_key`, `securityKeys`, `securityKeysLongRange`, `s0key`, `s2key*`,
  `cookie*`, `session_id`, `jsessionid`, `psk`, `passphrase`, `private_key`,
  `credential`, `jwt`, `bearer`, et `api` exactement ;
- la **valeur** : toute chaîne préfixée `crypt:`, forme employée par Jeedom pour
  ses valeurs chiffrées, quel que soit le nom de la clé ;
- un **conteneur** dont le nom est sensible est masqué en entier, pour que les
  clés imbriquées ne fuient pas.

Les valeurs réelles sont regroupées dans `secrets/<horodatage>-secrets.yaml`, créé
en `0600`, hors du dossier d'export.

## Ce que le masquage ne couvre pas

Les copies de fichiers sources et les archives binaires sont conservées **en
clair** : c'est la condition pour qu'elles soient restaurables. Chaque export
liste ces emplacements dans son `README.md`.

| Emplacement | Contient |
|---|---|
| `06-zwave/raw/store/` | `settings.json` (masqué), cache du driver |
| `06-zwave/raw/nvm/*.bin` | mémoire du contrôleur, **clés de chiffrement incluses** |
| `06-zwave/raw/nvm/*.json` | conversion lisible des images : configuration du contrôleur et maillage. Vérifié sans clé de chiffrement, mais révèle la topologie radio |
| `07-zigbee/raw/store/` | `configuration.yaml` avec la clé réseau en clair, `coordinator_backup.json`, base des appairages |
| `08-base-de-donnees/` | dump SQL complet, dont les clés Z-Wave que Jeedom stocke en clair |
| `09-filesystem/` | sauvegarde native et archive ciblée : certificats, `mosquitto.key`, données des plugins |

Conséquence pratique : **un dossier d'export entier se traite comme le fichier de
secrets**. Pas de dépôt Git public, pas de transfert vers un service tiers, pas de
partage tel quel avec une IA hébergée si le contenu radio est sensible.

Pour produire un export réellement partageable, utiliser `secrets.mode: masked` :
aucun secret n'est écrit, au prix d'un reprovisionnement incomplet (réappairage
S2 nécessaire).

## Ce qui sort du réseau avec `--enrichir`

`analyse --enrichir` transmet des données de l'installation au modèle de rédaction.
C'est le seul moment où quelque chose peut quitter le réseau local, et il est
explicite : sans ce drapeau, aucun appel n'est fait.

Avec `llm.provider: ollama`, **rien ne sort** : le modèle tourne sur la machine et le
seul trafic est un appel HTTP à `localhost`. Tout ce qui suit ne concerne alors que le
choix de faire tourner ce modèle en local ou non, pas la confidentialité du transit.
La section reste néanmoins à lire : l'expurgation s'applique dans les deux cas, et
c'est aussi elle qui limite ce qu'un modèle local écrira dans les fiches.

### Ce qui est transmis

| Contenu | Détail |
|---|---|
| Inventaire | noms des pièces et leur arborescence, noms d'équipements, marques et modèles, noms de scénarios et de variables |
| Structure | qui dépend de qui, qui écrit et qui lit chaque variable, points d'attention relevés |
| Code des scénarios | reproduit tel quel, pour que le modèle en décrive la finalité |
| Valeurs de variables | tronquées à 160 caractères |

Le nom d'une pièce peut contenir un nom de commune, et un nom d'équipement un
prénom : c'est le cas sur l'installation de référence.

### Ce qui est expurgé avant l'envoi

Le code des scénarios et les valeurs de variables contiennent parfois des
identifiants en dur. Les dossiers de faits sont donc filtrés avant transmission :

| Motif | Traitement |
|---|---|
| Valeurs chiffrées `crypt:` de Jeedom | remplacées |
| Chaînes hexadécimales de 24 caractères ou plus | remplacées — clés, empreintes, jetons |
| Blocs base64 de 24 caractères ou plus | remplacées — identifiants d'API |
| Numéros de téléphone français | remplacés |
| `privacy.extra_redactions`, `privacy.redact_names` | appliqués, comme au reste de l'export |

Vérifié sur l'installation de référence : un jeton d'API en base64 dans un scénario,
une empreinte hexadécimale dans une valeur de variable et un numéro de téléphone
étaient bien retirés, tandis que les identifiants légitimes du même gabarit
(`VIRTUAL_GARAGE_CAMERA_MANUAL_LOCK`) étaient préservés. Aucune clé Z-Wave, aucun
mot de passe de plugin et aucun cookie de session ne figure dans les dossiers de
faits : ils proviennent de champs que ces dossiers ne reprennent pas.

### Ce qui reste à votre appréciation

Les URLs de services tiers présentes dans le code des scénarios sont transmises
(application mobile de pilotage, API d'horaires de transports en commun, service
météo — selon ce qu'appellent vos scénarios) : elles font partie du fonctionnement
à documenter. Notez qu'une telle URL peut être révélatrice en soi : une API de
transports locale ou un service régional indique une zone géographique. Si cela ne convient pas, ajoutez-les à
`privacy.extra_redactions`, ou renoncez à l'enrichissement — l'analyse déterministe
n'émet aucune requête.

Les textes rédigés sont mis en cache sous `.cache/llm`, exclu de Git.

## Fichiers à ne jamais committer

`.gitignore` couvre déjà `config.yaml`, `secrets/`, `export/`, `probe/`, `*.pem`,
`*.key`, les dumps et les archives. Si `output.git_commit` est un jour utilisé
pour versionner la documentation, remplacer l'exclusion globale de `export/` par
des exclusions ciblées (`*.tar.gz`, `*.sql.gz`, `raw/`, `nvm/`) — et vérifier le
résultat avant le premier commit.

## Vérifier qu'un export ne fuit rien

Contrôle utile après modification du masquage :

```bash
R=export/latest
grep -rlE "\b[0-9A-F]{32}\b" $R --include=*.md --include=*.json   # clés hexadécimales
grep -rl "crypt:" $R --include=*.md --include=*.json              # valeurs chiffrées Jeedom
grep -rlE "JSESSIONID=\w+" $R --include=*.md --include=*.json     # cookies de session
```

Seuls les chemins listés dans « Ce que le masquage ne couvre pas » doivent
apparaître. Attention aux faux positifs : `"password": "****"` correspond à
certains motifs génériques alors que la valeur est bien masquée.

## Rapport de découverte

`probe/probe-report.json` est conçu pour ne contenir aucun secret : les mots de
passe y sont réduits à un booléen `password_found`. Il reste néanmoins une
cartographie détaillée de l'installation (chemins, versions, adresses) et
`probe/` est ignoré par Git.

## Constats de sécurité sur l'installation de référence

Relevés lors de la mise au point, non corrigés par l'outil — ils sont hors de son
périmètre mais documentés parce qu'ils concernent la sécurité du réseau
domotique :

| Constat | Portée | Piste |
|---|---|---|
| La clé S0 est la clé par défaut `0102030405060708090A0B0C0D0E0F10`, publiquement connue | tout nœud en `S0_Legacy` a son trafic déchiffrable à portée radio | migrer les nœuds concernés en S2, ou changer la clé S0 (impose un réappairage) |
| Le broker MQTT accepte les connexions anonymes depuis le LAN | quiconque sur le réseau peut lire l'état Zigbee et publier des commandes | activer l'authentification mosquitto et renseigner `mqtt.username`/`password` |
| MySQL écoute sur le port 3306 côté réseau | surface d'attaque inutile, l'outil n'en a pas besoin | restreindre à `bind-address = 127.0.0.1` |
| Zwave-JS-UI révèle ses chemins serveur dans ses pages d'erreur | divulgation d'information mineure | rien à faire côté Jeedom |
| Jeedom stocke les clés Z-Wave en clair dans sa table `config` | un accès en lecture à la base donne les clés du réseau radio | inhérent à Jeedom ; protéger l'accès à la base et aux sauvegardes |

# Architecture

Ce document décrit **comment l'outil est fait**. Pour ce qu'il produit et à quoi cela
sert, voir [FONCTIONNEL.md](FONCTIONNEL.md).

## Principe

Un export est une suite d'**étapes** indépendantes qui écrivent dans une
arborescence commune et se transmettent des données par un dictionnaire partagé.
Chaque étape peut échouer sans interrompre les autres : son erreur est consignée
dans `MANIFEST.json` et le reste de l'export est produit. C'est la propriété la
plus importante du système — une sauvegarde partielle vaut mieux qu'une
sauvegarde interrompue.

```
jeedom_smart_export.py                CLI, déclaration des étapes et de leurs dépendances
│
├── exporter/config.py          config.yaml + valeurs par défaut, accès pointé
├── exporter/run.py             ExportRun : arborescence, journal, manifeste,
│                               connexions partagées (SSH, SQL), secrets, rétention
├── exporter/redact.py          Redactor : masquage et collecte des secrets
├── exporter/markdown.py        tableaux, listes clé/valeur, en-têtes YAML, slugs
│
├── accès aux sources
│   ├── ssh.py                  SSH/SFTP (paramiko), sudo, flux tar/mysqldump
│   ├── local.py                même surface, exécutée sur place (mode local)
│   ├── sql.py                  client mysql distant, lignes en JSON, dumps
│   ├── jeedom_api.py           JSON-RPC
│   ├── zwave_api.py            Zwave-JS-UI authentifié (REST + socket.io)
│   ├── nvm.py                  validation des images NVM (lecture seule)
│   ├── mqtt_client.py          collecte des topics retenus
│   └── plugin_apis.py          sondes HTTP (diagnostic uniquement)
│
├── étapes
│   ├── systeme.py              00-systeme/materiel.md, PHP personnalisé
│   ├── zigbee.py               07-zigbee/
│   ├── zwave.py                06-zwave/
│   ├── jeedom.py               00- à 05-
│   ├── database.py             08-base-de-donnees/
│   ├── filesystem.py           09-filesystem/
│   └── reprovisioning.py       10-reprovisioning/
│
├── analyse croisée (commande séparée, hors ligne)
│   ├── graphe.py               chargement d'un export, résolution des références,
│   │                           construction du graphe typé, détection d'anomalies
│   ├── role.py                 déduction du rôle et de l'étage d'abstraction
│   ├── llm.py                  client LLM : Anthropic, Bedrock, Ollama ; cache, coûts
│   ├── enrichissement.py       dossiers de faits, passe globale, passe par élément
│   └── analyse.py              injection dans les fiches, pages transverses
│
└── probe.py                    découverte de topologie, hors export
```

## Invariants

Quatre règles dont la violation **ne provoque aucune erreur visible**. C'est ce qui les
rend dangereuses : le programme continue, produit un résultat plausible, et le défaut ne
se découvre que par une mesure délibérée. Les trois premières ont chacune été enfreintes
au moins une fois dans l'histoire de ce dépôt.

**1. Tout ce qui entre dans un prompt a un ordre déterministe.** Python randomise le
hachage des chaînes à chaque démarrage : parcourir un `set` produit un texte différent
d'un processus à l'autre. Les dossiers de faits servant de clé de cache, une seule
itération non triée suffit à ce que le cache ne resserve **jamais** rien. Le symptôme est
muet : tout fonctionne, c'est simplement toujours recalculé. Le défaut a survécu à deux
passes complètes de trois heures avant d'être vu, dans `graphe.dependances()`. Trier à
l'émission, et vérifier :

```bash
for i in 1 2 3; do .venv/bin/python -c "
from pathlib import Path; import hashlib
from exporter import graphe as g, role as r, enrichissement as e
m=g.construire(g.charger(Path('export/latest'))); p=r.profondeur_abstraction(m)
roles={q:r.phrase(m,q,p) for q in m.equipements}
print(hashlib.sha256((e.digest(m,roles,p)+''.join(
    e.paquet_equipement(m,q,roles) for q in sorted(m.equipements,key=int))).encode()).hexdigest()[:16])
"; done   # les trois lignes doivent être identiques
```

**2. Le préfixe envoyé au modèle reste strictement stable.** Consigne, inventaire et
compréhension d'ensemble forment le `system` des 275 appels. Aucune donnée volatile ne
doit s'y glisser — ni horodatage, ni valeur de capteur. Sur l'API Anthropic, la violation
multiplie le coût par dix ; avec Ollama, elle fait repasser l'ingestion de 3 s à 114 s par
appel. Contrôle : `jetons_cache_lus` doit croître d'un appel à l'autre.

**3. Toute écriture dans un export passe par `run.write_text`, `write_json`,
`write_bytes` ou `record_dir`.** Un `open()` direct produit un fichier correct — mais
non masqué et absent du manifeste. Le secret fuit sans que rien ne le signale.

**4. Une étape signale son échec en levant une exception.** Elle sera captée et
journalisée, et les autres étapes continueront. Une étape qui avale son erreur et
retourne normalement fait passer un export incomplet pour un export réussi.

## Flux d'un export

```
Config.load(config.yaml)
        │
        ▼
   ExportRun  ──────────── crée export/<horodatage>/ , ouvre le journal
        │                  expose .ssh et .sql à la demande (connexion unique)
        │
        ├─► systeme          ssh                    → run.data["systeme"]
        ├─► zigbee           mqtt + ssh              → run.data["zigbee"]
        ├─► zwave            ssh + socket.io         → run.data["zwave"]
        ├─► jeedom           api + sql               → run.data["jeedom"]
        ├─► base             sql                     (dumps)
        ├─► filesystem       ssh                    (archives)
        └─► reprovisioning   run.data uniquement     (croisements)
        │
        ▼
   finalize()  ─────────── README.md, MANIFEST.json, logs/, fichier de secrets,
                           lien « latest », rétention
```

### Pourquoi cet ordre

`zigbee` et `zwave` s'exécutent **avant** `jeedom` pour que les fiches
d'équipement puissent intégrer la configuration réelle des modules :
paramètres Z-Wave, options Zigbee, noms produits. `reprovisioning` passe en
dernier car il ne fait que croiser ce que les autres ont déposé dans `run.data`.

`--only` respecte ces contraintes : demander `reprovisioning` seul ajoute
automatiquement les étapes dont il dépend (déclarées dans `DEPENDANCES`).

## Objets centraux

### `ExportRun`

Tout passe par lui, ce qui garantit l'homogénéité :

| Méthode | Rôle |
|---|---|
| `write_text(rel, texte)` | écrit un `.md` après application des règles de confidentialité |
| `write_json(rel, données)` | écrit un `.json` après masquage des secrets |
| `write_bytes(rel, données)` | écrit un binaire tel quel |
| `record_dir(rel)` | inscrit au manifeste des fichiers déposés hors `write_*` (SFTP, tar) |
| `stage(clé, libellé)` | contexte : journalise, capture l'exception, horodate |
| `ssh` / `sql` | connexions paresseuses et partagées ; `None` si indisponible |
| `data` | dictionnaire d'échange entre étapes |
| `finalize()` | index, manifeste, secrets, lien `latest`, purge de rétention |

Une étape est une fonction `f(run) -> dict`. Le dictionnaire retourné devient le
détail de l'étape dans `MANIFEST.json` et dans le tableau de synthèse du README.

### `Redactor`

Point de passage unique de la confidentialité. Il classe une donnée comme secrète
sur trois critères :

1. **le nom de la clé** correspond à un motif (`password`, `token`, `securityKeys`,
   `s0key`, `s2key*`, `cookie*`, `network_key`, `api` exactement…) ;
2. **la valeur** est une chaîne préfixée `crypt:` — c'est ainsi que Jeedom stocke
   ses valeurs chiffrées, quel que soit le nom de la clé ;
3. un conteneur dont le nom est sensible est masqué **en entier**, pour que les
   clés imbriquées (`securityKeys.S0_Legacy`) ne fuient pas.

Les valeurs réelles sont accumulées puis écrites dans un fichier horodaté, en
`0600`, hors du dossier d'export.

Limite assumée : le masquage ne s'applique qu'aux documents **produits**. Les
copies de fichiers sources et les archives binaires restent en clair — sans quoi
elles ne seraient pas restaurables. Ces emplacements sont listés dans le README
de chaque export.

### `Ssh`

Portable Windows/Linux/macOS via paramiko, sans dépendre d'un client `ssh`
installé. Deux points de conception :

- `stream_to_file` exécute une commande distante et écrit `stdout` directement
  dans un fichier local : `mysqldump | gzip` et `tar czf -` ne laissent donc
  aucun fichier temporaire sur le serveur, ce qui compte sur une carte SD ;
- `download` gère l'élévation : si le fichier n'est pas lisible par le compte
  SSH, il est recopié dans `/tmp` avec `sudo`, transféré, puis effacé.

`sudo: auto` détecte si l'élévation est nécessaire (`id -un` ≠ root) et si elle
est possible sans mot de passe.

### Vérifier plutôt que supposer

`nvm.py` illustre une règle que le projet s'applique partout : ne pas décrire une
donnée d'après un indice indirect. Une sauvegarde NVM était jusqu'ici qualifiée par sa
taille, ce qui menait à des conclusions fausses — la plus grosse image de
l'installation de référence est la plus vide. Elle est désormais convertie en JSON par
la bibliothèque de zwave-js, qui en donne le format, le réseau et le nombre de nœuds
réellement contenus.

L'invariant de sûreté est explicite : seule `nvm2json` est appelée. Elle lit un fichier
et en écrit un autre, sans référencer le port série, le pilote Z-Wave ni l'ouverture
d'un périphérique. `json2nvm`, `convert` et les restaurations écrivent : elles n'ont
pas leur place dans un outil de sauvegarde.

Un repli en Python pur — signature de page NVM3 et taux de remplissage — couvre les
installations sans Node, et annonce alors franchement « non vérifiée ».

### Deux transports, une seule surface

`local.py` expose exactement les mêmes méthodes que `ssh.py` — `run`, `which`,
`exists`, `read_text`, `download`, `stream_to_file`, `list_dir` — mais les exécute
sur place : shell local au lieu d'un canal SSH, copie au lieu de transfert. Les
étapes d'export ignorent lequel des deux elles utilisent.

Le choix se fait dans `ssh.mode` (`auto` par défaut) : un `host` vide ou de boucle
signifie « je tourne sur la machine ». Cela évite d'exiger un SSH vers soi-même, qui
supposerait une paire de clés dédiée sur l'hôte — condition rarement remplie et sans
intérêt.

### `SqlClient`

Ne se connecte pas à MySQL en TCP : il exécute le client `mysql` **sur le
serveur** via SSH. Aucun port de base de données n'a besoin d'être joignable, et
les identifiants ne circulent pas sur le réseau. Ils sont écrits dans un fichier
temporaire `0600` sur le serveur, jamais passés en ligne de commande où ils
apparaîtraient dans la table des processus.

## Étapes : ce que chacune produit

| Clé | Sources | Sortie | Sans cette source |
|---|---|---|---|
| `systeme` | SSH | `00-systeme/materiel.md`, `php-personnalise/` | rien |
| `zigbee` | MQTT, SSH | `07-zigbee/` | sans SSH : pas de clé réseau ni de backup coordinateur |
| `zwave` | SSH, socket.io | `06-zwave/` | sans identifiants : noms produits, état et NVM déclenchable perdus, le reste vient du cache |
| `jeedom` | API, SQL | `00-` à `05-` | sans SQL : variables, interactions, configuration des plugins, cron, Design perdus |
| `base` | SQL | `08-base-de-donnees/` | rien |
| `filesystem` | SSH | `09-filesystem/` | rien |
| `reprovisioning` | `run.data` | `10-reprovisioning/` | dépend de `jeedom` |

## L'analyse croisée

`analyse` ne partage rien avec le pipeline d'export : elle relit un export
terminé et écrit à côté. Ce choix a trois conséquences voulues :

- aucun accès au serveur, donc rejouable autant de fois que nécessaire, y compris
  hors de portée de l'installation, et strictement reproductible pour un export donné ;
- l'export statique n'est jamais modifié : l'analyse reste optionnelle ;
- elle peut être relancée après enrichissement du fichier d'intentions sans
  refaire de collecte.

### Le graphe

Un nœud est identifié par `<genre>:<id>` — `eq:129`, `cmd:4643`, `sc:122`,
`var:SMS`, plus `ecouteur:`, `tache:`, `plan:`, `vue:`. Une arête porte une
relation typée : `calcul`, `reflet`, `lit`, `agit`, `declencheur`, `ecrit`,
`lance`, `surveille`, `affiche`, `configuration`.

Le sens d'une relation n'est pas dans la référence mais dans le **type de la
commande citée** : une commande `info` est lue, une commande `action` est
actionnée. C'est ce qui permet de distinguer lecture et écriture sans interpréter
la sémantique du code PHP.

Les références sont résolues dans les deux sens — `#1234#` ↔
`#[Pièce][Équipement][Commande]#` — ce qui permet d'afficher partout
l'identifiant et le nom convivial, et de traduire les expressions de calcul.

### Injection plutôt que duplication

L'analyse n'écrit pas de fiches parallèles : elle insère un bloc délimité par
`<!-- analyse:debut -->` / `<!-- analyse:fin -->` juste après le titre des fiches
existantes, et remplace ce bloc à chaque exécution. Conséquences : une seule fiche
à lire par élément, l'opération est idempotente, et une fiche non encore enrichie
reste valide.

### La rédaction assistée

`llm.py` et `enrichissement.py` ne servent que si `--enrichir` est demandé. Trois
décisions structurent ce chemin :

**Deux passes.** Un premier appel reçoit l'inventaire complet — pièces,
équipements avec leur étage, scénarios, variables avec leurs producteurs et
consommateurs, anomalies — et produit une compréhension d'ensemble. Celle-ci est
écrite dans l'export et devient le contexte des appels suivants. Un modèle qui a
d'abord vu l'ensemble écrit sur un équipement isolé autre chose qu'un modèle qui ne
voit que cet équipement.

**Un préfixe strictement stable.** Consigne + inventaire + compréhension forment le
`system` de tous les appels, marqué `cache_control`. Aucune donnée volatile n'y
figure — ni horodatage, ni valeur de capteur — sans quoi le cache ne prendrait
jamais. C'est ce qui ramène le coût de 270 rédactions à quelques dollars.

**Un cache disque en amont de l'API.** Chaque réponse est indexée par une empreinte
des faits envoyés, du modèle et de la version du prompt. Relancer sur un export
inchangé ne rappelle pas l'API et ne fait pas varier les textes ; changer un prompt
invalide naturellement les entrées concernées.

**Trois fournisseurs derrière une seule interface.** `Redacteur.rediger()` expose la
même signature quel que soit le fournisseur ; seul le transport change. Anthropic et
Bedrock passent par le SDK `anthropic`, Ollama par un `POST /api/chat` direct avec le
schéma JSON dans `format`. Deux différences de fond avec un modèle local : `thinking`
et `effort` n'existent pas — `capacites()` les désactive dès que le modèle n'est pas
un Claude — et le coût par jeton est nul, remplacé dans le résumé par la durée
mesurée. La stabilité du préfixe sert alors le cache de contexte d'Ollama plutôt que
le `cache_control` de l'API : même mécanisme de gain, même exigence de stabilité,
114 s d'ingestion ramenées à 3 s.

**Un dédoublonnage après coup.** Les champs d'une fiche sont lus à la suite mais
rédigés séparément : le modèle replace volontiers la même phrase dans trois d'entre
eux, d'autant plus s'il est petit. La consigne le lui interdit sans toujours y
parvenir, alors `dedoublonner()` retire d'un champ toute phrase déjà dite par un champ
précédent — comparaison par similarité sur une forme normalisée. Le seuil dépend de la
longueur : approché (0,85) au-delà de quarante caractères, strictement exact en
dessous, parce que sur une phrase courte un seul mot de différence porte le sens
— « utilisé par CRON Réveils » et « utilisé par CRON Veilles » se ressemblent à plus de
90 %. C'est déterministe et ça n'invente rien. Un champ entièrement redondant disparaît, le
gabarit sachant ne pas afficher une valeur absente ; une fiche dont il ne resterait
rien retombe sur le rôle déduit.

**Un contrôle de plausibilité avant publication.** Un petit modèle décroche parfois :
au lieu de rédiger, il recopie une valeur du paquet de faits dans chaque champ du
schéma. La réponse est conforme, et vide de sens. `plausible()` exige du champ pivot au
moins huit mots et une ponctuation finale ; à défaut, la fiche est écartée, journalisée
nommément, et garde son rôle déduit — toujours exact, lui. Une documentation absente se
voit ; une documentation vide de sens se lit comme si elle disait quelque chose. Le cas
s'est produit sur le paquet le plus volumineux du parc, un équipement à 119 commandes.

`retenir()` compose les deux étapes dans le bon ordre — nettoyer, puis juger. L'inverse
rejetterait à tort une fiche récupérable, celle dont le résumé s'achève sur « Voici les
détails clés : » : la phrase d'annonce se coupe et le reste tient. Cette fonction est le
juge unique, passé au client sous forme de prédicat `valider` : **une rédaction jugée
inutilisable n'entre pas dans le cache**, et une entrée déjà présente qui ne passe plus
le contrôle est supprimée puis retentée. Sans quoi un échec serait gravé sur disque —
relancer la passe le resservirait à l'identique, et il faudrait aller effacer le fichier
à la main. Vérifié : l'entrée dégénérée d'un équipement a bien été évincée et sa seconde
rédaction est publiable.

**Deux garde-fous mécaniques sur la sortie.** `_couper_annonce()` retire une phrase
qui annonce une liste que le champ ne peut pas contenir — « Voici les détails clés : »
suivi de rien —, `_corriger_elision()` répare « le équipement ». Les deux sont bornés
et déterministes : ils suppriment ou corrigent, ils ne reformulent pas.

**Une détection des réponses tronquées.** Une réponse arrêtée sur la longueur est
syntaxiquement valide et incomplète : une liste s'arrête au milieu et rien ne le signale.
`done_reason: "length"` côté Ollama, `stop_reason: "max_tokens"` côté Anthropic sont donc
testés et journalisés. Ce contrôle a montré deux coupures invisibles : la description des
variables s'arrêtait à huit sur vingt — d'où leur découpage en lots — et la compréhension
globale à 4 000 jetons, plus grave puisqu'elle devient le préfixe des 274 appels suivants
et les dégrade tous. Relever la limite n'a rien réglé — un petit modèle remplit le budget
qu'on lui laisse ; c'est la borne posée dans l'invite, « six cents mots, cinq exemples au
maximum par sous-système », qui a produit un texte complet, et huit fois plus vite. Une
borne n'est cependant qu'une consigne : le tirage suivant l'a ignorée. La passe globale
est donc retentée une fois si elle a été coupée, et son budget resserré pour qu'un tirage
bavard coûte quatre minutes plutôt que douze. D'où aussi deux règles de cache :
`max_tokens` fait partie de l'empreinte, sans quoi relever la limite resservirait
l'ancienne réponse coupée ; et une réponse coupée n'est pas mise en cache, puisque c'est
un échec et non un résultat.

**Une expurgation avant l'envoi.** Le code des scénarios et les valeurs de variables
contiennent parfois des identifiants en dur : jetons base64, empreintes
hexadécimales, numéros de téléphone. `enrichissement.expurger()` les retire, et
applique en plus les règles `privacy` de l'export. Un modèle n'a pas besoin de la
valeur d'un jeton pour décrire la fonction qu'il sert.

Le modèle ne reçoit que des faits établis par l'analyse statique, avec la consigne
de ne pas en inventer. `--simuler` construit tous les prompts et chiffre la dépense
sans appeler l'API : la dépense est visible avant d'être engagée.

### Ce qui est déduit, et ce qui ne l'est pas

`role.py` classe chaque équipement dans un **étage** (matériel, abstraction,
agrégat, service, virtuel autonome) en calculant sa profondeur dans le graphe des
calculs internes, et lui attribue des **fonctions** à partir de quatre signaux
convergents : types génériques des commandes, catégories déclarées, intitulés, et
unités de mesure. Chaque fiche affiche les indices retenus et un niveau de
confiance, parce qu'aucun de ces signaux n'est fiable seul — `generic_type` est
vide sur 195 équipements sur 198.

L'intention, elle, n'est pas déductible. `intentions.yaml`, pré-amorcé par la
commande, permet de la rédiger à la main ; les textes remontent dans les fiches
sous « Rôle fonctionnel » et « Description fonctionnelle ».

## Conventions de rendu

Chaque fiche Markdown porte un en-tête YAML (`type`, `nom`, `marque`, `modele`,
`protocole`…) qui permet à un outil ou une IA de filtrer sans analyser le corps.
Les données brutes correspondantes sont conservées en JSON dans les
sous-dossiers `raw/`, qui font foi en cas de doute.

Les noms de fichiers sont des slugs sans accent. En cas de collision — Jeedom
autorise deux équipements homonymes dans une même pièce, et la convention locale
`_Nom` pour le module physique face à `Nom` pour le virtuel associé produit
exactement ce cas — **tous** les équipements concernés reçoivent leur identifiant
Jeedom en suffixe, ce qui reste stable d'un export à l'autre.

## Ajouter une étape

1. Écrire un module dans `exporter/` exposant `run_stage(run) -> dict` (ou une
   paire `collect` / `render` si la collecte mérite d'être testée séparément).
2. Utiliser exclusivement `run.write_*` pour écrire, afin que masquage et
   manifeste s'appliquent.
3. Déclarer l'étape dans `STAGES` de `jeedom_smart_export.py` : clé, libellé, fonction,
   et une lambda qui dit si elle est applicable au vu de la configuration.
4. Si elle consomme le travail d'une autre, l'ajouter à `DEPENDANCES`.
5. Ajouter la section correspondante à la liste `sections` de
   `run.py::_write_readme` pour qu'elle apparaisse dans l'index.

Lever une exception est le moyen normal de signaler un échec : elle sera captée,
journalisée et n'empêchera pas les autres étapes de s'exécuter.

## Choix techniques et raisons

| Choix | Raison |
|---|---|
| Python 3 + paramiko | un seul comportement sur Windows, Linux et macOS, sans dépendre d'un client `ssh` |
| Deux transports derrière la même surface | l'outil tourne depuis un poste ou sur la box, sans code d'étape conditionnel |
| Validation des NVM par la bibliothèque de zwave-js | le nombre de nœuds contenus est lu, pas déduit de la taille du fichier |
| API **et** SQL pour Jeedom | l'API ignore variables, interactions, `config`, cron et Design |
| `mysql` distant plutôt que connexion TCP | aucun port à exposer, identifiants jamais sur le réseau |
| Lignes SQL en `JSON_OBJECT` | le code des scénarios contient tabulations et retours à la ligne |
| MQTT pour Zigbee | le frontend n'a pas d'API HTTP ; tout l'état est en topics retenus |
| socket.io pour Z-Wave | les routes REST en GET sont interceptées par le SPA |
| Cache du store en repli | l'export reste complet même sans identifiants Zwave-JS-UI |
| Flux `tar`/`mysqldump` | rien n'est écrit sur le serveur, souvent une carte SD |
| Un fichier de secrets à part | la documentation reste partageable, le reprovisionnement reste possible |
| Étapes indépendantes | une source indisponible ne doit pas annuler la sauvegarde |
| Analyse hors ligne, à côté de l'export | rejouable, reproductible, et l'export statique reste intact |
| Sens de relation déduit du type de commande | évite d'interpréter le PHP pour distinguer lecture et écriture |
| Enrichissement injecté dans les fiches existantes | une seule fiche à lire par élément, et l'opération reste idempotente |
| Rédaction en deux passes, préfixe mis en cache | cohérence d'ensemble des textes, et coût divisé par dix |
| Cache disque des réponses | pas de dépense répétée, pas de texte qui change sans raison |

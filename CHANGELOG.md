# Journal des versions

## 0.8.2 — 25 août 2026

Les valeurs de variables volumineuses n'étaient plus lisibles là où on les cherche.

- **`04-variables/variables.md` reprend les valeurs entières.** Le tableau abrège
  toujours au-dela de 120 caractères, sans quoi une cellule de 4 270 caractères le
  rend illisible, mais les valeurs concernées figurent désormais sous « Valeurs
  completes », en bloc de code et réindentées quand il s'agit de JSON. Auparavant
  le seul endroit où lire la valeur entière était `variables.json`, ce qui prend au
  dépourvu qui lit la documentation ;
- **le modèle ne voyait que 160 caractères d'une valeur**, quelle que soit sa
  taille. Sur une variable de 4 270 caractères il en rédigeait la description à
  partir de 4 % du contenu, et rien ne le signalait : la fiche sortait, plausible.
  Pire, l'absence d'information pousse un petit modèle à conclure qu'une variable
  est vide ou inutilisée. `resumer_valeur()` décrit maintenant la structure quand
  la valeur dépasse le budget : nombre d'entrées, champs, valeurs distinctes de
  chacun, première entrée verbatim. Sur l'exemple mesuré, le modèle reçoit toute la
  sémantique en 411 caractères là où la coupe brute en donnait 160 sans le dire.

Effet sur le cache : les descriptions de variables déjà rédigées sont invalidées,
puisque leur dossier de faits change. Les fiches d'équipement et de scénario ne
sont pas touchées. Compter un lot de variables par tranche de six à refaire.

## 0.8.1 — 24 août 2026

Nettoyage de ce qui relevait du contexte de développement plutôt que du projet.

- `CLAUDE.md` retiré du dépôt. Les règles qui méritaient de survivre y étaient déjà
  reprises ailleurs : les quatre invariants et le contrôle de déterminisme dans
  `docs/ARCHITECTURE.md`, l'invalidation du cache par la consigne, la politique de
  sauvegarde NVM et les vérifications attendues dans `CONTRIBUTING.md` ;
- **mentions de VPN retirées** de `docs/DEPANNAGE.md` et `docs/ARCHITECTURE.md` : elles
  décrivaient une contrainte d'accès particulière et non l'outil. Le conseil qui vaut
  pour tous est conservé — ICMP est souvent filtré, tester un port en TCP plutôt qu'avec
  `ping`, et vérifier l'interface de sortie quand la machine en a plusieurs ;
- tableau des documents de `docs/index.html` remis à jour : il ignorait encore les
  documents d'accueil et le guide du modèle local.

## 0.8.0 — 24 août 2026

Publication en logiciel libre, et renommage du projet.

- **Le projet devient `jeedomSmartExport`** et passe sous licence [MIT](LICENSE).
  L'entrée en ligne de commande suit : `jeedom_export.py` devient
  **`jeedom_smart_export.py`**. Toute commande documentée change en conséquence ;
- **`anthropic` devient optionnel.** `requirements.txt` ne contient plus que les
  dépendances de base, qui suffisent à `probe`, `export`, `analyse`, et à la rédaction
  par modèle local — celle-ci ne parle qu'en HTTP. L'API Claude et Bedrock demandent
  désormais `pip install -r requirements-anthropic.txt`, et le message d'erreur en cas
  d'absence propose la bascule vers Ollama ;
- **`docs/LLM-LOCAL.md`** : guide pas à pas de la rédaction par modèle local, d'Ollama
  non installé jusqu'à la passe complète — prérequis matériels, essai à trois fiches,
  les deux réglages qui décident de la vitesse, lecture du résultat et travers connus du
  7B, tableau de pannes. La référence des clés reste dans `docs/CONFIGURATION.md` ;
- documents d'accueil : `CONTRIBUTING.md` (environnement, les quatre invariants,
  vérifications attendues par type de modification), `SECURITY.md` (signalement privé,
  ce que le projet manipule de sensible), `CODE_OF_CONDUCT.md`, et des gabarits d'issue
  et de pull request qui rappellent de ne joindre **aucune** donnée réelle ;
- hygiène de dépôt avant publication : journaux d'exécution et `.DS_Store` retirés du
  suivi — ils contenaient chemins locaux, identifiant de réseau Z-Wave et noms
  d'équipements —, `.gitignore` étendu (`*.log`, `.DS_Store`, `intentions.yaml`, `*.bin`,
  caches d'outils), et exemples de la documentation détachés de l'installation de
  référence : URLs de services tiers et adresse IEEE d'un module remplacées par des
  valeurs illustratives.

Aucun changement de comportement de l'export ni de l'analyse : à configuration égale, la
sortie est identique à celle de 0.7.0.

## 0.7.0 — 23 août 2026

Reprise de la rédaction à la demande, et jeu documentaire complété.

- `analyse --enrichir --forcer` ignore le cache **en lecture** et le réécrit avec les
  nouvelles réponses : de quoi tout refaire rédiger sans attendre qu'un export change,
  après une retouche de prompt ou sur une sortie jugée médiocre. Préférable à un
  effacement du dossier, qui perdrait aussi les fiches non régénérées — en particulier
  avec `--limite`. Sans `--enrichir`, le drapeau prévient qu'il n'a aucun effet ;
- `--fournisseur {anthropic,bedrock,ollama}` évite d'éditer `config.yaml` pour un essai,
  et substitue `qwen2.5:7b` à un identifiant Claude qui n'existerait pas dans Ollama ;
- deux documents nouveaux : `docs/FONCTIONNEL.md`, qui décrit ce que l'outil produit et à
  quoi cela sert sans parler d'implémentation, et `docs/README.md`, index du dossier avec
  des parcours de lecture par besoin ;
- `docs/ARCHITECTURE.md` gagne une section **Invariants** : quatre règles dont la
  violation ne provoque aucune erreur visible, dont trois ont déjà été enfreintes ici.

**Passe complète mesurée** sur un export neuf, rédaction forcée avec `qwen2.5:7b` en
local : 2 h 53, 275 appels, **0 échec**, 288 textes sur 290 possibles — deux fiches
écartées pour rédaction dégénérée, qui gardent leur rôle déduit. Aucune coupure sur la
longueur, aucun contexte saturé, aucune variable oubliée. Contrôle immédiat après la
passe : **273 entrées de cache resservies sur 275**.

## 0.6.1 — 23 août 2026

Le cache disque ne resservait jamais rien, et rien ne le signalait.

- `graphe.dependances()` parcourait un ensemble de nœuds. Python randomisant le hachage
  des chaînes à chaque démarrage, l'ordre des lignes « Dépend de : » changeait d'un
  processus à l'autre — donc le dossier de faits, donc son empreinte. Les 270 appels par
  élément manquaient le cache à **chaque** exécution ; seule la compréhension globale, qui
  ne dépend que de l'inventaire trié, faisait mouche. D'où les « 4 servis par le cache »
  d'une passe à 275 appels, chiffre que j'avais lu sans le voir ;
- l'ordre est désormais total : nœuds triés, arêtes triées par (source, cible, relation),
  et départage des consommateurs de même nom court par leur identifiant ;
- vérifié : les 198 paquets d'équipement, les 72 de scénario et celui des variables sont
  octet pour octet identiques sur trois processus successifs. La procédure de contrôle
  est dans `docs/ARCHITECTURE.md`, section « Invariants ».

Et de quoi reprendre la rédaction sans attendre qu'un export change :

- `analyse --enrichir --forcer` ignore le cache **en lecture** et le réécrit avec les
  nouvelles réponses — préférable à un effacement du dossier, qui perdrait aussi les
  fiches non régénérées, en particulier avec `--limite`. Vérifié : 202 entrées resservies
  sans le drapeau, 0 avec ;
- sans `--enrichir`, le drapeau prévient qu'il n'a aucun effet plutôt que de laisser
  croire le contraire.

Conséquence : les entrées de cache antérieures sont inatteignables, leurs clés n'étant
plus calculables. La première passe après cette correction régénère tout ; les suivantes
sont immédiates tant que l'export ne change pas.

## 0.6.0 — 19 août 2026

Rédaction possible par un modèle **local** : `llm.provider: ollama`, aucune donnée
sortante, aucun coût.

- `POST /api/chat` avec le schéma JSON dans `format`, donc la même sortie structurée
  qu'avec l'API Anthropic, et le même cache disque ;
- `capacites()` désactive `thinking` et `effort` hors modèles Claude, et le coût
  estimé passe à zéro : le résumé de dépense affiche à la place la durée mesurée ;
- deux clés nouvelles : `llm.num_ctx` (24576) et `llm.keep_alive` (30m). La seconde
  décide de la vitesse : Ollama ne réutilise son cache de contexte que si le modèle
  reste chargé, ce qui ramène l'ingestion du préfixe de 11 000 jetons de 114 s à 3 s ;
- saturation du contexte détectée et signalée — Ollama tronque sinon le début du
  prompt sans rien dire ;
- `verifier()` distingue un service arrêté d'un modèle non téléchargé, et liste dans
  ce cas les modèles présents.

Mesuré avec `qwen2.5:7b` (Q4_K_M) sur un M1 16 Go : 60 à 80 s par fiche à chaud, soit
environ 5 h pour les 272 éléments de l'installation de référence. La première passe
globale coûte 10 min à elle seule, et le premier élément une ingestion complète
puisque le préfixe intègre la compréhension tout juste produite.

Trois défauts constatés sur ce modèle, corrigés côté prompt et côté code — les
corrections profitent aussi aux modèles Claude :

- des phrases d'annonce suivies d'un deux-points et de rien, le modèle traitant un
  champ texte comme l'amorce d'une liste qu'il ne peut pas écrire ; la consigne
  l'interdit maintenant explicitement, exemple à l'appui ;
- une contradiction dans le prompt — la consigne interdisait les listes que la passe
  globale réclamait ; l'exception est désormais dite, et un équipement n'appartient
  plus qu'à un seul sous-système ;
- une affirmation fausse : « ces variables ne sont utilisées par personne », déduite
  de l'absence de l'information dans le paquet de faits. `paquet_scenario()` donne
  maintenant, pour chaque variable écrite, qui d'autre la lit ;
- la même phrase répétée dans trois champs : `dedoublonner()` retire d'un champ toute
  phrase déjà dite par un champ précédent, par similarité sur forme normalisée ;
- une réponse coupée sur la longueur passait pour complète : l'appel « variables »
  s'arrêtait à 8 variables sur 20, sans le dire. Détection de `done_reason: "length"`
  côté Ollama et de `stop_reason: "max_tokens"` côté Anthropic, et découpage des
  variables en lots de six — 20 sur 20 décrites, et plus vite qu'avant ;
- « utilisé par plusieurs scénarios » alors que le graphe les nomme : les 119 lignes de
  commandes d'un équipement météo noyaient les cinq lignes utiles. L'usage passe avant
  la liste, plafonnée à 25 commandes, et la règle de nommage est descendue dans la
  description du champ — c'est là qu'un petit modèle obéit, la consigne globale étant à
  onze mille jetons de distance. Les cinq scénarios sont désormais nommés ;
- deux garde-fous mécaniques sur la sortie : `_couper_annonce()` retire une phrase qui
  annonce une liste absente, `_corriger_elision()` répare « le équipement » ;
- une rédaction dégénérée — le modèle recopiant des bouts de faits dans chaque champ au
  lieu de rédiger, sortie conforme au schéma et vide de sens — est détectée par
  `plausible()` : la fiche est écartée nommément et garde son rôle déduit. Observé sur
  le paquet le plus volumineux du parc, un équipement à 119 commandes ;
- **une rédaction écartée n'est plus mise en cache**, et une entrée déjà en cache qui ne
  passe plus le contrôle est supprimée puis retentée. Auparavant l'échec était gravé sur
  disque : relancer resservait le même texte creux, et il fallait effacer le fichier à
  la main. `Redacteur.rediger()` accepte pour cela un prédicat `valider` ;
- `retenir()` fixe l'ordre : nettoyer d'abord, juger ensuite. L'inverse rejetait une
  fiche récupérable, celle dont le résumé s'achève sur une phrase d'annonce que
  `_couper_annonce()` sait retirer. Même juge pour publier et pour cacher, les deux
  décisions ne pouvant pas diverger.

Deux corrections tirées d'un lancement réel, où la configuration pointait encore sur
`claude-opus-5` sans clé :

- **275 fois le même avertissement**, puis un export sans une ligne de prose. Un échec
  d'authentification ne se corrige pas en insistant : trois échecs consécutifs de même
  nature interrompent désormais la rédaction (`ECHECS_AVANT_ABANDON`). L'analyse, elle,
  se termine — graphe, rôles déduits, pages transverses valent par eux-mêmes, et les
  fiches rédigées avant l'incident sont conservées ;
- le message du SDK, « Could not resolve authentication method », est levé avant tout
  appel réseau et n'était donc pas reconnu. Il devient : « aucun identifiant utilisable
  pour l'API Anthropic — renseigner `llm.api_key`, ou passer sur un modèle local avec
  `--fournisseur ollama` » ;
- ce drapeau `--fournisseur {anthropic,bedrock,ollama}` est nouveau : il évite d'éditer
  `config.yaml` pour un essai, et substitue `qwen2.5:7b` à un identifiant Claude qui
  n'existerait pas dans Ollama ;
- **la compréhension globale était coupée à 4 000 jetons** — détecté par le contrôle
  ajouté plus haut. Grave, parce qu'elle sert de préfixe aux 274 appels suivants : une
  synthèse amputée les dégrade tous. Relever la limite à 6 500 n'a rien réglé : le
  modèle remplit le budget qu'on lui donne. C'est la sortie qu'il fallait borner —
  « six cents mots, cinq exemples au maximum par sous-système, l'inventaire complet
  est déjà dans l'export ». Un tirage conforme donne alors 483 mots et un texte complet
  en 101 s, contre 830 s. Mais la borne n'est qu'une consigne : le tirage suivant a
  foncé vers le plafond. D'où une **reprise** — la passe globale est retentée une fois
  si elle a été coupée — et un budget ramené à 2 500 jetons, pour qu'un tirage bavard
  coûte quatre minutes et non douze ;
- deux conséquences tirées de ce cas : `max_tokens` entre dans l'empreinte du cache,
  faute de quoi relever la limite resservait l'ancienne réponse tronquée ; et **une
  réponse coupée n'est plus mise en cache du tout** — c'est un échec, pas un résultat ;
- un faux diagnostic introduit puis corrigé : une réponse tronquée sur un appel sans
  schéma était signalée « hors schéma ». Le défaut de schéma ne se diagnostique
  désormais que si un schéma était demandé ;
- `INVITE_GLOBALE` sort en constante de module — l'invite de la passe globale était
  enfouie dans un appel, impossible à éprouver seule.

Contrôle de véracité sur la synthèse produite : les noms cités existent tous. Deux qui
semblaient inventés — « Entree Motion », « Entree Plafond » — sont `Entrée Motion` et
`Entrée Plafond` : le modèle perd les accents, il n'invente pas d'équipement. En
revanche il invente des étiquettes de catégorie (« Rdc : Résidence de basse-couche »,
« Volets manuels ») : à lire comme une glose, pas comme une donnée.

Le prompt a été tordu jusqu'à ce que chaque contrainte ajoutée en déplace le défaut
plutôt que de le corriger. La leçon est retenue dans le code plutôt que dans le prompt :
au-delà d'un certain point, un 7B se valide, il ne se persuade pas.

Leçon de méthode, consignée dans `CONTRIBUTING.md` : retoucher `CONSIGNE` invalide tout
le cache, compréhension globale comprise. Pour itérer sur un seul type de fiche, modifier
la description du champ dans le schéma.

## 0.5.0 — 19 août 2026

Validation des sauvegardes NVM : elles ne sont plus décrites d'après leur taille mais
d'après leur contenu.

- chaque image est convertie en JSON par `@zwave-js/nvmedit`, la bibliothèque de
  zwave-js livrée avec le plugin : format réel, home ID, et **nombre de nœuds
  réellement contenus** ;
- un verdict de restaurabilité par image : utilisable telle quelle, conversion
  nécessaire, ou autre réseau ;
- le JSON obtenu est conservé à côté de l'image — il porte le maillage (voisins,
  routes `lwr` et `nlwr`, type de nœud) et ne contient aucune clé de chiffrement,
  ce qui a été vérifié ;
- repli en Python pur, sans dépendance, quand Node ou `nvmedit` sont absents :
  détection du format par la signature de page NVM3 et le taux de remplissage ;
- **sûreté** : seule `nvm2json` est appelée. Son code ne référence ni le port série,
  ni le pilote Z-Wave, ni l'ouverture d'un périphérique ; la radio n'est jamais
  sollicitée. `json2nvm`, `convert` et les restaurations sont exclues par principe.

Motif : une image de 262 Ko côtoyait des images de 49 Ko, ce qui pouvait passer pour
un export tronqué. Vérification faite, la plus grosse était un dump 500 series à
94,6 % vide contenant 47 nœuds, et la plus petite une image NVM3 complète en
contenant 49. La taille était un mauvais indicateur ; le contenu ne l'est pas.

## 0.4.0 — 19 août 2026

- **mode d'exécution locale** : l'outil peut tourner directement sur la machine qui
  héberge Jeedom. `local.py` expose la même surface que le transport SSH et l'exécute
  sur place ; `ssh.mode: auto` bascule quand `ssh.host` est vide ou de boucle. Motif :
  un SSH vers soi-même exigerait une paire de clés dédiée sur l'hôte, ce qui n'est
  presque jamais en place — vérifié sur la box de référence, où `ssh localhost`
  échoue ;
- présentation en cinq pages destinée à circuler (`docs/presentation.html` et son PDF),
  volontairement anonymisée.

## 0.3.0 — 19 août 2026

L'analyse croisée enrichit désormais les fiches exportées, et peut faire rédiger la
documentation fonctionnelle par Claude.

- les blocs d'analyse sont **injectés dans les fiches statiques** entre marqueurs, et
  remplacés à chaque exécution — plus de fiches parallèles à recouper ;
- `analyse --enrichir` fait rédiger le rôle des équipements, le fonctionnement des
  scénarios et la finalité des variables par `claude-opus-5`, en deux passes : une
  compréhension d'ensemble de l'installation, puis chaque élément avec cette
  compréhension en contexte ;
- `00-systeme/comprehension.md` : organisation, sous-systèmes, conventions,
  dépendances critiques, priorités de reprovisionnement ;
- maîtrise de la dépense : `--simuler` chiffre sans appeler (4,23 $ pour 270
  éléments, 0,23 $ pour un essai à trois), `--limite` restreint l'essai, le préfixe
  commun est mis en cache côté API, et chaque réponse est mise en cache sur disque ;
- ordre de priorité des textes : `intentions.yaml`, puis la rédaction Claude, puis le
  rôle déduit ;
- le modèle ne reçoit que des faits établis par l'analyse statique ;
- **expurgation avant transmission** : jetons base64 et hexadécimaux, valeurs
  `crypt:`, numéros de téléphone et règles `privacy` sont appliqués aux dossiers de
  faits. Un audit du contenu réellement transmis a révélé un jeton d'API en dur dans
  un scénario et une empreinte dans une valeur de variable, désormais retirés.

## 0.2.0 — 19 août 2026

Commande optionnelle `analyse` : documentation croisée des dépendances.

- graphe de dépendances construit hors ligne depuis un export, 1 188 arêtes sur
  l'installation de référence, dix relations typées ;
- résolution des références dans les deux sens, identifiant et nom convivial
  affichés partout selon la convention
  `Nom, \`#[Pièce][Équipement][Commande]#\`, \`#1234#\`` ;
- distinction lecture / écriture déduite du type de la commande citée, ce qui
  révèle par exemple qu'une variable est une file d'attente à un seul consommateur ;
- classement des équipements en cinq étages d'abstraction par calcul de
  profondeur, mettant au jour une hiérarchie à sept niveaux que Jeedom ne déclare
  pas ;
- rôle fonctionnel déduit de quatre signaux convergents, restitué avec ses indices
  et un niveau de confiance ;
- fiches d'équipement et de scénario, page des variables, chaînes fonctionnelles,
  points d'attention, `graphe.json`, `dependances.csv` ;
- overlay `intentions.yaml` pré-amorcé pour le « pourquoi », non déductible ;
- détection d'anomalies : 25 équipements sans consommateur, 6 références
  construites à l'exécution, 4 variables orphelines, 1 variable citée mais
  inexistante, 4 scénarios inactifs.

Ajouts à l'export statique nécessaires à l'analyse hors ligne : `01-lieux/raw/objets.json`
et `00-systeme/raw/taches.json`.

## 0.1.0 — 18 août 2026

Première version complète, mise au point et validée contre une installation
réelle (Jeedom 4.6.1, Raspberry Pi 5, Debian 12).

### Socle

- configuration `config.yaml` avec valeurs par défaut et accès pointé ;
- `ExportRun` : arborescence numérotée, journal, `MANIFEST.json`, connexions SSH
  et SQL partagées, rétention des exports, lien `latest` ;
- étapes indépendantes : l'échec de l'une est consigné sans interrompre les autres ;
- masquage des secrets avec fichier isolé en `0600` ;
- `probe` : découverte de topologie sans effet de bord (HTTP, socket.io, MQTT,
  SSH, Docker, dossiers des plugins, volumétrie de la base).

### Sources

- API JSON-RPC Jeedom : objets, équipements, commandes, scénarios avec leur
  logique complète, plugins, utilisateurs ;
- SQL via le client `mysql` du serveur : variables, interactions, table `config`,
  tâches cron, Design et vues ;
- Zwave-JS-UI en socket.io authentifié : nœuds enrichis, groupes nommés, qualité
  radio, déclenchement de sauvegarde NVM ;
- cache du store Zwave-JS-UI en repli, par rejeu des journaux clé/valeur ;
- Zigbee2MQTT par MQTT : coordinateur, réseau, équipements, définitions ;
- fichiers des plugins par SFTP : clés, backups, convertisseurs externes ;
- inventaire de l'hôte : matériel, OS, dongles radio et leurs chemins stables,
  services, containers, paquets.

### Sorties

- `00-systeme` à `10-reprovisioning`, dont une fiche par équipement croisant
  Jeedom et la configuration réelle du module ;
- guide de reconstruction avec table de couverture et hors-périmètre assumé ;
- `equipements.csv` et `mapping-jeedom-zwave-zigbee.json` pour un traitement
  automatique.

### Corrections notables pendant la mise au point

| Problème | Effet | Correction |
|---|---|---|
| Configuration des plugins indexée par nom de clé seul | 90 clés sur 536 écrasées par collision (`active` employée par 35 plugins) | groupement par `(plugin, key)` et une page par plugin |
| Clés Z-Wave `s0key`/`s2key*` non reconnues comme secrets | clés de chiffrement publiées en clair dans la documentation | motifs de masquage étendus |
| Valeurs `crypt:` de Jeedom non masquées | clés API des plugins en clair | masquage déclenché par la valeur, pas seulement par le nom |
| Cookies de session non masqués | `JSESSIONID` GrDF en clair dans une fiche | `cookie*`, `session_id`, `jsessionid` ajoutés aux motifs |
| `S0_Legacy`/`S2_*` traités comme secrets | classes de sécurité des nœuds masquées à tort | masquage des conteneurs de clés plutôt que des noms de classes |
| `extra_paths` contenant `plugins` en entier | archive de 440 Mo, dont 1,3 Go de `node_modules` | sélection ciblée avec jokers, archive à 47 Mo |
| Sauvegardes NVM déposées ailleurs que dans le chemin documenté | fichiers introuvables à l'emplacement annoncé | chemin corrigé, toutes les images exportées |
| Éléments de scénario cherchés à la racine de `scenario::export` | logique absente des 72 fiches | lecture sous `export.elements` |
| Collisions de noms de fichiers | 29 fiches d'équipement écrasées sur 198 | suffixe d'identifiant Jeedom déterministe |
| Statut d'étape figé sur « en cours » | manifeste et index trompeurs | statut explicite en fin d'étape |
| Code de retour perdu derrière un pipe | échec de `mysqldump` silencieux | exécution via `bash -c` pour disposer de `PIPESTATUS` |
| Convertisseurs externes Zigbee hors des chemins archivés | comportement d'équipement non reproductible | suivi des références de `configuration.yaml` |
| Fonctions PHP personnalisées absentes | scénarios appelant des fonctions non documentées | `data/php` exporté intégralement |
| Broker MQTT hors périmètre | configuration et ACL non sauvegardées | `mqtt.enabled` activé par défaut |
| Clé publique acceptée comme clé SSH | échec obscur à la connexion | détection explicite avec le chemin probable de la clé privée |

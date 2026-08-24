# Référence de configuration

`config.yaml` est le seul fichier contenant des secrets. Il est ignoré par Git et
devrait rester en `0600`. Le modèle commenté est `config.example.yaml`.

Les champs marqués **[AUTO]** peuvent rester vides : `python jeedom_smart_export.py probe`
les détecte et écrit les valeurs dans `probe/suggested-config.yaml`, à recopier.

## `jeedom`

| Clé | Défaut | Rôle |
|---|---|---|
| `url` | — | racine HTTP de Jeedom, par exemple `http://192.168.1.4` |
| `api_key` | — | clé API JSON-RPC : Réglages → Système → Configuration → onglet API. Sans elle, l'étape `jeedom` est ignorée |
| `verify_tls` | `true` | mettre `false` pour un certificat auto-signé |
| `install_path` | `/var/www/html` | racine de l'installation sur le serveur |
| `version` | [AUTO] | information seulement |

## `ssh`

Nécessaire à tout sauf à la collecte Zigbee par MQTT.

| Clé | Défaut | Rôle |
|---|---|---|
| `enabled` | `true` | `false` désactive dumps, archives et lecture des plugins |
| `mode` | `auto` | `auto` bascule en exécution locale si `host` est vide, `localhost` ou une adresse de boucle ; `local` force l'exécution sur place ; `distant` force le SSH |
| `host`, `port`, `user` | — / `22` / `root` | cible de la connexion |
| `password` | — | à renseigner **ou** `key_file` |
| `key_file` | — | chemin de la clé **privée**. Une clé publique (`.pub`) est refusée avec un message explicite |
| `key_passphrase` | — | si la clé est protégée |
| `sudo` | `auto` | `auto` élève seulement si le compte n'est pas root ; `always` ; `never` |
| `sudo_password` | — | inutile si `sudo -n` fonctionne |

### Faire tourner l'outil sur la machine qui héberge Jeedom

Laisser `ssh.host` vide suffit : les commandes s'exécutent sur place et les fichiers
sont copiés au lieu d'être transférés. Aucun SSH vers soi-même n'est requis — ce qui
supposerait une paire de clés dédiée sur la machine, condition rarement remplie.

Ce que le mode local **dispense** de renseigner : `ssh.host`, `ssh.user`,
`ssh.password`, `ssh.key_file`. C'est tout.

Ce qu'il ne dispense **pas** :

| Toujours nécessaire | Pourquoi |
|---|---|
| `jeedom.api_key` | l'étape `jeedom` passe par l'API JSON-RPC, même depuis la machine elle-même. Sans clé, elle est ignorée : ni équipements, ni scénarios, ni commandes |
| `jeedom.url` | `http://localhost` suffit |
| Un compte avec `sudo` — ou root | lecture des fichiers appartenant à `www-data`, `mysqldump`, dossiers des plugins |
| `zwave_js_ui.username` / `password` | données Z-Wave enrichies et déclenchement de sauvegarde NVM |
| `mqtt.username` / `password` | seulement si le broker refuse l'anonyme |

Prérequis vérifiés sur une box de référence (Raspberry Pi 5, Debian 12) : Python
3.11.2, module `venv` et `pip` présents, `sudo` sans mot de passe pour le compte
utilisé. `output.path` mérite alors de pointer vers un partage réseau ou un disque
externe, pour ne pas garder l'export sur la carte SD qu'il est censé protéger.

## `database`

| Clé | Défaut | Rôle |
|---|---|---|
| `host`, `port`, `name`, `user`, `password` | vides | à laisser vides : lus sur le serveur dans `core/config/common.config.php` via PHP |
| `dump_history` | `false` | inclure l'historique des mesures. Sur l'installation de référence : 147 Mo en base, 20 Mo compressés |
| `history_tables` | `[history, historyArch]` | tables exclues du dump de configuration et objet du dump séparé |

## `zwave_js_ui`

| Clé | Défaut | Rôle |
|---|---|---|
| `enabled` | `true` | |
| `url` | — | par exemple `http://192.168.1.4:8091` |
| `username`, `password` | vides | identifiants de l'interface. Fortement recommandés : ils débloquent l'API socket.io (noms fabricant/produit, état des nœuds, groupes nommés, qualité radio) et le déclenchement de sauvegarde NVM. Sans eux, repli sur le cache du store |
| `store_path` | [AUTO] | dossier de données du plugin. Constaté : `/var/www/html/plugins/zwavejs/data/store` |
| `docker_container` | [AUTO] | reste vide dans le cas standard, le service étant embarqué dans le plugin |
| `nvm_backup` | `true` | `true` déclenche une sauvegarde si la plus récente dépasse `nvm_max_age_days` ; `always` à chaque export ; `false` jamais |
| `nvm_max_age_days` | `7` | seuil du mode `true` |
| `nvm_validate` | `auto` | fait analyser chaque image par `@zwave-js/nvmedit` pour vérifier qu'elle est lisible et compter les nœuds qu'elle contient. `auto` valide si l'outil est présent, `true` l'exige, `false` s'en passe. **Lecture seule : jamais d'accès au contrôleur** |

Le déclenchement d'une sauvegarde NVM rend la radio Z-Wave indisponible quelques
secondes.

## `zigbee2mqtt`

| Clé | Défaut | Rôle |
|---|---|---|
| `enabled` | `true` | |
| `url` | — | sert à confirmer la présence du frontend et à déduire l'hôte MQTT |
| `base_topic` | `zigbee2mqtt` | doit correspondre à `mqtt.base_topic` de Zigbee2MQTT |
| `auth_token` | — | si le frontend est protégé |
| `data_path` | [AUTO] | dossier de données du plugin. Constaté : `/var/www/html/plugins/z2m/data` |
| `docker_container` | [AUTO] | vide si le service est embarqué |

## `mqtt`

| Clé | Défaut | Rôle |
|---|---|---|
| `host` | — | broker utilisé par Zigbee2MQTT. Si vide, déduit de `zigbee2mqtt.url` |
| `port` | `1883` | |
| `username`, `password` | vides | si le broker refuse l'anonyme |
| `enabled` | `true` | sauvegarde en plus la configuration du broker via SSH |
| `config_paths` | `[/etc/mosquitto]` | chemins ajoutés à l'archive ciblée |

Sur l'installation de référence, le broker est géré par le plugin `mqtt2` : sa
configuration et ses certificats sont dans `plugins/mqtt2/data`, également
archivés.

## `filesystem`

| Clé | Défaut | Rôle |
|---|---|---|
| `native_backup` | `true` | rapatrie la sauvegarde native Jeedom la plus récente et signale son âge |
| `extra_paths` | `core/config`, `data`, `plugins/*/data`, `plugins/*/config`, `plugins/*/core/config` | chemins de l'archive ciblée, relatifs à `install_path` si non absolus. Les jokers sont développés sur le serveur |
| `exclude` | journaux, `tmp`, `cache`, `node_modules`, `*/data/backup/*.zip` | motifs `tar --exclude` |

Ne pas remettre `plugins` en entier dans `extra_paths` : cela ajoute environ
1,3 Go de `node_modules`, déjà couverts par la sauvegarde native et inutiles au
reprovisionnement. L'archive ciblée passe de 47 Mo à 440 Mo.

## `output`

| Clé | Défaut | Rôle |
|---|---|---|
| `path` | `./export` | racine des exports, absolue ou relative au projet |
| `layout` | `timestamped` | `timestamped` crée `export/<AAAA-MM-JJ_HHMM>/` et un lien `latest` ; `overwrite` écrit toujours dans `export/current/`, pratique pour suivre les écarts avec Git |
| `keep_last` | `5` | nombre d'exports horodatés conservés ; les plus anciens sont supprimés |
| `git_commit` | `false` | réservé |

Deux exports lancés dans la même minute écrivent dans le même dossier.

## `secrets`

| Clé | Défaut | Rôle |
|---|---|---|
| `mode` | `separate` | `separate` masque dans les documents et regroupe les valeurs réelles dans un fichier à part ; `clear` n'applique aucun masquage ; `masked` n'exporte aucun secret, au prix d'un reprovisionnement incomplet |
| `file` | `secrets/secrets.yaml` | l'horodatage de l'export est inséré dans le nom |

Les fichiers de secrets ne sont **jamais** supprimés automatiquement,
contrairement aux dossiers d'export : un mot de passe changé entre deux exports
n'est récupérable que dans l'ancien fichier.

## `privacy`

| Clé | Défaut | Rôle |
|---|---|---|
| `redact_gps` | `false` | masque latitude, longitude et adresses |
| `redact_names` | `false` | masque les identifiants d'utilisateurs Jeedom repérés |
| `extra_redactions` | `[]` | chaînes remplacées partout : SSID, IP publique, domaine, nom de commune… |

À considérer si l'export doit circuler : les chemins de pièces peuvent contenir
un nom de commune, et les noms d'équipements des prénoms.

## `llm`

Rédaction de la documentation fonctionnelle, utilisée uniquement par
`analyse --enrichir`.

| Clé | Défaut | Rôle |
|---|---|---|
| `enabled` | `false` | informatif : c'est `--enrichir` qui déclenche la rédaction |
| `provider` | `anthropic` | `anthropic`, `bedrock` ou `ollama` (modèle local) |
| `api_key` | vide | laisser vide pour utiliser `ANTHROPIC_API_KEY`, ou un profil `ant auth login` |
| `model` | `claude-opus-5` | modèle de rédaction |
| `effort` | `medium` | `low` à `max` ; `medium` suffit pour de la documentation, `high` nuance davantage pour environ le double. Ignoré hors modèles Claude récents |
| `cache_dir` | `.cache/llm` | cache disque des réponses, indexé par les faits envoyés et la version du prompt |
| `num_ctx` | `24576` | `ollama` seulement : taille de la fenêtre de contexte |
| `keep_alive` | `30m` | `ollama` seulement : durée pendant laquelle le modèle reste chargé |

Le cache disque est la principale protection contre la dépense inutile : une
seconde exécution sur un export inchangé ne rappelle pas l'API.

Pour tout reprendre à neuf malgré un export identique — prompt retouché, sortie jugée
médiocre, ou simple envie d'un autre tirage — `analyse --enrichir --forcer`. Le drapeau
ignore le cache **en lecture** seulement : les réponses obtenues y sont écrites, donc la
passe suivante en profite. C'est préférable à un effacement du dossier, qui perdrait
aussi les fiches que l'on ne régénère pas — notamment avec `--limite`. Sur un
fournisseur payant, `--forcer --simuler` chiffre d'abord ce que la reprise coûterait.

### Modèle local avec Ollama

`--fournisseur ollama` sur la ligne de commande dispense d'éditer cette section pour un
essai, et substitue `qwen2.5:7b` à un identifiant Claude qui n'existerait pas dans
Ollama. Pour un usage durable, la configuration ci-dessous évite de le répéter.

Aucune donnée ne quitte la machine et l'analyse ne coûte rien, au prix du temps de
génération. Installation puis téléchargement du modèle :

```bash
brew install ollama && ollama serve      # ou : systemctl start ollama
ollama pull qwen2.5:7b                   # ~4,7 Go, quantifié Q4_K_M
```

```yaml
llm:
  provider: ollama
  model: qwen2.5:7b
  base_url: http://localhost:11434       # défaut
  num_ctx: 24576
  keep_alive: 30m
```

Deux réglages comptent plus que les autres :

- **`keep_alive`** conditionne toute la vitesse. Ollama garde en cache le contexte
  déjà ingéré tant que le préfixe du prompt est identique et que le modèle reste
  chargé. Le préfixe de l'outil — la consigne plus la synthèse de l'installation —
  fait environ 11 000 jetons : mesuré sur un M1, l'ingérer coûte 114 s la première
  fois, puis 3 à 5 s. Si le modèle est déchargé entre deux appels, chaque fiche
  repaie les 114 s. Une valeur au moins égale à la durée de la passe évite cela.
- **`num_ctx`** doit couvrir préfixe + faits + réponse. Au-delà, Ollama tronque le
  début du prompt sans rien signaler ; l'outil détecte la saturation et l'écrit dans
  le journal. Le calcul sur l'installation de référence : le préfixe pèse 13 400
  jetons — consigne, inventaire, et compréhension d'ensemble produite par la première
  passe —, les faits d'un gros scénario 2 800, la réponse jusqu'à 1 600 ; soit 17 800.
  Le défaut de 24 576 laisse un quart de marge.

  **Ne pas le régler plus haut « pour être tranquille ».** Le cache d'attention est
  alloué d'avance : environ 1 Go par 16 000 jetons, en plus des 4,7 Go du modèle. Sur
  une machine de 16 Go, une fenêtre de 32 768 jetons a suffi à faire swapper, et la
  génération s'effondre alors bien plus sûrement qu'avec une fenêtre juste — la même
  passe est passée de deux minutes à plus de quinze. Vérifier avec `vm_stat` que la
  mémoire libre reste confortable, et lancer la passe machine au repos.

Ordre de grandeur sur un M1 16 Go avec `qwen2.5:7b`, la génération plafonnant à
~9 jetons/s : 60 à 80 s par fiche à chaud, environ 5 h pour un parc de 270 éléments.
Deux appels sortent du lot et ce n'est pas une anomalie : la passe globale, qui écrit
environ 500 mots, prend deux minutes ; et le premier élément paie une
ingestion complète, puisque le préfixe intègre la compréhension tout juste produite et
constitue donc un contexte neuf. Un 14B double ces durées sans tenir confortablement
en mémoire avec le contexte.

La prose reste plus générique que celle d'un modèle Claude. Le 7B a trois travers, que
l'outil corrige mais pas au point de les effacer : il répète volontiers la même phrase
d'un champ à l'autre — `dedoublonner()` la retire —, il glisse vers le récit du code
plutôt que vers sa finalité, et il conclut de l'absence d'une information qu'un élément
est inutilisé. Le paquet de faits lui donne désormais la portée réelle de chaque
variable écrite, précisément pour lui ôter ce dernier réflexe.

Le cache disque est partagé entre fournisseurs. On peut donc faire une passe locale
complète, lire le résultat, puis ne reprendre que les fiches qui le méritent avec un
modèle plus fort en supprimant leurs seules entrées de cache.

Ordre de priorité des textes dans les fiches : `intentions.yaml` d'abord, puis la
rédaction du modèle, puis le rôle déduit automatiquement.

## `plugins`

| Clé | Défaut | Rôle |
|---|---|---|
| `focus` | `[]` | réservé ; tous les plugins sont traités |
| `export_scenario_code` | `true` | récupère l'arbre complet de chaque scénario via `scenario::export` |

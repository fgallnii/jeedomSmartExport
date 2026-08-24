# Dépannage

Chaque cas ci-dessous a été rencontré en conditions réelles. Le symptôme est
donné tel qu'il apparaît, car il est rarement explicite.

## Réseau

**`ping` ne répond pas alors que les services fonctionnent.** ICMP est souvent
filtré, et son silence ne dit rien de la joignabilité des services. Tester le port
en TCP, jamais avec `ping` :

```bash
nc -z -G 4 192.168.1.4 80
```

**Rien n'est joignable alors que l'IP est correcte.** Vérifier que la route sort
par la bonne interface — le cas se présente dès que la machine en a plusieurs :

```bash
route -n get 192.168.1.4      # macOS
ip route get 192.168.1.4      # Linux
```

Une interface qui vient d'être établie met quelques secondes à router : un test
immédiat peut échouer alors que la configuration est correcte.

**Conflit de plage.** Si le réseau local visité utilise la même plage que le
réseau domestique, l'adresse du Jeedom peut désigner une machine locale. La table
de routage tranche.

## SSH

**`not a valid OPENSSH private key file`.** `ssh.key_file` désigne une clé
**publique** (`.pub`) ou un format non pris en charge. L'outil détecte maintenant
ce cas et indique le chemin probable de la clé privée.

**`Authentication failed`.** Vérifier quelle clé est autorisée sur le serveur —
plusieurs clés dans `~/.ssh` ne signifie pas que celle choisie est la bonne :

```bash
ssh -i ~/.ssh/ma_cle -o IdentitiesOnly=yes utilisateur@192.168.1.4 'id -un'
```

**Un fichier ne peut pas être lu malgré `sudo`.** `sudo: auto` n'élève que si le
compte n'est pas root. Si `sudo -n true` échoue, renseigner `ssh.sudo_password`
ou passer à `sudo: always`.

**`ssh localhost` refuse la connexion alors que je veux tourner sur la box.** Il ne
faut pas passer par SSH : laisser `ssh.host` vide, ou poser `ssh.mode: local`. Le
compte de la box possède rarement une clé pour lui-même, et c'est inutile.

## Base de données

**`identifiants MySQL introuvables`.** `common.config.php` n'est pas lisible.
L'outil l'évalue via PHP ; vérifier que `php` existe sur le serveur et que le
compte peut lire le fichier (souvent `www-data`, donc `sudo` requis).

**Un dump paraît complet mais ne contient aucune donnée.** Compter les lignes,
pas les instructions : `mysqldump` écrit un `INSERT INTO … VALUES` suivi des
tuples **sur les lignes suivantes**. Compter les occurrences de `INSERT` donne 1
par table et ne prouve rien.

```bash
zcat jeedom-config.sql.gz | awk '/^INSERT INTO/{t=$3} /^\(/{n[t]++} END{for (k in n) print k, n[k]}'
```

**Un échec de `mysqldump` passe inaperçu.** Le code de retour derrière un pipe
vers `gzip` se lit avec `${PIPESTATUS[0]}`, qui n'existe pas sous `dash`. Les
commandes sont donc encapsulées dans `bash -c`. Si un dump semble anormalement
petit, vérifier d'abord ce point.

## Zwave-JS-UI

**Tous les `GET /api/*` renvoient du HTML avec un code 200.** Comportement normal :
un middleware sert le SPA avant les routes. Il n'y a pas d'API REST exploitable de
l'extérieur, quel que soit le jeton fourni.

**`One or more namespaces failed to connect: /`.** Le handshake socket.io réussit
mais le namespace refuse la connexion : l'authentification est active
(`gateway.authEnabled`) et le JWT manque. Renseigner
`zwave_js_ui.username`/`password`.

**Le serveur ne répond jamais à un appel socket.io.** Les gestionnaires ont la
signature `(data, cb)` : sans argument, l'acquittement est pris pour la charge
utile. Toujours appeler avec un payload, même vide : `sio.call("INITED", {})`.

**Identifiants refusés.** La route est `POST /api/authenticate`. Le nom du compte
figure dans `store/users.json` (seule l'empreinte du mot de passe y est stockée,
elle n'est pas réversible). Si le mot de passe est perdu, il se réinitialise
depuis l'interface avec un accès local.

## Zigbee2MQTT

**Aucun topic reçu.** Le broker peut exiger une authentification : renseigner
`mqtt.username`/`password`. Vérifier aussi `zigbee2mqtt.base_topic`, qui doit
correspondre à `mqtt.base_topic` de Zigbee2MQTT — l'absence de
`<base>/bridge/info` est signalée par `probe`.

**La clé réseau est absente de l'export.** Elle n'est pas publiée en MQTT : elle
vient de `configuration.yaml`, donc de SSH. Sans SSH, l'export Zigbee est
incomplet.

**`coordinator_backup.json` annonce `devices: 0`.** Comportement de l'adaptateur
deconz (ConBee) : seule l'identité réseau est sauvegardée. Voir
`07-zigbee/sauvegarde-cle.md` pour les conséquences exactes.

## Rédaction assistée

**`aucun identifiant utilisable pour l'API Anthropic`.** Ni `llm.api_key`, ni
`ANTHROPIC_API_KEY`, ni profil local. Le SDK refuse de construire la requête, sans appel
réseau. Renseigner la clé, ou basculer sur un modèle local :
`analyse --enrichir --fournisseur ollama`.

**`3 échecs consécutifs de même nature — abandon de la rédaction`.** Garde-fou : une
panne d'authentification ou un service arrêté ne se corrige pas en insistant sur 275
appels. L'analyse se termine sans prose, les rôles déduits sont conservés, et les fiches
rédigées avant l'incident restent en cache.

**`enrichissement impossible : clé API refusée`.** La clé de `llm.api_key` ou de
`ANTHROPIC_API_KEY` est invalide ou révoquée. Vérifier laquelle est prise en compte :
la configuration l'emporte sur la variable d'environnement.

**`enrichissement impossible : modèle inconnu`.** `llm.model` désigne un modèle
absent du compte ou mal orthographié. Les identifiants ne portent pas de suffixe de
date.

**Le coût réel dépasse l'estimation.** L'estimation compte les jetons localement
(environ un pour 3,6 caractères en français) ; le décompte exact est celui de l'API.
Un écart de 10 à 20 % est normal. Un écart d'un facteur dix signale que la mise en
cache du préfixe n'a pas pris.

**La mise en cache ne prend pas.** Le préfixe doit être identique d'un appel à
l'autre. Toute donnée volatile qui s'y glisse — horodatage, valeur de capteur,
identifiant variable — l'invalide. Symptôme : `jetons_cache_lus` reste proche de zéro
alors que les appels se multiplient.

**Je veux tout refaire rédiger alors que l'export n'a pas bougé.**
`analyse --enrichir --forcer`. Le cache est ignoré en lecture et réécrit avec les
nouvelles réponses. Inutile de supprimer `.cache/llm` : avec `--limite`, cela perdrait
en plus les fiches non régénérées.

**Un texte ne change pas alors que j'ai modifié le prompt.** C'est le cache disque.
Il est indexé par les faits, le modèle **et** la version du prompt
(`VERSION_PROMPT` dans `llm.py`) : incrémenter cette constante invalide tout.
Supprimer `.cache/llm` a le même effet, au prix d'une rédaction complète.

### Modèle local (Ollama)

**`Ollama injoignable sur http://localhost:11434`.** Le service n'écoute pas.
`ollama serve` au premier plan, ou `brew services start ollama` /
`systemctl start ollama`. Si Ollama tourne sur une autre machine, renseigner
`llm.base_url`.

**`modèle « … » absent d'Ollama`.** Le message liste les modèles installés.
`ollama pull qwen2.5:7b` pour le télécharger. Attention au tag : `qwen2.5` seul
résolvait vers `qwen2.5:latest`, qui n'est pas le même poids.

**Tout est dix fois plus lent, sans message d'erreur.** La machine manque de mémoire.
Constaté en développement : un appel censé durer quatre minutes en a pris trente-six,
alors que le débit brut du même modèle, machine dégagée, est de 13 jetons/s. Le coupable
n'était pas l'outil mais ce qui tournait autour — copies d'export, processus laissés en
vol, rechargements successifs du modèle.

Le cache d'attention est alloué d'avance — environ 1 Go par 16 000 jetons de `num_ctx`, en plus
des 4,7 Go du modèle — et sur 16 Go de RAM cela suffit à basculer. `vm_stat` le dit :
`Pages free` très bas et `Swapouts` qui grimpent. Réduire `llm.num_ctx`, fermer les
applications, et lancer la passe machine au repos. Une fenêtre trop large coûte plus
qu'elle ne protège.

**Chaque fiche prend deux minutes au lieu de quarante secondes.** Le modèle est
déchargé entre les appels, donc son cache de contexte est perdu et le préfixe de
11 000 jetons est réingéré à chaque fois. Augmenter `llm.keep_alive` au-delà de la
durée de la passe. Vérifier avec `ollama ps` que le modèle reste résident.

**`contexte saturé (24540/24576) — augmenter llm.num_ctx`.** Le prompt a dépassé la
fenêtre : Ollama tronque le début sans rien signaler et la fiche est rédigée sur un
contexte amputé. Augmenter `llm.num_ctx`, supprimer les entrées de cache concernées,
relancer. Les gros scénarios déclenchent cela en premier.

**`réponse coupée à N jetons — contenu incomplet, non mise en cache`.** Le modèle a
atteint son budget de sortie avant la fin. La réponse reste utilisée pour cette passe
mais n'est pas conservée, donc la suivante retentera.

Le réflexe d'augmenter `max_tokens` est le mauvais : un petit modèle remplit le budget
qu'on lui laisse. Sur la compréhension globale, passer de 4 000 à 6 500 jetons n'a fait
que rallonger la coupure — c'est la borne dans l'invite (« six cents mots ») qui l'a
réglée, en ramenant au passage la durée de 830 s à 101 s. Chercher donc d'abord ce qui
fait gonfler la réponse : une énumération que l'invite n'a pas plafonnée. Si cela porte
sur les variables, réduire `VARIABLES_PAR_APPEL` dans `enrichissement.py`.

**`variables non décrites dans le lot N : …`.** Le modèle a répondu sans couvrir tout le
lot. Supprimer l'entrée de cache correspondante et relancer suffit généralement — à
température 0,3 la réponse varie d'une exécution à l'autre.

**`fiche écartée (rédaction dégénérée) : … — le rôle déduit est conservé`.** Le modèle
a rempli les champs du schéma avec des bouts du paquet de faits au lieu de rédiger. La
fiche garde son rôle déduit plutôt qu'un texte creux. Rien à faire : la rédaction
écartée n'est pas mise en cache, donc la prochaine passe retentera d'elle-même, et à
température 0,3 le second tirage aboutit souvent. Le message `cache écarté (…) :
rédaction précédente inutilisable, nouvelle tentative` signale une entrée héritée d'une
passe antérieure, supprimée puis reprise. Si le cas se répète sur le même équipement, un
modèle plus grand est le seul vrai remède.

**Les textes sont corrects mais vagues.** Un 7B nomme moins volontiers les scénarios
et équipements en jeu qu'un modèle Claude. Le cache disque étant partagé entre
fournisseurs, on peut garder la passe locale et ne reprendre que les fiches
importantes avec un modèle plus fort, en supprimant leurs seules entrées de cache.

**Une rédaction échoue sans arrêter le reste.** C'est voulu : l'élément conserve son
rôle déduit et l'échec est compté dans `depense.echecs`. Un refus du modèle
(`stop_reason: refusal`) est traité de la même façon.

**Rien n'est rédigé alors que `--enrichir` est passé.** Vérifier que les fiches
existent bien : l'enrichissement s'injecte dans l'export, il ne le crée pas.

## Export

**Une étape échoue, l'export continue.** C'est voulu. Le motif est dans
`MANIFEST.json`, dans `logs/export.log` et dans le tableau du `README.md` produit.

**`--only reprovisioning` échoue seul.** Cette étape ne fait que croiser le
travail des autres. Ses dépendances sont ajoutées automatiquement ; le message
l'indique.

**Des fiches d'équipement manquent.** Vérifier que le compte est bien de 198 :
en cas de noms homonymes dans une même pièce, tous les fichiers concernés portent
l'identifiant Jeedom en suffixe.

**L'archive ciblée est énorme.** `extra_paths` contient probablement `plugins` en
entier, ce qui embarque les `node_modules` (~1,3 Go). Voir la référence de
configuration.

**Le lien `latest` n'est pas créé.** Sous Windows sans privilège de création de
lien symbolique, l'outil écrit `export/latest.txt` contenant le nom du dernier
dossier.

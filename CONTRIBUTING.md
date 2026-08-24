# Contribuer à jeedomSmartExport

Merci de l'intérêt porté au projet. Il est né d'un besoin personnel — sauvegarder une
installation Jeedom **et** pouvoir en expliquer le fonctionnement des années plus tard —
et il est publié parce que ce besoin n'a rien de particulier.

Toutes les contributions sont bienvenues : correction, plugin non couvert, matériel
différent du mien, ou simplement un rapport de ce qui s'est mal passé chez vous. Le
projet n'a été éprouvé que sur **une** installation ; le premier service à lui rendre est
de le confronter à une autre.

## Avant d'ouvrir une issue

Un rapport utile décrit l'installation, parce que la plupart des surprises viennent de là :

- version de Jeedom, système hôte (Raspberry Pi, VM, Docker) ;
- plugins concernés et leur version — surtout `zwavejs` et `z2m` ;
- la sortie de `python jeedom_smart_export.py probe`, qui résume la topologie détectée
  sans rien exposer de sensible ;
- ce que vous attendiez, ce qui s'est produit.

**Ne joignez jamais `config.yaml`, un fichier de `secrets/`, ni un export brut.** Ils
contiennent vos identifiants, vos clés radio et la description de votre logement. Si un
extrait d'export est nécessaire, retirez-en les valeurs à la main.

## Mettre en place l'environnement

```bash
git clone https://github.com/fgallnii/jeedomSmartExport.git
cd jeedomSmartExport
python -m venv .venv
source .venv/bin/activate          # Windows : .venv\Scripts\activate
pip install -r requirements.txt
cp config.example.yaml config.yaml # puis renseigner, et laisser en 0600
```

Python 3.9 ou plus récent. Aucune dépendance supplémentaire n'est requise pour
travailler sur l'analyse ou la rédaction par modèle local ; le paquet `anthropic` ne sert
qu'aux fournisseurs `anthropic` et `bedrock` (`requirements-anthropic.txt`).

**Contribuer sans installation Jeedom, c'est possible** pour tout ce qui touche à
l'analyse : `analyse` ne parle pas au serveur, elle relit les `raw/` d'un export déjà
produit. Demandez dans une issue et un export anonymisé pourra servir de support.

## Les quatre invariants

Avant toute modification structurante, lire la section **Invariants** de
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Quatre règles dont la violation **ne
provoque aucune erreur visible** : le programme continue et produit un résultat
plausible. Trois d'entre elles ont déjà été enfreintes ici. En résumé, sans remplacer
leur lecture :

1. **Ordre déterministe de tout ce qui entre dans un prompt.** Parcourir un `set` change
   le texte d'un processus à l'autre et le cache ne resservira plus jamais rien, sans que
   rien ne le signale. Trier à l'émission.
2. **Préfixe du modèle strictement stable** — aucun horodatage, aucune valeur de capteur.
3. **Toute écriture dans un export passe par `run.write_text` / `write_json` /
   `write_bytes` / `record_dir`.** Un `open()` direct contourne le masquage et le
   manifeste : le secret fuit en silence.
4. **Une étape signale son échec en levant une exception.** Une étape qui avale son
   erreur fait passer un export incomplet pour un export réussi.

Lire aussi [docs/PROTOCOLES.md](docs/PROTOCOLES.md) avant de toucher à un accès aux
sources : il consigne des comportements contre-intuitifs vérifiés sur une installation
réelle, qui ne se devinent pas.

## Conventions de code

- **Commentaires, docstrings et documentation en français**, comme le reste du code. Les
  noms de symboles suivent le domaine, aussi en français (`redaction`, `equipements`).
- Un commentaire explique **pourquoi**, pas ce que le code dit déjà. Beaucoup de
  comportements ici sont contre-intuitifs parce que la source l'est ; c'est cela qui
  mérite d'être écrit.
- **Pas de dépendance nouvelle sans raison forte.** L'existant : paramiko, PyYAML,
  requests, paho-mqtt, python-socketio, plus anthropic en option.
- Pas de framework, pas de couche d'abstraction ajoutée par anticipation.
- Ajouter une étape : suivre la section « Ajouter une étape » de
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Vérifier une modification

Il n'y a pas de suite de tests unitaires : **un export complet est le test
d'intégration.** Ce qui se vérifie sans serveur :

```bash
python -m py_compile jeedom_smart_export.py exporter/*.py   # syntaxe
python jeedom_smart_export.py analyse                      # analyse hors ligne
```

Selon ce que vous touchez :

| Modification | Contrôle attendu |
|---|---|
| masquage (`redact.py`) | procédure de [docs/SECURITE.md](docs/SECURITE.md) : aucun secret dans les documents produits |
| prompts, faits, graphe | le contrôle de déterminisme de [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — trois exécutions, trois empreintes identiques |
| rédaction assistée | `--simuler` d'abord, puis `--enrichir --limite 3` ; jamais la passe complète pour un essai |
| dump SQL | méthode de [docs/DEPANNAGE.md](docs/DEPANNAGE.md) — un comptage naïf de lignes est trompeur, `mysqldump` écrit les tuples après l'`INSERT` |
| accès réseau | `nc -z`, jamais `ping` : ICMP est filtré sur certaines installations |
| `docs/index.html` | rendu vérifié au navigateur, et fond répercuté dans le Markdown correspondant |

La documentation Markdown et `docs/index.html` se doublent : **toute modification de fond
doit être portée des deux côtés.** Vérifier le rendu plutôt que le supposer :

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless \
  --window-size=1280,7000 --screenshot=/tmp/rendu.png "file://$PWD/docs/index.html"
```

## Ce qui coûte de l'argent

`analyse --enrichir` avec un fournisseur distant consomme des jetons. Toujours
`--simuler` d'abord — qui chiffre la dépense sans appeler — puis `--enrichir --limite 3`
pour juger de la qualité avant la totalité. Pour développer, préférez un **modèle local**
(`--fournisseur ollama`) : rien ne sort de la machine et rien n'est facturé. Voir
[docs/LLM-LOCAL.md](docs/LLM-LOCAL.md).

Le cache disque sous `.cache/llm` évite de payer deux fois ; ne pas le vider sans raison.
Attention : **toucher à la consigne invalide tout le cache**, y compris la compréhension
d'ensemble, puisqu'elle entre dans le préfixe des appels par élément. Pour itérer sur la
formulation d'un seul type de fiche, modifier plutôt la description du champ dans le
schéma — elle ne pèse que sur les appels de ce type.

## Matériel réel

Deux points où le code touche à des objets physiques, et où les garde-fous existants ne
doivent pas être contournés :

- **Sauvegarde NVM Z-Wave** : la déclencher rend la radio indisponible quelques secondes.
  C'est la politique `zwave_js_ui.nvm_backup` qui décide.
- **Images NVM** : une seule commande est autorisée, `nvm2json`, qui lit un fichier et en
  écrit un autre sans jamais toucher au contrôleur. `json2nvm`, `convert` et toute
  restauration écrivent : elles n'ont pas leur place dans un outil de sauvegarde et ne
  seront pas intégrées.

Plus généralement, l'outil **n'écrit rien sur le serveur Jeedom**. Une contribution qui
romprait cette propriété sera discutée avant tout code.

## Proposer une pull request

1. Une branche par sujet, depuis `main`.
2. Des commits lisibles, au présent, en français : « corrige le masquage des jetons
   base64 dans les scénarios ».
3. Décrire dans la PR **ce qui a été vérifié et comment**, avec la sortie utile. Sur ce
   projet, « ça marche chez moi » est une information précieuse mais insuffisante : la
   plupart des défauts sont silencieux.
4. Mettre à jour `CHANGELOG.md`, et `exporter/__init__.py:__version__` s'il y a lieu —
   cette valeur est écrite dans le `MANIFEST.json` de chaque export et en constitue la
   provenance.
5. Répercuter la documentation concernée, des deux côtés (Markdown et `index.html`).

Les contributions sont acceptées sous la licence du projet, [MIT](LICENSE).

## Signaler une vulnérabilité

Pas par une issue publique : voir [SECURITY.md](SECURITY.md).

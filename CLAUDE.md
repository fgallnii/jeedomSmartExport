# Notes pour Claude Code

## Ce qu'est ce projet

Outil de sauvegarde et de documentation d'une installation Jeedom. Python 3,
sans framework. Point d'entrée `jeedom_smart_export.py`, modules dans `exporter/`.
Lire la section **Invariants** de [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) avant
toute modification structurante — quatre règles dont la violation ne produit aucune
erreur visible — et [docs/PROTOCOLES.md](docs/PROTOCOLES.md) avant de toucher à un
accès aux sources : il consigne des comportements contre-intuitifs vérifiés sur
l'installation réelle. [docs/FONCTIONNEL.md](docs/FONCTIONNEL.md) donne le vocabulaire
et ce que chaque sortie est censée répondre ; [docs/README.md](docs/README.md) indexe
l'ensemble.

Projet **libre sous licence MIT** publié sur `github.com/fgallnii/jeedomSmartExport`.
Les attentes faites aux contributions sont dans [CONTRIBUTING.md](CONTRIBUTING.md) : s'y
tenir, et le mettre à jour si une règle change. Ne jamais proposer de joindre `config.yaml`,
un fichier de `secrets/` ou un export brut à une issue, une PR ou un rapport.

Tenir `exporter/__init__.py:__version__` aligné sur `CHANGELOG.md` : cette valeur est
écrite dans le `MANIFEST.json` de chaque export et en constitue la provenance.

## Environnement

```bash
.venv/bin/python jeedom_smart_export.py probe            # découverte, sans effet de bord
.venv/bin/python jeedom_smart_export.py export           # export complet, ~30 s
.venv/bin/python jeedom_smart_export.py export --only zwave
.venv/bin/python jeedom_smart_export.py analyse          # analyse croisée, hors ligne
```

**`--enrichir` dépense l'argent de l'utilisateur.** Ne jamais le lancer sans accord
explicite. Toujours proposer `--simuler` d'abord, qui chiffre sans appeler, puis
`--enrichir --limite 3` pour juger de la qualité avant la totalité. Le cache disque
sous `.cache/llm` évite de payer deux fois : ne pas le vider sans raison. Une rédaction
jugée inutilisable n'y entre pas, donc une relance la retente d'elle-même — inutile
d'aller supprimer un fichier à la main.

Toucher à `CONSIGNE` invalide **tout** le cache, y compris la compréhension globale,
puisque la consigne fait partie du préfixe et que la compréhension entre ensuite dans
le préfixe des appels par élément. Une retouche de consigne coûte donc une passe
complète, pas seulement les fiches concernées. Pour itérer sur la formulation d'un
seul type de fiche, modifier plutôt la description du champ dans le schéma : elle ne
pèse que sur les appels de ce type — et c'est de toute façon la position où un petit
modèle obéit le mieux, la consigne globale étant à onze mille jetons de distance.

**Tout ce qui entre dans un prompt doit avoir un ordre déterministe.** Python randomise
le hachage des chaînes à chaque démarrage : parcourir un `set` produit un texte différent
à chaque processus. Les dossiers de faits servant de clé de cache, une seule itération
non triée suffit à ce que le cache ne resserve jamais rien — le défaut est passé inaperçu
pendant deux passes complètes de trois heures, parce que rien ne le signale : ça marche,
c'est juste toujours recalculé. Trier à l'émission, et vérifier avant de livrer :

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

Le préfixe envoyé au modèle doit rester **strictement stable** — aucun horodatage,
aucune valeur de capteur — sinon la mise en cache côté API cesse de fonctionner et
le coût est multiplié par dix. Même exigence avec `llm.provider: ollama`, où c'est le
cache de contexte local qui en dépend : le préfixe stable ramène l'ingestion de 114 s
à 3 s, à condition que `keep_alive` garde le modèle chargé entre les appels.

`analyse` ne touche pas au serveur : elle relit les `raw/` d'un export. Si une
donnée lui manque, c'est l'export statique qu'il faut compléter, pas l'analyse
qu'il faut brancher sur le réseau.

Le venv est en place ; `config.yaml` contient les identifiants réels et ne doit
jamais être réécrit en bloc — **le remplacer section par section a déjà effacé un
mot de passe irrécupérable**. Éditer une clé à la fois.

## La page de synthèse

`docs/index.html` est une page HTML autonome (squelette complet, polices Google avec
repli, sélecteur de thème en trente lignes de JavaScript, aucune autre dépendance).
Elle double la documentation Markdown pour la lecture au navigateur : toute
modification de fond doit être répercutée des deux côtés. Vérifier le rendu plutôt
que le supposer :

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless \
  --window-size=1280,7000 --screenshot=/tmp/rendu.png "file://$PWD/docs/index.html"
```

## Règles de contribution

- toute écriture dans un export passe par `run.write_text` / `write_json` /
  `write_bytes` / `record_dir`, sinon le masquage et le manifeste sont contournés ;
- une étape signale un échec en levant une exception : elle sera captée et
  journalisée, les autres étapes continueront ;
- commentaires et documentation en français, comme le reste du code ;
- pas de dépendance nouvelle sans raison forte ; l'existant est paramiko, PyYAML,
  requests, paho-mqtt, python-socketio — plus `anthropic`, **optionnel** et isolé dans
  `requirements-anthropic.txt` : le chemin Ollama ne doit jamais en dépendre, ce qui
  se vérifie en bloquant son import ;
- documentation d'accueil à tenir à jour avec le code : [CONTRIBUTING.md](CONTRIBUTING.md),
  [SECURITY.md](SECURITY.md), [docs/LLM-LOCAL.md](docs/LLM-LOCAL.md) pour le modèle local.

## Vérifier une modification

Un export complet est le test d'intégration. Après une modification du masquage,
contrôler qu'aucun secret ne fuit dans les documents produits — la procédure est
dans [docs/SECURITE.md](docs/SECURITE.md).

Ne pas se fier à un comptage naïf pour valider un dump SQL : `mysqldump` écrit les
tuples sur les lignes suivant l'instruction `INSERT`. La méthode correcte est dans
[docs/DEPANNAGE.md](docs/DEPANNAGE.md).

## Accès à l'installation

Le Jeedom n'est joignable que VPN monté, et **ICMP est filtré** : tester avec
`nc -z`, jamais avec `ping`. Détails dans [docs/DEPANNAGE.md](docs/DEPANNAGE.md).

**Sur les images NVM, une seule commande est autorisée : `nvm2json`.** Elle lit un
fichier et en écrit un autre, sans jamais toucher au contrôleur — c'est ce qui rend la
validation sans risque. `json2nvm`, `convert` et toute restauration écrivent : elles
n'ont pas leur place dans un outil de sauvegarde et ne doivent pas y être introduites.

Déclencher une sauvegarde NVM agit sur du matériel réel et rend la radio Z-Wave
indisponible quelques secondes. C'est la politique `zwave_js_ui.nvm_backup` qui
décide ; ne pas la contourner pour tester.

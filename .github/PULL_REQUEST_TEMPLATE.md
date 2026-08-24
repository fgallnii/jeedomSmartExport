# Résumé

<!-- Ce que change cette PR, et pourquoi. Lier l'issue s'il y en a une : « Corrige #12 ». -->

## Ce qui a été vérifié, et comment

<!--
Sur ce projet, la plupart des défauts sont silencieux : le programme continue et produit
un résultat plausible. « Ça marche chez moi » est donc une information précieuse mais
insuffisante — dites ce que vous avez mesuré, avec la sortie utile.

⚠️ Aucune donnée réelle dans la PR : ni identifiants, ni clés radio, ni noms
d'équipements de votre logement.
-->

- [ ] `python -m py_compile jeedom_smart_export.py exporter/*.py`
- [ ] `python jeedom_smart_export.py analyse` (hors ligne, sur un export existant)
- [ ] Export complet, si un accès Jeedom était disponible

Selon ce qui est touché — cocher ce qui s'applique, voir
[CONTRIBUTING.md](../CONTRIBUTING.md#vérifier-une-modification) :

- [ ] **masquage** : procédure de `docs/SECURITE.md`, aucun secret dans les documents produits
- [ ] **prompts / faits / graphe** : contrôle de déterminisme — trois exécutions, trois empreintes identiques
- [ ] **rédaction assistée** : `--simuler`, puis `--enrichir --limite 3`
- [ ] **dump SQL** : méthode de `docs/DEPANNAGE.md` (un comptage naïf de lignes est trompeur)
- [ ] **documentation** : fond répercuté **des deux côtés**, Markdown et `docs/index.html`, rendu vérifié

## Invariants

J'ai lu la section « Invariants » de [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md) et
cette PR :

- [ ] n'introduit aucun parcours non déterministe de ce qui entre dans un prompt ;
- [ ] ne glisse aucune donnée volatile dans le préfixe envoyé au modèle ;
- [ ] n'écrit dans un export que par `run.write_text` / `write_json` / `write_bytes` / `record_dir` ;
- [ ] fait échouer une étape par une exception, jamais par un retour silencieux ;
- [ ] n'écrit rien sur le serveur Jeedom.

## Intendance

- [ ] `CHANGELOG.md` mis à jour
- [ ] `exporter/__init__.py:__version__` aligné, s'il y a lieu
- [ ] Aucune dépendance nouvelle — ou justifiée ci-dessous

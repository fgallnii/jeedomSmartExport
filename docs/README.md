# Documentation

Huit documents, deux registres. Le [README](../README.md) à la racine suffit pour
installer et lancer ; ce dossier est la référence.

## Registre fonctionnel — ce que l'outil produit

| Document | Contenu |
|---|---|
| [FONCTIONNEL.md](FONCTIONNEL.md) | le problème traité, les trois usages, le vocabulaire, l'architecture en couches, les dépendances typées, ce que répond chaque fiche |
| [SORTIE.md](SORTIE.md) | description fichier par fichier de ce qu'un export contient |
| [index.html](index.html) | la même matière consultable au navigateur, page autonome à ouvrir depuis le disque |
| [jeedomSmartExport-presentation.pdf](jeedomSmartExport-presentation.pdf) | cinq pages à faire circuler, sans prérequis technique |

## Registre technique — comment il le produit

| Document | Contenu |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | modules, flux d'un export, invariants, objets centraux, ajout d'une étape, choix techniques et leurs raisons |
| [PROTOCOLES.md](PROTOCOLES.md) | fonctionnement **réel** des interfaces — Jeedom, Zwave-JS-UI, Zigbee2MQTT, SQL, LLM — et les comportements contre-intuitifs vérifiés sur l'installation |
| [CONFIGURATION.md](CONFIGURATION.md) | référence de toutes les clés de `config.yaml` |
| [LLM-LOCAL.md](LLM-LOCAL.md) | guide pas à pas de la rédaction par modèle local : installation d'Ollama, essai, réglages, lecture du résultat, pannes |
| [SECURITE.md](SECURITE.md) | masquage, zones laissées en clair, ce qui sort du réseau, procédures de vérification |
| [DEPANNAGE.md](DEPANNAGE.md) | symptômes rencontrés en conditions réelles et leurs causes |

## Par où commencer

**Je découvre l'outil.** [FONCTIONNEL.md](FONCTIONNEL.md) puis
[SORTIE.md](SORTIE.md) : ce que ça fait, ce que ça produit. Le
[README](../README.md) pour l'installation.

**Je dois lire un export.** [SORTIE.md](SORTIE.md) pour l'arborescence, la section
« Deux niveaux de rédaction » de [FONCTIONNEL.md](FONCTIONNEL.md) pour savoir à quoi se
fier dans une fiche.

**Je configure ou j'exploite.** [CONFIGURATION.md](CONFIGURATION.md) d'abord, puis
[DEPANNAGE.md](DEPANNAGE.md) quand ça résiste. Les deux pièges les plus coûteux : `ICMP
est filtré` sur l'installation de référence — tester avec `nc -z`, jamais `ping` — et un
modèle local qui fait swapper la machine.

**Je vais modifier le code.** [ARCHITECTURE.md](ARCHITECTURE.md) en entier, en
particulier la section « Invariants » : trois règles dont la violation ne provoque aucune
erreur visible. Puis [PROTOCOLES.md](PROTOCOLES.md) avant de toucher à un accès aux
sources — il consigne ce qui ne se devine pas.

**Je veux la documentation rédigée sans rien envoyer dehors.**
[LLM-LOCAL.md](LLM-LOCAL.md) de bout en bout : c'est un chemin, d'Ollama non installé
jusqu'à la passe complète. Rien ne sort de la machine, rien n'est facturé.

**J'audite la confidentialité.** [SECURITE.md](SECURITE.md), et la section « Ce qui sort
du réseau » en premier. Avec un modèle local, la réponse est : rien.

# Rédiger la documentation avec un modèle local

Ce guide est un **chemin** : de rien d'installé jusqu'à une documentation fonctionnelle
rédigée entièrement sur votre machine, sans qu'aucune donnée n'en sorte et sans rien
payer. La référence exhaustive des clés de configuration est dans
[CONFIGURATION.md](CONFIGURATION.md#modèle-local-avec-ollama) ; ici, on avance étape par
étape et on explique les décisions.

## Pourquoi local

L'analyse déterministe — dépendances, rôles déduits, points d'attention — ne demande
aucun modèle et ne fait aucune requête. Le modèle n'intervient que pour **mettre les
faits en mots** : dire à quoi sert un équipement, ce que fait un scénario.

Or ces faits décrivent votre logement : les pièces, les présences, les heures de lever.
Un modèle local répond exactement à cette gêne : `llm.provider: ollama` n'envoie
**rien** à l'extérieur, ne coûte **rien**, et fonctionne sans compte ni clé d'API. La
contrepartie est le temps de génération, et une prose plus générique qu'avec un grand
modèle. Pour documenter une installation domestique, c'est le bon compromis — et c'est le
mode avec lequel la rédaction a été éprouvée de bout en bout ici.

## Ce qu'il faut

| | Minimum | Confortable |
|---|---|---|
| Mémoire | 16 Go | 24 Go et plus |
| Disque | ~5 Go pour le modèle | |
| Le reste | rien : ni compte, ni clé, ni carte bancaire | |

Un GPU n'est pas nécessaire. Sur Apple Silicon, la mémoire unifiée fait le travail ; les
ordres de grandeur ci-dessous sont mesurés sur un M1 16 Go.

Il faut aussi **un export déjà produit** : la rédaction relit un export, elle ne
contacte pas le serveur. Si vous n'en avez pas encore, voir le
[README](../README.md#utilisation).

## 1. Installer Ollama et le modèle

```bash
# macOS
brew install ollama && ollama serve
# Linux
curl -fsSL https://ollama.com/install.sh | sh && systemctl start ollama

ollama pull qwen2.5:7b      # ~4,7 Go, quantifié Q4_K_M
```

Vérifier qu'il répond avant d'aller plus loin — c'est la panne la plus fréquente, et la
plus vite écartée :

```bash
curl -s http://localhost:11434/api/tags | head -c 200
```

Une liste JSON contenant `qwen2.5:7b` : c'est bon. Une erreur de connexion : `ollama
serve` n'est pas lancé.

### Pourquoi ce modèle

`qwen2.5:7b` est le défaut parce qu'il tient en mémoire avec une fenêtre de contexte
utilisable et qu'il suit correctement une consigne de sortie structurée. Un 14B double
les durées et ne tient plus confortablement avec le contexte. Un modèle plus petit
(3B) décroche sur la consigne et produit des fiches à jeter. Vous pouvez en essayer
d'autres avec `llm.model`, mais commencez par celui-là pour avoir une référence.

## 2. Un essai à trois fiches

Ne lancez pas la passe complète en premier. Jugez la qualité sur trois éléments, ce qui
prend quelques minutes :

```bash
python jeedom_smart_export.py analyse --enrichir --fournisseur ollama --limite 3
```

`--fournisseur ollama` dispense d'éditer `config.yaml` pour un essai, et substitue
`qwen2.5:7b` au modèle Claude par défaut.

Le premier appel est lent — une à deux minutes — et **ce n'est pas une anomalie** : il
paie l'ingestion complète du préfixe, plus la passe globale qui écrit la compréhension
d'ensemble. Les suivants tombent à 60–80 s.

Puis lisez le résultat. Trois fichiers à ouvrir :

- `export/latest/00-systeme/comprehension.md` — ce que le modèle a compris de
  l'installation dans son ensemble ; s'il se trompe ici, tout le reste en héritera ;
- une fiche d'équipement dans `export/latest/02-equipements/` ;
- une fiche de scénario dans `export/latest/03-scenarios/`.

## 3. Régler avant la passe complète

Si l'essai vous convient, deux réglages décident de la suite. Les mettre dans
`config.yaml` :

```yaml
llm:
  provider: ollama
  model: qwen2.5:7b
  base_url: http://localhost:11434   # défaut
  num_ctx: 24576
  keep_alive: 30m
```

**`keep_alive` conditionne toute la vitesse.** Ollama garde en cache le contexte déjà
ingéré tant que le modèle reste chargé et que le préfixe du prompt est identique. Ce
préfixe — consigne, inventaire, compréhension d'ensemble — pèse environ 11 000 jetons :
l'ingérer coûte 114 s la première fois, puis 3 à 5 s. Si le modèle est déchargé entre
deux appels, **chaque fiche repaie les 114 s**, et une passe de trois heures devient une
passe de dix. Donner au moins la durée de la passe.

**`num_ctx` doit couvrir préfixe + faits + réponse.** Au-delà, Ollama tronque le début du
prompt sans rien signaler — l'outil détecte la saturation et l'écrit dans le journal. Le
calcul sur l'installation de référence : préfixe 13 400 jetons, faits d'un gros scénario
2 800, réponse jusqu'à 1 600, soit 17 800. Le défaut de 24 576 laisse un quart de marge.

> **Ne pas monter `num_ctx` « pour être tranquille ».** Le cache d'attention est alloué
> d'avance : environ 1 Go par 16 000 jetons, en plus des 4,7 Go du modèle. Sur une
> machine de 16 Go, une fenêtre de 32 768 jetons a suffi à faire swapper — et la
> génération s'effondre alors bien plus sûrement qu'avec une fenêtre juste : la même
> passe est passée de deux minutes à plus de quinze.

## 4. La passe complète

Machine au repos, et de préférence quand vous n'en avez pas besoin :

```bash
python jeedom_smart_export.py analyse --enrichir
```

Ordre de grandeur pour 270 éléments sur un M1 16 Go, la génération plafonnant à
~9 jetons/s : **environ 3 à 5 heures**, 0 $. Vérifier avec `vm_stat` (macOS) ou `free -h`
(Linux) que la mémoire libre reste confortable.

Rien n'est perdu si vous interrompez : chaque réponse est mise en cache sur disque au fur
et à mesure, indexée par les faits envoyés. Relancer reprend là où vous en étiez, et
relancer sur un export inchangé ne recalcule rien.

## Lire le résultat sans se tromper

Trois niveaux coexistent dans une fiche, et il faut savoir auquel on se fie. Par ordre de
priorité :

1. **`intentions.yaml`** — ce que vous avez écrit à la main. Prioritaire sur tout le
   reste, et le seul niveau qui puisse exprimer une intention que rien ne permet de
   deviner (« ce virtuel existe pour contourner un bug du plugin »). Le fichier est
   pré-amorcé par la commande : il suffit de le compléter.
2. **La rédaction du modèle** — des faits établis, mis en mots. Le modèle ne reçoit que
   ce que l'analyse statique a établi, avec la consigne de ne rien inventer d'autre.
3. **Le rôle déduit** — quatre signaux convergents, restitué avec ses indices et un
   niveau de confiance. C'est ce qui subsiste sans aucun modèle.

Voir la section « Deux niveaux de rédaction » de [FONCTIONNEL.md](FONCTIONNEL.md).

### Les travers du 7B

Trois défauts connus, que l'outil corrige sans les effacer complètement. Les reconnaître
évite de les prendre pour des faits :

- il **répète** volontiers la même phrase d'un champ à l'autre — `dedoublonner()` la
  retire ;
- il glisse vers le **récit du code** plutôt que vers sa finalité (« ce scénario compare
  deux variables » au lieu de « il coupe le chauffage quand une fenêtre s'ouvre ») ;
- il conclut parfois de l'absence d'une information qu'un élément est **inutilisé**. Le
  paquet de faits lui donne désormais la portée réelle de chaque variable écrite,
  précisément pour lui ôter ce réflexe.

Une fiche manifestement dégénérée est **écartée** plutôt qu'écrite : l'élément conserve
alors son rôle déduit, et le journal le signale. Elle n'entre pas au cache, donc une
relance la retente d'elle-même.

## Quand ça résiste

| Symptôme | Cause probable |
|---|---|
| « connexion refusée » sur `localhost:11434` | `ollama serve` n'est pas lancé |
| chaque fiche prend deux minutes et plus | `keep_alive` trop court, ou modèle déchargé entre les appels |
| la machine swappe, tout s'effondre | `num_ctx` trop grand pour la mémoire — le baisser, ne pas le monter |
| saturation de contexte dans le journal | `num_ctx` trop petit pour un gros scénario |
| prose répétitive ou hors sujet | travers connus du 7B, voir ci-dessus |
| le cache ne resert jamais rien | un ordre non déterministe s'est glissé dans les faits : voir l'invariant 1 de [ARCHITECTURE.md](ARCHITECTURE.md#invariants) |

Le cache disque est **partagé entre fournisseurs**. On peut donc faire une passe locale
complète, lire le résultat, puis ne reprendre qu'une poignée de fiches avec un modèle
plus fort en supprimant leurs seules entrées de cache — sans repayer le reste.

## Faire tourner le modèle sur une autre machine

Si votre poste est trop juste et qu'une autre machine du réseau est plus dotée, lancez
Ollama là-bas et pointez-la :

```yaml
llm:
  provider: ollama
  base_url: http://192.0.2.10:11434
```

Côté serveur, Ollama n'écoute que sur `localhost` par défaut : il faut
`OLLAMA_HOST=0.0.0.0 ollama serve`. Les faits transitent alors en clair sur votre réseau
local — acceptable chez soi, à éviter sur un réseau partagé.

# Documentation fonctionnelle

Ce document décrit **ce que l'outil produit et à quoi cela sert**, sans entrer dans son
implémentation. Pour le comment, voir [ARCHITECTURE.md](ARCHITECTURE.md) et
[PROTOCOLES.md](PROTOCOLES.md).

## Le problème

Une installation domotique de plusieurs années finit par contenir des décisions que
personne ne se rappelle avoir prises. Sur l'installation de référence : 198 équipements,
2 374 commandes, 72 scénarios, 20 variables globales, et **1 188 dépendances** entre
tout cela. Trois savoirs distincts s'y perdent :

- **le savoir matériel** — quel module est où, sur quel réseau, avec quels paramètres.
  Une clé Z-Wave qui grille emporte l'appariement de 49 nœuds ;
- **le savoir fonctionnel** — pourquoi ce scénario existe, quelle règle il applique, ce
  qui casse s'il disparaît. Jeedom ne stocke que du code, pas d'intention ;
- **le savoir de câblage** — quel équipement virtuel agrège lesquels, quelle variable
  relie deux scénarios sans lien apparent.

Une sauvegarde classique préserve le premier et **perd les deux autres** : elle restitue
un état, pas une compréhension. C'est ce que cet outil ajoute.

## Les trois usages

| Usage | Ce qui est mobilisé | Ce que ça permet |
|---|---|---|
| **Restaurer** | dumps SQL, archive du filesystem, images NVM Z-Wave, sauvegarde du coordinateur Zigbee, configuration des plugins | remonter l'installation après une panne matérielle, y compris le réappariement radio |
| **Comprendre** | fiches par équipement, scénario, pièce et variable, graphe de dépendances, points d'attention | répondre à « à quoi sert ce truc », auditer, reprendre une installation dont on a perdu le fil |
| **Reprovisionner ailleurs** | guide de reconstruction, inventaire, rôles déduits, chaînes fonctionnelles | recréer le même fonctionnel sur une autre solution — Home Assistant, Jeedom neuf — sans repartir de zéro |

Le troisième usage est celui qui commande la forme de la sortie : du Markdown navigable
par un humain **et** lisible par un modèle de langage, avec des identifiants toujours
accompagnés de leur nom lisible.

## Le vocabulaire

Celui de Jeedom, conservé tel quel pour que la documentation reste raccordable à
l'interface d'origine.

| Terme | Ce que c'est | Volume de référence |
|---|---|---|
| **Objet** | une pièce ou un regroupement de pièces, hiérarchisé | 22 |
| **Équipement** | un appareil ou une abstraction logicielle, rattaché à un objet | 198 |
| **Commande** | une action (`action`) ou une mesure (`info`) portée par un équipement | 2 374 |
| **Scénario** | une logique déclenchée par un horaire, un événement ou un appel | 72 |
| **Variable** | une valeur globale, hors équipement, partagée entre scénarios | 20 |
| **Interaction** | une commande vocale ou textuelle rattachée à une commande | 0 ici |
| **Plugin** | l'extension qui fournit un type d'équipement | 37 + le cœur |

Un point mérite d'être su : **un « équipement » Jeedom n'est pas forcément un appareil**.
C'est le principal obstacle à la lecture d'une installation mûre, et la raison de la
section suivante.

## L'architecture en couches

L'outil calcule pour chaque équipement une **profondeur d'abstraction** : la distance qui
le sépare du matériel. Sur l'installation de référence, la répartition est éloquente :

| Profondeur | Équipements | Nature |
|---|---|---|
| 0 | 121 | matériel réel — modules Z-Wave, Zigbee, sondes |
| 1 | 48 | reflet fonctionnel d'un module, ou virtuel de premier rang |
| 2 | 17 | agrégat de pièce |
| 3 | 6 | agrégat de zone ou d'étage |
| 4 à 7 | 6 | agrégats d'agrégats, jusqu'à sept niveaux |

Autrement dit : **un peu moins de 40 % des « équipements » n'existent pas
physiquement**. Ils portent le fonctionnel. Une reconstruction qui ne recréerait que les
121 modules matériels obtiendrait une installation muette — les capteurs remonteraient
des valeurs que rien n'agrégerait, et aucun scénario ne trouverait ses entrées.

Cette profondeur est **déduite**, pas déclarée : Jeedom ne renseigne `generic_type` que
sur une minorité d'équipements. Elle s'appuie sur le plugin, le matériel associé, les
dépendances entrantes et le nommage, et chaque fiche indique son niveau de confiance.

### Deux axes qu'il ne faut pas confondre

La profondeur ci-dessus mesure une **distance au matériel**. Les fiches portent en plus
un **étage**, qui qualifie la *nature* de l'équipement — ce sont deux classements
différents du même parc, et leurs totaux ne se recoupent pas :

| Étage | Équipements | Nature |
|---|---|---|
| matériel | 89 | module radio, source primaire des mesures |
| abstraction | 48 | reflet fonctionnel d'un module, isole la logique du matériel |
| agrégat | 29 | regroupe plusieurs équipements en indicateur de pièce ou de zone |
| service | 23 | passerelle ou service réseau |
| virtuel autonome | 9 | état interne sans source matérielle |

L'écart entre les 121 équipements de profondeur 0 et les 89 d'étage « matériel » n'est
pas une incohérence, et se décompose exactement : **89 matériels + 23 services +
9 virtuels autonomes = 121**. Un service réseau ou un état interne n'a pas de dépendance
entrante, donc une profondeur nulle, sans être pour autant un module radio.

## Les dépendances typées

Le graphe ne relie pas seulement A à B, il dit **comment**. Dix relations, avec leur
volume réel :

| Relation | Volume | Sens |
|---|---|---|
| `calcul` | 451 | une commande virtuelle calcule sa valeur à partir d'une autre |
| `lit` | 237 | un scénario lit une commande ou une variable |
| `reflet` | 189 | une commande recopie la valeur d'une autre |
| `agit` | 158 | un scénario actionne une commande |
| `declencheur` | 76 | un changement de valeur déclenche un scénario |
| `ecrit` | 30 | un scénario écrit une variable |
| `configuration` | 17 | une référence trouvée dans la configuration d'un équipement |
| `lance` | 10 | un scénario appelle un autre scénario |
| `surveille` | 10 | un écouteur guette une commande |
| `affiche` | 10 | un plan ou une vue affiche un élément |

C'est cette typologie qui permet de répondre à « que casse-t-on en supprimant ceci » :
perdre une source de `calcul` éteint silencieusement un agrégat, perdre un
`declencheur` arrête une automatisation sans rien signaler.

## Les points d'attention

L'analyse relève ce qui ne se tient pas. Sur l'installation de référence, **43 constats**
répartis en six familles :

| Famille | Nombre | Ce que ça veut dire |
|---|---|---|
| `equipement_orphelin` | 25 | rien ne le lit, rien ne l'actionne — candidat au ménage, ou oubli |
| `reference_dynamique` | 6 | une référence construite à l'exécution, que l'analyse statique ne peut pas résoudre |
| `variable_orpheline` | 4 | écrite et jamais lue, ou l'inverse |
| `scenario_inactif` | 4 | désactivé mais conservé dans la configuration |
| `declencheur_non_resolu` | 3 | un déclencheur pointe vers une commande introuvable |
| `variable_inexistante` | 1 | une variable citée par un scénario n'existe pas |

Deux autres familles sont détectées mais absentes ici : `reference_ambigue` et
`equipement_desactive_utilise`.

Ces constats ne sont pas des erreurs à corriger d'office : un équipement orphelin peut
être un projet en cours. Ils indiquent **où regarder**.

## La convention de référence

Tout identifiant est accompagné de son nom lisible, dans les deux sens :

```
Mode, `#[Maison][Alarme Incendie][Mode]#`, `#1340#`
```

— le nom court, le chemin complet pièce/équipement/commande, puis l'identifiant
technique. Un humain lit la première partie, un outil la dernière, et la correspondance
survit à un renommage dans Jeedom comme à une relecture six mois plus tard.

## Ce que la documentation répond

Pour chaque équipement, sa fiche répond à :

- où est-il, sur quel réseau, avec quel matériel et quels paramètres ;
- à quoi sert-il — rôle déduit, avec ses indices et sa confiance ;
- **qui l'utilise**, nommément, et par quelle relation ;
- quelles finalités il alimente au bout de la chaîne ;
- ce qu'il faudrait refaire ailleurs pour obtenir la même fonction.

Pour chaque scénario : ce qu'il accomplit fonctionnellement, ce qui le déclenche, ce
dont il dépend, ce qui dépend de lui — **sans reproduire le code**, qui est exporté à
côté.

Pour chaque variable : qui l'écrit, qui la lit, ce qu'elle représente.

Et transversalement, dans `11-analyse/` : les chaînes fonctionnelles du capteur à
l'action, les points d'attention, le graphe complet en JSON, et un inventaire CSV.

## Deux niveaux de rédaction

Les fiches sont produites en deux temps, et la distinction importe pour savoir à quoi
se fier :

1. **le rôle déduit** — calculé, toujours présent, toujours exact quant aux faits. Il dit
   « énergie — LiXee ZLinky_TIC (confiance moyenne) » et rien de plus ;
2. **la rédaction assistée** — optionnelle (`analyse --enrichir`), un modèle de langage
   met en mots les faits établis par l'analyse, avec la consigne de n'affirmer que ce
   qu'ils portent. Elle nomme les scénarios consommateurs, explique la finalité,
   indique quoi reconstruire ailleurs.

Un troisième niveau prime sur les deux autres : **`intentions.yaml`**, où l'on écrit à la
main ce que la machine ne peut pas savoir — pourquoi un choix a été fait. C'est le seul
texte que l'outil ne produira jamais à votre place.

Ordre de priorité dans les fiches : `intentions.yaml`, puis la rédaction du modèle, puis
le rôle déduit.

## Ce que l'outil ne fait pas

Par construction, et non par manque de temps :

- **il n'écrit jamais sur l'installation.** Aucune restauration, aucune modification. La
  seule commande admise sur une image NVM est `nvm2json`, qui lit ;
- **il ne remplace pas une sauvegarde système.** Il rapatrie celle de Jeedom, il n'en
  refait pas une ;
- **il ne devine pas les intentions.** Un scénario dont la finalité n'est pas déductible
  des faits restera décrit par sa mécanique.

## Glossaire

| Terme de l'outil | Définition |
|---|---|
| **profondeur d'abstraction** | distance au matériel, de 0 (module réel) à 7 (agrégat d'agrégats) |
| **rôle déduit** | fonction inférée d'un équipement, avec ses indices et un niveau de confiance |
| **finalité** | consommateur terminal atteint en remontant les dépendances : scénario, écouteur, interface |
| **chaîne fonctionnelle** | trajet complet d'un capteur jusqu'à une action |
| **point d'attention** | incohérence relevée par l'analyse, à examiner sans préjuger |
| **paquet de faits** | ce qui est transmis au modèle pour une fiche : uniquement des faits établis |
| **fiche écartée** | rédaction jugée inutilisable, remplacée par le rôle déduit |

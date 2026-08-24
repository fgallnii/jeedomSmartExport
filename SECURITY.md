# Politique de sécurité

## Signaler une vulnérabilité

**N'ouvrez pas d'issue publique** pour une faille de sécurité.

Utilisez le formulaire privé de GitHub : onglet **Security** du dépôt →
**Report a vulnerability**
([lien direct](https://github.com/fgallnii/jeedomSmartExport/security/advisories/new)).
Le rapport n'est visible que du mainteneur.

Décrivez si possible la version (`exporter/__init__.py:__version__`, aussi inscrite dans
le `MANIFEST.json` de chaque export), le scénario d'exploitation, et l'impact. Ce projet
est maintenu sur du temps libre : comptez quelques jours pour une première réponse.

**N'incluez jamais de données réelles dans un rapport** — ni `config.yaml`, ni fichier de
`secrets/`, ni export brut. Décrivez la forme de la donnée qui fuit, pas la donnée.

## Ce que ce projet manipule

L'outil est un client de sauvegarde : il lit une installation domotique et écrit sur
votre machine. Il **n'écrit rien sur le serveur Jeedom**. Il manipule néanmoins des
données très sensibles, ce qui définit ce qui compte comme vulnérabilité ici :

- identifiants SSH, MySQL, API Jeedom, Zwave-JS-UI, MQTT ;
- clés de chiffrement du réseau Z-Wave et identité radio du coordinateur Zigbee — de quoi
  rejoindre ou usurper votre réseau domotique ;
- la description du logement : pièces, présence, habitudes déductibles des scénarios.

Sont donc particulièrement recherchés : un secret qui échappe au masquage et se retrouve
dans un document d'export, une donnée sensible transmise à un modèle distant alors qu'elle
devait être expurgée, ou un secret écrit hors des chemins prévus.

## Les deux garde-fous à connaître

`config.yaml` est le seul fichier contenant vos secrets. Il est exclu par `.gitignore` et
doit rester en `0600`. Les valeurs sensibles rencontrées pendant un export sont isolées
dans `secrets/`, également exclu.

Toute écriture dans un export passe par `run.write_text` / `write_json` / `write_bytes` /
`record_dir`, qui appliquent le masquage et tiennent le manifeste. Un `open()` direct
produit un fichier correct mais **non masqué** : c'est la voie la plus probable d'une
fuite, et c'est pourquoi c'est un invariant du projet.

Le détail — ce qui est masqué, ce qui reste volontairement en clair, ce qui sort du
réseau, et les procédures de vérification — est dans
[docs/SECURITE.md](docs/SECURITE.md).

## Confidentialité de l'analyse assistée

Avec `llm.provider: ollama`, **rien ne quitte la machine**. C'est le mode recommandé pour
une installation domestique, et celui avec lequel la rédaction a été éprouvée de bout en
bout : voir [docs/LLM-LOCAL.md](docs/LLM-LOCAL.md).

Avec un fournisseur distant, les dossiers de faits sont expurgés avant transmission
(valeurs `crypt:`, chaînes hexadécimales, blocs base64 de 24 caractères ou plus, numéros
de téléphone, plus vos règles `privacy`). Ce qui reste transmis, et ce qui demande votre
appréciation — les URLs de services tiers appelées par vos scénarios, par exemple, qui
peuvent être révélatrices en soi — est documenté dans
[docs/SECURITE.md](docs/SECURITE.md#ce-qui-reste-à-votre-appréciation).

## Versions supportées

Le projet n'a pas de branche de maintenance : les correctifs vont sur `main`. Utilisez la
dernière version.

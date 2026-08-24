"""Validation des sauvegardes NVM du contrôleur Z-Wave.

Une image NVM n'a de valeur que si elle est restaurable. Plutôt que de le supposer
d'après sa taille, on la fait analyser par la bibliothèque officielle de zwave-js
(`@zwave-js/nvmedit`), présente sur toute installation du plugin `zwavejs`.

**Aucun risque pour la clé en production.** La commande utilisée, `nvm2json`, lit un
fichier et en écrit un autre : son code ne contient aucune référence au port série,
au pilote Z-Wave ni à l'ouverture d'un périphérique — vérifié sur la version 15.24.0.
Le contrôleur n'est jamais sollicité. Seules `nvm2json` est appelée ; jamais
`json2nvm`, `convert` ni la moindre restauration.

Le JSON produit ne contient pas les clés de chiffrement : il porte la configuration
du contrôleur et la table des nœuds avec leurs voisins et leurs routes. Il est donc
conservé dans l'export, où il documente le maillage.
"""
from __future__ import annotations

import json
import shlex
from pathlib import Path

# Signature de page NVM3 de Silicon Labs, telle qu'elle apparaît en petit-boutien
SIGNATURE_NVM3 = b"\x9a\xb2"
CHEMINS_NVMEDIT = (
    "plugins/zwavejs/resources/zwave-js-ui/node_modules/@zwave-js/nvmedit/build/cjs/cli.js",
    "plugins/zwavejs/resources/zwave-js-ui/node_modules/@zwave-js/nvmedit/build/cli.js",
)


def signature_locale(chemin: Path) -> dict:
    """Identification du format à la lecture des premiers octets, sans dépendance.

    Sert de repli quand `nvmedit` ou Node ne sont pas disponibles : cela ne prouve
    pas qu'une image est restaurable, mais cela distingue déjà une image 700/800
    d'un dump 500 series, et détecte un fichier vide ou tronqué.
    """
    chemin = Path(chemin)
    octets = chemin.read_bytes()
    taille = len(octets)
    if taille == 0:
        return {"format_suppose": "vide", "octets": 0, "verdict": "fichier vide"}
    remplissage_ff = octets.count(0xFF) / taille
    if octets[2:4] == SIGNATURE_NVM3:
        format_suppose = "NVM3 (700/800 series)"
    elif taille >= 65536 and remplissage_ff > 0.5:
        format_suppose = "brut (500 series)"
    else:
        format_suppose = "inconnu"
    return {
        "format_suppose": format_suppose,
        "octets": taille,
        "part_ff": round(remplissage_ff * 100, 1),
        "part_00": round(octets.count(0) / taille * 100, 1),
        "valeurs_distinctes": len(set(octets)),
        "verdict": "structure plausible" if format_suppose != "inconnu"
                   else "format non reconnu",
    }


def trouver_outil(ssh, install: str) -> str | None:
    """Localise la CLI de `@zwave-js/nvmedit` sur le serveur."""
    if not ssh.which("node"):
        return None
    for relatif in CHEMINS_NVMEDIT:
        chemin = f"{install.rstrip('/')}/{relatif}"
        if ssh.exists(chemin, sudo=False) or ssh.exists(chemin):
            return chemin
    return None


def valider(ssh, outil: str, chemin_bin: str, log=print) -> dict:
    """Convertit une image en JSON pour vérifier qu'elle est lisible et complète.

    Retourne le résumé et le JSON complet, sans jamais écrire ailleurs que dans un
    fichier temporaire aussitôt supprimé.
    """
    nom = Path(chemin_bin).name
    temporaire = f"/tmp/jeedomsmartexport-nvm-{nom}.json"
    commande = (f"node {shlex.quote(outil)} nvm2json "
                f"--in {shlex.quote(chemin_bin)} --out {shlex.quote(temporaire)}")
    resultat = ssh.run(commande, sudo=True, timeout=120)
    contenu = ssh.read_text(temporaire) if resultat.ok else None
    ssh.run(f"rm -f {shlex.quote(temporaire)}", sudo=True)

    if not resultat.ok or not contenu:
        message = (resultat.err or resultat.out or "sortie vide").strip()[:200]
        log(f"⚠ {nom} : analyse impossible — {message}")
        return {"analysee": False, "erreur": message}

    try:
        donnees = json.loads(contenu)
    except ValueError as exc:
        return {"analysee": False, "erreur": f"JSON illisible : {exc}"}

    controleur = donnees.get("controller") or {}
    noeuds = donnees.get("nodes") or {}
    format_lu = str(donnees.get("format"))
    return {
        "analysee": True,
        "format": {"5": "NVM3 (700/800 series)", "500": "brut (500 series)"}.get(
            format_lu, f"format {format_lu}"),
        # Le format 500 nomme le champ `ownHomeId`, le format NVM3 `homeId`.
        "home_id": controleur.get("homeId") or controleur.get("ownHomeId"),
        "noeud_controleur": (controleur.get("nodeId")
                             or controleur.get("staticControllerNodeId")),
        "noeuds": len(noeuds),
        "identifiants": sorted(noeuds, key=lambda n: int(n))[:60],
        "version_protocole": controleur.get("protocolVersion"),
        "dernier_noeud": controleur.get("lastNodeId"),
        "json": donnees,
    }


def verdict(analyse: dict, signature: dict, home_id_courant: str | None) -> str:
    """Une phrase : cette image est-elle utilisable sur le contrôleur actuel ?"""
    if not analyse.get("analysee"):
        return f"non vérifiée — {signature.get('format_suppose', 'format inconnu')}"
    memes_reseau = (str(analyse.get("home_id") or "").lower()
                    == str(home_id_courant or "").lower())
    generation_actuelle = analyse["format"].startswith("NVM3")
    if generation_actuelle and memes_reseau:
        return f"restaurable — {analyse['noeuds']} nœuds, même réseau"
    if memes_reseau:
        return (f"même réseau, mais {analyse['format']} : conversion nécessaire "
                f"avant restauration sur la clé actuelle")
    return f"autre réseau ({analyse.get('home_id')}) — ne pas restaurer ici"

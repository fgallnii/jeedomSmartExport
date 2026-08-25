"""Export du cœur Jeedom : lieux, équipements, commandes, scénarios, variables.

L'API JSON-RPC couvre les objets, équipements, commandes, scénarios, plugins et
utilisateurs. Elle n'expose ni les variables ni les interactions ni la table de
configuration : ces trois-là sont lues en SQL quand l'accès SSH est disponible.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict

from .jeedom_api import JeedomApi
from .markdown import NA, cell, definition_list, front_matter, heading, slug, table

CORE_KEYS = (
    "info::latitude", "info::longitude", "timezone", "language", "market::address",
    "jeedom::name", "network::disableMangement", "api", "hardware_name",
)


# --------------------------------------------------------------------------- #
#  Collecte
# --------------------------------------------------------------------------- #
def collect(cfg, sql=None, log=print) -> dict:
    api = JeedomApi(cfg.get("jeedom.url"), cfg.get("jeedom.api_key"),
                    verify_tls=cfg.get("jeedom.verify_tls", True))
    data = {
        "version": api.call("version"),
        "objets": api.call("jeeObject::full"),
        "equipements": api.call("eqLogic::all"),
        "commandes": api.call("cmd::all"),
        "scenarios": api.call("scenario::all"),
        "plugins": api.call("plugin::listPlugin"),
        "utilisateurs": api.call("user::all"),
        "mises_a_jour": api.call("update::all"),
        "resume": api.call("summary::global"),
    }
    log(f"API : {len(data['objets'])} objets, {len(data['equipements'])} équipements, "
        f"{len(data['commandes'])} commandes, {len(data['scenarios'])} scénarios")

    if cfg.get("plugins.export_scenario_code", True):
        exports = {}
        for scenario in data["scenarios"]:
            ok, result = api.try_call("scenario::export", {"id": scenario["id"]})
            if ok:
                exports[str(scenario["id"])] = result
        data["scenarios_export"] = exports
        log(f"code de {len(exports)}/{len(data['scenarios'])} scénarios récupéré")

    if sql is not None:
        data["config"] = sql.rows("config")
        data["variables"] = sql.rows("dataStore", where="type='scenario'", order="`key`")
        data["interactions"] = sql.rows("interactQuery")
        data["interactions_def"] = sql.rows("interactDef")
        data["taches"] = sql.rows("cron", order="`class`, `function`")
        data["ecouteurs"] = sql.rows("listener")
        data["design"] = sql.rows("planHeader", order="`order`")
        data["design_elements"] = sql.rows("plan")
        data["vues"] = sql.rows("view", order="`order`")
        data["vues_zones"] = sql.rows("viewZone")
        log(f"SQL : {len(data['config'])} clés de configuration, "
            f"{len(data['variables'])} variables, "
            f"{len(data['interactions'])} interactions")
    else:
        for key in ("config", "variables", "interactions", "interactions_def",
                    "taches", "ecouteurs", "design", "design_elements", "vues",
                    "vues_zones"):
            data[key] = []
    return data


# --------------------------------------------------------------------------- #
#  Rendu
# --------------------------------------------------------------------------- #
def render(run, data: dict) -> dict:
    index = _build_index(data)
    run.data["jeedom"] = index

    if run.redactor.redact_names:
        run.redactor.learn_names([u.get("login") for u in data.get("utilisateurs") or []])

    _render_systeme(run, data)
    _render_lieux(run, data, index)
    _render_equipements(run, data, index)
    _render_scenarios(run, data, index)
    _render_variables(run, data)
    _render_interactions(run, data)
    _render_taches(run, data, index)
    _render_interfaces(run, data, index)

    return {
        "objets": len(data["objets"]),
        "equipements": len(data["equipements"]),
        "commandes": len(data["commandes"]),
        "scenarios": len(data["scenarios"]),
        "variables": len(data.get("variables") or []),
    }


def _build_index(data: dict) -> dict:
    objets = {str(o["id"]): o for o in data["objets"]}
    chemins = {}
    for oid, objet in objets.items():
        parts, current, guard = [], objet, 0
        while current and guard < 12:
            parts.insert(0, current.get("name") or "?")
            father = current.get("father_id")
            current = objets.get(str(father)) if father else None
            guard += 1
        chemins[oid] = " / ".join(parts)

    commandes = defaultdict(list)
    for commande in data["commandes"]:
        commandes[str(commande.get("eqLogic_id"))].append(commande)

    equipements = {}
    for equipement in data["equipements"]:
        oid = str(equipement.get("object_id"))
        equipements[str(equipement["id"])] = {
            "eq": equipement,
            "piece": objets.get(oid, {}).get("name") or "Sans pièce",
            "chemin": chemins.get(oid, "Sans pièce"),
            "commandes": sorted(commandes.get(str(equipement["id"]), []),
                                key=lambda c: (c.get("order") or 0, c.get("name") or "")),
        }
    _assign_fiches(equipements)
    return {"objets": objets, "chemins": chemins, "equipements": equipements}


def _assign_fiches(equipements: dict) -> None:
    """Chemin de fiche unique et stable pour chaque équipement.

    Jeedom autorise plusieurs équipements de même nom dans une même pièce (par
    convention locale, `_Nom` pour le module physique et `Nom` pour le virtuel
    associé) : les noms de fichiers se télescoperaient. En cas de collision, tous
    les équipements concernés reçoivent leur identifiant Jeedom en suffixe, ce qui
    reste stable d'un export à l'autre.
    """
    bases = {}
    for eq_id, entry in equipements.items():
        dossier = slug(entry["piece"], "sans-piece")
        bases[eq_id] = (dossier, slug(entry["eq"].get("name")))
    collisions = Counter(bases.values())
    for eq_id, (dossier, stem) in bases.items():
        suffix = f"-{eq_id}" if collisions[(dossier, stem)] > 1 else ""
        equipements[eq_id]["fiche"] = f"{dossier}/{stem}{suffix}.md"
        equipements[eq_id]["raw"] = f"{dossier}/raw/{stem}{suffix}.json"


def _fiche_path(entry: dict) -> str:
    return entry["fiche"]


# -- 00-systeme ------------------------------------------------------------- #
def _config_par_plugin(data: dict) -> dict:
    """Regroupe la table `config` par plugin.

    Indispensable : des clés comme `active`, `api` ou `deamonAutoMode` sont
    utilisées par des dizaines de plugins. Les indexer par nom seul en perdrait
    la quasi-totalité.
    """
    groupes: dict[str, dict] = defaultdict(dict)
    for row in data.get("config") or []:
        groupes[row.get("plugin") or "(sans plugin)"][row.get("key")] = row.get("value")
    return dict(sorted(groupes.items()))


def _render_systeme(run, data: dict) -> None:
    par_plugin = _config_par_plugin(data)
    config = par_plugin.get("core", {})
    resume = data.get("resume") or {}

    out = [front_matter({"type": "jeedom-systeme", "version": data["version"]})]
    out.append("# Système Jeedom\n\n")
    out.append(definition_list([
        ("Version du cœur", data["version"]),
        ("Nom de l'installation", config.get("jeedom::name")),
        ("Fuseau horaire", config.get("timezone")),
        ("Langue", config.get("language")),
        ("Latitude", config.get("info::latitude")),
        ("Longitude", config.get("info::longitude")),
        ("Market", config.get("market::address")),
        ("Objets / pièces", len(data["objets"])),
        ("Équipements", len(data["equipements"])),
        ("Commandes", len(data["commandes"])),
        ("Scénarios", len(data["scenarios"])),
        ("Plugins", len(data["plugins"])),
        ("Utilisateurs", len(data.get("utilisateurs") or [])),
    ]))

    if resume:
        out.append(heading(2, "Résumé domotique (compteurs globaux)"))
        out.append(table(["Indicateur", "Valeur"],
                         [[k, v] for k, v in sorted(resume.items())]))

    if config:
        out.append(heading(2, "Configuration du cœur"))
        out.append(
            f"{len(config)} clés de configuration `core`. Les valeurs sensibles "
            "sont masquées ; l'intégralité est dans `configuration.json`.\n\n"
        )
        interesting = {k: v for k, v in config.items()
                       if any(k.startswith(p) for p in
                              ("info::", "network::", "alert::", "widget::", "log::",
                               "backup::", "market::", "api", "jeedom::", "timezone"))}
        out.append(table(["Clé", "Valeur"],
                         [[k, run.redactor.scrub({k: v}, "config")[k]]
                          for k, v in sorted(interesting.items())]))
    run.write_text("00-systeme/jeedom.md", "".join(out))
    if data.get("config"):
        run.write_json("00-systeme/configuration.json", par_plugin)

    _render_plugins(run, data, par_plugin)
    _render_config_plugins(run, data, par_plugin,
                           {u.get("logicalId"): u for u in (data.get("mises_a_jour") or [])
                            if u.get("type") == "plugin"})
    _render_utilisateurs(run, data)


def _render_config_plugins(run, data: dict, par_plugin: dict,
                           updates: dict | None = None) -> None:
    """Une page par plugin : sa configuration et ses équipements."""
    index = {p.get("id"): p for p in data.get("plugins") or []}
    equipements = defaultdict(list)
    for equipement in data["equipements"]:
        equipements[equipement.get("eqType_name")].append(equipement)

    noms = set(par_plugin) | set(equipements)
    updates = updates or {}
    for nom in sorted(noms - {"core", "(sans plugin)"}):
        meta = index.get(nom, {})
        maj = updates.get(nom, {})
        cles = par_plugin.get(nom, {})
        scrubbed = run.redactor.scrub(cles, f"plugin.{nom}.config")
        version = maj.get("localVersion") or meta.get("version")
        out = [front_matter({"type": "jeedom-plugin", "plugin": nom,
                             "version": version,
                             "equipements": len(equipements.get(nom, []))})]
        out.append(f"# Plugin {meta.get('name') or nom}\n\n")
        out.append(definition_list([
            ("Identifiant", nom),
            ("Nom", meta.get("name")),
            ("Catégorie", meta.get("category")),
            ("Version installée", version),
            ("Version disponible", maj.get("remoteVersion")),
            ("Source", maj.get("source")),
            ("Auteur", meta.get("author")),
            ("Documentation", meta.get("documentation")),
            ("Cœur requis", meta.get("require")),
            ("Installé (vu par l'API)", "oui" if meta else "non — plugin absent de la "
                                                           "liste, configuration résiduelle"),
            ("Clés de configuration", len(cles)),
            ("Équipements", len(equipements.get(nom, []))),
        ]))
        if scrubbed:
            out.append(heading(2, f"Configuration ({len(scrubbed)} clés)"))
            out.append(table(["Clé", "Valeur"],
                             [[k, v] for k, v in sorted(scrubbed.items())]))
        else:
            out.append(heading(2, "Configuration"))
            out.append("_Aucune clé de configuration en base pour ce plugin._\n")
        if equipements.get(nom):
            out.append(heading(2, f"Équipements ({len(equipements[nom])})"))
            out.append(table(
                ["Équipement", "Identifiant logique", "Actif"],
                [[e.get("name"), e.get("logicalId"), e.get("isEnable")]
                 for e in sorted(equipements[nom], key=lambda e: str(e.get("name")))],
            ))
        run.write_text(f"00-systeme/plugins/{slug(nom)}.md", "".join(out))


def _render_plugins(run, data: dict, par_plugin: dict | None = None) -> None:
    updates = {u.get("logicalId"): u for u in (data.get("mises_a_jour") or [])
               if u.get("type") == "plugin"}
    used = defaultdict(int)
    for equipement in data["equipements"]:
        used[equipement.get("eqType_name")] += 1

    out = [front_matter({"type": "jeedom-plugins", "nombre": len(data["plugins"])})]
    out.append("# Plugins\n\n")
    out.append(
        "Les versions et la source (market, github…) conditionnent la "
        "reproductibilité de l'installation.\n\n"
    )
    par_plugin = par_plugin or {}
    rows = []
    for plugin in sorted(data["plugins"], key=lambda p: str(p.get("id"))):
        pid = plugin.get("id")
        update = updates.get(pid, {})
        rows.append([
            f"[{pid}](plugins/{slug(pid)}.md)", plugin.get("name"), plugin.get("category"),
            update.get("localVersion") or plugin.get("version"),
            update.get("remoteVersion"), update.get("source"),
            used.get(pid, 0), len(par_plugin.get(pid, {})), plugin.get("require"),
        ])
    out.append(table(
        ["ID", "Nom", "Catégorie", "Version locale", "Version distante", "Source",
         "Équipements", "Clés de config", "Cœur requis"], rows,
    ))
    residuels = sorted(set(par_plugin) - {p.get("id") for p in data["plugins"]}
                       - {"core", "(sans plugin)"})
    if residuels:
        out.append(heading(2, "Configurations résiduelles"))
        out.append(
            "Plugins absents de la liste installée mais dont des clés de "
            "configuration subsistent en base (plugin supprimé ou désactivé) :\n\n"
        )
        out.append(table(
            ["Plugin", "Clés"],
            [[f"[{nom}](plugins/{slug(nom)}.md)", len(par_plugin[nom])]
             for nom in residuels],
        ))
    orphans = {name: count for name, count in used.items()
               if name not in {p.get("id") for p in data["plugins"]}}
    if orphans:
        out.append(heading(2, "Types d'équipement sans plugin déclaré"))
        out.append(
            "Ces types portent des équipements mais ne remontent pas dans la liste "
            "des plugins (plugin désactivé, non officiel ou supprimé).\n\n"
        )
        out.append(table(["Type", "Équipements"],
                         [[k, v] for k, v in sorted(orphans.items())]))
    run.write_text("00-systeme/plugins.md", "".join(out))


def _render_utilisateurs(run, data: dict) -> None:
    users = data.get("utilisateurs") or []
    if not users:
        return
    out = [front_matter({"type": "jeedom-utilisateurs", "nombre": len(users)})]
    out.append("# Utilisateurs\n\n")
    out.append(table(
        ["Login", "Profil", "Actif", "Options"],
        [[u.get("login"), u.get("profils"), u.get("enable"),
          ", ".join(sorted((u.get("options") or {}).keys())) if isinstance(u.get("options"), dict) else u.get("options")]
         for u in sorted(users, key=lambda u: str(u.get("login")))],
    ))
    out.append(
        "\nLes empreintes de mots de passe et clés d'API personnelles ne sont pas "
        "reproduites ici ; elles figurent dans le fichier de secrets si le mode le "
        "permet.\n"
    )
    for user in users:
        for field in ("password", "hash"):
            if user.get(field):
                run.redactor.add_secret(f"jeedom.user.{user.get('login')}.{field}",
                                        user[field])
    run.write_text("00-systeme/utilisateurs.md", "".join(out))


# -- 01-lieux --------------------------------------------------------------- #
def _render_lieux(run, data: dict, index: dict) -> None:
    objets = data["objets"]
    par_pere = defaultdict(list)
    for objet in objets:
        par_pere[str(objet.get("father_id") or "")].append(objet)

    out = [front_matter({"type": "jeedom-lieux", "nombre": len(objets)})]
    out.append("# Lieux (objets Jeedom)\n\n")
    out.append("Arborescence des pièces telle que déclarée dans Jeedom.\n\n")

    def walk(father: str, depth: int) -> None:
        for objet in sorted(par_pere.get(father, []), key=lambda o: (o.get("position") or 0,
                                                                    o.get("name") or "")):
            count = sum(1 for e in index["equipements"].values()
                        if str(e["eq"].get("object_id")) == str(objet["id"]))
            out.append(f"{'  ' * depth}- [{objet.get('name')}]"
                       f"({slug(objet.get('name'))}.md) — {count} équipement(s)\n")
            walk(str(objet["id"]), depth + 1)

    walk("", 0)
    out.append(heading(2, "Vue tabulaire"))
    out.append(table(
        ["Pièce", "Chemin", "Parent", "Visible", "Équipements"],
        [[o.get("name"), index["chemins"].get(str(o["id"])),
          index["objets"].get(str(o.get("father_id")), {}).get("name"),
          o.get("isVisible"),
          sum(1 for e in index["equipements"].values()
              if str(e["eq"].get("object_id")) == str(o["id"]))]
         for o in sorted(objets, key=lambda o: index["chemins"].get(str(o["id"]), ""))],
    ))
    run.write_text("01-lieux/README.md", "".join(out))
    # Seuls l'identité et l'arborescence sont utiles hors ligne : `jeeObject::full`
    # embarque tous les équipements imbriqués, soit 2 Mo inutiles ici.
    run.write_json("01-lieux/raw/objets.json", {
        oid: {"nom": o.get("name"), "parent": o.get("father_id"),
              "chemin": index["chemins"].get(oid), "visible": o.get("isVisible")}
        for oid, o in index["objets"].items()
    })

    for objet in objets:
        entries = [e for e in index["equipements"].values()
                   if str(e["eq"].get("object_id")) == str(objet["id"])]
        page = [front_matter({"type": "jeedom-lieu", "nom": objet.get("name"),
                              "chemin": index["chemins"].get(str(objet["id"])),
                              "equipements": len(entries)})]
        page.append(f"# {objet.get('name')}\n\n")
        page.append(f"Chemin : `{index['chemins'].get(str(objet['id']))}`\n")
        page.append(heading(2, f"Équipements ({len(entries)})"))
        page.append(table(
            ["Équipement", "Plugin", "Marque", "Modèle", "Actif", "Commandes"],
            [[f"[{e['eq'].get('name')}](../02-equipements/{_fiche_path(e)})",
              e["eq"].get("eqType_name"), *_materiel(e["eq"])[:2],
              e["eq"].get("isEnable"), len(e["commandes"])]
             for e in sorted(entries, key=lambda e: str(e["eq"].get("name")))],
        ))
        run.write_text(f"01-lieux/{slug(objet.get('name'))}.md", "".join(page))


# -- 02-equipements --------------------------------------------------------- #
def _materiel(equipement: dict) -> tuple:
    """(marque, modèle, référence) déduits de la configuration du plugin."""
    conf = equipement.get("configuration") or {}
    marque = conf.get("manufacturer") or conf.get("brand") or conf.get("vendor")
    modele = conf.get("model") or conf.get("device") or conf.get("product_name")
    reference = conf.get("device") or conf.get("productId") or conf.get("product_id")
    return marque, modele, reference


def _protocole(equipement: dict) -> str:
    return {"z2m": "zigbee", "zwavejs": "z-wave"}.get(equipement.get("eqType_name"), "ip / autre")


def _render_equipements(run, data: dict, index: dict) -> None:
    entries = sorted(index["equipements"].values(),
                     key=lambda e: (e["piece"], str(e["eq"].get("name"))))

    out = [front_matter({"type": "jeedom-equipements", "nombre": len(entries)})]
    out.append("# Équipements\n\n")
    out.append(
        f"{len(entries)} équipements, "
        f"{sum(len(e['commandes']) for e in entries)} commandes. "
        "Chaque fiche fusionne l'identité Jeedom et la configuration réelle du "
        "module (Z-Wave ou Zigbee) quand elle est disponible.\n\n"
    )
    out.append(table(
        ["Équipement", "Pièce", "Plugin", "Protocole", "Marque", "Modèle",
         "Actif", "Commandes"],
        [[f"[{e['eq'].get('name')}]({_fiche_path(e)})", e["piece"],
          e["eq"].get("eqType_name"), _protocole(e["eq"]), *_materiel(e["eq"])[:2],
          e["eq"].get("isEnable"), len(e["commandes"])] for e in entries],
    ))
    run.write_text("02-equipements/README.md", "".join(out))

    _render_regroupement(run, entries, "par-plugin.md", "Par plugin",
                         lambda e: e["eq"].get("eqType_name") or "inconnu")
    _render_regroupement(run, entries, "par-protocole.md", "Par protocole",
                         lambda e: _protocole(e["eq"]))
    _render_regroupement(run, entries, "par-marque.md", "Par marque",
                         lambda e: _materiel(e["eq"])[0] or "non renseignée")

    for entry in entries:
        _render_equipement(run, entry)


def _render_regroupement(run, entries, filename: str, titre: str, clef) -> None:
    groupes = defaultdict(list)
    for entry in entries:
        groupes[str(clef(entry))].append(entry)
    out = [front_matter({"type": "jeedom-equipements-index", "axe": titre})]
    out.append(f"# Équipements — {titre.lower()}\n\n")
    out.append(table(["Groupe", "Équipements"],
                     [[name, len(items)] for name, items
                      in sorted(groupes.items(), key=lambda kv: (-len(kv[1]), kv[0]))]))
    for name, items in sorted(groupes.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        out.append(heading(2, f"{name} ({len(items)})"))
        out.append(table(
            ["Équipement", "Pièce", "Marque", "Modèle", "Commandes"],
            [[f"[{e['eq'].get('name')}]({_fiche_path(e)})", e["piece"],
              *_materiel(e["eq"])[:2], len(e["commandes"])]
             for e in sorted(items, key=lambda e: str(e["eq"].get("name")))],
        ))
    run.write_text(f"02-equipements/{filename}", "".join(out))


def _render_equipement(run, entry: dict) -> None:
    equipement = entry["eq"]
    marque, modele, reference = _materiel(equipement)
    conf = equipement.get("configuration") or {}
    protocole = _protocole(equipement)

    out = [front_matter({
        "type": "jeedom-equipement",
        "nom": equipement.get("name"),
        "piece": entry["piece"],
        "plugin": equipement.get("eqType_name"),
        "protocole": protocole,
        "marque": marque,
        "modele": modele,
        "actif": bool(int(equipement.get("isEnable") or 0)),
    })]
    out.append(f"# {equipement.get('name')}\n\n")
    if equipement.get("comment"):
        out.append(f"_{equipement['comment']}_\n")

    out.append(heading(2, "Identité"))
    out.append(definition_list([
        ("Pièce", entry["chemin"]),
        ("Plugin", equipement.get("eqType_name")),
        ("Protocole", protocole),
        ("Identifiant Jeedom", equipement.get("id")),
        ("Identifiant logique", equipement.get("logicalId")),
        ("Marque", marque),
        ("Modèle", modele),
        ("Référence", reference),
        ("Type générique", equipement.get("generic_type")),
        ("Actif", equipement.get("isEnable")),
        ("Visible", equipement.get("isVisible")),
        ("Timeout", equipement.get("timeout")),
        ("Tags", equipement.get("tags")),
        ("Catégories", ", ".join(k for k, v in (equipement.get("category") or {}).items()
                                 if str(v) not in ("0", "")) or NA),
        ("Créé le", conf.get("createtime")),
        ("Modifié le", conf.get("updatetime")),
    ]))

    if conf:
        out.append(heading(2, "Configuration Jeedom"))
        scrubbed = run.redactor.scrub(conf, f"eqLogic.{equipement.get('id')}.configuration")
        out.append(table(["Paramètre", "Valeur"],
                         [[k, v] for k, v in sorted(scrubbed.items())]))

    commandes = entry["commandes"]
    out.append(heading(2, f"Commandes ({len(commandes)})"))
    out.append(table(
        ["Nom", "Type", "Sous-type", "Identifiant logique", "Unité", "Type générique",
         "Historisée", "Valeur courante", "Id"],
        [[c.get("name"), c.get("type"), c.get("subType"), c.get("logicalId"),
          c.get("unite"), c.get("generic_type"), c.get("isHistorized"),
          c.get("currentValue"), c.get("id")] for c in commandes],
    ))
    details = [c for c in commandes if c.get("configuration")]
    if details:
        out.append(heading(3, "Configuration des commandes"))
        for commande in details:
            scrubbed = run.redactor.scrub(commande.get("configuration"),
                                          f"cmd.{commande.get('id')}.configuration")
            rendered = ", ".join(f"`{k}` = {cell(v)}" for k, v in sorted(scrubbed.items()))
            out.append(f"- **{commande.get('name')}** : {rendered}\n")

    out.append(_croisement(run, equipement, protocole))

    run.write_text(f"02-equipements/{entry['fiche']}", "".join(out))
    run.write_json(f"02-equipements/{entry['raw']}",
                   {"equipement": equipement, "commandes": commandes})


def _croisement(run, equipement: dict, protocole: str) -> str:
    """Rattache la fiche à la configuration réelle du module (Zigbee / Z-Wave)."""
    if protocole == "zigbee":
        ieee = _ieee(equipement.get("logicalId"))
        device = (run.data.get("zigbee", {}).get("par_ieee") or {}).get(ieee)
        if not device:
            return heading(2, "Module Zigbee") + (
                f"Adresse IEEE `{ieee or NA}` non retrouvée dans les données "
                "Zigbee2MQTT collectées.\n"
            )
        definition = device.get("definition") or {}
        options = ((run.data.get("zigbee", {}).get("options") or {}).get(ieee)) or {}
        disponibles = [o for o in (definition.get("options") or []) if isinstance(o, dict)]
        bloc = heading(2, "Module Zigbee") + definition_list([
            ("Fiche détaillée",
             f"[{device.get('friendly_name')}](../../07-zigbee/peripheriques/"
             f"{slug(device.get('friendly_name'))}.md)"),
            ("Adresse IEEE", device.get("ieee_address")),
            ("Nom Zigbee2MQTT", device.get("friendly_name")),
            ("Marque / modèle", f"{definition.get('vendor')} {definition.get('model')}"),
            ("Rôle réseau", device.get("type")),
            ("Alimentation", device.get("power_source")),
            ("Firmware", device.get("software_build_id")),
            ("Capacités", len(definition.get("exposes") or [])),
            ("Options réglables", len(disponibles)),
        ])
        if options:
            bloc += heading(3, "Options Zigbee2MQTT configurées")
            bloc += table(["Option", "Valeur"],
                          [[k, v] for k, v in sorted(options.items())])
        if disponibles:
            bloc += heading(3, f"Options réglables ({len(disponibles)})")
            bloc += table(
                ["Option", "Type", "Configurée", "Description"],
                [[o.get("property"), o.get("type"), options.get(o.get("property")),
                  o.get("description")] for o in disponibles],
            )
        return bloc
    if protocole == "z-wave":
        node_id = str(equipement.get("logicalId") or "")
        node = (run.data.get("zwave", {}).get("par_node") or {}).get(node_id)
        conf = equipement.get("configuration") or {}
        rows = [
            ("Node ID", node_id),
            ("Produit (vu par Jeedom)", conf.get("product_name")),
            ("Firmware", conf.get("firmwareVersion")),
            ("Interview", conf.get("interview")),
            ("Identifiants", f"manufacturer={conf.get('manufacturer_id')}, "
                             f"product_type={conf.get('product_type')}, "
                             f"product_id={conf.get('product_id')}"),
        ]
        fiche = (run.data.get("zwave", {}).get("fiches") or {}).get(node_id)
        if fiche:
            rows.insert(0, ("Fiche détaillée",
                            f"[nœud {node_id} — {(node or {}).get('name') or ''}]"
                            f"(../../{fiche})"))
        if node:
            rows[1:1] = [
                ("Fabricant", node.get("fabricant")),
                ("Produit", node.get("produit")),
                ("Description", node.get("description")),
                ("Sécurité", node.get("securite")),
                ("État", node.get("statut")),
                ("Référence base de données", node.get("db_link")),
                ("Nom dans Zwave-JS-UI", node.get("name")),
            ]
        bloc = heading(2, "Module Z-Wave") + definition_list(rows)

        parametres = (node or {}).get("parametres") or []
        if parametres:
            bloc += heading(3, f"Paramètres de configuration du module ({len(parametres)})")
            bloc += (
                "Valeurs réellement écrites dans le module. Ce tableau suffit à "
                "reconfigurer un remplaçant à l'identique.\n\n"
            )
            bloc += table(
                ["N°", "Libellé", "Valeur", "Signification", "Défaut", "Plage",
                 "Description"],
                [[p["parametre"], p["libelle"], p["valeur"], p["valeur_libelle"],
                  p["defaut"],
                  f"{p['min']} … {p['max']}" if p.get("min") is not None else NA,
                  p.get("description")] for p in parametres],
            )
        groupes = (node or {}).get("groupes") or []
        if groupes:
            bloc += heading(3, f"Groupes d'association ({len(groupes)})")
            bloc += table(
                ["Groupe", "Intitulé", "Maximum", "Lifeline"],
                [[g.get("value"), g.get("title"), g.get("maxNodes"), g.get("isLifeline")]
                 for g in groupes],
            )
        return bloc
    return ""


def _resolve_options(options: dict, resolvers: dict | None) -> dict:
    """Remplace les identifiants numériques par les noms correspondants."""
    if not resolvers or not isinstance(options, dict):
        return options
    resolved = {}
    for key, value in options.items():
        table = None
        if key in ("scenario_id", "scenario"):
            table = resolvers.get("scenarios")
        elif key in ("cmd", "cmd_id", "command"):
            table = resolvers.get("commandes")
        elif key in ("eqLogic_id", "eqLogic"):
            table = resolvers.get("equipements")
        name = table.get(str(value)) if table else None
        resolved[key] = f"{value} ({name})" if name else value
    return resolved


def _ieee(logical_id) -> str:
    """`00:15:8d:00:0a:1b:2c:3d` → `0x00158d000a1b2c3d`."""
    if not logical_id:
        return ""
    cleaned = str(logical_id).replace(":", "").replace("-", "").lower()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith("0x") else "0x" + cleaned


# -- 03-scenarios ----------------------------------------------------------- #
def _build_resolvers(data: dict, index: dict) -> dict:
    """Tables de correspondance pour rendre les références lisibles."""
    commandes = {}
    for entry in index["equipements"].values():
        for commande in entry["commandes"]:
            commandes[str(commande.get("id"))] = (
                f"[{entry['piece']}][{entry['eq'].get('name')}][{commande.get('name')}]"
            )
    return {
        "scenarios": {str(s.get("id")): s.get("name") for s in data["scenarios"]},
        "commandes": commandes,
        "equipements": {str(e["eq"].get("id")): e["eq"].get("name")
                        for e in index["equipements"].values()},
    }


def _render_scenarios(run, data: dict, index: dict) -> None:
    scenarios = sorted(data["scenarios"], key=lambda s: str(s.get("name")))
    exports = data.get("scenarios_export") or {}
    resolvers = _build_resolvers(data, index)

    out = [front_matter({"type": "jeedom-scenarios", "nombre": len(scenarios)})]
    out.append("# Scénarios\n\n")
    out.append(table(
        ["Scénario", "Groupe", "Objet", "Mode", "Déclencheurs", "Actif", "Dernier lancement"],
        [[f"[{s.get('name')}]({slug(s.get('name'))}.md)", s.get("group"),
          index["objets"].get(str(s.get("object_id")), {}).get("name"),
          s.get("mode"), _triggers(s), s.get("isActive"), s.get("lastLaunch")]
         for s in scenarios],
    ))
    modes = defaultdict(int)
    for scenario in scenarios:
        modes[scenario.get("mode") or "?"] += 1
    out.append(heading(2, "Répartition par mode de déclenchement"))
    out.append(table(["Mode", "Nombre"], [[k, v] for k, v in sorted(modes.items())]))
    run.write_text("03-scenarios/README.md", "".join(out))

    for scenario in scenarios:
        _render_scenario(run, scenario, index, exports.get(str(scenario["id"])), resolvers)


def _triggers(scenario: dict) -> str:
    triggers = scenario.get("trigger")
    if isinstance(triggers, list):
        values = [t for t in triggers if t]
        return ", ".join(f"`{t}`" for t in values) if values else NA
    return f"`{triggers}`" if triggers else NA


def _render_scenario(run, scenario: dict, index: dict, export, resolvers: dict) -> None:
    out = [front_matter({
        "type": "jeedom-scenario",
        "nom": scenario.get("name"),
        "groupe": scenario.get("group"),
        "mode": scenario.get("mode"),
        "actif": bool(int(scenario.get("isActive") or 0)),
    })]
    out.append(f"# {scenario.get('name')}\n\n")
    if scenario.get("description"):
        out.append(f"{scenario['description']}\n")

    out.append(heading(2, "Paramètres"))
    out.append(definition_list([
        ("Identifiant", scenario.get("id")),
        ("Groupe", scenario.get("group")),
        ("Objet parent", index["objets"].get(str(scenario.get("object_id")), {}).get("name")),
        ("Mode", scenario.get("mode")),
        ("Déclencheurs", _triggers(scenario)),
        ("Programmation", scenario.get("schedule")),
        ("Actif", scenario.get("isActive")),
        ("Visible", scenario.get("isVisible")),
        ("Timeout", scenario.get("timeout")),
        ("Dernier lancement", scenario.get("lastLaunch")),
        ("État", scenario.get("state")),
    ]))
    configuration = scenario.get("configuration") or {}
    if configuration:
        out.append(heading(3, "Options"))
        out.append(table(["Option", "Valeur"],
                         [[k, v] for k, v in sorted(configuration.items())]))

    # scenario::export renvoie {"humanName": …, "export": {…, "elements": [...]}}
    payload = (export or {}).get("export") if isinstance(export, dict) else None
    elements = [e for e in ((payload or {}).get("elements") or []) if isinstance(e, dict)]
    out.append(heading(2, "Logique"))
    if elements:
        out.append("".join(_render_element(element, 0, resolvers) for element in elements))
    else:
        out.append(
            "_Aucun élément exploitable retourné par `scenario::export`._"
            f"{' Éléments déclarés : ' + str(len(scenario.get('scenarioElement') or [])) + '.' if scenario.get('scenarioElement') else ''}\n"
        )

    run.write_text(f"03-scenarios/{slug(scenario.get('name'))}.md", "".join(out))
    run.write_json(f"03-scenarios/raw/{slug(scenario.get('name'))}.json",
                   {"scenario": scenario, "export": export})


def _render_element(element, depth: int, resolvers: dict | None = None) -> str:
    """Rend un élément de scénario (bloc SI/ALORS, action, code) en liste imbriquée."""
    if not isinstance(element, dict):
        return "  " * depth + f"- `{element}`\n"
    pad = "  " * depth
    label = element.get("type") or "élément"
    out = [f"{pad}- **{label}**"]
    if element.get("name"):
        out.append(f" — {element['name']}")
    out.append("\n")
    for sub in element.get("subElements") or []:
        if not isinstance(sub, dict):
            continue
        subtype = sub.get("subtype") or sub.get("type") or "?"
        out.append(f"{pad}  - _{subtype}_\n")
        for expression in sub.get("expressions") or []:
            if isinstance(expression, dict):
                out.append(_render_expression(expression, depth + 2, resolvers))
    return "".join(out)


def _render_expression(expression: dict, depth: int, resolvers: dict | None = None) -> str:
    pad = "  " * depth
    kind = expression.get("type")
    text = expression.get("expression")
    if kind == "element" and isinstance(expression.get("element"), dict):
        return _render_element(expression["element"], depth + 1, resolvers)
    if kind == "code":
        code = str(text or "").strip()
        fence = f"\n{pad}  ```php\n" + "\n".join(
            f"{pad}  {line}" for line in code.splitlines()
        ) + f"\n{pad}  ```\n"
        return f"{pad}- code :{fence}"
    options = _resolve_options(expression.get("options") or {}, resolvers)
    detail = ", ".join(f"`{k}` = {cell(v)}" for k, v in sorted(options.items()) if v not in ("", None))
    line = f"{pad}- {kind or 'action'} : `{text}`" if text else f"{pad}- {kind or 'action'}"
    if detail:
        line += f" ({detail})"
    return line + "\n"


# -- tâches planifiées et interfaces ---------------------------------------- #
def _render_taches(run, data: dict, index: dict) -> None:
    """Tâches internes de Jeedom (table `cron`) : ce qui tourne tout seul.

    À distinguer des scénarios programmés, qui apparaissent ici sous
    `class=scenario` avec l'identifiant du scénario en option.
    """
    taches = data.get("taches") or []
    ecouteurs = data.get("ecouteurs") or []
    if not (taches or ecouteurs):
        return
    resolveurs = _build_resolvers(data, index)
    out = [front_matter({"type": "jeedom-taches", "nombre": len(taches)})]
    out.append("# Tâches planifiées et écouteurs\n\n")
    out.append(
        "Table `cron` de Jeedom : tâches du cœur, des plugins et des scénarios "
        "programmés. La colonne « Cible » résout l'identifiant quand il désigne "
        "un scénario.\n\n"
    )
    rows = []
    for tache in taches:
        option = _json(tache.get("option"))
        cible = None
        if isinstance(option, dict):
            for clef in ("scenario_id", "scenario", "id"):
                if clef in option:
                    cible = resolveurs["scenarios"].get(str(option[clef]))
                    break
        rows.append([
            tache.get("class"), tache.get("function"), tache.get("schedule"),
            "oui" if tache.get("enable") else "non",
            "démon" if tache.get("deamon") else "planifiée",
            tache.get("timeout"), cible or (option if option else None),
        ])
    out.append(table(
        ["Classe", "Fonction", "Planification", "Actif", "Type", "Timeout", "Cible"], rows
    ))
    if ecouteurs:
        out.append(heading(2, f"Écouteurs d'évènements ({len(ecouteurs)})"))
        out.append(
            "Réactions déclenchées par le changement d'une commande, hors "
            "scénarios (plugins alarme, mode, etc.).\n\n"
        )
        rows = []
        for ecouteur in ecouteurs:
            evenements = _json(ecouteur.get("event")) or []
            noms = []
            for reference in evenements if isinstance(evenements, list) else []:
                identifiant = str(reference).strip("#")
                noms.append(resolveurs["commandes"].get(identifiant, f"#{identifiant}#"))
            rows.append([ecouteur.get("class"), ecouteur.get("function"),
                         len(noms), ", ".join(noms[:6]) + ("…" if len(noms) > 6 else ""),
                         ecouteur.get("option")])
        out.append(table(
            ["Classe", "Fonction", "Commandes écoutées", "Détail", "Options"], rows
        ))
    run.write_text("00-systeme/taches-planifiees.md", "".join(out))
    run.write_json("00-systeme/raw/taches.json",
                   {"cron": taches, "ecouteurs": ecouteurs})


def _render_interfaces(run, data: dict, index: dict) -> None:
    """Design (plans), vues et personnalisations graphiques."""
    design = data.get("design") or []
    elements = data.get("design_elements") or []
    vues = data.get("vues") or []
    zones = data.get("vues_zones") or []
    if not (design or vues):
        return

    par_plan = defaultdict(list)
    for element in elements:
        par_plan[str(element.get("planHeader_id"))].append(element)
    par_vue = defaultdict(list)
    for zone in zones:
        par_vue[str(zone.get("view_id"))].append(zone)

    out = [front_matter({"type": "jeedom-interfaces", "design": len(design),
                         "vues": len(vues)})]
    out.append("# Interfaces : Design et vues\n\n")
    out.append(
        "Ces écrans font partie du fonctionnel : ils déterminent ce que voient les "
        "utilisateurs. Leur mise en page exacte (coordonnées, styles) est "
        "conservée dans le dump SQL et dans `raw/`, seul l'inventaire est repris ici.\n"
    )
    out.append(heading(2, f"Design ({len(design)})"))
    out.append(table(
        ["Plan", "Éléments", "Dimensions", "Fond", "Ordre"],
        [[p.get("name"), len(par_plan.get(str(p.get("id")), [])),
          f"{(_json(p.get('configuration')) or {}).get('desktopSizeX')}×"
          f"{(_json(p.get('configuration')) or {}).get('desktopSizeY')}",
          (_json(p.get("configuration")) or {}).get("backgroundColor"),
          p.get("order")] for p in design],
    ))
    types = defaultdict(int)
    for element in elements:
        types[element.get("link_type") or "?"] += 1
    if types:
        out.append(heading(3, "Types d'éléments placés"))
        out.append(table(["Type", "Nombre"],
                         [[k, v] for k, v in sorted(types.items(), key=lambda kv: -kv[1])]))

    out.append(heading(2, f"Vues ({len(vues)})"))
    for vue in vues:
        zones_vue = par_vue.get(str(vue.get("id")), [])
        out.append(heading(3, f"{vue.get('name')} ({len(zones_vue)} zone(s))"))
        out.append(table(
            ["Zone", "Type", "Configuration"],
            [[z.get("name"), z.get("type"), z.get("configuration")] for z in zones_vue],
        ))

    ssh = run.ssh
    if ssh is not None:
        install = run.cfg.get("jeedom.install_path", "/var/www/html").rstrip("/")
        personnalisations = []
        for chemin, libelle in ((f"{install}/data/customTemplates", "widgets personnalisés"),
                                (f"{install}/data/custom", "CSS/JS personnalisés")):
            noms = [n for n, _, _ in ssh.list_dir(chemin)]
            if noms:
                personnalisations.append([libelle, chemin, len(noms),
                                          ", ".join(sorted(noms)[:8])])
        if personnalisations:
            out.append(heading(2, "Personnalisations graphiques"))
            out.append(
                "Ces fichiers sont inclus dans l'archive ciblée "
                "(`09-filesystem/config-et-plugins.tar.gz`).\n\n"
            )
            out.append(table(["Nature", "Chemin", "Fichiers", "Exemples"],
                             personnalisations))
    run.write_text("00-systeme/interfaces.md", "".join(out))
    run.write_json("00-systeme/raw/interfaces.json",
                   {"design": design, "design_elements": elements,
                    "vues": vues, "zones": zones})


def _json(value):
    """Décode une colonne JSON de Jeedom, tolérante aux valeurs nulles."""
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return None
    import json as _json_module

    try:
        return _json_module.loads(value)
    except (ValueError, TypeError):
        return None


# -- 04-variables / 05-interactions ----------------------------------------- #
APERCU_VARIABLE = 120


def _embellir_valeur(value: str) -> tuple[str, str]:
    """Valeur de variable presentee dans un bloc de code.

    Une valeur JSON est reindentee : les dossiers stockes par les scenarios sont
    illisibles sur une seule ligne. Ce qui n'est pas du JSON est rendu tel quel,
    sans tentative d'interpretation.
    """
    try:
        charge = json.loads(value)
    except (json.JSONDecodeError, ValueError):
        return value, ""
    if not isinstance(charge, (dict, list)):
        return value, ""
    return json.dumps(charge, ensure_ascii=False, indent=2, sort_keys=True), "json"


def _render_variables(run, data: dict) -> None:
    variables = data.get("variables") or []
    out = [front_matter({"type": "jeedom-variables", "nombre": len(variables)})]
    out.append("# Variables\n\n")
    if not variables:
        out.append(
            "_Aucune variable récupérée (accès SQL indisponible : les variables "
            "Jeedom ne sont pas exposées par l'API)._\n"
        )
    else:
        out.append(
            "Variables Jeedom (table `dataStore`), utilisables dans les scénarios "
            "via `variable(NOM)`. La valeur est celle au moment de l'export.\n\n"
        )
        rows = []
        longues = []
        for variable in variables:
            value = str(variable.get("value") or "")
            # Un tableau Markdown cesse d'etre lisible bien avant 4 000
            # caracteres dans une cellule : l'apercu reste court, et la valeur
            # entiere est reprise plus bas. Sans cela le seul endroit ou la lire
            # etait le JSON, ce qui prend au depourvu qui lit la documentation.
            if len(value) > APERCU_VARIABLE:
                longues.append((variable.get("key"), value))
                apercu = value[:APERCU_VARIABLE - 3] + "..."
            else:
                apercu = value
            rows.append([variable.get("key"), apercu, len(value)])
        out.append(table(["Nom", "Valeur", "Taille"], rows))
        if longues:
            out.append(heading(2, "Valeurs completes"))
            out.append(
                f"Les {len(longues)} variable(s) ci-dessous depassent "
                f"{APERCU_VARIABLE} caracteres et sont abregees dans le tableau. "
                "Voici leur contenu entier, tel qu'il est stocke.\n"
            )
            for nom, value in longues:
                out.append(heading(3, f"`{nom}`"))
                joli, langage = _embellir_valeur(value)
                out.append(f"```{langage}\n{joli}\n```\n")
        run.write_json("04-variables/variables.json",
                       {v.get("key"): v.get("value") for v in variables})
    run.write_text("04-variables/variables.md", "".join(out))


def _render_interactions(run, data: dict) -> None:
    interactions = data.get("interactions") or []
    if not interactions:
        return
    out = [front_matter({"type": "jeedom-interactions", "nombre": len(interactions)})]
    out.append("# Interactions (commandes vocales et textuelles)\n\n")
    out.append(table(
        ["Requête", "Réponse", "Actif", "Id"],
        [[i.get("query"), i.get("reply"), i.get("isActive"), i.get("id")]
         for i in interactions],
    ))
    run.write_text("05-interactions/interactions.md", "".join(out))
    run.write_json("05-interactions/raw/interactions.json",
                   {"queries": interactions, "definitions": data.get("interactions_def")})

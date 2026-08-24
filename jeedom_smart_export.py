#!/usr/bin/env python3
"""jeedomSmartExport — sauvegarde et documentation d'une installation Jeedom.

Usage :
    python jeedom_smart_export.py probe             # découverte, ne modifie rien
    python jeedom_smart_export.py export            # export complet (à venir)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from exporter.config import Config
from exporter import probe as probe_mod
from exporter import (analyse, database, filesystem, jeedom, llm, reprovisioning,
                      systeme, zigbee, zwave)
from exporter.run import ExportRun

ROOT = Path(__file__).resolve().parent


def cmd_probe(args) -> int:
    cfg = Config.load(args.config)
    out_dir = Path(args.output or ROOT / "probe")
    print(f"→ Découverte en cours (config : {cfg.path})\n")
    report = probe_mod.run(cfg, out_dir)
    _print_summary(report)
    print(f"\nRapport complet : {out_dir / 'probe-report.json'}")
    print(f"Valeurs à recopier dans config.yaml : {out_dir / 'suggested-config.yaml'}")
    return 0


def _print_summary(report: dict) -> None:
    http = report.get("jeedom_http", {})
    ssh = report.get("jeedom_ssh", {})

    print("── Jeedom (HTTP) ─────────────────────────────────────────────")
    print(f"  url          : {http.get('url') or '—'}")
    print(f"  api          : {'OK' if http.get('api_reachable') else 'indisponible'}")
    if http.get("version"):
        print(f"  version      : {http['version']}")
    counts = http.get("counts") or {}
    if counts:
        print("  volumétrie   : " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    failed = [m for m, e in (http.get("methods") or {}).items() if not e.get("ok")]
    if failed:
        print(f"  méthodes KO  : {', '.join(failed)}")

    print("\n── Serveur (SSH) ─────────────────────────────────────────────")
    if not ssh:
        print("  non sondé (ssh.enabled=false)")
    elif ssh.get("error"):
        print(f"  ✗ {ssh['error']}")
    else:
        print(f"  compte       : {ssh.get('whoami')} (root={ssh.get('is_root')}, "
              f"sudo sans mdp={ssh.get('sudo_without_password')})")
        print(f"  système      : {(ssh.get('os') or '').replace(chr(10), ' | ') or ssh.get('uname')}")
        missing = [b for b, p in (ssh.get("binaries") or {}).items() if not p]
        print(f"  binaires KO  : {', '.join(missing) or 'aucun'}")
        install = ssh.get("install") or {}
        print(f"  install      : {install.get('path')} "
              f"(présent={install.get('exists')}, taille={install.get('size') or '?'})")
        if install.get("core_version"):
            print(f"  core version : {install['core_version']}")
        plugins = install.get("plugins") or []
        print(f"  plugins ({len(plugins)}) : {', '.join(plugins[:12])}"
              f"{' …' if len(plugins) > 12 else ''}")
        db = ssh.get("database") or {}
        print(f"  base         : {db.get('name')} @ {db.get('host')} "
              f"(creds via {db.get('source')}, total={db.get('total_mb')} Mo, "
              f"historique={db.get('history_mb')} Mo)")
        if db.get("error"):
            print(f"  base erreur  : {db['error'][:120]}")
        docker = ssh.get("docker") or {}
        if docker.get("available"):
            names = [c["name"] for c in docker.get("containers", [])]
            print(f"  docker       : {', '.join(names) or 'aucun container'}")
        serial = (ssh.get("serial") or {}).get("by_id")
        if serial:
            print("  clés USB     :")
            for line in serial.splitlines()[1:]:
                print(f"                 {line.split('/')[-1] if '/' in line else line}")

    for key, label in (("zwave_js_ui", "Zwave-JS-UI"), ("zigbee2mqtt", "Zigbee2MQTT")):
        section = report.get(key) or {}
        if not section:
            continue
        print(f"\n── {label} ───────────────────────────────────────────────")
        http_part = section.get("http") or {}
        print(f"  url          : {http_part.get('url') or '—'} "
              f"(joignable={http_part.get('reachable')})")
        if http_part.get("error"):
            print(f"  erreur       : {http_part['error'][:140]}")
        print(f"  titre page   : {http_part.get('titre') or '—'}")
        endpoints = http_part.get("endpoints") or {}
        json_ok = [p for p, e in endpoints.items() if e.get("json")]
        spa = [p for p, e in endpoints.items() if e.get("spa_fallback")]
        if json_ok:
            print(f"  API REST     : {', '.join(json_ok)}")
        elif endpoints:
            print(f"  API REST     : aucune ({len(spa)} chemins renvoient le SPA)")
        socket_part = http_part.get("socketio") or {}
        if socket_part:
            print(f"  socket.io    : handshake={socket_part.get('handshake')}, "
                  f"namespace={socket_part.get('namespace')}"
                  + (f" ({socket_part['erreur_namespace'][:60]})"
                     if socket_part.get("erreur_namespace") else ""))
        files = (section.get("fichiers") or {})
        if files:
            print(f"  plugin       : {files.get('plugin')} → {files.get('data_path')}")
            if files.get("fichiers_cles"):
                print(f"  fichiers clés: {', '.join(files['fichiers_cles'])}")
            for binary in (files.get("fichiers_binaires") or [])[:5]:
                print(f"                 {binary.get('chemin')} ({binary.get('octets')} o)")
        docker_part = section.get("docker") or {}
        if docker_part:
            print(f"  container    : {docker_part.get('container')} "
                  f"({docker_part.get('image')})")
            print(f"  volume hôte  : {docker_part.get('host_path') or '?'}")
            content = docker_part.get("content") or []
            if content:
                print(f"  contenu      : {', '.join(content[:15])}"
                      f"{' …' if len(content) > 15 else ''}")
            devices = docker_part.get("devices") or []
            if devices:
                print(f"  devices      : {', '.join(devices)}")

    mqtt = report.get("mqtt") or {}
    if mqtt:
        print("\n── MQTT ──────────────────────────────────────────────────────")
        print(f"  broker       : {mqtt.get('host')}:{mqtt.get('port')} "
              f"(accessible={mqtt.get('accessible')}, anonyme={mqtt.get('anonyme')})")
        if mqtt.get("erreur"):
            print(f"  erreur       : {mqtt['erreur'][:140]}")
        if mqtt.get("arborescences"):
            print("  topics       : " + ", ".join(
                f"{root} ({count})" for root, count in mqtt["arborescences"].items()))
        print(f"  z2m bridge   : {mqtt.get('z2m_bridge_present')}")

    warnings = report.get("warnings") or []
    if warnings:
        print("\n── Avertissements ────────────────────────────────────────────")
        for warning in warnings:
            print(f"  ! {warning}")


def stage_zigbee(run) -> dict:
    raw = zigbee.collect(run.cfg)
    resultat = zigbee.render(run, raw)
    # Clé réseau et backup du coordinateur ne sont pas publiés en MQTT : ils
    # viennent des fichiers du plugin, donc uniquement si le SSH est disponible.
    if run.ssh is not None:
        store = run.root / "07-zigbee" / "raw" / "store"
        store.mkdir(parents=True, exist_ok=True)
        info = zigbee.collect_files(run.cfg, run.ssh, store, log=run.log)
        zigbee.render_files(run, info)
        run.record_dir("07-zigbee/raw/store")
        resultat["fichiers_plugin"] = len(info.get("fichiers") or [])
        resultat["coordinator_backup"] = info.get("coordinator_backup")
    return resultat


def stage_zwave(run) -> dict:
    ssh = run.ssh
    if ssh is None:
        raise RuntimeError("accès SSH requis : le store de Zwave-JS-UI n'est "
                           "accessible que sur le serveur")
    raw_dir = run.root / "06-zwave" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw = zwave.collect(run.cfg, ssh, raw_dir, log=run.log)
    result = zwave.render(run, raw)
    run.record_dir("06-zwave/raw")
    return result


def stage_jeedom(run) -> dict:
    # Le SQL complète l'API (variables, interactions, table de configuration) :
    # son absence dégrade l'export sans le bloquer.
    data = jeedom.collect(run.cfg, sql=run.sql, log=run.log)
    return jeedom.render(run, data)


# clé, libellé, fonction, condition d'activation
# L'ordre compte : Zigbee et Z-Wave avant Jeedom, pour que les fiches
# d'équipement puissent référencer la configuration réelle des modules.
STAGES = [
    ("systeme", "Matériel et système hôte", systeme.run_stage,
     lambda cfg: cfg.get("ssh.enabled", True)),
    ("zigbee", "Zigbee2MQTT (via MQTT)", stage_zigbee,
     lambda cfg: cfg.get("zigbee2mqtt.enabled", True)),
    ("zwave", "Z-Wave (store Zwave-JS-UI)", stage_zwave,
     lambda cfg: cfg.get("zwave_js_ui.enabled", True)),
    ("jeedom", "Cœur Jeedom (API + SQL)", stage_jeedom,
     lambda cfg: bool(cfg.get("jeedom.api_key"))),
    ("base", "Base de données (dumps SQL)", database.run_stage,
     lambda cfg: cfg.get("ssh.enabled", True)),
    ("filesystem", "Filesystem (sauvegarde native + archive ciblée)",
     filesystem.run_stage, lambda cfg: cfg.get("ssh.enabled", True)),
    ("reprovisioning", "Guide de reconstruction et inventaire",
     reprovisioning.run_stage, lambda cfg: True),
]


# Une étape peut avoir besoin de ce qu'une autre dépose dans run.data.
DEPENDANCES = {"reprovisioning": ("zigbee", "zwave", "jeedom")}


def cmd_analyse(args) -> int:
    """Analyse croisée d'un export existant : dépendances et rôles."""
    cible = Path(args.export) if args.export else _dernier_export(args)
    if cible is None:
        print("✗ aucun export trouvé — lance d'abord : python jeedom_smart_export.py export",
              file=sys.stderr)
        return 2
    intentions = Path(args.intentions) if args.intentions else ROOT / "intentions.yaml"
    if args.forcer and not (args.enrichir or args.simuler):
        print("--forcer ne concerne que la rédaction : sans --enrichir, il n'a aucun "
              "effet.", file=sys.stderr)
    redacteur, confidentialite = None, None
    if args.enrichir or args.simuler:
        try:
            cfg = Config.load(args.config)
        except FileNotFoundError:
            cfg = None
        if cfg is not None:
            # Les règles de confidentialité de l'export s'appliquent aussi à ce
            # qui est transmis au modèle.
            from exporter.redact import Redactor

            confidentialite = Redactor(cfg)
        fournisseur = (args.fournisseur
                       or (cfg.get("llm.provider") if cfg else None) or "anthropic")
        modele = args.modele or (cfg.get("llm.model") if cfg else None) or llm.MODELE_DEFAUT
        # Un identifiant Claude n'existe pas dans Ollama : le garder tel quel ferait
        # échouer la vérification sur un « modèle absent » déroutant. Sans --modele
        # explicite, on retombe sur le modèle local par défaut.
        if fournisseur == "ollama" and modele.startswith("claude-") and not args.modele:
            modele = llm.MODELE_LOCAL_DEFAUT
        redacteur = llm.Redacteur(
            modele=modele,
            effort=(cfg.get("llm.effort") if cfg else None) or "medium",
            cle_api=(cfg.get("llm.api_key") if cfg else "") or "",
            jeton_porteur=(cfg.get("llm.auth_token") if cfg else "") or "",
            fournisseur=fournisseur,
            region=(cfg.get("llm.aws_region") if cfg else "") or "",
            profil_aws=(cfg.get("llm.aws_profile") if cfg else "") or "",
            base_url=(cfg.get("llm.base_url") if cfg else "") or "",
            num_ctx=(cfg.get("llm.num_ctx") if cfg else 0) or llm.NUM_CTX_DEFAUT,
            keep_alive=(cfg.get("llm.keep_alive") if cfg else "") or llm.KEEP_ALIVE_DEFAUT,
            ignorer_cache=args.forcer,
            cache=ROOT / ((cfg.get("llm.cache_dir") if cfg else None) or ".cache/llm"),
            simuler=args.simuler,
            log=lambda m: print(f"  {m}"),
        )
        try:
            redacteur.verifier()
        except llm.LlmIndisponible as exc:
            print(f"✗ enrichissement impossible : {exc}", file=sys.stderr)
            return 2
        # `effort` n'existe que sur les Claude récents : l'afficher ailleurs annonce
        # un réglage qui n'est pas envoyé.
        if args.forcer:
            print("  --forcer : le cache disque est ignoré en lecture, tout est "
                  "rédigé à neuf")
        detail = (f" (effort {redacteur.effort})"
                  if llm.capacites(redacteur.modele)["effort"] else " (modèle local)"
                  if fournisseur == "ollama" else "")
        print(f"  rédaction par {redacteur.modele}{detail}"
              + (" — SIMULATION, aucun appel" if args.simuler else ""))
    print(f"→ Analyse de {cible}\n")
    resultat = analyse.executer(cible, intentions=intentions,
                                log=lambda m: print(f"  {m}"),
                                redacteur=redacteur, limite=args.limite,
                                confidentialite=confidentialite)
    print(f"\nFiches enrichies dans {cible}, transverses dans {cible / '11-analyse'}")
    for clef, valeur in resultat.items():
        if clef == "depense":
            print("  dépense :")
            for poste, montant in valeur.items():
                print(f"    {poste:28} {montant}")
        else:
            print(f"  {clef:22} {valeur}")
    return 0


def _dernier_export(args) -> Path | None:
    """Dernier export en date, d'après la configuration si elle est lisible."""
    base = ROOT / "export"
    try:
        base = Path(Config.load(args.config).get("output.path", "./export"))
        if not base.is_absolute():
            base = ROOT / base
    except FileNotFoundError:
        pass
    lien = base / "latest"
    if lien.is_dir():
        return lien.resolve()
    candidats = sorted(p for p in base.glob("*") if p.is_dir() and (p / "MANIFEST.json").is_file())
    return candidats[-1] if candidats else None


def cmd_export(args) -> int:
    cfg = Config.load(args.config)
    run = ExportRun(cfg, ROOT)
    only = set(args.only or [])
    for etape in list(only):
        requises = set(DEPENDANCES.get(etape, ())) - only
        if requises:
            only |= requises
            print(f"  ↳ `{etape}` nécessite {', '.join(sorted(requises))} : "
                  f"ces étapes sont ajoutées")
    print(f"→ Export vers {run.root}\n")
    executed = 0
    for key, label, function, enabled in STAGES:
        if only and key not in only:
            continue
        if not enabled(cfg):
            run.log(f"⊘ {label} : désactivé dans la configuration")
            continue
        executed += 1
        with run.stage(key, label) as entry:
            entry.update(function(run) or {})
    root = run.finalize()
    if not executed:
        print("\nAucune étape exécutée.")
        return 1
    failed = [e["libelle"] for e in run.manifest["etapes"].values()
              if e["statut"] == "échec"]
    print(f"\nExport terminé : {root}")
    print(f"Fichiers produits : {len(run.manifest['fichiers'])}")
    if failed:
        print(f"Étapes en échec : {', '.join(failed)}")
        return 1
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="jeedom_smart_export",
        description="Sauvegarde et documentation d'une installation Jeedom",
    )
    parser.add_argument("-c", "--config", default=str(ROOT / "config.yaml"),
                        help="chemin du fichier de configuration (défaut : ./config.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="découvre la topologie, ne modifie rien")
    p_probe.add_argument("-o", "--output", help="dossier du rapport (défaut : ./probe)")
    p_probe.set_defaults(func=cmd_probe)

    p_export = sub.add_parser("export", help="export complet")
    p_export.add_argument("--only", action="append",
                          choices=[key for key, _, _, _ in STAGES],
                          help="limite l'export à cette ou ces étapes (répétable)")
    p_export.set_defaults(func=cmd_export)

    p_analyse = sub.add_parser(
        "analyse",
        help="analyse croisée d'un export existant : dépendances, rôles, chaînes")
    p_analyse.add_argument("export", nargs="?",
                           help="dossier d'export à analyser (défaut : le plus récent)")
    p_analyse.add_argument("--intentions",
                           help="fichier YAML d'intentions rédigées à la main "
                                "(défaut : ./intentions.yaml)")
    p_analyse.add_argument("--enrichir", action="store_true",
                           help="fait rédiger la documentation fonctionnelle par un "
                                "LLM (distant : consomme des jetons ; local avec "
                                "--fournisseur ollama : gratuit)")
    p_analyse.add_argument("--simuler", action="store_true",
                           help="construit les prompts et chiffre le coût sans "
                                "appeler l'API")
    p_analyse.add_argument("--modele",
                           help="modèle de rédaction, s'il diffère de llm.model "
                                "(utile quand un justificatif ne donne accès qu'à "
                                "certains modèles)")
    p_analyse.add_argument("--fournisseur", choices=("anthropic", "bedrock", "ollama"),
                           help="fournisseur de rédaction, s'il diffère de "
                                "llm.provider — évite d'éditer config.yaml pour un "
                                "essai. « ollama » choisit qwen2.5:7b par défaut")
    p_analyse.add_argument("--forcer", action="store_true",
                           help="rédige tout à neuf en ignorant le cache disque, même "
                                "si l'export n'a pas changé ; les réponses obtenues "
                                "remplacent les entrées du cache")
    p_analyse.add_argument("--limite", type=int, default=0,
                           help="limite le nombre d'équipements et de scénarios "
                                "rédigés (essai à petite échelle)")
    p_analyse.set_defaults(func=cmd_analyse)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FileNotFoundError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrompu.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

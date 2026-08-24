"""Client LLM pour l'enrichissement documentaire.

Trois fournisseurs derrière une seule interface : l'API Anthropic, Amazon Bedrock, et
Ollama pour un modèle local. Seul le transport diffère ; schémas, cache disque et
comptabilité sont communs.

Trois exigences guident ce module :

- **ne pas payer deux fois** : chaque réponse est mise en cache sur disque, indexée
  par une empreinte des faits envoyés et de la version du prompt. Relancer un
  enrichissement après un export identique ne coûte rien et ne fait pas varier
  les textes ;
- **rendre la dépense visible avant de la faire** : le mode simulation construit
  tous les prompts, estime les jetons et chiffre le coût sans appeler l'API ;
- **mettre en cache le préfixe côté API** : la compréhension globale de
  l'installation est identique pour tous les appels, donc marquée `cache_control`.
  Elle doit rester strictement stable — aucun horodatage, aucun identifiant
  variable — sinon le cache ne prend jamais.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

MODELE_DEFAUT = "claude-opus-5"

# Sur Amazon Bedrock, les identifiants de modèle portent un préfixe et le client
# est dédié. La table de disponibilité d'Anthropic confirme que tout ce dont ce
# module a besoin y fonctionne : sorties structurées, thinking adaptatif, `effort`
# et mise en cache **manuelle** du préfixe. Seule la mise en cache *automatique*
# (`cache_control` au niveau de la requête) n'y est pas prise en charge — ce module
# place lui-même le marqueur sur le bloc système, donc cela ne le concerne pas.
PREFIXE_BEDROCK = "anthropic."

# Ollama : modèle local, coût nul, mais la génération est le facteur limitant.
# Deux points mesurés sur un M1 16 Go avec qwen2.5:7b en Q4 :
# - l'ingestion du préfixe coûte 114 s la première fois, puis 3 à 5 s : Ollama
#   réutilise son cache de contexte tant que le préfixe est identique **et** que le
#   modèle reste chargé. D'où `keep_alive` : si le modèle est déchargé entre deux
#   appels, chaque appel repaie l'ingestion complète ;
# - `num_ctx` doit couvrir préfixe + faits + sortie, sinon Ollama tronque le début
#   du prompt sans le dire. Le tokeniseur de Qwen est moins efficace en français
#   que celui de Claude : 30 000 caractères y font 11 000 jetons, pas 8 300. Le pire
#   cas mesuré sur l'installation de référence : préfixe 13 400 jetons (consigne +
#   inventaire + compréhension d'ensemble, celle-ci bornée) + faits 2 800 + sortie
#   1 600 ≈ 17 800. D'où le défaut ci-dessous, qui laisse un quart de marge.
#
#   Ne pas le régler trop haut « pour être tranquille » : le cache d'attention est
#   alloué d'avance, environ 1 Go par 16 000 jetons. Sur une machine de 16 Go où le
#   modèle occupe déjà 4,7 Go, une fenêtre de 32 768 jetons a suffi à faire swapper —
#   et la génération s'effondre bien plus sûrement qu'avec une fenêtre juste.
OLLAMA_DEFAUT = "http://localhost:11434"
MODELE_LOCAL_DEFAUT = "qwen2.5:7b"
NUM_CTX_DEFAUT = 24576
KEEP_ALIVE_DEFAUT = "30m"

# Tarifs en dollars par million de jetons (Claude Opus 5)
TARIFS = {
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}
FACTEUR_ECRITURE_CACHE = 1.25
FACTEUR_LECTURE_CACHE = 0.1
VERSION_PROMPT = "2"
# Au-delà, insister n'a plus de sens : la cause est structurelle, pas passagère.
ECHECS_AVANT_ABANDON = 3

# Le thinking adaptatif et le paramètre `effort` n'existent que sur les modèles
# 4.6 et suivants : les envoyer ailleurs provoque un 400. Les sorties structurées,
# elles, sont acceptées partout.
MODELES_MODERNES = ("claude-fable-5", "claude-mythos-5", "claude-opus-5",
                    "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6",
                    "claude-sonnet-5", "claude-sonnet-4-6")


def capacites(modele: str) -> dict:
    """Capacités du modèle, indépendamment du fournisseur.

    Le préfixe Bedrock est retiré avant comparaison : sans cela, un
    `anthropic.claude-opus-5` serait pris pour un modèle ancien et perdrait le
    thinking adaptatif, que Bedrock prend pourtant en charge.
    """
    nu = modele.replace(PREFIXE_BEDROCK, "", 1)
    if not nu.startswith("claude-"):
        return {"thinking": False, "effort": False}
    moderne = any(nu.startswith(m) for m in MODELES_MODERNES)
    return {"thinking": moderne, "effort": moderne}


class LlmIndisponible(RuntimeError):
    pass


@dataclass
class Depense:
    appels: int = 0
    secondes: float = 0.0
    depuis_cache_disque: int = 0
    jetons_entree: int = 0
    jetons_cache_ecrits: int = 0
    jetons_cache_lus: int = 0
    jetons_sortie: int = 0
    echecs: list = field(default_factory=list)

    def cout(self, modele: str) -> float:
        # Modèle local : aucun coût par jeton.
        if not modele.startswith(("claude-", PREFIXE_BEDROCK)):
            return 0.0
        # Les tarifs ci-dessous sont ceux de l'API Anthropic. Sur Bedrock la
        # facturation est celle d'AWS : l'estimation reste un ordre de grandeur.
        entree, sortie = TARIFS.get(modele.replace(PREFIXE_BEDROCK, ""),
                                    TARIFS[MODELE_DEFAUT])
        return (
            self.jetons_entree / 1e6 * entree
            + self.jetons_cache_ecrits / 1e6 * entree * FACTEUR_ECRITURE_CACHE
            + self.jetons_cache_lus / 1e6 * entree * FACTEUR_LECTURE_CACHE
            + self.jetons_sortie / 1e6 * sortie
        )

    def resume(self, modele: str) -> dict:
        return {
            "appels": self.appels,
            "servis_par_le_cache_disque": self.depuis_cache_disque,
            "jetons_entree": self.jetons_entree,
            "jetons_cache_ecrits": self.jetons_cache_ecrits,
            "jetons_cache_lus": self.jetons_cache_lus,
            "jetons_sortie": self.jetons_sortie,
            "cout_estime_usd": round(self.cout(modele), 4),
            "echecs": len(self.echecs),
            # Le temps n'est mesuré que pour un modèle local, où il remplace le coût.
            **({"duree_totale_s": round(self.secondes, 1)} if self.secondes else {}),
        }


class Redacteur:
    """Appelle le modèle, avec cache disque et comptabilité."""

    def __init__(self, modele: str = MODELE_DEFAUT, effort: str = "medium",
                 cle_api: str = "", cache: Path | None = None,
                 simuler: bool = False, log=print, jeton_porteur: str = "",
                 base_url: str = "", fournisseur: str = "anthropic",
                 region: str = "", profil_aws: str = "",
                 num_ctx: int = NUM_CTX_DEFAUT, keep_alive: str = KEEP_ALIVE_DEFAUT,
                 ignorer_cache: bool = False):
        self.fournisseur = (fournisseur or "anthropic").lower()
        self.region = region
        self.profil_aws = profil_aws
        self.num_ctx = int(num_ctx or NUM_CTX_DEFAUT)
        self.keep_alive = keep_alive or KEEP_ALIVE_DEFAUT
        self.modele = self._normaliser_modele(modele or MODELE_DEFAUT)
        self.effort = effort or "medium"
        self.simuler = simuler
        self.log = log
        self.cache = Path(cache) if cache else None
        if self.cache:
            self.cache.mkdir(parents=True, exist_ok=True)
        # Ignorer le cache en **lecture** seulement : les réponses obtenues y sont
        # tout de même écrites, donc la passe suivante en profite. Préférable à un
        # effacement du dossier, qui perdrait aussi les fiches non régénérées.
        self.ignorer_cache = ignorer_cache
        self.depense = Depense()
        self._valider = None
        # Vrai si le dernier appel a été arrêté sur la longueur. Permet à l'appelant
        # de retenter là où la coupure porte à conséquence.
        self.dernier_tronque = False
        self._dernier_echec = None
        self._echecs_consecutifs = 0
        self._prefixes_vus = set()
        self._client = None
        self._cle = cle_api or os.environ.get("ANTHROPIC_API_KEY", "")
        # Jeton porteur : pour une passerelle LLM qui s'authentifie en Bearer plutôt
        # qu'avec une clé d'API Anthropic. Envoyé dans l'en-tête `Authorization`.
        self._jeton = jeton_porteur or os.environ.get("ANTHROPIC_AUTH_TOKEN", "")
        self._base_url = base_url or os.environ.get("ANTHROPIC_BASE_URL", "")

    def _encaisser_echec(self, etiquette: str, exc: Exception) -> None:
        """Journalise une rédaction ratée, et abandonne si elle rate toujours pareil.

        Une panne d'authentification ou un service arrêté ne se corrige pas en
        insistant : sans ce garde-fou, une passe de 275 appels répète 275 fois le même
        avertissement avant de rendre un export sans une ligne de prose. Trois échecs
        consécutifs de même nature suffisent à conclure.
        """
        message = str(exc)
        self.depense.echecs.append(f"{etiquette or 'appel'} : {message}")
        self.log(f"⚠ rédaction impossible ({etiquette}) : {message[:160]}")

        signature = message[:80]
        if signature == self._dernier_echec:
            self._echecs_consecutifs += 1
        else:
            self._dernier_echec, self._echecs_consecutifs = signature, 1
        if self._echecs_consecutifs >= ECHECS_AVANT_ABANDON:
            raise LlmIndisponible(
                f"{self._echecs_consecutifs} échecs consécutifs de même nature — "
                f"abandon de la rédaction. Cause : {message[:200]}")

    def _normaliser_modele(self, modele: str) -> str:
        """Ajoute le préfixe attendu par Bedrock, sans le doubler."""
        if self.fournisseur == "bedrock" and not modele.startswith(PREFIXE_BEDROCK):
            return PREFIXE_BEDROCK + modele
        return modele

    # -- disponibilité -----------------------------------------------------
    @property
    def client(self):
        if self._client is not None:
            return self._client
        try:
            import anthropic
        except ImportError as exc:
            raise LlmIndisponible(
                "le paquet `anthropic` est requis pour ce fournisseur : "
                "pip install -r requirements-anthropic.txt — ou basculer sur un "
                "modèle local avec --fournisseur ollama, qui n'en a pas besoin"
            ) from exc
        if self.fournisseur == "bedrock":
            return self._client_bedrock(anthropic)

        parametres = {}
        if self._cle:
            parametres["api_key"] = self._cle
            # Si une clé et un jeton porteur coexistent, le SDK envoie les deux
            # en-têtes et l'API rejette la requête. La clé explicite gagne : on
            # neutralise le jeton pour ce processus seulement.
            if os.environ.get("ANTHROPIC_AUTH_TOKEN"):
                os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
                self.log("ANTHROPIC_AUTH_TOKEN ignoré : une clé d'API est configurée "
                         "(envoyer les deux fait échouer la requête)")
        elif self._jeton:
            parametres["auth_token"] = self._jeton
        if self._base_url:
            parametres["base_url"] = self._base_url
        try:
            # Sans identifiant explicite, le SDK résout lui-même : variables
            # d'environnement, puis profil écrit par `ant auth login`.
            self._client = anthropic.Anthropic(**parametres)
        except Exception as exc:  # noqa: BLE001 - remonté tel quel
            raise LlmIndisponible(f"client Claude inutilisable : {exc}") from exc
        return self._client

    def _client_bedrock(self, anthropic):
        """Client Amazon Bedrock : clé d'API Bedrock, ou identifiants AWS classiques."""
        if not self.region:
            raise LlmIndisponible(
                "llm.aws_region est requis pour Bedrock (exemple : eu-west-3)")
        parametres = {"aws_region": self.region}
        if self._cle:
            parametres["api_key"] = self._cle
        if self.profil_aws:
            parametres["aws_profile"] = self.profil_aws
        if self._base_url:
            parametres["base_url"] = self._base_url
        try:
            self._client = anthropic.AnthropicBedrockMantle(**parametres)
        except Exception as exc:  # noqa: BLE001 - remonté tel quel
            raise LlmIndisponible(f"client Bedrock inutilisable : {exc}") from exc
        return self._client

    def verifier(self) -> None:
        """Échoue tôt et clairement si aucun identifiant n'est disponible."""
        if self.simuler:
            return
        if self.fournisseur == "ollama":
            racine = self._base_url or OLLAMA_DEFAUT
            try:
                reponse = requests.get(f"{racine}/api/tags", timeout=10)
                reponse.raise_for_status()
                disponibles = [m["name"] for m in reponse.json().get("models", [])]
            except requests.RequestException as exc:
                raise LlmIndisponible(
                    f"Ollama injoignable sur {racine} : {exc}. "
                    f"Démarrer le service avec `ollama serve`.") from exc
            if self.modele not in disponibles and f"{self.modele}:latest" not in disponibles:
                raise LlmIndisponible(
                    f"modèle « {self.modele} » absent d'Ollama. "
                    f"Installé : {', '.join(disponibles) or 'aucun'}. "
                    f"Le télécharger avec `ollama pull {self.modele}`.")
            self.log(f"Ollama {racine} — modèle {self.modele}, "
                     f"num_ctx {self.num_ctx}, keep_alive {self.keep_alive}")
            return
        if self.fournisseur == "bedrock":
            if not (self._cle or self.profil_aws
                    or os.environ.get("AWS_ACCESS_KEY_ID")
                    or os.environ.get("AWS_BEARER_TOKEN_BEDROCK")):
                self.log("aucune clé Bedrock ni identifiant AWS : le client tentera "
                         "la chaîne d'authentification AWS par défaut")
        elif not self._cle and not self._jeton:
            # Un profil `ant auth login` reste possible : on laisse le SDK trancher.
            self.log("ni clé d'API ni jeton porteur — le SDK tentera un profil local "
                     "(`ant auth login`). Noter que CLAUDE_CODE_OAUTH_TOKEN, produit "
                     "par `claude setup-token`, n'est pas lu par le SDK.")
        self.client  # noqa: B018 - déclenche l'initialisation et ses erreurs

    # -- appel -------------------------------------------------------------
    def rediger(self, prefixe: str, faits: str, schema: dict | None = None,
                max_tokens: int = 2000, etiquette: str = "",
                valider=None) -> dict | str | None:
        """Une rédaction. `prefixe` est mis en cache côté API et sur disque.

        `valider` est un prédicat facultatif : une réponse qui ne le satisfait pas
        est renvoyée quand même — l'appelant décide quoi en faire et le journalise —
        mais n'est **pas** mise en cache, et une entrée déjà en cache qui ne le
        satisfait plus est supprimée. Sans cela une rédaction ratée serait figée sur
        disque : relancer la passe la resservirait à l'identique au lieu de retenter,
        et il faudrait aller supprimer son fichier à la main.
        """
        self._valider = valider
        self.dernier_tronque = False
        empreinte = _empreinte(self.modele,
                               self.effort if capacites(self.modele)["effort"] else "-",
                               prefixe, faits, schema, max_tokens)
        depuis_cache = None if self.ignorer_cache else self._lire_cache(empreinte)
        if depuis_cache is not None and valider and not valider(depuis_cache):
            self._oublier_cache(empreinte)
            self.log(f"cache écarté ({etiquette}) : rédaction précédente inutilisable, "
                     f"nouvelle tentative")
            depuis_cache = None
        if depuis_cache is not None:
            self.depense.depuis_cache_disque += 1
            return depuis_cache

        if self.simuler:
            self.depense.appels += 1
            jetons_prefixe = _estimer(prefixe)
            # Le premier appel d'un préfixe donné l'écrit dans le cache ; les
            # suivants le relisent à un dixième du prix.
            empreinte_prefixe = hashlib.sha256(prefixe.encode("utf-8")).hexdigest()
            if empreinte_prefixe in self._prefixes_vus:
                self.depense.jetons_cache_lus += jetons_prefixe
            else:
                self._prefixes_vus.add(empreinte_prefixe)
                self.depense.jetons_cache_ecrits += jetons_prefixe
            self.depense.jetons_entree += _estimer(faits)
            self.depense.jetons_sortie += max_tokens // 4
            return None

        aptitudes = capacites(self.modele)
        if self.fournisseur == "ollama":
            return self._rediger_ollama(prefixe, faits, schema, max_tokens,
                                        etiquette, empreinte)

        parametres = {
            "model": self.modele,
            "max_tokens": max_tokens,
            "system": [{"type": "text", "text": prefixe,
                        "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": faits}],
        }
        if aptitudes["thinking"]:
            parametres["thinking"] = {"type": "adaptive"}
        sortie = {}
        if aptitudes["effort"]:
            sortie["effort"] = self.effort
        if schema:
            sortie["format"] = {"type": "json_schema", "schema": schema}
        if sortie:
            parametres["output_config"] = sortie
        try:
            reponse = self._appeler(parametres)
        except LlmIndisponible:
            # Clé refusée, modèle inconnu, droits manquants : rien ne changera au
            # 275e essai. On laisse remonter.
            raise
        except Exception as exc:  # noqa: BLE001 - une rédaction ratée n'arrête rien
            self._encaisser_echec(etiquette, exc)
            return None

        usage = reponse.usage
        self.depense.appels += 1
        self.depense.jetons_entree += getattr(usage, "input_tokens", 0) or 0
        self.depense.jetons_cache_ecrits += getattr(usage, "cache_creation_input_tokens", 0) or 0
        self.depense.jetons_cache_lus += getattr(usage, "cache_read_input_tokens", 0) or 0
        self.depense.jetons_sortie += getattr(usage, "output_tokens", 0) or 0

        if reponse.stop_reason == "refusal":
            details = getattr(reponse, "stop_details", None)
            self.depense.echecs.append(
                f"{etiquette} : refus ({getattr(details, 'category', 'sans catégorie')})")
            return None

        # Même angle mort que côté Ollama : une réponse arrêtée sur la longueur est
        # valide et incomplète. Sans ce contrôle, une liste tronquée passe pour
        # exhaustive.
        tronque = self.dernier_tronque = reponse.stop_reason == "max_tokens"
        if tronque:
            self.depense.echecs.append(
                f"{etiquette} : réponse coupée à {parametres.get('max_tokens')} jetons")
            self.log(f"⚠ {etiquette} : réponse coupée sur la longueur — "
                     f"contenu incomplet, non mise en cache")

        texte = next((b.text for b in reponse.content if b.type == "text"), "")
        resultat = _decoder(texte) if schema else texte.strip()
        if resultat is not None and not tronque:
            self._ecrire_cache(empreinte, resultat)
        return resultat

    def _rediger_ollama(self, prefixe: str, faits: str, schema, max_tokens: int,
                        etiquette: str, empreinte: str):
        """Appel à un modèle local. Le préfixe doit rester identique d'un appel à
        l'autre : c'est ce qui permet à Ollama de réutiliser son cache de contexte
        et de faire tomber l'ingestion de deux minutes à quelques secondes."""
        racine = self._base_url or OLLAMA_DEFAUT
        corps = {
            "model": self.modele,
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {"num_ctx": self.num_ctx, "temperature": 0.3,
                        "num_predict": max_tokens},
            "messages": [{"role": "system", "content": prefixe},
                         {"role": "user", "content": faits}],
        }
        if schema:
            corps["format"] = schema

        depart = time.monotonic()
        try:
            reponse = requests.post(f"{racine}/api/chat", json=corps, timeout=1800)
            reponse.raise_for_status()
            donnees = reponse.json()
        except (requests.RequestException, ValueError) as exc:
            self._encaisser_echec(etiquette, exc)
            return None

        duree = time.monotonic() - depart
        self.depense.appels += 1
        self.depense.secondes += duree
        self.depense.jetons_entree += donnees.get("prompt_eval_count") or 0
        self.depense.jetons_sortie += donnees.get("eval_count") or 0

        # Un prompt tronqué produit un texte plausible mais amputé : mieux vaut le
        # savoir que de documenter à partir d'un contexte incomplet.
        consommes = (donnees.get("prompt_eval_count") or 0) + (donnees.get("eval_count") or 0)
        if consommes >= self.num_ctx - 32:
            self.log(f"⚠ {etiquette} : contexte saturé ({consommes}/{self.num_ctx}) — "
                     f"augmenter llm.num_ctx")

        # Sortie coupée sur la longueur : la réponse est syntaxiquement valide mais
        # incomplète — une liste s'arrête au milieu sans que rien ne l'indique.
        tronque = self.dernier_tronque = donnees.get("done_reason") == "length"
        if tronque:
            self.depense.echecs.append(f"{etiquette} : réponse coupée à {max_tokens} jetons")
            self.log(f"⚠ {etiquette} : réponse coupée à {max_tokens} jetons — "
                     f"contenu incomplet, non mise en cache")

        texte = ((donnees.get("message") or {}).get("content") or "").strip()
        resultat = _decoder(texte) if schema else texte
        if resultat is None and texte:
            # Ne diagnostiquer un défaut de schéma que si un schéma était demandé :
            # sur du texte libre, l'échec est ailleurs.
            self.depense.echecs.append(f"{etiquette} : réponse non conforme au schéma")
            self.log(f"⚠ {etiquette} : réponse hors schéma ({texte[:80]}…)")
        elif resultat is not None and not tronque:
            self._ecrire_cache(empreinte, resultat)
        return resultat

    def _appeler(self, parametres: dict):
        """Streaming : les réponses longues dépasseraient le délai HTTP."""
        import anthropic

        try:
            with self.client.messages.stream(**parametres) as flux:
                return flux.get_final_message()
        except anthropic.NotFoundError as exc:
            raise LlmIndisponible(f"modèle inconnu : {self.modele}") from exc
        except anthropic.AuthenticationError as exc:
            raise LlmIndisponible("clé API refusée") from exc
        except TypeError as exc:
            # Le SDK refuse de construire la requête faute d'identifiant. Il n'y a
            # pas d'appel réseau, donc pas de code HTTP : seul le message le dit.
            if "authentication method" in str(exc):
                raise LlmIndisponible(
                    "aucun identifiant utilisable pour l'API Anthropic — renseigner "
                    "`llm.api_key`, ou passer sur un modèle local avec "
                    "`--fournisseur ollama`") from exc
            raise
        except anthropic.PermissionDeniedError as exc:
            raise LlmIndisponible("clé API sans les droits nécessaires") from exc
        except anthropic.RateLimitError:
            raise
        except anthropic.APIStatusError:
            raise
        except anthropic.APIConnectionError:
            raise

    # -- cache disque ------------------------------------------------------
    def _fichier_cache(self, empreinte: str) -> Path | None:
        return self.cache / f"{empreinte}.json" if self.cache else None

    def _lire_cache(self, empreinte: str):
        fichier = self._fichier_cache(empreinte)
        if not fichier or not fichier.is_file():
            return None
        try:
            return json.loads(fichier.read_text(encoding="utf-8"))["resultat"]
        except (ValueError, KeyError):
            return None

    def _ecrire_cache(self, empreinte: str, resultat) -> None:
        # Une réponse que l'appelant juge inutilisable n'a pas sa place sur disque :
        # la mettre en cache reviendrait à graver l'échec.
        if self._valider and not self._valider(resultat):
            return
        fichier = self._fichier_cache(empreinte)
        if not fichier:
            return
        fichier.write_text(json.dumps({"modele": self.modele, "resultat": resultat},
                                      ensure_ascii=False, indent=1), encoding="utf-8")

    def _oublier_cache(self, empreinte: str) -> None:
        fichier = self._fichier_cache(empreinte)
        if fichier and fichier.is_file():
            fichier.unlink()


def _empreinte(modele: str, effort: str, prefixe: str, faits: str,
               schema: dict | None, max_tokens: int = 0) -> str:
    graine = json.dumps([VERSION_PROMPT, modele, effort, prefixe, faits, schema,
                         max_tokens],
                        sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(graine.encode("utf-8")).hexdigest()[:32]


def _estimer(texte: str) -> int:
    """Estimation locale, pour chiffrer sans appeler l'API.

    Le français consomme environ un jeton pour 3,6 caractères. C'est un ordre de
    grandeur : le décompte exact demanderait `messages.count_tokens`, qui est
    lui-même un appel réseau.
    """
    return max(1, int(len(texte or "") / 3.6))


def _decoder(texte: str):
    try:
        return json.loads(texte)
    except ValueError:
        debut, fin = texte.find("{"), texte.rfind("}")
        if debut >= 0 and fin > debut:
            try:
                return json.loads(texte[debut:fin + 1])
            except ValueError:
                return None
        return None

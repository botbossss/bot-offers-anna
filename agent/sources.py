"""Collecte déterministe des offres (graduate programmes, postes juniors à temps plein) via les API
carrières publiques (Workday, SmartRecruiters, RSS), filtrées sur l'intitulé et le lieu.

Les entreprises sans API et les job boards sont explorés par Claude (WebSearch / WebFetch)."""

from __future__ import annotations

import html
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from common import CONFIG, http_json, norm, truncate

TAG_RE = re.compile(r"<[^>]+>")


def html_to_text(raw: str) -> str:
    text = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", raw or "", flags=re.I)
    text = html.unescape(TAG_RE.sub(" ", text))
    text = re.sub(r"[ \t ]+", " ", text)
    return re.sub(r" *\n[\s]*", "\n", text).strip()


def _has(title_n: str, words: list[str], keys: list[str], exact: bool = False) -> bool:
    """Vrai si un mot-clé est un début de mot de l'intitulé (un mot entier si `exact`), ou une
    expression de plusieurs mots présente telle quelle."""
    for k in map(norm, keys):
        if " " in k and f" {k} " in f" {title_n} ":
            return True
        if " " not in k and any((w == k) if exact else
                                (w.startswith(k) and not w.startswith(("internal", "international")))
                                for w in words):
            return True
    return False


def type_offre(title: str) -> str | None:
    """Type d'offre d'après l'INTITULÉ : « graduate », « emploi » (poste junior à temps plein, CDI ou
    CDD précisé ensuite par Claude) ou None si l'offre est hors cible. Les stages sont exclus."""
    title_n = norm(title)
    words = title_n.split()
    if _has(title_n, words, CONFIG["mots_graduate"]):
        return None if _has(title_n, words, CONFIG["exclure_graduate"], exact=True) else "graduate"
    if _has(title_n, words, CONFIG["mots_stage"]):
        return None
    if _has(title_n, words, CONFIG["exclure_titre"], exact=True):
        return None
    if _has(title_n, words, CONFIG["metier_titre"]):
        return "emploi"
    if _has(title_n, words, CONFIG["role_titre"]) and _has(title_n, words, CONFIG["domaine_titre"]):
        return "emploi"
    return None


def in_target_location(lieu: str, pays: str) -> bool:
    """Vrai si le lieu est dans un pays ou une ville cible, ou s'il est inconnu ou multiple
    (Claude tranchera). Un mot-clé d'une lettre ou deux (« es », « nl ») doit être un mot entier."""
    text = norm(f"{lieu} {pays}")
    if not text or re.search(r"\b\d+ (locations?|ubicaciones|locaties|locaciones)\b", text) or "multiple" in text:
        return True
    padded = f" {text} "
    return any(f" {norm(k)} " in padded for k in CONFIG["lieux_cibles"])


def looks_relevant(title: str, description: str = "", with_metier: bool = True) -> bool:
    """Pré-filtre gratuit avant Claude. Les emplois ont déjà le métier dans l'intitulé ; pour les
    graduate programmes, le métier peut n'être que dans la description."""
    kind = type_offre(title)
    if kind is None:
        return False
    if kind == "emploi" or not with_metier:
        return True
    low = norm(f"{title} {description}")
    return any(norm(k) in low for k in CONFIG["mots_cles_metier"])


WD_PAUSE = 1.0  # secondes entre deux appels Workday (au-delà, Workday renvoie 429)


def _wd_call(url: str, data: dict | None = None):
    for attempt in range(5):
        time.sleep(WD_PAUSE)
        try:
            return http_json(url, data=data)
        except Exception as exc:
            if "429" in str(exc) and attempt < 4:
                time.sleep(10 * (attempt + 1))
                continue
            raise


def _wd_list(base: str, query: str, max_pages: int) -> tuple[list[dict], int]:
    posts, offset, total = [], 0, 0
    while True:
        data = _wd_call(f"{base}/jobs", {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": query})
        total = total or data.get("total", 0)
        page = data.get("jobPostings", [])
        posts += page
        offset += 20
        if not page or offset >= total or offset >= max_pages * 20:
            return posts, total


def deja_vu(src: dict, fragment: str) -> bool:
    """Offre déjà notée lors d'un passage précédent (on évite de re-télécharger son détail)."""
    frag = (fragment or "").lower().strip("/")
    return bool(frag) and any(frag in k for k in src.get("_vus", ()))


def workday(src: dict, searches: list[str]) -> list[dict]:
    """Workday : si l'entreprise publie peu d'offres, on lit TOUTE la liste (moins d'appels, rien
    ne manque) ; sinon recherches par mot-clé. Puis détail des offres dont l'intitulé est ciblé."""
    base = f"https://{src['host']}/wday/cxs/{src['tenant']}/{src['site']}"
    max_pages = CONFIG["workday_liste_complete_max"] // 20
    try:
        posts, total = _wd_list(base, "", max_pages)
    except Exception as exc:
        print(f"⚠️  Workday {src['entreprise']} : {exc}")
        return []
    if total > len(posts):  # gros site : on cible
        posts = []
        for query in searches:
            try:
                posts += _wd_list(base, query, 1)[0]
            except Exception as exc:
                print(f"⚠️  Workday {src['entreprise']} « {query} » : {exc}")
    seen, out = set(), []
    for post in posts:
        path, title = post.get("externalPath"), post.get("title", "")
        if not path or path in seen or not looks_relevant(title, with_metier=False) or deja_vu(src, path):
            continue
        seen.add(path)
        try:
            info = _wd_call(base + path)["jobPostingInfo"]
        except Exception as exc:
            # On garde l'offre (intitulé + lien) : Claude ouvrira la page pour la noter.
            print(f"⚠️  Workday détail {path} : {exc} (offre gardée sans description)")
            info = {}
        description = html_to_text(info.get("jobDescription", ""))
        if info and not looks_relevant(title, description):
            continue
        out.append({
            "titre": info.get("title") or title,
            "entreprise": src["entreprise"],
            "lieu": info.get("location") or post.get("locationsText", ""),
            "pays": (info.get("country") or {}).get("descriptor", ""),
            "url": info.get("externalUrl") or f"https://{src['host']}/en-US/{src['site']}{path}",
            "source": f"workday:{src['tenant']}", "contrat_detecte": type_offre(title),
            "publie": info.get("startDate") or post.get("postedOn", ""),
            "description": truncate(description, 6000) or "(description non récupérée : ouvrir l'URL)",
        })
        if len(out) >= CONFIG["max_offres_par_source"]:
            break
    return out


def smartrecruiters(src: dict, searches: list[str]) -> list[dict]:
    """API publique SmartRecruiters : toute la liste des offres (pages de 100), puis détail des
    offres dont l'intitulé est ciblé. `searches` n'est pas utilisé : la liste complète suffit."""
    base = f"https://api.smartrecruiters.com/v1/companies/{src['id']}/postings"
    posts, offset = [], 0
    while offset < 1000:
        try:
            data = http_json(f"{base}?limit=100&offset={offset}")
        except Exception as exc:
            print(f"⚠️  SmartRecruiters {src['entreprise']} : {exc}")
            break
        posts += data.get("content", [])
        offset += 100
        if offset >= data.get("totalFound", 0):
            break
    out = []
    for post in posts:
        if not looks_relevant(post.get("name", ""), with_metier=False) or deja_vu(src, str(post["id"])):
            continue
        try:
            info = http_json(f"{base}/{post['id']}")
        except Exception as exc:
            print(f"⚠️  SmartRecruiters détail {post['id']} : {exc}")
            continue
        sections = (info.get("jobAd") or {}).get("sections") or {}
        description = html_to_text(" ".join((sections.get(k) or {}).get("text", "")
                                            for k in ("jobDescription", "qualifications",
                                                      "additionalInformation")))
        if not looks_relevant(post["name"], description):
            continue
        loc = post.get("location") or {}
        out.append({
            "titre": post["name"], "entreprise": src["entreprise"],
            "lieu": loc.get("city", ""), "pays": (loc.get("country") or "").upper(),
            "url": info.get("postingUrl") or info.get("applyUrl") or "",
            "source": f"smartrecruiters:{src['id']}", "publie": post.get("releasedDate", ""),
            "contrat_detecte": type_offre(post["name"]),
            "description": truncate(description, 6000),
        })
        if len(out) >= CONFIG["max_offres_par_source"]:
            break
    return out


def rss(src: dict, searches: list[str]) -> list[dict]:
    """Flux RSS d'un site carrières : SAP SuccessFactors (…/services/rss/job/?keywords={q}) ou
    Teamtailor (…/jobs.rss, flux complet sans {q})."""
    seen, out = set(), []
    for query in (searches if "{q}" in src["url"] else [""]):
        url = src["url"].replace("{q}", urllib.parse.quote(query))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (job-alerts)"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                root = ET.fromstring(resp.read())
        except Exception as exc:
            print(f"⚠️  RSS {src['entreprise']} « {query} » : {exc}")
            continue
        for item in root.iter("item"):
            link = (item.findtext("link") or "").split("?")[0]
            title = item.findtext("title") or ""
            if not link or link in seen:
                continue
            seen.add(link)
            description = html_to_text(item.findtext("description") or "")
            if not looks_relevant(title, description):
                continue
            # SuccessFactors : titre au format « Intitulé (Ville, Région, PAYS, CP) »
            place = re.search(r"\(([^()]*,[^()]*)\)\s*$", title)
            parts = [p.strip() for p in place[1].split(",")] if place else []
            out.append({
                "titre": title[:place.start()].strip() if place else title,
                "entreprise": src["entreprise"], "lieu": parts[0] if parts else "",
                "pays": parts[-2] if len(parts) >= 3 else "", "url": link,
                "source": f"rss:{urllib.parse.urlsplit(url).netloc}", "publie": item.findtext("pubDate") or "",
                "contrat_detecte": type_offre(title),
                "description": truncate(description, 6000),
            })
            if len(out) >= CONFIG["max_offres_par_source"]:
                return out
    return out


ADAPTERS = {"workday": workday, "smartrecruiters": smartrecruiters, "rss": rss}


def collect(registre: dict, deja_vus: frozenset[str] = frozenset()) -> tuple[list[dict], dict[str, int]]:
    """Interroge l'API de chaque entreprise qui en a une. Renvoie les offres pertinentes NOUVELLES
    (celles dont l'URL figure dans `deja_vus` sont ignorées sans re-télécharger leur détail) et, par
    entreprise, le nombre d'offres nouvelles trouvées (-1 si l'API a échoué)."""
    offres: list[dict] = []
    couverture: dict[str, int] = {}
    searches = registre.get("recherches_api", ["intern"])
    vus = frozenset(k.lower() for k in deja_vus if k)
    for ent in registre.get("entreprises", []):
        api = ent.get("api")
        if not api:
            continue
        adapter = ADAPTERS.get(api.get("type"))
        if adapter is None:
            print(f"⚠️  {ent['nom']} : type d'API inconnu {api.get('type')!r}")
            continue
        try:
            found = adapter({**api, "entreprise": ent["nom"], "_vus": vus}, searches)
        except Exception as exc:  # une source cassée ne doit pas bloquer les autres
            print(f"⚠️  {ent['nom']} : {exc}")
            couverture[ent["nom"]] = -1
            continue
        found = [o for o in found if in_target_location(o.get("lieu", ""), o.get("pays", ""))]
        couverture[ent["nom"]] = len(found)
        print(f"  {ent['nom']} ({api['type']}) : {len(found)} offre(s) pertinente(s)")
        offres += found
    return offres, couverture

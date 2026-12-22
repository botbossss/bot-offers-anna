"""🔎 Chercheur : collecte les offres, les fait noter par Claude, ouvre une issue par offre retenue
et envoie un message Telegram complet par offre retenue.

Trois phases, chacune avec son propre budget Claude (l'une ne mange pas le budget des autres) :
  1. notation  — offres collectées par les API carrières (toujours) ;
  2. cibles    — entreprises de entreprises.json sans API, par lots (mode complet) ;
  3. web libre — job boards et recherches web hors entreprises suivies (mode complet).
Le mode rapide (toutes les heures) ne fait que la phase 1, et seulement s'il y a du nouveau."""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

import retours
from common import (
    CONFIG,
    ROOT,
    GitHub,
    QuotaExhausted,
    commit,
    html_escape,
    load_state,
    norm,
    offre_id,
    read_json_output,
    render,
    run_claude,
    save_offre,
    save_state,
    scrub,
    telegram,
    truncate,
    url_key,
)
from sources import collect

WORK = ROOT / ".work"
REGISTRE_FILE = ROOT / "entreprises.json"
# « complet » : les trois phases. « rapide » : API seules, Claude appelé seulement s'il y a du nouveau.
MODE_RECHERCHE = os.environ.get("MODE_RECHERCHE", "complet").strip() or "complet"
CONTRATS = {"graduate": "Graduate programme", "cdi": "Full-time (permanent)", "cdd": "Full-time (fixed-term)"}
# Priorités du profil (profil.md) : 1 = supply chain, 2 = stratégie, 3 = FP&A.
PRIORITES = {1: "Supply Chain", 2: "Strategy", 3: "FP&A"}


def contrat(o: dict) -> str:
    """Type de contrat normalisé (Claude, sinon détection sur l'intitulé)."""
    c = str(o.get("contrat") or o.get("contrat_detecte") or "").lower().strip()
    c = {"emploi": "cdi", "permanent": "cdi", "full-time": "cdi", "full time": "cdi", "fixed-term": "cdd",
         "fixed term": "cdd", "temporary": "cdd"}.get(c, c)
    return c if c in CONTRATS else "autre"


PAYS_FLAGS = {"spain": "🇪🇸", "españa": "🇪🇸", "espana": "🇪🇸", "espagne": "🇪🇸", "es": "🇪🇸",
              "netherlands": "🇳🇱", "the netherlands": "🇳🇱", "nederland": "🇳🇱", "pays-bas": "🇳🇱", "nl": "🇳🇱",
              "belgium": "🇧🇪", "germany": "🇩🇪", "france": "🇫🇷", "portugal": "🇵🇹", "united kingdom": "🇬🇧"}


def flag(o: dict) -> str:
    return PAYS_FLAGS.get(str(o.get("pays", "")).lower().strip(), "📍")


def already_seen(offre: dict, state: dict) -> bool:
    return offre_id(offre) in state["vues"] or url_key(offre.get("url", "")) in {
        v.get("url") for v in state["vues"].values()}


def valid(o: dict) -> bool:
    return (isinstance(o, dict) and o.get("titre") and o.get("entreprise")
            and str(o.get("url", "")).startswith("http") and isinstance(o.get("score"), (int, float)))


def _infos(o: dict) -> tuple[str, str]:
    """Ligne contrat / durée / langue et ligne score / priorité, communes à l'issue et au message."""
    contrat_txt = CONTRATS.get(contrat(o), "Contract: not specified")
    details = " · ".join(x for x in (contrat_txt, f"⏱️ {o['duree']}" if o.get("duree") else "",
                                     f"🗣️ {o['langue']}" if o.get("langue") else "") if x)
    prio = PRIORITES.get(o.get("niveau"))
    score = f"Match: {o['score']}/100" + (f" · priority {o['niveau']} ({prio})" if prio else "")
    return details, score


def apply_url(o: dict) -> str:
    url = str((o.get("candidature") or {}).get("url") or "")
    return url if url.startswith("http") and url_key(url) != url_key(o["url"]) else ""


def issue_body(o: dict) -> str:
    details, score = _infos(o)
    lines = [
        f"### {o['titre']} — {o['entreprise']}",
        f"📍 {o.get('lieu', '?')} ({o.get('pays', '?')}) · 📄 {details}",
        f"**{score}**",
        "",
        f"🔗 **[View the offer]({o['url']})**" + (f" · [Apply]({apply_url(o)})" if apply_url(o) else ""),
        "",
        o.get("resume", ""),
        "",
        f"> 🧭 {o['verdict']}" if o.get("verdict") else "",
        "",
        "**Why it fits**",
        *[f"- {r}" for r in o.get("raisons", [])],
    ]
    if o.get("alertes"):
        lines += ["", "**⚠️ Points of attention**", *[f"- {a}" for a in o["alertes"]]]
    lines += ["", f"<sub>Source : {o.get('source', '?')} · Telegram : {o.get('telegram', '?')}</sub>", "",
              f"<!-- offre-id: {o['id']} -->"]
    return "\n".join(lines)


def telegram_message(o: dict) -> str:
    """Message Telegram d'une offre : tout le contenu de l'issue, lien vers l'offre compris."""
    e = html_escape
    details, score = _infos(o)
    lines = [
        f"🎯 <b>{e(o['titre'])}</b>",
        f"🏢 {e(o['entreprise'])} · {flag(o)} {e(o.get('lieu') or o.get('pays') or '?')}",
        f"📄 {e(details)}",
        f"⭐ <b>{e(score)}</b>",
    ]
    if o.get("resume"):
        lines += ["", e(truncate(o["resume"], 900))]
    if o.get("verdict"):
        lines += ["", f"🧭 <i>{e(truncate(o['verdict'], 400))}</i>"]
    if o.get("raisons"):
        lines += ["", "✅ <b>Why it fits</b>", *[f"• {e(truncate(r, 300))}" for r in o["raisons"][:6]]]
    if o.get("alertes"):
        lines += ["", "⚠️ <b>Points of attention</b>", *[f"• {e(truncate(a, 300))}" for a in o["alertes"][:6]]]
    links = f'🔗 <a href="{e(o["url"])}">View the offer</a>'
    if apply_url(o):
        links += f' · <a href="{e(apply_url(o))}">Apply</a>'
    lines += ["", links]
    return "\n".join(lines)


def cibles_du_passage(registre: dict, state: dict) -> list[dict]:
    """Entreprises sans API à vérifier ce passage : toutes les priorité 1, plus une part des
    priorité 2 par roulement (chacune vue une fois par cycle de `passages_rotation` passages)."""
    sans_api = [e for e in registre["entreprises"] if not e.get("api")]
    prio1 = [e for e in sans_api if e.get("priorite", 2) == 1]
    prio2 = [e for e in sans_api if e.get("priorite", 2) != 1]
    n = max(1, CONFIG["passages_rotation"])
    tour = state.get("rotation", 0) % n
    state["rotation"] = tour + 1
    return prio1 + [e for i, e in enumerate(prio2) if i % n == tour]


def lots(items: list, taille: int) -> list[list]:
    return [items[i:i + taille] for i in range(0, len(items), max(1, taille))]


PHASES: list[dict] = []  # journal des phases du passage, repris dans le bilan


def run_phase(nom: str, template: str, values: dict[str, str], tools: list[str], max_turns: int) -> dict:
    """Lance une phase Claude (2 tentatives si rien d'exploitable n'est écrit) ; renvoie le JSON
    écrit. Le statut de chaque phase est noté dans PHASES pour le bilan. Quota → exception."""
    sortie = WORK / f"{nom}.json"
    prompt = render(template, {**values, "SORTIE": f".work/{nom}.json"})
    erreur = ""
    for tentative in (1, 2):
        sortie.unlink(missing_ok=True)
        print(f"🤖 Phase {nom} (tentative {tentative})…")
        try:
            bilan = run_claude(prompt, ROOT, tools, max_turns)
            print(f"  Claude : {truncate(bilan, 300)}")
            if not sortie.exists() and "{" in bilan:
                # Secours : Claude n'a pas pu écrire le fichier mais a rendu le JSON dans sa réponse.
                sortie.write_text(bilan[bilan.find("{"):bilan.rfind("}") + 1] if "```" not in bilan else bilan,
                                  encoding="utf-8")
            erreur = "" if sortie.exists() else f"aucun fichier écrit ({truncate(bilan, 200)})"
        except QuotaExhausted:
            PHASES.append({"phase": nom, "statut": "⏳ quota épuisé", "offres": 0})
            raise
        except Exception as exc:  # une phase ratée n'empêche pas les autres
            erreur = scrub(str(exc))
            print(f"⚠️  Phase {nom} : {erreur}")
        data = read_json_output(sortie, None)
        if isinstance(data, list):
            data = {"offres": data}
        if isinstance(data, dict) and isinstance(data.get("offres"), list):
            PHASES.append({"phase": nom, "statut": "✅", "offres": len(data["offres"])})
            return data
        erreur = erreur or "JSON illisible ou sans clé « offres »"
    PHASES.append({"phase": nom, "statut": f"❌ {truncate(erreur, 200)}", "offres": 0})
    return {}


def write_bilan(examinees: list[dict], couverture: list[dict], today: str, mode: str,
                nouveaux_retours: dict | None = None, state: dict | None = None) -> Path:
    """Tableau lisible sur GitHub : couverture des entreprises suivies + toutes les offres examinées."""
    cell = lambda s: str(s if s is not None else "").replace("|", "/").replace("\n", " ")  # noqa: E731
    rows = []
    for o in sorted(examinees, key=lambda o: -o["score"]):
        decision = f"✅ #{o['issue']}" if o.get("issue") else ("✅" if o["retenue"] else "❌")
        rows.append(f"| {o['score']} | {decision} | {CONTRATS.get(contrat(o), '?')} "
                    f"| [{cell(o['titre'])}]({o['url']}) | {cell(o['entreprise'])} "
                    f"| {cell(o.get('lieu'))} | {cell(o.get('niveau'))} | {cell(o['verdict'])} |")
    cov = [f"| {cell(c.get('entreprise'))} | {cell(c.get('methode'))} | {cell(c.get('offres_vues'))} "
           f"| {cell(c.get('systeme'))} | {cell(c.get('note'))} |" for c in couverture]
    heure = dt.datetime.now(dt.UTC).strftime("%H:%M UTC")
    text = "\n".join([
        f"# Bilan du Chercheur — {today} · {heure} · mode {mode}", "",
        (f"{len(examinees)} nouvelle(s) offre(s) examinée(s), {sum(o['retenue'] for o in examinees)} "
         f"retenue(s) (score ≥ {CONFIG['score_min']} et éligible)."), "",
        "| Score | Décision | Contrat | Offre | Entreprise | Lieu | Niveau | Raison |",
        "|---:|:---:|:---:|---|---|---|:---:|---|", *rows, "",
        *_bloc_retours(nouveaux_retours, state),
        "<details><summary>Phases Claude de ce passage</summary>", "",
        "| Phase | Statut | Offres rendues |", "|---|---|---:|",
        *[f"| {p['phase']} | {cell(p['statut'])} | {p['offres']} |" for p in PHASES], "",
        "</details>", "",
        "<details><summary>Entreprises vérifiées pendant ce passage</summary>", "",
        "| Entreprise | Méthode | Offres vues | Plateforme repérée | Note |",
        "|---|---|---:|---|---|", *cov, "",
        "</details>", ""])
    path = ROOT / "state" / "bilans" / f"{today}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():  # plusieurs passages le même jour : le plus récent en haut
        text = text + "\n---\n\n" + path.read_text(encoding="utf-8")
    path.write_text(text, encoding="utf-8")
    return path


def _bloc_retours(nouveaux: dict | None, state: dict | None) -> list[str]:
    """Section du bilan : retours Telegram reçus et consignes en vigueur."""
    state = state or {}
    consignes = state.get("consignes", [])
    reactions = list(state.get("reactions", {}).values())
    if not consignes and not reactions:
        return []
    nouveaux = nouveaux or {}
    return [
        "<details><summary>Retours d'Anna (Telegram)</summary>", "",
        (f"Nouveaux ce passage : {nouveaux.get('consignes', 0)} message(s), {nouveaux.get('reactions', 0)} "
         f"réaction(s). En mémoire : {reactions.count('like')} 👍, {reactions.count('dislike')} 👎."), "",
        *[f"- {c['date']} — {c['de']} : « {c['texte']} »" for c in consignes], "",
        "</details>", ""]


def main() -> int:
    gh = GitHub(os.environ.get("GITHUB_TOKEN"))
    state = load_state()
    registre = json.loads(REGISTRE_FILE.read_text(encoding="utf-8"))
    WORK.mkdir(exist_ok=True)
    today = dt.date.today().isoformat()
    complet = MODE_RECHERCHE != "rapide"

    print(f"🔎 Collecte via API (mode {'complet' if complet else 'rapide'})…")
    collectees, couverture_api = collect(registre, frozenset(v.get("url", "") for v in state["vues"].values()))
    candidats = [o for o in collectees if not already_seen(o, state)]
    print(f"  {len(candidats)} offre(s) nouvelle(s) à noter")
    if not complet and not candidats:
        print("✅ Mode rapide : aucune nouvelle offre, Claude n'est pas appelé.")
        return 0

    # Retours d'Anna (messages et réactions dans le groupe) : lus avant la notation pour s'appliquer
    # dès ce passage. Pas en mode rapide sans nouveauté : l'état n'y serait pas enregistré.
    nouveaux_retours = retours.collecter(state)

    (WORK / "candidats.json").write_text(json.dumps(candidats, ensure_ascii=False, indent=1))
    (WORK / "vues.json").write_text(json.dumps(sorted(
        {v.get("url", "") for v in state["vues"].values()} |
        {v.get("cle", "") for v in state["vues"].values()}), ensure_ascii=False, indent=0))
    regles = render("regles.md", {"VUES": ".work/vues.json", "DATE": today,
                                  "RETOURS": retours.bloc_prompt(state)})
    # « Write(.work/**) » n'est pas reconnu par Claude Code en CI : on autorise l'écriture simple.
    # Sans risque : le bot ne commite que les fichiers d'état et de bilan qu'il génère lui-même.
    write_tools = ["Read", "Write", "Edit"]
    resultats: list[dict] = []
    couverture = [{"entreprise": nom, "methode": "API (nouvelles offres)", "offres_vues": "échec API" if n < 0 else n,
                   "note": ""} for nom, n in couverture_api.items()]
    nouvelles: list[dict] = []
    try:
        if candidats:
            for i, lot in enumerate(lots(candidats, CONFIG["notation_par_lot"])):
                (WORK / "candidats.json").write_text(json.dumps(lot, ensure_ascii=False, indent=1))
                data = run_phase(f"notation-{i + 1}", "notation.md",
                                 {"CANDIDATS": ".work/candidats.json", "REGLES": regles},
                                 write_tools + ["WebFetch"], CONFIG["notation_max_turns"])
                resultats += data.get("offres", [])
        if complet:
            cibles = cibles_du_passage(registre, state)
            for i, lot in enumerate(lots(cibles, CONFIG["cibles_par_lot"])):
                liste = "\n".join(f"- **{e['nom']}** — page carrières : {e.get('carrieres') or 'à trouver'}"
                                   for e in lot)
                data = run_phase(f"cibles-{i + 1}", "cibles.md", {"ENTREPRISES": liste, "REGLES": regles},
                                 write_tools + ["WebFetch", "WebSearch"], CONFIG["cibles_max_turns"])
                resultats += data.get("offres", [])
                couverture += data.get("couverture", [])
            data = run_phase("web-libre", "web_libre.md", {"REGLES": regles},
                             write_tools + ["WebFetch", "WebSearch"], CONFIG["web_libre_max_turns"])
            resultats += data.get("offres", [])
            nouvelles = [n for n in data.get("nouvelles_entreprises", []) if isinstance(n, dict)]
    except QuotaExhausted as exc:
        print(f"⏳ Quota épuisé : on garde ce qui est déjà noté, la suite au prochain passage. {exc}")

    retenues, examinees, changed = [], [], [ROOT / "state" / "vues.json"]
    for o in (o for o in resultats if valid(o)):
        o["id"] = offre_id(o)
        if o["id"] in state["vues"] or any(o["id"] == e["id"] for e in examinees):
            continue
        keep = bool(o.get("eligible")) and o["score"] >= CONFIG["score_min"]
        o["retenue"] = keep
        o["verdict"] = str(o.get("verdict") or "; ".join(o.get("alertes") or []) or "?").strip()
        state["vues"][o["id"]] = {"cle": f"{o['entreprise']} | {o['titre']}", "url": url_key(o["url"]),
                                  "date": today, "score": o["score"], "retenue": keep,
                                  "raison": truncate(o["verdict"], 300)}
        examinees.append(o)
        if keep:
            retenues.append(o)

    retenues.sort(key=lambda o: (-o["score"], o.get("niveau") or 9))
    if retenues:
        n = len(retenues)
        telegram(f"🔎 <b>{n} new job offer{'s' if n > 1 else ''}</b> matching your profile "
                 f"(out of {len(examinees)} reviewed). Details below 👇")
    for o in retenues:
        # Telegram d'abord : on note dans l'issue si le message est bien parti.
        message_id = telegram(telegram_message(o))
        o["telegram"] = "✅ envoyé" if message_id else "❌ échec"
        retours.memoriser_envoi(state, message_id, o)
        kind = contrat(o)
        title = (f"🎯 [{o['score']}] [{CONTRATS.get(kind, '?')}] {o['titre']} · {o['entreprise']} · "
                 f"{flag(o)} {o.get('lieu', '')}")
        labels = ["offre", kind] + ([f"priorite-{o['niveau']}"] if o.get("niveau") in PRIORITES else [])
        issue = gh.create_issue(title, issue_body(o), labels)
        o["issue"] = issue["number"]
        changed.append(save_offre(o))
        print(f"  ➕ #{issue['number']} {title}")

    if nouvelles:
        state.setdefault("suggestions_entreprises", [])
        connues = {norm(e["nom"]) for e in registre["entreprises"]} | {
            norm(s.get("nom", "")) for s in state["suggestions_entreprises"]}
        state["suggestions_entreprises"] += [n for n in nouvelles if norm(n.get("nom", "")) not in connues]

    save_state(state)
    changed.append(write_bilan(examinees, couverture, today, "complet" if complet else "rapide",
                               nouveaux_retours, state))
    commit(changed, f"Chercheur ({'complet' if complet else 'rapide'}) : {len(retenues)} offre(s) retenue(s) "
                    f"sur {len(examinees)} ({today})")

    print(f"✅ {len(examinees)} offre(s) examinée(s), {len(retenues)} retenue(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

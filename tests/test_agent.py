import json
import re

import annonce
import chercheur
import common
import retours
import sources

OFFRE = {"id": "abcdef012345", "titre": "Supply Chain Graduate Programme", "entreprise": "Heineken",
         "lieu": "Amsterdam", "pays": "Netherlands", "url": "https://example.com/job/1", "score": 82, "niveau": 1,
         "eligible": True, "contrat": "graduate", "duree": "2 years", "langue": "en", "resume": "Summary.",
         "raisons": ["Supply chain bachelor"], "alertes": ["Dutch is a plus"], "verdict": "Strong fit.",
         "candidature": {"url": "https://apply.example.com/1"}}


def test_offre_id_stable_across_sites():
    a = {"entreprise": "Heineken ", "titre": "Supply Chain Analyst – S&OP"}
    b = {"entreprise": "HEINEKEN", "titre": "supply chain analyst - s&op"}
    assert common.offre_id(a) == common.offre_id(b)
    assert common.url_key("https://www.x.com/job/1/") == common.url_key("https://x.com/job/1")


def test_relevance_filter():
    assert sources.looks_relevant("Junior Supply Chain Analyst")
    assert sources.looks_relevant("Graduate Programme", "rotations in supply chain and procurement")
    assert not sources.looks_relevant("Graduate Programme", "rotations in software development")
    assert not sources.looks_relevant("Supply Chain Intern")
    assert not sources.looks_relevant("Senior Demand Planner")
    assert not sources.looks_relevant("HR Coordinator")


def test_in_target_location():
    assert sources.in_target_location("Madrid", "")
    assert sources.in_target_location("", "Spain")
    assert sources.in_target_location("Hoofddorp", "Netherlands")
    assert sources.in_target_location("Madrid, ES", "")
    assert sources.in_target_location("3 Locations", "")
    assert sources.in_target_location("", "")
    assert not sources.in_target_location("London", "United Kingdom")
    assert not sources.in_target_location("Paris", "FR")


def test_html_to_text():
    assert sources.html_to_text("<p>Hello&nbsp;<b>world</b></p><p>2</p>") == "Hello world\n2"


def test_issue_body():
    body = chercheur.issue_body(OFFRE)
    assert f"<!-- offre-id: {OFFRE['id']} -->" in body
    assert "https://example.com/job/1" in body and "https://apply.example.com/1" in body
    assert "Graduate programme" in body and "priority 1 (Supply Chain)" in body


def test_telegram_message_contains_everything():
    msg = chercheur.telegram_message(dict(OFFRE, titre="FP&A <Analyst>", entreprise='A "B" & C'))
    for part in ("FP&amp;A &lt;Analyst&gt;", "A &quot;B&quot; &amp; C", "Amsterdam", "🇳🇱", "Graduate programme",
                 "Match: 82/100", "Summary.", "Strong fit.", "Supply chain bachelor", "Dutch is a plus",
                 'href="https://example.com/job/1"', 'href="https://apply.example.com/1"', "2 years"):
        assert part in msg, part
    assert len(msg) < 4000
    sans_apply = chercheur.telegram_message(dict(OFFRE, candidature={"url": "https://example.com/job/1/"}))
    assert "Apply" not in sans_apply


def test_telegram_dry_run(monkeypatch):
    monkeypatch.setattr(common, "DRY_RUN", True)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    assert common.telegram("hello") == 1
    monkeypatch.delenv("TELEGRAM_CHAT_ID")
    assert common.telegram("hello") is None


def test_read_json_output_tolerates_fence(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('Voici :\n```json\n[{"a": 1}]\n```')
    assert common.read_json_output(p, []) == [{"a": 1}]
    p.write_text("pas du json")
    assert common.read_json_output(p, []) == []


def test_config_and_registre_load():
    assert common.CONFIG["score_min"] > 0
    data = json.loads((common.ROOT / "entreprises.json").read_text())
    noms = [e["nom"] for e in data["entreprises"]]
    assert len(noms) == len(set(noms))
    for e in data["entreprises"]:
        assert e["priorite"] in (1, 2)
        assert e["api"] is None or e["api"]["type"] in sources.ADAPTERS


def test_collect_registre(monkeypatch):
    calls = []
    monkeypatch.setitem(sources.ADAPTERS, "rss", lambda src, q: calls.append(src["entreprise"]) or [{"x": 1}])
    def boom(src, q):
        raise RuntimeError("down")
    monkeypatch.setitem(sources.ADAPTERS, "workday", boom)
    offres, cov = sources.collect({"entreprises": [
        {"nom": "A", "api": {"type": "rss", "url": "u"}}, {"nom": "B", "api": None},
        {"nom": "C", "api": {"type": "workday"}}]})
    assert calls == ["A"] and offres == [{"x": 1}] and cov == {"A": 1, "C": -1}


def test_rotation_cibles():
    reg = {"entreprises": [{"nom": "P1", "priorite": 1, "api": None},
                           {"nom": "API", "priorite": 1, "api": {"type": "rss"}}]
           + [{"nom": f"E{i}", "priorite": 2, "api": None} for i in range(6)]}
    state, vus = {}, []
    for _ in range(3):
        noms = [e["nom"] for e in chercheur.cibles_du_passage(reg, state)]
        assert "P1" in noms and "API" not in noms
        vus += [n for n in noms if n != "P1"]
    assert sorted(vus) == [f"E{i}" for i in range(6)]


def test_write_bilan(tmp_path, monkeypatch):
    monkeypatch.setattr(chercheur, "ROOT", tmp_path)
    offres = [dict(OFFRE, retenue=True, issue=3, verdict="Strong fit"),
              dict(OFFRE, id="b", titre="Ops | Analyst", score=30, retenue=False, verdict="Applications closed")]
    cov = [{"entreprise": "Unilever", "methode": "web search", "offres_vues": 0, "note": "JS page empty"}]
    path = chercheur.write_bilan(offres, cov, "2026-11-26", "complet")
    text = path.read_text()
    assert "✅ #3" in text and "Applications closed" in text and "Ops / Analyst" in text and "Unilever" in text
    chercheur.write_bilan([], [], "2026-11-26", "rapide")
    assert path.read_text().index("mode rapide") < path.read_text().index("mode complet")


def test_mode_rapide_sans_nouvelle_offre_n_appelle_pas_claude(monkeypatch, tmp_path):
    monkeypatch.setattr(chercheur, "MODE_RECHERCHE", "rapide")
    monkeypatch.setattr(chercheur, "WORK", tmp_path)
    monkeypatch.setattr(chercheur, "collect", lambda *a: ([], {}))
    monkeypatch.setattr(chercheur, "run_claude", lambda *a, **k: (_ for _ in ()).throw(AssertionError("appelé")))
    assert chercheur.main() == 0


def test_prompts_render():
    regles = common.render("regles.md", {"VUES": "v", "DATE": "d", "RETOURS": "r"})
    for name in ("notation.md", "cibles.md", "web_libre.md"):
        text = common.render(name, {"REGLES": regles, "SORTIE": "o", "CANDIDATS": "c", "ENTREPRISES": "- X"})
        assert "{{" not in text, name


def test_run_phase_secours_json_dans_reponse(monkeypatch, tmp_path):
    monkeypatch.setattr(chercheur, "WORK", tmp_path)
    monkeypatch.setattr(chercheur, "run_claude",
                        lambda *a, **k: 'Écriture refusée.\n```json\n{"offres": [{"titre": "X"}]}\n```')
    data = chercheur.run_phase("t", "notation.md", {"CANDIDATS": "c", "REGLES": "r"}, [], 1)
    assert data["offres"] == [{"titre": "X"}] and chercheur.PHASES[-1]["statut"] == "✅"


def test_type_offre():
    cas = {
        "Supply Chain Analyst": "emploi",
        "Junior Demand Planner": "emploi",
        "S&OP Specialist": "emploi",
        "Analista de Compras": "emploi",
        "Planificador de Demanda": "emploi",
        "Medewerker Logistiek": "emploi",
        "Strategy Analyst": "emploi",
        "Corporate Strategy Associate": "emploi",
        "FP&A Analyst": "emploi",
        "Junior Financial Analyst": "emploi",
        "Business Controller": "emploi",
        "Graduate Programme Supply Chain 2027": "graduate",
        "Finance Graduate Programme": "graduate",
        "Trainee Inkoop": "graduate",
        "Supply Chain Intern": None,
        "Becario Compras": None,
        "Werkstudent Supply Chain": None,
        "Senior Supply Chain Analyst": None,
        "Supply Chain Manager": None,
        "Head of Strategy": None,
        "Warehouse Operative": None,
        "Marketing Graduate Programme": None,
        "IT Graduate": None,
        "Accountant": None,
        "Software Engineer": None,
        "Sales Representative": None,
    }
    for titre, attendu in cas.items():
        assert sources.type_offre(titre) == attendu, titre


def test_contrat_dans_issue():
    o = dict(OFFRE, contrat="CDI")
    assert chercheur.contrat(o) == "cdi" and "Full-time (permanent)" in chercheur.issue_body(o)
    assert chercheur.contrat({"contrat": "fixed-term"}) == "cdd"
    assert chercheur.contrat({"contrat_detecte": "emploi"}) == "cdi"
    assert chercheur.contrat({}) == "autre"


def test_deja_vu():
    src = {"_vus": frozenset({"x.wd3.myworkdayjobs.com/x/job/madrid/supply-chain-analyst_jr1"})}
    assert sources.deja_vu(src, "/job/Madrid/Supply-Chain-Analyst_JR1")
    assert not sources.deja_vu(src, "/job/Madrid/Demand-Planner_JR2")
    assert not sources.deja_vu({}, "/job/x")


def _msg(uid, text, chat="-42", mid=100, bot=False):
    return {"update_id": uid, "message": {"message_id": mid, "date": 1766400000, "text": text,
                                          "chat": {"id": int(chat)}, "from": {"first_name": "Anna", "is_bot": bot}}}


def _reac(uid, mid, emojis, chat="-42"):
    return {"update_id": uid, "message_reaction": {"chat": {"id": int(chat)}, "message_id": mid,
                                                   "new_reaction": [{"type": "emoji", "emoji": e} for e in emojis]}}


def test_retours_consignes_et_reactions(monkeypatch):
    envoyes = []
    monkeypatch.setattr(retours, "telegram", lambda text, reply_to=None: envoyes.append((text, reply_to)) or 1)
    state = {"vues": {}}
    retours.memoriser_envoi(state, 7, dict(OFFRE, titre="Demand Planner"))
    retours.memoriser_envoi(state, 8, dict(OFFRE, titre="Business Controller", niveau=3))
    res = retours.traiter(state, [
        _msg(10, "Less FP&A, more supply chain", mid=50),
        _msg(11, "/start@bot"),                       # commande : ignorée
        _msg(12, "from another chat", chat="-99"),    # autre conversation : ignorée
        _msg(13, "bot talk", bot=True),               # message d'un bot : ignoré
        _reac(14, 7, ["👍"]), _reac(15, 8, ["❤"]), _reac(16, 8, ["👎"]),
        _reac(17, 999, ["👍"]),                       # message inconnu : ignoré
    ], "-42")
    assert res == {"consignes": 1, "reactions": 3}
    assert state["telegram_offset"] == 18
    assert [c["texte"] for c in state["consignes"]] == ["Less FP&A, more supply chain"]
    assert state["reactions"] == {"7": "like", "8": "dislike"}
    assert len(envoyes) == 1 and envoyes[0][1] == 50 and "Less FP&amp;A" in envoyes[0][0]
    retours.traiter(state, [_reac(18, 7, [])], "-42")  # réaction retirée
    assert state["reactions"] == {"8": "dislike"}
    bloc = retours.bloc_prompt(state)
    assert "Less FP&A, more supply chain" in bloc and "Business Controller" in bloc and "most recent" in bloc
    assert "Demand Planner" not in bloc


def test_bloc_prompt_vide_et_rendu():
    assert retours.bloc_prompt({}) == ""
    regles = common.render("regles.md", {"VUES": "v", "DATE": "d", "RETOURS": ""})
    assert "{{" not in regles


def test_annonces_valides():
    autorises = {"b", "i", "u", "s", "a", "code", "pre", "blockquote"}
    fichiers = sorted((common.ROOT / "annonces").glob("*.md"))
    assert fichiers
    for f in fichiers:
        morceaux = annonce.parties(f.read_text(encoding="utf-8"))
        assert len(morceaux) >= 1
        for m in morceaux:
            assert len(m) < 4000, f.name
            assert set(re.findall(r"</?([a-z]+)", m)) <= autorises, f.name
            assert not re.search(r"&(?!amp;|lt;|gt;|quot;)", m), f"& non échappé dans {f.name}"
    assert annonce.parties("a\n---\nb\n---\n") == ["a", "b"]

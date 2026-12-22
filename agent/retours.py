"""💬 Retours d'Anna depuis le groupe Telegram : messages (consignes) et réactions 👍 / 👎 aux offres.

Au début de chaque passage complet, le bot lit les nouveautés du groupe (getUpdates) :
  - un message texte = une consigne (« less FP&A, more supply chain ») : enregistrée dans l'état,
    confirmée par une réponse dans le groupe, puis transmise à Claude à chaque passage ;
  - une réaction à une offre = un exemple de ce qu'Anna aime (👍 ❤️ 🔥) ou non (👎).
Seuls les messages du groupe TELEGRAM_CHAT_ID comptent (ses membres : Anna et toi).

Prérequis Telegram : le bot doit être **administrateur** du groupe, sans quoi Telegram ne lui
transmet ni les messages ordinaires ni les réactions.

Telegram ne garde les nouveautés que 24 h : avec deux passages par jour, rien ne se perd. Tant que
l'état n'est pas commité, l'offset n'avance pas et les nouveautés sont relues au passage suivant."""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.parse

from common import DRY_RUN, html_escape, http_json, scrub, telegram, truncate

LIKE = {"👍", "❤", "❤️", "🔥", "🥰", "😍", "💯", "👏", "🤩"}
DISLIKE = {"👎", "💩", "🤮", "😢", "🥱"}
MAX_CONSIGNES = 40      # consignes gardées (les plus récentes)
MAX_EXEMPLES = 30       # offres aimées / non aimées transmises à Claude, de chaque sorte
MAX_MESSAGES = 400      # correspondances message Telegram → offre gardées


def _api(method: str, **params):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    url = f"https://api.telegram.org/bot{token}/{method}?" + urllib.parse.urlencode(params)
    return http_json(url, timeout=40)


def _avis(reactions: list[dict]) -> str | None:
    emojis = {r.get("emoji") for r in reactions or [] if r.get("type") == "emoji"}
    if emojis & DISLIKE:
        return "dislike"
    if emojis & LIKE:
        return "like"
    return None


def collecter(state: dict) -> dict:
    """Lit les nouveautés du groupe, met à jour l'état et confirme les consignes dans le groupe.
    Renvoie {"consignes": n, "reactions": n} (nouveautés de ce passage). Ne lève jamais."""
    chat = str(os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
    if not os.environ.get("TELEGRAM_BOT_TOKEN") or not chat:
        print("(Telegram non configuré : pas de retours à lire)")
        return {"consignes": 0, "reactions": 0}
    if DRY_RUN:
        print("[dry-run] lecture des retours Telegram ignorée")
        return {"consignes": 0, "reactions": 0}
    try:
        updates = _api("getUpdates", offset=state.get("telegram_offset", 0), timeout=0,
                       allowed_updates=json.dumps(["message", "message_reaction"]))["result"]
    except Exception as exc:
        print(f"⚠️  Lecture des retours Telegram : {scrub(str(exc))}")
        return {"consignes": 0, "reactions": 0}
    return traiter(state, updates, chat)


def traiter(state: dict, updates: list[dict], chat: str) -> dict:
    consignes = state.setdefault("consignes", [])
    reactions = state.setdefault("reactions", {})
    messages = state.setdefault("telegram_messages", {})
    nouvelles, n_reactions = [], 0
    for up in updates:
        state["telegram_offset"] = max(state.get("telegram_offset", 0), up["update_id"] + 1)
        if "message_reaction" in up:
            r = up["message_reaction"]
            if str(r.get("chat", {}).get("id")) != chat or str(r.get("message_id")) not in messages:
                continue
            avis = _avis(r.get("new_reaction"))
            if avis:
                reactions[str(r["message_id"])] = avis
            else:
                reactions.pop(str(r["message_id"]), None)
            n_reactions += 1
            continue
        m = up.get("message") or {}
        text = (m.get("text") or "").strip()
        sender = m.get("from") or {}
        if str(m.get("chat", {}).get("id")) != chat or sender.get("is_bot") or not text or text.startswith("/"):
            continue
        date = dt.datetime.fromtimestamp(m.get("date", 0), dt.UTC).strftime("%Y-%m-%d")
        nouvelles.append({"date": date, "de": sender.get("first_name", "?"), "texte": truncate(text, 600),
                          "message_id": m.get("message_id")})
    consignes += nouvelles
    del consignes[:-MAX_CONSIGNES]
    if len(messages) > MAX_MESSAGES:
        for k in sorted(messages, key=int)[:-MAX_MESSAGES]:
            messages.pop(k)
            reactions.pop(k, None)
    for c in nouvelles:
        telegram(f"✅ <b>Noted!</b> I'll take this into account starting with the search that begins now:\n"
                 f"<i>« {html_escape(truncate(c['texte'], 300))} »</i>", reply_to=c.get("message_id"))
    if nouvelles or n_reactions:
        print(f"💬 Retours Telegram : {len(nouvelles)} consigne(s), {n_reactions} réaction(s)")
    return {"consignes": len(nouvelles), "reactions": n_reactions}


def memoriser_envoi(state: dict, message_id: int | None, o: dict) -> None:
    """Retient à quelle offre correspond un message Telegram, pour interpréter les réactions."""
    if message_id:
        state.setdefault("telegram_messages", {})[str(message_id)] = {
            k: o.get(k) for k in ("id", "titre", "entreprise", "lieu", "pays", "niveau", "score", "contrat")}


def bloc_prompt(state: dict) -> str:
    """Texte ajouté aux règles de Claude : consignes d'Anna et exemples d'offres aimées ou non."""
    consignes = state.get("consignes", [])
    messages, reactions = state.get("telegram_messages", {}), state.get("reactions", {})
    exemples = {"like": [], "dislike": []}
    for mid in sorted(reactions, key=int, reverse=True):
        o = messages.get(mid)
        if o and len(exemples[reactions[mid]]) < MAX_EXEMPLES:
            exemples[reactions[mid]].append(
                f"- {o.get('titre')} — {o.get('entreprise')} ({o.get('lieu') or o.get('pays') or '?'}), "
                f"priority {o.get('niveau', '?')}, scored {o.get('score', '?')}")
    if not consignes and not exemples["like"] and not exemples["dislike"]:
        return ""
    lines = ["## Feedback from the candidate (Telegram)", "",
             ("The candidate gives feedback in the Telegram group. **It takes precedence over `profil.md` when they "
             "conflict**, and when two messages conflict, **the most recent one wins**. Apply it to the scoring "
             "(and to `eligible`) and, when you search, to what you look for (role families, cities, companies…). "
             "Mention it in `raisons` or `alertes` when it changes a score.")]
    if consignes:
        lines += ["", "Messages (oldest first):",
                  *[f"- {c['date']} — {c['de']}: « {c['texte']} »" for c in consignes]]
    if exemples["like"]:
        lines += ["", "Offers she liked 👍 (find more like these, score similar ones higher):", *exemples["like"]]
    if exemples["dislike"]:
        lines += ["", "Offers she disliked 👎 (score similar ones lower; infer what she does not want):",
                  *exemples["dislike"]]
    return "\n".join(lines)

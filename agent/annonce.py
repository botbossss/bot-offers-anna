"""📣 Envoie dans le groupe Telegram les annonces ajoutées dans annonces/ (lancé par le workflow
annonce.yml à chaque push qui ajoute un fichier). Un fichier = une annonce, en HTML Telegram
(<b>, <i>, <a>, <code>, <blockquote>…) ; une ligne « --- » seule coupe en plusieurs messages.
Le premier message de l'annonce est épinglé si le bot est administrateur du groupe."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from common import DRY_RUN, http_json, scrub, telegram


def parties(text: str) -> list[str]:
    blocs, courant = [], []
    for line in text.splitlines():
        if line.strip() == "---":
            blocs.append("\n".join(courant).strip())
            courant = []
        else:
            courant.append(line)
    blocs.append("\n".join(courant).strip())
    return [b for b in blocs if b]


def epingler(message_id: int) -> None:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if DRY_RUN or not token or not chat:
        return
    try:
        http_json(f"https://api.telegram.org/bot{token}/pinChatMessage",
                  data={"chat_id": chat, "message_id": message_id, "disable_notification": True})
    except Exception as exc:  # bot pas administrateur : l'annonce reste envoyée, simplement pas épinglée
        print(f"⚠️  Épinglage impossible : {scrub(str(exc))}")


def main(paths: list[str]) -> int:
    echec = False
    for path in paths:
        ids = [telegram(p) for p in parties(Path(path).read_text(encoding="utf-8"))]
        print(f"📣 {path} : {sum(bool(i) for i in ids)}/{len(ids)} message(s) envoyé(s)")
        echec |= not all(ids)
        if ids and ids[0]:
            epingler(ids[0])
    return 1 if echec else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

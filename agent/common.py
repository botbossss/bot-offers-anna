"""Outils partagés : configuration, état, API GitHub, Claude Code, Telegram, git."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
OWNER: str = CONFIG["owner"]
REPO: str = CONFIG["repo"]
# DRY_RUN=1 : aucune écriture (GitHub, Telegram, git). Pour tester en local.
DRY_RUN = os.environ.get("DRY_RUN") == "1"

STATE_FILE = ROOT / "state" / "vues.json"
OFFRES_DIR = ROOT / "state" / "offres"
API = "https://api.github.com"

# Variables à ne JAMAIS transmettre à Claude.
SECRET_ENV = ("GH_PAT", "GITHUB_TOKEN", "GH_TOKEN", "TELEGRAM_BOT_TOKEN")

LABEL_COLORS = {
    "offre": "1d76db", "priorite-1": "0e8a16", "priorite-2": "5319e7", "priorite-3": "c5def5",
    "graduate": "d4c5f9", "cdi": "f9d0c4", "cdd": "fef2c0", "autre": "ededed",
}


# --------------------------------------------------------------------------- offres & état


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def offre_id(offre: dict) -> str:
    """Identifiant stable : entreprise + intitulé normalisés (une même offre vue sur deux
    sites n'est proposée qu'une fois)."""
    key = f"{norm(offre.get('entreprise', ''))}|{norm(offre.get('titre', ''))}"
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def url_key(url: str) -> str:
    parts = urllib.parse.urlsplit((url or "").strip())
    return f"{parts.netloc.lower().removeprefix('www.')}{parts.path.rstrip('/')}"


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"vues": {}, "decisions": []}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                          encoding="utf-8")


def save_offre(offre: dict) -> Path:
    OFFRES_DIR.mkdir(parents=True, exist_ok=True)
    path = OFFRES_DIR / f"{offre['id']}.json"
    path.write_text(json.dumps(offre, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def render(template_name: str, values: dict[str, str]) -> str:
    text = (ROOT / "agent" / "prompts" / template_name).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + " […]"


# --------------------------------------------------------------------------- HTTP


def http_json(url: str, data=None, method: str | None = None, headers: dict | None = None,
              timeout: int = 30):
    body = json.dumps(data).encode() if data is not None else None
    hdrs = {"User-Agent": "Mozilla/5.0 (job-alerts)", "Accept": "application/json"}
    if body is not None:
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=body, method=method or ("POST" if body else "GET"),
                                 headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else None


# --------------------------------------------------------------------------- GitHub


class GitHubError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class GitHub:
    def __init__(self, token: str | None):
        self.token = token
        self._labels: set[str] = set()
        self.base = f"/repos/{OWNER}/{REPO}"

    def _call(self, method: str, path: str, data=None, params=None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            return http_json(url, data=data, method=method, headers=headers, timeout=60)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise GitHubError(exc.code, f"{method} {path} → {exc.code} {detail}") from None

    def get(self, path: str, **params):
        return self._call("GET", self.base + path, params=params or None)

    def write(self, method: str, path: str, data=None):
        if DRY_RUN:
            print(f"[dry-run] {method} {path} {json.dumps(data, ensure_ascii=False)[:300]}")
            return {"number": 0, "html_url": "https://example.invalid/dry-run", "body": ""}
        return self._call(method, self.base + path, data=data)

    def ensure_label(self, name: str) -> None:
        if name in self._labels:
            return
        try:
            self.write("POST", "/labels", {"name": name, "color": LABEL_COLORS.get(name, "cfd3d7")})
        except GitHubError as exc:
            if exc.status != 422:  # existe déjà
                raise
        self._labels.add(name)

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
        for label in labels:
            self.ensure_label(label)
        return self.write("POST", "/issues", {"title": title[:250], "body": body, "labels": labels})


# --------------------------------------------------------------------------- Claude


class QuotaExhausted(Exception):
    """Quota de l'abonnement épuisé : on reprendra au prochain passage."""


class ClaudeError(Exception):
    pass


QUOTA_SIGNS = ("usage limit", "limit reached", "rate limit", "rate_limit", "quota", "overloaded")


def run_claude(prompt: str, cwd: Path, allowed_tools: list[str], max_turns: int) -> str:
    """Lance Claude Code en mode non interactif. Aucun secret ne lui est transmis, sauf son
    propre jeton d'authentification."""
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    cmd = ["claude", "-p", prompt, "--output-format", "json", "--model", CONFIG["model"],
           "--max-turns", str(max_turns), "--allowedTools", *allowed_tools]
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                              timeout=CONFIG["claude_timeout_minutes"] * 60)
    except subprocess.TimeoutExpired:
        raise ClaudeError("Claude a dépassé le temps imparti") from None
    out = proc.stdout.strip()
    try:
        data = json.loads(out.splitlines()[-1]) if out else {}
    except json.JSONDecodeError:
        data = {}
    if proc.returncode != 0 or data.get("is_error"):
        if data.get("subtype") == "error_max_turns":
            print("⚠️  Claude a atteint le nombre maximal de tours : on exploite ce qui est écrit.")
            return data.get("result") or ""
        # Le message utile est dans « result » (ex. « Invalid API key », « OAuth token has expired »).
        message = str(data.get("result") or "").strip() or proc.stderr.strip() or out
        blob = f"{message} {out[-3000:]} {proc.stderr[-3000:]}".lower()
        if any(sign in blob for sign in QUOTA_SIGNS):
            raise QuotaExhausted(truncate(message, 300))
        if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") and not os.environ.get("ANTHROPIC_API_KEY"):
            message = "CLAUDE_CODE_OAUTH_TOKEN absent ou vide (secret GitHub non transmis). " + message
        raise ClaudeError(truncate(f"code {proc.returncode} ({data.get('terminal_reason', '?')}) : {message}", 600))
    return data.get("result", "")


def read_json_output(path: Path, default):
    """Lit un fichier JSON écrit par Claude (tolère un bloc ```json autour)."""
    if not path.exists():
        return default
    text = path.read_text(encoding="utf-8").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced[1]
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        print(f"⚠️  JSON illisible dans {path.name} : {exc}")
        return default


# --------------------------------------------------------------------------- Telegram


TELEGRAM_PAUSE = 1.5  # secondes entre deux messages (Telegram limite le débit par conversation)


def telegram(text: str, reply_to: int | None = None) -> int | None:
    """Envoie un message HTML (en réponse à `reply_to` si donné). Renvoie l'identifiant du message
    envoyé, ou None en cas d'échec. Ne lève jamais d'exception : une notification ratée ne doit pas
    bloquer l'agent."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("(Telegram non configuré)")
        return None
    if DRY_RUN:
        print(f"[dry-run] Telegram :\n{text}\n")
        return 1
    data = {"chat_id": chat, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_to:
        data["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    for attempt in range(3):
        try:
            resp = http_json(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
            time.sleep(TELEGRAM_PAUSE)
            return int(((resp or {}).get("result") or {}).get("message_id") or 0) or None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            migre = re.search(r'"migrate_to_chat_id"\s*:\s*(-?\d+)', detail)
            if exc.code == 400 and migre and attempt < 2:
                # Groupe devenu supergroupe : nouvel id. On le suit pour ce passage ; le secret
                # TELEGRAM_CHAT_ID doit être mis à jour pour les suivants.
                print(f"⚠️  Groupe Telegram devenu supergroupe : mettre TELEGRAM_CHAT_ID = {migre[1]}")
                os.environ["TELEGRAM_CHAT_ID"] = data["chat_id"] = migre[1]
                continue
            if exc.code == 429 and attempt < 2:  # trop de messages : Telegram dit combien attendre
                try:
                    wait = int(json.loads(detail)["parameters"]["retry_after"])
                except Exception:
                    wait = 30
                time.sleep(min(wait, 120) + 1)
                continue
            print(f"⚠️  Telegram : {exc.code} {scrub(detail)}")
            return None
        except Exception as exc:  # coupure réseau passagère : on réessaie
            print(f"⚠️  Telegram (tentative {attempt + 1}/3) : {scrub(str(exc))}")
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
    return None


def html_escape(text: str) -> str:
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


# --------------------------------------------------------------------------- git


def scrub(text: str) -> str:
    for name in SECRET_ENV + ("CLAUDE_CODE_OAUTH_TOKEN",):
        value = os.environ.get(name)
        if value:
            text = text.replace(value, "***")
    return text


def sh(*args: str, cwd: Path = ROOT, check: bool = True) -> str:
    proc = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, timeout=300)
    if check and proc.returncode != 0:
        raise RuntimeError(scrub(f"{' '.join(args[:2])} a échoué : {proc.stderr or proc.stdout}"))
    return proc.stdout


def commit(paths: list[Path], message: str) -> None:
    """Commite et pousse des fichiers de ce repo (état, offres, bilans)."""
    if DRY_RUN or not os.environ.get("GITHUB_ACTIONS"):
        print(f"(commit ignoré hors GitHub Actions : {message})")
        return
    token = os.environ["GITHUB_TOKEN"]
    url = f"https://x-access-token:{token}@github.com/{OWNER}/{REPO}.git"
    sh("git", "config", "user.name", "github-actions[bot]")
    sh("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    for path in paths:
        sh("git", "add", str(path))
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode == 0:
        return
    sh("git", "commit", "-q", "-m", message)
    for attempt in range(3):  # un lancement manuel peut chevaucher un passage planifié
        try:
            sh("git", "pull", "-q", "--rebase", url, "main")
            sh("git", "push", "-q", url, "HEAD:main")
            return
        except RuntimeError:
            if attempt == 2:
                raise
            time.sleep(10)

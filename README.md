# 🎯 Job alerts — Anna

Copie simplifiée de `menckley/bot-stage` : le bot cherche des offres **graduate programmes et postes juniors à temps plein** en **supply chain** (priorité 1), **stratégie** (2) et **FP&A** (3), en **Espagne (Madrid)** et aux **Pays-Bas (Amsterdam, Rotterdam)**. Il les note sur `profil.md` et envoie **un message Telegram par offre retenue**, avec tous les détails et le lien vers l'offre. Il ne postule pas.

```
🔎 Chercheur — 2 passages complets par jour (6 h 17 et 15 h 17 UTC)
   entreprises suivies (Claude) + recherche web libre + API carrières (si branchées)
→ score 0-100 sur profil.md ; offre retenue si score ≥ score_min et éligible
→ 1 message Telegram par offre (Anna) + 1 issue par offre (suivi, pour toi)
→ bilan avec les raisons des rejets : state/bilans/<date>.md
```

## Fichiers à tenir à jour

| Fichier | Rôle |
|---|---|
| `profil.md` | Profil et critères d'Anna : c'est ce que Claude lit pour noter. Compléter les « to be confirmed ». |
| `entreprises.json` | Entreprises suivies (priorité 1 = à chaque passage, 2 = un passage sur 3) et job boards |
| `config.json` | `score_min`, modèle, et les mots-clés du **pré-filtre** des intitulés et des lieux (offres API seulement) |

## Secrets (Settings → Secrets and variables → Actions → New repository secret)

| Secret | Où le trouver |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | `claude setup-token` sur ton ordinateur |
| `TELEGRAM_BOT_TOKEN` | @BotFather → `/mybots` → ton bot → **API Token** |
| `TELEGRAM_CHAT_ID` | id du groupe Telegram (voir ci-dessous) |

Le jeton GitHub est fourni automatiquement par Actions.

## Telegram : un groupe « toi + Anna + le bot »

Le plus simple : un groupe où le bot publie. Tu vois exactement ce qu'Anna reçoit, et elle n'a qu'à cliquer sur un lien d'invitation. Voir [docs/guide-anna-telegram.md](docs/guide-anna-telegram.md) pour ce qu'elle doit faire.

1. Telegram → nouveau groupe → nom « Anna – Job Alerts » → ajoute ton bot comme membre.
2. Envoie un message dans le groupe, par exemple `/start@<nom_du_bot>`.
3. Ouvre `https://api.telegram.org/bot<TOKEN>/getUpdates` : l'id du groupe est le nombre **négatif** dans `"chat":{"id":-…,"title":"Anna – Job Alerts"`. C'est `TELEGRAM_CHAT_ID`.
4. Infos du groupe → Inviter via un lien → envoie le lien à Anna.

Si Telegram transforme un jour le groupe en « supergroupe », son id change (il commence par `-100…`) : refais l'étape 3 et mets à jour le secret. Le statut de chaque envoi est noté en bas de l'issue de l'offre.

## Premier lancement

Actions → 🔎 Chercheur → **Run workflow** (mode `complet`). Compter 20 à 40 minutes. Vérifie ensuite le bilan dans `state/bilans/` et les messages dans le groupe.

## Ajuster

- Trop d'offres hors sujet → monter `score_min` ou préciser `profil.md`.
- Pas assez → baisser `score_min`, ajouter des entreprises.
- Le bilan indique pour chaque entreprise la plateforme d'offres repérée (Workday, SmartRecruiters…) : la brancher en `api` dans `entreprises.json` rend la collecte plus fiable et moins coûteuse, et permet d'activer le passage rapide horaire dans `.github/workflows/chercheur.yml`.

## En local

```bash
python3 -m venv .venv && .venv/bin/pip install pytest ruff
.venv/bin/pytest -q
cd agent && DRY_RUN=1 ../.venv/bin/python chercheur.py   # aucune écriture GitHub, aucun envoi
```

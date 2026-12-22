## Shared context

- Candidate profile and criteria: `profil.md` (repository root). These criteria are authoritative.
- Offers already seen (never propose them again): `{{VUES}}` (URLs and "company | title" keys).
- Today's date: {{DATE}}.
- **Target contracts, all equally interesting**: **graduate programmes** (traineeships, rotational, early careers) and **full-time junior positions** (permanent or fixed-term) open to someone with about 1 year of experience. **Internships, working-student jobs, part-time jobs and apprenticeships are out of scope.**
- **Target locations**: **Spain** (mainly **Madrid**) and **the Netherlands** (mainly **Amsterdam** and **Rotterdam**). Other Spanish or Dutch cities are acceptable but score lower. Remote is fine if the employer hires in Spain or the Netherlands. Any other country: `eligible` = false.
- **Dates do not matter**: an immediate or a later start is the same. Never penalise an offer for its date and never mention it as a point of attention.
- Never invent an offer: each offer must come from a page you actually opened, with its exact URL. Always prefer the **official** posting (company website) over an aggregator copy, and check that it is **still open**: aggregators often keep offers that closed long ago.
- **Write every text field (`resume`, `raisons`, `alertes`, `verdict`) in English**, clear and concrete: the candidate reads them on her phone.

## Scoring (0-100)

- Fit with the role, according to the **priority levels** of the profile:
  - `niveau` 1 = **Supply chain** (demand / supply planning, S&OP, procurement, purchasing, sourcing, logistics, inventory, supply chain analytics, supply chain graduate programmes);
  - `niveau` 2 = **Strategy** (corporate strategy, strategy analyst, business strategy, corporate development, transformation, junior strategy consulting);
  - `niveau` 3 = **FP&A** (financial planning & analysis, budgeting, forecasting, business / commercial controlling, financial analyst).
  - At equal fit, a level 1 offer scores higher than a level 2, and a level 2 higher than a level 3. A role close to these families but outside them (pure accounting, audit, sales, customer service, warehouse operations, IT): score ≤ 45, `niveau` 0.
- Location: bonus for Madrid, Amsterdam and Rotterdam (and their metropolitan areas).
- Seniority: ideal = graduate programme, junior or entry level, 0-2 years of experience. 3 years required: score lower and flag it. More than 3 years, or a senior / lead / manager role: `eligible` = false.
- Languages: compare the language requirements with the profile (fluent: English, Spanish, Portuguese; intermediate: Dutch, German, French). Spanish-speaking roles are fine. Dutch "nice to have" or "basic / intermediate Dutch" is fine: mention it as a point of attention. If the offer **requires fluent or native** Dutch (or another language she only speaks at intermediate level), keep it but flag it clearly and lower the score by about 15. Portuguese, Italian or Brazilian-market roles are a plus.
- `eligible` = false if: out-of-scope contract (internship, working student, part-time, apprenticeship, freelance); senior role or more than 3 years of experience required; location outside Spain and the Netherlands; offer expired, closed or filled.
- The contract type does not change the score: a junior permanent position is worth as much as a graduate programme.
- Be demanding and honest: an 80+ must really fit.

{{RETOURS}}

## Offer format

```json
{
  "titre": "Supply Chain Graduate Programme 2027",
  "entreprise": "Heineken",
  "lieu": "Amsterdam",
  "pays": "Netherlands",
  "url": "https://… (official posting if possible)",
  "source": "api:… | cible:<company> | web:<site>",
  "contrat": "graduate | cdi | cdd (graduate = graduate programme / traineeship, cdi = permanent full-time, cdd = fixed-term full-time; `contrat_detecte` of API offers is a hint, fix it if needed)",
  "score": 82,
  "niveau": 1,
  "eligible": true,
  "resume": "3 sentences: role, team, main tasks.",
  "raisons": ["why it fits the profile", "…"],
  "alertes": ["points of attention: language, experience required, specific requirements… (never dates)"],
  "verdict": "one sentence that justifies the score and the decision; if rejected: the PRECISE and verifiable reason (\"applications closed on 25/11/2026\", \"requires fluent Dutch\", \"warehouse operations role, not planning\", \"5 years of experience required\").",
  "duree": "2 years (graduate programme) | permanent | 12 months | not specified",
  "langue": "language of the posting: en | es | nl | …",
  "candidature": {"url": "direct link to apply, if different from the offer page, else null"}
}
```

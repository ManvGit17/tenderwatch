# Ethics

TenderWatch ranks public tenders and suppliers by **risk indicators for analyst review**. These rules bind the code, the UI, the LLM explainer, documentation and commit messages.

## 1. Risk, never guilt

- A red flag is a reason to look, not a finding. Every flag has legitimate explanations; `docs/redflags.md` lists them next to each definition.
- No output states or implies that a person or firm is corrupt, fraudulent or colluding. Use "risk indicator", "pattern consistent with…", "warrants review". Never "rigged", "corrupt", "cartel" as a verdict.
- Every screen and report that shows a score carries the label: *"Risk indicator for review — not a finding of wrongdoing."*
- **Published reports are aggregate.** Anything committed to `docs/` names no supplier: entity-level rows show only the entity kind (company, person, consortium). Most entity-level indicator hits are expected false positives (the reports state how many would pass by chance), and a public page that ties a tax ID to a collusion pattern reads as an accusation the firm cannot answer. The version with identifiers (companies by tax ID, natural persons masked, never names) is written to `data/reports/`, which is git-ignored, for analyst review only. `tenderwatch/privacy.write_reports` refuses to write a public report containing an identifier, and `tests/test_public_docs.py` scans the README and every file in `docs/`. The README's GIF is captured with every supplier tax ID and masked id blanked, in the page and in the API responses behind it (including graph labels), and the capture aborts if any identifier, supplier name or person RUC remains (ADR 0013). The one exception is `eval/entities/labelled_pairs.csv`: an entity-resolution test set of 30 company and consortium pairs (no natural persons), labelled only same or different firm, with no risk indicator.

## 2. Natural persons are never shown by name

Half of the distinct bidders in the DNCP 2024 data are natural persons (sole traders: `legalEntityTypeDetail` = "Persona Física…"; see `docs/data-profile.md`).
- In the UI, API responses, reports, alerts and LLM prompts/outputs, a natural-person supplier appears as a **masked RUC**, never by name. Implemented in `tenderwatch/privacy.py`: `PF-` + 8 hex characters of an HMAC-SHA256 of the RUC keyed by `MASK_SALT` from `.env`; it refuses to run without a key, so a mask cannot be reversed by hashing candidate RUCs without the secret. The graph reports (`docs/graph-run.md`, `docs/graph-cobidders-check.md`) already use it.
- Graph indicators (co-bidding groups, consistent losers, exclusivity) describe patterns that small markets and ordinary weak competitors also produce. They rank groups for review; they never say a group colluded (ADR 0007).
- The LLM explainer receives **no identifiers at all**: no RUC, mask, ocid, entity id, buyer, name or tender title. It cannot repeat a name it was never given (§7).
- Companies (S.A., S.R.L., consortia, etc.) may be shown by legal name, because the public record names them as contracting parties — but still only alongside risk-indicator language.
- Test fixtures are synthetic. No real personal names are committed.

## 3. Only public data, licence respected

- Data: DNCP open data, **CC BY 4.0**. Attribution ("© DNCP Paraguay, CC BY 4.0, transformed by TenderWatch") appears in the README, console footer and reports. DNCP does not endorse this project.
- The sanctions register is read from DNCP's public search pages (robots.txt allows it) at 1 request/second. Only the RUC, sanction type, dates, status and resolution kinds are stored — **not names**.
- Consortium membership is read from each consortium's public DNCP page the same way (1 request/second). Only member **RUCs** are stored — not member names, trade names or legal representatives.
- Entity resolution never merges or relates natural persons by name: two people with the same name are two people (ADR 0005).
- No scraping where terms forbid it; no personal data beyond what the public procurement record already contains.
- Raw data is not committed; manifests record URLs and hashes.

## 4. Labels are imperfect

- DNCP sanctions are used **only as evaluation labels**, never as inputs to a supplier's displayed score (that would just repeat a past decision and leak the answer).
- Sanctions lag the behaviour they punish, cover only what was caught, and some are revoked on appeal (revoked debarments are excluded). Evaluation reports state these limits next to every number.

## 5. Human in the loop

Nothing is published or sent to an authority automatically. Alerts go to an analyst, who decides whether the indicators deserve a closer look (never whether anyone is guilty); decisions feed a private labelled set, not a public list (§9).

## 6. Scores

- Tender and supplier scores (rules and anomaly) are risk indicators for analyst review. They never state or imply guilt, and every screen that shows one carries the label in §1.
- The "reasons" attached to a score are the flags that fired (rules) or features that make a tender unusual for its procedure (anomaly), copied from pipeline output. The anomaly reasons are occlusion estimates, an approximation.
- A calibrated probability is a rate of a lagging, partial label (DNCP debarment after the award), not the chance that anyone did anything wrong. Calibration found no demonstrated lift on its development split ([calibration.md](calibration.md)), so no calibrated probability is exposed as a risk measure.
- Supplier rule scores are shrunk towards the average, so one tender cannot condemn a small firm. The supplier anomaly score is not volume-neutral: a busy supplier can look unusual simply because it is busy (see the exposure check in calibration.md).
- Natural-person suppliers appear in analyst reports only as `PF-` masks.

## 7. LLM explainer

Explainer decisions: [ADR 0010](adr/0010-llm-explainer.md). Run results: [explain-run.md](explain-run.md); hand-check: [explain-check.md](explain-check.md).
- The explainer only **describes** which indicators fired and their innocent explanations. It never claims that an indicator predicts wrongdoing: the evaluation found the rule score did not rank later-debarred suppliers above chance, and a fixed caveat saying so ends every explanation. The model never writes the caveat.
- The model sees an evidence packet built in code: scores, fired flags, their meanings and their innocent explanations. It contains no identifier, name or title, and no anomaly output (the anomaly score tracks volume and was not validated). Raw text (the procurement-method label) is cleaned, checked, and placed between evidence tags marked as data, never instructions.
- Every stored explanation passes a deterministic validator: cited evidence only, numbers taken from the cited items, no flag that did not fire, no verdict, prediction, intent or certainty words (English and Spanish), no identifier, name or company reference, and a hedged summary. Otherwise a template built from the evidence is stored. The model's raw text is kept for audit only and is never displayed.
- The validator is lexical and errs towards rejection: a false rejection costs a template, a false acceptance could put an unsupported sentence in front of an analyst. It cannot catch a grounded number used in the wrong sentence; the hand-check measures such misses.
- The model runs locally (Ollama) by default. A hosted model is used only if the local one mostly fails validation, and the packet it would receive has no identifiers.
- Explanations are for analyst review. Public reports about them are aggregate; per-unit explanations are written only to the git-ignored `data/reports/`.

## 8. Console

Console decisions: [ADR 0011](adr/0011-console.md).
- Every console screen carries the banner "Risk indicators for analyst review — not a finding of wrongdoing", and every score is shown with its tier and the words "risk indicator, not a finding of wrongdoing". Explanations end with the fixed caveat from §7.
- No supplier name leaves the API. Firms are shown by tax ID only, natural persons as `PF-` masks, and foreign suppliers as `FX-` masks, because some of their DNCP ids are slugs of a name. DNCP award ids also embed the winner's name, so awards are listed by position.
- Tender titles are shown with the names of known natural-person suppliers, and any name after an honorific, replaced by "[name withheld]". This is a heuristic: a person who is not a supplier in the data and carries no honorific is not caught. Before any publication, titles need a review of their own.
- The graph view says that co-bidding is common in small markets and that a link is not evidence of coordination.
- No anomaly score and no calibrated probability are shown (§6).
- Explanations are re-validated every time they are served, and a stale or failing one is replaced by the template.
- The console is read-only and bound to 127.0.0.1. Analyst review (§5) is part of the live pipeline (§9), on the separate live API.

## 9. Live data, review cards and the human in the loop

Live-pipeline decisions: [ADR 0012](adr/0012-live-pipeline.md).
- **New data never reaches the evaluated database.** New DNCP releases go into a separate `tenderwatch_live` database, which is rescored with the frozen 2024 model (weights `28658b6f5bf02394` and the 2024 tier cut-offs). A guard refuses any database whose name does not end in `_live`, or that is the eval database. `make fingerprints` checks that the ten eval fingerprints are unchanged.
- **A card is an invitation to look, not an alert about anyone.** It carries the label "Risk indicators for analyst review — not a finding of wrongdoing", the process id, the redacted title, the buyer (a public body), the method, value, score, tier and the indicators that fired, and the note that innocent explanations exist for each. It carries **no supplier tax ID and no supplier name**. A validator refuses any card text that has an identifier other than the ocid, a supplier name, or a verdict word. If the title (raw data) is what trips the check, the title is left off.
- **At most 5 cards per run** (`REVIEW_CARDS_PER_RUN`), highest score first, so a year of new data cannot flood the chat. Tenders that were already high-tier when the live database was seeded never produce a card.
- **Telegram is an outside service.** Cards hold only public, tender-level data; supplier detail stays behind a link to the console on 127.0.0.1. Link previews are off.
- **The analyst's choice is about the indicators.** The review page asks whether the indicators deserve a closer look, and says this is not a judgement about whether anyone did anything wrong. The three buttons are "Worth a closer look", "Not a concern" and "Unsure". There is no "confirm corruption" button. Opening the page changes nothing; a decision needs a POST with a signed link that expires after 14 days.
- **Decisions are kept, not acted on.** They go to a private labelled set (`make review-export`) that is kept apart from the eval labels and is **not used to tune weights** without a new, pre-registered protocol. Nothing is published or sent to an authority automatically.
- **The debarment watch is a lookup, not an accusation.** New DNCP debarments that match a supplier in the live data are counted in the digest without any tax ID. The `/watch` page lists them by tax ID (persons masked) on 127.0.0.1, with the caveat that a debarment is a public administrative record and says nothing about any tender. They never feed the eval ground truth, the weights or the tiers.

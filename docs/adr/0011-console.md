# ADR 0011 — Console: read-only `/v1` API, tax-ID-only display, one origin

- Status: accepted
- Date: 2026-12-07
- Checks: `make ci`, `make demo-check`, `make console-privacy`, `make redaction-stats`, `make fingerprints` (all run 2026-12-07; outputs quoted below)

## Context

This ADR adds an analyst console: ranked tenders and suppliers with their score and top reasons, drill-down to a tender and its bids, and a graph of a supplier's buyers and co-bidders. It must work as a 3-minute demo (`make demo`). Constraints: every screen says these are risk indicators, not findings of wrongdoing; no supplier name or natural-person tax ID may leave the API; the console must not change any score, flag or graph table; the API container stays within its 384 MB cap; and no new container is added (ADR 0002).

The user decided three things before implementation: firms are shown **by tax ID only**, never by name; tender titles are shown **with names redacted**; confirm/dismiss review is **deferred to the live pipeline** (ADR 0012), so the console is read-only.

## Decision

1. **Read-only API under `/v1`**, documented by FastAPI at `/docs`:
   - `meta`;
   - `buyers` (search by name, ignoring accents);
   - `tenders`, with filters for buyer, winning supplier and tier;
   - `tenders/{ocid}`, which returns all 13 flags (fired, clear or not evaluable, with evidence), the bidders, the awards, the amendment ratio and the explanation;
   - `suppliers` (basis = wins);
   - `suppliers/{id}`, which returns the score, reasons, graph facts G02–G05 and the explanation;
   - `suppliers/{id}/graph`.

   Response models live in `tenderwatch/api/schemas.py`. Nothing in the router writes: the ten fingerprints and the weights hash are unchanged after the API runs over the real data, and a DB test checks the same thing on synthetic data.
2. **Keyset pagination, never OFFSET.** Every list is `{items, next_cursor}`, ordered by score descending then a unique key. The cursor is opaque: base64url of `{"s": sort value, "k": key}`. `limit` defaults to 25 and is clamped to 100, and a malformed cursor returns 400. A null score sorts as -1. A test walks every list with page sizes 1, 3, 7, 25 and 1,000, and gets each unit exactly once and in order.
3. **One place builds labels: `tenderwatch/api/display.py`.**
   - Companies and consortia appear as `kind:` plus the tax ID.
   - Natural persons appear as `person:PF-…`, the keyed mask from `privacy.py`.
   - **Foreign suppliers appear as `foreign:FX-…`, with the same keyed mask.** DNCP's `party-id` for some of the 33 foreign entities is a slug of the firm's or person's name.
   - Any identifier that is not shaped like a RUC is masked the same way.
   - The API never returns `suppliers.latest_name` or `supplier_names`. Natural-person names are read once, only to redact titles.
4. **Award ids are not shown.** Walking the demo showed that DNCP award ids embed the winner's name, for example `<ocid number>-<supplier-name-slug>-1`. Awards are listed by position instead. The privacy test now plants a name in a synthetic award id.
5. **Titles are redacted, heuristically.**
   - **Known names:** `TitleRedactor` replaces each natural-person supplier name with `[name withheld]`. A name must have at least two words and six characters, and it is matched as whole words, ignoring accents and case.
   - **Honorifics:** it also replaces the capitalised words after an honorific, as in `Sr.`, `DRA.` or `Don`. This mirrors `explain.validate.HONORIFIC` but also matches upper-case titles.
   - **Measured** (`make redaction-stats`, 11,943 non-empty titles; 2,323 of 2,325 natural-person names are usable): 3 titles change by a known name and 55 by the honorific rule. Most honorific matches are places named after a doctor, so the rule errs towards withholding.
   - **Limit:** a person who is not a supplier in the data and carries no honorific is not caught. Titles stay out of every LLM prompt (ADR 0010).
6. **Privacy is tested, then scanned on the real data.**
   - **Synthetic test.** The DB test serialises every response from the synthetic market and checks four things: no supplier name, no person RUC (only `PF-` masks), no mention of anomaly or probability, and that a title holding a synthetic person's name comes back redacted.
   - **Real-data scan.** `make console-privacy` requested every high-tier tender, every high-tier supplier and its graph, and each list: 909 responses. It searched them for 4,515 supplier names of at least 10 characters and 2,324 natural-person RUCs, and found **0 names and 0 person RUCs**.
7. **No anomaly score and no probability are exposed.** The evaluation found the tender anomaly score at chance and the supplier lift tracking volume, and calibration found no calibrated lift (ethics §6). Only the rule score, its tier, its coverage and the fired flags are shown.
8. **Explanations are re-validated on every read** (`tenderwatch/explain/store.py`). The store does four things:
   - rebuilds the unit's packet from the current tables, with the loaders moved into `explain/units.py`;
   - serves the newest `validated` model row whose evidence hash matches, and only after it passes `validate()` again;
   - otherwise serves the template, built fresh. A `fallback` or `template` row holds the same deterministic text;
   - reports how many stored rows were skipped as stale.

   A test inserts a stale row, a row that fails validation and a good row, and checks that only the good one is served as `model`. Raw model text is never read. The API may import only `explain.{store, units, evidence, schema, template, validate, catalogue}`. A test enforces this, and another imports the app in a fresh interpreter with `litellm` blocked.
9. **Ego graph from SQL, bounded at 41 nodes.** The graph shows:
   - the supplier;
   - its top 15 buyers, counting processes it bid on or won;
   - its top 25 co-bidders from `graph_pairs`, ranked by shared processes.

   Edges carry weights. A G03 consistent-loser pair is marked with the side that never won, and members of a rotation-flagged group (G02) are marked. It is queried in SQL, because `load_graph()` would load the whole graph into the 384 MB API. The layout is cytoscape's `concentric`: the focus in the centre, buyers on the inner ring, co-bidders outside. It replaced the plan's `cose` because it is deterministic with no seed. The caption reads "Co-bidding is common in small markets; a link is not evidence of coordination."
10. **One origin.**
    - **Production.** The API image builds the console in a `node:24-alpine` stage and serves `console/dist`. Hashed assets are served at `/assets`, and `index.html` is served for any other path that is not an API path, so client-side routes work on reload. Unknown `/v1/...` paths stay 404, and path traversal is refused. There is no CORS and no extra container.
    - **Development.** `make console-dev` runs Vite on 127.0.0.1:5173 and proxies `/v1` to the API on 127.0.0.1:8000.

    Compose now passes `MASK_SALT` to the API, which needs it to mask persons. Rebuilding the image also fixed the API's restart loop: the old image predated migrations 0006 and 0007.
11. **Console: React + TypeScript + Vite, with API types generated, not written.**
    - `scripts/export_openapi.py` writes `console/src/api/openapi.json` with no server needed.
    - `npm run gen:api` turns it into `schema.d.ts`.
    - `tests/test_openapi_drift.py` fails if the committed schema drifts from the app.
    - Every page carries the banner "Risk indicators for analyst review — not a finding of wrongdoing" and the DNCP attribution. Every score goes through one `<RiskScore>` component, which always shows the tier and the label.
    - The vitest tests cover the banner and footer on all 7 routes, the score label, "Load more" without duplicates, explanation citations with the caveat, and the graph legend with its caption.
12. **Dependencies.** Each is pinned exactly in `package.json` and locked by `package-lock.json`. Versions and licences were checked with `npm view` on 2026-12-07:

    | Package | Version | Licence |
    |---|---|---|
    | react, react-dom | 19.3.1 | MIT |
    | react-router | 8.5.3 | MIT |
    | cytoscape | 3.35.0 | MIT |
    | vite | 8.4.1 | MIT |
    | @vitejs/plugin-react | 6.3.1 | MIT |
    | vitest | 5.1.2 | MIT |
    | @testing-library/react | 16.3.3 | MIT |
    | @testing-library/dom | 10.4.2 | MIT |
    | jsdom | 31.0.1 | MIT |
    | openapi-typescript | 7.13.0 | MIT |
    | typescript | **5.9.3** | Apache-2.0 |
    | @types/react, @types/react-dom, @types/node | 19.3.3, 19.3.0, 24.19.4 | MIT |

    TypeScript 7.0.2 is the current release. It was not used because openapi-typescript 7.13 requires TypeScript ^5 and uses the compiler API, which the native TypeScript 7 does not provide. TypeScript 5.9.3 is the latest 5.x. cytoscape is loaded only when the graph panel opens, so the main bundle is 276.8 kB (86.9 kB gzip) and cytoscape a separate 441.0 kB (139.4 kB gzip), per the `vite build` output.
13. **CI and demo.**
    - `make ci` = lint, typecheck, test, then `console-check` (`tsc --noEmit`, `vitest run` and `vite build`). The GitHub workflow gains a `console` job.
    - `make demo` rebuilds the stack, prints a timed walkthrough and opens the browser. It picks the buyer deterministically: among buyers with a model-validated explanation, prefer those where such a tender's winner has co-bidders, then most high-tier tenders, then buyer id.
    - `make demo-check` requests the 4 pages and 6 API calls of the demo and needs HTTP 200 plus the label, caveat or caption on each. On 2026-12-07 all 10 passed in 0.1 s, with the API container at 87.5 MiB of its 384 MiB limit.

## Consequences

- An analyst can go from a buyer to its riskiest tender, the reasons and innocent explanations, the winning bidder and its co-bidding graph in well under three minutes, and every screen says these are risk indicators, not findings.
- A screenshot of the console shows tax IDs of firms but no supplier name, no natural-person tax ID and no known person's name in a title. A person named in a title who is not a supplier and has no honorific is still a gap, and redaction should be revisited if titles are ever published.
- The API image is 778 MB (`docker image ls`, 2026-12-07). The console adds about 0.7 MB of static files; Node is used only in the build stage.
- Confirm/dismiss review, which writes analyst decisions, belongs to the live pipeline (ADR 0012) and needs authentication. The console has none, so it binds to 127.0.0.1 only.
- The source-tree hash changes with the console, as expected. `make eval` was not run.

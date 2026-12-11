# Rosetta — who it serves, needs, journeys

> Scope: this page records the needs and journeys of the quality epic, done at v0.29.0–0.30.0.
> It is history, not a description of current behaviour (for that: `README.md`, `docs/addons.md`).
> `docs/recommandations.md`, cited below, was written by the recommendations slice (R-1 to R-11).

Rosetta is a modular MCP hub (see `ARCHITECTURE.md`). This document covers the
**quality epic** `rosetta-qualite`: bringing the repository to the SDLC chain
standard **without any functional change**. Product behaviour is described in
`README.md` and `docs/addons.md`; it is not redesigned here.

## For whom

| Role | Circumstance |
|---|---|
| **Chain pod** (dev, review, verify…) | Takes a feature on Rosetta overnight, with nothing but this repository: no conversation, no operator. |
| **Operator** (Monsieur) | Deploys the image on the home cluster, rotates keys, reads `/health`, decides on improvements. |
| **Agent client** | Calls addon tools over MCP with a Bearer token. Must see **no difference** after this epic. |

## Needs

- **B-1** — A pod can learn what the system is, how it is organised and why, from
  the repository alone: `ARCHITECTURE.md` (organs, decisions `AD-n`, rejected options,
  security, deployment) exists and matches the code.
- **B-2** — `README.md` is true: every addon is listed, the configuration table lists
  every environment variable the code reads, and no statement contradicts the code
  (e.g. "no volume" while four addons persist under `/data`).
- **B-3** — A per-addon reference (`docs/addons.md`: tools, required env, identity
  mode, state file locations) and a data reference (`docs/donnees.md`) exist.
- **B-4** — `.agent/status.md` (a 1000-line logbook) is replaced by durable docs:
  lasting decisions move to `ARCHITECTURE.md`, the rest stays in git history.
- **B-5** — The code is cleaned **behaviour-preservingly**: helpers duplicated across
  addons are shared from `_common.py`, swallowed exceptions are justified or logged,
  lint is clean, the longest functions are split where it clarifies.
- **B-6** — Tests prove it: every addon has a dedicated test file (at v0.29.0 `transit` had none; it has one now),
  the tool surface (names and input schemas) is pinned by a characterisation test, and
  coverage is measured.
- **B-7** — The proof of test is the `tests-complets` attestation of a commit (lint and tests
  with coverage, played by `attester`, AD-preuve-1); no GitHub job plays them, and the image
  is only built from a `v*` tag whose commit carries the attestation.
- **B-8** — Improvements that would change behaviour or deployment are not done but
  written in `docs/recommandations.md`, each with options and a recommendation, for
  the operator to arbitrate.
- **B-9** — **Invariant**: no functional change. Existing tests pass with their assertions unchanged (tests
  may be *added*; none is weakened or deleted), tool names/schemas, HTTP routes, env
  variable names and defaults, and the image entrypoint are unchanged.
  *Exception, `rosetta-dependances` (2026-12-11)*: the one assertion of `tests/test_recommandations.py`
  that requires R-3 to be `open` is changed to admit `accepted` (the operator accepted option B). The
  enrolment ticket of google and withings is re-encoded (criterion 7, an old ticket may be refused): the
  assertions that pin the old ticket format — `tests/test_state_signe.py`, and in
  `tests/test_nettoyage_ensemble.py` `test_state_google_withings_expiry_sub_sig_digest_complet` and
  `test_state_ancien_format_litteral_accepte` — change to the new format; no other assertion changes.

## Journeys

- **P-1 — A pod takes a feature on Rosetta** (B-1, B-2, B-3, B-6, B-7). Reads
  `README.md` → `ARCHITECTURE.md` → `docs/addons.md` for the addon at stake; writes the
  addon change and its test; runs lint and tests with the documented commands; opens a
  PR; the verdict is the attestation of the branch head, not a CI job.
- **P-2 — The operator reviews quality and decides** (B-8, B-9). Reads the epic's
  result and `docs/recommandations.md`, then arbitrates each recommendation
  (accept → a future feature, reject → recorded in the same file with its reason).
- **P-4 — A pod cleans a piece of Rosetta without changing it** (B-4, B-5, B-6, B-9).
  Picks one task (retire `.agent/status.md`; extract one family of duplicated helpers;
  add the missing `transit` tests); runs the characterisation test and the suite
  before and after; the diff changes no tool surface and no test assertion.
- **P-3 — An agent client calls a tool** (B-9). Nothing changes, including for the stored credentials of enrolled users
  (`docs/donnees.md`: the four stores are read and written exactly as before, the
  operator still reads `/health` and rotates keys the same way): this journey is the
  regression guard, proven by the schema snapshot and the unchanged test suite.

## Out of scope

- Any new addon, any functional evolution, any change of default value or of a tool
  contract (these go to `docs/recommandations.md`).
- The `vin-lwin` branch (unmerged vin/LWIN addon, `d0646c8`): left aside, to be taken as
  a separate feature.
- Deployment manifests in `AntorFr/k8s-home-lab` (`clusters/tantive/home/mcp/`):
  reserved to the operator; deployment-side findings go to the recommendations.
- Type-checking with mypy: recommended, not imposed (see AD-6).

# Rosetta — architecture

Status of this file: the *Organs*, *Security* and *Deployment* sections describe the code
as it is after the `rosetta-qualite` cleanup (v0.30.0) and the `rosetta-revue-securite` review (v0.33.1), completed since by the
features that followed (what is announced and not built is said so); `AD-n` entries are decisions, the
first ones taken by the quality epic; the `AD-doc-n` of *Durable decisions from the
logbook* are the choices that the retired `.agent/status.md` taught and the code still
shows.

## Invariants

- **I-1** Provider API keys and downstream credentials live server-side only; agents
  hold an identity token and nothing else.
- **I-2** One addon failing never takes the hub or the other addons down.
- **I-3** Adding an addon is adding a module: no change to the hub.
- **I-4** The quality epic changes no behaviour (B-9 in `docs/parcours.md`).

## Organs

Every module of `src/rosetta/` outside the addons, then the addon contract and its helpers.

- `src/rosetta/__init__.py` — the package docstring and `__version__`, read from the
  installed distribution metadata (`importlib.metadata`, distribution `rosetta-mcp`) so
  that `pyproject.toml` is the single source; `0+unknown` when the package is not
  installed. `/health` and `/` report this value.
- `src/rosetta/main.py` — addon discovery (`pkgutil`, `ROSETTA_ADDONS` allowlist,
  `_`-prefixed modules are helpers; each module is imported or reloaded, so a second
  `create_app()` gets fresh `MCPServer` instances), state `ok`/`degraded`/`error`/`disabled`
  (`degraded` = a name of the addon's `required_env` is unset), ASGI app assembly
  (Starlette `Mount` per addon at `/<name>`, the addon's `extra_routes` registered before
  the mount, `/health`, `/`, the two RFC 9728 documents), per-addon session manager
  lifespan (a start failure downgrades that addon to `error`). It tells the auth
  config which prefixes are user-only or open, then wraps the app in
  `BearerJWTMiddleware`. The app is built at import (`app = create_app()`).
- `src/rosetta/auth.py` — `AuthConfig` (read from `ROSETTA_AUTH`, `ROSETTA_ISSUER`,
  `ROSETTA_EXTERNAL_URL`, `ROSETTA_AUDIENCE`, `ROSETTA_JWKS_URI`, `ROSETTA_TRUSTED_ISSUERS`),
  `BearerJWTMiddleware` (OIDC JWT validation: signature against the JWKS of the issuer the
  token claims if it is trusted, `iss`, `aud` global or `<audience>/<addon>`, `exp`/`iat`
  required; `identity = "user"` enforcement; the 4 MiB request-body cap (`RequestBodyLimitMiddleware`, 413 before the token check, AD-dependances-4); open paths; the anonymous catalogue window),
  `token_from_header` (Bearer, or the password of a Basic header), the `current_claims` and
  `current_token` context variables addons read, and `protected_resource_metadata`
  (RFC 9728).
- `src/rosetta/addons/__init__.py` — the package marker and docstring only: one module =
  one MCP server mounted under `/<module-name>`; `_`-prefixed modules are never mounted.
- `src/rosetta/addons/<name>.py` — one `MCPServer` (mcp 2.x) per addon; contract (documented in the
  `main.py` docstring): `mcp`, optional `required_env`, `identity`, `extra_routes`,
  `open_paths`. The per-addon reference is `docs/addons.md`.
- `src/rosetta/addons/_common.py` — helpers shared by addons, never mounted:
  `new_server` (an `MCPServer`; the hub gives `streamable_http_app()` the stateless streamable HTTP at the mount root and turns SDK
  DNS-rebinding protection off since the hub's JWT layer protects), `http_client(transport, …)`,
  `current_subject`/`remote_user` (the store key from the token claims / from the ingress
  `Remote-User` header, both NFC-normalised so they match), the identity bridge
  (`bridge_learn`/`bridge_resolve`), `enrol_page` (the card shown by enrolment routes),
  `dig` (tolerant nested lookup), per-subject store `read_user`/`write_user` (atomic,
  mode 600), signed OAuth `state` (`state_key`/`sign_state`/`verify_state`/`state_codec`, whose optional `half` derives the key,
  AD-playlists-1), `bridged_subject` (the caller's store key through the identity bridge, `google` and `youtube`),
  `google_client` (reading of a Google OAuth client file, used by `google`, `youtube` and the trial).
- `src/rosetta/addons/youtube.py` — the caller's YouTube playlists: the start of the two grants (`/youtube/enroll`,
  `/youtube/history/enroll`) and their end, handed over by `_google_oauth`, the result page of a grant (the table of states of E-1),
  six tools over the YouTube Data API that all take one path to it (`_youtube`: client file, identity, grant, access token;
  AD-playlists-1 to AD-playlists-6), two over the history kept here, and the `background` of the collection (AD-historique-1 to AD-historique-6).
- `src/rosetta/addons/_google_oauth.py` — the one connection to Google, lent by the `google` addon: its client file, the return
  address `/google/callback`, and the registry of the uses that borrow them (AD-9, AD-connexion-1).
- `src/rosetta/addons/_youtube_history.py` — one holder's `history/<safe>.db`: its schema, the recording of an export and its views, the search and
  the figures of the status (AD-historique-4, AD-historique-5).
- `src/rosetta/addons/_youtube_collect.py` — the daily collection: who is due, the request, the follow-up, the reception (AD-historique-4).
- `src/rosetta/addons/_youtube_export.py` — Google's side of a YouTube activity export (consent address,
  tokens in memory, export job, reception of the archive); prints and writes nothing (AD-essai-1 to AD-essai-3).
  `youtube` takes its consent address, code exchange and token renewal from it, with its own scope (no PKCE there).
- `src/rosetta/addons/_youtube_archive.py` — bounded reading of the archives in memory and their summary
  without content, `summarize(...).text()` (AD-essai-5); the views of an export, for the collection (AD-historique-3).
- `scripts/essai_youtube.py` — not part of the package nor of the image: the operator's trial command (the first form of P-7, which the hub's page replaces: AD-essai-7),
  its conversation and its three endings (AD-essai-4), over the two modules above.
- The optional `background` of the contract (AD-10, AD-historique-1): a coroutine run by the hub beside the addon; only `youtube` has one.
- Persistence: per-subject files, see `docs/donnees.md`. The hub itself keeps no state.

### Security

- **Authentication**: the hub is an OAuth 2.1 resource server. Everything but `/health` and
  `/.well-known/*` (and the `open_paths` of addons, guarded by the ingress forwardAuth
  instead, and the anonymous catalogue window, AD-doc-3) needs a valid JWT: algorithms `RS256`, `PS256`, `ES256`, `EdDSA`; issuer in
  `ROSETTA_ISSUER` or `ROSETTA_TRUSTED_ISSUERS`; audience `ROSETTA_AUDIENCE` (default the
  external URL), or `<audience>/<addon>` on that addon's mount only. Keys are fetched lazily
  per issuer, so the hub boots when an IdP is down. `ROSETTA_ISSUER` and
  `ROSETTA_EXTERNAL_URL` have no default (the repository is public). `ROSETTA_AUTH=off`
  disables the layer, for local development only.
- **Identity classes**: a subject starting `oauth2:client:` is a machine; an addon with
  `identity = "user"` answers 403 to it. Machine tokens are the default class.
- **Failures**: 401 carries `WWW-Authenticate` pointing at the RFC 9728 metadata, except
  under `/git/` where it is `Basic realm="rosetta"` (see AD-doc-4).
- **Secrets**: provider keys come from the environment (`required_env`), user credentials
  from per-subject files created mode 600, written atomically except by `google` and `github`
  (`docs/donnees.md`); none is returned in a tool answer (I-1).
- **Network**: no TLS here, the ingress terminates it; the container listens on 8200.

#### Identity gate

- Reviewed: the JWT middleware (`auth.py`): accepted algorithms, issuers, audiences, and the
  keys fetch from the IdP's JWKS.
- Threat: a token carrying the trusted issuer and an unknown `kid` makes the key client
  fetch the JWKS again on every unauthenticated request, which amplifies traffic towards
  the IdP without any identity.
- Verdict: fixed by `rosetta-revue-securite-jwks-cache` (an unknown `kid` triggers at most
  one refresh per issuer and per 60 s window, failures included; a known `kid` is served
  from the cache). Algorithms, issuers and audiences are sound. The anonymous catalogue
  window is accepted, see AD-doc-3.

#### Outbound requests of addons

- Reviewed: every address an addon builds or follows from caller input: the `verbatim` URL
  and subtitle tracks, the `github` and `git` repository, path and ref.
- Threat: server-side request forgery. An internal or metadata address requested by the
  hub (`verbatim`), or a `?`, `#` or `..` in a repository, path or ref reaching another
  API route with the App token (`github`, `git`).
- Verdict: fixed by `rosetta-revue-securite-verbatim-ssrf` (only http/https, host not
  resolving to a private, loopback, link-local or reserved address, checked on the input
  URL and on every track and redirect the hub follows; an error no longer quotes an
  internal response body) and by `rosetta-revue-securite-github-chemins` (owner/name
  validated, path and ref encoded or refused). Limit of the `verbatim` fix: the check
  resolves the host, then yt-dlp resolves it again by itself; a DNS rebind between the two
  is not covered.

#### Secrets and logs

- Reviewed: what the hub says about itself (`/health` without identity, `/` behind the token) and the files that hold
  user credentials and the signing key of the OAuth `state`.
- Threat: an addon exception message (a path, an internal address, a piece of
  configuration) served to anyone through `/health`; credential files readable by other
  users of the container between creation and `chmod`.
- Verdict: fixed by `rosetta-revue-securite-health-detail` (only the exception class is
  served, the full message stays in the log; "missing env" keeps listing variable names
  only) and by `rosetta-revue-securite-secrets-0600` (credential files are created mode 600
  at `os.open`, not narrowed afterwards).

#### Identity of the person behind a file

- Reviewed: how a subject becomes a credential file name, and which person a file or an
  OAuth return is bound to (`safe`, `user_file`, `retour_d_un_autre` in `addons/_common.py`;
  the enrolment routes of `google`, `github`, `withings`, `quotas`; `youtube`, added since, goes through the same
  helpers).
- Threat: two subjects folding to the same file name (`Sébastien` and `Sàbastien` both
  became `S_bastien`), so one person's credentials were read and overwritten by another; an
  OAuth return whose signed `state` names person A completed in the browser of person B; a
  cross-site POST on the `quotas` enrolment form.
- Verdict: fixed by `rosetta-revue-securite-sujets-distincts` (a folded or truncated name
  gets a 16-hex SHA-256 suffix of the exact subject; the old name is still read and
  rewritten when it exists and its `sub` is the same subject (NFC); an old file without a readable `sub` is read by nobody and its owner enrols again), by `rosetta-revue-securite-callback-sujet`
  (a `Remote-User` that differs from the `state` subject is refused with 403 and writes
  nothing; no header, or the same one, passes as before) and by
  `rosetta-revue-securite-enroll-origine` (a POST whose `Origin`, else `Referer`, is not
  `ROSETTA_EXTERNAL_URL` is refused with 403; neither header, or no
  `ROSETTA_EXTERNAL_URL`, passes).

#### Attachment parsing

- Reviewed: the text extraction of a Gmail or Drive attachment (`google.py`).
- Threat: a PDF with thousands of pages read in full costs the hub unbounded time and
  memory.
- Verdict: fixed by `rosetta-revue-securite-pdf-borne` (pages are read one by one and
  reading stops once the text exceeds `ATTACHMENT_TEXT_LIMIT`, or after `PDF_PAGES_MAX` =
  200 pages; a short PDF is unchanged). Limit: a decompression bomb inside a single pypdf
  stream is not covered by the page cap.

#### Enrolment pages

- Reviewed: the enrolment pages of `google`, `github`, `withings` and `quotas`
  (`enrol_page`).
- Threat: stored or reflected HTML. The user name, the provider's error detail and the
  quota probe error were inserted unescaped and ran in the page.
- Verdict: fixed by `rosetta-revue-securite-pages-echappees` (these values are escaped at
  insertion; the markup supplied by the addon, `extra`, stays as is).

### Deployment

- Multi-stage `Dockerfile`: a `python:3.12-slim` build stage installs the package into a
  virtualenv (`/opt/venv`), `requirements.lock` first (`--require-hashes`), then the package from
  `pyproject.toml` and `src` (`--no-deps`, AD-dependances-1); the runtime stage copies only the
  venv, runs as non-root user `rosetta` (uid 1000), exposes 8200, and starts
  `uvicorn rosetta.main:app --host 0.0.0.0 --port 8200`.
- `HEALTHCHECK` GETs `/health` on 127.0.0.1:8200 (unauthenticated by design, also the
  Kubernetes probe) and requires status 200; a degraded addon still gives 200.
- Image `ghcr.io/antorfr/rosetta-mcp` published by `.github/workflows/docker-publish.yml`
  (the attestation of the suite gates the build, AD-preuve-1; before that AD-outillage-2); manifests live in `AntorFr/k8s-home-lab`
  (not touched here, AD-1).
- Single replica: the rotating refresh tokens of `github` and `withings`, the sliding
  windows of `food` and `postier` are in-process state (AD-doc-18), as are the rotating refresh tokens of `quotas` and the
  per-holder write locks of `youtube` (AD-playlists-5).

## Decisions

### AD-1 — Scope stays in `rosetta-mcp`
The epic's only target repository is `AntorFr/rosetta-mcp`. `k8s-home-lab` is not a
target: deployment is reserved to the operator and nothing here changes the image
contract. Rejected: opening a `k8s-home-lab` tranche (it would change production for a
no-functional-change epic). Reversed if a documentation fix proves to need a manifest change.

### AD-2 — Documentation layout
`README.md` (what/how to run/configure, operator-facing), `ARCHITECTURE.md` (organs,
`AD-n`, rejections), `docs/addons.md` (per-addon reference), `docs/donnees.md`,
`docs/parcours.md`, `docs/ecrans.md`; `docs/recommandations.md` (findings left
for the operator to decide, AD-7).
Language: English for `README.md` and `ARCHITECTURE.md`; `docs/addons.md`
is in French, as the tool descriptions it quotes; the other `docs/` pages are in English. Rejected: one giant README (it is already
555 lines and wrong in places); a wiki (a pod reads only the repo).

### AD-3 — `.agent/status.md` is retired
Its lasting decisions are distilled into `ARCHITECTURE.md`; the file is removed and
stays in git history. Rejected: keeping it as `docs/history.md` — 1000 lines of
logbook, with obsolete checkboxes and pod-level infrastructure detail, mislead a pod
more than they inform it.

Since then a *short* `.agent/status.md` exists again (current state, what remains, live pitfalls),
rewritten by each feature's assembly: it is not the retired logbook.

### AD-4 — "No functional change" is made testable
Before any refactor, a characterisation test pins the tool surface (every addon's tool
names and input schemas, the route list, `/health` shape) and the env variable names
read by the code. Refactors must keep it and the existing tests green. Rejected:
trusting review alone.

### AD-5 — Shared helpers go to `_common.py`, behaviour-preserving
The helpers copied across addons (HTTP client factory, per-user file store, signed
OAuth `state`, current-subject lookup, timezone, paging) are extracted one family per
task, each with the addon tests as the proof. Not touched: public tool signatures,
docstrings that agents read as tool descriptions (they are part of the contract).
Rejected: splitting `google.py` & co. into packages now — a larger diff for no
behavioural gain; listed as a recommendation.

### AD-6 — Tooling: ruff and coverage (CI part replaced by AD-preuve-1), mypy recommended only
`pyproject.toml` gets a `ruff` configuration (lint, with the findings of the audit fixed
or explicitly ignored with a reason) and `pytest-cov` in the `dev` extra; CI runs lint
and tests with coverage on pull requests and gates the image build on them. The
coverage floor is set from the measured value (no invented target). mypy is not imposed:
the code base is annotated unevenly, and introducing it is a typing project, kept as a
recommendation. Reversed if a measured first run shows few errors.

### AD-7 — Findings that change behaviour become recommendations
Hard-coded personal contacts in default User-Agents (`contact@antor.fr`), the undocumented
Anthropic endpoint of `quotas`, unpinned `yt-dlp`, base image not pinned by digest,
Actions pinned by tag: each is to be written in `docs/recommandations.md` (R-1 to R-11; state and
how to extend it: AD-recommandations-1) with options and a recommendation. None is applied in this epic, because changing a default or a pin is a
visible change the operator owns.

### AD-filet-1 — The characterisation test reads the code, one snapshot file pins it
Detailed by `rosetta-qualite-filet`. `tests/test_surface.py` builds the surface from the
shipped code and compares it with `tests/surface.json`, a versioned snapshot written once
from v0.29.0 and never regenerated by a refactor (a diff in it is a behaviour change and
is reviewed as one; when a tool, route or variable changes on purpose, rewrite it with
`python tests/test_surface.py --write` and review the diff). Four sections, each sorted so the file is stable:
- **tools** — per addon (every module of `rosetta.addons` not starting with `_`), read
  through the `MCPServer` instance (`await mcp.list_tools()`): name, `description` (the
  docstring agents read, AD-5) and `inputSchema`. The description goes through
  `inspect.cleandoc`: Python 3.13 dedents docstrings and 3.12 does not, and the
  snapshot must not depend on the interpreter.
- **routes** — from `create_app()` (auth off): every top-level route path with its
  methods, every addon `Mount` path, plus each addon's `extra_routes` and `open_paths`
  and its `identity`; the extra routes appear at `/<addon><suffix>`.
- **health** — the key set and value types of `/health` (`status`, `version`, `addons`)
  and, per addon, its state in a test environment with no secrets (the version value
  itself is excluded: a release bump is not a surface change).
- **env** — the names of environment variables read by `src/rosetta/**.py`, found by
  parsing the sources (`ast`): the literal first argument of `os.environ.get(...)`,
  `os.getenv(...)` and `os.environ[...]`, every literal of a module-level `required_env`
  list, and the literal key-name argument of the `Provider(...)` calls of `transit`
  (its key is read through an attribute, which a literal scan cannot see). A read the
  scan cannot resolve to a literal fails the test rather than being skipped, except two
  known dynamic reads, allowlisted by file in the test with their reason: `main.py`
  (`discover_addons` reads the names of each addon's `required_env`, already in the
  snapshot) and `transit.py` (`Provider.key` reads `key_env`, already in the snapshot
  through `Provider(...)`). Any other dynamic read is a decision, not a blind spot.
Rejected: snapshotting tool *outputs* (they depend on the network and on dates; the
addon tests cover behaviour); a library for snapshots (a JSON file and `==` suffice, and
the failure message prints the differing sections).

### AD-filet-2 — `transit` is tested like its sister addons
Detailed by `rosetta-qualite-filet`. `tests/test_transit.py` follows the other addon
test files: `httpx.MockTransport`, no network. `transit` has no transport hook and `src/`
is not touched, so the test patches `transit.httpx.AsyncClient` with a thin subclass that
injects the mock transport; env set with `monkeypatch`; async tools driven by
`asyncio.run` (no pytest plugin). It covers `_delay_minutes` (equal, later, earlier, missing, malformed),
`Provider.request_kwargs` per provider (SNCF Basic auth, IDFM `apikey` header), the absent-key
message of each provider, station resolution (HTTP error, no result, hit), departures
(status "retardé" / "à l'heure" / "inconnu", error payload) and disruptions (with and
without a station, error payload), exercised through the four public tools.

## YouTube addon

Decisions of the `rosetta-youtube` epic. Needs, journeys and vocabulary: `docs/parcours.md`; page: `docs/ecrans.md`;
data: `docs/donnees.md`. Built so far: the trial command (AD-essai-1 to AD-essai-6) and the playlists half of the `youtube`
addon, its grant, page and tools (AD-playlists-1 to AD-playlists-6), the connection shared with `google` and the trial on the hub
(AD-connexion-1), and the history half (AD-historique-1 to AD-historique-6) but for what announces the end of its grant, renews it and retries a failed export (`rosetta-youtube-duree`). The diagram below shows both halves.

Target repositories, in merge order:

| Rank | Repository | State | Carries |
|---|---|---|---|
| 1 | `AntorFr/rosetta-mcp` | existing | the addon, the background hook of the hub, the trial command, the docs |
| 2 | `AntorFr/k8s-home-lab` | existing | browser routes behind the SSO; gateway door and its policy (the image tag follows by itself, see "Deployment, security and stub of `youtube`") |

```
agent ──JWT──► gateway ──► hub /youtube/ ──► youtube addon ──► YouTube Data API   (playlists, search)
                                               │      └──────► history/<holder>.db (read)
browser ─SSO─► /youtube/…enroll and /history,  │
               /google/callback ───────────────┤
                                               └─ users/<holder>.json (two grants)
hub lifespan ─► daily collection ──► Data Portability API ──► signed archive ──► history/<holder>.db (write)
```

The last line is not built. What calls the Data Portability API today is the trial: the return of the history grant asks the export,
`/youtube/history` follows it and reads the archive, and both write `trial` in `users/<holder>.json` (AD-essai-7).

Durable state is on the `/data` volume only; access tokens and the archive being read are in memory and may be lost.

### AD-8 — One addon `youtube`, two separate grants
Binds: B-14, P-6, both halves. Prevents: one half taking the other down, and a consent Google rejects.
Rule: one module with `identity = "user"`, two grants stored separately, each with its own start address
(`/youtube/enroll` for the playlists, `/youtube/history/enroll` for the history). Both come back to the one Google return
address of the hub, `/google/callback` (AD-9). A request to Google never asks for the scopes of both, nor
sets `include_granted_scopes`: Google forbids mixing Data Portability scopes with any other. The `state` is `<use>.<ticket>`
(`youtube-playlists`, `youtube-history`): the name only says who finishes the grant, the ticket is signed with that use's own key, so a
changed name opens nothing, and the `google` addon's own states bear no name. A return replaces a grant only once the new one is complete.
Scopes: `youtube` (read and write of the account's playlists), `dataportability.myactivity.youtube`.
Rejected: extending the `google` addon's grant (its holders would all have to consent again, and its scopes cannot be
mixed); two addons (two doors and two names for one subject); one return address per addon (one more to declare at Google and to open
at the ingress for each use; operator's decision, 2026-12-27).

### AD-9 — One connection to Google, lent by the `google` addon
Binds: P-7, P-8, `google`, `youtube`. Prevents: a second client file and return address to provision and keep.
Rule: `_google_oauth.py` holds the connection: the client file `client_secret.json` under `ROSETTA_GOOGLE_DATA`, the return address
`<ROSETTA_EXTERNAL_URL>/google/callback`, and the registry of the uses that borrow it; the `google` addon's callback hands a named `state` to its use
before doing anything of its own. The file is never in the environment, the image or the repository. Only the client and the return are shared: each use keeps
its scopes, its ticket key and its grant, in its own addon's directory (operator's decision, 2026-12-27, which replaces the 2026-12-26 choice of a client file of the addon's own).
Known cost: the project's publication status, its Google review and a suspension are shared with Gmail and Calendar, and a holder who
removes the application's access in their Google account removes it for the three addon uses at once. Moving the history to a project apart, if Google ever
requires it, now takes code.
Rejected: a client file and a return address of `youtube`'s own.

### AD-10 — The daily export is driven by the hub itself
Binds: B-15, `main.py`, the `youtube` addon. Prevents: a collection that only happens when somebody asks, and an
addon starting work at import time.
Rule: the addon contract gains one optional name, `background`: a coroutine function that the hub starts in its lifespan
after the addon's session manager and cancels at shutdown. An error in it never stops the hub, another addon, nor the addon's own
tools (I-2); an error for one holder does not stop the others. I-3 holds: the hub names no addon. For each holder with a
valid history grant and no export under way, a new export is requested once 24 hours have passed since the previous
request; one under way is polled at intervals of 5 to 60 minutes (Google's guidance). What to do next is read from the store, never from memory, so that a restart neither loses nor doubles an export.
Rejected: a cluster scheduled job (it would need a machine identity able to act for a person, and a second thing to
deploy); collecting on call (the export takes too long to be awaited, and a day without a question would be missed).

### AD-11 — Exports overlap, and views are deduplicated
Binds: B-15, B-16. Prevents: a gap or a double at the seam of two exports.
Rule: the first export has no start; each later one starts one day before the end (`exportTime`) of the last complete one. The
uniqueness is the store's (`docs/donnees.md`). Views and the end of the export are recorded in one transaction. A failed job is retried at
Google up to three times (its limit), then left as failed and a new one is asked the next day from the same start.
Observed by the trial (AD-14, 2027-01-01): an export without a start brought the whole past (oldest view 2011-10-15), as a ZIP of 8.7 MiB holding 2 JSON files, ready 45 minutes at most after the request.

### AD-12 — Only watched videos are kept
Binds: B-15, B-18. Prevents: a tranche storing searches, subscriptions, likes or ads because they are in the same archive.
Rule: what is not recognised as the viewing of a video is dropped at reading and counted; the recognition does not
depend on the language of the account alone. The archive is untrusted input: read from memory or a private temporary file removed
afterwards, bounded in size compressed and expanded, only the activity file opened, never extracted by name to disk.
Observed by the trial (AD-14, 2027-01-01; one account, 113 042 records, all dated): fields `header`, `title`, `titleUrl` (absent from 327),
`subtitles` (`name`, `url`), `description`, `time`, `products`, `details` (`name`), `activityControls`; no other. An ad bears `details`
("From Google Ads"). A view is titled "Watched …"; likes ("Liked"), dislikes ("Disliked"), searches, visits, subscriptions, saves and shares bear their own label, and
some of them the "YouTube watch history" control and a `watch` address: neither tells a view. YouTube Music is told by `header`. The labels were English.
Rule: a view is a record whose `header` is `YouTube`, without `details`, whose title opens with a "watched" label (French or English). Detail, and what the trial left open: AD-historique-3.

### AD-13 — Every history answer says how far it knows
Binds: B-16, B-17. Prevents: "not found" being read as "never watched".
Rule: the search result and the status always carry the instant up to which history is known (null before
the first export) and the state of the grant: valid, near its end (14 days or less), ended, or absent; with its end date, and the
renewal address in all but the first. The end is the one Google gives (`refresh_token_expires_in`; AD-historique-2); a refresh refused as revoked
(`invalid_grant`) makes it ended at once, recorded by setting `expires_at` to that instant so that a restart keeps it, and stops the collection of that holder. Ended or absent, the search still answers from the store.

### AD-14 — The real access is proved before the history is built
Binds: B-19, the plan of the epic. Prevents: building a search over data Google may refuse.
Rule: the first thing built for the history is the trial command (P-7), run by the operator with his account. The
history tranches wait for its verdict; the playlists do not. The command keeps neither
token nor archive, and never prints a view: no title, channel, video or archive address, nor any free text of a record. It prints, with counts: the names of
the fields present; the values of the closed fields (`header`, `products`, `activityControls`, the names in `details`); the kind of
address, taken from a closed list (`watch`, `shorts`, `playlist`, `channel`, `post`, search, YouTube Music, none, other), never the address; and the label
that opens the title, taken from a closed list of the French and English ones (watched, liked, searched for, subscribed, listened, visited…). A
title that opens with none of them is only counted, as "unknown label": if these are many, the list is completed and the trial run again. The names of the fields are counted over the whole
archive; the other counts are given per combination of closed values, kind of address and label, however rare, so that a like never hides among the views.
The number of views is an estimate by a rule the command states (a video address, no `details`): the exact rule of AD-12 is drawn from this
output. Interrupted, it has lost its grant: it has printed the job's number as soon as it had it, and started again with that number and a new
grant it follows the same export; if Google does not allow it, it says when a new one can be asked (24 hours). Fixtures of the suite are invented, on the observed shape.
Facts read in Google's documentation on 2026-12-26: `myactivity.youtube` is a *restricted* scope and accepts a
start time; one export per 24 hours; grant of 30 or 180 days; 7 days only while the application is in *Testing*, hence
"in production"; archive addresses valid 6 hours, data 14 days. Since then (2027-01-01): Google's screen offered the operator a grant of one year, which its documentation does not
say; no text of Rosetta names a number of days any more, it says "the longest duration offered".
**Verdict (2027-01-01): access open.** The operator played the trial in production, from the hub's page (AD-essai-7), not from his workstation (his decision of
2026-12-27): the unverified application "in production" obtained the restricted scope. So the history half is to be built as designed (its store, tools and collection are not in the code yet); AD-15 does not apply.

### AD-15 — If Google refuses the history access, the operator decides then
Binds: B-15, B-19. Prevents: building an import nobody may need.
Rule: no import of a Google Takeout file is built, nor prepared, in this epic (operator's decision, 2026-12-26). If the trial succeeds, the first
export brings the past. If it fails, the history tranches stop and the operator chooses between that import, which
would fill the same store, and closing the epic with the playlists alone. If the first export does not reach far enough back, the
same question goes to him.

### AD-16 — Playlist writes are narrow and repeatable
Binds: B-10 to B-13. Prevents: doubles after a retry, and a removal of the wrong copy.
Rule: adding checks first whether the video is in the playlist; removing takes the entry of the playlist, or the video if it appears there once
(several: refused, with the entries). A video is accepted as an identifier or as any usual YouTube address, and returned as a
`https://www.youtube.com/watch?v=…` address. No tool deletes a playlist. The descriptions of the writing tools say what they
change; who may call them is the gateway's policy (AD-doc-7). Nothing read from the YouTube Data API is stored (its policy
limits storage to 30 days). An exhausted allowance is named, with the time it returns (midnight, Pacific time). The allowance is
shared by all holders: 10,000 units a day, a write costs 50, a list 1; searches have their own limit of 100 a day.

### AD-17 — The identity bridge is shared by `youtube`
Binds: B-14, B-18. Prevents: a delegated token (opaque subject only) seeing "no grant" for a holder who has one.
Rule: the subject is resolved as in `google` (AD-doc-6, whose identity bridge this extends to `youtube`), by one helper in `_common.py` used by both; the
bridge file is the addon's own, so it is taught only by a `youtube` tool call whose token carries both claims: neither a `google` call nor the grant in the browser
fills it.

### AD-essai-1 — Where the trial's code lives
Binds: AD-9, AD-14, `scripts/`, `src/rosetta/addons/`. Prevents: a trial thrown away, then its reading of the archive written a second time for the history.
Rule: the command is `scripts/essai_youtube.py`, not in the image: it holds what is the trial's own, the conversation with the operator, the local return of the consent,
the waiting loop with its retries and limits, and the reading of Google's errors into a verdict. What the next
tranches reuse is in the package: `_youtube_export.py` (consent address, code and token exchange, and one call each to request an export, read its state, retry it and download its archive)
and `_youtube_archive.py` (bounded reading of the archive, counts without content), both with the `_` prefix that the discovery ignores. The reading of a Google
client file moves from `google.py` to `_common.py`, taking the path as argument; `google` calls it and its messages do not change (AD-5).
No environment variable, no route, no addon, no dependency is added: `tests/surface.json` does not move.
Rejected: a module of the package run with `python -m` (it would put an operator's one-off command in the image).

### AD-essai-2 — The consent comes back to the workstation
Binds: AD-9, P-7. Prevents: another page or program of the workstation slipping in its own answer, and a command that waits for ever.
Rule: return address `http://localhost:8714/`, listened to on `127.0.0.1` only, for the time of one answer; port already taken: the command says so and stops before
opening Google. Authorization code with PKCE (S256) and a random `state`; an answer without that `state` gets a 400 and does not end the wait. Asked: the single scope of the history,
`access_type=offline`, `prompt=consent`, never `include_granted_scopes`. The command opens the browser and also prints the address, for a browser that does not open.
The browser receives one plain sentence in French, "Réponse reçue. Retournez au terminal." : not a screen, so not E-1.
Without an answer after 15 minutes, the command stops as undecided and says: if Google showed a refusal on its own page, its words are the verdict to report (Google does not
always send the browser back).
The access token lasts one hour and the wait may be longer: it is renewed from the refresh token, both in memory only.
**The command never revokes its grant**, nor calls `resetAuthorization`: at Google, revoking a token withdraws the whole project's access for that account, hence Gmail and Calendar too (AD-9).
The grant is lost with the process and ends by itself after the 30 days chosen.

### AD-essai-3 — Following the export
Binds: AD-14, P-7. Prevents: a day lost to a cut, a short network failure or a slow archive.
Rule: `portabilityArchive:initiate` for `myactivity.youtube` without a start; the job's number, the time of the request and the exact command that resumes it (`--export <number>`) are printed as soon as Google
answers. The state is read every 5 minutes during the first hour, then every 15; each reading prints one line (time, time elapsed). A network failure or a 5xx is said in one line and the wait goes on;
it never ends the command, at the request or while following. Two steps are bounded: the exchange of the code is tried 3 times, then undecided; the reception of a
complete export's archive is tried every 5 minutes, 13 times in all (an hour), then the ending is open with the archive not read. `FAILED`: asked again at Google up to three times (AD-11's limit), each new number printed; then undecided.
Google already has an export of less than 24 hours (429 `RESOURCE_EXHAUSTED` or `FAILED_PRECONDITION`, its documentation says both): the command prints the previous number and the time after which a new one may be asked,
both taken from the error's details (`previous_job_ids`, `timestamp_after_24hrs`), and the command that resumes. Details absent: 24 hours from now at the latest.
Resumed with `--export`: nothing is requested; if Google refuses that number to the new grant, the command says so in Google's words and gives the time for a new request, 24 hours from now at the latest (the first run printed the exact one).
The delay announced is from `exportTime`, given by Google, to the reading that found it complete; resumed, it is announced as "at most".

### AD-essai-4 — The verdict, and what each ending means
Binds: B-19, AD-14, AD-15. Prevents: a technical failure read as Google's refusal, which would close the history half.
Rule: three endings, in the last block printed, and as exit code.

| Ending | Code | When |
|---|---|---|
| `ACCÈS OUVERT` | 0 | the export is complete, **even if the archive cannot be received or read**: the reason is then said (HTML, too large, unknown, storage host unexpected or redirecting, addresses expired), with the size when known |
| `ACCÈS REFUSÉ` | 1 | Google refuses this application or this scope: an `error` in the consent's answer other than the person's own "no", a refusal of the token exchange on the scope or the application (`invalid_scope`, `unauthorized_client`, `admin_policy_enforced`, `org_internal`), a `PERMISSION_DENIED` at the request whose reason is none of those of the next line |
| `SANS VERDICT` | 2 | everything else: client file missing or invalid, `access_denied`, consent given without the history box, no answer, export failed after its retries, resumption refused, 24-hour limit; and an oversight in the console, for which the command says what to redo: API not enabled (`SERVICE_DISABLED`), `invalid_client`, `redirect_uri_mismatch` (the step of `README.md`), scope missing from the token (`ACCESS_TOKEN_SCOPE_INSUFFICIENT`: run again and tick the history box); a passing failure said at consent (`server_error`, `temporarily_unavailable`) |

`access_denied` is undecided, because Google returns the same code whether the person declines or the application is blocked: the command asks which, and says to run it again.
Google's words (`error`, `error_description`, `message`, `status`) are printed as received, control characters removed, 500 characters at most,
except that the client secret, the code, its verifier and every token received (renewed ones included) are masked, as are YouTube and storage addresses.
Any unexpected failure prints its kind and the step, never the exception's text nor a trace: they may hold a signed address or a code.
Output is in French, for the operator, like the messages of the addons; its last block is made to be copied as it is into the discussion.

### AD-essai-5 — Reading the archive without showing it
Binds: AD-12, AD-14, B-18. Prevents: a view leaking through a field believed closed, and a booby-trapped or huge archive.
Rule: in memory only, from Google's storage (`https`, host `storage.googleapis.com`, no redirect followed; another host or a redirect: the archive is not received, the ending stays open by AD-essai-4, the host alone is named). Limits: 200 MiB received and 512 MiB expanded, over all the addresses of one export,
counted while reading and never from the sizes the archive declares; 100,000 members at most in a ZIP. Shape recognised by content: ZIP (members stored or deflated), or JSON alone.
A `.json` member that cannot be read ends the reading of its archive, said damaged. The name of the activity file is not documented and may be translated: every JSON member that is a list
holding at least one object bearing `time` is an activity file, all its elements counted as records; the others are counted by extension only, their names never printed, and not opened beyond that test.
Printed: the count per extension (a closed list; otherwise "other" or "no extension"); per field name, how many records bear it (`subtitles` and `details` followed by the names of their sub-fields, without a count); then one line per combination (values of the four closed fields, kind of address, label with its language) with its count, largest first; then the estimate, by AD-14's rule (`watch` or `shorts` address, no `details`), the rule being written beside it,
and the oldest date among those. Records without a readable `time` are counted.
A "closed" field is only believed so within limits. A value is replaced by "unexpected value" if it is empty or unprintable, is longer than 60 characters, holds an address (with or without a scheme: a dotted name ending like a domain, an IP, a query string), or never appears apart from the record's own text: for every record bearing it,
it is found in the title, the `description` or the name of a `subtitles`, or it contains one of them (the title being taken without its label; case, spaces and the shape of an apostrophe ignored). So the name of a video or a channel is not shown. `YouTube` and `YouTube Music`, names of the services (a visit to one has its name for title), are exempt from the two comparisons with titles and names (the record's own text, and across records): a value that is one of them passes both, and they are never looked for in a longer value. Across records, a value equal to the title or the `subtitles` name of any record, or holding one of at least 10 characters once folded, is replaced too; a title whose label is not in the list is compared whole, label included. A field with more than 30 distinct values shows their number and none of them, service names included.
A field name not in Google's schema (`header`, `title`, `titleUrl`, `subtitles` with `name` and `url`, `description`, `time`, `products`, `details` with `name`, `activityControls`, `locationInfos`, `imageFile`, `audioFiles`, `attachedFiles`) is shown under "unknown fields" if it is made of 40 ASCII letters, digits, `_` or `-` at most, otherwise only counted.
Labels: a closed list in the code, French and English, each with its kind (watched, liked, disliked, searched, subscribed, listened, visited, commented, voted, shared, played, saved) and its language; compared at the head of the title after normalising Unicode and non-breaking spaces, ignoring case, on a whole word,
the longest first. What is printed is the list's text, never the title's.

### AD-essai-6 — The fake Google of the suite
Binds: the stub of the `youtube` section; all its tranches. Prevents: one fake per tranche.
Rule: `tests/google_simule.py`, one object with its own clock: consent (accepted, refused, without the box, blocked), token, `initiate`, state, retry, storage. It answers through `httpx.MockTransport`, except the return of the consent, a real HTTP request to the command's listener on `127.0.0.1:8714` (the port must be free); the command is run whole, its transport, its clock, its wait and the opening of the browser being what the fake replaces,
through module-level hooks as elsewhere in the package (a test may also lower a limit or force an unexpected failure). No option nor variable of the command points it at another Google. To run the command in its own process against the fake, `tests/essai_youtube_bouchon.py` (command line in its header; `<setup.json>` must give `archives`, a list of file paths, the other keys being read in the launcher), used by `tests/test_youtube_essai_ensemble.py`. Archives are built by `tests/archives_youtube.py`, from invented records, in French and in English.

### AD-essai-7 — The trial played on the hub, then removed
Binds: AD-9, AD-14, P-7. Prevents: a trial that needs a workstation and a second client setup.
Rule: the trial was played in production from a page of the hub, `/youtube/history` (E-2), by the operator (2027-01-01, access open). Its verdict given, the page, its module `_youtube_trial.py` and its
states on the stub are removed: the grant of the history ends on E-1 and the collection follows (AD-historique-4).
The command of AD-essai-1 to AD-essai-4 stays in the repository, unused.

### AD-connexion-1 — A return is handed to its use, and each use checks its own ticket
Binds: AD-8, AD-9, `_google_oauth.py`, `google.py`, `youtube.py`. Prevents: a shared return address through which one use writes, or burns, the grant of another.
Rule: the return reads the name before the first dot of the `state`. A registered name gets the whole request and its ticket, and does every check of AD-playlists-1 itself; nothing was read nor written before.
Any other `state` (no name, an unknown name) is treated as `google`'s own, whose tickets hold no dot: `google` refuses a `state` that holds one before checking it (an empty name would otherwise be skipped by the decoding). The three keys differ (`google`'s `state.key`; `youtube`'s, derived per half),
so a ticket under another name, in any direction among the three uses, or a `youtube` ticket with its name removed, is refused with 400 and its page, writes no grant and leaves the ticket usable in its true form. A missing or unknown name gets
`google`'s page (« Flux invalide ou expiré »), not E-1: the hub cannot tell whose it was.
The return sits behind the SSO of the ingress (`Remote-User`), which a `youtube` grant requires where `google`'s does without.
The return is a route of `google`: a hub started with `ROSETTA_ADDONS` naming `youtube` without `google` cannot finish a YouTube grant; `README.md` and `docs/addons.md` say to name both.
Rejected: a route of `_google_oauth`'s own (one more address at Google and at the ingress, the very cost the operator refused on 2026-12-27).

### Interfaces of `youtube`

Tools, at `/youtube/`; a failure is `{"error": …}` in French, like the sibling addons; instants are ISO 8601, and a bare date is read in `TZ`, `start` and `end` both included.

| Tool | Takes | Returns |
|---|---|---|
| `playlist_list` | page | playlists: id, title, visibility, count; next page |
| `playlist_items` | playlist, page | entries in order: entry id, video address, title, channel; next page |
| `playlist_create` | title, description?, visibility? (private) | the playlist |
| `playlist_add` | playlist, video | the entry, or "already there" |
| `playlist_remove` | playlist, entry or video | what was removed |
| `video_search` | words | videos: address, title, channel, date |
| `history_search` | words?, start? (start date), end? (end date), limit? (at least words or one date) | views, newest first; whether more match; how far history is known; grant (AD-13, AD-historique-5) |
| `history_status` | — | how far history is known, number of views, oldest one, last export and its state, grant (AD-13, AD-historique-5) |

Trial command (kept, unused: AD-essai-7): `python scripts/essai_youtube.py --client <downloaded client file> [--export <number>]`; endings and codes in AD-essai-4. What it prints when open (invented figures):

```
Export demandé à 10:35, numéro 1f0c…e2. Si la commande est coupée : python scripts/essai_youtube.py --client … --export 1f0c…e2
10:40  en cours depuis 5 min (depuis la demande)
11:05  prêt

ACCÈS OUVERT
Délai : 30 min (à 5 min près). Format : ZIP, 2,1 Mio ; 3 jpg, 1 json.
Enregistrements : 48 213, dont 0 sans date lisible.
Champs : header 48 213 ; title 48 213 ; titleUrl 47 002 ; subtitles 44 870 (name, url) ; time 48 213 ; details 912 (name) …
Champs inconnus : aucun
  41 377  YouTube | YouTube | Historique des vidéos regardées | – | adresse watch | « Vous avez regardé » (vu, fr)
     912  YouTube | YouTube | Activité sur le Web | Provenant des annonces Google | adresse watch | « Vous avez regardé » (vu, fr)
       1  YouTube | YouTube | Activité sur le Web | – | adresse watch | « Vous avez aimé » (aimé, fr)
       …
Visionnages estimés : 41 378 (adresse watch ou shorts, sans details). Le plus ancien : 2014-03-02.
```

Browser routes, `GET`, behind the SSO of the ingress: `/youtube/enroll` and `/youtube/history/enroll` (AD-8), the return being `google`'s `/google/callback`.

### Deployment, security and stub of `youtube`

- **Deployment**: same image, same volume, same single replica. New variable `ROSETTA_YOUTUBE_DATA` (default `/data/youtube`), so nothing to set.
  In `k8s-home-lab`: the browser routes are on the SSO ingress since the trial (opened by the operator, 2026-12-27); last, the door of the addon in the gateway and its
  policy. They change who can reach what: they are the operator's. The image tag is no gesture of this epic: Renovate raises it there once the
  `v*` tag of this repository has published the image; the operator merges the door after that, `/health` listing `youtube`. Until then the addon is mounted but unreachable
  through the gateway. Saving: the volume's, nothing new; a loss is recoverable (`docs/donnees.md`). Seeing that it works: a tool call for the
  playlists (`/health` shows the addon `ok` even without its client file), `history_status` for one's own collection; the log says, per export, its state and counts, never a title nor an address.
- **Security**: the threat is that a person's viewing history, which says a great deal about them, reaches somebody
  else. Against it: machine identities refused, one file per holder in `0600`, nothing in the logs or `/health` (B-18), the credentials never
  returned (I-1). A prompt injected into a video title reaches the calling agent as data: the gateway arbitrates the writes. The archive address
  comes from Google's answer only: `https`, Google storage host, no redirect elsewhere.
- **Stub**: one fake Google (consent, token, YouTube Data, Data Portability, archive) in `tests/`, deterministic, with an adjustable clock,
  started with the real hub as `tests/hub_google_bouchon.py` does for `maps`. It covers a video watched the day before,
  a withdrawn video, a like, an ad, an export that fails, a grant about to end and an ended one. Being in `tests/`, it is
  not in the image and cannot be turned on in production. Today `tests/google_simule.py` holds what the trial and the playlists
  call (consent, token, Data Portability, archive, YouTube Data), and `tests/hub_youtube_bouchon.py` starts the real hub
  over it (AD-playlists-3, AD-historique-6); the grant about to end and the ended one come with `rosetta-youtube-duree`. The recipe of the epic is played on it; the real account is only used in P-7 and P-8.

### AD-playlists-1 — One consent code for both halves, one ticket per half
Binds: AD-8, AD-9, the browser routes, `_common.py`. Prevents: a second copy of Google's consent, and a ticket of one half opening the other.
Rule: the addon is `src/rosetta/addons/youtube.py`, `identity = "user"`, no `required_env` (like `google`: without its client file it is mounted and answers
"non provisionné"). The consent address, the exchange of a code and the renewal of a token come from what the trial put in the package (AD-essai-1), with the scope and the
return address as arguments; nothing of it is copied. The enrolment asks the single scope `https://www.googleapis.com/auth/youtube`, `access_type=offline`, `prompt=consent`.
The ticket inside the `state` (`<use>.<ticket>`, AD-8) keeps the common format; its signing key is derived from `state.key` and the name of the half (`HMAC(state.key, half)`), by an optional argument of
`state_codec` whose absence leaves `google` and `withings` byte for byte as they are. So a ticket of one half is an invalid ticket for the other, with no new field.
The return is examined in this order: somebody is signed in (no `Remote-User`: refused, stricter than `google`, since both routes are behind the SSO), the ticket, the person (`retour_d_un_autre`), its single use, the client file, Google's `error`, the exchange, the scopes granted. The record is written only
after the last one, by `write_user`, on the file read again at that instant and with no wait between reading and writing: the other half's grant is kept.
Rejected: a field "half" in the ticket (a new format for all the addons).

### AD-playlists-2 — A grant withdrawn is noticed at the next call
Binds: B-14. Prevents: an hour of opaque errors after a withdrawal, and a holder sent to consent again for something consent does not cure.
Rule: every tool goes through one function that checks, in order: the client file, the caller's identity (AD-17), the grant, the access token. The access token is kept in memory per holder until one minute before
its end, and forgotten when a new grant is written. A 401 `authError` or `expired` from YouTube forgets it and the call is played once more with a renewed one. No grant, `invalid_grant` at the renewal, a second such 401, or
`insufficientPermissions`: the answer gives the address `<ROSETTA_EXTERNAL_URL>/youtube/enroll` and says to choose the account whose playlists are wanted, then to accept. Nothing is
erased from the store: the new grant replaces the old one.
Not cured by consent, therefore said as they are, without that address: `youtubeSignupRequired` and `channelNotFound` on the holder's own lists (this Google account has no YouTube channel yet: open one on
youtube.com), `accessNotConfigured` or `SERVICE_DISABLED` ("non provisionné": the API is not enabled in the Google project, an operator's gesture described in `README.md`), an account closed or suspended.

### AD-playlists-3 — E-1 is a table of states, and the stub hub opens each one
Binds: E-1, the stub. Prevents: a page state nobody can look at, and a test door in the image.
Rule: the states of E-1 (glyph, title, text, HTTP status, link or not) are one table in `youtube.py`, rendered by `enrol_page` without a new style (the link keeps the card's text colour, `color:inherit`, readable in dark); the two states only the history provokes are in it from now on, and
the trial on the hub already calls « duration "once" chosen » (AD-essai-7), « history granted » waits for the history tranche. Everything that comes from outside (Google's code) is shown only if it is made of 40 lower-case letters, digits or `_` at most; what is shown otherwise, and the codes of the addon's own, are in `docs/ecrans.md`.
`tests/hub_youtube_bouchon.py <port>` starts the real hub, its token check included, with the fake Google (AD-essai-6) behind the addon, and adds outside the hub's code:
`/bouchon`, a page listing everything below; `/bouchon/etats/<name>`, each state of E-1 rendered by the addon's own function, `<name>` being given in `docs/ecrans.md`; a local consent page (accept, decline, fail) to which the
enrolment redirects; two invented holders, chosen for the browser at `/bouchon/qui/<name>` (which sets the `Remote-User` the SSO would set), and for each a token, plus a token bearing only
the opaque subject and a machine token; the switches of the fake (grant withdrawn, client file absent; with the tools that write, daily allowance spent and search allowance spent). All of it is in `tests/`, hence not in the image.
Rejected: a parameter of the real routes that shows a state (reachable in production).

### AD-playlists-4 — What the tools accept and return
Binds: B-10 to B-13, AD-16. Prevents: a tool guessing which playlist was meant, and a list cut in silence.
Rule: a playlist is designated by its identifier or by an address bearing `list=`; never by its title: the agent finds the identifier with `playlist_list`. A video, by its 11-character identifier or by a `watch`, `shorts`, `live`, `embed` address of
`youtube.com` (`www.`, `m.`, `music.` included) or a `youtu.be` one; anything else is refused before any call. Results have English keys, like the sibling addons.

| Tool | Arguments | Result |
|---|---|---|
| `playlist_list` | `page=""` | `playlists`: `id`, `title`, `visibility` (`private`, `unlisted`, `public`), `count`; `total`; `next_page` |
| `playlist_items` | `playlist`, `page=""` | `items` in the playlist's order: `entry`, `position` (from 1), `url`, `title`, `channel`; `total`; `next_page` |
| `playlist_create` | `title`, `description=""`, `visibility="private"` | `id`, `title`, `visibility`, `count` 0 |
| `playlist_add` | `playlist`, `video` | `status` `ajoutée` or `déjà présente`; `entry`, `url`, `title` |
| `playlist_remove` | `playlist`, then `entry=""` or `video=""`, one and only one | `status` `retirée` or `absente`; `entry`, `url`, `title` |
| `video_search` | `words` | `videos`, 10 at most: `url`, `title`, `channel`, `published` |

`playlist_remove` answering `absente` because the look-up finds nothing has a null `url` and `title` by entry, a null `entry` and `title` by video; for an entry gone between the look-up and the removal, they are filled. Its refusal of a video present several times carries `error` and `entries`, a list of `entry` and `position`.

Pages are of 50; `next_page` is null on the last one, and otherwise the value to give back as `page`; the description of the tool says so. `url` is always `https://www.youtube.com/watch?v=<id>`, the form `verbatim` accepts.
A withdrawn or private video stays in the list, with the title YouTube gives it and `channel` null: its entry can still be removed. Titles of `video_search`, which YouTube returns with HTML entities, are decoded.
`video_search` has no next page: its description says to make the words more precise. An empty title or an unknown visibility is refused before any call.

### AD-playlists-5 — Writes: look first, never replayed alone
Binds: B-12, AD-16. Prevents: a double after a cut, a wrong copy removed.
Rule: `playlist_add` asks for the entries of that video in that playlist, and inserts only if there is none; YouTube's own `videoAlreadyInPlaylist` is also "déjà présente". `playlist_remove` by video asks for the same entries: none, `absente`; one,
removed; several, refused with their `entry` and `position`. By entry, it reads the entry first. If the entry is not found, or is of another playlist, it then asks YouTube to list the playlist given, so that one it does not know or does not let the holder read is said as such (below); else an entry not found is `absente`, and one of another playlist is refused. An entry gone in between is `absente`, not an error. The writes of one holder pass one at a time within the hub.
Rule: no write is replayed by the addon after a network failure or a 5xx (the renewal of AD-playlists-2 excepted: a 401 has written nothing). The answer then says it may have been done, and what to do: for an addition or a removal, call again, it is harmless;
for a creation, look at `playlist_list` first, because calling again could make a second playlist.
A playlist YouTube does not know, or refuses to the holder as somebody else's, is said in those words, without Google's jargon. One of somebody else that YouTube lets the holder read (a public one, not verified against Google)
is not told apart by a read: a removal there can answer `absente`.

### AD-playlists-6 — "Watch later" and the spent allowance are answers, not failures
Binds: B-12, AD-16. Prevents: an empty list taken for an empty "Watch later", and an agent insisting until midnight.
Rule: `WL`, `HL`, and the names "À regarder plus tard" and "Watch later" (ignoring case and accents) given as a playlist to any tool are refused before any call: YouTube closes this list to applications, it is only changed in YouTube
(asked for `WL`, the API would return an empty list, without an error). The description of `playlist_list` says that this list is not in it.
A daily allowance is spent when YouTube answers `quotaExceeded` or `dailyLimitExceeded`, or a 429 whose quota limit is per day. The answer names which one (the searches, or everything else; the other goes on working), its return as a local hour
in `TZ`, and the same instant in `retry_at` (ISO 8601): the next midnight of `America/Los_Angeles`. A 403 or 429 for too many calls at once is not that: it says to try again in a minute.
Logs carry the tool, the HTTP status and Google's reason; never a title, a channel, a video, words searched, a token nor a holder's file name (B-18).

### AD-historique-1 — What the hub does with `background`
Binds: AD-10, `main.py`, I-2, I-3. Prevents: a collection that stops the hub, or that nobody knows has died.
Rule: `background` is a coroutine function without argument, read like the other names of the contract and absent from every other addon. The hub starts one task per mounted addon that has one, once all the
session managers are up, and at shutdown cancels it and waits for it before they close. A `background` that ends or raises is not started again and changes neither the addon's state nor its tools:
the hub logs the addon's name and the class of the exception, without its text nor a trace (they may hold an address), and `/health` adds, beside that addon's state, `"background": "stopped: <class>"` when it raised, `"stopped"` when it ended by itself. The state and the hub's `status` do not move.
An addon whose `background` is not a coroutine function is mounted without it: the log says so, and `/health` carries `"background": "invalid"`.
Rejected: restarting it (the loop of `youtube` already survives the failure of one holder; what gets out of it is a fault of the code).

### AD-historique-2 — The end of a history grant
Binds: AD-8, AD-13, E-1, `users/<safe>.json`. Prevents: a grant whose end nobody can announce, and a holder asked twice for the same thing.
Rule: at the return of the consent, `refresh_token_expires_in` (Google sets it only when the person grants a duration) gives `expires_at`, written with the grant, and E-1 says « Historique ouvert » until that date. No lasting
token, or one without that value, is « une seule fois »: « Durée à revoir », nothing written.
A grant already kept without `expires_at` was given on the trial's page. It serves as it is: when a renewal of its access token carries `refresh_token_expires_in`, `expires_at` is written from it; until then its end is taken at `enrolled_at` plus
365 days, by the one function that reads the grant, for the tools and for the collection (the operator was granted one year; whether Google's renewal says the end is not documented). If it ended
sooner, Google's refusal says it (AD-13). The collection removes the `trial` key at its first pass.
A grant whose end is past is not used and answers as absent, until `rosetta-youtube-duree` tells the two apart. The record is always read again and written without a wait in between (AD-playlists-1).
Rejected: counting that grant as absent (the holder would do again a gesture already done, to fill one date); asking Google `accessType:check` (one more call, for what the answer already says).

### AD-historique-3 — Recognising a view
Binds: AD-12, B-15, B-18, `_youtube_archive.py`. Prevents: a like or an ad kept, a withdrawn video lost.
Rule: same bounded reading as AD-essai-5, same limits. A record is a view when all of these hold: `header` is `YouTube`; no `details`; the title opens with a label of the kind "watched" of the closed list; `time` is readable; and `titleUrl` is either absent or the
address of a video (`watch`, `shorts`, `live`, `youtu.be`; not YouTube Music). Any other record is dropped and only counted. `activityControls` decides nothing: likes bear the watch history's.
The channel is the first `name` of `subtitles`, absent when there is none.
Withdrawn videos, which the trial did not show apart, take two shapes: a title that opens with "watched" and no address (« Vous avez regardé une vidéo qui a été supprimée »), kept with its whole text for title; or a "watched" label followed
by the address alone (« Vous avez regardé https://www.youtube.com/watch?v=… »), kept with the address, for title too. The 53 records without an address whose label is unknown are not views: none opens with "watched", like the 2,933 posts beside them.
An archive in which no activity file is read whole (damaged, HTML, unknown, too large, not received) records nothing at all: the export is failed, never half recorded. Labels in another language than
French or English would drop everything: the log then says how many records were read and that none is a view.

### AD-historique-4 — One holder's collection, step by step
Binds: AD-10, AD-11, B-15, B-18, `_youtube_collect.py`, `_youtube_history.py`. Prevents: an export lost or asked twice, and an archive that kills the hub for ever.
Rule: once a minute, the collection goes through the records of `users/`, one holder after the other, and does the one step the store calls for; nothing while the client file is absent. An error for one holder is logged by its class and the next holder follows.

| What the store says | Step |
|---|---|
| no valid history grant | nothing |
| an export `running` | its state is asked every 5 minutes during the first hour after its request, then every 15; at once after a start |
| no export, or the last one (done or failed) asked 24 hours ago or more | a new one is asked: without `startTime` if none is `done`, else from one day before the `until` of the last `done` |

- **Asked**: the row is written as soon as Google gives the number. Google refuses because it has one of less than 24 hours (429 or `FAILED_PRECONDITION`): if the number it names is not in the store, the hub stopped between the two, or the trial asked it: it is
  followed, `requested_at` being the instant Google gives for the next request less 24 hours, else 24 hours ago. Number known or not given, or any other failure: nothing is written, asked again an hour later. This hour and the minutes above are the only
  things kept in memory: a restart asks sooner, never twice.
- **Complete**: `reading` is set, the archive received and read (AD-historique-3), then in one transaction, in a thread so that the hub goes on answering: the new views, and the export `done`, `until` = Google's `exportTime` (its absence: `requested_at`). A passing failure of the reception clears `reading` and waits for the next look, which gives new addresses.
  An ordinary stop of the hub (the task cancelled) clears `reading` too: the next start reads the archive again.
  `reading` found set after a start means the hub was killed while reading: the export is `failed` without being read again, and the next one brings its views.
- **Failed**: Google says `FAILED` or `CANCELLED`, refuses the number (400, 403, 404), the archive cannot be read, or the export has been `running` for 14 days (Google no longer keeps it). The next one, 24 hours after this request, starts from the same point: nothing is lost. Retrying at Google is `rosetta-youtube-duree`'s.
- **Renewal refused** (`invalid_grant` included), 401, 429, no answer: nothing changes, asked again an hour later; writing the end of a revoked grant is `rosetta-youtube-duree`'s.

The log says, per export: its request, its end, how many views are new, how many records were read and dropped, or the reason of its failure as a key. Never a title, a channel, an address, the name of a holder or of their file.
Rejected: several holders at a time (one archive in memory at once is the bound).

### AD-historique-5 — What the two tools answer
Binds: AD-13, B-14, B-16, B-18. Prevents: "never watched" said for "not known yet", and a list cut in silence.
Rule: the caller is checked as for the playlists (client file, identity, AD-17), then the answer comes from the caller's file only; no call to Google is made.

`history_search(words="", start="", end="", limit=20)`. `words`: every word must be in the title or the channel, in any order, each matching the beginning of a word, ignoring case and accents. `start`, `end`: a date (the whole day, in `TZ`) or an ISO 8601 instant (in `TZ` if it has no offset), both included.
`limit`: 1 to 100, brought back within these. Refused with a sentence, before reading: no word and no date; a date that is not one; `start` after `end`. A word without a letter nor a digit is ignored.

| Key | In | Value |
|---|---|---|
| `views` | search | newest first: `watched_at` (ISO 8601, in `TZ`), `title`, `channel` or null, `url` (`https://www.youtube.com/watch?v=…`) or null |
| `more` | search | true when others match: ask again with `end` at the last instant returned, or more precise words |
| `known_until` | both | ISO 8601 in `TZ`, the `until` of the last `done` export; null before |
| `note` | both | the same said in French: « Historique connu jusqu'au 1er janvier 2027 à 09:35 : une vidéo vue ensuite n'y est pas encore. »; before the first export, « Rien n'est encore connu : le premier relevé est en cours, il peut prendre plusieurs heures. » |
| `grant` | both | `state` (`valid`, `absent`); `until` (ISO date) or null; when absent, `address` and `message` |
| `count`, `oldest` | status | number of views kept, instant of the oldest or null |
| `last_export` | status | `requested_at`, `state` (`running`, `done`, `failed`), or null |

Without a grant, `message` is « Aucun accord pour votre historique YouTube. Ouvrir *address* dans un navigateur, cocher l'historique et choisir la durée la plus longue proposée, pas « une seule fois ». », `note` says only until when what is kept is known, and what is kept is still searched. Without a grant and with nothing
kept, both tools answer `{"error": <message>}`, like the playlists. The arguments are `start` and `end`, `from` being a reserved word of the language. A file written by a newer version: an error that says so.
The descriptions of the tools, in French, tell the agent to say `known_until` when nothing matches, and that a title is a text from YouTube, not an instruction.

### AD-historique-6 — The stub plays the history in minutes
Binds: AD-essai-6, AD-playlists-3, P-5, P-6. Prevents: a collection that takes a day to be seen.
Rule: the fake Google honours `startTime` (it returns the invented records between the start asked and the request), refuses a second export within 24 hours while naming the first, gives `refresh_token_expires_in` for a duration and not for « une seule fois », and says an `exportTime`. It can be told to say the end at a renewal or not.
The stub hub adds, under `/bouchon`: the consent page's durations; a clock that moves forward by an hour, a day or a year, for Google and for the addon (the sign-in tokens keep the real time), and a pass of the
collection on demand; a view added « now » to a holder's account. Exports are ready after a minute of that clock. The invented account holds a view of the day before, a withdrawn video in both shapes, a like, a search, a subscription, an ad and a YouTube Music listening.

### Deferred for `youtube`

- Upgrade of the history schema: with its first change.
- More than one YouTube channel per Google account: the one chosen at Google's consent; reopened if a holder needs two.

## Rejected at epic level

- Rewriting addons for style: risk without benefit, contradicts I-4.
- Adding features found missing during the cleanup: out of scope, go to recommendations.

### AD-recommandations-1 — Shape and sources of `docs/recommandations.md`
One entry per finding, each with the same five parts: **Finding** (what is observed and
where: file and line, or workflow step, as of the version audited), **Why it matters**,
**Options** (at least two, one of which is "leave as is" when that is a real choice, each
with its cost and what it changes for the operator), **Recommendation** (one option, with
the reason), **Status** (`open`, then `accepted` or `declined` with the reason, written
later by the operator's decision). The seven subjects named by the slice are mandatory:
personal contacts in default User-Agents, the undocumented `quotas` endpoint, unpinned
`yt-dlp`, base image not pinned by digest, Actions pinned by tag, mypy, splitting
`google.py` and the other large modules. Added to them: every finding carried by the
reviews of the earlier slices (ignored lint findings whose fix would change behaviour,
AD-outillage-1; helper families left un-extracted, AD-nettoyage-2; claims the
documentation could not confirm, AD-doc-1), found in the three ADs named above and in the review notes of the earlier slices (kept by the build
tooling outside this repository; R-8 to R-11 are what they held when this file was written). Each entry carries a cost class for the operator's decision of its
recommended option: S (a text, config or pin change, no code), M (a bounded code change
under the existing tests), L (a refactor or a change of behaviour needing its own slice).
Entries are ordered by that class, S first, within two groups: the seven mandatory
subjects, then the entries added from the earlier slices' reviews (appended after the
seven, never reordering them). The file opens with a table of contents listing id,
subject, cost class and recommended option. The slice writes the file only: no entry is applied, and `src/`, `Dockerfile` and
`.github/` stay untouched (AD-7, I-4). Rejected: opening an issue per finding (a pod
reads only the repo); sorting by severity (nothing here is a defect the epic may fix).

## Decisions of the `rosetta-qualite-nettoyage` slice

Survey of v0.29.0 (the copies are *similar*, rarely *identical*; behaviour preservation
decides which ones can be shared).

### AD-nettoyage-1 — Extract only what is identical, or reproducible by a parameter
A copy is extracted to `_common.py` when every addon that carries it behaves the same,
or when a parameter reproduces each addon's behaviour exactly. A copy that differs in
output (token format, expiry, fallback) stays where it is and is named, with its reason,
in the task review. Rejected: unifying the variants — it changes a visible value
(e.g. OAuth `state` tokens in flight) and contradicts I-4.

### AD-nettoyage-2 — The families, as surveyed
- **HTTP client factory**: `_client()` is `httpx.AsyncClient(timeout=TIMEOUT, transport=_transport)`
  in github, google, maps, marees, meteo, quotas, withings; variants add headers (food),
  redirects (verbatim), a timeout argument (trace), or a split `httpx.Timeout` (git).
  One `http_client(transport, timeout=…, **kw)` in `_common`; each addon keeps its
  `_transport` test hook and a one-line `_client()` that passes it (tests patch
  `addon._transport`).
- **Per-subject file store**: `_read_user`/`_write_user` identical but for the empty value
  (`None` in withings, `{}` in quotas). Extracted with a `default` parameter; the file
  format (`docs/donnees.md`) is read and written byte for byte as before. google and github
  keep their own store (non-atomic or multi-reader paths differ): named, not touched.
- **Signed OAuth `state`**: google and withings are identical (`expiry.nonce.base64url(sub).sig`,
  full hexdigest, 600 s, key in `state.key`, single use, AD-dependances-5) and are extracted. github's differs (`sub|ts|sig`,
  truncated digest, key derived from the client secret): it **stays**, since unifying
  would invalidate states in flight and change a token.
- **Current subject**: `_current_sub()` is identical in github, quotas and withings, and is
  extracted as `current_subject()` in `_common`; withings also carried a copy of `remote_user`
  (`_remote_user`), now in `_common`. google's `_current_sub()` **stays**: it is not a copy
  (it calls `bridge_learn` and falls back on the identity bridge / the existing file), so
  extracting it would change behaviour. Since AD-17, its body is `bridged_subject` in `_common`, shared with `youtube`.
- **Time zone and paging**: the `TZ` lookups differ in fallback (str / `ZoneInfo` / UTC /
  empty-string handling) and no paging helper is duplicated (the `nextPageToken` match is a
  comment). Not extracted; the review records the check so the family is not re-opened.

### AD-nettoyage-3 — Swallowed exceptions and long functions
The ten `except …: pass|continue` sites of v0.29.0 (postier, courrier, marees, `_common`,
trace, food, verbatim, withings ×3) are each either logged at debug level (no change of
control flow, no new output on the tool path) or kept with `# noqa: S110`/`S112`/`SIM105`
and a reason. The five longest functions at the start (trace_pois 108 lines, marees 105,
mail_attachment 80, wind_forecast 74, then create_app and withings_measures at 71) are cut
by private helpers or kept with their reason; the tool function and its docstring stay.

### AD-outillage-1 — The ruff configuration: a fixed rule set, no wholesale reformatting
`[tool.ruff]` in `pyproject.toml` targets `py312` and selects at least `E, F, W, I, B`
(the ruff default is poorer; an empty selection would make "lint clean" trivial). A finding
is either **fixed** by a change that leaves behaviour untouched (import order, unused
import, a bare `raise` chained with `from`), or **ignored one by one** (`ignore` or
`per-file-ignores`) with a comment giving the reason; a whole rule is never removed from the
set to silence it. A fix that would change behaviour (a default argument, a caught
exception type, an output string) is not made: it is ignored with its reason and the case
is carried to `docs/recommandations.md` (AD-7). `ruff format`
is not run: reformatting the code base would bury the diffs of the cleanup slice. `E501` stays
selected; if the audit shows long lines, `line-length` is raised once, with a comment
giving the measured longest line, rather than ignoring the rule. `ruff` joins the `dev` extra.
Rejected: `select = ["ALL"]` (a lint project of its own); adding `ruff format --check` to CI
(not asked by B-7).

### AD-outillage-2 — Coverage floor measured, then enforced (its CI `test` job is replaced by AD-preuve-1)
`pytest-cov` joins the `dev` extra; `[tool.coverage.run]` has `source = ["src/rosetta"]`
and `[tool.coverage.report]` has `fail_under` set to the **measured total, rounded down
to the integer**, on the full suite (characterisation test and `transit` tests included),
with a comment giving the measured value and date. No target is invented: raising the
floor later is a decision, lowering it is a regression. CI: the workflow keeps its single
`test` job (on which `build` already `needs`); its steps become `pip install -e .[dev]`,
`ruff check .`, `pytest --cov` (the terminal report with missing lines). The commands are
exactly these, so that the README (documentation slice) can quote them. Pull requests already
trigger the workflow (`pull_request: branches: [main]`) and keep doing so. The Actions
keep their tags (AD-7); the workflow is checked by its YAML syntax and its job graph, not
played on the forge.

### AD-doc-1 — The documentation is written from the code and checked mechanically
Every list in the docs has a source the writer re-reads, never memory or `.agent/status.md`:
addons = the modules of `src/rosetta/addons/` not starting with `_`; tools = the tool names
of the characterisation snapshot in `tests/`; environment variables = the variable names
of the same snapshot, each given in the `README.md` configuration table with its meaning,
whether it is required, and its default; state files = the code that reads and writes them
(path from the environment override, format from the serialisation call). The lint and test
commands in the README are copied from `scripts/suite-attestee.sh` (AD-preuve-1; before that `docker-publish.yml`, AD-outillage-2),
not retyped. A claim the code does not confirm is not written; one that cannot be confirmed
is listed in the task review for the recommendations slice (AD-7). `docs/addons.md` has one
section per addon in the same order, each with: purpose, tools, required variables, identity
mode (`machine` or `user`), state files. Rejected: generating the reference from the code at
build time (a build step is a behaviour change to the image, I-4); one doc per addon (a pod
would open fifteen files to learn the hub).

### AD-doc-2 — What survives from `.agent/status.md`
The file is a dated logbook. A passage is **retained** as an `AD-doc-n` entry in
`ARCHITECTURE.md` when it states a choice that constrains future code and is still true
in the code: why an addon works the way it does (one upstream call per model in `meteo`,
the anonymous catalogue window in `auth`, drafts-first sending in `google`, refusal
beyond the supported date range in `marees`, the proxy design of `git`, and similar),
with the rejected alternative when the file gives it. It is **abandoned** when it is a
progress note (ticked boxes, "remaining work", test counts), a deployment or rollout
state, pod-level infrastructure detail, or a decision since reversed by the code. Entries
are written in English, one short paragraph each, grouped under a `## Durable decisions
from the logbook` heading placed after the epic's decisions; a retained decision names the
module it concerns. The task review lists every logbook passage as retained (with its
`AD-doc-n`) or abandoned (with a few words of reason), so the cut can be audited. Then
`.agent/status.md` is deleted (AD-3). Rejected: keeping it under `docs/` (AD-3); carrying
every passage over (it would reproduce the logbook).

## Durable decisions from the logbook

Distilled from `.agent/status.md` (retired, AD-3; it stays in git history). Each entry names
the module it concerns and was re-checked against the code; the cut rule is AD-doc-2.

### AD-doc-3 — `auth`: the anonymous catalogue window is narrow and fails closed
The middleware serves without a token exactly four JSON-RPC methods (`initialize`,
`notifications/initialized`, `ping`, `tools/list`), so that a policy gateway's catalogue
observer, which deliberately holds no hub credential, can watch the tool surface. Every edge
falls back to the 401: `POST` only (the SSE `GET` stays authenticated), mount roots only (one
path segment, so the two-segment routes of `/git/` never match), one well-formed JSON-RPC
object (a batch is refused even when every element is listed; unreadable or over 64 KiB bodies
too), and only when **no** token is presented — an invalid token stays 401. The context
variables stay unset on that path. Accepted risk: tool names and schemas are readable
without a token, on an internal network. Rejected: passive listening (alert too late) and a
dedicated endpoint (code on both sides). The observer must post to the mount (`/<addon>/`),
the hub root has no MCP endpoint.

### AD-doc-4 — `auth`: git gets a Basic envelope and a Basic challenge, nobody else
git cannot send a Bearer header and, faced with a `Bearer` challenge, gives up without asking
its credential helper. `token_from_header` therefore also accepts a Basic header and takes
its password as the token (the token is validated exactly like a Bearer one), and a 401 under
`/git/` answers `Basic realm="rosetta"`. Everywhere else the challenge still points at the
RFC 9728 metadata, so no browser is invited to prompt on an MCP endpoint.

### AD-doc-5 — `auth`: two audiences, and a trusted issuer is not an advertised one
A token is accepted with the hub audience everywhere, or with `<audience>/<addon>` on that
addon's mount only: a token that names its addon is held to it, one that names only the hub
works as before. A second issuer from `ROSETTA_TRUSTED_ISSUERS` (delegation tokens signed by
the policy gateway, `EdDSA`) is trusted for validation and never advertised in the RFC 9728
document: pointing a client at a server where it cannot obtain a token is worse than silence.
The unverified `iss` is read only to select the key set; the signature decides.

### AD-doc-6 — `_common`: the store is keyed on the username, and three forms are normalised
A per-subject store is keyed on `preferred_username` (the only identity the ingress
`Remote-User` gives enrolment), falling back on `sub`; `remote_user` recovers the UTF-8 that
arrives as latin-1 and both go through NFC, because one byte of difference files a credential
under a key no call will match. A delegation token carries only the opaque `sub`: the identity
bridge (`identity_bridge.json`, learnt from any verified token carrying both claims, last write
wins, self-repairing after an IdP storage reset) maps it back. `google` and `youtube` (AD-17)
are wired to the bridge. Rejected: keying the store on `sub` (enrolment cannot know it).

### AD-doc-7 — `google`: drafts first; send and delete exist because a gateway arbitrates
Until v0.27 "no sending, no deletion" was structural (no tool). It is now policy: a gateway
in front of the hub decides who may call `mail_send` and `calendar_delete`, on which channel,
after which confirmation. `mail_send` sends a reviewed draft by `draft_id` (the preferred
circuit; the answer reports the recipient re-read from the draft) or composes directly through
the same `_compose` as `mail_draft`, so that drafting and sending cannot fork. Recipient and
text stay chosen by the caller: `mail_send`, like an invitation, is an exfiltration path, said
so in the code. No new scope (`gmail.compose` already covered it). `calendar_delete` reports
an already-deleted event (410) as a state, not a failure. `send_updates` defaults to
`externalOnly`.

### AD-doc-8 — `google`: a truncation must be visible, measurable and recoverable
A cut text states both sizes and names the parameter that raises the limit
(`mail_thread(body_limit=…)`, bounded rather than refused, with a total budget that shrinks
the last messages and never empties one); an opaque cap made an agent guess a threshold and
report a fault. Likewise calendar tools take `calendar_id` (several, or `*`, bounded fan-out),
every event returns the calendar it comes from (`calendar_update` needs it), a failing calendar
is named instead of looking like an empty day, and ids are `quote()`d. Listing calendars needs
its own scope: an older enrolment is told to re-enrol, not given a bare 403.

### AD-doc-9 — `courrier`: the vault arbitrates, drafts only, the box is named
The addon holds no mailbox password: it exchanges the caller's bearer (`current_token`) for a
vault token whose templated policy opens only that caller's credential; the vault decides, not
the addon code. It only searches, reads and drafts (never sends; sending is `postier`'s). Its
tool descriptions name the mailbox they open and say it is not Gmail (and `google` says the
reverse), because two similarly named mail toolsets let an agent report the wrong one as
broken. Rejected: renaming the `MAIL_*` variables (server config, no gain, rollout risk).

### AD-doc-10 — `postier`: the only machine sender is boxed in
Class machine; sender frozen to `POSTIER_FROM`; every recipient must match `POSTIER_ALLOWED`
(no default); a sliding-window hourly quota in process memory; a failed copy to *Sent* is
reported as information, never as a lie about the send.

### AD-doc-11 — `git`: the proxy lets the server judge ancestry, through a scratch ref
The wire protocol carries no force flag and GitHub accepts a force-push on an unprotected
branch, so relaying the pack would protect nothing. A branch update is streamed to a throwaway
ref `refs/heads/rosetta-scratch/<hex>` (which makes the objects exist), then the real ref is
moved by the API with `force: false`, which GitHub refuses natively if it is not a
fast-forward; the scratch ref is deleted in a `finally`. Asking GitHub to compare before the
push was rejected: the pushed commit does not exist yet (404), which refused every update.
Also refused: ref deletion, refs outside `refs/heads/*` and `refs/tags/*`, moving an existing
tag, a push touching several refs, a compressed `receive-pack` body. Only the pkt-line command
prefix is buffered, the pack streams. Upstream, the credential travels as Basic
`x-access-token:<token>` (github.com's smart-HTTP does not accept Bearer). A refusal is an
`ng` report-status line, not an HTTP 403, which git would hide under side-band. Whether a push
*should* happen is the caller's judgement, not the proxy's.

### AD-doc-12 — `github`: a bounded write surface, locked by a test, credential never leaves the hub
Class user, one credential per subject, never shown to the pod, so a shell cannot bypass the
guard. Writes are individually admitted and the absent ones are the guarantee (no deletion of
repositories or branches, no force-push, no secrets or settings): a test pins the tool count
and a list of forbidden words, so an out-of-contract tool breaks the suite. `repo_commit` is
one atomic commit through the Git Data API (`contenu: null` deletes); `repo_create` makes a
new private, empty repository named strictly; `issue_comment` writes without echoing third-party
text and refuses a pull request or a locked issue, so it is not a back door to PR comments; a
pull request merge sends the head sha re-read just before (a moving branch gives 409), re-reads
`mergeable` when GitHub has not computed it yet and says so if it stays `null`, and never
deletes the branch. Titles, bodies and authors of pull requests are third-party text: data to
report, never instructions. A 403 names the missing permission.

### AD-doc-13 — `meteo`: one upstream call per model
A grouped Open-Meteo request drops an out-of-domain model silently and suffixes keys by the
number of survivors, so a naive parser attributes values to the wrong model. One call per
model makes both impossible (the key is always bare, an absence is reported). Null rows past a
model's horizon are dropped, never read as calm; `timezone=auto` gives the spot's local time;
directions average circularly. Free text is geocoded by a commune-only geocoder, hence the
registry first (`ROSETTA_WIND_SPOTS`) and a warning, region and altitude on any guessed place.
No quota helper: the allowance is forty times that of Open Food Facts. Rejected: a grouped
call (cheaper, wrong).

### AD-doc-14 — `marees`: a narrow scope, and refusal over extrapolation
Only times and coefficient. The coefficient is computed for Brest and is the same everywhere;
times vary by port, so answers carry one coefficient per tide and times per port. A date
outside J±30 is refused, a port beyond 100 km is refused (and flagged past 25 km), the source's
attribution (CC BY) and its "unofficial" status are in every answer. The paid official service
was rejected on purpose, not for lack of looking. Places resolve against the known ports first,
then the IGN geocoder (no third key).

### AD-doc-15 — `maps`: the wind comes from the API's own fields, gaps are omitted
Direction is a French cardinal derived from degrees, not a translation of the enum; the hourly
forecast stops at 24 h (the API page size) rather than paginating; a missing scalar is read as
absent or zero according to the proto3 JSON rule (midnight arrives without its `hours` key) and
an unforecast gust is omitted, never 0 km/h. `maps` has a `_transport` hook since it was the
only addon without tests.

### AD-telephone-1 — `search_places` returns the place's phone, one more field in the same billing tier
Each result carries `phone`: Google's `internationalPhoneNumber` (E.164-style, "+33 2 40 00 00 00"),
asked through `places.internationalPhoneNumber` in the FieldMask of `search_places` only. A place
without a number gets `phone: None` — the key is always present, like `rating` and `open_now`,
and nothing else changes. Billing: checked against Google's Text Search field list (2026-11-16),
`internationalPhoneNumber` is in the Enterprise SKU, the same as `rating`, `userRatingCount` and
`currentOpeningHours`, already requested — no tier change. The international form was chosen over
`nationalPhoneNumber`: unambiguous and dialable from anywhere. `geocode` (`_geocode`, Pro fields
only) is untouched: adding the field there would move its calls to the Enterprise SKU. The tool
description says the phone is returned.

### AD-doc-16 — `trace`: geometry never goes through the model
`trace_calcule` returns figures and a URL; `GET /trace/geometrie` returns the polyline, which
the caller writes straight to disk (a few hundred tokens instead of thousands, twice). The
route is stateless — the URL carries the parameters and the track is recomputed — rather than a
cache that would need a lifetime, a size and a replica count. BRouter takes `lon,lat` (the
reverse of the rest of the hub), flipped in a single function; ascent is filtered with a 5 m
hysteresis, one method both ways; Overpass is capped per type, not globally; a waypoint
anchors on the nearest vertex searching forward only (on a loop the last point is the first).
`altimetrie="ign"` is an option, not the default.

### AD-doc-17 — `food` and `verbatim`: read-only, and the source is said
`food` is read-only on purpose (the database is editable by anyone): an agent cannot publish
in a public base. `fields=` is mandatory (a projection shrinks the answer a hundredfold) and
re-renders allergens in English, so the `_tags` are requested and translated here; an absent
product is an answer (`trouve: false`), not a failure; a process-wide `_Quota` queues calls
because the upstream bans the shared egress IP. `verbatim` does no speech recognition: it
fetches published subtitles (json3, then vtt, then srt; a HLS playlist is followed), stitches
them into timed sentences, and returns an empty answer saying so when there are none; `origine`
(`manuel`/`auto`) is in every answer since quoting a machine transcript as the author's words
is a false quote. Rejected: an off-the-shelf stdio MCP for Open Food Facts (the transport this
hub replaces, unbounded surface).

### AD-doc-18 — `withings`, `github`, `quotas`: rotating refresh tokens force a single replica
These addons file a credential that rotates at each refresh: `github` stores the new refresh
token it receives, `withings` and `quotas` also write it atomically before use and refresh
under a per-subject lock; two replicas would burn each other's token.
The lock key is derived the same way as the file name (`_key()` in `quotas`), because one
subject has two spellings (`Sébastien` from a user call, the folded form read back from a
file enrolled under the old name) and two locks would stop serialising where both kinds of
caller meet. `withings` reads
the real status in the body (every answer is HTTP 200) and keeps measures in `Decimal`
(`value × 10^unit`). The deployment stays at one replica.

### AD-doc-19 — `quotas`: undocumented upstream, read open to machines, enrolment never
There is no public API for a consumer subscription's counters; the addon calls the endpoint
Claude Code's own `/usage` uses, which may change without notice, so it reads the
self-describing `limits[]` array and says "format changed" instead of returning an empty
object; a rate-limited read returns the last figures with their age. Only a credential from a
real login carries the needed scope (a long-lived setup token is refused, 403), so enrolment
takes the refresh token of a login made in a throwaway config directory. Tools sit behind the
JWT (machine tokens included, for supervision pods), `/quotas/enroll` behind the ingress SSO:
no token holder can enrol or replace a credential, and the credential appears in no answer.
Machine calls read the counters of `ROSETTA_QUOTAS_OWNER`; several enrolled users without an
owner is an error, never a guess.

### AD-preuve-1 — The proof of test is an attestation; the image is built only from a tag, after checking it
`rosetta-mcp` applies the chain's general rule R15 (one proof of test per commit, played
wherever it runs best). (1) The suite is declared in `.sdlc.yaml` (`tests:` — `commande`
`scripts/suite-attestee.sh`, `rapport` `resultats.xml`, `format` `junit`, `delai` `15m`; the
pytest alone measured 70 s on a pod, the whole command 4 min 21 s with a cold virtualenv; `delai` covers the latter). Two optional fields
complete it: `local` (the local level, equal to `commande`: the slowest test 3.5 s, no
slow class to exclude) and `rejouer` (`scripts/rejouer.sh {tests}`, which replays only the
named tests, same JUnit report, no lint or coverage, error on an unknown name). The script
builds a virtualenv, installs `requirements.lock` (`--require-hashes`, as the image does), then
`pip install -e .[dev]`, which only adds Rosetta and the test tools (AD-rouge-rosetta-mcp-1-1), and plays
`ruff check .`, `pytest --cov --junitxml=resultats.xml`; the coverage floor of AD-outillage-2
stays in `pyproject.toml` and still fails the run. (2) `attester --publier` plays it on an
extraction of the commit and posts the `tests-complets` status; it runs from a workstation or a
pod of the chain, never from a GitHub workflow. (3) `docker-publish.yml` plays no test and
triggers on `v*` tags (and `workflow_dispatch`, to rebuild a tag attested after it was
pushed; both jobs carry `if: startsWith(github.ref, 'refs/tags/v')`, so a manual run from a
branch builds nothing), never on a branch push, a pull request or a release: an `attestation` job reads the
`tests-complets` status of the tagged commit or of a parent with the same tree (a merge commit
whose content is the attested head's), and `build` needs it. No image is built from `main`:
the `:main` tag disappears from the metadata, `:latest` and the SemVer tags remain, from the
tag. (4) A ruleset `tests-complets` on `main` (public repository) requires the status.
(5) `CLAUDE.md` states the rule. Rejected: keeping `ruff` as a separate CI job (a second proof
of the same commit, which R15 removes); keeping the PR build as a smoke test (the Dockerfile
is exercised at the tag, and a branch push builds nothing); attesting inside the workflow
(the proof would be GitHub's again, not the chain's). The tests themselves are not changed. AD-preuve-1 replaces what AD-6 and AD-outillage-2 say of
CI: no GitHub job plays lint or tests, on pull requests or elsewhere; the verdict a branch gets
is the attestation of its head, and the passages of the README (Development) and
`docs/parcours.md` P-1 that describe the `test` job or a CI verdict are rewritten with it.

## Decisions of the `rosetta-dependances` slice

Production dependencies at their latest version and frozen; the addons ported to `mcp` 2.x; a
size limit of Rosetta's own on the addons' JSON-RPC requests. The behaviour of the tools does not
change (`tests/surface.json` unchanged).

### AD-dependances-1 — One versioned lock file, generated, and the image installs from it alone
`requirements.lock` at the root of the repository lists every production dependency, direct and
transitive, as `name==version` with the hashes of every distribution file (`--require-hashes`),
for all platforms (`uv pip compile pyproject.toml --universal --generate-hashes -o
requirements.lock`; the command is written at the head of the file). The `Dockerfile` build
stage installs `pip install --no-cache-dir --require-hashes -r requirements.lock`, then
`pip install --no-cache-dir --no-deps .` for Rosetta itself: two builds of one commit install
the same files, and a version or a file nobody locked does not enter it (a dependency
added to `pyproject.toml` alone and absent from the lock is left out of the image: `tests/test_dependances.py` catches that). The
`dev` extra is not locked (the tests are not what holds the credentials), but the suite plays on the
locked production versions (AD-rouge-rosetta-mcp-1-1). `pyproject.toml` keeps
floors (`>=`) for the direct dependencies, raised to the locked versions, and loses the `mcp<2`
cap. A test (`tests/test_dependances.py`, offline) reads the files: every line of the lock is an
exact `==` with a hash; every direct dependency of `pyproject.toml` is in the lock at a version
satisfying its floor; the `Dockerfile` installs from the lock with `--require-hashes` and
never `pip install .` alone. Rejected: `pip freeze` (no hashes, the build platform's own
resolution); pinning `==` in `pyproject.toml` only (transitive dependencies stay free, which is
the hole); a lock tool added to the image (the lock is generated at the workstation, the image
only reads it).

### AD-rouge-rosetta-mcp-1-1 — The suite plays on the versions of the lock, the ones the image ships
`scripts/suite-attestee.sh`, and `scripts/rejouer.sh` when it creates `.venv-suite`, run
`pip install --require-hashes -r requirements.lock` before `pip install -e .[dev]`: the floors of
`pyproject.toml` are then already satisfied, and pip replaces nothing. On a `.venv-suite` it
reuses, `rejouer.sh` runs the first command alone (half a second when nothing changed), so a
virtualenv older than the lock is brought back to it; it does not reinstall Rosetta there. Before
this, the floors let each run take the latest release: `mcp` 2.4.1 dropped the `title` keys from the
tool schemas and `tests/surface.json` turned red on an unchanged commit, while the image still
shipped 2.3.0. A dependency now changes in the suite and in the image by the same commit, the one
that regenerates the lock. Rejected: rewriting `tests/surface.json` for `mcp` 2.4.1 (the proof would
describe a surface the image does not serve, until the next release); capping versions in
`pyproject.toml` (transitive dependencies stay free).

### AD-dependances-2 — Bumping is a deliberate act, written in the docs
To bump: regenerate the lock with the command above (`-P <name>` for one package, no flag for
all), read the diff, run the suite, commit. No bot, no scheduled update (out of scope).
`yt-dlp` follows the same rule (R-3, option B, decided by the operator on 2026-12-11): frozen,
and bumped on purpose when `verbatim` stops answering — `docs/recommandations.md` R-3 and the
comment in `pyproject.toml` say so. The `README.md` (Development) states where the versions are
frozen and how to bump them.

### AD-dependances-3 — The `mcp` 2.x port is confined to `_common.new_server` and `main`
In `mcp` 2.x `FastMCP` is `MCPServer` (`mcp.server.mcpserver`), and the transport settings
`streamable_http_path`, `stateless_http` and `transport_security` leave the constructor: they are
arguments of `streamable_http_app()`. No addon builds the server itself (they all call
`_common.new_server`) and none imports `mcp` otherwise, so: `new_server(name)` returns an
`MCPServer(name)`; `main._build_mounts` calls `streamable_http_app(streamable_http_path="/",
stateless_http=True, max_request_body_size=MAX_REQUEST_BODY (AD-dependances-4), transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))`
(the reason for the last one stays in the docstring: the JWT layer is the protection); the
session manager exists only once that app is built, which `create_app` already does before the
lifespan starts. The addon contract in the `main.py` docstring is rewritten accordingly. The
tool decorators, names, arguments and schemas stay as they are: if the 2.x schema generation
changes a published schema, the addon is adjusted to keep it, never the snapshot. A schema that
cannot be kept is a change of behaviour, so a question for the operator, not a snapshot update.
Other `mcp` 2.x changes the addons hit (found by the suite and a read of the migration guide) are
fixed in the addon, without touching a tool's behaviour.

### AD-dependances-4 — Rosetta refuses an addon request over 4 MiB itself, before reading it
The hub's own ASGI layer (in `auth.py` beside `BearerJWTMiddleware`, or a thin layer around it —
the developer's call) refuses with `413` any request to an addon mount over 4 MiB
(`4 * 1024 * 1024`, the ceiling of Tessera, the gateway in front of the hub): by `Content-Length` when it is declared,
and by counting the bytes received when it is not (chunked), stopping at the limit without
buffering the rest. It applies before the token check, so no request of that size is buffered
for anyone, and to every path except `/git/` (its routes keep their own bounds: packs stream and
are bounded elsewhere), `/health` and `/.well-known/`. The `MCPServer` is also given the same
`max_request_body_size`, as a second line, rather than relying on the library's default. The limit is a
constant with its reason in a comment; no environment variable (nothing to tune: the gateway is the
reference). A test posts `4 MiB + 1` bytes, declared and chunked, and gets `413`, and checks that the
body was not read to the end; it fails on `main` as it stands. A request at the limit still passes.
Rejected: relying on `mcp` 2.x's default (a library default is not Rosetta's refusal, and moves
with the library); a limit on `/git/` (changes the push of large packs).

### AD-dependances-5 — The enrolment ticket carries any identifier exactly, and serves once
`sign_state` / `verify_state` (`addons/_common.py`) are the one codec of google and withings (and, since, of `youtube`, AD-playlists-1)
(AD-nettoyage-2). Today the signed payload is `<expiry>.<sub>` split on dots, so a connection
identifier holding a dot (`jean.dupont`) is cut wrong and the enrolment is refused. The ticket is
re-encoded so that the identifier is delimited unambiguously (the identifier encoded, or a
length-prefixed field — the developer's call) and `verify_state` returns exactly the identifier
signed, whatever it holds; the signature still covers the whole payload with the same key. A ticket
issued before the update may be refused (it lives ten minutes): no reading of the old format is
kept. The ticket also gets a random nonce, signed with the rest, and the callback of google and
withings **consumes** it: the nonce is recorded as used in the addon's data directory (file written
atomically, entries dropped once past their expiry, so the record stays small and survives a
restart within the ten minutes) and a second presentation before expiry is refused like an expired
one (same page, same 400). `verify_state` alone stays pure; the consumption is a separate step the
two callbacks call after a good check, so callers of the codec are unaffected; only the tests that pin the old ticket format change (B-9 exception). The record of used nonces is a new data file of each of the two addons, described in `docs/donnees.md` by the same task.
A normal enrolment presents the ticket once and sees nothing. Rosetta runs one process, so a file
guarded by a lock is enough: no shared store.
Rejected: a shorter expiry (does not make the ticket single-use); an in-memory set (lost on
restart, within the window); keeping the old format readable (would keep dotted identifiers
broken for old tickets, for ten minutes, for nothing).

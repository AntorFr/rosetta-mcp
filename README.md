# rosetta-mcp

**Rosetta** is a modular [MCP](https://modelcontextprotocol.io) hub: one HTTP
service hosting many thin MCP servers (*addons*), each mounted under
its own path, behind a single OIDC bearer-token authentication layer.

Like the stone: one endpoint, and every agent reads it in its own tongue.

```
agent ──Bearer JWT──►  https://rosetta.example.com/<addon>/   (one path per addon, see below)
                       https://rosetta.example.com/health     (unauthenticated, per-addon state)
```

Why a hub: provider API keys stay **server-side** (one deployment, one place to
rotate), agents only ever hold an access token, and adding another MCP is a new
module and nothing else - no new pod, no key sprayed into agent environments.

Where to go next: [`ARCHITECTURE.md`](ARCHITECTURE.md) for the map of the code and its
invariants; `docs/addons.md` for each addon; `docs/donnees.md` for the files the
hub writes; `docs/parcours.md` and `docs/ecrans.md` for the user journeys; `docs/recommandations.md` for the
improvements that would change behaviour, written as options for the operator to decide (none applied).

## Addons

An addon is a module in `src/rosetta/addons/` exposing:

```python
from ._common import new_server

mcp = new_server("name")          # an MCPServer (mcp 2.x); the hub serves it stateless, at "/"
required_env = ["SOME_API_KEY"]   # optional
identity = "user"                 # optional: refuse machine tokens (403)
```

The loader mounts each addon under `/<module-name>` and **isolates failures**.
The MCP endpoint is `/<name>/` (with the trailing slash; `/<name>` answers 307).

| Addon state | Meaning |
|---|---|
| `ok` | mounted, every `required_env` set (an addon may still need a provisioned file, e.g. `google`'s `client_secret.json`: it then answers "not provisioned") |
| `degraded` | mounted, but some `required_env` is missing - tools answer with an explicit error |
| `error` | import/startup failed - addon skipped, **hub and other addons stay up** |
| `disabled` | excluded by `ROSETTA_ADDONS` |

The hub refuses with 413 any addon request body over 4 MiB (the ceiling of Tessera, the gateway the hub sits behind, so nothing it lets through is refused), before the token check; `/git/` keeps its own bounds.
Per-addon state is reported on `GET /health`. Modules starting with `_` are shared
helpers, never mounted. Most addons also run standalone over stdio for local debugging
(`python -m rosetta.addons.maps`); `courrier`, `git`, `github`, `postier`, `quotas`, `verbatim` and `youtube` do not (no `__main__` block).

An addon with `identity = "user"` holds per-user credentials server-side, keyed on the
caller's username; machine tokens are refused on its path. Its enrolment routes sit
behind the ingress SSO instead of the hub JWT. Details: `docs/addons.md` and
`docs/donnees.md`.

| Addon | Role | Details |
|---|---|---|
| `courrier` | The family's own Zimbra mailboxes over IMAP: search, read, drafts, disposable OVH aliases (user) | [section](docs/addons.md#courrier) |
| `food` | Open Food Facts, read-only: product by barcode, text search; no key | [section](docs/addons.md#food) |
| `git` | Smart-HTTP git proxy to GitHub, using the `github` addon's token (user) | [section](docs/addons.md#git) |
| `github` | GitHub reads and bounded writes (commit, tag, repo creation, PR merge) as the caller, via a GitHub App (user) | [section](docs/addons.md#github) |
| `google` | Gmail and Google Calendar as the caller: read, drafts, send, events (user) | [section](docs/addons.md#google) |
| `maps` | Google Maps Platform behind one key: routes, places, weather | [section](docs/addons.md#maps) |
| `marees` | Tide times and coefficient for the French coast (api-maree.fr) | [section](docs/addons.md#marees) |
| `meteo` | Hourly wind in knots for sailing spots (Open-Meteo); no key | [section](docs/addons.md#meteo) |
| `postier` | Machine-class mail sending from the assistant's mailbox: locked sender, allowlisted recipients, hourly cap | [section](docs/addons.md#postier) |
| `quotas` | Usage gauges of a Claude subscription and when they reset | [section](docs/addons.md#quotas) |
| `trace` | Walking and cycling routes on OpenStreetMap (BRouter) with elevation, and Overpass points of interest | [section](docs/addons.md#trace) |
| `transit` | Next departures and disruptions, SNCF and RATP/IDFM (Navitia) | [section](docs/addons.md#transit) |
| `verbatim` | What was said in a video: published subtitles split into timestamped sentences (`yt-dlp`) | [section](docs/addons.md#verbatim) |
| `withings` | The caller's Withings data, read-only: activity, body measures, sleep, workouts, devices (user) | [section](docs/addons.md#withings) |
| `youtube` | The caller's YouTube playlists: list them and their content, create one, add and remove videos, search YouTube, after a grant given in the browser (user) | [section](docs/addons.md#youtube) |

## Authentication

Rosetta is an OAuth 2.1 **resource server**. It stores no credentials and no
users: it validates JWT access tokens ([RFC 9068](https://www.rfc-editor.org/rfc/rfc9068))
issued by an external OIDC provider (tested with
[Authelia](https://www.authelia.com/) >= 4.39, clients configured with
`access_token_signed_response_alg` != `none`), against the provider's JWKS.

- Machine agents use the `client_credentials` grant - no human in the loop.
- User-delegated access (the `identity = "user"` addons) uses `authorization_code`
  + refresh, or the device code flow for headless bodies.
- [RFC 9728](https://www.rfc-editor.org/rfc/rfc9728) protected-resource
  metadata is served at `/.well-known/oauth-protected-resource` (and per
  addon), and every 401 carries the `WWW-Authenticate` pointer, so OAuth-aware
  MCP clients can discover the authorization server on their own.

The token normally travels as `Authorization: Bearer`. A **Basic** header is
accepted as an alternative envelope, taking the *password* as the token - which
exists for exactly one caller: **git cannot be taught to send a Bearer header**,
since a credential helper hands it a username and a password and nothing else
(GitHub's own `x-access-token:<token>` convention). This widens the envelope, not
the trust: the token inside faces the same signature, issuer, audience and expiry
checks.

The **challenge** had to follow, and only under `/git`: git does not understand a
`Bearer` challenge, and faced with one it gives up on "Authentication failed"
**without ever asking its credential helper** — so a pod holding a valid token
could not push, and the helper meant to carry the channel and the shield could
never have run. A 401 under `/git` therefore answers `Basic realm="rosetta"`;
everywhere else the RFC 9728 pointer is unchanged, and no browser is ever invited
to prompt on an MCP endpoint.

Note the trailing slash: the MCP endpoint of an addon is `/<name>/` - `/<name>`
answers with a 307 redirect.

One deliberate exception to "everything needs a token": the MCP
**surface-reading** methods - `initialize`, `notifications/initialized`,
`ping`, `tools/list` - are served **without a token** on the mount roots, so
an external catalog observer (a policy gateway watching the tool surface for
drift) can poll them while deliberately holding no hub credential. The window
is narrow and fail-closed on every edge: POST only (the SSE stream stays
authenticated), single-segment paths only (never `/git/`'s bare-HTTP routes),
one well-formed JSON-RPC object only (a batch is refused even when every
element is listed, as are unreadable or oversized bodies), and only when no
token was presented at all - an *invalid* token is refused even on a listed
method. Everything else, `tools/call` first, keeps the exact 401 + discovery
pointer above. Tool names and schemas thereby become readable without a
token: an accepted trade-off for a hub on an internal network, behind a
gateway meant to be its only caller.


## Configuration

Everything is read from the environment (with `ROSETTA_AUTH=off`, `ROSETTA_ISSUER` and `ROSETTA_EXTERNAL_URL` are not needed to start). "Required" means the hub or the addon does not
work without it. The hub does not refuse to start on a missing one; an addon's
`required_env` mounts that addon `degraded` and nothing else.

| Variable | Scope | Required | Default | Meaning |
|---|---|---|---|---|
| `ROSETTA_AUTH` | hub | no | `oidc` | `off` disables auth (local dev only) |
| `ROSETTA_ISSUER` | hub | yes (unset, no default: tokens cannot be validated without it) | none | OIDC issuer (token `iss`) |
| `ROSETTA_EXTERNAL_URL` | hub, `git`, `github`, `google`, `quotas`, `trace`, `withings`, `youtube` | yes (unset, no default: metadata, callbacks and links are unusable without it) | none | public URL of the hub (RFC 9728 metadata, OAuth callbacks, enrolment links) |
| `ROSETTA_AUDIENCE` | hub | no | `ROSETTA_EXTERNAL_URL` | accepted token `aud`; a token audienced to `<audience>/<addon>` is accepted only on that addon |
| `ROSETTA_JWKS_URI` | hub | no | `<issuer>/jwks.json` | JWKS endpoint override |
| `ROSETTA_TRUSTED_ISSUERS` | hub | no | empty | extra issuers accepted for validation only, comma-separated, each `<issuer>` or `<issuer>=<jwks_uri>`; without a URI the JWKS is read at `<issuer>/.well-known/jwks.json` |
| `ROSETTA_ADDONS` | hub | no | all discovered | comma-separated allowlist of addons to mount |
| `TZ` | `google`, `marees`, `meteo`, `quotas`, `withings`, `youtube` | no | `Europe/Paris` | local zone for bare dates and "today" |
| `GOOGLE_MAPS_API_KEY` | `maps` | yes | none | Google Maps Platform key |
| `SNCF_API_KEY` | `transit` | yes | none | SNCF Navitia key |
| `IDFM_API_KEY` | `transit` | yes | none | IDFM PRIM key |
| `API_MAREE_KEY` | `marees` | yes | none | api-maree.fr key |
| `ROSETTA_WIND_SPOTS` | `meteo` | no | empty | named spots as JSON, `{"La Torche": "47.8367,-4.3492"}`; read per call |
| `ROSETTA_GOOGLE_DATA` | `google` | no | `/data/google` | per-user credential store (volume) |
| `ROSETTA_GMAIL_ACCOUNT` | `google` | no | `0` | account index in the draft web links (`/mail/u/<this>/`) |
| `GITHUB_CLIENT_ID` | `github` | yes | none | GitHub App client id |
| `GITHUB_CLIENT_SECRET` | `github` | yes | none | GitHub App client secret |
| `GITHUB_OWNER` | `github` | no | `AntorFr` | account under which `repo_create` creates repositories |
| `ROSETTA_GITHUB_DATA` | `github` | no | `/data/github` | per-user token store (volume) |
| `ROSETTA_GIT_REPOS` | `git` | no | empty | `owner/name` allowlist, comma-separated; empty = every repository the App reaches |
| `WITHINGS_CLIENT_ID` | `withings` | yes | none | Withings OAuth app client id |
| `WITHINGS_CLIENT_SECRET` | `withings` | yes | none | Withings OAuth app secret |
| `ROSETTA_WITHINGS_DATA` | `withings` | no | `/data/withings` | per-user credential store (volume) |
| `ROSETTA_QUOTAS_DATA` | `quotas` | no | `/data/quotas` | per-user credential store (volume) |
| `ROSETTA_YOUTUBE_DATA` | `youtube` | no | `/data/youtube` | per-user grant store and the addon's `client_secret.json` (volume) |
| `ROSETTA_QUOTAS_OWNER` | `quotas` | only with several enrolled subjects | inferred when exactly one is enrolled | whose gauges a machine token reads |
| `ROSETTA_QUOTAS_CLIENTS` | `quotas` | no | empty = every machine identity the hub authenticated | comma-separated machine subjects allowed to read |
| `ROSETTA_CLAUDE_UA` | `quotas` | no | `claude-code/2.1.274` | User-Agent sent to Anthropic's usage endpoint; an unrecognised one gets rate-limited |
| `OFF_USER_AGENT` | `food` | no | `Alfred/1.0 (contact@antor.fr)` | User-Agent for Open Food Facts |
| `BROUTER_URL` | `trace` | no | `https://brouter.de/brouter` | routing engine; read per call |
| `OVERPASS_URL` | `trace` | no | `https://overpass-api.de/api/interpreter` | OSM point lookups |
| `OVERPASS_USER_AGENT` | `trace` | no | `rosetta-mcp/trace (contact@antor.fr)` | User-Agent sent to Overpass |
| `IGN_ALTI_URL` | `trace` | no | IGN Géoplateforme elevation endpoint | used only for `altimetrie="ign"` |
| `MAIL_IMAP_HOST` | `courrier` | yes | none | IMAP host of the mailboxes (port 993, TLS) |
| `MAIL_DOMAIN` | `courrier` | yes | none | family mail domain |
| `MAIL_DRAFTS_FOLDER` | `courrier` | no | `Drafts` | IMAP folder receiving drafts |
| `MAIL_VAULT_ADDR` | `courrier` | yes in practice (mailbox passwords come only from the vault) | empty | Vault (OpenBao) address from which mailbox passwords are read |
| `MAIL_VAULT_MOUNT` | `courrier` | no | `jwt-authelia` | Vault JWT auth mount |
| `MAIL_VAULT_ROLE` | `courrier` | no | `rosetta-mail` | Vault role |
| `OVH_APPLICATION_KEY` | `courrier` | no | none | OVH API key, needed for the alias tools |
| `OVH_APPLICATION_SECRET` | `courrier` | no | none | OVH API secret, same |
| `OVH_CONSUMER_KEY` | `courrier` | no | none | OVH consumer key, same |
| `POSTIER_FROM` | `postier` | yes | none | sender address and login, fixed |
| `POSTIER_PASSWORD` | `postier` | yes | none | mailbox password |
| `POSTIER_ALLOWED` | `postier` | no, but without it every recipient is refused | empty | comma-separated recipient patterns (`fnmatch`) |
| `POSTIER_MAX_PER_HOUR` | `postier` | no | `10` | sliding-window hourly cap |
| `POSTIER_SMTP_HOST` | `postier` | no | `smtp.mail.ovh.net` | SMTP host |
| `POSTIER_IMAP_HOST` | `postier` | no | `imap.mail.ovh.net` | IMAP host for the copy in the sent folder |
| `POSTIER_SENT_FOLDER` | `postier` | no | `Sent` | sent folder |

## Development

No GitHub job plays the suite. A commit is proved by its `tests-complets` attestation, posted by
`attester --publier` (a command of the chain, run from a workstation or a pod; AD-preuve-1). The
suite is declared in `.sdlc.yaml` and played alone by `scripts/suite-attestee.sh`
(fresh `.venv-suite`, same steps, any Python ≥ 3.12). The suite has no slow class, so the
local level (the `local:` key of `.sdlc.yaml`) is that same script. To replay named tests only, without lint or
coverage: `scripts/rejouer.sh tests.test_hub.test_addons_allowlist` (JUnit names, bare or
prefixed by the classname; exits 2 on an unknown name; reuses `.venv-suite`, brought back to
`requirements.lock`, creates it if missing; writes `resultats.xml` with those tests only). By hand, the equivalent:

```bash
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.lock   # first: the versions the image ships
.venv/bin/pip install -e .[dev]
.venv/bin/ruff check .                                # lint
.venv/bin/pytest --cov --cov-report=term-missing      # tests + coverage
ROSETTA_AUTH=off .venv/bin/uvicorn rosetta.main:app --port 8200   # local start (not part of the suite)
```

Once started with auth off, an addon answers MCP over POST on its slash-terminated path, e.g.
`curl -s -X POST localhost:8200/food/ -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'`.

`scripts/suite-attestee.sh` is enough to judge a change locally: it recreates `.venv-suite` from scratch and takes a few minutes. `.agent/status.md` holds the current state and live pitfalls.

Production dependencies (direct and transitive) are frozen in `requirements.lock`: `==` and hashes,
all platforms; the image installs from it alone (`pip install --require-hashes -r requirements.lock`,
then `--no-deps .`), and the suite plays on the same versions. `pyproject.toml` keeps floors. `yt-dlp` is frozen like the rest (R-3) and bumped on
purpose when `verbatim` stops answering. To bump, with [uv](https://docs.astral.sh/uv/) installed
outside the repository (`python3 -m venv /tmp/outils && /tmp/outils/bin/pip install uv`, then call `/tmp/outils/bin/uv`):

```bash
uv pip compile pyproject.toml --universal --generate-hashes -o requirements.lock   # all; add -P yt-dlp to bump one
```

Read the diff, raise the floors in `pyproject.toml` to the locked versions, run the suite, commit.
The command rewrites the header: put back the third line of the header, `# Generated with uv <version> (installed outside the repository: …)`, with the version you used.

To run it as the container (auth off, no secrets, local only):

```bash
docker build -t rosetta-mcp .
docker run --rm -p 8200:8200 -e ROSETTA_AUTH=off rosetta-mcp   # then: curl localhost:8200/health
```

Python ≥ 3.12 is required (`pyproject.toml`). Coverage fails below `fail_under` in
`pyproject.toml`; lint ignores are listed there with their reason. `ROSETTA_AUTH=off` disables
token validation, for local development only. With no secrets set, `/health`
answers `degraded` and names the addons whose variables are missing: the expected state of a
bare local start. `tests/test_surface.py` pins the tools, routes, health and environment
variables read by the code against `tests/surface.json`; after an intended change, rewrite the snapshot with
`.venv/bin/python tests/test_surface.py --write` and review the diff.

To try the `youtube` addon without Google or any secret, start its stub hub (the real hub with token checks, a fake Google
behind the addon; `tests/`, so not in the image), then open `http://127.0.0.1:8300/bouchon`, which lists the states of the
result page, the two invented holders, their tokens and the switches of the fake:

```bash
.venv/bin/python tests/hub_youtube_bouchon.py 8300
```

## YouTube: the playlists

The `youtube` addon reads and tidies the caller's own playlists and searches YouTube (`playlist_list`, `playlist_items`,
`playlist_create`, `playlist_add`, `playlist_remove`, `video_search`; see `docs/addons.md`). It needs one file that nothing else
provides: the OAuth client file of Google.

### The client file, once

1. Create the OAuth client in the Google console, as in the steps below ("In the Google console, once"): type **"Web
   application"**, in the project of the `google` addon, with `<ROSETTA_EXTERNAL_URL>/youtube/callback` among its redirect URIs
   and **YouTube Data API v3** enabled.
2. Put the downloaded file on the volume as `$ROSETTA_YOUTUBE_DATA/client_secret.json` (default `/data/youtube/client_secret.json`),
   readable by uid 1000. It holds the client secret: never in the repository, the image or the environment. The file of the
   `google` addon is not read.

Without it the addon is mounted and every tool answers "non provisionné"; the rest of the hub is unaffected.

Each holder then gives their grant once at `<ROSETTA_EXTERNAL_URL>/youtube/enroll`, in a browser behind the SSO: the address
is the one the tool returns. `/youtube/enroll` and `/youtube/callback` are not protected by the hub's token: the ingress must
put them behind its SSO (`Remote-User`).

## YouTube: the history trial

Before anything is built on the YouTube history, one command asks Google, with your own account, whether it opens the export
of that history (`scripts/essai_youtube.py`, run on your workstation; it is not in the image). The `youtube` addon does not
read the history yet. The command reads the export in memory,
keeps neither token nor archive, never revokes anything, and prints no video title, channel name or video address.

### In the Google console, once

1. Open the Google Cloud project that already serves the `google` addon.
2. Enable the two APIs (the command's messages call this step « activer les deux API »): **YouTube Data API v3** and **Data Portability API**.
3. On the OAuth consent screen, set the publication status to **"In production"** (in *Testing*, a grant ends after 7 days).
4. Create an OAuth client (« client OAuth » in the command's messages) of type **"Web application"** with these three authorised
   redirect URIs (the first two serve the addon, the history one once it is built; the last one the trial):
   - `<ROSETTA_EXTERNAL_URL>/youtube/callback`
   - `<ROSETTA_EXTERNAL_URL>/youtube/history/callback`
   - `http://localhost:8714/`
5. Download its client file and keep it **outside the repository**: it holds the client secret.

The application is not verified by Google: the consent screen may warn about it. Go on through **"Advanced"**.

### Run the trial

From a clone of this repository, with Python ≥ 3.12:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements.lock && pip install --no-deps -e .
python scripts/essai_youtube.py --client ~/path/to/client_secret.json
```

The command opens Google's consent screen (it also prints the address): tick the YouTube history and accept for 30 days; the
browser then says to go back to the terminal. Port 8714 of the workstation must be free. Without an answer for 15 minutes the
command stops; if Google showed a refusal on its own page, those words are the verdict.

It then asks for the export and waits, possibly for hours, saying where it stands. It prints the export's number as soon as it
has it. **If it is cut**, run the command it printed, from the root of the clone with the virtualenv active (`. .venv/bin/activate`),
and accept again: it follows the same export without asking for another one.

```bash
python scripts/essai_youtube.py --client ~/path/to/client_secret.json --export <number>
```

Google allows one export per 24 hours, and keeps an export's data for 14 days (its documentation, not tried): resume within
that time.

### The three endings

Copy the last block as it is into the discussion of the `rosetta-youtube` epic, in the store of the development chain (not in this repository): the
history half waits for it.

| Ending | Exit code | Meaning |
|---|---|---|
| `ACCÈS OUVERT` | 0 | Google delivered the export: delay, format, field names, closed values with their counts, estimated number of views and oldest date. If the archive could not be received or read, the reason is said; the access is still open |
| `ACCÈS REFUSÉ` | 1 | Google refuses this application or this scope; its words are printed |
| `SANS VERDICT` | 2 | Nothing is concluded (consent declined or incomplete, no answer, client file, API not enabled, export already requested, failure…): the command says what to do |

## Deployment

Published as `ghcr.io/antorfr/rosetta-mcp` (SemVer tags and `sha-`, `latest` for the highest stable version; the `docker-publish` workflow
runs only on a `v*` tag, after checking the `tests-complets` attestation of the tagged commit; no `:main` image). Plain
container, port 8200, runs as user `rosetta` (uid 1000), configured by environment.

The addons that store credentials (`google`, `github`, `withings`, `quotas`, `youtube`) write per-user files under
`/data` (`/data/google`, `/data/github`, `/data/withings`, `/data/quotas`, `/data/youtube` by default, each
overridable, see Configuration). The image creates no `/data` and declares no `VOLUME`:
mount a persistent volume at `/data`, writable by uid 1000, or credentials are lost with the
container. Formats: `docs/donnees.md`.

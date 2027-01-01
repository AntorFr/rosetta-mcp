# Rosetta — data

Rosetta has no shared database. Its state is a set of **per-subject files** written by the
user-data addons, under a volume; the watch history of `youtube`, not built yet, is to be one small SQLite file per
subject (last section, which also holds the playlists grant of `youtube`). Everything below, that section excepted, is
read from the code (`src/rosetta/addons/_common.py` and the addons that write them); a field the
code does not write is not listed.

| Store | Env override | Default path | Written by | Content |
|---|---|---|---|---|
| Google credentials | `ROSETTA_GOOGLE_DATA` | `/data/google` | `google` | OAuth grant per username, identity bridge |
| Withings credentials | `ROSETTA_WITHINGS_DATA` | `/data/withings` | `withings` | OAuth grant per username |
| Quotas credentials | `ROSETTA_QUOTAS_DATA` | `/data/quotas` | `quotas` | Claude credential per username |
| GitHub data | `ROSETTA_GITHUB_DATA` | `/data/github` | `github` | per-subject enrolment |
| YouTube grants | `ROSETTA_YOUTUBE_DATA` | `/data/youtube` | `youtube` | OAuth grant per username, identity bridge (last section) |

Rules: one file per subject, keyed on `preferred_username`; for `google` and `youtube` only, a verified token carrying
both username and IdP `sub` teaches an identity bridge so a `sub`-only token resolves
the same file; machine tokens are refused (403) on `identity = "user"` addons.

## Common to the four stores

`youtube` names and protects its `users/<safe>.json` the same way (`user_file`, `write_user`: mode `0600`, atomic) and uses
the same identity bridge; its record has its own shape (last section).

- **File name**: `<data dir>/users/<safe>.json`, where `<safe>` (`safe()` in `_common.py`)
  is the subject unchanged when it only holds `[A-Za-z0-9_.-]` and at most 64 characters.
  Otherwise every other character becomes `_`, the name is cut to 47 characters and a
  suffix `-<16 hex>` (SHA-256 of the exact subject) is added, 64 characters at most: two
  spellings never share a file. A file enrolled under the old name (folded, cut to 64, no
  suffix) is still read and rewritten there when the new name does not exist yet and the `sub`
  it holds is the same subject, NFC-normalised (`user_file`); another subject that folds to
  the same name gets its own file. An old file with no readable `sub` (unreadable, not an
  object, `sub` missing or not text) is not handed to anyone: its owner enrols again under the
  new name. The real spelling is in the `sub` key of the record.
- **Encoding**: one JSON object, written with `json.dump` (no indentation).
- **Permissions**: file mode `0600`, set at creation (`open_private` in `_common.py`:
  `os.open(..., 0o600)`, so the file is never readable by others, even briefly). `withings`
  and `quotas` write through `write_user` (`_common.py`): a `<file>.tmp` is created in
  `0600`, then `os.replace`d (atomic). `google` (enrolment callback) and `github` write the
  file directly through `open_private`, not atomically.
- **Keys**: all four records have `sub` (the subject, string), `refresh_token` (string) and
  `enrolled_at` (integer, epoch seconds) — in `quotas`, `refresh_token` and `enrolled_at` sit
  inside `providers.claude`. When a refresh rotates the token, `refreshed_at`
  (integer, epoch seconds) is added next to it (`github`, `withings`, `quotas`; not `google`,
  which never rewrites its file on refresh).
- **Missing or unreadable file** (`read_user`): `google`/`withings` see no enrolment
  (`None`), `quotas` sees `{}`; the tool answers with the enrolment URL.

## Google — `ROSETTA_GOOGLE_DATA` (`/data/google`)

| File | Content |
|---|---|
| `users/<safe>.json` | `{"sub": str, "refresh_token": str, "scopes": [str, …], "enrolled_at": int}` — `scopes` is the space-separated `scope` of the token response, split |
| `client_secret.json` | provisioned by the operator, never written by Rosetta: Google's OAuth client file; the `web` or `installed` object (or the top level) must have `client_id` and `client_secret` |
| `identity_bridge.json` | `{"<opaque sub>": "<username>", …}` — written with `indent=1`, atomic; last write wins; tolerant read (missing or mangled = empty bridge) |
| `state.key` | 32 random bytes (binary), mode `0600`, created on first use: the HMAC key of the OAuth `state` |
| `state_nonces.json` | `{"<nonce>": <expiry epoch int>, …}`: the nonces of the enrolment tickets already presented, written atomically (`.tmp` born `0600` + replace) under a lock, entries past their expiry dropped at each write (at most ten minutes of tickets stay); created at the first callback; mangled read = empty |

## Withings — `ROSETTA_WITHINGS_DATA` (`/data/withings`)

| File | Content |
|---|---|
| `users/<safe>.json` | `{"sub": str, "userid": <Withings user id>, "refresh_token": str, "scopes": [str, …], "enrolled_at": int}`, plus `refreshed_at` after a rotation (`userid` may also be updated then) |
| `state.key` | as for Google |
| `state_nonces.json` | as for Google |

The OAuth client (`WITHINGS_CLIENT_ID`, `WITHINGS_CLIENT_SECRET`) is in the environment, not in a file.

## Quotas — `ROSETTA_QUOTAS_DATA` (`/data/quotas`)

| File | Content |
|---|---|
| `users/<safe>.json` | `{"sub": str, "providers": {"claude": {"refresh_token": str, "enrolled_at": int, "refreshed_at": int}}}` — `refreshed_at` only after a rotation |

`providers` is keyed by provider name (only `claude` exists today). The enrolled subjects are
listed from the file names (`<name>.json` minus the extension), so a machine call with one
enrolled subject reads that one (see `ROSETTA_QUOTAS_OWNER` in `docs/addons.md`). Enrolment
stores the token, probes the usage endpoint, and puts the previous content back if the probe fails.

## GitHub — `ROSETTA_GITHUB_DATA` (`/data/github`)

| File | Content |
|---|---|
| `users/<safe>.json` | `{"sub": str, "refresh_token": str, "enrolled_at": int}`, plus `refreshed_at` after a rotation (GitHub rotates the refresh token at every use and the file is rewritten before the access token is returned) |

No `state.key` file: the `state` of the GitHub OAuth flow is signed with a key derived from
`GITHUB_CLIENT_SECRET` (a different format from `google`/`withings`).

## OAuth `state` (not stored)

`google` and `withings`: `base64url(expiry.nonce.base64url(sub).sig)`, SHA-256 hexdigest over `expiry.nonce.base64url(sub)`, valid 600 s, key in `state.key`; the identifier is encoded so any identifier (dots included) comes back unchanged. The ticket serves once: the callback records its `nonce` in `state_nonces.json` (above) after a good check, and a second presentation gets the same 400 page as an expired one. Tickets of the old format (`expiry.sub.sig`) are refused.
`github`: `base64url(sub|timestamp|sig)`, digest truncated to 32 hex characters, valid 600 s.
`youtube`: the `google` format, sent as `<use>.<ticket>` (`youtube-playlists`, `youtube-history`) to `/google/callback`, its key derived from its own `state.key` and the half (AD-connexion-1).
Neither ticket is persisted (only the used nonces of google, withings and youtube are); changing either format invalidates the states in flight.

The four stores (google, withings, quotas, github) are read and written as before `rosetta-dependances`; `state_nonces.json` is the only new file, in google and withings.

## YouTube — `ROSETTA_YOUTUBE_DATA` (`/data/youtube`)

The playlists half is built: `users/<safe>.json` with its `playlists` grant, `identity_bridge.json`,
`state.key` and `state_nonces.json`. The `history` grant is written there too, without its `expires_at` yet, by the trial
(AD-essai-7); `history/<safe>.db`, the views and exports, is not built yet. The client file is `google`'s (AD-9). The trial command stores nothing; the trial played on the hub keeps, under `trial` in `users/<safe>.json`, the following:
while an export runs, `job` (its number), `requested_at` (`null` for an export asked before the trial), `retries`, then `looked_at` and `reading`; once ended, `verdict`, `lines` (the hub's sentences, Google's words, the summary) and `ended_at`, with `job`, `requested_at` and `retries` only if an export had been followed: never a token, a title, nor a video or archive address (those of `youtube.com`, `youtu.be` and `storage.googleapis.com` are masked in Google's words; AD-essai-7).

### Concepts

```mermaid
erDiagram
  HOLDER ||--o{ GRANT : "gives (one per half)"
  HOLDER ||--o{ VIEW : "watched"
  HOLDER ||--o{ EXPORT : "is collected by"
  EXPORT |o--o{ VIEW : "brought first"
```

- **Holder** — the subject, keyed as in the other stores. **Playlists are not an entity here**: they
  live at YouTube, are read at each call and are never stored.
- **Grant** — one per holder and per half (`playlists`, `history`), given and lost independently.
- **Export** — one request to Google and its fate.
- **View** — one video watched at one instant.

Invariants:
1. a holder has at most one grant per half;
2. the same view received twice (overlapping exports) exists once;
3. a holder has at most one export under way;
4. a view always has an instant and a title; its video address may be missing (video withdrawn);
5. a holder's views are in a file that holds nobody else's.

### Files

| File | Content |
|---|---|
| `users/<safe>.json` | `{"sub", "grants": {"playlists": {"refresh_token", "scopes", "enrolled_at"}, "history": {"refresh_token", "scopes", "enrolled_at", "expires_at"}}}` — a half is absent until granted (1); a `history` grant without `expires_at` (given during the trial) counts as absent and is given again once, and the history tranche drops `trial`; `expires_at` is the end of the grant, given by Google, or the instant a revocation was noticed (AD-13, written by the daily collection or a call); written atomically |
| `history/<safe>.db` | the views and exports of that subject (SQLite), born `0600`, `-wal` and `-shm` included |
| `identity_bridge.json`, `state.key`, `state_nonces.json` | as for Google; the tickets of each half are signed with a key derived from `state.key` and the name of the half (AD-playlists-1) |

In `grants.playlists`: `refresh_token` string, `scopes` list of strings as Google granted them, `enrolled_at` epoch seconds; no end date, Google gives none. Giving one half
again rewrites that half only. A grant Google no longer honours stays in the file until it is replaced. Playlists, entries, videos and search results are never written.

### `history/<safe>.db`

| Table | Column | Rule |
|---|---|---|
| `view` | `id` | primary key |
| | `watched_at` | NOT NULL, UTC instant as Google gives it |
| | `video_id` | nullable: absent when Google gives no address (withdrawn video) |
| | `title` | NOT NULL, without the "watched" label; the raw label when Google gives no title |
| | `channel` | nullable: absent when Google gives none |
| | `export_id` | nullable reference to `export`, `ON DELETE SET NULL`: which export brought it first |
| `export` | `id` | primary key |
| | `job_id` | NOT NULL, UNIQUE: Google's job |
| | `requested_at` | NOT NULL |
| | `since` | nullable: absent for an export of the whole past |
| | `until` | nullable until complete: the instant up to which the history is known |
| | `state` | NOT NULL, CHECK in (`running`, `done`, `failed`) |
| | `retries` | NOT NULL, default 0, CHECK between 0 and 3 |

- (2) unique index on `view (watched_at, coalesce(video_id, title))`; receiving a view again is not an error.
- (3) unique partial index on `export (state) WHERE state = 'running'`.
- (1) and (5) are carried by the file layout, not by a constraint: JSON keys and one file per subject.
- Search index: full text over `title` and `channel`, insensitive to case and accents (words of B-16); index on
  `watched_at` (period, newest first).
- Physical: SQLite of the Python standard library, WAL, `synchronous=FULL`, `foreign_keys` on, one writer
  (single replica, AD-doc-18); the volume is a local disk, never NFS.
- Tenancy: one file per subject; no query spans two subjects.
- Schema version noted in the file from the start (`user_version`). No upgrade mechanism now: it is built with
  the first change of schema. A file newer than the code is refused with a clear message.

### Rights

| | playlists grant | history grant | views and exports |
|---|---|---|---|
| the holder, through an agent bearing their identity | use, renew | use, renew | read |
| the daily collection | no use | use; writes its end when revoked (AD-13) | write, for the holder whose file it opens |
| another holder, a machine identity | nothing | nothing | nothing |
| the operator | no tool; holds the volume | no tool; holds the volume | no tool; holds the volume, so could technically open any file, as with the other stores |

### Keeping and losing

Every view is kept, with no time limit (operator's decision, 2026-12-26: finding an old video is the purpose). Consequence he
knows: a view erased at Google after an export stays in Rosetta, and removing it takes the operator's hand; there is no erasing tool.
To erase a holder's history, the operator, with the hub stopped, removes the holder's history grant from `users/<safe>.json` and their
`history` file with its `-wal` and `-shm` (the grant left in place would refill the file at the next export), then starts the hub again.
A history grant given again later brings back what Google still holds. Rejected: a limit.

Losing a `history` file costs little while the grant is valid: with no file, the next export asks for the
whole past Google still holds. Losing `users` costs one new grant per half.

# Rosetta — data

Rosetta has no database. Its state is a set of **per-subject files** written by the
user-data addons, under a volume. Everything below is
read from the code (`src/rosetta/addons/_common.py` and the four addons); a field the
code does not write is not listed.

| Store | Env override | Default path | Written by | Content |
|---|---|---|---|---|
| Google credentials | `ROSETTA_GOOGLE_DATA` | `/data/google` | `google` | OAuth grant per username, identity bridge |
| Withings credentials | `ROSETTA_WITHINGS_DATA` | `/data/withings` | `withings` | OAuth grant per username |
| Quotas credentials | `ROSETTA_QUOTAS_DATA` | `/data/quotas` | `quotas` | Claude credential per username |
| GitHub data | `ROSETTA_GITHUB_DATA` | `/data/github` | `github` | per-subject enrolment |

Rules: one file per subject, keyed on `preferred_username`; a verified token carrying
both username and IdP `sub` teaches an identity bridge so a `sub`-only token resolves
the same file; machine tokens are refused (403) on `identity = "user"` addons.

## Common to the four stores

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
Neither ticket is persisted (only the used nonces of google and withings are); changing either format invalidates the states in flight.

The four stores (google, withings, quotas, github) are read and written as before; `state_nonces.json` is the only new file, in google and withings.

"""Shared helpers for addons. Underscore prefix = never mounted by the loader."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import unicodedata

import httpx
from mcp.server.mcpserver import MCPServer
from starlette.responses import HTMLResponse

from ..auth import current_claims

logger = logging.getLogger("rosetta.common")

TIMEOUT = 15.0


def http_client(transport, timeout=TIMEOUT, **kw) -> httpx.AsyncClient:
    """The one place an addon's `httpx.AsyncClient` is built.

    `transport` is the addon's own test hook (`addon._transport`, None in production),
    passed in rather than read here so tests keep patching the addon. Extra keyword
    arguments (headers, follow_redirects) go straight to httpx.
    """
    return httpx.AsyncClient(timeout=timeout, transport=transport, **kw)


def remote_user(request) -> str | None:
    """The SSO subject behind a browser-facing enrolment route, or None.

    Set by the Authelia forwardAuth in front of those paths (ingress-level).

    ⚠️ HTTP headers are latin-1 on the wire but Authelia emits UTF-8 bytes, so an
    accented name arrives mangled ("SÃ©bastien"). Recovering it is NOT cosmetic:
    this value becomes the KEY of the per-user credential store, while tool calls
    look that store up with `preferred_username` taken from the JWT - which is
    JSON, hence properly decoded. Skip the recovery and enrolment silently files
    the credential under a key no call will ever match.

    Lives here, shared, because it was solved once in `google` then re-typed
    wrong in `github` (2026-07-31). A third addon inherits the fix, not the bug.
    """
    value = request.headers.get("Remote-User")
    if value is None:
        return None
    try:
        value = value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        logger.debug("Remote-User n'est pas du latin-1 recodé, gardé tel quel")
    # NFC: the same name typed on two keyboards must yield the same key.
    return unicodedata.normalize("NFC", value)


def retour_d_un_autre(request, sub: str) -> bool:
    """True si un retour OAuth vient d'un autre navigateur que celui qui l'a commencé.

    Le `state` signé lie le sujet, pas le navigateur qui revient : un `Remote-User`
    présent et différent du sujet du `state` est refusé. Sans en-tête, ou identique,
    le retour passe comme avant.
    """
    courant = remote_user(request)
    return courant is not None and courant != sub


def current_subject() -> str | None:
    """The calling user's store key from the verified token claims, or None.

    Authelia access tokens may carry an opaque `sub`, so the `preferred_username`
    claim wins, NFC-normalized to match what enrolment (`remote_user`) filed the
    credential under. One byte of difference here loses an enrolled account.
    """
    claims = current_claims.get()
    if not claims:
        return None
    value = claims.get("preferred_username") or claims.get("sub")
    return unicodedata.normalize("NFC", str(value)) if value else None


# --------------------------------------------------------------------------
# Identity bridge: opaque IdP subject -> the username the store is keyed on
# --------------------------------------------------------------------------
#
# A user-data store is keyed on the USERNAME, because that is all enrolment
# ever sees (the ingress forwardAuth hands the hub `Remote-User`, never the
# IdP's opaque `sub`). But a delegation token minted for the hour-H path
# carries ONLY the opaque subject - no `preferred_username` claim at all - so
# it needs a way back to the username the credential was filed under.
#
# The one place both identities co-occur UNDER A SIGNATURE is a verified
# free-regime token carrying `preferred_username` AND `sub`: the bridge is
# learned there, lazily, on ordinary authenticated calls. That is also what
# makes it self-repairing: an Authelia storage reset mints NEW opaque
# identifiers, and the next call carries the new `sub` next to the same
# username - the pair relearns itself, no migration, no operator gesture.


def _bridge_path(data_dir: str) -> str:
    return os.path.join(data_dir, "identity_bridge.json")


def _bridge_load(data_dir: str) -> dict:
    # Tolerant on purpose: a missing or mangled file is an EMPTY bridge that
    # the next dual-claim call rebuilds - never an outage.
    try:
        with open(_bridge_path(data_dir)) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def bridge_learn(data_dir: str, sub: str, username: str) -> None:
    """Record that opaque subject `sub` is the user filed under `username`.

    Call it ONLY with the two claims of one same verified token - that
    signature is what attests the equivalence. Last write wins, deliberately:
    after an IdP storage reset the fresh `sub` must displace nothing but its
    own absence, and a stale entry is harmless (it still names the same user).
    The bridge holds usernames, not credentials - it is not a secret.
    """
    if not sub or not username or sub == username:
        return
    bridge = _bridge_load(data_dir)
    if bridge.get(sub) == username:
        return
    bridge[sub] = username
    os.makedirs(data_dir, exist_ok=True)
    path = _bridge_path(data_dir)
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        json.dump(bridge, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)  # atomic: a reader sees old or new, never half


def bridge_resolve(data_dir: str, sub: str) -> str | None:
    """The username `sub` was last seen next to, or None if never seen."""
    return _bridge_load(data_dir).get(sub)


def bridged_subject(data_dir: str, path_of) -> str | None:
    """The calling user's store key, with the identity bridge (google, youtube), or None.

    `path_of(subject)` is the addon's record of that subject. The store is keyed on the
    username - `preferred_username`, the same value as the Remote-User header used at
    enrolment - because that is all enrolment ever learns. NFC to match its normalization.
    """
    claims = current_claims.get()
    if not claims:
        return None
    sub = str(claims.get("sub") or "")
    username = claims.get("preferred_username")
    if username:
        username = unicodedata.normalize("NFC", str(username))
        # This verified token attests both identities at once: teach the
        # bridge, so a delegation token (Tessera, hour H) that only carries
        # the opaque subject still resolves the same credential below.
        bridge_learn(data_dir, sub, username)
        return username
    if not sub:
        return None
    # No username claim (delegation token, or a client without the profile
    # scope): the credential may be filed under the subject itself, else the
    # bridge knows which username it was last seen next to. The bare sub is
    # the last resort, so the "not enrolled" error still names the caller.
    sub = unicodedata.normalize("NFC", sub)
    if os.path.exists(path_of(sub)):
        return sub
    return bridge_resolve(data_dir, sub) or sub


def new_server(name: str) -> MCPServer:
    """An MCPServer for hub mounting. The transport options (stateless streamable
    HTTP at the mount root, no DNS-rebinding protection) are given by the hub to
    `streamable_http_app()` in `main._build_mounts`, since mcp 2.x takes them there."""
    return MCPServer(name)


def enrol_page(service: str, glyph: str, title: str, message: str,
               status: int = 200, extra: str = "") -> HTMLResponse:
    """Minimal self-contained page for a browser-facing enrolment flow. Shared so
    every user-data addon greets the user with the same card, whatever it
    enrols.

    `extra` is raw HTML appended inside the card, for the flows that need the
    user to DO something on the page rather than be redirected - a form, a
    command to copy. Callers own its content; nothing here is escaped, so it is
    for addon-authored markup only, never for anything a request carried in."""
    return HTMLResponse(f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>rosetta — {service}</title><style>
 body{{margin:0;min-height:100vh;display:grid;place-items:center;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  background:#f4f1ea;color:#2b2b2b}}
 .card{{max-width:26rem;margin:1rem;padding:2.4rem 2.6rem;border-radius:16px;
  background:#fff;box-shadow:0 10px 34px rgba(0,0,0,.09);text-align:center}}
 .glyph{{font-size:2.6rem;line-height:1}}
 h1{{font-size:.82rem;letter-spacing:.22em;text-transform:uppercase;
  opacity:.5;margin:1rem 0 .4rem}}
 h2{{font-size:1.15rem;margin:.2rem 0 .8rem}}
 p{{line-height:1.55;margin:0;opacity:.85}}
 @media (prefers-color-scheme:dark){{
  body{{background:#171614;color:#eae6df}}
  .card{{background:#232019;box-shadow:0 10px 34px rgba(0,0,0,.55)}}}}
</style></head><body><div class="card">
<div class="glyph">{glyph}</div><h1>Rosetta · {service}</h1>
<h2>{title}</h2><p>{message}</p>{extra}
</div></body></html>""", status_code=status)


def google_client(path: str) -> dict | str:
    """`client_id`/`client_secret` of a Google OAuth client file as downloaded, or the message saying why not."""
    try:
        with open(path) as f:
            raw = json.load(f)
    except FileNotFoundError:
        return f"configuration Google absente ({path}) : l'addon n'est pas provisionné."
    except Exception as exc:
        return f"client_secret.json illisible : {exc}"
    conf = raw.get("web") or raw.get("installed") or raw
    if not conf.get("client_id") or not conf.get("client_secret"):
        return "client_secret.json invalide : client_id/client_secret manquants."
    return {"client_id": conf["client_id"], "client_secret": conf["client_secret"]}


def dig(d, *path, default=None):
    """Walk nested dicts/lists without raising; int keys index into lists."""
    cur = d
    for k in path:
        if isinstance(k, int):
            if not isinstance(cur, list) or not -len(cur) <= k < len(cur):
                return default
            cur = cur[k]
        elif isinstance(cur, dict):
            cur = cur.get(k)
        else:
            return default
        if cur is None:
            return default
    return cur


def safe(sub: str) -> str:
    """Nom de fichier d'un sujet. Un nom déjà sûr (`[A-Za-z0-9_.-]`, 64 au plus) reste tel quel.

    Quand un caractère doit être replié (ou le nom tronqué), un suffixe d'empreinte
    SHA-256 du nom exact est ajouté : « Sébastien » et « Sàbastien » ne partagent plus
    un fichier. Le résultat tient en 64 caractères et se compose de caractères sûrs, donc
    `safe(safe(x)) == safe(x)` : un appelant machine qui porte le nom de FICHIER retombe
    sur le même fichier et la même clé de cache (cf. quotas._key).
    """
    plie = re.sub(r"[^A-Za-z0-9_.-]", "_", sub)
    if plie == sub and len(sub) <= 64:
        return sub
    empreinte = hashlib.sha256(sub.encode("utf-8")).hexdigest()[:16]
    return f"{plie[:47]}-{empreinte}"


def safe_legacy(sub: str) -> str:
    """L'ancien nom de fichier (repli sans empreinte, tronqué à 64) : lecture seule."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", sub)[:64]


def _sujet_du_fichier(path: str) -> str | None:
    """Le sujet exact écrit dans un fichier d'identifiants (`sub`), ou None."""
    try:
        with open(path) as f:
            sub = json.load(f).get("sub")
    except (OSError, ValueError, AttributeError):
        return None
    return sub if isinstance(sub, str) else None


def user_file(data_dir: str, sub: str) -> str:
    """Le fichier d'identifiants de `sub`. Un fichier déjà enrôlé sous l'ancien nom
    (et pas encore sous le nouveau) reste lu et réécrit là, mais seulement pour le
    sujet qui l'a enrôlé : le `sub` qu'il porte doit égaler `sub` (NFC). Sans preuve
    (fichier illisible, sans `sub` ou `sub` non textuel), le nouveau nom : un homonyme
    replié (« Sàbastien » pour « Sébastien ») n'en hérite ni ne l'écrase. Le sujet
    d'origine d'un tel fichier se réenrôle sous le nouveau nom."""
    users = os.path.join(data_dir, "users")
    path = os.path.join(users, f"{safe(sub)}.json")
    ancien = os.path.join(users, f"{safe_legacy(sub)}.json")
    if ancien != path and not os.path.exists(path) and os.path.exists(ancien):
        propre = _sujet_du_fichier(ancien)
        nfc = unicodedata.normalize
        if propre is not None and nfc("NFC", propre) == nfc("NFC", sub):
            return ancien
    return path


def read_user(path: str, default=None):
    """A per-subject JSON record, or `default` if the file is absent or unreadable."""
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def open_private(path: str, mode: str = "w"):
    """Open `path` for writing, born 0600 (`os.open`), never wider even for an instant.
    A file that already exists keeps its mode on open, hence the `chmod`."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.chmod(path, 0o600)
    return os.fdopen(fd, mode)


def write_user(path: str, record: dict) -> None:
    """Atomic (`.tmp` born 0600 + replace): the refresh token may rotate, and a
    half-written file is a lost credential - there is no way to re-derive it but
    another browser login."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open_private(tmp) as f:
        json.dump(record, f)
    os.replace(tmp, path)


# --- `state` OAuth signé (google, withings) -------------------------------
# Format `expiry.nonce.sub.sig` : `nonce` hexadécimal aléatoire, `sub` encodé en base64
# url-safe (donc sans point : un identifiant `jean.dupont` ressort à l'identique), le tout
# en base64 url-safe ; la signature (HMAC SHA-256 complet) couvre `expiry.nonce.sub`.
# Validité 600 s, clé `state.key` (0600) sous le répertoire de données. Le nonce se
# consomme (`consume_state`) : un ticket ne sert qu'une fois. github garde son propre
# `state` (format `sub|ts`, digest tronqué, clé distincte).

STATE_TTL = 600
NONCES_FILE = "state_nonces.json"
_nonces_lock = threading.Lock()


def state_key(data_dir: str) -> bytes:
    path = os.path.join(data_dir, "state.key")
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        key = secrets.token_bytes(32)
        os.makedirs(data_dir, exist_ok=True)
        with open_private(path, "wb") as f:
            f.write(key)
        return key


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


def sign_state(sub: str, key: bytes) -> str:
    payload = f"{int(time.time()) + STATE_TTL}.{secrets.token_hex(16)}.{_b64(sub.encode())}"
    sig = hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()
    return _b64(f"{payload}.{sig}".encode())


def _read_state(state: str, key: bytes) -> tuple[str, str, int] | None:
    """`(sub, nonce, expiry)` d'un ticket bien signé et non expiré, sinon None."""
    try:
        expiry, nonce, sub64, sig = base64.urlsafe_b64decode(state.encode()).decode().split(".")
        payload = f"{expiry}.{nonce}.{sub64}"
        if not hmac.compare_digest(sig, hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()):
            return None
        if time.time() > int(expiry):
            return None
        return base64.urlsafe_b64decode(sub64.encode()).decode(), nonce, int(expiry)
    except Exception:
        return None


def verify_state(state: str, key: bytes) -> str | None:
    """Pure : ne consomme rien (voir `consume_state`)."""
    read = _read_state(state, key)
    return read[0] if read else None


def consume_state(state: str, key: bytes, data_dir: str) -> bool:
    """Marque le nonce du ticket comme utilisé ; False s'il l'était déjà (ou si le ticket
    ne vaut rien). Registre `state_nonces.json` (`{nonce: expiry}`) sous `data_dir`,
    écrit atomiquement (0600), entrées échues purgées à chaque appel."""
    read = _read_state(state, key)
    if not read:
        return False
    _, nonce, expiry = read
    path = os.path.join(data_dir, NONCES_FILE)
    with _nonces_lock:
        used = read_user(path, {})
        if not isinstance(used, dict):
            used = {}
        now = time.time()
        used = {n: e for n, e in used.items() if isinstance(e, int) and e >= now}
        if nonce in used:
            return False
        used[nonce] = expiry
        write_user(path, used)
        return True


def state_codec(data_dir, half: str | None = None):
    """`(sign, verify, consume)` d'un addon ; `data_dir` est appelé à chaque usage (l'addon
    garde son propre `_data_dir`, que les tests redirigent). Avec `half`, la clé est dérivée
    de `state.key` et de ce nom : le ticket d'une moitié ne vaut rien pour l'autre
    (AD-playlists-1)."""
    def key() -> bytes:
        base = state_key(data_dir())
        return base if half is None else hmac.new(base, half.encode(), hashlib.sha256).digest()

    return (
        lambda sub: sign_state(sub, key()),
        lambda state: verify_state(state, key()),
        lambda state: consume_state(state, key(), data_dir()),
    )

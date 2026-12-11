"""google addon: credential store, enrolment flow, and tool behaviour against
a mocked Google API (httpx.MockTransport - no network)."""

import asyncio
import base64
import json

import httpx
import pytest

from rosetta.addons import google
from rosetta.auth import current_claims


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ROSETTA_GOOGLE_DATA", str(tmp_path))
    (tmp_path / "client_secret.json").write_text(
        json.dumps({"web": {"client_id": "cid", "client_secret": "csec"}})
    )
    return tmp_path


@pytest.fixture
def enrolled(data_dir):
    users = data_dir / "users"
    users.mkdir()
    (users / "sebastien.json").write_text(json.dumps({
        "sub": "sebastien", "refresh_token": "rt-123", "scopes": [], "enrolled_at": 0,
    }))
    google._token_cache.clear()
    current_claims.set({"sub": "sebastien"})
    return data_dir


def mock(handler):
    return httpx.MockTransport(handler)


def run(coro):
    return asyncio.run(coro)


def test_unenrolled_user_gets_actionable_error(data_dir):
    current_claims.set({"sub": "quelqu-un"})
    google._token_cache.clear()
    out = run(google.mail_search("from:test"))
    assert "enroll" in out["error"]


def test_mail_search_and_token_refresh(enrolled, monkeypatch):
    calls = []

    def handler(request):
        calls.append(str(request.url.path))
        if request.url.host == "oauth2.googleapis.com":
            assert b"refresh_token=rt-123" in request.read()
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "m1"}]})
        return httpx.Response(200, json={
            "id": "m1", "threadId": "t1", "snippet": "extrait",
            "payload": {"headers": [
                {"name": "From", "value": "a@b.c"},
                {"name": "Subject", "value": "Résa"},
                {"name": "Date", "value": "Mon, 20 Jul 2026"},
            ]},
        })

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_search("from:a@b.c"))
    assert out["messages"][0]["subject"] == "Résa"
    assert out["messages"][0]["thread_id"] == "t1"
    # token endpoint hit exactly once, then cached
    run(google.mail_search("again"))
    assert sum(1 for c in calls if c == "/token") == 1


def test_mail_draft_builds_reply_mime(enrolled, monkeypatch):
    captured = {}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/threads/" in request.url.path:
            return httpx.Response(200, json={"messages": [
                {"payload": {"headers": [{"name": "Message-ID", "value": "<orig@x>"}]}},
            ]})
        captured.update(json.loads(request.read()))
        return httpx.Response(200, json={"id": "d1", "message": {
            "id": "19faa841267fcac6", "threadId": "19faa000aaaa1111"}})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_draft("Bien reçu.", to="x@y.z", subject="Re: Résa", thread_id="t1"))
    assert out["draft_id"] == "d1"
    # Account INDEX (the address form 404s), and the THREAD id (the message id is
    # reminted on every amendment). Verified against the real Gmail UI.
    assert out["link"] == "https://mail.google.com/mail/u/0/#drafts/19faa000aaaa1111"
    assert captured["message"]["threadId"] == "t1"
    raw = base64.urlsafe_b64decode(captured["message"]["raw"]).decode()
    assert "To: x@y.z" in raw and "In-Reply-To: <orig@x>" in raw
    assert "Re: =?utf-8?q?R=C3=A9sa?=" in raw or "Re: Résa" in raw


def test_draft_link_account_is_overridable(enrolled, monkeypatch):
    """Index 0 is the browser's first account; a different mailbox needs the override."""
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(200, json={"id": "d1", "message": {"threadId": "abc123"}})

    monkeypatch.setattr(google, "_transport", mock(handler))
    monkeypatch.setenv("ROSETTA_GMAIL_ACCOUNT", "2")
    out = run(google.mail_draft("Corps.", to="x@y.z", subject="Objet"))
    assert out["link"] == "https://mail.google.com/mail/u/2/#drafts/abc123"


def test_draft_keeps_thread_id_even_if_metadata_fetch_fails(enrolled, monkeypatch):
    """The thread attachment must never depend on the best-effort header fetch."""
    captured = {}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/threads/" in request.url.path:
            return httpx.Response(500, json={})
        captured.update(json.loads(request.read()))
        return httpx.Response(200, json={"id": "d2", "message": {"id": "m2"}})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_draft("Corps.", to="x@y.z", subject="Re: Résa", thread_id="t1"))
    assert out["draft_id"] == "d2"
    assert captured["message"]["threadId"] == "t1"
    raw = base64.urlsafe_b64decode(captured["message"]["raw"]).decode()
    assert "In-Reply-To" not in raw  # headers skipped, attachment preserved


def _parent_message(headers, thread_id="t9"):
    """A messages.get format=metadata resource for the message being replied to."""
    return {"id": "m9", "threadId": thread_id,
            "payload": {"headers": [{"name": n, "value": v} for n, v in headers]}}


def test_reply_prefers_reply_to_over_from(enrolled, monkeypatch):
    """The whole point: platforms send from a no-reply address and put the real one
    in Reply-To. Answering From produces a draft that looks right and goes nowhere."""
    captured = {}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/messages/" in request.url.path:
            return httpx.Response(200, json=_parent_message([
                ("From", "no-reply@plateforme.fr"),
                ("Reply-To", "contact@lekastor.fr"),
                ("Subject", "Votre demande de devis"),
                ("Message-ID", "<parent@x>"),
                ("References", "<ancien@x>"),
            ]))
        captured.update(json.loads(request.read()))
        return httpx.Response(200, json={"id": "d9", "message": {"threadId": "t9"}})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_draft("Merci, c'est noté.", reply_to_message_id="m9"))
    assert out["to"] == "contact@lekastor.fr"        # NOT no-reply@plateforme.fr
    assert out["subject"] == "Re: Votre demande de devis"
    assert captured["message"]["threadId"] == "t9"   # thread derived, not asked for
    raw = base64.urlsafe_b64decode(captured["message"]["raw"]).decode()
    assert "In-Reply-To: <parent@x>" in raw
    # References carries the parent's chain PLUS the parent itself.
    assert "References: <ancien@x> <parent@x>" in raw


def test_reply_derivation_is_overridable_and_avoids_re_re(enrolled, monkeypatch):
    """An explicit `to` wins over the derived one, and an already-Re: subject is
    not prefixed twice."""
    captured = {}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/messages/" in request.url.path:
            return httpx.Response(200, json=_parent_message([
                ("From", "a@b.c"), ("Subject", "Re: déjà une réponse"),
                ("Message-ID", "<p@x>"),
            ]))
        captured.update(json.loads(request.read()))
        return httpx.Response(200, json={"id": "d9", "message": {"threadId": "t9"}})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_draft("Corps.", to="autre@z.z", reply_to_message_id="m9"))
    assert out["to"] == "autre@z.z"
    assert out["subject"] == "Re: déjà une réponse"   # pas « Re: Re: … »


def test_draft_without_recipient_is_refused(enrolled, monkeypatch):
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        raise AssertionError("no draft should be posted without a recipient")

    monkeypatch.setattr(google, "_transport", mock(handler))
    assert "destinataire" in run(google.mail_draft("Corps sans personne à qui parler."))["error"]


def _draft_resource(to="x@y.z", subject="Re: Résa", body="Corps initial.",
                    thread_id="t1", extra_headers=()):
    """A drafts.get format=full resource, as Gmail returns it."""
    headers = [{"name": "To", "value": to}, {"name": "Subject", "value": subject},
               {"name": "Date", "value": "Mon, 27 Jul 2026"}]
    headers += [{"name": n, "value": v} for n, v in extra_headers]
    return {"id": "d1", "message": {
        "id": "19faa841267fcac6", "threadId": thread_id,
        "payload": {"mimeType": "text/plain", "headers": headers,
                    "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}},
    }}


def test_mail_drafts_lists_and_reads(enrolled, monkeypatch):
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if request.url.path.endswith("/drafts"):
            return httpx.Response(200, json={"drafts": [{"id": "d1"}]})
        return httpx.Response(200, json=_draft_resource())

    monkeypatch.setattr(google, "_transport", mock(handler))
    listed = run(google.mail_drafts())
    assert listed["drafts"] == [{
        "draft_id": "d1", "thread_id": "t1", "to": "x@y.z", "subject": "Re: Résa",
        "date": "Mon, 27 Jul 2026",
        "link": "https://mail.google.com/mail/u/0/#drafts/t1",
    }]
    one = run(google.mail_drafts(draft_id="d1"))
    assert one["body"] == "Corps initial." and one["subject"] == "Re: Résa"


def test_mail_draft_update_merges_and_keeps_thread(enrolled, monkeypatch):
    """PUT replaces the whole draft: unspecified fields and the thread attachment
    must be carried over from the current draft, not dropped."""
    captured = {}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if request.method == "PUT":
            captured.update(json.loads(request.read()))
            # Gmail hands back a transient message id here: it only lands on the
            # #drafts folder, so the link must NOT be built from this response.
            return httpx.Response(200, json={"id": "d1", "message": {"id": "ffff0000transient"}})
        return httpx.Response(200, json=_draft_resource(
            extra_headers=[("In-Reply-To", "<orig@x>"), ("References", "<a@x> <orig@x>")]))

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_draft_update("d1", body="Corps corrigé."))
    assert out["draft_id"] == "d1"
    # Same stable link as the deposit returned: built on the thread, not on the
    # message id, so a link handed out before the amendment still works.
    assert out["link"] == "https://mail.google.com/mail/u/0/#drafts/t1"
    assert captured["message"]["threadId"] == "t1"  # never silently detached
    raw = base64.urlsafe_b64decode(captured["message"]["raw"]).decode()
    assert "Corps corrigé." in raw and "Corps initial." not in raw
    assert "To: x@y.z" in raw                       # untouched field preserved
    assert "In-Reply-To: <orig@x>" in raw and "References: <a@x> <orig@x>" in raw


def test_mail_draft_update_rejects_empty_patch(enrolled, monkeypatch):
    def handler(request):  # must never be reached
        raise AssertionError("no HTTP call expected for an empty patch")

    monkeypatch.setattr(google, "_transport", mock(handler))
    assert "error" in run(google.mail_draft_update("d1"))


def test_mail_draft_update_reports_unknown_draft(enrolled, monkeypatch):
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(404, json={"error": {"message": "Requested entity was not found."}})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_draft_update("nope", body="x"))
    assert "not found" in out["error"]


def test_store_keyed_on_preferred_username(enrolled, monkeypatch):
    """Authelia access tokens may carry an opaque sub: the username claim wins."""
    current_claims.set({"sub": "opaque-uuid-1234", "preferred_username": "sebastien"})

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(200, json={"messages": []})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_search("x"))
    assert "error" not in out  # resolved the sebastien.json credential


# Identity bridge: a Tessera delegation token carries ONLY the opaque `sub`
# (no preferred_username claim), yet must find the username-keyed credential.

UUID = "05b620f7-ae4c-4107-b862-e93b64436162"
UUID2 = "11111111-2222-4333-8444-555555555555"


def _gmail_ok(request):
    if request.url.host == "oauth2.googleapis.com":
        return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
    return httpx.Response(200, json={"messages": []})


def test_bridge_learned_from_dual_claim_token_resolves_sub_only(enrolled, monkeypatch):
    """The first free-regime call (username AND sub in one verified token)
    teaches the bridge; a sub-only token then resolves the same credential."""
    monkeypatch.setattr(google, "_transport", mock(_gmail_ok))
    current_claims.set({"sub": UUID, "preferred_username": "sebastien"})
    assert "error" not in run(google.mail_search("x"))

    google._token_cache.clear()
    current_claims.set({"sub": UUID})  # hour H: delegation token, sub only
    assert "error" not in run(google.mail_search("x"))


def test_sub_only_without_bridge_stays_an_actionable_error(data_dir):
    """Never seen in a dual-claim token, no file under the sub: no guessing -
    the caller gets the enrolment pointer, named after the sub it presented."""
    google._token_cache.clear()
    current_claims.set({"sub": UUID})
    out = run(google.mail_search("x"))
    assert "enroll" in out["error"]


def test_credential_filed_under_the_sub_itself(data_dir, monkeypatch):
    """Resolution order: a credential filed under the subject is found before
    the bridge is consulted (a file dropped under the UUID is a valid entry)."""
    users = data_dir / "users"
    users.mkdir()
    (users / f"{UUID}.json").write_text(json.dumps(
        {"sub": UUID, "refresh_token": "rt-9", "scopes": [], "enrolled_at": 0}))
    google._token_cache.clear()
    current_claims.set({"sub": UUID})
    monkeypatch.setattr(google, "_transport", mock(_gmail_ok))
    assert "error" not in run(google.mail_search("x"))


def test_authelia_storage_reset_relearns_the_bridge(enrolled, monkeypatch):
    """An Authelia storage reset mints NEW opaque identifiers: the next
    dual-claim call carries the new sub next to the same username and the
    bridge relearns itself - no migration, no operator gesture."""
    monkeypatch.setattr(google, "_transport", mock(_gmail_ok))
    current_claims.set({"sub": UUID, "preferred_username": "sebastien"})
    run(google.mail_search("x"))

    google._token_cache.clear()
    current_claims.set({"sub": UUID2, "preferred_username": "sebastien"})
    run(google.mail_search("x"))

    google._token_cache.clear()
    current_claims.set({"sub": UUID2})  # hour H, post-reset
    assert "error" not in run(google.mail_search("x"))


def test_tool_surface_is_pinned():
    """The surface is a contract. Until 0.26 the pin guaranteed no send and no
    delete tool ever slipped in; 0.27.0 added exactly two, deliberately -
    mail_send and calendar_delete, their use arbitrated by Tessera in front of
    the hub - and the pin now guarantees the NEXT addition is just as loud."""
    tool_names = {t.name for t in run(google.mcp.list_tools())}
    assert tool_names == {
        "mail_search", "mail_thread", "mail_attachment",
        "mail_draft", "mail_drafts", "mail_draft_update", "mail_send",
        "calendar_list", "calendar_events", "calendar_create", "calendar_update",
        "calendar_delete",
    }
    # Still absent on purpose: labels, draft deletion, moving events across calendars.
    assert not any(("label" in n) or ("move" in n) for n in tool_names)


# -- mail_send : le seul outil d'envoi, deux modes exclusifs ------------------

def test_mail_send_sends_a_reviewed_draft_as_filed(enrolled, monkeypatch):
    """The draft-then-send path: what leaves is the draft ON FILE, and the answer
    reports its recipient and subject read back from Gmail, not echoed from the
    caller's belief."""
    sent = []

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if request.url.path.endswith("/drafts/send"):
            sent.append(json.loads(request.read()))
            return httpx.Response(200, json={"id": "m-sent", "threadId": "t-sent"})
        if "/drafts/" in request.url.path:
            return httpx.Response(200, json={"id": "d1", "message": {
                "threadId": "t-sent", "payload": {"headers": [
                    {"name": "To", "value": "x@y.z"},
                    {"name": "Subject", "value": "Résa"},
                ]}}})
        return httpx.Response(404, json={})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_send(draft_id="d1"))
    assert sent == [{"id": "d1"}]
    assert out["id"] == "m-sent"
    assert out["to"] == "x@y.z" and out["subject"] == "Résa"
    assert "envoyé" in out["status"]


def test_mail_send_unknown_draft_sends_nothing(enrolled, monkeypatch):
    seen = []

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        seen.append(request.url.path)
        return httpx.Response(404, json={"error": {"message": "Not Found"}})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_send(draft_id="d-fantome"))
    assert "error" in out
    assert not any(p.endswith("/drafts/send") for p in seen)  # the read failed first


def test_mail_send_direct_reply_derives_like_a_draft(enrolled, monkeypatch):
    """One derivation for deposit and send: Reply-To wins over From, the subject
    gains its « Re: », and the sent message stays attached to its thread."""
    captured = {}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if request.url.path.endswith("/messages/send"):
            captured.update(json.loads(request.read()))
            return httpx.Response(200, json={"id": "m-sent", "threadId": "t9"})
        if "/messages/m9" in request.url.path:
            return httpx.Response(200, json=_parent_message([
                ("From", "noreply@plateforme.fr"),
                ("Reply-To", "humain@x.fr"),
                ("Subject", "Résa"),
                ("Message-ID", "<orig@x>"),
            ]))
        return httpx.Response(404, json={})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_send(body="Bien reçu.", reply_to_message_id="m9"))
    assert out["to"] == "humain@x.fr" and out["subject"] == "Re: Résa"
    assert out["id"] == "m-sent"
    assert captured["threadId"] == "t9"
    raw = base64.urlsafe_b64decode(captured["raw"]).decode()
    assert "In-Reply-To: <orig@x>" in raw


def test_mail_send_modes_are_exclusive_and_refused_before_any_call(enrolled, monkeypatch):
    seen = []

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        seen.append(request)
        return httpx.Response(200, json={})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_send(draft_id="d1", body="X", to="x@y.z"))
    assert "draft_id" in out["error"]         # a draft is sent as-is, or not at all
    out = run(google.mail_send())
    assert "rien à envoyer" in out["error"]
    out = run(google.mail_send(body="X"))     # no recipient and not a reply
    assert "destinataire" in out["error"]
    assert seen == []                         # every refusal fell before Google


def test_state_sign_and_verify(data_dir):
    state = google._sign_state("sebastien")
    assert google._verify_state(state) == "sebastien"
    # Forgery: altering the signed payload without re-signing must fail.
    expiry, _sub, sig = base64.urlsafe_b64decode(state.encode()).decode().split(".", 2)
    forged = base64.urlsafe_b64encode(f"{expiry}.attacker.{sig}".encode()).decode()
    assert google._verify_state(forged) is None
    assert google._verify_state("garbage") is None


def test_enrolment_flow_end_to_end(data_dir, monkeypatch):
    """Browser flow: forwardAuth header -> Google consent redirect -> callback
    stores the per-user refresh token. JWT-exempt but SSO-guarded paths."""
    from urllib.parse import parse_qs, urlparse

    from starlette.testclient import TestClient

    from rosetta.main import create_app

    monkeypatch.setenv("ROSETTA_AUTH", "oidc")  # auth ON: enroll must be open
    app = create_app()
    with TestClient(app) as client:
        # Without the forwardAuth header: refused.
        assert client.get("/google/enroll", follow_redirects=False).status_code == 403
        r = client.get("/google/enroll", headers={"Remote-User": "sebastien"},
                       follow_redirects=False)
        assert r.status_code == 302
        target = urlparse(r.headers["location"])
        assert target.hostname == "accounts.google.com"
        query = parse_qs(target.query)
        assert query["access_type"] == ["offline"]
        state = query["state"][0]

        def handler(request):
            assert b"grant_type=authorization_code" in request.read()
            return httpx.Response(200, json={
                "access_token": "at", "refresh_token": "rt-new", "scope": "a b",
            })

        monkeypatch.setattr(google, "_transport", mock(handler))
        r = client.get(f"/google/callback?code=abc&state={state}")
        assert r.status_code == 200 and "sebastien" in r.text
    stored = json.loads((data_dir / "users" / "sebastien.json").read_text())
    assert stored["refresh_token"] == "rt-new"


def test_enrolment_recovers_utf8_mangled_header(data_dir, monkeypatch):
    """HTTP headers travel as latin-1 while Authelia emits UTF-8: the accents
    of « Sébastien » must survive into the stored credential key."""
    from urllib.parse import parse_qs, urlparse

    from starlette.testclient import TestClient

    from rosetta.main import create_app

    monkeypatch.setenv("ROSETTA_AUTH", "oidc")
    app = create_app()
    with TestClient(app) as client:
        r = client.get("/google/enroll",
                       headers=[(b"Remote-User", "Sébastien".encode("utf-8"))],
                       follow_redirects=False)
        assert r.status_code == 302
        state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]

        def handler(request):
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "scope": ""})

        monkeypatch.setattr(google, "_transport", mock(handler))
        r = client.get(f"/google/callback?code=abc&state={state}")
        assert r.status_code == 200 and "Sébastien" in r.text
    stored = json.loads(open(google._user_file("Sébastien")).read())
    assert not (data_dir / "users" / "S_bastien.json").exists()
    assert stored["sub"] == "Sébastien"


def test_calendar_create_all_day_vs_datetime(enrolled, monkeypatch):
    captured = {}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        captured.update(json.loads(request.read()))
        return httpx.Response(200, json={"id": "ev1", "htmlLink": "https://cal"})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.calendar_create("Vacances", "2026-08-01", "2026-08-15"))
    assert out["id"] == "ev1"
    assert captured["start"] == {"date": "2026-08-01"}
    run(google.calendar_create("Dîner", "2026-08-01T20:00:00+02:00", "2026-08-01T22:00:00+02:00"))
    assert "dateTime" in captured["start"]


# -- mail_attachment -------------------------------------------------------

def _msg_with_attachment(filename, mime, att_id="att-1", size=10):
    """A format=full message payload carrying one attachment part."""
    return {"payload": {"parts": [
        {"filename": "", "mimeType": "text/plain", "body": {"data": ""}},
        {"filename": filename, "mimeType": mime,
         "body": {"attachmentId": att_id, "size": size}},
    ]}}


def test_mail_attachment_lists(enrolled, monkeypatch):
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(200, json=_msg_with_attachment("avoir.pdf", "application/pdf",
                                                             att_id="att-9", size=12345))

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_attachment("m1"))
    assert out["attachments"] == [
        {"attachment_id": "att-9", "filename": "avoir.pdf",
         "mime_type": "application/pdf", "size_bytes": 12345},
    ]


def test_mail_attachment_fetches_text(enrolled, monkeypatch):
    payload = base64.urlsafe_b64encode("Montant : 42,00 €".encode()).decode()

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/attachments/" in request.url.path:
            return httpx.Response(200, json={"data": payload})
        return httpx.Response(200, json=_msg_with_attachment("note.txt", "text/plain"))

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_attachment("m1", "att-1"))
    assert out["mime_type"] == "text/plain"
    assert "42,00" in out["text"]
    assert "data_base64" not in out


def test_mail_attachment_pdf_routed_to_extractor(enrolled, monkeypatch):
    raw = b"%PDF-1.4 fake bytes"
    payload = base64.urlsafe_b64encode(raw).decode()
    monkeypatch.setattr(google, "_pdf_to_text", lambda b: f"[{len(b)}o] Total: 42 EUR")

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/attachments/" in request.url.path:
            return httpx.Response(200, json={"data": payload})
        return httpx.Response(200, json=_msg_with_attachment("avoir.pdf", "application/pdf"))

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_attachment("m1", "att-1"))
    assert out["mime_type"] == "application/pdf"
    assert "Total: 42 EUR" in out["text"]


def test_mail_attachment_binary_points_to_raw(enrolled, monkeypatch):
    payload = base64.urlsafe_b64encode(b"\x89PNG\r\n\x1a\n....").decode()

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/attachments/" in request.url.path:
            return httpx.Response(200, json={"data": payload})
        return httpx.Response(200, json=_msg_with_attachment("photo.png", "image/png"))

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_attachment("m1", "att-1"))
    assert "text" not in out
    assert "raw=True" in out["note"] and "image/png" in out["note"]


def test_mail_attachment_raw_returns_native_bytes(enrolled, monkeypatch):
    blob = b"\x89PNG\r\n\x1a\nnative-bytes"
    payload = base64.urlsafe_b64encode(blob).decode()

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/attachments/" in request.url.path:
            return httpx.Response(200, json={"data": payload})
        return httpx.Response(200, json=_msg_with_attachment("photo.png", "image/png",
                                                             size=len(blob)))

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_attachment("m1", "att-1", raw=True))
    assert out["encoding"] == "base64"
    assert base64.b64decode(out["data_base64"]) == blob
    assert "text" not in out


def test_mail_attachment_sniffs_mislabeled_pdf(enrolled, monkeypatch):
    """Senders mislabel PDFs as octet-stream and drop the .pdf extension: the byte
    magic (%PDF-) must still route to text extraction, not the binary fallback."""
    raw = b"%PDF-1.7\n... a real pdf, wrongly typed ..."
    payload = base64.urlsafe_b64encode(raw).decode()
    monkeypatch.setattr(google, "_pdf_to_text", lambda b: "Avoir d'acompte : 42,00 EUR")

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/attachments/" in request.url.path:
            return httpx.Response(200, json={"data": payload})
        # mislabeled: octet-stream, and a filename WITHOUT a .pdf extension
        return httpx.Response(200, json=_msg_with_attachment("avoir", "application/octet-stream"))

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_attachment("m1", "att-1"))
    assert "Avoir d'acompte : 42,00 EUR" in out["text"]
    assert "note" not in out


# ---- mail_thread : une coupure doit se voir, se mesurer et se rattraper -------
#
# Le cas réel (août 2026) : un mail de réservation groupée SNCF coupé à 3000
# caractères, dont la fin — les trajets d'octobre — manquait. Le marqueur ne
# disait ni combien manquait ni comment l'obtenir : l'agent a estimé le seuil au
# jugé et a rapporté une panne au lieu d'une troncature. Ce que ces tests
# verrouillent, c'est donc moins le plafond que sa LISIBILITÉ et son issue.

def _thread_with(bodies, thread_id="t42"):
    def enc(text):
        return base64.urlsafe_b64encode(text.encode()).decode()
    return {"messages": [
        {"id": f"m{i}", "payload": {
            "mimeType": "text/plain",
            "headers": [{"name": "Subject", "value": "Confirmation"},
                        {"name": "From", "value": "sncf@exemple.fr"}],
            "body": {"data": enc(b)},
        }} for i, b in enumerate(bodies)]}


def _thread_handler(bodies):
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(200, json=_thread_with(bodies))
    return handler


def test_thread_truncation_states_both_sizes_and_the_way_out(enrolled, monkeypatch):
    """Un corps coupé annonce ce qu'il rend, ce qu'il y avait, et le paramètre à
    relever. Sans ces trois-là, la troncature est une perte de données déguisée
    en réponse — et c'est exactement ce qui s'est produit."""
    monkeypatch.setattr(google, "_transport", mock(_thread_handler(["A" * 9000])))
    out = run(google.mail_thread("t42"))
    body = out["messages"][0]["body"]
    assert "tronqué" in body
    assert "4000" in body and "9000" in body      # rendu ET total, en clair
    assert "body_limit" in body                   # l'issue est nommée
    assert out["body_limit"] == 4000


def test_thread_body_limit_recovers_the_tail(enrolled, monkeypatch):
    """Le rattrapage promis par le marqueur doit exister pour de vrai."""
    monkeypatch.setattr(google, "_transport", mock(_thread_handler(["A" * 9000])))
    out = run(google.mail_thread("t42", body_limit=20000))
    body = out["messages"][0]["body"]
    assert "tronqué" not in body and len(body) == 9000


def test_thread_body_limit_is_clamped_not_rejected(enrolled, monkeypatch):
    """Une valeur absurde rend le plafond, jamais une erreur : un agent ne doit
    pas avoir à comprendre un refus avant de réessayer."""
    monkeypatch.setattr(google, "_transport", mock(_thread_handler(["A" * 100])))
    assert run(google.mail_thread("t42", body_limit=10_000_000))["body_limit"] \
        == google.THREAD_BODY_LIMIT_MAX
    assert run(google.mail_thread("t42", body_limit=0))["body_limit"] \
        == google.THREAD_BODY_LIMIT


def test_thread_total_budget_shrinks_late_messages_and_says_so(enrolled, monkeypatch):
    """Relever body_limit ne doit pas pouvoir faire exploser la réponse : le
    budget total borne le fil, réduit les derniers messages, et LE DIT."""
    bodies = ["B" * 40000] * 6          # 240 000 > THREAD_TOTAL_BUDGET
    monkeypatch.setattr(google, "_transport", mock(_thread_handler(bodies)))
    out = run(google.mail_thread("t42", body_limit=40000))
    sizes = [len(m["body"]) for m in out["messages"]]
    total = sum(sizes)
    # Le budget n'est pas un maximum absolu : un plancher de 500 caractères par
    # message le déborde volontairement, pour ne JAMAIS rendre un corps vide —
    # un message réduit à rien serait indiscernable d'un message sans contenu.
    # Le contrat est donc : budget + (plancher + marqueur) par message réduit.
    assert total <= google.THREAD_TOTAL_BUDGET + 6 * (500 + 120)
    assert sizes[:3] == [40000] * 3        # les premiers passent en entier
    assert all(s < 700 for s in sizes[3:])  # les suivants sont réduits, pas vides
    assert all(s > 0 for s in sizes)
    assert "tronque" in out and "budget total" in out["tronque"]
    assert len(out["messages"]) == 6                       # aucun message perdu


# -- Calendar : plusieurs agendas, visibilité, invités -----------------------

def _cal_mock(monkeypatch, routes, captured=None):
    """Mocks the token endpoint + a {path-suffix: response} routing table."""
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if captured is not None:
            captured.append(request)
        for suffix, payload in routes.items():
            if suffix in str(request.url):
                return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"error": {"message": "not found"}})
    monkeypatch.setattr(google, "_transport", mock(handler))


CALENDARS = {"items": [
    {"id": "primary-id@gmail.com", "summary": "Sébastien", "primary": True,
     "accessRole": "owner", "timeZone": "Europe/Paris"},
    {"id": "famille@group.calendar.google.com", "summary": "Famille", "accessRole": "writer"},
    {"id": "fr.french#holiday@group.v.calendar.google.com", "summary": "Jours fériés",
     "accessRole": "reader"},
]}


def test_calendar_list_says_where_one_may_write(enrolled, monkeypatch):
    _cal_mock(monkeypatch, {"/users/me/calendarList": CALENDARS})
    out = run(google.calendar_list())
    roles = {c["calendar_id"]: c["peut_ecrire"] for c in out["agendas"]}
    assert roles["famille@group.calendar.google.com"] is True
    # A subscribed holiday calendar is readable, never writable: saying so up front
    # is the whole point - Google would only answer 403 at write time.
    assert roles["fr.french#holiday@group.v.calendar.google.com"] is False
    assert out["agendas"][0]["principal"] is True


def test_calendar_list_names_the_stale_enrolment(enrolled, monkeypatch):
    """A credential predating 0.23.0 lacks the calendarlist scope: it must say so
    in French, not hand back an opaque Google 403."""
    users = enrolled / "users"
    (users / "sebastien.json").write_text(json.dumps({
        "sub": "sebastien", "refresh_token": "rt-123",
        "scopes": ["https://www.googleapis.com/auth/calendar.events"], "enrolled_at": 0,
    }))
    out = run(google.calendar_list())
    assert "enroll" in out["error"] and "agendas" in out["error"]


def test_calendar_id_with_a_hash_is_quoted(enrolled, monkeypatch):
    """`...#holiday@group.v.calendar.google.com` raw in a path would end it and
    open a URL fragment - the events call would silently hit the wrong resource."""
    seen = []
    _cal_mock(monkeypatch, {"/events": {"items": []}}, captured=seen)
    run(google.calendar_events("2026-08-01T00:00:00+02:00", "2026-08-02T00:00:00+02:00",
                               calendar_id="fr.french#holiday@group.v.calendar.google.com"))
    url = str(seen[-1].url)
    assert "%23holiday" in url and url.count("#") == 0


def test_calendar_events_merges_and_tags_its_source(enrolled, monkeypatch):
    """Several calendars in one call: sorted by start, and every event carries the
    calendar it came from - calendar_update has no meaning without it."""
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "famille" in str(request.url):
            return httpx.Response(200, json={"items": [
                {"id": "b", "summary": "Piscine",
                 "start": {"dateTime": "2026-08-01T09:00:00+02:00"},
                 "end": {"dateTime": "2026-08-01T10:00:00+02:00"}}]})
        return httpx.Response(200, json={"items": [
            {"id": "a", "summary": "Dîner", "visibility": "private",
             "start": {"dateTime": "2026-08-01T20:00:00+02:00"},
             "end": {"dateTime": "2026-08-01T22:00:00+02:00"},
             "attendees": [{"email": "jean@x.fr", "responseStatus": "accepted"}]}]})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.calendar_events("2026-08-01T00:00:00+02:00", "2026-08-02T00:00:00+02:00",
                                     calendar_id="primary, famille@group.calendar.google.com"))
    assert [e["id"] for e in out["events"]] == ["b", "a"]      # 09:00 before 20:00
    assert out["events"][0]["calendar_id"] == "famille@group.calendar.google.com"
    assert out["events"][1]["visibility"] == "private"
    assert out["events"][1]["attendees"][0]["email"] == "jean@x.fr"


def test_calendar_events_star_fans_out_over_the_account(enrolled, monkeypatch):
    seen = []
    _cal_mock(monkeypatch, {"/users/me/calendarList": CALENDARS, "/events": {"items": []}},
              captured=seen)
    out = run(google.calendar_events("2026-08-01T00:00:00+02:00", "2026-08-02T00:00:00+02:00",
                                     calendar_id="*"))
    assert out["events"] == []
    assert sum(1 for r in seen if "/events" in str(r.url)) == 3


def test_calendar_events_reports_a_broken_calendar_rather_than_an_empty_day(enrolled, monkeypatch):
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "boum" in str(request.url):
            return httpx.Response(404, json={"error": {"message": "Not Found"}})
        return httpx.Response(200, json={"items": [
            {"id": "a", "summary": "Dîner", "start": {"date": "2026-08-01"},
             "end": {"date": "2026-08-02"}}]})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.calendar_events("2026-08-01T00:00:00+02:00", "2026-08-02T00:00:00+02:00",
                                     calendar_id="primary,boum@x.fr"))
    assert len(out["events"]) == 1
    assert "Not Found" in out["agendas_en_erreur"]["boum@x.fr"]


def test_calendar_events_truncation_is_measured(enrolled, monkeypatch):
    items = [{"id": str(n), "summary": "x", "start": {"dateTime": "2026-08-0%dT09:00:00+02:00" % (n + 1)},
              "end": {"dateTime": "2026-08-0%dT10:00:00+02:00" % (n + 1)}} for n in range(5)]
    _cal_mock(monkeypatch, {"/events": {"items": items}})
    out = run(google.calendar_events("2026-08-01T00:00:00+02:00", "2026-08-09T00:00:00+02:00",
                                     max_results=2))
    assert len(out["events"]) == 2
    assert "5" in out["note"] and "max_results" in out["note"]


def test_calendar_create_targets_a_calendar_and_never_mails(enrolled, monkeypatch):
    seen = []
    _cal_mock(monkeypatch, {"/events": {"id": "ev1", "htmlLink": "https://cal"}}, captured=seen)
    out = run(google.calendar_create(
        "Réunion", "2026-08-01T10:00:00+02:00", "2026-08-01T11:00:00+02:00",
        calendar_id="famille@group.calendar.google.com",
        visibility="private", attendees="jean@x.fr, marie@y.fr"))
    body = json.loads(seen[-1].read())
    assert "famille%40group.calendar.google.com" in str(seen[-1].url)
    assert body["visibility"] == "private"
    assert body["attendees"] == [{"email": "jean@x.fr"}, {"email": "marie@y.fr"}]
    # Default: mail exactly the guests who, without one, would see nothing at all.
    assert "sendUpdates=externalOnly" in str(seen[-1].url)
    assert out["calendar_id"] == "famille@group.calendar.google.com"
    assert "hors Google Calendar" in out["invites"]


def test_bad_attendee_is_refused_before_any_call(enrolled, monkeypatch):
    seen = []
    _cal_mock(monkeypatch, {"/events": {"id": "ev1"}}, captured=seen)
    out = run(google.calendar_create("X", "2026-08-01", "2026-08-02",
                                     attendees="Jean <jean@x.fr>"))
    assert "invalide" in out["error"]
    assert seen == []  # nothing left for Google


def test_bad_visibility_is_refused(enrolled, monkeypatch):
    _cal_mock(monkeypatch, {"/events": {"id": "ev1"}})
    out = run(google.calendar_create("X", "2026-08-01", "2026-08-02", visibility="secret"))
    assert "visibilité" in out["error"]


def test_calendar_update_replaces_the_guest_list(enrolled, monkeypatch):
    seen = []
    _cal_mock(monkeypatch, {"/events": {"id": "ev1", "htmlLink": "https://cal"}}, captured=seen)
    out = run(google.calendar_update("ev1", attendees="",
                                     calendar_id="famille@group.calendar.google.com"))
    body = json.loads(seen[-1].read())
    assert body == {"attendees": []}          # emptied on purpose, not "nothing to do"
    assert out["calendar_id"] == "famille@group.calendar.google.com"


def test_send_updates_is_a_choice_and_a_bad_one_is_refused(enrolled, monkeypatch):
    seen = []
    _cal_mock(monkeypatch, {"/events": {"id": "ev1", "htmlLink": "https://cal"}}, captured=seen)
    run(google.calendar_create("X", "2026-08-01", "2026-08-02",
                               attendees="jean@x.fr", send_updates="all"))
    assert "sendUpdates=all" in str(seen[-1].url)
    run(google.calendar_create("X", "2026-08-01", "2026-08-02",
                               attendees="jean@x.fr", send_updates="none"))
    assert "sendUpdates=none" in str(seen[-1].url)
    before = len(seen)
    out = run(google.calendar_create("X", "2026-08-01", "2026-08-02", send_updates="parfois"))
    assert "inconnu" in out["error"] and len(seen) == before  # refused before any call


# -- calendar_delete : annuler un événement, nettoyer une invitation ----------

def test_calendar_delete_clears_an_event_and_says_so(enrolled, monkeypatch):
    seen = []

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        seen.append(request)
        return httpx.Response(204)  # events.delete succeeds with an EMPTY body

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.calendar_delete("ev#1", calendar_id="famille@group.calendar.google.com"))
    assert seen[-1].method == "DELETE"
    assert "famille%40group.calendar.google.com" in str(seen[-1].url)
    assert "ev%231" in str(seen[-1].url)             # the event id is quoted too
    assert "sendUpdates=externalOnly" in str(seen[-1].url)
    assert out == {"id": "ev#1", "calendar_id": "famille@group.calendar.google.com",
                   "status": "événement supprimé"}


def test_calendar_delete_already_gone_is_a_state_not_a_failure(enrolled, monkeypatch):
    """410 = already deleted. A retry after a timeout must read as the state it
    found, never as a second, botched deletion."""
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(410, json={"error": {"message": "Resource has been deleted"}})

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.calendar_delete("ev1"))
    assert "error" not in out
    assert "déjà" in out["status"]


def test_calendar_delete_mails_who_was_asked_and_refuses_a_bad_choice(enrolled, monkeypatch):
    seen = []

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        seen.append(request)
        return httpx.Response(204)

    monkeypatch.setattr(google, "_transport", mock(handler))
    run(google.calendar_delete("ev1", send_updates="none"))  # vanish silently
    assert "sendUpdates=none" in str(seen[-1].url)
    before = len(seen)
    out = run(google.calendar_delete("ev1", send_updates="parfois"))
    assert "inconnu" in out["error"] and len(seen) == before


# --- _pdf_to_text : lecture bornée (pages et caractères) ---------------------

class _FakePage:
    def __init__(self, text, counter):
        self._text, self._counter = text, counter

    def extract_text(self):
        self._counter.append(1)
        return self._text


def _fake_pdf(monkeypatch, texts):
    import pypdf
    reads: list[int] = []

    class _Reader:
        def __init__(self, stream):
            self.pages = (_FakePage(t, reads) for t in texts)  # lazy, one-shot

    monkeypatch.setattr(pypdf, "PdfReader", _Reader)
    return reads


def test_pdf_to_text_stops_at_text_limit(monkeypatch):
    reads = _fake_pdf(monkeypatch, ("x" * 1000 for _ in range(10_000)))
    text = google._pdf_to_text(b"%PDF-")
    assert len(reads) == 20
    assert len(text) > google.ATTACHMENT_TEXT_LIMIT


def test_pdf_to_text_caps_pages_on_empty_pdf(monkeypatch):
    reads = _fake_pdf(monkeypatch, ("" for _ in range(10_000)))
    assert google._pdf_to_text(b"%PDF-") == "\n" * (google.PDF_PAGES_MAX - 1)
    assert len(reads) == google.PDF_PAGES_MAX == 200


def test_pdf_to_text_blank_pages_do_not_count_toward_limit(monkeypatch):
    reads = _fake_pdf(monkeypatch, ("   \n " for _ in range(10_000)))
    google._pdf_to_text(b"%PDF-")
    assert len(reads) == 200


def test_pdf_to_text_short_pdf_unchanged(monkeypatch):
    reads = _fake_pdf(monkeypatch, ["Page un", None, "Page trois"])
    assert google._pdf_to_text(b"%PDF-") == "Page un\n\nPage trois"
    assert len(reads) == 3


def test_pdf_to_text_exactly_at_limit_reads_on(monkeypatch):
    # 20000 chars exactly (no separator slack): not yet "more than" the limit
    reads = _fake_pdf(monkeypatch, [("x" * 19999), "y", "z", "w"])
    text = google._pdf_to_text(b"%PDF-")
    assert text.startswith("x" * 19999 + "\ny")
    assert len(reads) == 2


def test_mail_attachment_pdf_big_output_is_truncated_with_marker(enrolled, monkeypatch):
    _fake_pdf(monkeypatch, ("x" * 1000 for _ in range(10_000)))
    payload = base64.urlsafe_b64encode(b"%PDF-1.4 fake").decode()

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if "/attachments/" in request.url.path:
            return httpx.Response(200, json={"data": payload})
        return httpx.Response(200, json=_msg_with_attachment("gros.pdf", "application/pdf"))

    monkeypatch.setattr(google, "_transport", mock(handler))
    out = run(google.mail_attachment("m1", "att-1"))
    assert out["text"].startswith("x" * 1000)
    assert len(out["text"]) < google.ATTACHMENT_TEXT_LIMIT + 1000
    assert "20000" in out["text"] or "tronqu" in out["text"].lower()

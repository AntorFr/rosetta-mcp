"""The trial command run whole against the fake Google (P-7, AD-essai-2 to AD-essai-6)."""

from __future__ import annotations

import asyncio
import importlib.util
import signal
import socket
import time
from pathlib import Path

import archives_youtube
import httpx
import pytest
from google_simule import CLIENT_SECRET, CODE, REFRESH_TOKEN, START, GoogleSimule, api_error

from rosetta.addons import _youtube_export as export

_spec = importlib.util.spec_from_file_location("essai_youtube", Path(__file__).parent.parent / "scripts" / "essai_youtube.py")
command = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(command)

# Never in the output: what the fake Google hands out and what the invented archive holds.
FORBIDDEN = (CLIENT_SECRET, CODE, REFRESH_TOKEN, "jeton-invente", "signature-inventee", "storage.googleapis.com/",
             "youtube.com/watch", "youtube.com/channel", "Coque numéro", "Réclame inventée", "Chanson inventée",
             "Voile inventée", archives_youtube.CHANNEL, "inv00000", "MonActivité")


@pytest.fixture(autouse=True)
def utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def google(monkeypatch):
    fake = GoogleSimule([archives_youtube.archive("fr")])
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def run(google, tmp_path, monkeypatch, capsys):
    """Run the command in an empty directory; checks what holds for every ending."""
    client = google.client_file(tmp_path)
    monkeypatch.chdir(tmp_path)

    def run(*args: str, path: Path | str = client) -> tuple[int, str]:
        code = command.main(["--client", str(path), *args])
        out, err = capsys.readouterr()
        leaked = [text for text in FORBIDDEN if text in out + err]
        assert not leaked, out + err
        assert sorted(p.name for p in tmp_path.iterdir()) == [client.name]
        assert not [url for _, url in google.requests if "revoke" in url or "resetAuthorization" in url]
        return code, out

    return run


def ending(out: str) -> str:
    """The last block."""
    return out.rstrip().rsplit("\n\n", 1)[-1]


def asked(google, fragment: str) -> int:
    return sum(fragment in url for _, url in google.requests)


# --- access open --------------------------------------------------------------


def test_export_abouti_rend_acces_ouvert_avec_delai_format_et_resume(run, google):
    code, out = run()
    assert code == 0
    last = ending(out)
    assert last.startswith("ACCÈS OUVERT\nDélai : 30 min (à 5 min près). Format : ZIP, ")
    assert "Visionnages estimés : 102 (adresse watch ou shorts, sans details). Le plus ancien : 2014-03-02." in last
    assert "numéro export-invente-1. Si la commande est coupée : python scripts/essai_youtube.py --client " in out


def test_attente_de_deux_heures_renouvelle_le_jeton(run, google):
    google.export_seconds = 7200
    code, out = run()
    assert code == 0
    assert "Délai : 2 h 00 min (à 15 min près)." in out
    assert len(google.tokens) >= 2


@pytest.mark.parametrize("outage", [(300, 1500), (1800, 2700)], ids=["suivi", "fin"])
def test_coupure_reseau_ne_finit_pas_la_commande(run, google, outage):
    google.outage = outage
    code, out = run()
    assert code == 0, out
    assert "injoignable" in out
    assert "Visionnages estimés : 102" in out


@pytest.mark.parametrize("fragment", ["/token", "portabilityArchive:initiate"], ids=["echange", "demande"])
def test_coupure_avant_l_export_est_reessayee(run, google, monkeypatch, fragment):
    real, cuts = google.handle, []

    def handle(request):
        if fragment in str(request.url) and len(cuts) < 2:
            cuts.append(request)
            raise httpx.ConnectError("coupure inventée", request=request)
        return real(request)

    monkeypatch.setattr(export, "_transport", httpx.MockTransport(handle))
    code, out = run()
    assert code == 0, out
    assert "injoignable" in out
    assert len(google.jobs) == 1


def test_export_en_echec_est_relance(run, google):
    google.failures = 1
    code, out = run()
    assert code == 0
    assert "relancé (1/3), numéro export-invente-2" in out


def test_quatre_echecs_de_suite_sans_verdict(run, google):
    google.failures = 4
    code, out = run()
    assert code == 2
    assert len(google.jobs) == 4
    assert "après 3 relances" in ending(out)


def test_archive_html_acces_ouvert_et_dit_pourquoi(run, google):
    google.archives = [archives_youtube.html_archive()]
    code, out = run()
    assert code == 0
    assert "Archive au format HTML" in ending(out)


def test_archive_trop_grosse_acces_ouvert(run, google, monkeypatch):
    monkeypatch.setattr(export, "MAX_RECEIVED_BYTES", 100)
    code, out = run()
    assert code == 0
    assert "Archive non lue : elle dépasse 200 Mio reçus" in ending(out)


@pytest.mark.parametrize("address", ["https://ailleurs.example/a?sig=signature-inventee",
                                     "https://storage.googleapis.com.ailleurs.example/a",
                                     "https://storage.googleapis.com@ailleurs.example/a"])
def test_autre_hote_jamais_appele_meme_apres_une_bonne_adresse(run, google, address):
    google.urls = ["https://storage.googleapis.com/invente/0", address]
    code, out = run()
    assert code == 0
    assert "hôte inattendu" in ending(out)
    assert not asked(google, "ailleurs.example")
    assert not asked(google, "/invente/0")


@pytest.mark.parametrize("address", ["http://storage.googleapis.com/invente/0",
                                     "https://storage.googleapis.com:8443/invente/0", None])
def test_adresse_non_https_du_stockage_jamais_appelee(run, google, address):
    google.urls = [address]
    code, out = run()
    assert code == 0
    assert "n'est pas une adresse https du stockage" in ending(out)
    assert not asked(google, "invente/0")


def test_redirection_non_suivie(run, google):
    google.redirect = "https://ailleurs.example/a?sig=signature-inventee"
    code, out = run()
    assert code == 0
    assert "redirige vers ailleurs.example" in ending(out)
    assert not asked(google, "ailleurs.example")


def test_stockage_injoignable_acces_ouvert_archive_non_lue(run, google, monkeypatch):
    real = google.handle

    def handle(request):
        if request.url.host == "storage.googleapis.com":
            raise httpx.ConnectError(f"coupure sur {request.url}", request=request)
        return real(request)

    monkeypatch.setattr(export, "_transport", httpx.MockTransport(handle))
    code, out = run()
    assert code == 0
    assert "réception impossible" in ending(out)


# --- access refused -----------------------------------------------------------


@pytest.mark.parametrize("name", ["invalid_scope", "unauthorized_client"])
def test_refus_du_perimetre_a_l_echange(run, google, name):
    google.token_error = (400, {"error": name, "error_description": "Mots inventés de refus."})
    code, out = run()
    assert code == 1
    assert ending(out) == f"ACCÈS REFUSÉ\nMots de Google : {name} — Mots inventés de refus."


def test_application_bloquee_a_l_accord(run, google):
    google.consent = "blocked"
    code, out = run()
    assert code == 1
    assert "ACCÈS REFUSÉ\nMots de Google : admin_policy_enforced" in out


def test_permission_denied_a_la_demande(run, google):
    google.initiate_error = api_error(403, "PERMISSION_DENIED", "Mots inventés de refus.")
    code, out = run()
    assert code == 1
    assert ending(out) == "ACCÈS REFUSÉ\nMots de Google : PERMISSION_DENIED — Mots inventés de refus."


# --- no verdict ---------------------------------------------------------------


def test_un_403_sans_mots_de_google_n_est_pas_un_refus(run, google, monkeypatch):
    """AD-essai-4: refused on a PERMISSION_DENIED; a proxy's page is a technical failure, not Google's refusal."""
    real = google.handle

    def handle(request):
        if "portabilityArchive:initiate" in str(request.url):
            return httpx.Response(403, text="<html><body>page d'un proxy</body></html>")
        return real(request)

    monkeypatch.setattr(export, "_transport", httpx.MockTransport(handle))
    code, out = run()
    assert code == 2, ending(out)


@pytest.mark.parametrize(("consent", "said"), [("declined", "est-ce vous qui avez refusé"),
                                               ("without_box", "cocher la case de l'historique YouTube"),
                                               ("silent", "Pas de réponse de Google en 15 minutes")])
def test_accord_decline_incomplet_ou_sans_reponse(run, google, consent, said):
    google.consent = consent
    code, out = run()
    assert code == 2
    assert ending(out).startswith("SANS VERDICT")
    assert said in ending(out)
    assert not asked(google, "portabilityArchive")


def test_fichier_client_absent(run, google, tmp_path):
    code, out = run(path=tmp_path / "nulle-part.json")
    assert code == 2
    assert "Fichier client absent" in out
    assert not google.opened


def test_api_non_activee(run, google):
    google.initiate_error = api_error(403, "PERMISSION_DENIED", "API disabled.", reason="SERVICE_DISABLED")
    code, out = run()
    assert code == 2
    assert "activer les deux API" in ending(out)


def test_export_deja_demande_donne_numero_et_heure(run, google):
    google.initiate_error = api_error(429, "RESOURCE_EXHAUSTED", "Already exported.", metadata={
        "previous_job_ids": "ancien-1", "timestamp_after_24hrs": "2026-01-16T08:00:00.123456789Z"})
    code, out = run()
    assert code == 2
    last = ending(out)
    assert "Numéro de l'export précédent : ancien-1." in last
    assert "Un nouvel export peut être demandé le 16/01/2026 à 08:00." in last
    assert "--export ancien-1" in last


def test_coupee_puis_reprise_suit_le_meme_export(run, google, monkeypatch):
    async def cut(seconds):
        if google.jobs and google.time - START >= 600:
            raise KeyboardInterrupt
        google.time += seconds

    monkeypatch.setattr(export, "_sleep", cut)
    code, out = run()
    assert code == 2
    assert "--export export-invente-1" in ending(out)
    monkeypatch.setattr(export, "_sleep", google.sleep)
    code, out = run("--export", "export-invente-1")
    assert code == 0, out
    assert "Délai : au plus " in out
    assert asked(google, "portabilityArchive:initiate") == 1
    assert len(google.opened) == 2


def test_reprise_refusee_dit_quand_redemander(run, google):
    code, out = run("--export", "inconnu-1")
    assert code == 2
    assert "refuse la reprise" in ending(out)
    assert "au plus tard le 16/01/2026 à 09:35" in ending(out)
    assert not asked(google, "portabilityArchive:initiate")


def test_state_faux_refuse_sans_finir_l_attente(run, google):
    google.forged_state = True
    code, _ = run()
    assert code == 0
    assert [status for status, _ in google.answers] == [400, 200]


def test_port_pris_dit_quoi_faire_sans_ouvrir_google(run, google):
    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", 8714))
        other.listen()
        code, out = run()
    assert code == 2
    assert "Le port 8714 du poste est déjà pris" in out
    assert not google.opened


def test_erreur_inattendue_ne_montre_que_sa_nature(run, google, monkeypatch):
    async def boom(grant):
        raise RuntimeError(f"{grant.access_token} {grant.refresh_token} {CLIENT_SECRET}")

    monkeypatch.setattr(export, "initiate", boom)
    code, out = run()
    assert code == 2
    assert "Échec inattendu (RuntimeError)" in out


# --- Google echoing what it was sent ------------------------------------------


def test_les_secrets_repris_par_google_sont_masques(run, google):
    google.initiate_error = api_error(400, "INVALID_ARGUMENT",
                                      f"{CLIENT_SECRET} {REFRESH_TOKEN} {CODE} jeton-invente-1")
    code, out = run()
    assert code == 2
    assert "[masqué]" in out


@pytest.mark.parametrize("step", ["suivi", "demande"])
def test_le_jeton_renouvele_repris_par_google_est_masque(run, google, monkeypatch, step):
    """A renewed token is a token too: Google's words must not show it."""
    real = google.handle

    def handle(request):
        bearer = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if step == "demande" and bearer == "jeton-invente-1":  # refused as expired: the command renews it
            status, body = api_error(401, "UNAUTHENTICATED", "expired")
            return httpx.Response(status, json=body)
        if bearer == "jeton-invente-2":
            status, body = api_error(400, "INVALID_ARGUMENT", f"jeton en cause : {bearer}")
            return httpx.Response(status, json=body)
        return real(request)

    monkeypatch.setattr(export, "_transport", httpx.MockTransport(handle))
    google.export_seconds = 7200
    code, out = run()
    assert code == 2, out
    assert "jeton en cause : [masqué]" in out


def test_jeton_renouvele_avant_la_relance_repris_par_google_est_masque(run, google, monkeypatch):
    """The token renewed for the retry of a failed export is hidden too."""
    real = google.handle

    def handle(request):
        bearer = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if str(request.url).endswith(":retry"):
            if bearer == "jeton-invente-1":
                status, body = api_error(401, "UNAUTHENTICATED", "expired")
            else:
                status, body = api_error(400, "INVALID_ARGUMENT", f"jeton en cause : {bearer}")
            return httpx.Response(status, json=body)
        return real(request)

    monkeypatch.setattr(export, "_transport", httpx.MockTransport(handle))
    google.failures = 1
    code, out = run()
    assert code == 2, out
    assert "jeton en cause : [masqué]" in out


@pytest.mark.parametrize("address", ["https://www.youtube.com/watch?v=inv00000001", "https://youtu.be/inv00000002",
                                     "https://storage.googleapis.com/invente/0?X-Goog-Signature=signature-inventee"])
def test_une_adresse_dans_les_mots_de_google_est_masquee(run, google, address):
    google.initiate_error = api_error(400, "INVALID_ARGUMENT", f"Mots inventés sur {address} fin.")
    code, out = run()
    assert code == 2
    assert "Mots inventés sur [adresse masquée] fin." in out
    assert address not in out


def test_un_ctrl_c_pendant_l_attente_donne_la_commande_de_reprise(run, google, monkeypatch):
    """A real SIGINT: asyncio turns it into a cancellation before the KeyboardInterrupt."""

    async def interrupt(seconds):
        if google.jobs:
            signal.raise_signal(signal.SIGINT)
            await asyncio.sleep(0)
        google.time += seconds

    monkeypatch.setattr(export, "_sleep", interrupt)
    code, out = run()
    assert code == 2
    assert ending(out).startswith("SANS VERDICT\nCommande interrompue.\nPour reprendre : ")
    assert ending(out).endswith("--export export-invente-1")

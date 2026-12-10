"""/health et / ne servent que la classe de l'exception d'un addon, jamais son message."""

import fake_addons_pieges
import pytest
from starlette.testclient import TestClient

from rosetta.main import create_app

SECRETS = ("SECRET-IMPORT", "SECRET-BUILD", "SECRET-START", "/etc/rosetta", "10.0.0.", "pw@")


def _app(monkeypatch, auth="off"):
    monkeypatch.setenv("ROSETTA_AUTH", auth)
    return create_app(addons_package=fake_addons_pieges)


@pytest.mark.parametrize("route", ["/health", "/"])
def test_message_d_exception_absent_classe_servie(monkeypatch, route):
    with TestClient(_app(monkeypatch)) as client:
        r = client.get(route)
    assert r.status_code == 200
    for secret in SECRETS:
        assert secret not in r.text
    addons = r.json()["addons"]
    assert addons["importe"] == {"state": "error", "detail": "import failed: ValueError"}
    assert addons["construit"] == {"state": "error", "detail": "app build failed: KeyError"}
    assert addons["demarre"] == {"state": "error", "detail": "start failed: OSError"}


def test_health_etat_et_code_inchanges(monkeypatch):
    with TestClient(_app(monkeypatch)) as client:
        r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "degraded"


def test_sans_identite_avec_auth_active(monkeypatch):
    monkeypatch.setenv("ROSETTA_AUTH", "on")
    with TestClient(create_app(addons_package=fake_addons_pieges)) as client:
        r = client.get("/health")
    if r.status_code == 200:
        assert "SECRET-" not in r.text


def test_message_complet_reste_au_journal(monkeypatch, caplog):
    with caplog.at_level("ERROR", logger="rosetta"):
        with TestClient(_app(monkeypatch)):
            pass
    assert "SECRET-IMPORT" in caplog.text

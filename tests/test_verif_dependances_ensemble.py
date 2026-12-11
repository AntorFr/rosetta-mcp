"""Rosetta - dépendances à jour, MCP 2, versions figées : tests d'ensemble écrits depuis le critère de la fiche
(points 1 à 8), par les portes publiques : les fichiers versionnés, le hub monté, /<addon>/enroll puis
/<addon>/callback. Les attendus sont en dur."""

import importlib.metadata as md
import json
import re
import tomllib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from packaging.version import Version
from starlette.testclient import TestClient

from rosetta.main import create_app

ROOT = Path(__file__).resolve().parent.parent
MIO = 1024 * 1024
HDRS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


def _norm(n):
    return re.sub(r"[-_.]+", "-", n).lower()


def _lock():
    out = {}
    for m in re.finditer(r"^([A-Za-z0-9._-]+)(?:\[[^\]]*\])?==(\S+?)(?: ;[^\\\n]*)? ?\\?$",
                         (ROOT / "requirements.lock").read_text(), re.M):
        out.setdefault(_norm(m.group(1)), set()).add(m.group(2))
    return out


# ---- 1. versions figées -------------------------------------------------------------------------

def test_lock_chaque_paquet_exact_avec_hash_et_dockerfile_installe_du_lock_seul():
    texte = (ROOT / "requirements.lock").read_text()
    blocs = re.split(r"\n(?=[A-Za-z0-9])", texte.replace("\\\n", " "))
    paquets = [b for b in blocs if re.match(r"[A-Za-z0-9._-]+(\[[^\]]*\])?==", b)]
    assert len(paquets) > 20
    for b in paquets:
        assert "--hash=sha256:" in b, b[:60]
    assert not re.search(r"^[A-Za-z0-9._-]+\s*(>=|<=|~=|>|<|!=)", texte, re.M)
    docker = (ROOT / "Dockerfile").read_text()
    assert "--require-hashes -r requirements.lock" in docker
    # aucune installation du projet avec ses dépendances résolues librement
    assert not re.search(r"pip install(?!.*--no-deps)(?!.*requirements\.lock)[^\n]*\s\.(\s|$)", docker)


def test_chaque_dependance_directe_est_dans_le_lock_et_l_installe_est_celui_du_lock():
    lock = _lock()
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    for d in deps:
        nom = _norm(re.match(r"[A-Za-z0-9._-]+", d).group(0))
        assert nom in lock, nom
        assert len(lock[nom]) == 1
        assert {Version(v) for v in lock[nom]} == {Version(md.version(nom))}, (nom, md.version(nom), lock[nom])


def test_le_lock_n_embarque_pas_les_outils_de_dev():
    lock = _lock()
    for outil in ("pytest", "ruff", "pytest-cov", "coverage"):
        assert outil not in lock


# ---- 2. mcp 2 sans plafond ----------------------------------------------------------------------

def test_mcp_installe_est_en_2_et_pyproject_sans_plafond():
    assert md.version("mcp").startswith("2.")
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    (spec,) = [d for d in deps if _norm(re.match(r"[A-Za-z0-9._-]+", d).group(0)) == "mcp"]
    assert "<" not in spec and "==" not in spec
    assert {Version(v) for v in _lock()["mcp"]} == {Version(md.version("mcp"))}


# ---- 3. mêmes addons, mêmes outils ----------------------------------------------------------------

def test_le_hub_sert_pour_chaque_addon_les_memes_outils_noms_et_arguments_que_surface_json(monkeypatch):
    monkeypatch.setenv("ROSETTA_AUTH", "off")
    surface = json.loads((ROOT / "tests" / "surface.json").read_text())["tools"]
    assert len(surface) >= 10
    verifies = 0
    with TestClient(create_app()) as c:
        for addon, outils in surface.items():
            r = c.post(f"/{addon}/", json=LIST, headers=HDRS)
            assert r.status_code == 200, (addon, r.text[:200])
            data = [ln[5:].strip() for ln in r.text.splitlines() if ln.startswith("data:")]
            servis = json.loads(data[0] if data else r.text)["result"]["tools"]
            assert {t["name"] for t in servis} == {t["name"] for t in outils}, addon
            args = {t["name"]: (set(t["inputSchema"].get("properties", {})), set(t["inputSchema"].get("required", [])))
                    for t in servis}
            ref = {t["name"]: (set(t["inputSchema"].get("properties", {})), set(t["inputSchema"].get("required", [])))
                   for t in outils}
            assert args == ref, addon
            verifies += len(outils)
    assert verifies >= 50


# ---- 5. doc -------------------------------------------------------------------------------------

def test_doc_dit_ou_sont_figees_les_versions_et_comment_les_monter():
    readme = (ROOT / "README.md").read_text()
    assert "requirements.lock" in readme
    assert "uv pip compile" in readme
    assert "-P yt-dlp" in readme


def test_recommandations_r3_option_b_decidee():
    t = (ROOT / "docs" / "recommandations.md").read_text()
    ligne = next(ln for ln in t.splitlines() if ln.startswith("| R-3 "))
    assert "B" in ligne
    section = t.split("## R-3")[1].split("\n## ")[0]
    assert "2026-12-11" in section and "requirements.lock" in section and "on purpose" in section


# ---- 6. limite de 4 Mio ---------------------------------------------------------------------------

def _corps(taille):
    vide = json.dumps({**LIST, "pad": ""})
    pad = taille - len(vide)
    out = json.dumps({**LIST, "pad": "a" * pad})
    assert len(out.encode()) == taille
    return out.encode()


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.setenv("ROSETTA_AUTH", "off")
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", "https://rosetta.test")
    with TestClient(create_app(), raise_server_exceptions=False) as c:
        yield c


def test_requete_exactement_4_mio_n_est_pas_refusee_par_la_limite(hub):
    r = hub.post("/meteo/", content=_corps(4 * MIO), headers=HDRS)
    assert r.status_code != 413


def test_requete_4_mio_plus_un_declaree_refusee_413(hub):
    r = hub.post("/meteo/", content=_corps(4 * MIO + 1), headers=HDRS)
    assert r.status_code == 413


def test_requete_chunked_plus_grande_que_4_mio_refusee_413(hub):
    def flux():
        for _ in range(5):
            yield b"a" * MIO
    r = hub.post("/meteo/", content=flux(), headers=HDRS)
    assert r.status_code == 413


def test_petite_requete_passe_toujours(hub):
    assert hub.post("/meteo/", json=LIST, headers=HDRS).status_code == 200


def test_la_limite_ne_couvre_pas_git_qui_garde_ses_bornes(hub):
    r = hub.post("/git/depot/git-upload-pack", content=b"a" * (4 * MIO + 1))
    assert r.status_code in (401, 403, 404, 400)  # refusé par sa route, pas par la limite des addons


# ---- 7 et 8. ticket d'inscription ----------------------------------------------------------------

@pytest.fixture
def inscription(tmp_path, monkeypatch):
    for var in ("GOOGLE", "WITHINGS"):
        monkeypatch.setenv(f"ROSETTA_{var}_DATA", str(tmp_path / var))
        monkeypatch.setenv(f"{var}_CLIENT_ID", "cid")
        monkeypatch.setenv(f"{var}_CLIENT_SECRET", "csec")
    (tmp_path / "GOOGLE").mkdir()
    (tmp_path / "GOOGLE" / "client_secret.json").write_text(
        json.dumps({"web": {"client_id": "cid", "client_secret": "csec"}}))
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", "https://rosetta.test")
    monkeypatch.setenv("ROSETTA_AUTH", "off")
    from rosetta.addons import google, withings
    echanges = []

    def handler(request):
        echanges.append(request)
        if "withings" in request.url.host:
            return httpx.Response(200, json={"status": 0, "body": {
                "access_token": "a", "refresh_token": "r", "userid": 1, "expires_in": 60, "scope": ""}})
        return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "scope": ""})

    app = create_app()  # recharge les modules des addons : le bouchon se pose après
    google._transport = withings._transport = httpx.MockTransport(handler)
    with TestClient(app, follow_redirects=False) as c:
        yield c, tmp_path, echanges
    google._transport = withings._transport = None


def _ticket(c, addon, user):
    r = c.get(f"/{addon}/enroll", headers={"Remote-User": user})
    assert r.status_code == 302, r.text
    return parse_qs(urlparse(r.headers["location"]).query)["state"][0]


def _reliés(tmp_path, addon):
    d = tmp_path / addon.upper() / "users"
    return sorted(json.loads(p.read_text())["sub"] for p in d.glob("*.json")) if d.exists() else []


@pytest.mark.parametrize("addon", ["google", "withings"])
@pytest.mark.parametrize("user", ["jean.dupont", "a.b.c", "alice", ".", "x..y", "o.n|e+i=l"])
def test_identifiant_rendu_exactement_apres_enroll_puis_callback(inscription, addon, user):
    c, tmp, _ = inscription
    r = c.get(f"/{addon}/callback", params={"code": "x", "state": _ticket(c, addon, user)},
              headers={"Remote-User": user})
    assert r.status_code == 200, r.text
    assert _reliés(tmp, addon) == [user]


@pytest.mark.parametrize("addon", ["google", "withings"])
def test_ticket_seconde_presentation_refusee_400_sans_echange_ni_ecriture(inscription, addon):
    c, tmp, echanges = inscription
    st = _ticket(c, addon, "jean.dupont")
    assert c.get(f"/{addon}/callback", params={"code": "x", "state": st}).status_code == 200
    avant = (len(echanges), _reliés(tmp, addon))
    r = c.get(f"/{addon}/callback", params={"code": "x", "state": st})
    assert r.status_code == 400
    assert (len(echanges), _reliés(tmp, addon)) == avant == (1, ["jean.dupont"])


@pytest.mark.parametrize("addon", ["google", "withings"])
def test_deux_inscriptions_normales_successives_ne_voient_rien(inscription, addon):
    c, tmp, _ = inscription
    for _ in range(2):
        st = _ticket(c, addon, "alice")
        assert c.get(f"/{addon}/callback", params={"code": "x", "state": st}).status_code == 200
    assert _reliés(tmp, addon) == ["alice"]


@pytest.mark.parametrize("addon", ["google", "withings"])
def test_ticket_d_un_autre_navigateur_refuse_ne_consomme_pas_le_ticket(inscription, addon):
    c, tmp, _ = inscription
    st = _ticket(c, addon, "alice")
    assert c.get(f"/{addon}/callback", params={"code": "x", "state": st},
                 headers={"Remote-User": "bob"}).status_code == 403
    assert c.get(f"/{addon}/callback", params={"code": "x", "state": st},
                 headers={"Remote-User": "alice"}).status_code == 200


@pytest.mark.parametrize("addon", ["google", "withings"])
def test_ticket_falsifie_ou_mal_forme_refuse(inscription, addon):
    c, tmp, _ = inscription
    st = _ticket(c, addon, "alice")
    for faux in ("", "n-importe-quoi", st[:-2] + ("AA" if not st.endswith("AA") else "BB"), st + "x"):
        assert c.get(f"/{addon}/callback", params={"code": "x", "state": faux}).status_code == 400
    assert _reliés(tmp, addon) == []


def test_ticket_d_un_addon_ne_sert_pas_chez_l_autre(inscription):
    c, tmp, _ = inscription
    st = _ticket(c, "google", "alice")
    # même clé d'addon distincte : le ticket google n'inscrit pas dans withings
    r = c.get("/withings/callback", params={"code": "x", "state": st})
    assert r.status_code == 400
    assert _reliés(tmp, "withings") == []

"""github/git : dépôt, chemin et ref sont validés avant de bâtir l'adresse d'API.

Critère : un dépôt `a/b/../../x`, un chemin avec `?` ou `#`, une ref
`refs/heads/x?y` sont refusés ou encodés sans atteindre une autre route de
l'API avec le jeton de l'App ; l'usage ordinaire est inchangé. API simulée,
aucun réseau.
"""

import asyncio
import json
from urllib.parse import unquote

import httpx
import pytest

from rosetta.addons import git, github
from rosetta.auth import current_claims

A = "a" * 40
B = "b" * 40


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("ROSETTA_GITHUB_DATA", str(tmp_path))
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv23licid")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "csec")
    monkeypatch.setenv("GITHUB_OWNER", "AntorFr")
    monkeypatch.delenv("ROSETTA_GIT_REPOS", raising=False)
    github._token_cache.clear()
    (tmp_path / "users").mkdir()
    (tmp_path / "users" / "sebastien.json").write_text(json.dumps(
        {"sub": "sebastien", "refresh_token": "rt-1", "enrolled_at": 0}))
    current_claims.set({"sub": "sebastien"})
    vus: list[str] = []

    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt-2",
                                             "expires_in": 28800})
        vus.append(f"{request.method} {request.url.raw_path.decode()}")
        return httpx.Response(200, json={"encoding": "base64", "content": "", "tree": [],
                                         "object": {"sha": A}, "sha": A, "default_branch": "main"})

    github._transport = httpx.MockTransport(handler)
    yield vus
    github._transport = None
    git._transport = None
    current_claims.set(None)


# ------------------------------------------------------------------ dépôt

@pytest.mark.parametrize("repo", [
    "a/b/../../x", "../x", "a/..", "./x", "AntorFr/x?y=1", "AntorFr/x#f",
    "a/b/c", "AntorFr/", "/x", "AntorFr/x y", "AntorFr/x\n", "AntorFr/x%2f..", "",
])
def test_un_depot_hostile_est_refuse_sans_appel_api(api, repo):
    """Panne : retirer la validation de `_slug` laisse partir l'appel."""
    with pytest.raises(ValueError):
        github._slug(repo)
    with pytest.raises(ValueError):
        run(github.repo_file(repo, "README.md"))
    assert api == []


@pytest.mark.parametrize("repo,attendu", [
    ("agent-pods", "AntorFr/agent-pods"),
    ("AntorFr/rosetta-mcp", "AntorFr/rosetta-mcp"),
    ("o.w-n_1/n.a-m_e", "o.w-n_1/n.a-m_e"),
    ("AntorFr/.github", "AntorFr/.github"),
])
def test_un_depot_ordinaire_est_inchange(repo, attendu, monkeypatch):
    monkeypatch.setenv("GITHUB_OWNER", "AntorFr")
    assert github._slug(repo) == attendu


# ------------------------------------------------------------------ chemin

@pytest.mark.parametrize("chemin", [
    "../../user", "a/../b", "a/./b", "..", "a\\..\\b", "a\x00b", "a\nb", "a\x7fb",
    "a/..",
])
def test_un_chemin_avec_remontee_ou_controle_est_refuse(api, chemin):
    with pytest.raises(ValueError):
        run(github.repo_file("agent-pods", chemin))
    assert api == []


@pytest.mark.parametrize("chemin,brut", [
    ("a?b", "a%3Fb"), ("a#b", "a%23b"), ("dir/a?x=1#f", "dir/a%3Fx%3D1%23f"),
    ("a b.md", "a%20b.md"), ("%2e%2e/x", "%252e%252e/x"),
])
def test_un_chemin_avec_point_d_interrogation_ou_diese_est_encode(api, chemin, brut):
    """`?`/`#` ne doivent ni couper le chemin ni créer une requête : ils sont encodés."""
    run(github.repo_file("agent-pods", chemin))
    (vu,) = api
    assert vu == f"GET /repos/AntorFr/agent-pods/contents/{brut}"


def test_un_chemin_ordinaire_donne_la_meme_adresse_qu_avant(api):
    run(github.repo_file("agent-pods", "src/rosetta/addons/github.py", ref="main"))
    assert api == ["GET /repos/AntorFr/agent-pods/contents/src/rosetta/addons/github.py?ref=main"]


def test_la_ref_de_repo_file_reste_un_parametre_encode(api):
    """`ref` voyage en paramètre de requête : `?`/`#` n'y changent pas la route."""
    run(github.repo_file("agent-pods", "a.md", ref="x?y#z"))
    (vu,) = api
    assert vu.startswith("GET /repos/AntorFr/agent-pods/contents/a.md?")
    assert "%3F" in vu and "%23" in vu


# ------------------------------------------------------------------ ref

@pytest.mark.parametrize("ref", [
    "refs/heads/x?y", "x#y", "../../../user", "a/../b", "a..b", "x\x00", "x\ny", "a\\b",
    "a/./b",
])
def test_une_ref_hostile_est_refusee_pour_l_arbre(api, ref):
    with pytest.raises(ValueError):
        run(github.repo_tree("agent-pods", ref=ref))
    assert api == []


@pytest.mark.parametrize("ref", ["x?y", "../x", "a#b"])
def test_une_branche_hostile_est_refusee_pour_commit_et_tag(api, ref):
    with pytest.raises(ValueError):
        run(github.repo_commit("demo", "m", [{"chemin": "a", "contenu": "x"}], branche=ref))
    with pytest.raises(ValueError):
        run(github.repo_tag("demo", "v1", branche=ref))
    assert [v for v in api if "/git/" in v] == []


def test_un_tag_hostile_est_refuse(api):
    with pytest.raises(ValueError):
        run(github.repo_tag("demo", "v1?x", sha=A))
    assert api == []


@pytest.mark.parametrize("ref,brut", [
    ("main", "main"), ("feature/ma-branche", "feature/ma-branche"),
    ("v1.2.3", "v1.2.3"), ("HEAD", "HEAD"), (A, A),
])
def test_une_ref_ordinaire_donne_la_meme_adresse_qu_avant(api, ref, brut):
    run(github.repo_tree("agent-pods", ref=ref))
    assert api == [f"GET /repos/AntorFr/agent-pods/git/trees/{brut}?recursive=1"]


def test_l_arbre_sans_ref_lit_head(api):
    run(github.repo_tree("agent-pods"))
    assert api == ["GET /repos/AntorFr/agent-pods/git/trees/HEAD?recursive=1"]


def test_une_branche_ordinaire_atteint_les_memes_routes_qu_avant(api):
    run(github.repo_commit("demo", "m", [{"chemin": "a.txt", "contenu": "x"}],
                           branche="feature/x"))
    assert api[0] == "GET /repos/AntorFr/demo/git/ref/heads/feature/x"
    assert api[-1] == "PATCH /repos/AntorFr/demo/git/refs/heads/feature/x"


# ------------------------------------------------------------------ git

def test_git_remote_refuse_un_depot_hostile(api):
    for repo in ("a/b/../../x", "AntorFr/x?y", "x#y"):
        out = run(git.git_remote(repo))
        assert "error" in out, repo
        assert api == []


def test_git_remote_ordinaire_inchange(api, monkeypatch):
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", "https://rosetta.example")
    out = run(git.git_remote("agent-pods"))
    assert "error" not in out
    assert "/git/AntorFr/agent-pods" in json.dumps(out)


def requete(repo, chemin="/x"):
    from starlette.requests import Request

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    return Request({"type": "http", "method": "GET", "path": chemin, "raw_path": chemin.encode(),
                    "headers": [], "query_string": b"service=git-upload-pack",
                    "path_params": {"repo": repo}}, receive)


@pytest.mark.parametrize("repo", ["a/b/../../x", "AntorFr/x?y", "AntorFr/..", "x#y", "a/b/c"])
def test_le_depot_du_chemin_d_url_hostile_rend_400_sans_appel(api, repo):
    for point in (git.info_refs, git.receive_pack, git.upload_pack):
        response = run(point(requete(repo)))
        assert response.status_code == 400, (point.__name__, repo)
    assert api == []


def test_la_liste_blanche_ignore_une_entree_invalide_sans_rien_autoriser(monkeypatch):
    monkeypatch.setenv("GITHUB_OWNER", "AntorFr")
    monkeypatch.setenv("ROSETTA_GIT_REPOS", "AntorFr/ok, a/../x, AntorFr/y?z")
    assert git._allowed_repos() == {"AntorFr/ok"}


def test_une_liste_blanche_toute_invalide_ne_rouvre_pas_l_acces(api, monkeypatch):
    """Avant : une entrée mal écrite n'autorisait rien (liste fermée). Une liste
    configurée dont aucune entrée n'est valide ne doit pas devenir « pas de
    restriction » : un dépôt ordinaire reste refusé (403)."""
    monkeypatch.setenv("ROSETTA_GIT_REPOS", "a/../x")
    response = run(git.info_refs(requete("AntorFr/agent-pods")))
    assert response.status_code == 403
    assert api == []


def commande(ref):
    return [(A, B, ref)]


@pytest.mark.parametrize("ref", ["refs/heads/x?y", "refs/heads/a#b", "refs/heads/../../x",
                                 "refs/tags/v1?x", "refs/heads/a\x01b"])
def test_une_ref_pkt_line_hostile_est_refusee(ref):
    assert git._check_commands(commande(ref)) is not None


@pytest.mark.parametrize("ref", ["refs/heads/main", "refs/heads/feature/ma-branche"])
def test_une_ref_pkt_line_ordinaire_passe(ref):
    assert git._check_commands(commande(ref)) is None

"""verbatim : le hub ne requête pas son propre réseau (SSRF).

Critère : une URL loopback / privée / lien-local / hôte résolvant en privé /
schéma `file:` est refusée sans appel à l'extracteur ni à httpx ; une piste
interne, ou une redirection vers l'interne, n'est pas suivie ; le public passe.
Aucun appel sortant : extracteur et transport injectés, DNS remplacé.
"""

import asyncio

import httpx
import pytest

from rosetta.addons import verbatim

PUBLIC = "https://www.youtube.com/watch?v=AAA"


def run(coro):
    return asyncio.run(coro)


_RESOLUTION_REELLE = getattr(verbatim, "_resoudre", lambda h: [])
_NUMERIQUES = {"2130706433", "0x7f.1", "127.1", "017700000001"}  # sans réseau : inet_aton


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    verbatim._cache.clear()
    monkeypatch.setattr(verbatim, "_resoudre", raising=False, value=lambda h: _RESOLUTION_REELLE(h) if h in _NUMERIQUES else {
        "interne.test": ["10.1.2.3"],
        "mixte.test": ["93.184.216.34", "192.168.0.5"],
        "public.test": ["93.184.216.34"],
        "v6.test": ["::1"],
    }.get(h, []))
    yield
    verbatim._extract = None
    verbatim._transport = None
    verbatim._cache.clear()


def espion():
    appels = {"extract": [], "http": []}

    def extract(url):
        appels["extract"].append(url)
        return {"title": "t", "subtitles": {}, "automatic_captions": {}}

    def handler(request):
        appels["http"].append(str(request.url))
        return httpx.Response(200, text="secret interne")

    verbatim._extract = extract
    verbatim._transport = httpx.MockTransport(handler)
    return appels


URLS_REFUSEES = [
    "http://127.0.0.1/x",
    "http://127.0.0.1:8080/admin",
    "http://10.0.0.1/x",
    "http://172.16.0.1/x",
    "http://192.168.1.1/x",
    "http://169.254.169.254/latest/meta-data/",
    "http://0.0.0.0/",
    "http://[::1]/x",
    "http://[::ffff:127.0.0.1]/x",
    "http://[fe80::1]/x",
    "http://[fd00::1]/x",
    "http://100.64.0.1/x",
    "http://2130706433/",
    "http://0x7f.1/",
    "http://127.1/",
    "http://017700000001/",
    "http://interne.test/x",
    "http://mixte.test/x",
    "http://v6.test/x",
    "file:///etc/passwd",
    "ftp://www.youtube.com/x",
    "gopher://www.youtube.com/x",
    "javascript:alert(1)",
    "",
    "pas une url",
    "http:///x",
]


@pytest.mark.parametrize("url", URLS_REFUSEES)
@pytest.mark.parametrize("outil", ["verbatim", "verbatim_cherche", "verbatim_fiche"])
def test_une_url_interne_est_refusee_sans_appel(url, outil):
    appels = espion()
    f = getattr(verbatim, outil)
    args = {"verbatim": (url,), "verbatim_cherche": (url, "filtre"), "verbatim_fiche": (url,)}[outil]
    out = run(f(*args))
    assert "error" in out
    assert appels == {"extract": [], "http": []}


def test_une_url_publique_reste_acceptee():
    appels = espion()
    for u in (PUBLIC, "http://public.test/v", "HTTPS://public.test/v"):
        out = run(verbatim.verbatim_fiche(u))
        assert "error" not in out
    assert len(appels["extract"]) == 3


def info_avec(piste):
    return {"title": "t", "subtitles": {"fr": [{"ext": "json3", "url": piste}]},
            "automatic_captions": {}}


@pytest.mark.parametrize("piste", [
    "http://169.254.169.254/latest/meta-data/",
    "http://127.0.0.1:9000/x.json3",
    "http://interne.test/x.json3",
    "file:///etc/passwd",
])
def test_une_piste_interne_nest_pas_suivie(piste):
    vus = []

    def handler(request):
        vus.append(str(request.url))
        return httpx.Response(200, text="secret")

    verbatim._extract = lambda u: info_avec(piste)
    verbatim._transport = httpx.MockTransport(handler)
    out = run(verbatim.verbatim(PUBLIC, langues="fr"))
    assert vus == []
    assert out.get("lignes") == []
    assert "secret" not in str(out)


def test_une_redirection_vers_linterne_nest_pas_suivie():
    vus = []

    def handler(request):
        vus.append(str(request.url))
        if request.url.host == "public.test":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/"})
        return httpx.Response(200, text="secret-metadonnees")

    verbatim._extract = lambda u: info_avec("http://public.test/p.json3")
    verbatim._transport = httpx.MockTransport(handler)
    out = run(verbatim.verbatim(PUBLIC, langues="fr"))
    assert vus == ["http://public.test/p.json3"]
    assert "secret-metadonnees" not in str(out)


def test_une_redirection_relative_publique_est_suivie():
    JSON3 = '{"events":[{"tStartMs":0,"segs":[{"utf8":"Bonjour à tous."}]}]}'

    def handler(request):
        if request.url.path == "/p.json3":
            return httpx.Response(302, headers={"location": "/vrai.json3"})
        return httpx.Response(200, text=JSON3)

    verbatim._extract = lambda u: info_avec("http://public.test/p.json3")
    verbatim._transport = httpx.MockTransport(handler)
    out = run(verbatim.verbatim(PUBLIC, langues="fr"))
    assert out["lignes"] and "Bonjour" in out["lignes"][0]["texte"]


def test_une_boucle_de_redirections_sarrete():
    vus = []

    def handler(request):
        vus.append(1)
        return httpx.Response(302, headers={"location": "http://public.test/again"})

    verbatim._extract = lambda u: info_avec("http://public.test/p.json3")
    verbatim._transport = httpx.MockTransport(handler)
    out = run(verbatim.verbatim(PUBLIC, langues="fr"))
    assert len(vus) <= 6
    assert out.get("lignes") == []


def test_un_segment_de_playlist_interne_nest_pas_suivi():
    vus = []

    def handler(request):
        vus.append(str(request.url))
        if request.url.host == "public.test":
            return httpx.Response(200, text="#EXTM3U\nhttp://10.0.0.7/seg\n")
        return httpx.Response(200, text="WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nsecret\n")

    verbatim._extract = lambda u: info_avec("http://public.test/p.json3")
    verbatim._transport = httpx.MockTransport(handler)
    out = run(verbatim.verbatim(PUBLIC, langues="fr"))
    assert vus == ["http://public.test/p.json3"]
    assert "secret" not in str(out)


# ── redirection de l'URL d'entrée : yt-dlp ne reçoit que l'adresse finale contrôlée ──


def _faux_yt_dlp(monkeypatch, sauts):
    """`sauts` : url -> (code, Location) ; une URL absente répond 200. Retourne les
    appels (sondes urllib, extract_info de yt-dlp)."""
    import sys
    import types
    import urllib.error
    from email.message import Message

    appels = {"sondes": [], "yt_dlp": []}

    class Ouvreur:
        def open(self, req, timeout=None):
            appels["sondes"].append(req.full_url)
            if req.full_url in sauts:
                code, lieu = sauts[req.full_url]
                h = Message()
                h["Location"] = lieu
                raise urllib.error.HTTPError(req.full_url, code, "redir", h, None)
            return types.SimpleNamespace(close=lambda: None)

    class YoutubeDL:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            appels["yt_dlp"].append(url)
            return {"title": "t", "subtitles": {}, "automatic_captions": {}}

    monkeypatch.setitem(sys.modules, "yt_dlp", types.SimpleNamespace(YoutubeDL=YoutubeDL))
    monkeypatch.setattr(verbatim.urllib.request, "build_opener", lambda *a, **k: Ouvreur())
    return appels


@pytest.mark.parametrize("cible", [
    "http://169.254.169.254/latest/meta-data",
    "http://127.0.0.1:8080/x",
    "http://interne.test/x",
    "file:///etc/passwd",
])
def test_une_redirection_de_lurl_dentree_vers_linterne_nappelle_pas_yt_dlp(monkeypatch, cible):
    appels = _faux_yt_dlp(monkeypatch, {"http://public.test/v": (302, cible)})
    r = run(verbatim.verbatim_fiche("http://public.test/v"))
    assert appels["yt_dlp"] == []
    assert cible not in appels["sondes"]
    assert "refus" in str(r).lower()


def test_une_redirection_en_chaine_vers_linterne_est_refusee(monkeypatch):
    appels = _faux_yt_dlp(monkeypatch, {
        "http://public.test/a": (301, "/b"),
        "http://public.test/b": (307, "http://10.0.0.1/c"),
    })
    run(verbatim.verbatim_fiche("http://public.test/a"))
    assert appels["yt_dlp"] == []
    assert "http://10.0.0.1/c" not in appels["sondes"]


def test_une_redirection_publique_donne_ladresse_finale_a_yt_dlp(monkeypatch):
    appels = _faux_yt_dlp(monkeypatch, {"http://public.test/a": (302, "/b")})
    run(verbatim.verbatim_fiche("http://public.test/a"))
    assert appels["yt_dlp"] == ["http://public.test/b"]


def test_une_boucle_de_redirections_de_lurl_dentree_est_refusee(monkeypatch):
    appels = _faux_yt_dlp(monkeypatch, {"http://public.test/a": (302, "/a")})
    run(verbatim.verbatim_fiche("http://public.test/a"))
    assert appels["yt_dlp"] == []
    assert len(appels["sondes"]) <= verbatim.REDIRECTIONS_MAX + 1

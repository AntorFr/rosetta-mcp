# État — rosetta-mcp

## Dernière feature assemblée : `rosetta-dependances`
- Dépendances de production figées dans `requirements.lock` (`uv pip compile … --universal --generate-hashes`, l'image installe `--require-hashes` puis `--no-deps .`) ; `yt-dlp` figé comme le reste (R-3, option B, `accepted`) ; comment monter : README (Development). Addons portés sur mcp 2.x (`MCPServer`, options de transport données par `main._build_mounts`) ; `tests/surface.json` inchangé.
- Rosetta refuse elle-même en 413 un corps d'addon de plus de 4 Mio (`RequestBodyLimitMiddleware`, `auth.py`, avant le jeton ; `/git/`, `/health`, `/.well-known/` exemptés). Ticket d'inscription google et withings : identifiant encodé (le point passe), nonce signé à usage unique (`state_nonces.json`, docs/donnees.md) ; un ancien ticket est refusé.
- Reste : rien d'ouvert. Le lock se régénère à la main avec uv (hors dépôt) ; pas de mise à jour automatique (hors tranche).

## Avant : `rosetta-revue-securite`
- Revue de sécurité du code existant : dix défauts corrigés, chacun avec son test (SSRF `verbatim`, redirections comprises ; chemins `github`/`git` ; détail de `/health` ; rafraîchissement JWKS ; pages d'enrôlement échappées ; origine de l'enrôlement `quotas` ; sujet du retour OAuth ; fichiers d'identifiants en 0600 ; sujets distincts ; PDF borné). Chaque correctif a sa fiche (relu, menace, verdict) dans ARCHITECTURE.md › Security.
- Reste : rien d'ouvert. Limites écrites : rebond DNS de `verbatim` entre contrôle et requête ; bombe de décompression dans un flux pypdf ; fenêtre anonyme du catalogue (AD-doc-3).

## Avant encore : `rosetta-telephone-lieux`
- `search_places` (addon `maps`) rend `phone` pour chaque résultat : `internationalPhoneNumber` de Google, ou `None` (clé toujours présente). Décision : ARCHITECTURE.md › AD-telephone-1.
- Reste : rien pour cette feature.

## Pièges encore vrais
- Changer les dépendances de `pyproject.toml` sans régénérer `requirements.lock` : `tests/test_dependances.py` échoue et l'image ne s'installe pas.
- `geocode` ne doit pas demander le téléphone : ses champs sont Pro, y ajouter le champ le ferait facturer au palier Enterprise.
- Après un changement de description d'outil, régénérer `tests/surface.json` (`python tests/test_surface.py --write`).
- Pas de CI GitHub pour les tests : la preuve est l'attestation `tests-complets` (voir CLAUDE.md).

# État — rosetta-mcp

## Dernière feature assemblée : `rosetta-youtube-playlists` (epic `rosetta-youtube`)
- Addon `youtube` (identité `user`) : accord des playlists au navigateur (`/youtube/enroll`, page E-1 et ses états), six outils sur l'API YouTube Data ; décisions dans ARCHITECTURE.md › AD-playlists-1 à 6, référence dans `docs/addons.md`. Prouvé contre `tests/google_simule.py` et le hub `tests/hub_youtube_bouchon.py` seulement, jamais contre Google.
- Reste : poser `client_secret.json` sur le volume et activer YouTube Data API v3 (README) ; les routes du navigateur derrière le SSO et l'ouverture dans la passerelle (fiche `rosetta-youtube-mise-en-service` du magasin de la chaîne) ; la moitié historique (`rosetta-youtube-historique`), qui appellera les états « Historique ouvert » et « Durée à revoir » d'E-1.

## Avant : `rosetta-youtube-essai`
- Commande d'essai `scripts/essai_youtube.py` (hors image) : Google ouvre-t-il l'export de l'historique YouTube ? Trois fins, mode d'emploi et console Google dans README (« YouTube: the history trial »), décisions dans ARCHITECTURE.md › AD-essai-1 à 6. Prouvée contre `tests/google_simule.py` seulement, jamais contre Google.
- Reste : le passage réel avec le compte de l'opérateur (P-7), dont le dernier bloc se colle dans la discussion de l'epic `rosetta-youtube` (magasin de la chaîne) ; le verdict s'écrit ensuite dans ARCHITECTURE.md (AD-11, AD-12, AD-14), avant de concevoir l'historique.

## Avant : `rosetta-dependances`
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
- `youtube` : la forme d'un 429 de quota quotidien (`details[].metadata`) est supposée, seul le Google simulé la joue.
- `youtube` : la réponse du vrai YouTube à `playlist_remove` sur la playlist d'autrui n'est pas vérifiée ; si elle est publique et donc lisible, une entrée inconnue, ou une vidéo qui n'y est pas, y répondrait « absente » (rien n'est retiré).
- L'essai ne révoque jamais son accord : révoquer un jeton retire l'accès de tout le projet Google, donc Gmail et l'agenda (AD-9, AD-essai-2).
- Les tests de l'essai écoutent sur `127.0.0.1:8714` : le port doit être libre.
- Changer les dépendances de `pyproject.toml` sans régénérer `requirements.lock` : `tests/test_dependances.py` échoue ; l'image, elle, peut se construire sans la dépendance ajoutée et échouer à l'exécution.
- `geocode` ne doit pas demander le téléphone : ses champs sont Pro, y ajouter le champ le ferait facturer au palier Enterprise.
- Après un changement de description d'outil, régénérer `tests/surface.json` (`python tests/test_surface.py --write`).
- Pas de CI GitHub pour les tests : la preuve est l'attestation `tests-complets` (voir CLAUDE.md).

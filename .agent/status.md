# État — rosetta-mcp

## Dernière feature assemblée : `rosetta-revue-securite`
- Revue de sécurité du code existant : dix défauts corrigés, chacun avec son test (SSRF `verbatim`, redirections comprises ; chemins `github`/`git` ; détail de `/health` ; rafraîchissement JWKS ; pages d'enrôlement échappées ; origine de l'enrôlement `quotas` ; sujet du retour OAuth ; fichiers d'identifiants en 0600 ; sujets distincts ; PDF borné). Chaque correctif a sa fiche (relu, menace, verdict) dans ARCHITECTURE.md › Security.
- Reste : rien d'ouvert. Limites écrites : rebond DNS de `verbatim` entre contrôle et requête ; bombe de décompression dans un flux pypdf ; fenêtre anonyme du catalogue (AD-doc-3).

## Avant : `rosetta-telephone-lieux`
- `search_places` (addon `maps`) rend `phone` pour chaque résultat : `internationalPhoneNumber` de Google, ou `None` (clé toujours présente). Décision : ARCHITECTURE.md › AD-telephone-1.
- Reste : rien pour cette feature.

## Pièges encore vrais
- `geocode` ne doit pas demander le téléphone : ses champs sont Pro, y ajouter le champ le ferait facturer au palier Enterprise.
- Après un changement de description d'outil, régénérer `tests/surface.json` (`python tests/test_surface.py --write`).
- Pas de CI GitHub pour les tests : la preuve est l'attestation `tests-complets` (voir CLAUDE.md).

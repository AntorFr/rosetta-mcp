# État — rosetta-mcp

## Dernière feature assemblée : `rosetta-revue-securite`
- Revue de sécurité du code existant : dix défauts corrigés, chacun avec son test (SSRF `verbatim`, chemins `github`/`git`, détail de `/health`, rafraîchissement JWKS, pages d'enrôlement échappées, origine de l'enrôlement `quotas`, sujet du retour OAuth, fichiers d'identifiants en 0600, sujets distincts, PDF borné). ARCHITECTURE.md › Security n'écrit encore que quatre surfaces (porte d'identité, requêtes sortantes, secrets et journaux, pages d'enrôlement) ; les correctifs d'origine de l'enrôlement quotas, de sujet du retour OAuth, de sujets distincts et de PDF borné n'y ont pas de fiche, faite avec les surfaces ouvertes (classes d'identité, flux d'enrôlement).
- Reste : les surfaces dont une entrée de la liste de sécurité attend Monsieur (classes d'identité, étanchéité entre personnes, flux OAuth d'enrôlement, entrées des outils) n'ont ni verdict ni section : les entrées sont dans la discussion de la fiche rosetta-revue-securite (messages « Liste de sécurité — »), elles attendent l'Operator (Monsieur) ; tant qu'elles sont ouvertes, la revue n'est pas complète. Limite connue du correctif `verbatim` : rebond DNS entre contrôle et requête non couvert.

## Avant : `rosetta-telephone-lieux`
- `search_places` (addon `maps`) rend `phone` pour chaque résultat : `internationalPhoneNumber` de Google, ou `None` (clé toujours présente). Décision : ARCHITECTURE.md › AD-telephone-1.
- Reste : rien pour cette feature.

## Pièges encore vrais
- `geocode` ne doit pas demander le téléphone : ses champs sont Pro, y ajouter le champ le ferait facturer au palier Enterprise.
- Après un changement de description d'outil, régénérer `tests/surface.json` (`python tests/test_surface.py --write`).
- Pas de CI GitHub pour les tests : la preuve est l'attestation `tests-complets` (voir CLAUDE.md).

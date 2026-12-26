# Rosetta — screens

Rosetta has **no application interface**: it is an HTTP service speaking MCP, plus a few
machine endpoints (`/health`, `/`, `/.well-known/oauth-protected-resource`). The only thing a
person sees is the **result page of a grant**, in the browser, served by the user-data addons.
The quality epic added none: the human gestures of its journeys are a file edit, a command or a pull request.
The gestures of the YouTube journeys are requests to an agent, except the one below (`docs/parcours.md`).

## Format

Web, phone and desktop, one card centred on the page; nothing to type, no script.

## Visual direction

The existing card shared by every addon (`enrol_page` in `addons/_common.py`): one glyph, the
service name in small capitals, a title of a few words, one or two sentences; system font, warm paper
background, dark variant following the browser. A new addon supplies its words, never a new style.

## Screens

| Screen | Reached from | Serves |
|---|---|---|
| **E-1** — Result of a YouTube grant | the return from Google's consent screen, opened by the address the agent gave (P-6) | saying which half is open, until when, or what to do again |

| Screen | Holder signed in to the house SSO | Agent or machine | Nobody signed in |
|---|---|---|---|
| E-1 | read the result of their own grant | no access: a browser page, holding no data | refused by the SSO in front; if reached anyway, "Accès refusé" |

A return started by another person is refused, with the same "Accès refusé" card (rule of the sibling addons).

### E-1 — Result of a YouTube grant

Mock-up: `docs/maquettes/accord-youtube.html`. The page shows no video title and no Google address.

| State | Title | Text |
|---|---|---|
| playlists granted | Playlists ouvertes | Vos playlists YouTube sont désormais accessibles à vos agents. Cette page peut être fermée. |
| history granted | Historique ouvert | Rosetta demandera votre historique chaque jour, jusqu'au *date*. Le premier relevé peut prendre plusieurs heures. Cette page peut être fermée. |
| duration "once" chosen | Durée à revoir | Google n'a ouvert l'accès que pour une fois. Recommencer et choisir « 180 jours ». — with the address to start again |
| refused or box left unticked | Accord non donné | Rien n'a été changé. Pour recommencer : — with the address |
| link expired or already used | Lien expiré | Ce lien n'est valable que dix minutes et une seule fois. Recommencer : — with the address |
| Google fails | Google n'a pas répondu comme prévu | Rien n'a été changé. Réessayer plus tard. — with Google's error code |
| addon not provisioned | Configuration absente | Le client Google de cet addon n'est pas installé : c'est à l'administrateur de le faire. |

Empty, loading and offline: not applicable — the page is a single answer of the server; before it, the browser shows Google's.

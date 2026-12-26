# Rosetta — screens

Rosetta has **no application interface**: it is an HTTP service speaking MCP, plus a few
machine endpoints (`/health`, `/`, `/.well-known/oauth-protected-resource`). What a
person sees are the **enrolment pages** of the user-data addons, in the browser: the result of a grant, and for `quotas`
a form to paste a token (`/quotas/enroll`).
The quality epic added none: the human gestures of its journeys are a file edit, a command or a pull request.
The holder's gestures of the YouTube journeys are requests to an agent, except the grant (`docs/parcours.md`). Its result page, E-1 below, is not built yet: there is no `youtube` addon.

## Format

Web, phone and desktop, one card centred on the page; nothing to type (the `quotas` form excepted), no script.

## Visual direction

The existing card shared by every addon (`enrol_page` in `addons/_common.py`): one glyph, the
service name in small capitals, a title of a few words, one or two sentences; system font, warm paper
background, dark variant following the browser. A new addon supplies its words, never a new style
(the `quotas` form is longer and styles its own fields).
References: the result cards of `google`, `withings` and `github`, which the holder has already met. Character: a
short note left by the house, calm and factual, that says it can be closed.
Usages: no account menu, no navigation, no theme switch; at most one link, "Recommencer".

## Screens

| Screen | Reached from | Serves |
|---|---|---|
| **E-1** — Result of a YouTube grant | the return from Google's consent screen, opened by the address the agent gave (P-6) | saying which half is open, until when, or what to do again |

| Screen | Holder signed in to the house SSO | Agent or machine | Nobody signed in |
|---|---|---|---|
| E-1 | read the result of their own grant | no access: a browser page, holding no data | refused by the SSO in front; if reached anyway, "Accès refusé" |

### E-1 — Result of a YouTube grant

Mock-up: `docs/maquettes/accord-youtube.html`. The page shows no video title and no Google address.

| State | Title | Text |
|---|---|---|
| playlists granted | Playlists ouvertes | Vos playlists YouTube sont désormais accessibles à vos agents. Cette page peut être fermée. |
| history granted | Historique ouvert | Rosetta demandera votre historique chaque jour, jusqu'au *date*. Le premier relevé peut prendre plusieurs heures. Cette page peut être fermée. |
| duration "once" chosen | Durée à revoir | Google n'a ouvert l'accès que pour une fois. Choisir « 180 jours » la prochaine fois. — then the link « Recommencer » |
| refused or box left unticked | Accord non donné | Rien n'a été changé. — then the link « Recommencer » |
| link expired or already used | Lien expiré | Ce lien n'est valable que dix minutes et une seule fois. — then the link « Recommencer » |
| Google fails | Google n'a pas répondu comme prévu | Rien n'a été changé. Réessayer plus tard. — with Google's error code |
| return started by another person | Accès refusé | Ce retour n'appartient pas à la personne connectée. |
| addon not provisioned | Configuration absente | Le client Google de cet addon n'est pas installé : c'est à l'administrateur de le faire. |

Empty, loading and offline: not applicable — the page is a single answer of the server; before it, the browser shows Google's.

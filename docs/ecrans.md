# Rosetta — screens

Rosetta has **no application interface**: it is an HTTP service speaking MCP, plus a few
machine endpoints (`/health`, `/`, `/.well-known/oauth-protected-resource`). What a
person sees are the **enrolment pages** of the user-data addons, in the browser: the result of a grant, and for `quotas`
a form to paste a token (`/quotas/enroll`).
The quality epic added none: the human gestures of its journeys are a file edit, a command or a pull request.
The holder's gestures of the YouTube journeys are requests to an agent, except the grant (`docs/parcours.md`). Its result page is E-1 below, for both halves. The trial's page (E-2, `/youtube/history`) is gone with the history half, its verdict given; the identifier is not used again.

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

| Screen | Holder signed in to the house SSO (the operator is one, for his own grant only) | Agent or machine | Nobody signed in |
|---|---|---|---|
| E-1 | read the result of their own grant | refused by the SSO in front, like nobody signed in; no tool gives the page | refused by the SSO in front; if reached anyway, "Accès refusé" |

### E-1 — Result of a YouTube grant

Mock-up: `docs/maquettes/accord-youtube.html`. The page shows no video title and no Google address.

| State | Title | Text |
|---|---|---|
| playlists granted | Playlists ouvertes | Vos playlists YouTube sont désormais accessibles à vos agents. Cette page peut être fermée. |
| history granted | Historique ouvert | Rosetta demandera votre historique chaque jour, jusqu'au *date*. Le premier relevé peut prendre plusieurs heures. Cette page peut être fermée. |
| duration "once" chosen | Durée à revoir | Google n'a ouvert l'accès que pour une fois. Choisir la durée la plus longue proposée la prochaine fois. — then the link « Recommencer » |
| refused or box left unticked | Accord non donné | Rien n'a été changé. Pour ouvrir l'accès, accepter sur la page de Google, en cochant la case si elle s'affiche. — then the link « Recommencer » |
| link expired or already used | Lien expiré | Ce lien n'est valable que dix minutes et une seule fois. — then the link « Recommencer » |
| Google fails | Google n'a pas répondu comme prévu | Rien n'a été changé. Réessayer plus tard. Code : *code*. |
| return started by another person | Accès refusé | Ce retour n'appartient pas à la personne connectée. |
| addon not provisioned | Configuration absente | Le client Google de la maison n'est pas installé : c'est à l'administrateur de le faire. |

How each state is reached, and what identifies it. "Half" is the one the `state` names before its ticket (AD-8), whatever the ticket says; « Recommencer » leads
to that half's starting address: `<ROSETTA_EXTERNAL_URL>/youtube/enroll` for the playlists, `<ROSETTA_EXTERNAL_URL>/youtube/history/enroll` for the history. Above the title the card always says « Rosetta · YouTube », the browser tab « rosetta — YouTube ».
*date* is written « 24 juin 2027 » (« 1er juillet 2027 »), in the house time zone. *code* is Google's own (« server_error »), or « HTTP 503 », « injoignable », « sans_jeton », « inconnu ».

| State | Name in the stub | Glyph | Reached when | HTTP |
|---|---|---|---|---|
| playlists granted | `playlists` | 🎞️ | Google gave the grant and the box is ticked | 200 |
| history granted | `historique` | 🗓️ | same, for the history, with a duration | 200 |
| duration "once" chosen | `duree` | ⏳ | history only: Google lists the access asked but gives no lasting token, or gives one without saying how long it lasts, which it says only for a duration (AD-historique-2); never `sans_jeton` for this half | 400 |
| refused or box left unticked | `refus` | ✋ | the person declined, or Google's answer does not list the access asked (box left unticked) | 400 |
| link expired or already used | `expire` | ⏳ | the return names a half but its ticket is absent, altered, over ten minutes old, already presented, or of another use (a return that names no known use gets `google`'s page, AD-connexion-1) | 400 |
| Google fails | `erreur` | 🛑 | Google returns another error (its code; when it has none that is made of 40 lower-case letters, digits or `_` at most: `HTTP <status>` if Google answered the hub, `inconnu` if the code came through the browser's return), does not answer (`injoignable`), or, for the playlists, lists the access asked but gives no lasting token (`sans_jeton`) | 502 |
| return started by another person | `autre` | 🚪 | the person signed in is not the one who started | 403 |
| addon not provisioned | `absente` | 🧩 | the client file is absent or unreadable, at the start or on return | 500 |

Whatever the state other than the first two, a grant given earlier is left as it was. Variant of « Accès refusé », when the starting address or the return is opened with nobody signed in (403, stub name `sans-sso`):
« Cette page passe par le SSO de la maison — pas par la porte de service. », the sentence `google` already uses.
The stub hub of `tests/` opens each one at `/bouchon/etats/<name>` (dates and codes invented); `refus`, `expire` and `erreur` are shown there for the playlists, `duree` for the history. The two states that only the history provokes, « Historique ouvert » and « Durée à revoir », are also
met by its journey on the stub: its consent page offers a duration (a year, 30 days) or « une seule fois ».

Extreme content: the only variable parts are a date and a code of 40 characters at most; the code wraps inside the card, which never scrolls sideways at 390 px. The stub hub shows it at `/bouchon/etats/erreur-longue`, with a 40-character code.
Empty, loading and offline: not applicable — the page is a single answer of the server; before it, the browser shows Google's.

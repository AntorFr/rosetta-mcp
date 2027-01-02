# Rosetta — screens

Rosetta has **no application interface**: it is an HTTP service speaking MCP, plus a few
machine endpoints (`/health`, `/`, `/.well-known/oauth-protected-resource`). What a
person sees are the **enrolment pages** of the user-data addons, in the browser: the result of a grant, and for `quotas`
a form to paste a token (`/quotas/enroll`).
The quality epic added none: the human gestures of its journeys are a file edit, a command or a pull request.
The holder's gestures of the YouTube journeys are requests to an agent, except the grant (`docs/parcours.md`). Its result page is E-1 below; its « Historique ouvert » state is seen on the stub hub only until the history half is built: meanwhile the history grant lands on E-2.

## Format

Web, phone and desktop, one card centred on the page; nothing to type (the `quotas` form excepted), no script.

## Visual direction

The existing card shared by every addon (`enrol_page` in `addons/_common.py`): one glyph, the
service name in small capitals, a title of a few words, one or two sentences; system font, warm paper
background, dark variant following the browser. A new addon supplies its words, never a new style
(the `quotas` form is longer and styles its own fields).
References: the result cards of `google`, `withings` and `github`, which the holder has already met. Character: a
short note left by the house, calm and factual, that says it can be closed.
Usages: no account menu, no navigation, no theme switch; at most one link, "Recommencer" (E-2: « Commencer l'essai » or « Recommencer l'essai »).

## Screens

| Screen | Reached from | Serves |
|---|---|---|
| **E-1** — Result of a YouTube grant | the return from Google's consent screen, opened by the address the agent gave (P-6) | saying which half is open, until when, or what to do again |
| **E-2** — The history trial (temporary) | `/youtube/history`, typed by the holder, and the return of the history grant (P-7) | starting the trial and reading where it stands, until the history tranche replaces it |

| Screen | Holder signed in to the house SSO (the operator is one, for his own grant only) | Agent or machine | Nobody signed in |
|---|---|---|---|
| E-1 | read the result of their own grant | refused by the SSO in front, like nobody signed in; no tool gives the page | refused by the SSO in front; if reached anyway, "Accès refusé" |
| E-2 | any holder, for their own account only: start, read | same as E-1 | same as E-1 |

### E-2 — The history trial (temporary)

The shared card (`enrol_page`), « Rosetta · YouTube » above the title, as built in the session of 2026-12-27 (AD-essai-7); no mock-up of its own: the card is E-1's, only the words
change. The history tranche removes it. Each state answers 200; opened with nobody signed in, it is E-1's `sans-sso` (403).

| State | Name in the stub | Glyph, title | Text, then link |
|---|---|---|---|
| no trial yet | `essai-aucun` | 🗓️ Essai de l'historique | Un essai dira si Google accepte d'ouvrir votre historique YouTube à Rosetta. Sur la page de Google, cocher l'historique et choisir une durée, pas « une seule fois ». — « Commencer l'essai » |
| export under way | `essai-cours` | ⏳ Export en préparation | Google prépare l'export depuis *HH:MM*. Cela peut prendre plusieurs heures. Cette page peut être fermée et rouverte plus tard, elle se relit toute seule toutes les cinq minutes. — (« depuis *HH:MM* » left out when the export followed was asked before the trial; no link) |
| access open | `essai-ouvert` | ✅ Accès ouvert | « Export prêt, au plus 45 min après la demande. » (« 2 h 05 » beyond an hour; « Export prêt, délai inconnu. » when Google gives no date), then the summary of AD-essai-5, one line each: « Format : … », « Enregistrements : …, dont … sans date lisible. », « Champs : … », « Champs inconnus : … », one line per combination (« 90 608 YouTube \| YouTube \| YouTube watch history \| – \| adresse watch \| « Watched » (vu, en) »: count, `header`, `products`, `activityControls`, `details`, kind of address, label, « – » for an empty value), « Visionnages estimés : … Le plus ancien : … » — no link. Archive without a summary: table below |
| access refused | `essai-refuse` | 🛑 Accès refusé par Google | « Mots de Google : … » — « Recommencer l'essai » |
| undecided | `essai-sans-verdict` | ❔ Sans verdict | « Mots de Google : … » when Google answered, then the sentence of the cause (table below) — « Recommencer l'essai » |

Both links lead to `<ROSETTA_EXTERNAL_URL>/youtube/history/enroll`. How each state is reached:

- `essai-aucun`: no trial is kept for the person signed in. Shown even without the client file: its link then leads to E-1 « Configuration absente ».
- `essai-cours`: Google took the request, or already holds an export of less than 24 hours, which is followed; still shown while Google does not answer, or without the client file.
- `essai-ouvert`: the export is complete, even if its archive cannot be read.
- `essai-refuse`: on the consent's return, Google's `error` is `invalid_scope`, `unauthorized_client`, `admin_policy_enforced` or `org_internal`; or, at the request or while following, one of these codes; or `PERMISSION_DENIED` at the request, for none of the causes below. A refusal met while the hub exchanges the consent's code is not one of them: it shows E-1 « Google fails » and no trial is written.
- `essai-sans-verdict`: any other failure at the request or while following.

| Cause of « Sans verdict » | Sentence |
|---|---|
| no answer at the request | Google n'a pas répondu à la demande d'export : recommencer plus tard. |
| API not enabled (`SERVICE_DISABLED`) | La « Data Portability API » n'est pas activée dans le projet Google : l'activer, puis recommencer. |
| scope missing (`ACCESS_TOKEN_SCOPE_INSUFFICIENT`) | L'accord ne porte pas sur l'historique : recommencer en cochant sa case. |
| grant gone (`invalid_grant`) | L'accord a été retiré ou a expiré : recommencer. |
| export of less than 24 hours whose number Google does not give | Un export a déjà été demandé depuis moins de 24 h : recommencer demain. |
| export failed after its retries, or cancelled | L'export a échoué ou a été annulé chez Google : recommencer après 24 h. |
| a number of unexpected shape | Google a rendu un numéro d'export d'une forme inattendue. |
| anything else | Google's words alone |

| Access open, archive without a full summary | Shown |
|---|---|
| not received from Google's storage | the delay, then « Archive non reçue (*reason*). », or « Archive non reçue (*reason*, HTTP *status*). »; *reason* is the operator's key: `none`, `address`, `host`, `redirect`, `refused`, `too_large` |
| received, its reading fails | the delay, then « Archive reçue, non lue (*kind of error*). »; *kind of error* is the name of the Python exception, such as `MemoryError`, never its message |
| received, not a readable activity archive (HTML, damaged, too large once expanded, unknown) | the delay, its sentence (below), then the summary's lines that exist, « Format : … » at least |
| its reading already stopped the hub once | « Export prêt. », then « Archive non lue : sa lecture a déjà été interrompue une fois. » |

The sentences: « Archive non lue en entier : elle dépasse la limite (200 Mio reçus, 512 Mio décompressés). », « Archive au format HTML, et non JSON : son activité n'est pas lue. »,
« Archive illisible : tronquée ou abîmée. », « Archive d'un type inconnu : ni ZIP ni JSON. », « Aucun fichier d'activité reconnu dans l'archive. »

Every other return of the history grant (declined, box unticked, "once", expired link, another person, client file absent, another error of Google) shows E-1 for the history, and no trial is written.
The stub's `essai-sans-verdict` shows the API not enabled.
Extreme content: a summary of some thirty lines makes the card taller and the page scrolls down; a long line or Google's 500 characters wrap inside the card, never sideways at 390 px (`essai-ouvert` carries such a summary, `essai-refuse` such words).
Loading: reading the archive can hold the page for some seconds, the browser shows its own wait. Offline: not applicable, one answer of the server.

### E-1 — Result of a YouTube grant

Mock-up: `docs/maquettes/accord-youtube.html`. The page shows no video title and no Google address.

| State | Title | Text |
|---|---|---|
| playlists granted | Playlists ouvertes | Vos playlists YouTube sont désormais accessibles à vos agents. Cette page peut être fermée. |
| history granted | Historique ouvert | Rosetta demandera votre historique chaque jour, jusqu'au *date*. Le premier relevé peut prendre plusieurs heures. Cette page peut être fermée. |
| duration "once" chosen | Durée à revoir | Google n'a ouvert l'accès que pour une fois. Choisir « 180 jours » la prochaine fois. — then the link « Recommencer » |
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
| history granted | `historique` | 🗓️ | same, for the history, with a duration; from the history tranche on — until then the grant lands on E-2 | 200 |
| duration "once" chosen | `duree` | ⏳ | history only: Google lists the access asked but gives no lasting token; never `sans_jeton` for this half | 400 |
| refused or box left unticked | `refus` | ✋ | the person declined, or Google's answer does not list the access asked (box left unticked) | 400 |
| link expired or already used | `expire` | ⏳ | the return names a half but its ticket is absent, altered, over ten minutes old, already presented, or of another use (a return that names no known use gets `google`'s page, AD-connexion-1) | 400 |
| Google fails | `erreur` | 🛑 | Google returns another error, except for the history the four that are its refusal of the application (E-2, `essai-refuse`) (its code; when it has none that is made of 40 lower-case letters, digits or `_` at most: `HTTP <status>` if Google answered the hub, `inconnu` if the code came through the browser's return), does not answer (`injoignable`), or, for the playlists, lists the access asked but gives no lasting token (`sans_jeton`) | 502 |
| return started by another person | `autre` | 🚪 | the person signed in is not the one who started | 403 |
| addon not provisioned | `absente` | 🧩 | the client file is absent or unreadable, at the start or on return | 500 |

Whatever the state other than the first two, a grant given earlier is left as it was. Variant of « Accès refusé », when the starting address or the return is opened with nobody signed in (403, stub name `sans-sso`):
« Cette page passe par le SSO de la maison — pas par la porte de service. », the sentence `google` already uses.
The stub hub of `tests/` opens each one at `/bouchon/etats/<name>` (dates and codes invented); `refus`, `expire` and `erreur` are shown there for the playlists, `duree` for the history. Slice `rosetta-youtube-playlists` builds the page and all its states; the
two that only the history provokes are met for real with its grant: « Durée à revoir » since the trial on the hub, « Historique ouvert » with `rosetta-youtube-historique`.

Extreme content: the only variable parts are a date and a code of 40 characters at most; the code wraps inside the card, which never scrolls sideways at 390 px. The stub hub shows it at `/bouchon/etats/erreur-longue`, with a 40-character code.
Empty, loading and offline: not applicable — the page is a single answer of the server; before it, the browser shows Google's.

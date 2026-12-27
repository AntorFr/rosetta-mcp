# Rosetta — who it serves, needs, journeys

> Scope: two parts. The first (B-1 to B-9, P-1 to P-4) records the needs and journeys of the
> quality epic, done at v0.29.0–0.30.0: it is history, not a description of current behaviour
> (for that: `README.md`, `docs/addons.md`). The second, *YouTube* (B-10 to B-19, P-5 to P-9), at
> the end of the page, describes the `youtube` addon.
> `docs/recommandations.md`, cited below, was written by the recommendations slice (R-1 to R-11).

Rosetta is a modular MCP hub (see `ARCHITECTURE.md`). The first part of this document covers the
**quality epic** `rosetta-qualite`: bringing the repository to the SDLC chain
standard **without any functional change**. Product behaviour is described in
`README.md` and `docs/addons.md`; it is not redesigned here.

## For whom

| Role | Circumstance |
|---|---|
| **Chain pod** (dev, review, verify…) | Takes a feature on Rosetta overnight, with nothing but this repository: no conversation, no operator. |
| **Operator** (Monsieur) | Deploys the image on the home cluster, rotates keys, reads `/health`, decides on improvements. |
| **Agent client** | Calls addon tools over MCP with a Bearer token. Must see **no difference** after this epic. |

## Needs

- **B-1** — A pod can learn what the system is, how it is organised and why, from
  the repository alone: `ARCHITECTURE.md` (organs, decisions `AD-n`, rejected options,
  security, deployment) exists and matches the code.
- **B-2** — `README.md` is true: every addon is listed, the configuration table lists
  every environment variable the code reads, and no statement contradicts the code
  (e.g. "no volume" while four addons persist under `/data`).
- **B-3** — A per-addon reference (`docs/addons.md`: tools, required env, identity
  mode, state file locations) and a data reference (`docs/donnees.md`) exist.
- **B-4** — `.agent/status.md` (a 1000-line logbook) is replaced by durable docs:
  lasting decisions move to `ARCHITECTURE.md`, the rest stays in git history.
- **B-5** — The code is cleaned **behaviour-preservingly**: helpers duplicated across
  addons are shared from `_common.py`, swallowed exceptions are justified or logged,
  lint is clean, the longest functions are split where it clarifies.
- **B-6** — Tests prove it: every addon has a dedicated test file (at v0.29.0 `transit` had none; it has one now),
  the tool surface (names and input schemas) is pinned by a characterisation test, and
  coverage is measured.
- **B-7** — The proof of test is the `tests-complets` attestation of a commit (lint and tests
  with coverage, played by `attester`, AD-preuve-1); no GitHub job plays them, and the image
  is only built from a `v*` tag whose commit carries the attestation.
- **B-8** — Improvements that would change behaviour or deployment are not done but
  written in `docs/recommandations.md`, each with options and a recommendation, for
  the operator to arbitrate.
- **B-9** — **Invariant**: no functional change. Existing tests pass with their assertions unchanged (tests
  may be *added*; none is weakened or deleted), tool names/schemas, HTTP routes, env
  variable names and defaults, and the image entrypoint are unchanged.
  *Exception, `rosetta-dependances` (2026-12-11)*: the one assertion of `tests/test_recommandations.py`
  that requires R-3 to be `open` is changed to admit `accepted` (the operator accepted option B). The
  enrolment ticket of google and withings is re-encoded (criterion 7, an old ticket may be refused): the
  assertions that pin the old ticket format — `tests/test_state_signe.py`, and in
  `tests/test_nettoyage_ensemble.py` `test_state_google_withings_expiry_sub_sig_digest_complet` and
  `test_state_ancien_format_litteral_accepte` — change to the new format; no other assertion changes.

## Journeys

- **P-1 — A pod takes a feature on Rosetta** (B-1, B-2, B-3, B-6, B-7). Reads
  `README.md` → `ARCHITECTURE.md` → `docs/addons.md` for the addon at stake; writes the
  addon change and its test; runs lint and tests with the documented commands; opens a
  PR; the verdict is the attestation of the branch head, not a CI job.
- **P-2 — The operator reviews quality and decides** (B-8, B-9). Reads the epic's
  result and `docs/recommandations.md`, then arbitrates each recommendation
  (accept → a future feature, reject → recorded in the same file with its reason).
- **P-4 — A pod cleans a piece of Rosetta without changing it** (B-4, B-5, B-6, B-9).
  Picks one task (retire `.agent/status.md`; extract one family of duplicated helpers;
  add the missing `transit` tests); runs the characterisation test and the suite
  before and after; the diff changes no tool surface and no test assertion.
- **P-3 — An agent client calls a tool** (B-9). Nothing changes, including for the stored credentials of enrolled users
  (`docs/donnees.md`: the four stores are read and written exactly as before, the
  operator still reads `/health` and rotates keys the same way): this journey is the
  regression guard, proven by the schema snapshot and the unchanged test suite.

## Out of scope

- Any new addon, any functional evolution, any change of default value or of a tool
  contract (these go to `docs/recommandations.md`).
- The `vin-lwin` branch (unmerged vin/LWIN addon, `d0646c8`): left aside, to be taken as
  a separate feature.
- Deployment manifests in `AntorFr/k8s-home-lab` (`clusters/tantive/home/mcp/`):
  reserved to the operator; deployment-side findings go to the recommendations.
- Type-checking with mypy: recommended, not imposed (see AD-6).

# YouTube — find what I watched, keep my playlists

The `youtube` addon works on the caller's own YouTube account, like `google` does on a mailbox.
Built: the playlists half (P-9, and P-6 steps 1 to 3 for the playlists) and the trial command of P-7. The history half is not
built yet.
It has two independent halves: **playlists** (YouTube Data API v3) and **watch history** (the
official activity export, Data Portability API). Each half works when the other is not
granted, expired or refused by Google.

Vocabulary: a **grant** is the permission a person gives once in the browser for one half; a
**view** is one video watched at one instant; an **export** is the archive Google prepares; the
**trial** is the one-off real test of the history access.

## For whom (YouTube)

| Role | Circumstance |
|---|---|
| **Holder** (Monsieur, or a family member with an account) | Talks to an agent, from the phone or the desk: "the video on hulls I watched yesterday, put it in *Voile*". Gives the two grants in a browser. |
| **Agent client** | Calls the tools with the holder's identity. Never sees a Google credential. |
| **Operator** (Monsieur) | Prepares the Google project, runs the trial, places the OAuth client file, opens the gateway door. |

## Needs (YouTube)

- **B-10** — When the holder asks the agent for their playlists or for the content of one, Rosetta returns
  every playlist of the account (title, visibility, number of videos) or every video of
  that playlist in order, and says how to get the rest when the list is cut.
- **B-11** — When the holder asks the agent to create a playlist, Rosetta creates it on their account,
  **private** unless they ask for another visibility.
- **B-12** — When the holder asks the agent to add a video to a playlist, or to remove one, Rosetta does it and
  returns the resulting state; if the video is already there, then Rosetta adds nothing and says so.
  If the target is "Watch later", then Rosetta answers that YouTube closes that list to applications.
- **B-13** — When the holder asks the agent to look for a video on YouTube, Rosetta returns matching videos, each
  with its title, channel and an address the `verbatim` addon accepts.
- **B-14** — When a half is used without its grant, Rosetta answers with the address to open, and what to
  choose there; once granted, the half works with no further gesture until Google ends the grant.
- **B-15** — While the history grant is valid, Rosetta asks Google for a new export every day
  without anyone calling, and keeps the views of each holder; the first export brings the past Google still holds.
- **B-16** — When the holder asks the agent what they watched (words of the title or channel, a period given by a start date, an end date or both, or words and period together),
  Rosetta returns the matching views, newest first, each with its instant and title, and, unless Google gives none (withdrawn video),
  its channel and an address `verbatim` accepts, and always says up to which instant the history is known.
- **B-17** — While the history grant has 14 days or less left, every history answer says the date it ends and the address
  to renew it; if it has ended, then the views already kept stay searchable and the answer says that
  nothing newer is being collected.
- **B-18** — Rosetta never lets one holder's views be read by another identity, a machine
  included, and writes no title, channel, or archive address in a log or in `/health`.
- **B-19** — When the operator runs the trial with their own account, it says whether Google opens the
  history export to this private application, after how long the archive comes, and which shape it has,
  without printing any view. The history half is built only after a successful trial.

## Journeys (YouTube)

### P-5 — Find yesterday's video, keep it, read it (the holder, on the phone, the next evening)
Needs: B-10, B-12, B-16, B-17, B-18.
1. He asks his agent: "the video on hull shapes I watched yesterday". The **agent** searches the history.
2. The agent answers with the title, the channel and the time of the view.
3. He says "put it in *Voile*". The **agent** lists the playlists, finds the one named, adds the video.
4. He asks what it says about foils. The **agent** passes the address to `verbatim`, which returns the subtitles.

**High point**: step 2, the right video from a vague memory.
**Failure**: the video was watched this morning and the last export stops last night → nothing
matches, and the answer says up to when the history is known; the agent says so instead of "you never watched it".

### P-6 — Give the grants, then renew (the holder, once, then at most every 180 days)
Needs: B-14, B-15, B-17.
1. The agent's first attempt returns an address and, for the history, the instruction "choose 180 days". He opens it in a browser behind the house SSO.
2. Google shows its own consent screen; he accepts.
3. He lands on the result page (**E-1**), which says which half is open, and until when for the history.
4. Within 14 days of the end, the agent's history answers carry the date and the address; he does steps 1 to 3 again.

For the playlists there is no duration to choose: he picks the Google account, and the channel if he has several, whose playlists he wants. The grant lasts until he withdraws it at Google;
the next request to the agent then returns the address again.

**Failure**: he picks "once" instead of a duration, or refuses → E-1 says what to do again, and a grant given earlier is left as it was.

### P-7 — The trial (the operator, at his desk, before the history half is built)
Needs: B-19.
1. In the Google console he opens the project of the `google` addon (AD-9), enables the two APIs, checks that the consent screen is "in production" and creates an OAuth client of type "Web application" with its three return addresses (AD-9) (steps listed in `README.md`).
2. On his workstation he runs the trial command of the repository; it opens Google's consent screen, he accepts for 30 days.
   Google may first warn that the application is not verified: he goes on through "Advanced". The browser then says to go back to the terminal (AD-essai-2).
3. The command asks for an export, waits, reads it in memory and prints its verdict: access open or refused (with Google's words), delay, format, fields and labels, estimated number of views and oldest date (AD-14). No title, nothing kept.
4. He gives the verdict to the chain. Open: the history half is built on the observed shape. Refused: he decides on the fallback (AD-15).

**Failures**: the command is cut, or the workstation goes to sleep → on waking it goes on; if it was stopped, he runs again the command it printed, with the export's number, and accepts again (AD-essai-3).
Google shows a refusal on its own page and does not come back → the command stops by itself after 15 minutes; the words on that page are the verdict he reports.
The command ends "without verdict" → it says what to do; this is not a refusal, the history half stays open (AD-essai-4).

This gesture is a command, not a screen: it is the operator's, done once.

### P-8 — Put it in service (the operator, once)
Needs: B-14.
1. In the Google console, he creates the OAuth client and enables YouTube Data API v3 (`README.md`, "YouTube: the
   playlists"), then places the client file on the volume.
2. He opens, in the deployment repository, the gateway door of the addon and its browser routes, which must sit behind the SSO.
3. He follows P-6. `/health` shows `youtube` as `ok` even without the client file: it is E-1 (« Configuration absente ») or a
   tool answering « non provisionné » that says the file is missing or unreadable.

The image that carries the addon is already running by then: it follows the release by itself (`ARCHITECTURE.md`, "Deployment, security and stub of `youtube`").
These gestures are console settings and files, not screens of Rosetta. **Failure**: the client file is missing → every tool answers "not provisioned", the rest of the hub is unaffected.

### P-9 — Tidy the playlists (the holder, on a Sunday, through the agent)
Needs: B-10, B-11, B-12, B-13.
1. "What is in *À trier*?" The **agent** lists the content.
2. "Make a list *Cuisine* and move the three recipes there." The **agent** creates it, adds the three, then removes them from the first.
3. "Find that sourdough video by the baker from Nantes and add it." The **agent** searches YouTube, proposes, and adds the one he picks.

**Failures**: the daily allowance Google gives the application is spent → the answer says so and at what hour it comes back; what was already moved stays, and the agent names it from the answers it had. The searches have their own allowance: when it is spent, the lists still work.
"Put it in *À regarder plus tard*" → the answer says that YouTube closes this list to applications; the agent offers another one.
The recipe is twice in *À trier* → nothing is removed, the answer gives both entries with their place; he says which one.
His Google account has no YouTube channel → the answer says to open one on youtube.com; giving the grant again would change nothing.

Every gesture of the holder goes through the agent, except the grant (E-1): there is no page to
browse playlists or history; YouTube already has one.

## Out of scope (YouTube)

- Subtitles: `verbatim` already does them; the addon only returns addresses it accepts.
- "Watch later": closed by the YouTube API to every application.
- Browser cookies and `yt-dlp` for the history: a risk for the account.
- Deleting or renaming a playlist, reordering it: not asked; done in YouTube.
- Searches typed, subscriptions, likes, comments, ads and YouTube Music listening: present in the same export, not kept.
- History of the current day: an export at most once per 24 hours; up to a day late is accepted by the operator.
- Importing a Google Takeout file: decided only if the trial fails (AD-15).
- A limit on how long views are kept, or a tool to erase them: everything is kept (`docs/donnees.md`).
- Statistics or recommendations drawn from the history: not asked.
- A message pushed when the grant nears its end: Rosetta only answers calls; the answers say it (B-17).

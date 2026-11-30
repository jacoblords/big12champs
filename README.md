# Title Paths

Pick a Big 12, SEC, ACC, Big Ten or Pac-12 team and see its likeliest path to the conference championship game:
which results it needs, who to root for, and how the official tiebreakers settle the standings.
The Big 12 page is the site root, the SEC's is `/sec/`, the ACC's `/acc/`, the Big Ten's `/big10/` and the Pac-12's `/pac12/`; the header links them with each
conference's ESPN logo, and Monster Energy's claw in front of the Big 12 (its title sponsor
since July 2026; [`monster-claw.png`](monster-claw.png) is cropped from the public-domain logo on Wikimedia Commons).

Live at **https://titlepaths.com** (GitHub Pages with a custom domain; the old
`jacoblords.github.io/big12champs` address redirects there). DNS is four A records for the
bare domain pointing at GitHub Pages (185.199.108-111.153) and a `www` CNAME to
`jacoblords.github.io`.

- **Odds:** [`exact.js`](exact.js) enumerates every possible finish of the remaining games
  (2^24 = 16.8 million with three weeks left, about 40 seconds), weights each by ESPN's
  Matchup Predictor win probabilities, and sorts each by the league's tiebreaking procedures
  ([Big 12 PDF](https://s3.amazonaws.com/big12sports.com/documents/2025/11/4/Big_12_Football_2024_Tiebreaker_Policy.pdf),
  [SEC](https://www.secsports.com/news/2024/08/sec-announces-football-tie-breaking-process),
  [ACC PDF](https://s3.amazonaws.com/sidearm.sites/acc.sidearmsports.com/documents/2026/7/15/ACC_Football_Tiebreaker_Policy_Jully_2026.pdf),
  [Big Ten](https://bigten.org/sports/2026/11/10/FB_1110261447.aspx),
  [Pac-12](https://pac-12.com/news/2026/9/3/pac-12-announces-commercial-and-operational-updates-ahead-of-its-2026-football-season-kickoff.aspx)).
  The odds are exact for those inputs, and "clinched", "eliminated", "win out and they're
  in" and "must" are only shown when proven over every finish.
- **Paths:** a team's path is the likeliest set of results that *guarantees* it a title-game
  spot however the other games go, and it shows only those games. The probability of a set is
  the product of ESPN's odds for its results, so every game in the likeliest one is needed.
  `exact.js` finds it from the full enumeration by branch and bound (`guaranteedPath`), inside
  the same time budget. With what-ifs set, or too many games left for exact odds, the page finds
  it from its simulations instead (`guaranteedPathSim` in the engine: the likeliest set that
  rules out every simulated finish where the team misses, re-checked with 20,000 simulations
  with those results forced). Below 0.5% odds the simulations rarely reach a team's winning
  finishes, so the page falls back to the likeliest single finish it found. Tested against
  brute force over every partial set of results, and against the exact answers.
- **Time budget:** each extra unplayed game doubles the work, so `exact.js` times a sample
  of finishes first and skips if the whole run would take more than 80% of
  `EXACT_BUDGET_SECONDS` (180 in the workflow); a run that still overruns stops at the
  budget. Skipped runs fall back to a 40,000-run simulation and the page footer says why.
  In practice that means about 25 or fewer games left (the last three weeks) get exact
  odds and the rest of the season gets simulation, with no change needed between seasons.
  The page's what-ifs always use simulation.
- **Limits:** the odds are only as good as ESPN's predictions, and games are treated as
  independent. Adding correlated team strength moved the 2026-11-09 odds by about a point at
  most.
- **Engine:** [`engine.js`](engine.js). One set of steps; `RULES` says which each league
  uses and how it names them. Where the SEC's
  [official procedure](https://storage.googleapis.com/secsports-prod/upload/2024/10/29/f6fc7cd9-3031-4357-8754-80bfa4b9c4c0.pdf)
  differs from the Big 12's: no total-wins step (so non-conference games are left out
  entirely); with no round robin, a team that lost to every other tied team is eliminated; in
  the standings walk, a tied group of opponents is ordered by head-to-head before being combined;
  step 5 is a capped relative scoring margin computed from real scores; and after a tie of three
  or more for first, the two teams that got in are seeded with the two-team steps. Run against final results it reproduces the Big 12's 2024 (ASU, then
  Iowa State out of a four-way tie via strength of schedule) and 2025, and the SEC's 2024 and
  2025 (Alabama and Georgia out of a four-way tie at 7-1, Alabama #1 on head-to-head).
- **The ACC** rewrote its procedure for 2026, so `RULES.acc.before` keeps the 2024-25 one
  (the SEC's switches, SportSource rating, no re-seeding) and the season picks. The
  [2026 policy](https://s3.amazonaws.com/sidearm.sites/acc.sidearmsports.com/documents/2026/7/15/ACC_Football_Tiebreaker_Policy_Jully_2026.pdf)
  has three steps: head-to-head, SportSource's private Team Success Ranking (FPI stands in, and
  it decides most ties), and a draw. Teams play eight or nine conference games, so a team with
  the same wins or the same losses as the leaders on a different schedule length counts as
  tied, and ties are worked "downward" (the `redefine` switch, following the ACC's own
  examples as given to On3). It reproduces the 2024 and 2025 title games under the old rules.
- **The Big Ten** (18 teams, nine conference games each) uses its 2024 procedure, the latest
  it has published: the SEC's steps with SportSource's private Team Rating Score (FPI stands
  in), the two teams who get in seeded with the two-team steps, but nobody dropped for losing
  to all the other tied teams and tied opponents in the walk counted together. One rule is its
  own (`cutContinues`): when a step drops some teams from a tie of three or more and three or
  more are still level, they go on to the next step instead of starting over. It reproduces the
  2024 and 2025 title games and all seventeen scenarios the conference published for them.
  With 27 conference games left (Nov. 10, 2026) it is past the exact-odds budget and the page
  simulates; exact odds return once two weeks remain.
- **The Pac-12** (rebuilt for 2026: Boise State, Colorado State, Fresno State, Oregon State, San
  Diego State, Texas State, Utah State, Washington State) plays a seven-game round robin, weeks 5
  to 12. Week 13's "flex" games pair two of its teams and ESPN flags them as conference games, but
  they don't count in the standings, so `LEAGUES.pac12.lastConfWeek` (12) leaves them out. Its
  three-team steps are the Big 12's minus total wins, with SportSource's Team Rating Score (FPI
  stands in), nobody dropped for losing to all the others, tied opponents in the walk counted
  together, and seeds in the order they come out. Its two-team list leaves head-to-head out for a
  tie for second; the site uses it, as the conference does: all nine statements in its own Nov. 11,
  2026 scenarios hold with it, and six fail without it. In a round robin, common opponents and strength of schedule
  can never split a tie that head-to-head didn't, so the walk or the rating decides the rest. No
  past seasons exist to replay; the tests check each clause and reporters' November 2026 scenarios
  over every finish. With 8 games left it is the smallest enumeration (256 finishes).
- **Gameday:** each league has a gameday page (`/gameday/`, `/sec/gameday/`, …). A Paths |
  Gameday switch in the top bar moves between a league's two views during a regular-season
  week (ESPN's calendar, Monday to Monday), with a live marker on Gameday while one of its
  games is under way; league links keep the view. It is the
  same template with `GAMEDAY` set by `fetch_data.py`, with its own copy of the page data one
  folder down. It opens on this week; a strip of week numbers shows any other week with league
  games, kept in the link (`#week=10`). A week ahead shows the odds as they stand and what each
  result would do to them. A past week shows its results, the game whose result moved the race
  most ("Biggest swing"), and its odds at the start and end of the week, from `data.weekStarts`
  (every week's starting odds, kept by the fetcher from week 11 of 2026 on; earlier weeks show
  just their games). Two sections:
  - *The race:* every team's title-game odds now, highest first, with the week's starting odds
    and the change. Picking a team reorders the games: its own first, then the games that move
    its odds by a point or more or settle its fate (biggest swing first, its row highlighted, added when below a
    card's top five), then the rest dimmed in kickoff order. The cards slide to their new places
    (not with reduced motion). On phones, where the slate scrolls sideways, it jumps back to its
    first card with snapping paused and the cards fade in instead: sliding them moved snap areas
    mid-snap, and the browser could re-snap a few cards in, onto dimmed games. The starting odds are `data.baseline`: the odds
    already published when the fetcher first runs in a new week, kept until the next week.
  - *The games:* kickoff, TV, ESPN's line and venue, and ESPN's win odds, plus how each result
    would move every team's title-game odds (the same exact or simulated splits as the rooting
    guide), for each team a result moves by a point or more, or clinches or knocks out however
    small the move (99.6% to 100% counts; on simulated odds, reaching within half a point of
    either end does, since a sample can't prove a clinch). The game moving the most is marked "Biggest stakes". A finished game keeps what its result did: a line
    under its chart with each team it moved by a point or more ("BYU ▲11 · HOU ▼20"), or clinched
    or knocked out by less ("UTAH clinched"; exact odds only), measured when
    it went final as the odds given that result minus the odds just before, from the data published
    before it, so games ending together don't blur; a ticker when the line doesn't fit. It also keeps
    its last spread and over/under, which ESPN drops at kickoff. Games that finished before this
    existed were filled in from earlier deploys' Pages artifacts through
    [`moves-backfill.json`](moves-backfill.json), applied once by the fetcher. Once a game kicks off, its card
    shows ESPN's clock, score and in-game win-probability chart; hover or drag along the chart for
    the game clock, both teams' odds and the score at that moment. Links go to ESPN Gamecast,
    r/CFB and X; nothing is embedded. r/CFB's game threads are posted by u/CFB_Referee as
    "[Game Thread] BYU @ Utah (12:00 PM ET)", with full school names where ESPN's short names
    abbreviate, so the link searches that account's posts for "Game Thread" AND the title words
    both names share (dropping "St"/"State"), newest first. Reddit ignores the time limit on such
    a query, so the link shows only from two hours before kickoff, once the newest match is this
    year's thread rather than last year's.

  Results and odds update with the 15-minute fetch on game days, and an open page follows
  along: it revalidates `page-data.json` every minute while it is on screen (not in a hidden tab,
  and at once on coming back) and, when a new build is published, redraws in place with the
  followed team, the slate's scroll and keyboard focus kept. Scores, clocks and win-probability
  charts of games under way refresh every 30 seconds from the live-scores worker
  ([`trigger/`](trigger/README.md)), which keeps one shared copy per game, so ESPN is asked once
  per game per 30 seconds however many people are watching. When the worker sees a game go final
  it starts the update workflow, so the result and the odds land a minute or two later.
- **Title weekend:** every league's championship game on one page, `/title-weekend/`, built by
  [`title_weekend.py`](title_weekend.py) from the five leagues' `data.json` after their steps (no
  ESPN calls of its own) into the template [`title.html`](title.html). Each game is a poster in its
  two teams' colors (the first team takes its alternate color when the two are too alike, and a very
  light one is darkened so white type reads): the conference's logo and the game's own name
  ("Edward Jones Big 12 Championship"), kickoff, TV, the line, ESPN's win odds, and once it kicks off
  its live score and win-probability chart, refreshed from the live-scores worker as on the gameday
  pages. Below it, a tale of the tape from each team's finished games (records, scoring, wins over
  the CFP Top 25, FPI, CFP rank, the better of each pair marked), the last five results, their
  regular-season meeting if they had one, common opponents, and ESPN's season leaders. The seeds
  show once the exact odds settle them; a matchup still to be set lists the teams still in the
  running, linked to their paths. As games go final the winner is crowned on its card and in a
  champions row up top. Each gameday page's week strip ends in a Title games button to the league's
  game there, in place of the title games' own week, once ESPN lists the game.

  The fetcher keeps each league's title game in `data.title`, apart from `data.games`, so it never
  counts in the standings or the odds. It is read from ESPN's FBS scoreboard (group 80), since a game
  whose teams are TBD isn't listed under its conference, from the start of the last regular-season
  week until it is final: once a day for the kickoff, TV and line; every run while its teams are TBD
  after the league's last game; and every run from kickoff + 3h until final. Its prediction, live
  chart and result follow the games' rules, and `live-ids.json` lists it while it can be under way.
- **CFP rankings:** the committee's latest Top 25 (ESPN's `rankings`, the `cfp` entry, not the AP
  poll) goes in `data.cfp` by ESPN team id, and the page puts the rank before a ranked team's
  name: picker, team header, path, standings, rooting guide, and gameday's race and game cards
  (opponents from outside the league too). Before the committee's first ranking there are none.
- **Adding a league:** see [docs/adding-a-league.md](docs/adding-a-league.md): the rules
  research, the tests to write first, and the places a league is wired in.
  `tools/final_fixture.py <league> <season>` builds a finished-season test fixture.
- **Page:** [`app.html`](app.html), a template; `fetch_data.py` inlines the engine.
- **Game cards and charts:** [cfb-kit's shared UI](https://github.com/jacoblords/cfb-kit/tree/main/ui),
  which Gameday Stakes draws too: a git submodule at `vendor/cfb-kit`, pinned to a release tag,
  inlined into each page by `with_cfbui()` in `fetch_data.py` the way the engine is. The gameday
  card fills its slots (the "Biggest stakes" tag, the line and venue, what the result did, the
  stakes table), and the title weekend posters use its chart with the home team on top when
  listed first. Run `git submodule update --init` after cloning. To take a newer cfb-kit,
  check out its tag in `vendor/cfb-kit` and commit the new pin in its own PR. Once every conference game is final it shows
  final standings: each team's seed or "Out" and how the tiebreakers decided it, with no odds,
  paths or rooting guide.

## Data and caching

Visitors never call ESPN: the data is fetched on a schedule, and live scores come through one shared worker. A GitHub Action runs every 15 minutes Thursday through Sunday
(UTC) and every 30 minutes Monday to Wednesday, started by a Cloudflare Worker
([`trigger/`](trigger/README.md)) because GitHub's own schedule fired only every few hours;
an hourly GitHub schedule stays on as a backup. It starts
from the `data.json` currently published on Pages and calls ESPN only for what can have
changed. (`data.json` keeps every logo inlined so the next run has them; the page itself loads
`page-data.json`, the same data with team logos moved to content-named files under `logos/`.)
A game that isn't final yet is simply asked about again on the next run:

| Data | When it is fetched | Calls |
|---|---|---|
| Results | a game is past kickoff + 3h and not final yet (that week's scoreboard) | 1 per week |
| Schedule, TV, lines | weeks with unplayed games, once a day (kickoff times move), and once more when `SCHEDULE_FIELDS` changes | ≤ 3 |
| FPI | every 6 hours, until it has run once after the last regular-season game (then frozen: the tiebreak uses it as of that weekend) | 1 |
| Predictions | when ESPN's FPI run changes, or a game has none yet | 1 per unplayed game |
| Win probability, live score | this week's games from kickoff until ESPN calls them final, every run; a game ESPN calls final has its week's scoreboard read in the same run, so its result lands then instead of at kickoff + 3h; if the scoreboard hasn't caught up yet (it can lag the game summary by minutes), the result is taken from the summary's final score | 1 per game under way |
| Title game | from the last regular-season week until final: daily, every run while TBD after the league's last game, and every run from kickoff + 3h; its prediction and live chart as for the games | 1 |
| CFP rankings | every 6 hours, until the season is over and the selection-day ranking is in | 1 |
| Teams, logos, calendar | once | ~34 |

A cold start is about 75 calls. Most scheduled runs make none and deploy nothing. On a
game day it's about one scoreboard call per run while games are finishing, and at most
four Pages deploys an hour, well under GitHub's soft limit of 10. Public repos have
unlimited Actions minutes.
Requests run at most 4 at a time and back off on 429/5xx. ESPN's API is undocumented and
public; it publishes no rate limits and sends `Cache-Control: max-age=1`, so caching is ours.

## Data history and restoring

The published `data.json` files are the only copy of what ESPN can't give again: each finished
game's `moved` odds and last line, the week's starting odds, FPI as of each run. So after every
deploy the workflow's `archive` job commits all five to the `data-history` branch
([`archive.py`](archive.py)): `<league>/data.json` one key per line, with its logos left out
(`fetch_data.py` fetches them again after a restore) so a deploy adds a few KB, and `odds.jsonl`, a line per league each time its
title-game odds change, for trending a team across the season. Each deploy's Pages artifact is
also kept 90 days as a second copy.

The team page charts that trend. Before each deploy the update job reads `odds.jsonl` from
`data-history`, adds the odds it's about to publish (the archive job records them only after the
deploy), and writes each league's `trend.json` beside its `data.json` (`archive.py trend`). Each
file is one league only, a few KB by season's end: a time for every change, each team's odds in
tenths of a point, and no team that was at 0 throughout. The week's starting odds (`baseline`) go
first when they're older than the log, and any stretch nothing covers is marked unrecorded and drawn
dashed.

The log began on 2026-11-15, partway through week 11. [`odds-backfill.jsonl`](odds-backfill.jsonl)
covers the time before that, back to week 11's starting odds.
[`tools/odds_backfill.py`](tools/odds_backfill.py) rebuilt it once, by applying each game's
recorded `moved` odds in the order ESPN says the games ended. Each step agrees with the previous
one to within half a point (2.5 for the simulated Big Ten). Weeks 1–10 kept no odds at all.

To undo a bad deploy, find the last good commit on `data-history` and run the workflow by hand
with that commit in **restore**: every league starts from that copy instead of the published one
and is redeployed. Or locally:

```bash
git fetch origin data-history && mkdir -p /tmp/h && git archive <commit> | tar -x -C /tmp/h
python3 archive.py restore /tmp/h restored      # restored/<league path>/data.json, as published
```

## Tests and CI

```bash
node --test tests/*.test.js                 # engine rules, exact solver, page rendering
python3 -m unittest discover -s tests       # fetcher caching rules against a fake ESPN
```

- `tests/sec.test.js`: the SEC's 2024 and 2025 title games, published final-week scenarios,
  and the worked examples in the SEC's official procedure.
- `tests/sec-scenarios.test.js`: SEC scenarios from CBS, SDS and FanSided in November 2024 and
  2025, replayed over every finish. Where an article overlooked a combination, the exception is
  pinned with the step that decides it.
- `tests/acc.test.js`: the ACC's 2024 and 2025 title games, the 2026 procedure (the ACC's own
  worked examples, given to On3, and every clause of the policy), and where it differs from
  the Big 12 and SEC.
- `tests/acc-scenarios.test.js`: the ACC's own 2025 final-week scenarios (every combination,
  including those that hinge on the SportSource ranking) and press scenarios from November
  2024 and 2025, replayed over every finish, with two SI paths that miss a step pinned.
- `tests/big10.test.js`: the Big Ten's 2024 and 2025 title games, and each place its
  procedure differs from another league's (its document has no worked examples).
- `tests/big10-scenarios.test.js`: the Big Ten's own scenarios before the last two weeks of 2024
  (ten) and the last week of 2025 (seven), over every finish; two 2024 scenarios pin the
  finishes where step 4 is an exact tie, which the sheet didn't consider.
- `tests/pac12.test.js`: the Pac-12's 2026 procedure clause by clause on hand-built tables and
  on real finishes from the Nov. 13 snapshot, each place it differs from another league, and the
  conference's own Nov. 11, 2026 scenarios and the MWC Connection and Fresno Bee ones from Nov. 9-12,
  over all 256 finishes.
- `tests/engine.test.js`: 2024 and 2025 final standings reproduce the real title games, plus a
  hand-built standings table for each rule and corner case (sweep rule, restart after a
  seed, standings walk with tied groups, steps d to g, FCS cap, canceled games).
- `tests/exact.test.js`: odds sum correctly, splits are consistent, the best path is the
  true maximum by brute force, and results agree with an independent simulation.
- `tests/page.test.js`: renders every team from `app.html` against a stub DOM, including
  what-ifs, the simulation fallback and escaping of ESPN-supplied text.
- `tests/test_fetch.py`: which ESPN calls happen when, using a fake ESPN.
- `tests/title.test.js` and `tests/test_title_weekend.py`: the title weekend page's rendering
  (order, posters, tale of the tape, a TBD matchup, live and final games, escaping) and its build.
- `tests/test_archive.py`: history copies restore byte for byte, and the odds log.

`.github/workflows/ci.yml` runs all of this on every pull request, then builds the site
offline from each league's season snapshot and checks it.

## Local use

```bash
python3 fetch_data.py --site site               # Big 12; incremental, reuses ./data.json
python3 fetch_data.py --league sec --site site  # SEC; reuses ./data-sec.json, writes site/sec/
python3 fetch_data.py --league acc --site site  # ACC; reuses ./data-acc.json, writes site/acc/
python3 fetch_data.py --league big10 --site site  # Big Ten; ./data-big10.json, site/big10/
python3 fetch_data.py --league pac12 --site site  # Pac-12; ./data-pac12.json, site/pac12/
python3 -m http.server -d site                  # then open http://localhost:8000
```

`fetch_data.py` also writes `<league>-path.html`, a single self-contained page with the data
embedded. Set `SEASON` (or `--season`) for another year. The deploy workflow runs one step per
league; each writes its page every run, so a deploy for one league's change carries all five.

## Names, logos and data

Team and conference names, logos and colors belong to their schools and conferences, and
Monster Energy's claw to Monster Energy. They're shown only to say which team or league is
which, and nothing in this repository licenses them. The site isn't affiliated with or endorsed
by the NCAA, ESPN, the CFP or any school or conference. The build fetches logos from ESPN and
serves them with the pages; the `data-history` branch keeps no logos (a restore fetches them
again). Its commits from before December 2026 still carry the ones kept then. Schedules,
results and odds come from ESPN's public API.

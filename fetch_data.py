#!/usr/bin/env python3
"""Incremental, schedule-aware fetch of one conference's data from ESPN's public JSON APIs.

Visitors never call ESPN. This script runs on a timer (GitHub Actions), starts from the
previously published data.json, and only calls ESPN for things that can have changed:

  results      a game's week is re-fetched once kickoff + 3h has passed and it isn't final
  schedule     weeks with unplayed games are re-fetched once a day (kickoff times move)
  FPI          checked every 6h; when ESPN's model run changes, predictions are re-fetched
  predictions  fetched for unplayed games when missing or when the FPI run changed
  teams/logos  fetched once

Usage:
  python3 fetch_data.py [--league big12|sec|acc|big10|pac12] [--season 2026] [--prev PATH_OR_URL] [--data-out FILE] [--site DIR] [--artifact FILE]
                        [--force-build] [--github-output]
Exits 0 either way; writes changed=true|false to $GITHUB_OUTPUT with --github-output.
"""
import argparse, base64, bisect, datetime as dt, hashlib, html, json, os, re, subprocess, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SITE = "https://site.api.espn.com/apis/site/v2/sports/football/college-football"
CORE = "https://sports.core.api.espn.com/v2/sports/football/leagues/college-football"
STANDINGS = "https://site.web.api.espn.com/apis/v2/sports/football/college-football/standings"
# Each league's page lives at <site>/<path>. group: ESPN's conference id. The page's nav lists
# these in this order; the tiebreak rules live in engine.js under the same ids.
# sponsor: a logo shown in front of the league's name (in the repo, inlined like the ESPN logos).
LEAGUES = {
    "big12": {"id": "big12", "name": "Big 12", "path": "", "group": 4,
              "sponsor": {"name": "Monster Energy", "file": "monster-claw.png"}},
    "sec": {"id": "sec", "name": "SEC", "path": "sec/", "group": 8},
    "acc": {"id": "acc", "name": "ACC", "path": "acc/", "group": 1},
    "big10": {"id": "big10", "name": "Big Ten", "path": "big10/", "group": 5},
    # lastConfWeek: the Pac-12's week-13 "flex" games pair two of its teams but don't count in
    # the standings (2026 policy), and ESPN flags them as conference games all the same.
    "pac12": {"id": "pac12", "name": "Pac-12", "path": "pac12/", "group": 9, "lastConfWeek": 12},
}
SCHEMA = 3  # 3: games carry ESPN's conference flag
RESULT_DELAY = dt.timedelta(hours=3)      # don't look for a final score before kickoff + 3h
SCHEDULE_TTL = dt.timedelta(hours=24)
# Bumped when fetch_week starts keeping more of the scoreboard: the next run re-reads every week
# with unplayed games instead of waiting up to SCHEDULE_TTL. 2: TV, spread, venue, TBD times.
SCHEDULE_FIELDS = 2
# Bumped when fetch_winprob changes how it reads ESPN's plays: the next run reads every stored
# chart again, a final one included (otherwise never re-read). 2: drops plays filed out of order.
# 3: keeps the score track (sc).
WP_RULES = 3
FPI_TTL = dt.timedelta(hours=6)
# The CFP committee publishes Tuesday nights from early November; checked as often as FPI.
CFP_TTL = dt.timedelta(hours=6)
CFP_FINAL_AFTER = dt.timedelta(days=6)  # selection day: Sunday after the title games
HERE = Path(__file__).resolve().parent
# cfb-kit's shared game card and win-probability chart (a git submodule; Gameday Stakes draws
# them too), inlined into each page like engine.js so a page stays one file plus its data.
CFBUI = HERE / "vendor" / "cfb-kit" / "ui"


def with_cfbui(page):
    """A page template with cfb-ui's script and stylesheet in place of its two placeholders."""
    js, css = (CFBUI / "cfb-ui.js").read_text(), (CFBUI / "cfb-ui.css").read_text()
    if "</script" in js.lower() or "</style" in css.lower():
        raise ValueError("cfb-ui would close its own <script> or <style> early")
    if page.count("/*__CFBUI__*/") != 1 or page.count("/*__CFBUI_CSS__*/") != 1:
        raise ValueError("a page needs one /*__CFBUI__*/ and one /*__CFBUI_CSS__*/")
    return page.replace("/*__CFBUI_CSS__*/", css, 1).replace("/*__CFBUI__*/", js, 1)

calls = 0


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%MZ")


def parse(s):
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    if len(s) == 22:  # 2026-11-14T17:00+00:00
        s = s[:16] + ":00" + s[16:]
    return dt.datetime.fromisoformat(s)


def get(url, raw=False):
    """Polite GET: identifies itself, retries 429/5xx with backoff, never hammers."""
    global calls
    for attempt in range(4):
        calls += 1
        req = urllib.request.Request(url, headers={"User-Agent": "big12-title-paths (github actions; hourly-ish)"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
            return data if raw else json.loads(data)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
            wait = int(e.headers.get("Retry-After") or 0) or 2 ** attempt * 5
        except urllib.error.URLError:
            if attempt == 3:
                raise
            wait = 2 ** attempt * 5
        time.sleep(wait)


def pmap(fn, items, workers=4):
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(fn, items))


def hexcolor(v, default):
    """ESPN team colors are bare hex; anything else is replaced so it can't break out of a style attribute."""
    v = (v or "").strip().lstrip("#")
    return "#" + (v if re.fullmatch(r"[0-9a-fA-F]{3,8}", v) else default)


def script_safe(payload):
    """JSON embedded in <script> can't contain a literal '</script>' or '<!--'."""
    return payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def load_prev(src):
    if not src:
        return None
    try:
        if src.startswith("http"):
            return json.loads(urllib.request.urlopen(src, timeout=30).read())
        p = Path(src)
        return json.loads(p.read_text()) if p.exists() else None
    except Exception as e:  # first deploy: nothing published yet
        print(f"no previous data ({e}); starting fresh")
        return None


def png_uri(png):
    return "data:image/png;base64," + base64.b64encode(png).decode()


def page_data(data, root, up):
    """The page's copy of the data: each team logo written once to <root>/logos/<hash>.png and
    referenced by path. data.json keeps them inlined, because the next run starts from the
    published data.json and a fresh runner has no other copy of them. The page loads this instead:
    the team logos are most of data.json's size and, named by their content, are fetched once and
    then only revalidated. League and sponsor logos stay inlined: the header sizes them by their
    shape (width: auto), so loading them later would shift the headline."""
    out = root / "logos"; out.mkdir(exist_ok=True)

    def to_file(uri):
        if not isinstance(uri, str) or not uri.startswith("data:image/png;base64,"):
            return uri
        png = base64.b64decode(uri.split(",", 1)[1])
        name = hashlib.sha256(png).hexdigest()[:16] + ".png"
        if not (out / name).exists():
            (out / name).write_bytes(png)
        return f"{up}logos/{name}"
    teams = [{**t, "logo": to_file(t.get("logo")), "logoDark": to_file(t.get("logoDark"))} for t in data["teams"]]
    return json.dumps({**data, "teams": teams}, separators=(",", ":"))


def fetch_logo(tid, dark=False, kind="ncaa"):
    """80px logo as a data URI: a team's, or a conference's with kind="ncaa_conf" (tid = its
    ESPN group). dark=True is ESPN's version made for dark backgrounds."""
    folder = "500-dark" if dark else "500"
    try:
        png = get(f"https://a.espncdn.com/combiner/i?img=/i/teamlogos/{kind}/{folder}/{tid}.png&w=80&h=80", raw=True)
        return png_uri(png)
    except Exception:
        return None


def league_entries(prev_leagues, offline):
    """Every league for the page's nav: names, paths, logos. ESPN's conference logos are fetched
    once and then kept from the previous data; sponsor logos come from the repo."""
    old = {l["id"]: l for l in prev_leagues or []}
    out, fetched = [], 0
    for lg in LEAGUES.values():
        e = {k: v for k, v in lg.items() if k != "sponsor"}
        for key, dark in (("logo", False), ("logoDark", True)):
            e[key] = old.get(lg["id"], {}).get(key)
            if not e[key] and not offline:
                e[key] = fetch_logo(lg["group"], dark=dark, kind="ncaa_conf"); fetched += 1
        if "sponsor" in lg:
            e["sponsor"] = {"name": lg["sponsor"]["name"], "logo": png_uri((HERE / lg["sponsor"]["file"]).read_bytes())}
        out.append(e)
    return out, fetched


def fetch_teams(league, season):
    st = get(f"{STANDINGS}?group={league['group']}&season={season}")
    entries = (st.get("standings") or st["children"][0]["standings"])["entries"]

    def one(e):
        tid = e["team"]["id"]
        t = get(f"{SITE}/teams/{tid}")["team"]
        return {"id": tid, "abbr": t["abbreviation"], "name": t["displayName"],
                "short": t.get("shortDisplayName") or t["location"],
                "color": hexcolor(t.get("color"), "666666"), "alt": hexcolor(t.get("alternateColor"), "999999"),
                "logo": fetch_logo(tid), "logoDark": fetch_logo(tid, dark=True)}
    return pmap(one, entries)


def is_title(c, league):
    """Whether a scoreboard competition is the league's championship game."""
    notes = " ".join(n.get("headline", "") for n in c.get("notes") or [])
    return (c.get("type") or {}).get("type") == "conference-championship" or f"{league['name']} Championship" in notes


def fetch_week(league, season, week):
    """Every game involving one of the league's teams that week, in one call."""
    d = get(f"{SITE}/scoreboard?groups={league['group']}&seasontype=2&week={week}&dates={season}&limit=200")
    # the title game is kept apart (fetch_title): excluded from records and the 12-game win count
    return [read_event(e, week) for e in d.get("events", []) if not is_title(e["competitions"][0], league)]


# ESPN's season leaders on a title game's scoreboard entry, per team: shown as players to watch
LEADERS = {"passingLeader": "Passing", "rushingLeader": "Rushing", "receivingLeader": "Receiving"}


def fetch_title(league, season, week):
    """The league's championship game, or None if ESPN doesn't list it yet. Read from the week's
    FBS scoreboard (group 80): while its teams are TBD ESPN doesn't list it under the conference."""
    d = get(f"{SITE}/scoreboard?groups=80&seasontype=2&week={week}&dates={season}&limit=300")
    for e in d.get("events", []):
        c = e["competitions"][0]
        if not is_title(c, league):
            continue
        g = read_event(e, week)
        g["name"] = next((n["headline"] for n in c.get("notes") or [] if n.get("headline")), f"{league['name']} Championship")
        # ESPN's placeholders for a team not yet known are ids -1 and -2, "TBD"
        g["tbd"] = not all(re.fullmatch(r"\d{1,12}", str(g[k])) for k in ("home", "away"))
        leaders = {}
        for x in c["competitors"]:
            rows = []
            for cat in x.get("leaders") or []:
                if cat.get("name") not in LEADERS or not cat.get("leaders"):
                    continue
                top = cat["leaders"][0]
                ath = top.get("athlete") or {}
                rows.append({"cat": LEADERS[cat["name"]], "name": ath.get("displayName") or ath.get("fullName"),
                             "pos": (ath.get("position") or {}).get("abbreviation"), "line": top.get("displayValue")})
            if rows:
                leaders[x["team"]["id"]] = rows
        g["leaders"] = leaders
        return g
    return None


def title_week(calendar, games):
    """The calendar week after the last week with league games: when title games are played."""
    last = max((g["week"] for g in games.values()), default=None)
    return next((c["week"] for c in calendar or [] if last is not None and c["week"] == last + 1), None)


def title_due(title, meta, calendar, games, week, now):
    """Whether this run reads the title game's scoreboard: from the start of the last regular-season
    week, until it is final. Every run while its teams are TBD once the league's games are all in
    (ESPN fills them in soon after), and once it's past kickoff + 3h or ESPN's summary calls it
    final; otherwise once a day, for the kickoff, TV and line."""
    last = next((c for c in calendar or [] if c["week"] == week - 1), None)
    if not last or now < parse(last["start"]) or (title and title.get("completed")):
        return False
    if (not title or title.get("tbd")) and games and all(g["completed"] for g in games.values()):
        return True
    at = parse(meta.get("titleCheckedAt"))
    if not at or now - at >= SCHEDULE_TTL:
        return True
    return bool(title) and (parse(title["date"]) + RESULT_DELAY <= now or bool((title.get("wp") or {}).get("final")))


def read_event(e, week):
    """One scoreboard event as the data keeps a game."""
    c = e["competitions"][0]
    comp = {x["homeAway"]: x for x in c["competitors"]}
    h, a = comp["home"], comp["away"]
    stype = c["status"]["type"]
    done = bool(stype.get("completed"))
    canceled = stype.get("name") in ("STATUS_CANCELED", "STATUS_FORFEIT") and not done
    winner = None
    if done:
        winner = h["team"]["id"] if h.get("winner") else a["team"]["id"] if a.get("winner") else None
    sc = lambda x: int(float(x["score"])) if done and x.get("score") not in (None, "") else None
    odds = (c.get("odds") or [{}])[0] or {}
    venue = c.get("venue") or {}
    addr = venue.get("address") or {}
    tv = c.get("broadcast") or ", ".join(dict.fromkeys(n for b in c.get("broadcasts") or [] for n in b.get("names") or []))
    return {
        "id": e["id"], "week": week, "date": e["date"],
        "home": h["team"]["id"], "away": a["team"]["id"],
        "homeName": h["team"].get("abbreviation"), "awayName": a["team"].get("abbreviation"),
        "neutral": bool(c.get("neutralSite")),
        # ESPN's own flag: two league teams can meet in a non-conference game
        # (e.g. Arizona at Kansas State in 2024, scheduled before Arizona joined).
        "confFlag": c.get("conferenceCompetition"),
        "completed": done or canceled, "canceled": canceled, "postponed": stype.get("name") == "STATUS_POSTPONED",
        "winner": winner, "homeScore": sc(h), "awayScore": sc(a),
        # for the page's game cards: ESPN's text, escaped by the page. timeValid false: the
        # kickoff time isn't set yet (ESPN parks those at midnight Eastern).
        "timeValid": c.get("timeValid", True) is not False,
        "tv": tv or None, "spread": odds.get("details") or None, "overUnder": odds.get("overUnder"),
        "venue": venue.get("fullName"), "city": ", ".join(x for x in (addr.get("city"), addr.get("state")) if x) or None,
    }


WP_POINTS = 120  # win-probability points kept per game: plenty for a 300px chart, small in the data


def play_seconds(play):
    """Game time at a play, in seconds from kickoff: 15-minute quarters; overtime (no clock in
    college) gets two minutes a period after regulation."""
    period = ((play.get("period") or {}).get("number")) or 1
    if period > 4:
        return 3600 + (period - 4) * 120
    m, _, sec = ((play.get("clock") or {}).get("displayValue") or "15:00").partition(":")
    try:
        left = int(m) * 60 + int(sec or 0)
    except ValueError:
        left = 900
    return (period - 1) * 900 + max(0, 900 - left)


def in_order(pts):
    """The points on the longest run of plays whose game time never goes back. ESPN's feed files
    a play out of place now and then: a timeout minutes from where it was called, an "End of OT"
    row in the 1st quarter, a kickoff with the wrong period. Across 449 games of 2026 that was 855
    of 79,653 plays, 1 to 12 a game, and the longest in-order run left out exactly those. Each
    one's odds belong to some other moment, and taking the latest time so far instead (as this
    once did) pinned every play after a stray late one to its time: Utah's comeback at Arizona
    drew as one vertical line at 1:52. Dropping a stray play loses nothing the chart shows, since
    the next play carries the game's state on. trigger/live.mjs's inOrder matches this exactly."""
    tails, ends, prev = [], [], []
    for i, (t, _) in enumerate(pts):
        k = bisect.bisect_right(tails, t)
        prev.append(ends[k - 1] if k else -1)
        if k == len(tails):
            tails.append(t); ends.append(i)
        else:
            tails[k], ends[k] = t, i
    keep, i = [], ends[-1] if ends else -1
    while i >= 0:
        keep.append(i); i = prev[i]
    return [pts[i] for i in reversed(keep)]


def score_track(scoring_plays):
    """The score after each of ESPN's scoring plays: [seconds from kickoff, away, home], from 0-0,
    one entry per change, in game order (a play filed out of place keeps the time before it), at
    most 100. The pages show it as you scrub a chart; trigger/live.mjs's scoreTrack matches this."""
    sc = [[0, 0, 0]]
    for pl in scoring_plays or []:
        try:
            a, h = int(pl["awayScore"]), int(pl["homeScore"])
        except (KeyError, TypeError, ValueError):
            continue
        if [a, h] != sc[-1][1:]:
            sc.append([max(play_seconds(pl), sc[-1][0]), a, h])
    return sc[:100]


def fetch_winprob(gid):
    """ESPN's in-game win probability for one game, thinned to WP_POINTS (time, home win odds in
    thousandths) points, plus the game's live score and clock and the score as it changed (sc, see
    score_track). final: ESPN says the game is over,
    so it needn't be asked again."""
    try:
        d = get(f"{SITE}/summary?event={gid}")
    except Exception as e:
        print(f"  win probability {gid} unavailable: {e}")
        return gid, None
    drives = d.get("drives") or {}
    plays = {}
    for dr in (drives.get("previous") or []) + ([drives["current"]] if drives.get("current") else []):
        for pl in dr.get("plays") or []:
            plays[pl.get("id")] = pl
    pts = []
    for w in d.get("winprobability") or []:
        pl = plays.get(w.get("playId"))
        if pl is None or w.get("homeWinPercentage") is None:
            continue
        pts.append([play_seconds(pl), round(w["homeWinPercentage"] * 1000)])
    pts = in_order(pts)
    if len(pts) > WP_POINTS:
        keep = sorted({round(k * (len(pts) - 1) / (WP_POINTS - 1)) for k in range(WP_POINTS)})
        pts = [pts[k] for k in keep]
    comp = ((d.get("header") or {}).get("competitions") or [{}])[0]
    stype = (comp.get("status") or {}).get("type") or {}
    score = {c.get("homeAway"): c.get("score") for c in comp.get("competitors") or []}
    num = lambda v: int(float(v)) if v not in (None, "") else None
    # the team with the ball while the game is on, as the live-scores worker reports it (live.mjs)
    ball = next((str(c.get("id")) for c in comp.get("competitors") or [] if c.get("possession") is True), None) \
        if stype.get("state") == "in" else None
    return gid, {"pts": pts, "sc": score_track(d.get("scoringPlays")), "final": bool(stype.get("completed")), "detail": stype.get("shortDetail"),
                 "homeScore": num(score.get("home")), "awayScore": num(score.get("away")),
                 # ESPN's "pre", "in" or "post": a game can sit at "pre" past its kickoff time
                 "state": stype.get("state") or None,
                 "possession": ball if ball and re.fullmatch(r"\d{1,12}", ball) else None}


def live_url():
    """The live-scores worker the gameday pages poll (trigger/worker.mjs), from LIVE_URL: an https
    origin such as https://titlepaths-trigger.example.workers.dev/. Unset or malformed: none."""
    url = (os.environ.get("LIVE_URL") or "").strip()
    if not url:
        return ""
    url = url.rstrip("/") + "/"
    if not re.fullmatch(r"https://[a-z0-9][a-z0-9.-]*[a-z0-9](:\d+)?/", url):
        print(f"LIVE_URL {url!r} isn't an https origin; live scores are off")
        return ""
    return url


def write_live_ids(root, league_id, data):
    """<site>/live-ids.json: every league's games that can still be under way (its title game too), by league. The
    live-scores worker (trigger/worker.mjs) asks ESPN only about these, so a stranger can't make it
    fetch, cache or start the workflow for any other game. Each league's step adds its own entry
    to the one file the run's earlier steps wrote."""
    path = root / "live-ids.json"
    try:
        ids = json.loads(path.read_text())
        if not isinstance(ids, dict):
            ids = {}
    except (OSError, ValueError):
        ids = {}
    games = list(data.get("games", [])) + ([data["title"]] if data.get("title") and not data["title"].get("tbd") else [])
    ids[league_id] = sorted(str(g["id"]) for g in games
                            if not g.get("completed") and not g.get("canceled") and re.fullmatch(r"\d{1,12}", str(g["id"])))
    path.write_text(json.dumps(ids, separators=(",", ":"), sort_keys=True))


def current_week(calendar, now):
    """The regular-season week (ESPN's calendar, Monday to Monday) that now falls in, if any."""
    for c in calendar or []:
        if parse(c["start"]) <= now < parse(c["end"]):
            return c["week"]
    return None


def sig4(p):
    return float(f"{p:.4g}")


def odds_snapshot(d):
    """Each team's title-game odds in a data file, by team id, to 4 significant figures: a long
    shot keeps its tiny odds rather than rounding to 0, which the page shows as eliminated. the exact odds when it has them,
    else its precomputed simulation. None when it has neither."""
    e = d.get("exact") or {}
    if e.get("teams") and not e.get("skipped"):
        return {t["id"]: sig4(t["p"]) for t in e["teams"]}
    s = d.get("sim") or {}
    tot = s.get("totals") or {}
    if tot.get("nSims") and s.get("teamIds"):
        return {tid: sig4(tot["appear"][k] / tot["nSims"]) for k, tid in enumerate(s["teamIds"])}
    return None


# {game id: {"moved", "spread", "overUnder"}} for games that finished without them (see main)
BACKFILL = json.loads((HERE / "moves-backfill.json").read_text()) if (HERE / "moves-backfill.json").exists() else {}
MOVED_MIN = 0.005  # half a point: a smaller move isn't kept with the game


def settled(before, after):
    """Whether a result clinched a team's spot or knocked it out: exact odds that reach 0 or 1
    from in between. Kept however small the move (99.6% to 100% is a clinch)."""
    end = lambda p: p <= 0 or p >= 1
    return end(after) and not end(before)


def game_moves(prev, gid, home_won):
    """{team id: [odds before, odds given the result]} for the teams game gid moved by
    MOVED_MIN or more (or, with exact odds, clinched or knocked out), from the data published before it was final: the exact splits, else the
    precomputed simulation's (each result needs 500 runs, as on the page). None when that data
    had no view of the game."""
    out = {}
    e = prev.get("exact") or {}
    if e.get("teams") and not e.get("skipped") and gid in (e.get("gameIds") or []):
        k = e["gameIds"].index(gid)
        for t in e["teams"]:
            c = (t.get("games") or [None] * (k + 1))[k] or {}
            after = c.get("pH" if home_won else "pA")
            if after is not None and (abs(after - t["p"]) >= MOVED_MIN or settled(sig4(t["p"]), sig4(after))):
                out[t["id"]] = [sig4(t["p"]), sig4(after)]
        return out
    s = prev.get("sim") or {}
    tot, ids = s.get("totals") or {}, s.get("teamIds") or []
    cond = tot.get("cond") or {}
    if tot.get("nSims") and ids and gid in (s.get("gameIds") or []) and cond.get("n"):
        k, n_teams = s["gameIds"].index(gid), len(ids)
        side = k * 2 + (1 if home_won else 0)
        if cond["n"][side] < 500:
            return None
        for i, tid in enumerate(ids):
            before, after = tot["appear"][i] / tot["nSims"], cond["appear"][side * n_teams + i] / cond["n"][side]
            if abs(after - before) >= MOVED_MIN:
                out[tid] = [sig4(before), sig4(after)]
        return out
    return None


def fetch_calendar(league, season):
    d = get(f"{SITE}/scoreboard?groups={league['group']}&seasontype=2&week=1&dates={season}&limit=1")
    reg = [c for c in d["leagues"][0]["calendar"] if str(c.get("value")) == "2"][0]
    return [{"week": int(e["value"]), "start": e["startDate"], "end": e["endDate"]} for e in reg["entries"]]


def fetch_fpi(season):
    pi = get(f"{CORE}/seasons/{season}/powerindex?limit=300")
    fpi, run = {}, None
    for it in pi["items"]:
        tid = it["team"]["$ref"].split("/teams/")[1].split("?")[0]
        fpi[tid] = next((p.get("value") for p in it["predictives"] if p["name"] == "fpi"), None)
        run = run or it.get("lastUpdated")
    return fpi, run


def fetch_cfp(season):
    """The CFP committee's latest Top 25 as {"date", "week", "ranks": {team id: rank}}, or None
    before the committee's first ranking of the season."""
    d = get(f"{SITE}/rankings?season={season}")
    r = next((r for r in d.get("rankings") or [] if r.get("type") == "cfp"), None)
    if not r or not r.get("ranks"):
        return None
    return {"date": r.get("date"), "week": (r.get("occurrence") or {}).get("number"),
            "ranks": {x["team"]["id"]: x["current"] for x in r["ranks"]}}


def fetch_prediction(gid):
    try:
        p = get(f"{CORE}/events/{gid}/competitions/{gid}/predictor")
        stats = {s["name"]: s.get("value") for s in p["homeTeam"]["statistics"]}
        v = stats.get("gameProjection")
        return gid, (round(v / 100.0, 4) if v is not None else None)
    except Exception as e:
        print(f"  prediction {gid} unavailable: {e}")
        return gid, None


# Cloudflare Web Analytics: cookieless visit counts, nothing shown on the page. Only the deployed
# site carries it; the standalone artifact doesn't. The token is public (it ships in page source).
ANALYTICS = ("<script defer src=\"https://static.cloudflareinsights.com/beacon.min.js\" "
             "data-cf-beacon='{\"token\": \"b61d792272ac4a3599d794ab83c99af7\"}'></script>")

# The deployed site's address: Open Graph wants absolute URLs for a shared link's preview.
SITE_URL = "https://titlepaths.com/"


def head_meta(league, gameday=False):
    """Search and link-preview tags for a league's page (or its gameday page): what it is, by the
    league's own name."""
    name = league["name"]
    if gameday:
        title, path = f"{name} Gameday", league["path"] + "gameday/"
        desc = (f"This week's {name} games: kickoff, TV, the line, and what each result does to every "
                f"team's odds of reaching the {name} Championship Game.")
    else:
        title, path = f"{name} Title Paths", league["path"]
        desc = (f"Every {name} team's odds of reaching the {name} Championship Game, its likeliest path in, "
                "who to root for, and how the official tiebreakers settle each finish.")
    tags = [("name", "description", desc), ("property", "og:type", "website"),
            ("property", "og:site_name", "Title Paths"), ("property", "og:title", title),
            ("property", "og:description", desc), ("property", "og:url", SITE_URL + path),
            ("name", "twitter:card", "summary")]
    return "".join(f'<meta {k}="{html.escape(v)}" content="{html.escape(c)}">' for k, v, c in tags) \
        + f'<link rel="canonical" href="{html.escape(SITE_URL + path)}">'


def page_html(league, tpl, up, gameday=False):
    """A complete page around the template: head tags, favicon and analytics."""
    return ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">"
            f"<link rel=\"icon\" href=\"{up}favicon.svg\" type=\"image/svg+xml\">"
            + head_meta(league, gameday) + ANALYTICS + "</head><body>\n" + tpl + "\n</body></html>\n")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--league", choices=sorted(LEAGUES), default="big12")
    ap.add_argument("--season", type=int, default=int(os.environ.get("SEASON", "2026")))
    ap.add_argument("--prev", default=None, help="previous data (default: --data-out)")
    ap.add_argument("--data-out", default=None, help="where to keep the full data file (default: data.json, data-<league>.json)")
    ap.add_argument("--site", default=None, help="site root: writes <league path>/index.html + data.json under it, every run")
    ap.add_argument("--artifact", default=None, help="write a self-contained page here ('' to skip; default <league>-path.html)")
    ap.add_argument("--force-build", action="store_true", help="rebuild pages even if data is unchanged")
    ap.add_argument("--github-output", action="store_true")
    ap.add_argument("--offline", action="store_true", help="no ESPN calls: rebuild from --prev only (tests, CI)")
    ap.add_argument("--no-exact", action="store_true", help="skip the exact enumeration")
    args = ap.parse_args()
    league = LEAGUES[args.league]
    if args.data_out is None:
        args.data_out = str(HERE / ("data.json" if league["id"] == "big12" else f"data-{league['id']}.json"))
    if args.artifact is None:
        args.artifact = str(HERE / f"{league['id']}-path.html")
    now = now_utc()

    prev = load_prev(args.prev or args.data_out)
    if not prev or prev.get("schema") != SCHEMA or prev.get("season") != args.season \
            or prev.get("league", "big12") != league["id"]:
        prev = None
    meta = dict(prev["meta"]) if prev else {}
    teams = prev["teams"] if prev else None
    games = {g["id"]: g for g in prev["games"]} if prev else {}
    was_done = {gid for gid, g in games.items() if g["completed"]}  # before this run's results
    fpi = prev.get("fpi", {}) if prev else {}
    calendar = prev.get("calendar") if prev else None
    cfp = prev.get("cfp") if prev else None
    changed = []
    leagues, fetched = league_entries(prev.get("leagues") if prev else None, args.offline)
    if fetched and prev:
        changed.append(f"{fetched} league logos")

    if args.offline:
        if not prev:
            sys.exit("--offline needs a usable --prev data file")
    elif not teams:
        teams = fetch_teams(league, args.season); changed.append("teams")
    else:
        # A team logo whose key is missing is fetched: data restored from data-history (which keeps
        # no logos), or published before dark-mode logos existed. A null one is a logo ESPN
        # doesn't have, and stays null.
        missing = [(t, key) for t in teams for key in ("logo", "logoDark") if key not in t]
        if missing:
            for (t, key), uri in zip(missing, pmap(lambda m: fetch_logo(m[0]["id"], dark=m[1] == "logoDark"), missing)):
                t[key] = uri
            changed.append(f"{len(missing)} team logos")
    if not calendar and not args.offline:
        calendar = fetch_calendar(league, args.season); changed.append("calendar")

    # Which weeks need a scoreboard call?
    weeks = set()
    if args.offline:
        pass
    elif not games:
        weeks = {c["week"] for c in calendar}
    else:
        for g in games.values():
            if g["completed"] or g.get("postponed"):
                continue
            if parse(g["date"]) + RESULT_DELAY <= now:
                weeks.add(g["week"])  # should be final by now
        sched_at = parse(meta.get("scheduleCheckedAt"))
        if not sched_at or now - sched_at >= SCHEDULE_TTL or meta.get("scheduleFields") != SCHEDULE_FIELDS:
            weeks |= {g["week"] for g in games.values() if not g["completed"]}
            meta["scheduleCheckedAt"] = iso(now)
            meta["scheduleFields"] = SCHEDULE_FIELDS
    def read_weeks(weeks):
        print(f"scoreboards for weeks {sorted(weeks)}")
        for wk_games in pmap(lambda w: fetch_week(league, args.season, w), sorted(weeks)):
            for ng in wk_games:
                old = games.get(ng["id"])
                ng["pHome"] = None if ng["completed"] else (old or {}).get("pHome")
                ng["predAt"] = (old or {}).get("predAt")
                # ESPN drops a game's line at kickoff (seen the first time a game is read while it's
                # still on, at kickoff + 3h): a game under way or over keeps the last one given
                if old and (ng["completed"] or parse(ng["date"]) <= now):
                    for k in ("spread", "overUnder"):
                        if ng.get(k) is None:
                            ng[k] = old.get(k)
                keys = ("date", "completed", "winner", "homeScore", "awayScore", "canceled", "postponed",
                        "timeValid", "tv", "spread", "overUnder")
                if not old or any(old.get(k) != ng.get(k) for k in keys):
                    changed.append(f"game {ng['awayName']}@{ng['homeName']}")
                games[ng["id"]] = {**(old or {}), **ng}

    if weeks:
        read_weeks(weeks)
        meta.setdefault("scheduleCheckedAt", iso(now))
        meta.setdefault("scheduleFields", SCHEDULE_FIELDS)

    # FPI: tiebreaker f stand-in, FBS membership, and the clock for ESPN's prediction model.
    fpi_stale = False
    fpi_at = parse(meta.get("fpiCheckedAt"))
    # Once every game is final and FPI has run since, the rating is frozen: the tiebreak uses it as
    # of the last regular-season weekend, and later runs (title games, bowls) could re-seed a
    # finished race.
    last_kick = max((parse(g["date"]) for g in games.values()), default=None)
    fpi_final = bool(games) and all(g["completed"] for g in games.values()) \
        and parse(meta.get("fpiRun")) is not None and parse(meta["fpiRun"]) >= last_kick + RESULT_DELAY
    if not args.offline and not fpi_final and (not fpi or not fpi_at or now - fpi_at >= FPI_TTL):
        fpi, run = fetch_fpi(args.season)
        meta["fpiCheckedAt"] = iso(now)
        if run != meta.get("fpiRun"):
            fpi_stale = True
            meta["fpiRun"] = run
            changed.append(f"FPI run {run}")

    # CFP rankings: shown next to team names, every FBS team's (opponents' too)
    # Frozen once the season is over and the selection-day ranking is in (a week after the last
    # regular-season game, past the title games); ESPN keeps that one up through the bowls.
    cfp_at = parse(meta.get("cfpCheckedAt"))
    cfp_final = bool(games) and all(g["completed"] for g in games.values()) \
        and parse((cfp or {}).get("date")) is not None and parse(cfp["date"]) >= last_kick + CFP_FINAL_AFTER
    if not args.offline and not cfp_final and (not cfp_at or now - cfp_at >= CFP_TTL):
        new_cfp = fetch_cfp(args.season)
        meta["cfpCheckedAt"] = iso(now)
        if new_cfp != cfp:
            cfp = new_cfp
            changed.append(f"CFP rankings {(cfp or {}).get('date')}")

    pending = [g for g in games.values() if not g["completed"]]
    need = [] if args.offline else [g["id"] for g in pending if fpi_stale or g.get("pHome") is None]
    if need:
        print(f"predictions for {len(need)} games")
        for gid, p in pmap(fetch_prediction, need):
            if p is not None and games[gid].get("pHome") != p:
                changed.append(f"prediction {gid}")
            games[gid]["pHome"] = p if p is not None else games[gid].get("pHome")
            games[gid]["predAt"] = iso(now)

    # The week's starting odds, for the page's "since" changes: the odds published when a new
    # week began, i.e. the previous data's, before this run adds anything. Kept until the next week.
    # Every week's starting odds are kept too, by week, so the gameday page can show a past week
    # from its start to its end (the next week's start).
    baseline = prev.get("baseline") if prev else None
    starts = dict((prev.get("weekStarts") if prev else None) or {})
    if baseline and baseline.get("odds"):
        starts.setdefault(str(baseline["week"]), {"at": baseline.get("at"), "odds": baseline["odds"]})
    week = None if args.offline else current_week(calendar, now)
    if week is not None and prev and (baseline or {}).get("week") != week:
        snap = odds_snapshot(prev)
        if snap:
            baseline = {"week": week, "at": prev["meta"].get("checkedAt") or prev.get("fetchedAt"), "odds": snap}
            starts[str(week)] = {"at": baseline["at"], "odds": snap}
            changed.append(f"week {week} starting odds")

    # In-game win probability for this week's games once they kick off, re-read every run until
    # ESPN calls them final. One summary call per game being played.
    if week is not None:
        live = [g["id"] for g in games.values() if g["week"] == week and g.get("timeValid") is not False
                and not g.get("canceled") and not g.get("postponed") and parse(g["date"]) <= now
                and not (g.get("wp") or {}).get("final")]
        if live:
            print(f"win probability for {len(live)} games")
            for gid, wp in pmap(fetch_winprob, live):
                if wp is not None and games[gid].get("wp") != wp:
                    games[gid]["wp"] = wp
                    changed.append(f"win probability {gid}")
            # ESPN called a game final: read its result now rather than waiting for kickoff + 3h
            # (the scoreboard is the source of results; if it lags, the usual rule asks again)
            ended = {games[gid]["week"] for gid in live if (games[gid].get("wp") or {}).get("final")
                     and not games[gid]["completed"] and games[gid]["week"] not in weeks}
            if ended:
                read_weeks(ended)

    # Charts stored under older WP_RULES, read again once. A game ESPN can't give back keeps its
    # chart, and the next run tries again.
    if not args.offline and meta.get("wpRules") != WP_RULES:
        redo = [gid for gid, g in games.items() if g.get("wp") and gid not in (live if week is not None else ())]
        if redo:
            print(f"win probability for {len(redo)} stored charts (rules {meta.get('wpRules')} -> {WP_RULES})")
        missed = 0
        for gid, wp in pmap(fetch_winprob, redo):
            if wp is None:
                missed += 1
            elif games[gid]["wp"] != wp:
                games[gid]["wp"] = wp
                changed.append(f"win probability {gid} (rules {WP_RULES})")
        # every stored chart now drawn by these rules (this run's live ones already were); with no
        # charts yet there's nothing to record, and nothing to save for it
        if not missed and any(g.get("wp") for g in games.values()):
            meta["wpRules"] = WP_RULES

    # ESPN's game summary calls a game final a minute or more before its scoreboard does (seen from
    # GitHub's runners for 7+ minutes on 2026-11-14). The page shows "Final" from the summary, so
    # take the result from it too rather than show a finished game with the odds not yet moved,
    # or wait for kickoff + 3h when the summary went final in a run before that.
    for g in games.values():
        wp = g.get("wp") or {}
        hs, as_ = wp.get("homeScore"), wp.get("awayScore")
        if g["completed"] or g.get("canceled") or g.get("postponed") or not wp.get("final") \
                or hs is None or as_ is None or hs == as_:
            continue
        g.update(completed=True, winner=g["home"] if hs > as_ else g["away"], homeScore=hs, awayScore=as_, pHome=None)
        changed.append(f"game {g.get('awayName')}@{g.get('homeName')} final from its summary")

    # What a result just did to the race: for a game first final this run, each team's odds just
    # before it and given that result, both from the data published before this run, so games
    # finishing in the same run don't blur together. Kept with the game for good.
    if prev:
        for gid, g in games.items():
            if gid in was_done or not g["completed"] or g.get("canceled") or g.get("moved") is not None or not g.get("winner"):
                continue
            moved = game_moves(prev, gid, g["winner"] == g["home"])
            if moved is not None:
                g["moved"] = moved
    # Games that went final before the above existed (or lost their line before it was kept),
    # recovered from earlier deploys' Pages artifacts into moves-backfill.json. Filled in once;
    # the published data keeps them from then on.
    for gid, fix in BACKFILL.items():
        g = games.get(gid)
        if not g or not g["completed"] or g.get("canceled"):
            continue
        filled = [k for k in ("moved", "spread", "overUnder") if g.get(k) is None and fix.get(k) is not None]
        for k in filled:
            g[k] = fix[k]
        if filled:
            changed.append(f"game {g.get('awayName')}@{g.get('homeName')}: {', '.join(filled)} from moves-backfill.json")

    # The title game, kept apart from the games (they count in the standings; it doesn't), for the
    # title weekend page. Its line is kept past kickoff, and its result taken from ESPN's summary
    # when that calls it final first, as for the games above.
    title = prev.get("title") if prev else None
    tw = title_week(calendar, games)
    if not args.offline and tw and title_due(title, meta, calendar, games, tw, now):
        meta["titleCheckedAt"] = iso(now)
        ng = fetch_title(league, args.season, tw)
        if ng:
            old = title or {}
            if old.get("id") == ng["id"]:
                for k in ("pHome", "predAt", "wp"):
                    if k in old:
                        ng.setdefault(k, old[k])
                if ng["completed"] or parse(ng["date"]) <= now:
                    for k in ("spread", "overUnder"):
                        if ng.get(k) is None:
                            ng[k] = old.get(k)
            keys = ("id", "date", "home", "away", "completed", "winner", "homeScore", "awayScore", "timeValid", "tv",
                    "spread", "overUnder", "venue", "leaders", "name")
            if any(old.get(k) != ng.get(k) for k in keys):
                changed.append(f"title game {ng['awayName']}@{ng['homeName']}")
            title = ng
    if title and not args.offline and not title["tbd"] and not title["completed"]:
        if fpi_stale or title.get("pHome") is None:
            _, p = fetch_prediction(title["id"])
            if p is not None and p != title.get("pHome"):
                title["pHome"] = p
                changed.append("title game prediction")
            title["predAt"] = iso(now)
        if title.get("timeValid") is not False and parse(title["date"]) <= now and not (title.get("wp") or {}).get("final"):
            _, wp = fetch_winprob(title["id"])
            if wp is not None and wp != title.get("wp"):
                title["wp"] = wp
                changed.append("title game win probability")
        wp = title.get("wp") or {}
        hs, as_ = wp.get("homeScore"), wp.get("awayScore")
        if wp.get("final") and hs is not None and as_ is not None and hs != as_:
            title.update(completed=True, winner=title["home"] if hs > as_ else title["away"], homeScore=hs, awayScore=as_, pHome=None)
            changed.append("title game final from its summary")

    team_ids = {t["id"] for t in teams}
    for t in teams:
        t["fpi"] = fpi.get(t["id"])
    for g in games.values():
        both_in = g["home"] in team_ids and g["away"] in team_ids
        g["conf"] = both_in and (g.get("confFlag") if g.get("confFlag") is not None else True) \
            and g["week"] <= league.get("lastConfWeek", 99)
        g["homeFBS"] = g["home"] in fpi
        g["awayFBS"] = g["away"] in fpi

    due = [parse(g["date"]) + RESULT_DELAY for g in games.values() if not g["completed"]]
    if not args.offline:
        meta["checkedAt"] = iso(now)
    meta["nextResultCheck"] = iso(min(due)) if due else None
    if changed:
        meta["updatedAt"] = iso(now)
    meta["espnCalls"] = calls

    data = {"schema": SCHEMA, "league": league["id"], "leagues": leagues, "season": args.season, "fetchedAt": meta.get("updatedAt", iso(now)), "meta": meta,
            "calendar": calendar, "teams": teams, "fpi": fpi, "games": sorted(games.values(), key=lambda g: g["date"])}
    if baseline:
        data["baseline"] = baseline
    if starts:
        data["weekStarts"] = dict(sorted(starts.items(), key=lambda kv: int(kv[0])))
    if cfp:
        data["cfp"] = cfp
    if title:
        data["title"] = title
    if prev and prev.get("exact"):
        data["exact"] = prev["exact"]  # exact.js reuses it when its inputs haven't changed
    print(f"{calls} ESPN calls; {len(changed)} changes" + (f": {', '.join(changed[:8])}{' …' if len(changed) > 8 else ''}" if changed else ""))

    # A check that found nothing new still has to be saved, or the next run repeats it.
    checks_moved = not args.offline and (
        prev is None or any(meta.get(k) != prev["meta"].get(k) for k in ("scheduleCheckedAt", "fpiCheckedAt", "cfpCheckedAt", "wpRules", "titleCheckedAt")))
    build = bool(changed) or checks_moved or args.force_build
    if build:
        out = Path(args.data_out)
        out.write_text(json.dumps(data, indent=1))
        if args.no_exact:
            data.pop("exact", None)
        else:
            # Exact odds by enumerating every finish (Node; ~40s for 24 games, skipped above 26).
            try:
                subprocess.run(["node", str(HERE / "exact.js"), str(out)], check=True)
                data = json.loads(out.read_text())
            except (OSError, subprocess.CalledProcessError) as e:
                print(f"exact odds unavailable ({e}); the page will use simulation")
                data.pop("exact", None)
    payload = json.dumps(data, separators=(",", ":"))
    tpl = (with_cfbui((HERE / "app.html").read_text()).replace("/*__ENGINE__*/", (HERE / "engine.js").read_text())
           .replace('/*__LIVE__*/""', json.dumps(live_url()), 1)
           .replace("<title>Title Paths</title>", f"<title>{league['name']} Title Paths</title>", 1))
    # Written every run, changed or not: one deploy carries every league's page, so a run that
    # only changed the SEC still has to put the Big 12 page in the site.
    if args.site:
        root = Path(args.site); root.mkdir(parents=True, exist_ok=True)
        site = root / league["path"]; site.mkdir(parents=True, exist_ok=True)
        up = "../" * league["path"].count("/")
        (site / "data.json").write_text(payload)
        (site / "page-data.json").write_text(page_data(data, root, up))
        (root / "favicon.svg").write_text((HERE / "favicon.svg").read_text())
        write_live_ids(root, args.league, data)
        (site / "index.html").write_text(page_html(league, tpl, up))
        # the league's gameday page: the same template and data, one folder down
        gd = site / "gameday"; gd.mkdir(exist_ok=True)
        (gd / "page-data.json").write_text(page_data(data, root, up + "../"))
        gd_tpl = (tpl.replace("/*__GAMEDAY__*/false", "true", 1)
                  .replace(f"<title>{league['name']} Title Paths</title>", f"<title>{league['name']} Gameday</title>", 1))
        (gd / "index.html").write_text(page_html(league, gd_tpl, up + "../", gameday=True))
        print(f"wrote {site}/index.html + data.json + page-data.json, and gameday/")
    if build and args.artifact:
        Path(args.artifact).write_text(tpl.replace("/*__DATA__*/null", script_safe(payload)))
        print(f"wrote {args.artifact}")
    if args.github_output and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"changed={'true' if build else 'false'}\n")


if __name__ == "__main__":
    main()

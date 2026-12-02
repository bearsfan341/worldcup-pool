"""Pull per-week actual and projected PPR points for every relevant player -- no login.

ESPN's `leaguedefaults/3` is a public scoring context that uses full PPR, the
same as this league. Verified against a known box score: Amon-Ra St. Brown's
week 10 (4 rec, 98 yds, 2 TD) comes back 25.8, which is 21.8 standard plus a
point a catch. That means the weekly numbers this writes need no league
credentials, which matters because the league itself is private and the ESPN
cookies do not survive a container rebuild.

What this CANNOT give us, because it is not league-aware:
    - who traded whom, and when
    - whether a player was started or benched in a given week
    - standings / the playoff field
Those still need league access or to be supplied by hand.

Writes data/public_players_2026.json:
    {player_id: {name, pos, team, pct_owned, injury,
                 actual: {week: pts}, proj: {week: pts}}}
"""
import json
import os

import requests

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
SEASON = 2026
LIMIT = 900

URL = ("https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/"
       f"{SEASON}/segments/0/leaguedefaults/3")
POS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "D/ST"}


def main():
    hdr = {"x-fantasy-filter": json.dumps(
        {"players": {"limit": LIMIT,
                     "sortPercOwned": {"sortPriority": 1, "sortAsc": False}}}),
        "User-Agent": "Mozilla/5.0"}
    r = requests.get(URL, params={"view": "kona_player_info"}, headers=hdr, timeout=180)
    r.raise_for_status()
    players = r.json().get("players") or []
    print(f"fetched {len(players)} players")

    out = {}
    for e in players:
        p = e["player"]
        actual, proj = {}, {}
        season_proj = season_actual = None
        for s in p.get("stats") or []:
            if s.get("seasonId") != SEASON:
                continue
            total = s.get("appliedTotal")
            if total is None:
                continue
            split, src, wk = s.get("statSplitTypeId"), s.get("statSourceId"), s.get("scoringPeriodId")
            if split == 1 and wk:                      # per-week
                (actual if src == 0 else proj)[str(wk)] = round(total, 2)
            elif split == 0:                           # season
                if src == 0:
                    season_actual = round(total, 2)
                else:
                    season_proj = round(total, 2)
        out[str(p["id"])] = {
            "name": p.get("fullName"),
            "pos": POS.get(p.get("defaultPositionId")),
            "pct_owned": round((p.get("ownership") or {}).get("percentOwned") or 0, 1),
            "injury": p.get("injuryStatus"),
            "season_actual": season_actual,
            "season_proj": season_proj,
            "actual": actual,
            "proj": proj,
        }

    weeks = sorted({int(w) for v in out.values() for w in v["actual"]})
    print(f"weeks with actuals: {weeks}")
    path = os.path.join(DATA, "public_players_2026.json")
    json.dump(out, open(path, "w"), separators=(",", ":"))
    print(f"wrote {path} ({os.path.getsize(path):,} bytes, {len(out)} players)")


if __name__ == "__main__":
    main()

"""Pull everything the 2026 trade analysis needs: trades, weekly lineups, projections.

Writes:
    data/trades_2026.csv        one row per player moved, with the week it moved
    data/weekly_2026.csv        per week / team / player: lineup slot, actual, projected
    data/ros_2026.json          rest-of-season projection per player
    data/season_2026.json       league settings + standings snapshot

The weekly file is the heart of it. Grading a trade on "points gained" needs to
know not just what a player scored but whether his new manager actually started
him, so every row carries the lineup slot it was scored from.
"""
import csv
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
sys.path.insert(0, BASE)

from credentials import load as load_credentials  # noqa: E402
from espn_api.football import League  # noqa: E402

LEAGUE_ID, SWID, ESPN_S2 = load_credentials()

SEASON = 2026
BENCH = {"BE", "IR"}
POS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "D/ST"}
API = ("https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/"
       f"{SEASON}/segments/0/leagues/{LEAGUE_ID}")


def log(msg):
    print(msg, flush=True)


def write_csv(name, rows):
    path = os.path.join(DATA, name)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    log(f"  wrote {name} ({len(rows)} rows)")


def owners():
    with open(os.path.join(DATA, "owner_map.csv")) as f:
        return {int(r["team_id"]): r["canonical_manager"] for r in csv.DictReader(f)}


# --------------------------------------------------------------------------- #
# trades
# --------------------------------------------------------------------------- #
def pull_trades(lg, mgr, last_week):
    """Every accepted trade, one row per player moved.

    ESPN has historically pruned the `items` array on older trades, leaving a
    bare record with nothing in it. Count those instead of silently dropping
    them, so the page can say how complete the picture is.
    """
    raw, pruned = {}, []
    for week in range(0, last_week + 2):
        try:
            data = lg.espn_request.league_get(
                params={"view": "mTransactions2", "scoringPeriodId": week},
                headers={"x-fantasy-filter": json.dumps(
                    {"transactions": {"filterType": {"value": ["TRADE_ACCEPT"]}}})})
        except Exception as e:  # noqa: BLE001 - one bad week must not kill the pull
            log(f"    week {week}: transaction error {e}")
            continue
        for t in data.get("transactions") or []:
            if t.get("id"):
                raw[t["id"]] = t

    rows = []
    for tid, t in raw.items():
        items = [i for i in (t.get("items") or []) if i.get("type") == "TRADE"]
        if not items:
            pruned.append(tid)
            continue
        for i in items:
            ft, tt = i.get("fromTeamId"), i.get("toTeamId")
            rows.append({
                "trade_id": tid,
                "date_epoch_ms": t.get("proposedDate") or t.get("processDate"),
                "scoring_period": t.get("scoringPeriodId"),
                "from_team_id": ft,
                "from_manager": mgr.get(ft, f"team {ft}"),
                "to_team_id": tt,
                "to_manager": mgr.get(tt, f"team {tt}"),
                "player_id": i.get("playerId"),
            })
    log(f"  trades: {len(raw)} records, {len(raw) - len(pruned)} with contents, "
        f"{len(pruned)} pruned by ESPN")
    return rows, pruned


# --------------------------------------------------------------------------- #
# weekly lineups + actual points
# --------------------------------------------------------------------------- #
def pull_weekly(lg, mgr, last_week):
    rows = []
    for week in range(1, last_week + 1):
        try:
            box = lg.box_scores(week)
        except Exception as e:  # noqa: BLE001
            log(f"    week {week}: box score error {e}")
            continue
        got = 0
        for m in box:
            for team, lineup in ((m.home_team, m.home_lineup), (m.away_team, m.away_lineup)):
                if not team or not lineup:
                    continue
                for p in lineup:
                    rows.append({
                        "week": week,
                        "team_id": team.team_id,
                        "manager": mgr.get(team.team_id, f"team {team.team_id}"),
                        "player_id": p.playerId,
                        "player": p.name,
                        "pos": p.position,
                        "slot": p.slot_position,
                        "started": 0 if p.slot_position in BENCH else 1,
                        "points": round(p.points or 0, 2),
                        "projected": round(p.projected_points or 0, 2),
                    })
                    got += 1
        log(f"    week {week}: {got} player-weeks")
    return rows


# --------------------------------------------------------------------------- #
# rest-of-season projections
# --------------------------------------------------------------------------- #
def pull_ros(lg):
    """Season projection and season-to-date actual for every player in the pool.

    Rest-of-season = season projection minus what is already banked, which is
    how ESPN's own board frames it. Negative values clamp to zero.
    """
    import requests
    hdr = {"x-fantasy-filter": json.dumps(
        {"players": {"limit": 1500,
                     "sortPercOwned": {"sortPriority": 1, "sortAsc": False}}}),
        "User-Agent": "Mozilla/5.0"}
    r = requests.get(API, params={"view": "kona_player_info"},
                     cookies={"SWID": SWID, "espn_s2": ESPN_S2},
                     headers=hdr, timeout=120)
    r.raise_for_status()
    out = {}
    for e in r.json().get("players") or []:
        p = e["player"]
        proj = actual = None
        for s in p.get("stats") or []:
            if s.get("seasonId") != SEASON or s.get("statSplitTypeId") != 0:
                continue
            if s.get("statSourceId") == 1:
                proj = s.get("appliedTotal")
            elif s.get("statSourceId") == 0:
                actual = s.get("appliedTotal")
        out[str(p["id"])] = {
            "name": p.get("fullName"),
            "pos": POS.get(p.get("defaultPositionId")),
            "proj_season": round(proj, 2) if proj is not None else None,
            "actual_season": round(actual, 2) if actual is not None else None,
            "pct_owned": round((p.get("ownership") or {}).get("percentOwned") or 0, 1),
            "injury": p.get("injuryStatus"),
        }
    log(f"  wrote ros_2026.json ({len(out)} players)")
    json.dump(out, open(os.path.join(DATA, "ros_2026.json"), "w"), indent=1)
    return out


# --------------------------------------------------------------------------- #
def main():
    lg = League(league_id=LEAGUE_ID, year=SEASON, swid=SWID, espn_s2=ESPN_S2)
    mgr = owners()
    st = lg.settings
    # Completed weeks only: current_week is the week in progress.
    last_week = max(1, (lg.current_week or 1) - 1)
    log(f"league: {st.name} | current week {lg.current_week} | grading through week {last_week}")

    trades, pruned = pull_trades(lg, mgr, lg.current_week or 1)
    weekly = pull_weekly(lg, mgr, last_week)
    pull_ros(lg)

    if trades:
        write_csv("trades_2026.csv", trades)
    else:
        log("  NO TRADES FOUND -- nothing written to trades_2026.csv")
    if weekly:
        write_csv("weekly_2026.csv", weekly)

    # Current rosters: a trade made this week has no completed week on the new
    # roster yet, so without this its future projection resolves to zero.
    cur = []
    for team in lg.teams:
        for pl in team.roster:
            slot = getattr(pl, "lineupSlot", "") or ""
            cur.append({"team_id": team.team_id,
                        "manager": mgr.get(team.team_id, f"team {team.team_id}"),
                        "player_id": pl.playerId, "player": pl.name,
                        "pos": pl.position, "slot": slot,
                        "started": 0 if slot in BENCH else 1})
    if cur:
        write_csv("current_roster_2026.csv", cur)

    standings = []
    for t in sorted(lg.teams, key=lambda t: (t.standing if t.standing else 99)):
        standings.append({
            "team_id": t.team_id, "manager": mgr.get(t.team_id, f"team {t.team_id}"),
            "team_name": t.team_name.strip(), "wins": t.wins, "losses": t.losses,
            "ties": getattr(t, "ties", 0),
            "points_for": round(t.points_for, 2), "points_against": round(t.points_against, 2),
            "standing": t.standing,
        })
    meta = {
        "season": SEASON,
        "current_week": lg.current_week,
        "graded_through_week": last_week,
        "reg_season_weeks": getattr(st, "reg_season_count", None),
        "playoff_teams": getattr(st, "playoff_team_count", None),
        "trade_deadline_epoch": getattr(st, "trade_deadline", None),
        "pruned_trade_ids": pruned,
        "standings": standings,
    }
    json.dump(meta, open(os.path.join(DATA, "season_2026.json"), "w"), indent=1)
    log(f"  wrote season_2026.json (playoff teams: {meta['playoff_teams']}, "
        f"reg season: {meta['reg_season_weeks']} weeks)")


if __name__ == "__main__":
    main()

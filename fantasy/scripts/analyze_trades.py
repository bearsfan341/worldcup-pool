"""Grade every 2026 trade and rank the traders.

THE MODEL, in one paragraph
--------------------------
A trade grade is inherently relative, so each side is scored on its *margin*
over the other side, not on its raw haul. A side's haul is two numbers added
together: points its acquired players have already banked in its STARTING
lineup since the trade, plus ESPN's projected points for those of them still
starting over the weeks that remain, playoff weeks included when that manager
is in the playoff field. Margin = my haul minus theirs. Grades curve off the
spread of those margins using the same cut points as the draft section, so an
A- means the same thing in both places.

Why starting-lineup points and not raw production: it stops a 3-for-1 from
grading as a win purely because more bodies changed hands, and a player you
acquired and then benched counts for nothing, which is what actually happened
to your season.

Why margin and not absolute haul: two managers swapping big names both post
huge hauls while nothing was really gained. Margin says who won. A margin near
zero is a fair trade and grades out around B, which is the honest answer.

Known limitation, stated on the page too: the number is blind to positional
need. Trading from strength to fix a hole is good management the margin cannot
see, so every trade also carries a per-player breakdown and room for prose.

Inputs : data/trades_2026.csv, data/weekly_2026.csv,
         data/public_players_2026.json, data/season_2026.json
Output : data/trade_analysis.json
"""
import collections
import csv
import json
import os
import statistics
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# FANTASY_DATA lets the fixture suite point this at synthetic input without
# going near the real data directory.
DATA = os.environ.get("FANTASY_DATA") or os.path.join(BASE, "data")

# A lineup has fixed slots, so an acquired player is only worth what he adds
# over the man he displaced. Without that, any 2-for-1 grades as a landslide
# purely because two starters out-score one. These are the same replacement
# ranks the draft analysis uses: one QB and one TE per team, and two RB/WR
# plus the flex spread across twelve rosters.
REPLACEMENT_RANK = {"QB": 12, "RB": 30, "WR": 30, "TE": 12, "K": 12, "D/ST": 12}

GRADE_CUTS = ((1.2, "A"), (0.7, "A-"), (0.3, "B+"), (0.0, "B"),
              (-0.3, "B-"), (-0.7, "C+"), (-1.2, "C"), (-99.0, "D"))
PLAYOFF_ROUNDS = 3


def grade(z):
    for cut, g in GRADE_CUTS:
        if z >= cut:
            return g
    return "D"


def replacement_ppg(pub, through):
    """Per-week points of the last startable player at each position.

    Ranked on total points rather than per-game average, so availability
    counts: a player who misses half the year is not the baseline a manager
    could actually have fielded every week.
    """
    by_pos = collections.defaultdict(list)
    for v in (pub or {}).values():
        pos = v.get("pos")
        if pos not in REPLACEMENT_RANK:
            continue
        weeks = [p for w, p in (v.get("actual") or {}).items() if int(w) <= through]
        if not weeks:
            continue
        by_pos[pos].append((sum(weeks), len(weeks)))
    out = {}
    for pos, rank in REPLACEMENT_RANK.items():
        rows = sorted(by_pos.get(pos, []), key=lambda r: -r[0])
        if not rows:
            out[pos] = 0.0
            continue
        total, games = rows[min(rank, len(rows)) - 1]
        out[pos] = round(total / max(games, 1), 2)
    return out


def load(name, required=True):
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        if required:
            sys.exit(f"error: {path} missing -- run the pull scripts first")
        return None
    if name.endswith(".json"):
        return json.load(open(path))
    with open(path) as f:
        return list(csv.DictReader(f))


def main():
    trades_raw = load("trades_2026.csv")
    weekly_raw = load("weekly_2026.csv")
    pub = load("public_players_2026.json")
    season = load("season_2026.json")

    base = replacement_ppg(pub, int(season["graded_through_week"]))
    print("replacement level (pts/week): " +
          ", ".join(f"{k} {v}" for k, v in sorted(base.items())))

    through = int(season["graded_through_week"])
    reg_weeks = int(season.get("reg_season_weeks") or 14)
    playoff_teams = int(season.get("playoff_teams") or 8)

    # ---- weekly index: a player sits on exactly one roster in a given week ----
    wk = {}
    for r in weekly_raw:
        wk[(int(r["week"]), str(r["player_id"]))] = {
            "team_id": int(r["team_id"]),
            "started": r["started"] == "1",
            "points": float(r["points"]),
            "name": r["player"],
            "pos": r["pos"],
        }

    # ---- who is in the playoff field (drives whether future weeks count) ----
    field, standing = set(), {}
    for s in season.get("standings") or []:
        standing[int(s["team_id"])] = s
        if s.get("standing") and int(s["standing"]) <= playoff_teams:
            field.add(int(s["team_id"]))

    horizon_reg = list(range(through + 1, reg_weeks + 1))
    horizon_post = list(range(reg_weeks + 1, reg_weeks + 1 + PLAYOFF_ROUNDS))

    # ---- group the per-player rows into trades ----
    grouped = collections.defaultdict(list)
    for r in trades_raw:
        grouped[r["trade_id"]].append(r)

    def player_name(pid, fallback=None):
        for w in range(through, 0, -1):
            if (w, pid) in wk:
                return wk[(w, pid)]["name"], wk[(w, pid)]["pos"]
        p = (pub or {}).get(pid) or {}
        return p.get("name") or fallback or f"player {pid}", p.get("pos") or "?"

    trades = []
    for tid, rows in grouped.items():
        teams = sorted({int(r["to_team_id"]) for r in rows} |
                       {int(r["from_team_id"]) for r in rows})
        trade_week = min(int(r["scoring_period"] or 1) for r in rows)
        sides = []
        for team_id in teams:
            mgr = next((r["to_manager"] for r in rows if int(r["to_team_id"]) == team_id),
                       None) or next(r["from_manager"] for r in rows
                                     if int(r["from_team_id"]) == team_id)
            received, realized, future = [], 0.0, 0.0
            for r in rows:
                if int(r["to_team_id"]) != team_id:
                    continue
                pid = str(r["player_id"])
                name, pos = player_name(pid)

                # First week he actually shows up on the new roster. Empirical,
                # so a trade processed mid-week lands on the right side of it.
                eff = next((w for w in range(trade_week, through + 1)
                            if wk.get((w, pid), {}).get("team_id") == team_id), None)

                bp = base.get(pos, 0.0)
                starter_pts = raw_pts = starter_vor = 0.0
                weeks_held = weeks_started = 0
                if eff:
                    for w in range(eff, through + 1):
                        e = wk.get((w, pid))
                        if not e or e["team_id"] != team_id:
                            break          # dropped, or traded on again
                        weeks_held += 1
                        raw_pts += e["points"]
                        if e["started"]:
                            starter_pts += e["points"]
                            starter_vor += e["points"] - bp
                            weeks_started += 1

                # Future: only players still on this roster AND still starting.
                still_here = wk.get((through, pid), {}).get("team_id") == team_id
                starting_now = wk.get((through, pid), {}).get("started", False)
                proj_rest = proj_vor = 0.0
                if still_here and starting_now:
                    pp = ((pub or {}).get(pid) or {}).get("proj") or {}
                    weeks = horizon_reg + (horizon_post if team_id in field else [])
                    proj_rest = sum(pp.get(str(w), 0) or 0 for w in weeks)
                    proj_vor = proj_rest - bp * len(weeks)

                received.append({
                    "player": name, "pos": pos,
                    "starter_pts": round(starter_pts, 1),
                    "raw_pts": round(raw_pts, 1),
                    "weeks_held": weeks_held, "weeks_started": weeks_started,
                    "proj_rest": round(proj_rest, 1),
                    "starter_vor": round(starter_vor, 1),
                    "proj_vor": round(proj_vor, 1),
                    "replacement_ppg": bp,
                    "still_rostered": bool(still_here),
                    "benched": bool(still_here and not starting_now),
                })
                realized += starter_vor
                future += proj_vor

            received.sort(key=lambda p: -(p["starter_vor"] + p["proj_vor"]))
            sides.append({
                "team_id": team_id, "manager": mgr,
                "received": received,
                "realized": round(realized, 1),
                "future": round(future, 1),
                "realized_raw": round(sum(p["starter_pts"] for p in received), 1),
                "future_raw": round(sum(p["proj_rest"] for p in received), 1),
                "haul": round(realized + future, 1),
                "in_playoff_field": team_id in field,
            })

        # Margin against the rest of the trade (mean, so 3-team trades work).
        for s in sides:
            others = [o["haul"] for o in sides if o["team_id"] != s["team_id"]]
            s["net"] = round(s["haul"] - (statistics.mean(others) if others else 0), 1)

        elapsed = max(1, through - trade_week + 1)
        sides.sort(key=lambda s: -s["net"])
        trades.append({
            "trade_id": tid, "week": trade_week,
            "date_epoch_ms": rows[0].get("date_epoch_ms"),
            "weeks_elapsed": elapsed,
            "sides": sides,
            "margin": round(sides[0]["net"] - sides[-1]["net"], 1),
            "winner": sides[0]["manager"], "loser": sides[-1]["manager"],
            "two_team": len(sides) == 2,
        })

    # ---- grade every side on the spread of all margins ----
    nets = [s["net"] for t in trades for s in t["sides"]]
    mu = statistics.mean(nets) if nets else 0.0
    sd = statistics.pstdev(nets) if len(nets) > 1 and statistics.pstdev(nets) else 1.0
    for t in trades:
        for s in t["sides"]:
            s["z"] = round((s["net"] - mu) / sd, 2)
            s["grade"] = grade(s["z"])
            # Rate figure, so a late trade is not written off for lack of runway.
            s["net_per_week"] = round(s["net"] / t["weeks_elapsed"], 1)

    trades.sort(key=lambda t: -t["margin"])

    # ---- trader rankings ----
    agg = collections.defaultdict(lambda: {"nets": [], "realized": 0.0, "future": 0.0})
    for t in trades:
        for s in t["sides"]:
            a = agg[s["manager"]]
            a["nets"].append(s["net"])
            a["realized"] += s["realized"]
            a["future"] += s["future"]
    traders = []
    for mgr, a in agg.items():
        traders.append({
            "manager": mgr, "trades": len(a["nets"]),
            "total_net": round(sum(a["nets"]), 1),
            "avg_net": round(statistics.mean(a["nets"]), 1),
            "best": round(max(a["nets"]), 1), "worst": round(min(a["nets"]), 1),
            "realized": round(a["realized"], 1), "future": round(a["future"], 1),
        })
    traders.sort(key=lambda t: -t["total_net"])
    tn = [t["total_net"] for t in traders]
    tmu = statistics.mean(tn) if tn else 0.0
    tsd = statistics.pstdev(tn) if len(tn) > 1 and statistics.pstdev(tn) else 1.0
    for i, t in enumerate(traders, 1):
        t["rank"] = i
        t["grade"] = grade((t["total_net"] - tmu) / tsd)

    out = {
        "meta": {
            "season": 2026,
            "graded_through_week": through,
            "current_week": season.get("current_week"),
            "reg_season_weeks": reg_weeks,
            "playoff_teams": playoff_teams,
            "replacement_ppg": base,
            "remaining_reg_weeks": horizon_reg,
            "playoff_weeks": horizon_post,
            "trades_found": len(trades),
            "trades_pruned": len(season.get("pruned_trade_ids") or []),
            "managers_who_traded": len(traders),
            "no_trade_managers": sorted(
                {s["manager"] for s in (season.get("standings") or [])
                 if s.get("manager")} - set(agg)) if season.get("standings") else [],
        },
        "trades": trades,
        "traders": traders,
    }
    path = os.path.join(DATA, "trade_analysis.json")
    json.dump(out, open(path, "w"), indent=1)
    print(f"wrote {path}")
    print(f"  {len(trades)} trades graded, {out['meta']['trades_pruned']} pruned by ESPN")
    print(f"  through week {through}; remaining {horizon_reg}, playoffs {horizon_post}")
    for t in trades:
        s = " vs ".join(f"{x['manager']} {x['net']:+.0f} ({x['grade']})" for x in t["sides"])
        print(f"  wk{t['week']:>2}  {s}")
    print("  traders:")
    for t in traders:
        print(f"   {t['rank']:>2}. {t['manager']:<18} {t['total_net']:+8.1f} "
              f"over {t['trades']} trade(s)  {t['grade']}")


if __name__ == "__main__":
    main()

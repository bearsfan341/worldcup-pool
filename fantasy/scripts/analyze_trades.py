"""Grade every 2026 trade and rank the traders.

THE MODEL, in one paragraph
--------------------------
A trade is graded as an asset swap: what the players you RECEIVED have
produced since the trade, against what the players you GAVE UP have produced
over the same stretch. Both sides are counted over the full window from the
trade to the end of the season -- weeks already played at their actual points,
weeks still to come at ESPN's projection, playoff weeks included when that
manager is in the playoff field -- and regardless of who holds the player now.

Only weeks the player spent in a STARTING lineup count. Points scored on a
bench never helped anyone, and a season total quietly includes byes, injuries
and benchings that had nothing to do with the trade. A player nobody could
start is worth nothing here, which is the honest answer.

Production counts above positional replacement, because a lineup has fixed
slots: an acquired player is only worth what he adds over the man he displaced.
Without that, any 2-for-1 grades as a landslide purely because two starters
out-score one.

Why the full window and not just the weeks you held him: an earlier version
counted only points banked while a player stayed on your roster, which meant
flipping an asset read as having received nothing. It handed a D to the manager
who turned two weeks of Justin Jefferson into a three-player package, and
ranked the league's three busiest traders 5th, 6th and 8th. Value that gets
converted into another trade is not value lost; the trade it was converted into
is graded on its own terms.

Margin, not absolute haul: two managers swapping big names both post huge
totals while nothing was really gained. A margin near zero is a fair trade and
grades out around B, which is the honest answer.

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

    # Points per player-week, independent of who owned him. League box scores
    # are authoritative; the public PPR feed covers weeks he sat on waivers.
    pts = {}
    for pid, v in (pub or {}).items():
        for w, s in (v.get("actual") or {}).items():
            pts[(int(w), pid)] = s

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
        pts[(int(r["week"]), str(r["player_id"]))] = float(r["points"])

    # Current rosters decide who is still held and still starting. Week
    # `through` cannot answer that for a trade made this week.
    cur = {}
    cur_rows = load("current_roster_2026.csv", required=False)
    for r in cur_rows or []:
        cur[str(r["player_id"])] = {"team_id": int(r["team_id"]),
                                    "started": r["started"] == "1"}
    if not cur:   # fall back to the last completed week
        for (w, pid), e in wk.items():
            if w == through:
                cur[pid] = {"team_id": e["team_id"], "started": e["started"]}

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

                # The asset is valued from the trade onward, wherever he ends
                # up. A player flipped on is still value this trade delivered.
                eff = next((w for w in range(trade_week, through + 1)
                            if wk.get((w, pid), {}).get("team_id") == team_id),
                           trade_week)

                bp = base.get(pos, 0.0)
                window = [w for w in range(eff, through + 1)]
                # Started weeks only, under whoever held him. Bench points and
                # weeks he did not play are not value this trade delivered.
                started_weeks = [w for w in window
                                 if wk.get((w, pid), {}).get("started")]
                starter_pts = sum(pts.get((w, pid), 0.0) for w in started_weeks)
                starter_vor = starter_pts - bp * len(started_weeks)
                raw_pts = sum(pts.get((w, pid), 0.0) for w in window)

                weeks_started = len(started_weeks)
                weeks_held = 0
                for w in window:
                    e = wk.get((w, pid))
                    if not e or e["team_id"] != team_id:
                        break
                    weeks_held += 1

                # Future: only players still on this roster AND still starting.
                still_here = cur.get(pid, {}).get("team_id") == team_id
                starting_now = cur.get(pid, {}).get("started", False)
                pp = ((pub or {}).get(pid) or {}).get("proj") or {}
                weeks = horizon_reg + (horizon_post if team_id in field else [])
                proj_rest = sum(pp.get(str(w), 0) or 0 for w in weeks)
                # A player riding a bench costs his owner nothing going
                # forward, so he must not be charged a replacement penalty.
                holder_in_field = cur.get(pid, {}).get("team_id") in field
                proj_vor = (proj_rest - bp * len(weeks)) if starting_now else 0.0
                if starting_now and not holder_in_field:
                    proj_rest = sum(pp.get(str(w), 0) or 0 for w in horizon_reg)
                    proj_vor = proj_rest - bp * len(horizon_reg)
                # The playoff slice on its own, so a card can say whether a
                # trade actually helps in the weeks that decide anything. It is
                # zero unless this manager still holds him, still starts him,
                # and is in the playoff field at all.
                proj_vor_post = (
                    sum(pp.get(str(w), 0) or 0 for w in horizon_post) - bp * len(horizon_post)
                    if (still_here and starting_now and team_id in field) else 0.0)

                received.append({
                    "pid": pid, "player": name, "pos": pos,
                    "starter_pts": round(starter_pts, 1),
                    "raw_pts": round(raw_pts, 1),
                    "weeks_held": weeks_held, "weeks_started": weeks_started,
                    "proj_rest": round(proj_rest, 1),
                    "starter_vor": round(starter_vor, 1),
                    "proj_vor": round(proj_vor, 1),
                    "replacement_ppg": bp,
                    "proj_vor_post": round(proj_vor_post, 1),
                    "still_rostered": bool(still_here),
                    "benched": bool(still_here and not starting_now),
                })
                realized += starter_vor
                future += proj_vor

            received.sort(key=lambda p: -(p["starter_vor"] + p["proj_vor"]))
            given = [str(r["player_id"]) for r in rows
                     if int(r["from_team_id"]) == team_id]
            sides.append({
                "team_id": team_id, "manager": mgr,
                "received": received, "given": given,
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

    # ---- trade chains -------------------------------------------------- #
    # A manager's trades belong to the same chain when a player picked up in
    # one is spent in another. The chain's value is the sum of its trades'
    # nets, which telescopes down to what the original assets eventually
    # became: everything acquired and then flipped on cancels itself out.
    chains = []
    by_mgr = collections.defaultdict(list)
    for ti, tr in enumerate(trades):
        for s in tr["sides"]:
            by_mgr[s["manager"]].append((ti, tr, s))

    for manager, entries in by_mgr.items():
        parent = {ti: ti for ti, _, _ in entries}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for ti, tr_i, s_i in entries:
            got = {p["pid"] for p in s_i["received"]}
            for tj, tr_j, s_j in entries:
                if ti != tj and got & set(s_j["given"]):
                    union(ti, tj)

        groups = collections.defaultdict(list)
        for ti, tr, s in entries:
            groups[find(ti)].append((tr, s))

        for members in groups.values():
            if len(members) < 2:
                continue                      # a lone trade is not a chain
            # Walk the chain in order. A multiset difference gets this wrong
            # whenever a player is traded away and later re-acquired: he
            # cancels himself out and vanishes from the chain's end state.
            members.sort(key=lambda m: (m[0]["week"], m[0]["trade_id"]))
            info, held, seed, flipped = {}, [], [], []
            for tr, s in members:
                for p in s["received"]:
                    info[p["pid"]] = p
                for pid in s["given"]:
                    if pid in held:
                        held.remove(pid)
                        flipped.append(pid)   # acquired here, spent later
                    else:
                        seed.append(pid)      # came from the draft or waivers
                for p in s["received"]:
                    if p["pid"] not in held:
                        held.append(p["pid"])
            final = held
            chains.append({
                "manager": manager,
                "trades": len(members),
                "weeks": [m[0]["week"] for m in members],
                "net": round(sum(m[1]["net"] for m in members), 1),
                "started_with": [player_name(pid)[0] for pid in seed],
                "ended_with": [info[pid]["player"] for pid in final if pid in info],
                "passed_through": [info[pid]["player"] for pid in flipped
                                   if pid in info],
            })
    chains.sort(key=lambda c: -abs(c["net"]))

    # ---- per-manager summary -------------------------------------------- #
    # The same chronological walk the chains use, but across everything one
    # manager did, so a card can say what they spent and what they still hold.
    standing_by = {s["manager"]: s for s in (season.get("standings") or [])}
    games_left = max(0, reg_weeks - through)

    def eliminated(st):
        """True only when the maths actually rules a team out.

        A team can still win every remaining game, and nobody can lose a win
        already banked. So a team is out when enough rivals have already
        banked more wins than this team could finish with.
        """
        if not st:
            return False
        ceiling = (st.get("wins") or 0) + games_left
        ahead = sum(1 for o in (season.get("standings") or [])
                    if o is not st and (o.get("wins") or 0) > ceiling)
        return ahead >= playoff_teams

    cards = []
    for manager, entries in by_mgr.items():
        seq = sorted(entries, key=lambda e: (e[1]["week"], e[1]["trade_id"]))
        info, held, spent, flipped, playoff_value = {}, [], [], [], 0.0
        for _, tr, s in seq:
            for p in s["received"]:
                info[p["pid"]] = p
            for pid in s["given"]:
                if pid in held:
                    held.remove(pid)
                    flipped.append(pid)
                else:
                    spent.append(pid)
            for p in s["received"]:
                if p["pid"] not in held:
                    held.append(p["pid"])
                playoff_value += p.get("proj_vor_post") or 0.0
        st = standing_by.get(manager, {})
        row = next((x for x in traders if x["manager"] == manager), None)
        cards.append({
            "manager": manager,
            "trades": row["trades"] if row else 0,
            "net": row["total_net"] if row else 0.0,
            "grade": row["grade"] if row else "",
            "record": f"{st.get('wins', 0)}-{st.get('losses', 0)}",
            "standing": st.get("standing"),
            "in_field": bool(st.get("standing") and int(st["standing"]) <= playoff_teams),
            "eliminated": eliminated(st),
            "games_left": games_left,
            "spent": [player_name(pid)[0] for pid in spent],
            "flipped": [info[pid]["player"] for pid in flipped if pid in info],
            "holds": [info[pid]["player"] for pid in held if pid in info],
            "playoff_value": round(playoff_value, 1),
        })
    # Standing pat is a choice, so it gets a card too.
    for manager in sorted({s["manager"] for s in (season.get("standings") or [])
                           if s.get("manager")} - set(by_mgr)):
        st = standing_by.get(manager, {})
        cards.append({
            "manager": manager, "trades": 0, "net": 0.0, "grade": "",
            "record": f"{st.get('wins', 0)}-{st.get('losses', 0)}",
            "standing": st.get("standing"),
            "in_field": bool(st.get("standing") and int(st["standing"]) <= playoff_teams),
            "eliminated": eliminated(st),
            "games_left": games_left,
            "spent": [], "flipped": [], "holds": [], "playoff_value": 0.0,
        })
    cards.sort(key=lambda c: (-c["trades"], -c["net"]))

    # ---- superlatives ---------------------------------------------------- #
    # Every two-team trade is zero sum here, so the best deal anyone made and
    # the worst deal anyone made are necessarily the same transaction seen
    # from both ends. Said plainly on the page rather than hidden.
    flat = [(s, tr) for tr in trades for s in tr["sides"]]
    players = [(p, s, tr) for s, tr in flat for p in s["received"]]
    one_trade = [t for t in traders if t["trades"] == 1]
    busiest = max(traders, key=lambda t: t["trades"]) if traders else None

    def side_card(s, tr, label):
        other = next((o for o in tr["sides"] if o["team_id"] != s["team_id"]), None)
        return {
            "label": label, "manager": s["manager"], "week": tr["week"],
            "net": s["net"], "grade": s["grade"],
            "got": [p["player"] for p in s["received"]],
            "gave": [p["player"] for p in (other["received"] if other else [])],
            "versus": other["manager"] if other else "",
        }

    best = max(flat, key=lambda x: x[0]["net"]) if flat else None
    worst = min(flat, key=lambda x: x[0]["net"]) if flat else None
    top_player = max(players, key=lambda x: x[0]["starter_vor"] + x[0]["proj_vor"]) if players else None
    bust = min(players, key=lambda x: x[0]["starter_vor"] + x[0]["proj_vor"]) if players else None

    superlatives = {
        "best_trade": side_card(*best, "Best Trade") if best else None,
        "worst_trade": side_card(*worst, "Worst Trade") if worst else None,
        "same_deal": bool(best and worst and best[1]["trade_id"] == worst[1]["trade_id"]),
        "best_player": ({"player": top_player[0]["player"], "pos": top_player[0]["pos"],
                         "manager": top_player[1]["manager"], "week": top_player[2]["week"],
                         "value": round(top_player[0]["starter_vor"] + top_player[0]["proj_vor"], 1),
                         "value_so_far": top_player[0]["starter_vor"],
                         "value_ahead": top_player[0]["proj_vor"],
                         "points": top_player[0]["starter_pts"]} if top_player else None),
        "bust": ({"player": bust[0]["player"], "pos": bust[0]["pos"],
                  "manager": bust[1]["manager"], "week": bust[2]["week"],
                  "value": round(bust[0]["starter_vor"] + bust[0]["proj_vor"], 1),
                  "value_so_far": bust[0]["starter_vor"],
                  "value_ahead": bust[0]["proj_vor"],
                  "points": bust[0]["starter_pts"]} if bust else None),
        "busiest": ({"manager": busiest["manager"], "trades": busiest["trades"],
                     "net": busiest["total_net"]} if busiest else None),
        "one_and_done": (max(one_trade, key=lambda t: t["total_net"]) if one_trade else None),
    }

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
            "source_counts": dict(collections.Counter(
                r.get("source", "unknown") for r in trades_raw)),
            "managers_who_traded": len(traders),
            "no_trade_managers": sorted(
                {s["manager"] for s in (season.get("standings") or [])
                 if s.get("manager")} - set(agg)) if season.get("standings") else [],
        },
        "trades": trades,
        "traders": traders,
        "chains": chains,
        "superlatives": superlatives,
        "manager_cards": cards,
    }
    path = os.path.join(DATA, "trade_analysis.json")
    json.dump(out, open(path, "w"), indent=1)
    print(f"wrote {path}")
    print(f"  {len(trades)} trades graded; player lists by source: "
          f"{out['meta']['source_counts']}")
    print(f"  through week {through}; remaining {horizon_reg}, playoffs {horizon_post}")
    for t in trades:
        s = " vs ".join(f"{x['manager']} {x['net']:+.0f} ({x['grade']})" for x in t["sides"])
        print(f"  wk{t['week']:>2}  {s}")
    print("  chains:")
    for c in chains:
        print(f"   {c['manager']:<17} wks{c['weeks']} {c['net']:>+7}  "
              f"{', '.join(c['started_with'])}  ->  {', '.join(c['ended_with'])}")
    print("  traders:")
    for t in traders:
        print(f"   {t['rank']:>2}. {t['manager']:<18} {t['total_net']:+8.1f} "
              f"over {t['trades']} trade(s)  {t['grade']}")


if __name__ == "__main__":
    main()

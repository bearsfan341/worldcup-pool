"""Turn the curated 2026 trade list into the per-player rows the grader reads.

ESPN only serves the player lists of trades the authenticated team was part of
-- 6 of 16 this season -- so the authoritative record is data/trades_2026_source.csv,
assembled from the league's own trade-confirmation emails and cross-checked
against ESPN's item data everywhere both exist. The `source` column records
where each trade came from, so the page can be honest about it.

Writes data/trades_2026.csv (overwriting the partial API pull).
"""
import csv
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")

SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b")


def key(name):
    n = (name or "").lower().replace("&", "and")
    n = re.sub(r"[.'`’-]", "", n)
    n = SUFFIX.sub("", n)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", n)).strip()


def main():
    teams = {}
    with open(os.path.join(DATA, "owner_map.csv")) as f:
        for r in csv.DictReader(f):
            teams[r["canonical_manager"]] = int(r["team_id"])

    # Name -> id, preferring players actually rostered this season.
    index = {}
    import json
    pub = json.load(open(os.path.join(DATA, "public_players_2026.json")))
    for pid, v in pub.items():
        index.setdefault(key(v.get("name")), pid)
    ros_path = os.path.join(DATA, "ros_2026.json")
    if os.path.exists(ros_path):
        for pid, v in json.load(open(ros_path)).items():
            index.setdefault(key(v.get("name")), pid)
    with open(os.path.join(DATA, "weekly_2026.csv")) as f:
        for r in csv.DictReader(f):
            index[key(r["player"])] = r["player_id"]      # rostered wins

    rows, unresolved = [], []
    with open(os.path.join(DATA, "trades_2026_source.csv")) as f:
        for n, t in enumerate(csv.DictReader(f), 1):
            tid = f"{t['date']}-{n:02d}"
            a, b = t["team_a"], t["team_b"]
            for mgr_to, mgr_from, players in ((a, b, t["to_a"]), (b, a, t["to_b"])):
                for name in filter(None, players.split("|")):
                    pid = index.get(key(name))
                    if not pid:
                        unresolved.append((tid, name))
                        continue
                    rows.append({
                        "trade_id": tid, "date_epoch_ms": "", "scoring_period": t["week"],
                        "from_team_id": teams[mgr_from], "from_manager": mgr_from,
                        "to_team_id": teams[mgr_to], "to_manager": mgr_to,
                        "player_id": pid, "source": t["source"],
                    })

    if unresolved:
        print("UNRESOLVED PLAYER NAMES -- fix these before trusting the grades:")
        for tid, name in unresolved:
            print(f"  {tid}  {name}")
        sys.exit(1)

    out = os.path.join(DATA, "trades_2026.csv")
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {out}: {len(rows)} player moves across "
          f"{len({r['trade_id'] for r in rows})} trades, all names resolved")


if __name__ == "__main__":
    main()

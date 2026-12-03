"""Inject the trade analysis into docs/index.html between its data markers.

Emits a trimmed payload rather than the whole analysis file: the page needs a
fraction of what the grader computes, and index.html is already large.

Caution: this rewrites the TRADE_DATA block wholesale, so any hand edit
anchored on `var TRADES = null;` will silently no-op once this has run.
"""
import json
import os
import pathlib

BASE = pathlib.Path(__file__).resolve().parents[2]
DATA = BASE / "fantasy" / "data"
PAGE = BASE / "docs" / "index.html"
START, END = "/* TRADE_DATA_START */", "/* TRADE_DATA_END */"


def main():
    a = json.loads((DATA / "trade_analysis.json").read_text())
    m = a["meta"]
    payload = {
        "meta": {
            "trades_found": m["trades_found"],
            "graded_through_week": m["graded_through_week"],
            "replacement_ppg": m["replacement_ppg"],
            "no_trade_managers": m.get("no_trade_managers") or [],
            "playoff_weeks": m.get("playoff_weeks") or [],
            "reg_season_weeks": m.get("reg_season_weeks"),
        },
        "traders": [{k: t[k] for k in ("rank", "manager", "total_net", "grade", "trades")}
                    for t in a["traders"]],
        "superlatives": a["superlatives"],
        "manager_cards": a["manager_cards"],
        "trades": [{
            "week": t["week"],
            "sides": [{"manager": s["manager"], "net": s["net"], "grade": s["grade"],
                       "received": [{"player": p["player"]} for p in s["received"]]}
                      for s in t["sides"]],
        } for t in a["trades"]],
    }

    html = PAGE.read_text()
    i, j = html.index(START), html.index(END)
    block = (f"{START}\n  var TRADES = "
             + json.dumps(payload, separators=(",", ":"))
             + ";\n  ")
    before = len(html)
    html = html[:i] + block + html[j:]
    assert html.count(START) == 1 and html.count(END) == 1, "markers damaged"
    PAGE.write_text(html)
    print(f"injected {len(json.dumps(payload)):,} bytes of trade data "
          f"({len(payload['trades'])} trades, {len(payload['traders'])} traders); "
          f"page {before:,} -> {len(html):,} bytes")


if __name__ == "__main__":
    main()

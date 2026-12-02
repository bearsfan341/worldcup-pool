"""Resolve ESPN credentials from the environment first, then local config.py.

Two callers, two homes for the secret, neither in the repository:

  GitHub Actions  -> encrypted repo secrets arrive as ESPN_SWID / ESPN_S2
  a local run     -> fantasy/config.py, which is gitignored

The environment wins so a workflow never depends on a file that is not
checked in. LEAGUE_ID is not a secret, so it has a default and can be
overridden either way.
"""
import os

DEFAULT_LEAGUE_ID = 684189


def load():
    """Return (league_id, swid, espn_s2) or exit with an actionable message."""
    swid = os.environ.get("ESPN_SWID")
    s2 = os.environ.get("ESPN_S2")
    league = os.environ.get("ESPN_LEAGUE_ID")

    if swid and s2:
        return int(league or DEFAULT_LEAGUE_ID), swid, s2

    try:
        from config import LEAGUE_ID, SWID, ESPN_S2  # noqa: PLC0415
        return LEAGUE_ID, SWID, ESPN_S2
    except ImportError:
        raise SystemExit(
            "No ESPN credentials found.\n"
            "  In CI:    set the ESPN_SWID and ESPN_S2 repository secrets.\n"
            "  Locally:  create fantasy/config.py (gitignored) with\n"
            "              LEAGUE_ID = 684189\n"
            '              SWID = "{...}"\n'
            '              ESPN_S2 = "..."\n'
        ) from None

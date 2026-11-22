"""X bot -> analysis bridge on a synthetic bot database (no network: posts carry no media)."""

import json
import os
import sqlite3

from ftf import extract
from ftf.intake import xposts

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "materials")


def _bot_db(path):
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE posts (post_id TEXT PRIMARY KEY, text TEXT, author_id TEXT, author_username TEXT,
                   author_name TEXT, created_at TEXT, lang TEXT, url TEXT, media TEXT, links TEXT, mention_id TEXT,
                   tagged_by_id TEXT, tagged_by_username TEXT, tagged_at TEXT, saved_at TEXT, notified_at TEXT,
                   raw TEXT)""")
    rows = [
        ("101", "Platforma X: zysk bez ryzyka. Wpłać 1000 zł!", "777", ["https://zysk-alpha.example/?a=1"]),
        ("102", "Olej na stawy, który ukrywają lekarze.", "999", ["https://stawy-cud.example/a"]),
        ("103", "Ostatnie sztuki oleju na stawy!", "999", ["https://stawy-cud.example/b"]),
        ("104", "Piękna pogoda w Gdańsku.", "555", []),
    ]
    for pid, text, author, links in rows:
        con.execute(
            "INSERT INTO posts (post_id, text, author_id, url, media, links, mention_id, tagged_by_id, "
            "tagged_at, raw) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                pid,
                text,
                author,
                f"https://x.com/i/status/{pid}",
                "[]",
                json.dumps(links),
                "m" + pid,
                "42",
                f"2026-11-21T10:0{pid[-1]}:00Z",
                "{}",
            ),
        )
    con.commit()
    con.close()


def test_reported_posts_join_campaigns_and_results_are_written_back(tmp_path):
    base = str(tmp_path / "base")
    extract.run(extract.Context(FIXTURES, base, False), 1)
    db = str(tmp_path / "xbot.db")
    _bot_db(db)
    n = xposts.run_once(
        xposts.SQLiteSource(db),
        str(tmp_path / "intake"),
        [base],
        str(tmp_path / "runs"),
        limit=50,
        run_ocr=False,
        rdap=None,
    )
    assert n == 4
    con = sqlite3.connect(db)
    got = {
        pid: (dec, cid) for pid, dec, cid in con.execute("SELECT post_id, campaign_decision, campaign_id FROM posts")
    }
    assert got["101"][0] == "attach"  # same landing domain as a known campaign
    assert got["102"][0] == got["103"][0] == "new_with_reports" and got["102"][1] == got["103"][1]
    assert got["104"] == ("new", None)
    assert all(row[0] for row in con.execute("SELECT analyzed_at FROM posts"))
    # second pass: nothing left to analyse
    assert (
        xposts.run_once(
            xposts.SQLiteSource(db),
            str(tmp_path / "intake"),
            [base],
            str(tmp_path / "runs"),
            limit=50,
            run_ocr=False,
            rdap=None,
        )
        == 0
    )

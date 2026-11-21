"""Convert a downloaded public dataset into feature records (see ftf/adapters/).

  .venv/bin/python -I eval/adapt.py purino      SRC OUT [--limit N]
  .venv/bin/python -I eval/adapt.py phreshphish SRC OUT HTML_DIR [--limit N] [--shards a,b]
  .venv/bin/python -I eval/adapt.py netlab      SRC OUT [--per-case N]

Run with -I (isolated mode): the data directories hold untrusted content, so
neither the current directory nor the data directory may end up on sys.path.
The project root is added explicitly.
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("dataset", choices=["purino", "phreshphish", "netlab"])
    p.add_argument("src")
    p.add_argument("out")
    p.add_argument("html_dir", nargs="?")
    p.add_argument("--limit", type=int)
    p.add_argument("--per-case", type=int)
    p.add_argument("--shards")
    p.add_argument("--jobs", type=int, default=6)
    a = p.parse_args()
    t0 = time.time()
    if a.dataset == "purino":
        from ftf.adapters import purino
        print(purino.run(a.src, a.out, a.limit, a.jobs), "records")
    elif a.dataset == "phreshphish":
        from ftf.adapters import phreshphish
        n, skipped = phreshphish.run(a.src, a.out, a.html_dir, a.limit, a.jobs,
                                     a.shards.split(",") if a.shards else None)
        print(n, "records,", skipped, "skipped (empty or > 2 MB HTML)")
    else:
        from ftf.adapters import netlab
        print(netlab.run(a.src, a.out, a.per_case), "records")
    print(f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()

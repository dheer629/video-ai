"""VideoStudioWorker: runs queued jobs (renders, proxies) outside the editor process."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")       # text cards are drawn with Qt, no window needed

from studio.core import Studio  # noqa: E402
from studio import jobs  # noqa: E402


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="VideoStudioWorker")
    p.add_argument("--root", default="")
    p.add_argument("--once", action="store_true", help="run queued jobs then exit")
    a = p.parse_args(argv)
    st = Studio(a.root or None)
    n = jobs.serve(st, once=a.once)
    st.log("worker exiting after %d job(s)" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())

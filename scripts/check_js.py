"""Fail when a script declares the same top-level function twice.

`node --check` accepts this, and the browser silently keeps the last one, which is how
a merge once left the game page calling the jobs rail's helper.
"""

import re
import sys
from collections import Counter


def main(paths: list[str]) -> int:
    bad = False
    for path in paths:
        with open(path, encoding="utf-8") as f:
            names = re.findall(r"^(?:async\s+)?function\s+([A-Za-z0-9_$]+)", f.read(), re.M)
        dups = sorted(n for n, c in Counter(names).items() if c > 1)
        if dups:
            print(f"{path} declares these functions more than once (the last one wins): {', '.join(dups)}")
            bad = True
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

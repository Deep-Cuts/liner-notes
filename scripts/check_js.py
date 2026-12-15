"""Catch two slips in the page script that `node --check` accepts.

A top-level function declared twice: the browser silently keeps the last one, which is how
a merge once left the game page calling the jobs rail's helper.

`x ? h(...) : null` handed straight to the DOM's replaceChildren, append or prepend: h()
skips a null child, but the DOM writes it out as the text "null", which is how a search dialog once
showed "nullnull" above its results. Filter such a list (`.filter(Boolean)`) or wrap it in h().
"""

import re
import sys
from collections import Counter

DOM_CALL = re.compile(r"\.(replaceChildren|append|prepend)\(")
EMPTY_BRANCH = re.compile(r"\?.*:\s*(null|undefined|false)\s*$", re.S)


def _close(text: str, i: int, open_: str = "(", close: str = ")") -> int:
    """The index just past the bracket that closes the one opened before `i`, skipping strings."""
    depth, q = 1, None
    while depth and i < len(text):
        c = text[i]
        if q:
            if c == "\\":
                i += 1
            elif c == q:
                q = None
        elif c in "\"'`":
            q = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        i += 1
    return i


def _top_args(text: str) -> list[str]:
    """The arguments of a call, split at its own commas: what is nested stays whole, as "()"."""
    out, cur, i = [], "", 0
    while i < len(text):
        c = text[i]
        if c in "\"'`([{":
            end = _close(text, i + 1) if c in "([{" else text.index(c, i + 1) + 1
            cur += "()" if c in "([{" else '""'
            i = end
            continue
        if c == ",":
            out.append(cur)
            cur = ""
        else:
            cur += c
        i += 1
    out.append(cur)
    return [a.strip() for a in out]


def null_children(source: str) -> list[int]:
    """Lines where a DOM call is handed a branch that can be null."""
    lines = []
    for m in DOM_CALL.finditer(source):
        args = source[m.end():_close(source, m.end()) - 1]
        if any(EMPTY_BRANCH.search(a) for a in _top_args(args)):
            lines.append(source.count("\n", 0, m.start()) + 1)
    return lines


def main(paths: list[str]) -> int:
    bad = False
    for path in paths:
        with open(path, encoding="utf-8") as f:
            source = f.read()
        names = re.findall(r"^(?:async\s+)?function\s+([A-Za-z0-9_$]+)", source, re.M)
        dups = sorted(n for n, c in Counter(names).items() if c > 1)
        if dups:
            print(f"{path} declares these functions more than once (the last one wins): {', '.join(dups)}")
            bad = True
        for line in null_children(source):
            print(f"{path}:{line}: a child that can be null goes straight to the DOM, which shows it as "
                  "\"null\"; filter the list or wrap it in h()")
            bad = True
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

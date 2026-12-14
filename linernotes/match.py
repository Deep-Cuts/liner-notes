"""Matching library games to Wikidata items by name, year and platform.

Every name a Wikidata item has (label and aliases, English and
multilingual) is normalised the same way as the game's own names, and
compared:

- an exact normalised match scores 1.0;
- otherwise the share of words in common, which must also agree on every
  number (so "Tin Knight 2" never matches "Tin Knight 3", and "II" equals "2");
- the release year breaks ties, and a year more than two apart costs points,
  but an exact name always ranks above a partial one;
- a longer title whose extra words mark another edition ("Turbo", "DX",
  "Deluxe") is a different game, not a containment.

A game matches only when its best candidate clears the threshold and beats
the runner-up; otherwise it is left unmatched with its near misses kept, so
the game page can offer them. A pinned choice is never overwritten.
"""

from __future__ import annotations

import re
import unicodedata

ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7",
         "viii": "8", "ix": "9", "x": "10", "xi": "11", "xii": "12", "xiii": "13"}
STOP = {"the", "a", "an", "of", "and", "edition", "version", "game"}
THRESHOLD = 0.86
EDITION = {"turbo", "deluxe", "dx", "plus", "special", "remix", "championship", "hyper", "ex",
           "gold", "ultimate", "complete", "collection", "anniversary", "remastered", "hd",
           "redux", "director", "directors", "cut", "arrange", "arranged", "remake", "returns"}
POSSESSIVE_RE = re.compile(r"^\s*[A-Z][\w.]*(?:\s[A-Z][\w.]*)?['’]s\s+(?=\S)")
TAG_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def tokens(name: str) -> list[str]:
    s = fold(TAG_RE.sub(" ", name)).lower()
    s = s.replace("&", " and ").replace("+", " plus ")
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s)
    s = re.sub(r"[’'`´]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    out = []
    for t in s.split():
        t = ROMAN.get(t, t)
        out.append(t)
    # "The Hollow Family" and "Hollow Family, The" both lose the article.
    while out and out[0] in ("the", "a", "an"):
        out.pop(0)
    while out and out[-1] in ("the", "a", "an"):
        out.pop()
    return out


def key(name: str) -> str:
    return "".join(tokens(name))


def numbers(toks: list[str]) -> set[str]:
    return {t for t in toks if t.isdigit() and len(t) <= 4}


def similarity(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    if "".join(a) == "".join(b):
        return 1.0
    if numbers(a) != numbers(b):
        return 0.0
    sa = {t for t in a if t not in STOP}
    sb = {t for t in b if t not in STOP}
    if not sa or not sb:
        return 0.0
    common = len(sa & sb)
    # Containment of the shorter title in the longer one counts for most of
    # it: "Wren: Lantern's Wake" vs "The Saga of Wren: Lantern's Wake".
    # Only when the shorter one is most of the longer: "Iron Owl" is its own
    # game, not "Iron Owl Solid: The Twin Moons".
    small, big = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    if common == len(small) and len(small) >= 2:
        ratio = len(small) / len(big)
        score = 0.88 + 0.1 * ratio if ratio >= 0.6 else 0.5 + 0.3 * ratio
        if (big - small) & EDITION:
            return min(0.8, score)  # "Rooftop Fighter II Turbo" is not "Rooftop Fighter II"
        return score
    return common / len(sa | sb)


def game_names(game: dict) -> list[str]:
    names = [game.get("name") or ""]
    path = game.get("path") or ""
    stem = path.rsplit("/", 1)[-1]
    if "." in stem and not stem.startswith("."):
        stem = stem.rsplit(".", 1)[0]
    from .library import name_from_file
    alt = name_from_file(stem)
    if alt and alt not in names:
        names.append(alt)
    # "Title: Subtitle" and "Title - Subtitle" are often filed as either.
    more = []
    for n in names:
        # "Acme's Lamplighter" is filed as "Lamplighter".
        stripped = POSSESSIVE_RE.sub("", n)
        if stripped != n:
            more.append(stripped)
        if " - " in n:
            more.append(n.replace(" - ", ": "))
        if ": " in n:
            more.append(n.replace(": ", " - "))
    return [n for n in dict.fromkeys(names + more) if n]


class Index:
    """A system's Wikidata catalogue, indexed for matching."""

    def __init__(self, catalog: list[dict]):
        self.items = catalog
        self.exact: dict[str, list[int]] = {}
        self.by_token: dict[str, set[int]] = {}
        self.toks: list[list[list[str]]] = []
        for i, item in enumerate(catalog):
            per = []
            names = list(item.get("names", []))
            # "Disney's Tarzan: Return to the Jungle" is also dumped as "Tarzan - Return to the
            # Jungle", as a game named for its maker is filed without it (game_names).
            names += [s for s in (POSSESSIVE_RE.sub("", n) for n in names) if s not in names]
            for n in names:
                t = tokens(n)
                if not t:
                    continue
                per.append(t)
                if i not in self.exact.get("".join(t), ()):
                    self.exact.setdefault("".join(t), []).append(i)
                for w in t:
                    if w not in STOP:
                        self.by_token.setdefault(w, set()).add(i)
            self.toks.append(per)

    def candidates(self, game: dict, limit: int = 5) -> list[dict]:
        year = game.get("year")
        scored: dict[int, float] = {}
        for name in game_names(game):
            t = tokens(name)
            if not t:
                continue
            for i in self.exact.get("".join(t), []):
                scored[i] = max(scored.get(i, 0), 1.0)
            pool: set[int] = set()
            for w in t:
                if w not in STOP and len(self.by_token.get(w, ())) < 400:
                    pool |= self.by_token.get(w, set())
            for i in pool:
                best = max((similarity(t, ct) for ct in self.toks[i]), default=0.0)
                if best > scored.get(i, 0):
                    scored[i] = best
        out = []
        for i, score in scored.items():
            item = self.items[i]
            iy = item.get("year")
            adj = score
            if year and iy:
                gap = abs(int(year) - int(iy))
                if gap > 2:
                    adj -= min(0.12, 0.02 * gap)
                else:
                    adj += 0.01 * (2 - gap)
            out.append({"qid": item["qid"], "label": item["names"][0], "year": iy,
                        "enwiki": item.get("enwiki"), "score": round(adj, 3),
                        "exact": score >= 1.0})
        # An exact name beats a partial one whatever the years say.
        out.sort(key=lambda c: (not c["exact"], -c["score"], c["year"] or 9999))
        return out[:limit]

    def match(self, game: dict) -> tuple[dict | None, list[dict]]:
        cands = self.candidates(game)
        if not cands:
            return None, []
        best = cands[0]
        if best["score"] < THRESHOLD and not best["exact"]:
            return None, cands
        peers = [c for c in cands if c["exact"] == best["exact"]]
        if len(peers) > 1 and peers[1]["score"] >= best["score"] - 0.005:
            # Two items look the same (a remake with the same name, or a
            # duplicate item); prefer the one with an article, else give up.
            tied = [c for c in peers if c["score"] >= best["score"] - 0.005]
            with_article = [c for c in tied if c.get("enwiki")]
            if len(with_article) == 1:
                return with_article[0], cands
            return None, cands
        return best, cands

# Test fixtures

- `tennis-for-two.html`: the English Wikipedia article
  [Tennis for Two](https://en.wikipedia.org/wiki/Tennis_for_Two), revision
  1369467010, as the Wikimedia REST API serves it (Parsoid HTML). Text by
  Wikipedia contributors, licensed
  [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Used to test
  how articles are reduced to their prose.
- `sparql-pdp1.json`: Wikidata Query Service results for the games filed
  under the PDP-1 (Spacewar! and Expensive Planetarium). Wikidata data is
  CC0.
- `describe-spacewar.json`: what `wikidata.describe` returned for Spacewar!
  (Q782919). CC0.

No ROMs are kept here: cartridge tests build their headers in code.

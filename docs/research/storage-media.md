# Storage media: cards, the library and where games live

Settled with the owner on 2026-12-14. Built the same day as `storage.py` and the Storage page, in the
"crate" look the owner picked from three mocks: the library as the home copy, cards as SD cards
with a paper label, a card's page laid out like a game's, and a reader that fills a card.

## Devices and storage are two things

- A **device** is a set of general capabilities: what you hold and play on (an Anbernic RG40XXV,
  a Steam Deck, a PC with RetroArch). Its profile says its controls, screens and chip
  (`needs.py`), and so which games suit it. A device has no games of its own.
- **Storage** is where games sit: an SD card, a handheld's own boot card, a USB stick, the
  server's library. A card is independent of any device. It moves between handhelds and
  readers, and the boot card in a handheld is storage like any other.

## Identifying a card

Each card carries a small **label file** Liner Notes writes at the top of its game partition
(`.liner-notes-card`): a random id and a name you give it ("Blue 128"). It is the main key because
any reader can see it. Two clues back it up:

- the card's own **CID serial** (the SD standard's fixed maker, product and 32-bit serial), which
  survives a reformat but only shows through a native SD slot such as a handheld's, never through
  a USB card reader (a SanDisk SDDR-B751 reports its own serial for every card);
- the **volume id** (`6137-3439`), which any reader sees but a format changes.

Writing a label is a write to the card: Liner Notes asks first.

## What is kept about a card

- **Last seen**: where and when Liner Notes last read it: by the server (in a handheld over SSH)
  or through a browser (named once per browser, "Desktop", by an id kept in that browser). A fact,
  not a tie to a device.
- **Filled for** (optional): the capability profile that decides what belongs on it, usually a
  device's ("RG40XXV"). This drives the plan and leaves out what won't play.
- **What is on it**, as last read or written, so it can be shown while the card sits in a drawer.

The server's **library** is storage too, the home copy every card holds part of, with its size and
free space beside the cards'.

## Never eager

Liner Notes never polls for cards. A card is read only when you ask: Check or Look at games on a
handheld, a send that is connected anyway, or Fill a card in the browser. A card last seen through
a browser can only be read again from a browser, so the server never tries to reach it.

## Filling a card from a computer

Liner Notes runs on the server and cannot see a card in your computer's reader. The browser can:
in Chrome and Edge on a desktop, a page may ask you to pick a folder and then read and write in it
(the File System Access API). **Fill a card** asks you to pick the card, reads its label (or offers
to write one), compares it with its plan and copies only what is missing or changed, straight from
the server. Chrome can remember the folder so the next fill is one click to allow. Firefox and
Safari can't do this; for them, and for a first fill of a hundred gigabytes, `linernotes card`
still writes a card as a tar.

## Still open

- Reading a card's label over SSH when you Look at games on a handheld, so "seen in the RG40XXV"
  is kept too, with the CID serial a native slot shows.
- A handheld's own page in the same booklet layout (what it is, what suits it, the cards seen in it
  or filled for it), in place of its panel on the Devices page.
- Removing games no longer in the library from a card, when asked.

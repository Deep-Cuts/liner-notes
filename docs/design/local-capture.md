# Local title and gameplay capture

> **Moved, 2026-12-15.** Capture now lives in Picture Disc
> ([Deep-Cuts/picture-disc](https://github.com/Deep-Cuts/picture-disc), design
> in its `docs/design.md`). Captures are made once from verified dumps and
> shared, which reverses this note's "never uploaded or shared". Liner Notes
> runs no cores: it shows Picture Disc frames from the monthly data pack, after
> the library's own pictures and before libretro-thumbnails. The runner, the
> pickers, the measures and the costs below carry over there. Phases 1 to 3
> and 8 to 10 are Picture Disc tasks now, phase 4 (7d28dd5f) was dropped for
> its batch capture (5d668cb2), and phases 5 to 7 stay here, renamed for
> Picture Disc frames. The rest of this note is the 2026-12-14 design as it
> was.

Designed 2026-12-14 for Waybill ae61f65d. Question: when neither the library
nor libretro-thumbnails has a title screen or a gameplay shot for a game,
can each server make its own, from its own copy, by running the game
headless? This note says what gets captured and when, what runs the games,
how a title frame and a gameplay frame are picked without an LLM, what it
costs on a NAS, what may go in the Docker image, how a captured picture is
shown, ranked and rejected, and how to build it in small steps.

Read against `main` at 62f565e. It hooks into
[A dump-backed game catalogue](dump-backed-catalogue.md) and
[User-contributed corrections](corrections.md) where they fit, and follows
the task note of ae61f65d (the 2026-12-12 discussion). Numbers marked
"measured" come from an experiment on this desktop on 2026-12-14 (below):
libretro cores from the libretro buildbot, driven by a stdlib-only Python
frontend, on four freely licensed homebrew ROMs. No ROM of the owner's was
used and rime was not touched. Numbers marked "snapshot" come from a copy of
rime's database another session took at 21:09 the same day. Nothing here
changes code.

## In short

- **Capture fills gaps only.** A game gets a captured title screen or
  gameplay shot only when its library has no screenshots and
  libretro-thumbnails has already been asked and has none of that kind.
  Library pictures, then fetched ones, then captured ones (recorded
  decision). Never for games you don't have: there is no copy to run.
- **The gaps are not where the task note expected.** On rime (snapshot) the
  games with no picture at all are C64 12,858, ZX Spectrum 2,683, Apple II
  823, Amiga 200, DOS 108, and on GB, GBC and NES only 3, 3 and 6.
  GB and NES still come first, because boot-and-wait works best there and
  they prove the runner cheaply; the computers follow, ZX first (recorded
  decision).
- **The runner is a small libretro frontend in stdlib Python** (`ctypes`,
  `zlib`), run as a child process at idle priority with memory and CPU
  limits, so a core that crashes or hangs costs one game, not the server.
  The experiment's frontend and pickers are about 600 lines; Mesen
  segfaulted under it and took only its own process down.
- **Pictures are picked by rules, measured on a sampled frame grid.** The
  title is the screen showing when Start first takes the game somewhere the
  untouched boot never goes (a save-state probe). The gameplay shot is a
  frame far from the title, moving but not fading, with the title's fixed
  logo gone, reached by a reactive input policy (A and Start through still
  screens, walk and jump while it moves) or found in an attract demo. On the
  four test ROMs: 4 titles of 4; gameplay as the first pick for 2, as the
  second for a third, and none (rightly) for the fourth (measured).
- **Pictures match libretro-thumbnails'**: native size (Game Boy 160x144,
  NES 256x240, overscan kept), indexed PNG, 1 to 3.3 KB each (measured).
- **Cost:** about 4 to 5 s of one desktop core per GB or NES game, most of
  it the Python frame analysis, not emulation (gambatte runs a minute of
  Game Boy in 0.13 to 0.18 s). Rime's CPU is not named anywhere in the repo,
  the README or the homelab notes: unknown. The job measures itself and
  paces by its own CPU time.
- **Image:** gambatte (GB, GBC) and fceumm (NES), both GPL-2, about 9 MB
  uncompressed, built at pinned commits in a builder stage (recorded
  decisions). Non-commercial cores (Snes9x, Genesis Plus GX, PicoDrive) are
  never shipped.
- **A bad capture is rejected through corrections**, as a `picture` kind
  that is yours only and never shared (recorded decision).
- **Off by default**, one switch under Settings (recorded decision).
- **Ten phases**, filed as Waybill tasks (listed at the end).

## 1. What gets captured, and when

| Kind | What it is | Matches |
|---|---|---|
| `title` | The title screen as the game shows it before you press Start | libretro's `Named_Titles` |
| `snap` | A frame of play, the game's own or its attract demo | libretro's `Named_Snaps` |

Box art is never captured.

A library game is a candidate for a kind when all of these hold:

- it is not hidden, and its system has a capture core (section 2);
- the library has no screenshots for it (`art.lacks`, the rule fetched
  pictures follow today);
- libretro-thumbnails has no picture of that kind for it: its `art` row is a
  plain miss (`file IS NULL`, `error = ''`), or its system has no libretro
  repository (`boxart.REPOS`), or the owner switched that kind off in
  `picture_kinds`;
- its ROM can be read and hashed (`cartridge.py`'s limits: 96 MB a file,
  64 MB a zip member);
- no capture of that kind is recorded for its ROM's sha1, or the one
  recorded was made by an older runner and nobody chose a frame of it
  (section 8).

When:

- **In the background only**, in a new `capture` lane of `jobs.Runner`,
  looked at on the same hourly schedule as the picture fill
  (`app.ART_EVERY`), after the picture fill has run for the game's system,
  so a game is never captured while libretro may still have it. Best-known
  games first (`history.reading_order`, as `art.order` sorts).
- **Never on view.** A capture takes seconds and a page waits two at most.
  A game page whose game is queued says nothing; the slot fills next time.
- **Only while capture is switched on** (Settings, off by default) and the
  app is not paused (`Service.paused`, which stops every background job).
- **Once per ROM.** Captures are keyed by the ROM file's sha1, so two copies
  share one capture, a rename keeps it, and it lines up with `dumps` and
  corrections, which name dumps by sha1.

Games you don't have, explore mode and item pages get nothing new: there is
no copy to run, and nothing captured ever leaves the install.

### Where the gaps are

Games with no screenshot in the library and no fetched title or snap, per
system (snapshot of rime, 21:09; it counts 33,311 visible games, more than
the 19,036 the task names, so the live library may differ):

| System | No picture at all | Capture core |
|---|---|---|
| C64 | 12,858 | VICE (phase 9) |
| ZX Spectrum | 2,683 | Fuse (phase 8) |
| Apple II | 823 | left open |
| Amiga | 200 | left open (needs a Kickstart ROM the user supplies) |
| DOS | 108 | DOSBox Pure, title screens only (phase 10) |
| GameCube | 6 | none planned |
| NES | 6 | fceumm (phase 1 onward) |
| Mega Drive, PC Engine | 5 each | later, with a GPL core |
| GB, GBC, GBA | 3 each | gambatte (GB, GBC) |
| Others | 1 or 2 each | later |

The owner's cartridge libraries are nearly covered already: romart wrote
libretro and IGDB screenshots into them before it was retired, and on
2026-12-11 it filled the last gaps with emulator screenshots made on the
desktop (homelab notes). Capture matters there for new additions, for
homebrew and prototypes no scraper has, and for other people's libraries.

## 2. The runner

### A libretro frontend in stdlib Python

A libretro core is a shared library with a fixed C API: the frontend sets
callbacks, loads the game and calls `retro_run()` once per frame, and the
core hands each frame to the video refresh callback (`data, width, height,
pitch`, in the pixel format the core chose with
`RETRO_ENVIRONMENT_SET_PIXEL_FORMAT`: 0RGB1555 unless set, else XRGB8888 or
RGB565). `retro_serialize()` and `retro_unserialize()` save and restore the
whole machine in memory (libretro.h, read 2026-12-14). The header is MIT; the
frontend redeclares the few structures it needs and includes nothing.

That is all a capture needs, so the runner is Liner Notes' own:
`linernotes/capture/` with

- `core.py`: load a core with `ctypes.CDLL`; answer the environment calls
  that matter (pixel format, system and save directories, option values,
  `GET_CAN_DUPE`, core options version 0 so cores use `SET_VARIABLES`) and
  refuse the rest; no audio (the batch callback just returns its count);
  input from a set of pressed RetroPad buttons; save and restore states.
  Declare `argtypes` for `retro_serialize` and `retro_unserialize`: without
  them `ctypes` passes the `size_t` length as a 32-bit int (the experiment
  hit this on fceumm: every restore quietly failed).
- `frames.py`: the frame as 0xRRGGBB ints, the per-sample measures
  (section 4), and a PNG writer (indexed when 256 colours or fewer, as
  libretro's are).
- `run.py`: the child process. Arguments: the core, the ROM, the system's
  pinned options, an output folder. It writes the chosen frames and a JSON
  report to stdout, and nothing else anywhere.

Why not an existing frontend:

- **RetroArch** can run headless (`video_driver = "null"`) and has
  `--max-frames=N` ("Runs for the specified number of frames, then exits")
  with `--max-frames-ss` (a screenshot at the end) (RetroArch's
  `retroarch.c`, read 2026-12-14). It is how the 2026-12-11 desktop run made
  the owner's emulator screenshots, picked by eye. But it shoots one frame
  at a fixed count, takes no scripted input, has no save-state branching, and
  Debian's `retroarch` package is 22.5 MB installed.
- **libretro.py** (JesseTG, MIT) is a full Python binding "intended for
  testing cores", but a pip dependency, and Liner Notes is stdlib only.
- **stable-retro** (Farama, MIT) bundles its own emulators for reinforcement
  learning: far more than this needs.
- **nanoarch** (BSD-3) is a C example with a window.

The 2026-12-11 ZX work already drove `fuse_libretro` from a small ctypes
frontend to type key sequences (homelab notes), and the experiment's
frontend did the rest of this design in about 600 lines with its pickers.

### Isolation and limits

The app never loads a core into its own process. `capture.py` in the app
starts `python3 -m linernotes.capture.run` per game with:

- `os.sched_setscheduler(0, os.SCHED_IDLE, ...)` and `os.nice(19)` in the
  child (both stdlib on Linux), so it gets only CPU nothing else wants: the
  same rule the owner's workstation uses for heavy jobs;
- `resource.RLIMIT_AS` 768 MB and `RLIMIT_CPU` 120 s, and a wall-clock
  timeout of 180 s from the parent, then `SIGKILL`;
- a fresh temporary folder as working directory and as the core's system
  and save directory, deleted afterwards. The ROM is read into memory and
  handed over as data (`need_fullpath` false for gambatte and fceumm), so a
  core never sees the library's folder, never loads a save beside the ROM
  and never writes one. The library is mounted read-only anyway.
- Zipped ROMs: the one game member is read with `zipfile`, as `cartridge.py`
  does.

A crash, a timeout or a load failure is recorded on the capture row with a
retry after a week, then a month (as `art.RETRY_DAYS`), and the next game
goes on. In the experiment Mesen segfaulted on Nova the Squirrel and the
parent carried on.

### Pinned core options per system

The first value a core lists is its default, and defaults differ from
libretro-thumbnails' pictures (measured, from each core's `SET_VARIABLES`):

| Core | Option | Default | Pinned |
|---|---|---|---|
| fceumm | `fceumm_overscan_v_top`, `_bottom` | 8, 8 (256x224) | 0, 0 (256x240) |
| fceumm | `fceumm_palette` | default | default |
| Nestopia | `nestopia_blargg_ntsc_filter` | composite (602 wide, thousands of colours) | not used |
| gambatte | `gambatte_gb_colorization` | disabled | disabled |
| gambatte | `gambatte_gb_hwmode` | Auto (the cartridge header decides GB or GBC) | Auto |

The options live in `capture/systems.py` beside each system's core, and are
part of the recipe (section 8).

### DOS

DOS has no cartridge to boot. DOSBox Pure (GPL-2 or later, now on Codeberg)
is a libretro core, so the same runner drives it. Its README (read
2026-12-14): it loads games straight from ZIP files; its first screen is a
start menu listing "all executable files of the loaded game"; "If there is
only a single choice, the menu will not show and directly run the only
executable file"; and a `dosbox.conf` in the content is used, autoexec and
all.

So for DOS (phase 10):

- **Title screens only.** Getting into play past installers, sound setup
  and copy protection questions is per-game work; a title is worth having.
- **Only games with one clear start:** a single executable, or a
  `dosbox.conf` in the folder. The rest are recorded as "needs a launch
  setting" and left alone. A per-game launch line is left open.
- The game folder is zipped into memory and handed over as `.dosz`, since a
  folder loaded directly is written to in place and the library is
  read-only. Folders over 64 MB are skipped.
- A title screen in DOS often follows a long load: boot runs 90 s, not 40.

Not tested in the experiment.

## 3. Which systems come first, and why GB and NES

GB and NES first:

- **Boot and wait works.** A cartridge starts in a known state with no
  loading, no BIOS to supply and no disk swaps; most games reach their title
  within seconds and wait there.
- **Tiny screens, tiny states.** 160x144 and 256x240; a save state is 14 to
  84 KB (measured), so a state every second of boot costs little.
- **Fast, mature GPL cores.** gambatte ran a minute of Game Boy in 0.13 to
  0.18 s of CPU, fceumm a minute of NES in 0.37 to 0.50 s (measured).
- **One pad.** Both have A, B, Start, Select and a D-pad, so one input
  policy serves both.
- **libretro's pictures are native here,** so a capture can match them
  exactly and nobody can tell which is which by size or colours.

The cores (recorded decision):

| System | Core | Licence | Measured (one minute of game, one core) | Why |
|---|---|---|---|---|
| GB, GBC | gambatte | GPL-2 | 0.13 to 0.18 s | Fast; boots without a boot ROM |
| NES | fceumm | GPL-2 | 0.37 to 0.50 s | Widest mapper support of the three; gives XRGB8888 |
| (tried) | SameBoy | MIT | 4.83 s | Its own boot animation ("SAMEBOY") was picked as µCity's title |
| (tried) | Nestopia | GPL-2 | 0.98 s | Same picks as fceumm; slower |
| (tried) | QuickNES | GPL-2 | 0.16 s | Gives RGB565, which the Python converter takes 11.9 ms a sample for, against 3.8 ms |
| (tried) | Mesen | GPL-3 | | Segfaulted |

fceumm, Nestopia and QuickNES picked the same frames of Nova the Squirrel at
the same times: the picks depend on the game, not the core.

After GB and NES (recorded decision): ZX Spectrum (phase 8), C64 (phase 9),
DOS title screens (phase 10). Apple II and Amiga are left open. Each
computer needs keyboard input and its own rules for loading screens:

- **ZX Spectrum** through Fuse (GPL-3). The 2026-12-11 run showed what it
  takes: 114 games that stopped at a line of text were driven with ten
  blind key sequences, a picker read the screen with the ROM font to throw
  out BASIC listings and error reports, and 77 got pictures (homelab
  notes). A loading screen is the natural "title" for tape games.
- **C64** through VICE (GPL-2). VICE carries Commodore's ROMs in its data
  folder; Debian ships VICE in contrib without them. Whether the image may
  carry them is the first question of that phase.
- **Amiga** needs a Kickstart ROM, which can't be shipped; the user would
  have to supply it, and how is left open.
- **Later consoles** wait for a GPL core: Snes9x, Genesis Plus GX and
  PicoDrive forbid commercial use (their licence files, read 2026-12-14),
  and Debian puts Snes9x and Genesis Plus GX in non-free.

## 4. Picking the frames without an LLM

Everything is measured on frames sampled every 6th frame (ten a second),
on a grid of every second pixel each way:

| Measure | What it is |
|---|---|
| `bg` | The share of the most common colour: 0.97 and up is blank |
| `detail` | The share of neighbouring grid cells that differ: text and drawings score high |
| `colours` | Distinct colours in the full frame |
| `diff` | The share of grid cells that changed since the last sample |

### The title: a Start probe

1. **Boot with no input for 40 s**, sampling, and saving a state at the
   start of every second.
2. **Probe each second**: restore its state, hold Start for 6 frames, run
   84 more, and compare the screen with what the untouched boot shows at the
   same moment. Start has *left the title* when the two differ in 8% of the
   grid or more and the screen reached differs by 8% or more from
   everything the untouched boot shows later. The second test tells leaving
   the title from cutting a logo short: a skipped logo lands on a screen
   the boot reaches by itself anyway.
3. **The title is the first second where Start leaves it**, and the frame
   is the most detailed non-blank sample in the second before the press, so
   a blinking PRESS START is caught while it shows.
4. **Fallback when Start never acts:** the still, non-blank stretch (`diff`
   at most 0.03) of a second or more with the most on screen, weighted by how
   long it holds (capped at 8 s).

The first experiment pass used only the fallback. It found Nova, Thwaite
and Libbet, and missed µCity, whose logo sits over a scrolling city and
never holds still. The probe found all four. The 8% thresholds came from
the experiment: Nova's Start leads from a white title to a white page of
story text, only 14.5% apart, which a first try at 30% missed.

### The gameplay shot

Two sources, both from the same run:

- **Attract mode:** whatever the untouched boot shows after the title.
- **Played:** restore the state at the title, press Start, and play 45 s
  with a reactive policy (section 5).

A sample is a candidate when:

- it is not blank (`bg` under 0.95), and the samples a second before and
  after are not blank either (no fades, no cuts);
- it differs from the title in 30% of the grid or more;
- **the title's fixed part is gone:** the grid cells that held one colour
  through the three seconds after the title was reached, less the title's
  background colour (the logo and its words, not the sky), match the title
  in under 70% of those cells. This is what tells an attract demo from a
  title drawn over one: µCity's moving city behind the logo was picked as
  gameplay until this rule went in;
- it moves: `diff` between 0.002 and 0.5 in at least half the samples of the
  surrounding two seconds (a menu, a pause screen or a page of text holds
  still; a cut or a flash changes everything).

Score: colours (up to 12) 35%, detail against the title's 35%, motion 20%,
coverage 10%. Keep the best three that differ from each other in 20% of the
grid or more; the best is the picture, the others are offered when a user
rejects it (section 7).

When no sample moves (a puzzle, a board game), take the steadiest
non-blank screen far from the title instead, scored on colours and
coverage. Libbet's floor puzzle came through this way.

What the first pass got wrong and the rules above fixed (measured):
calling 90% background "blank" threw out Thwaite's black night sky with
its missiles; taking the next three seconds apart as "different" kept three
copies of one Libbet screen; and pressing Start on a timer during play
paused Nova and Thwaite.

### Results on the test ROMs

| ROM (licence) | System | Title | Gameplay |
|---|---|---|---|
| Libbet and the Magic Floor 0.08 (zlib) | GB (GBC-enhanced) | Its title and story page (the game has no logo screen) | The puzzle floor (the still fallback) |
| µCity 1.3 (GPL-3) | GBC | The µCity logo over the city | None: the save-slot and new-city menus need choices blind presses don't make. Correctly none rather than the demo behind the logo |
| Thwaite 0.04 (GPL-3) | NES | Its title page ("Press Start Button") | First pick: the opening story panel over the town (it scrolls, so it passes as motion); second: a night sky of missiles, the real thing |
| Nova the Squirrel 1.0.6a (GPL-3) | NES | The squirrel title | Three play frames from the first level |

Four ROMs are a sanity check, not a measure. Phase 2 adds a fixture set of
sampled timelines from these runs, and phase 4 reports, per system, how
many games got each kind, so the thresholds can be judged on real
libraries.

## 5. Input scripting

The pad is the RetroPad: B, Y, Select, Start, the D-pad, A, X, L, R. GB and
NES use A, B, Select, Start and the D-pad.

- **Getting past the title:** the probe's Start, then the play policy.
- **The play policy** looks at the screen as it goes:
  - when the screen has held still for two seconds (a menu, a dialogue, a
    "press A" page, a pause), press A, then A, then Start, one every half
    second, and look again;
  - while it moves, play: hold Right (Left one block in four, three seconds
    a block), tap A every 24 frames and B every 60.
- **Save states make branching cheap.** A state at every second of boot
  lets the probe try Start at each second without booting again, and lets
  a later version try a second policy (Select, a long A, Down then A) from
  the title when the first found nothing.
- **Deterministic.** The same core, options and inputs give the same frames
  (the three NES cores agreed to the frame), so the runner does not keep
  frames: it keeps the timeline's measures and a state a second, and
  renders the chosen frames by running to them again. The experiment kept
  every sampled frame compressed and peaked at 135 to 534 MB; keeping states
  only holds it near the lower figure.
- **Per-game hints are left open.** A short hand-kept list of games that
  need a choice (µCity's new city, a name entry) would follow the pattern of
  `sounds.py` and `screens.py`, but only once the phase 4 report shows how
  many there are.

Games that read a clock (the Game Boy's MBC3 real-time clock) may not repeat
exactly; the runner sets no clock, and a game that differs on the second run
keeps the first run's frames instead.

## 6. Image size and format

libretro-thumbnails' rules (README image guidelines, in
[Image sources](../research/image-sources.md)): native size up to 512 wide,
shaders and smoothing off, GBA and GBC colour correction on, PNG only. Its
pictures credit MobyGames, Fandom and volunteers; nothing says how each one
was taken. Measured on 2026-12-14:

| libretro picture | Size | Format | Bytes |
|---|---|---|---|
| GB `Named_Snaps/Kirby's Dream Land (USA, Europe)` | 160x144 | indexed, 4 greys (ffffff aaaaaa 555555 000000) | 1,570 |
| GB `Named_Titles/Tetris (World) (Rev 1)` | 160x144 | indexed, 4 greys (f8f8f8 a8a8a8 606060 000000) | 1,067 |
| NES `Named_Titles/Super Mario Bros. (World)` | 256x240 | indexed, 10 colours | 1,697 |
| NES `Named_Snaps/Mega Man 2 (USA)` | 256x240 | indexed, 11 colours | 2,886 |

Captures (recorded decision):

- **The core's frame at native size**, uncropped: Game Boy 160x144, NES
  256x240 (overscan kept, fceumm pinned as above).
- **Indexed PNG** at 1, 2, 4 or 8 bits when 256 colours or fewer, else RGB,
  written by `zlib` alone. Captures measured 1.0 to 3.3 KB for titles and
  0.95 to 2.3 KB for gameplay.
- **Original Game Boy greys** come out of gambatte as fffbff a5a2a5 525152
  000000 (RGB565 rounding, measured on µCity run as a GB) and are snapped to
  libretro's ffffff aaaaaa 555555 000000. GBC games keep their colours.
- **Stored** under `data/capture/<system>/<kind>/<first 20 of the ROM's
  sha1>.png`, beside `data/art` and `data/boxart`, and the up to three
  alternatives as `...-alt1.png` and so on.

## 7. Cost on the NAS, and pacing

### Measured on this desktop

One core of an AMD Ryzen 7 9800X3D, under `lowprio`, per game: 40 s of boot,
the Start probes, 45 s of play (5,200 to 8,600 frames).

| | gambatte (GB) | fceumm (NES) |
|---|---|---|
| Whole capture, CPU | 3.8 to 4.6 s | 4.0 to 4.8 s |
| Of which emulation | 0.2 to 0.4 s | 0.6 to 1.2 s |
| Analysis per sample | 4.2 to 4.6 ms | 2.6 to 3.9 ms |
| Save state | 51 to 84 KB | 14 to 47 KB |
| Peak memory (all frames kept) | 135 to 208 MB | 206 to 534 MB |

Most of the time is Python looking at frames, not the emulator. Sampling
less (five a second) or measuring on a coarser grid would halve it, if
rime needs it.

### On rime

Rime's CPU is unknown: the repo, the README and the homelab notes don't
name it. So the job measures itself instead of assuming:

- **One game at a time**, in its own lane, at idle priority (section 2), so
  the history sync, sends and page reads never wait behind it.
- **Paced by its own CPU time:** after a capture that used `c` seconds of
  CPU, wait `3c` before the next, which holds the job to about a quarter of
  one core whatever the machine. A capture that hits its 120 s CPU limit is
  a failure, not a slow success.
- **Stops** when the app is paused, when capture is switched off, and after
  three failures in a row of the kind that won't pass (no core, a broken
  core), logged once.
- **Settings shows what it costs:** games captured, average CPU seconds a
  game, megabytes on disk, failures by reason.

For rime's GB, GBC and NES gaps (12 games) that is a minute or two even on a
CPU several times slower than this desktop's. The computers are where time
goes; ZX and C64 loading from tape or disk is slow in emulated time, which
phases 8 and 9 measure before choosing their pace.

### Disk

About 10 to 20 KB a game (two pictures and their alternatives at GB and NES
sizes, measured). C64 and ZX screens are larger and more colourful: at an
estimated 20 KB a game, rime's 15,500 C64 and ZX gaps would take about 300
MB, against the 4.5 GB of romart caches the owner deleted on 2026-12-14
(estimate).

## 8. Data model

```sql
-- A picture captured on this server from the library's own copy of a game (capture.py).
CREATE TABLE IF NOT EXISTS captures (
    system TEXT NOT NULL,
    sha1 TEXT NOT NULL,              -- the ROM file's, as cartridge.sha1
    kind TEXT NOT NULL,              -- title or snap
    file TEXT,                       -- under data/capture; NULL: tried, nothing good enough
    frame INTEGER,                   -- frames from power-on to the picture, under recipe
    recipe TEXT DEFAULT '{}',        -- runner version, core and core version, options, policy
    how TEXT DEFAULT '',             -- start-probe, still-run, attract, played, still
    score REAL,
    alts TEXT DEFAULT '[]',          -- [{frame, file, score, how}], best first, up to three
    cpu REAL,                        -- CPU seconds the run took
    made_at REAL NOT NULL,
    error TEXT DEFAULT '',           -- crashed, timed out, no core, unreadable, needs a launch setting
    tries INTEGER DEFAULT 0,
    retry_at REAL DEFAULT 0,
    PRIMARY KEY (system, sha1, kind)
);
```

- **A game finds its capture** through `cartridge` (key to sha1), which the
  job fills by hashing the file when it has no row, as a game page does.
- **Re-capturing.** `capture.RUNNER` is a version number in the recipe.
  Raising it re-runs rows that nobody chose a frame of (as `names.READING`
  marks a new reading); a chosen frame keeps its file, since a new core
  version may not give the same frames.
- **A capture made locally** is told apart from a fetched picture by the
  table it lives in, and on screen by its credit line (section 9).

## 9. How a captured picture is shown and ranked

For each kind, a library game shows the first of:

1. the library's own screenshots (unchanged: the library always wins);
2. the picture fetched from libretro-thumbnails (`art`);
3. the captured one (`captures`), unless a correction rejected it.

Changes:

- `art.view` and `art.files` learn the third source, so the game page's
  "Title screen" and "In the game" slots fill from a capture, and the `_art`
  tag in picture URLs changes when one arrives or is rejected.
- `/media?key=...&i=title` and `i=snap` serve the capture when there is no
  fetched picture.
- Discover's gems (`_gem_pictures`) and spotlight treat a capture as one of
  "your copy's" pictures (`own-title`, `own-snap`).
- **The credit** under a captured picture reads "Captured on this server
  from your copy", beside today's "Pictures from libretro-thumbnails". The
  README's Licences and credit section says the same, and that captures are
  never uploaded or shared.
- **Settings, Pictures** gains one line: "Capture missing title screens and
  gameplay from your own games (uses CPU)". Off by default.
- **Forget fetched pictures** leaves captures alone; **Forget captured
  pictures** beside it deletes their files and rows, keeping corrections.
- **Not written into the library yet** (recorded decision): writing into
  the library only fills what is missing and never replaces, so a bad
  capture copied into a gamelist would outlive its rejection. Phase 7 adds
  writing together with taking a rejected capture back out of the
  library's `images/`, using the `written` records gamelists keep.

> **As built (ecd5198a), for Picture Disc frames.** Off by default: Settings,
> Library, **Write Picture Disc frames too** (`write_frames`), shown only when
> the data folder has frames, and only while writing into the library is on.
> A game with no screenshots gets its rank 1 gameplay take where libretro's
> snap went and its rank 1 title take where libretro's title went (frames
> before libretro, as on the page); IGDB's screenshots still fill between.
> The `written` records had no pictures, so `written.pictures` now keeps
> every picture gamelists writes (IGDB's, libretro's and frames), by its name
> in the system folder, with its source and the sha1 of its bytes. Pictures
> written before it was kept stay the library's. A frame is Liner Notes' own
> while its file still holds those bytes: it is written only under a name no
> file had. Each run, a written frame whose take a picture correction marks
> wrong (the take, or its kind with `*`), or that a non-empty index no longer
> lists (taken down), comes out: the gamelist tags naming it, then the file;
> the next take of its kind, else libretro's picture, is written in its
> place, and with nothing to stand in the tags go to a screenshot the game
> keeps. A file changed since is let go, never deleted. A missing index takes
> nothing down. A picture correction has the schedule look within a minute.
> A game page leaves out a take whose copy the library shows, so it shows
> once; "A picture is wrong" still offers every take.

## 10. Rejecting a bad capture, through corrections

> **As built (b6092782):** for Picture Disc frames, not captures. The value
> is a list of marks with Picture Disc's reasons, `snap:<take>:story` or
> `title:*:boot`, not a chosen frame, and Share fills in Picture Disc's
> wrong-frame form. See "A wrong Picture Disc frame, as built" in
> [corrections.md](corrections.md).

[User-contributed corrections](corrections.md) gives every game page a
**Something wrong?** link (dd0c5926) and stores corrections in one table
with undo, the events log and a mirror file that survives a deleted
database (d4f52a6d, 85fb9780). Captures add one kind to its table of what a
user can correct:

| Kind | Subject | Value | What it does here | Where it goes upstream |
|---|---|---|---|---|
| `picture` | sha1 (the ROM's) | `title:<frame>`, `snap:<frame>`, `title:none`, `snap:none` | Shows that alternative instead of the runner's pick, or no captured picture of that kind | Nowhere: yours only |

- **Yours only, never shared** (recorded decision). The shared list's
  offline check refuses the kind, and Share is not offered for it: a
  capture is of a copy on one server.
- **Why in corrections at all:** emulation is deterministic, so a capture
  remade after a rebuilt database picks the same bad frame. The mirror file
  keeps the rejection, and `apply_captures(db)` (a fourth pass beside
  `apply_catalog`, `apply_groups` and `apply_titles`) applies it after every
  capture.
- **On screen:** the dialog gains "A picture is wrong" when a captured
  picture shows. It shows the picture and its alternatives side by side
  (up to three, from `captures.alts`), and **None of these**. Picking saves
  the correction; the footer reads "Corrected by you: another title screen.
  Undo", as for any correction.
- **A chosen frame outlives re-capturing** (section 8): the file stays.
- **If the library later gains screenshots**, the capture and its correction
  stay but don't show.

## 11. Licences and the Docker image

- **Liner Notes stays MIT.** The runner speaks the libretro API, whose
  header is MIT (libretro.h), and loads a core in a separate process; it
  does not include or link GPL code.
- **The cores are GPL:** gambatte GPL-2, fceumm GPL-2 (GitHub's licence
  field for `libretro/gambatte-libretro` and `libretro/libretro-fceumm`),
  later Fuse GPL-3, VICE GPL-2, DOSBox Pure GPL-2 or later. Each image
  carries `/usr/share/liner-notes/cores/<core>/` with the licence file, the
  source repository and the pinned commit.
- **Never shipped:** Snes9x ("for non-commercial purposes"), Genesis Plus GX
  and PicoDrive ("Redistributions may not be sold, nor may they be used in a
  commercial product"), any BIOS or Kickstart, and VICE's or Fuse's machine
  ROMs until their phases settle it (Debian ships VICE in contrib without
  ROMs and `spectrum-roms` in non-free).
- **Built, not downloaded** (recorded decision): a builder stage compiles
  each core at a pinned commit (`make -f Makefile.libretro` or the core's
  own Makefile) and copies only the `.so` and licence into the final image.
  Debian's `libretro-gambatte` is a 2016 snapshot
  (0.5.0+git20160522), and the buildbot's `latest` moves daily.
- **Size:** the buildbot's gambatte is 4.8 MB and fceumm 4.5 MB (already
  stripped; 0.54 and 0.70 MB zipped), about 9 MB in all against the slim
  Python base. gambatte links `libstdc++`; the final stage adds
  `libstdc++6` if the base lacks it. The builder's compilers stay in the
  builder stage.
- **Who distributes:** each install builds its own image from the
  Dockerfile (`deploy/compose.yaml` has `build: ..`); nothing is published.
  If an image is ever published, the GPL asks for the corresponding source
  alongside: the pinned commits, mirrored with the release.
- **Without Docker,** `LINER_NOTES_CORES` names a folder of cores (a
  RetroArch install's), and Settings says which systems it can capture.
- **The pictures** are frames of the user's own copy, made and kept on
  their server, never uploaded: the 2026-12-12 discussion's reason for
  doing this at all. The publisher still owns the art.

## 12. Migration

- **Schema:** `CREATE TABLE IF NOT EXISTS captures` in `Store.__init__`.
  Nothing else changes shape.
- **Setting:** `capture` defaults to off. Turning it on starts the job at
  the next hourly look; turning it off stops it after the current game.
- **Image:** the next build adds the cores. Until then the setting reads
  "No emulator cores in this install" and stays off.
- **Corrections:** the `picture` kind arrives with phase 6, after
  corrections phases 1 and 2. A version of the app that doesn't know the
  kind skips it on import and keeps it in the mirror file.
- **Rollback:** switching capture off hides nothing already made; deleting
  `data/capture` and the table's rows removes it all. Library pictures and
  fetched ones are never touched.

## 13. Build plan

Each phase is one Waybill task in liner-notes, small enough for a session,
and leaves the app working. Ids are the tasks filed with this note.

1. (dc88b22c) **A headless libretro runner in stdlib Python.**
   `linernotes/capture/` with `core.py`, `frames.py`, `run.py`; the child
   process with SCHED_IDLE, nice 19, memory and CPU limits and a timeout;
   GB and NES options pinned; tests for frames and the PNG writer, and a run
   test skipped when no core is present. Depends on nothing.
2. (2912d22a) **Pick title and gameplay frames.** The measures, the Start probe
   and its fallback, the reactive input policy, the title mask, scoring,
   alternatives, rendering chosen frames by running to them again; a fixture
   set of sampled timelines. Depends on 1.
3. (71025648) **Cores in the Docker image.** A builder stage for gambatte and
   fceumm at pinned commits, licence folders, `LINER_NOTES_CORES`, the image
   size before and after in the commit. Depends on nothing.
4. (7d28dd5f) **Capture in the background.** The `captures` table, candidates
   (after the picture fill), the `capture` lane and setting, CPU pacing,
   failures and retries, the Settings report; run on rime's GB, GBC and NES
   gaps and record what it cost. Depends on 1, 2 and 3.
5. (0a5f7752) **Show captured pictures.** `art.view` and `art.files`, `/media`,
   the gems and spotlight, the credit line, Forget captured pictures, the
   README. Depends on 4.
6. (b6092782) **Reject or choose a captured picture.** The `picture` correction
   kind, `apply_captures`, "A picture is wrong" with the alternatives.
   Depends on 5, d4f52a6d and dd0c5926.
7. (ecd5198a) **Write captured pictures into the library.** gamelists fills
   from captures after fetched pictures, and takes a rejected one back out.
   Depends on 6.
8. (3687899d) **ZX Spectrum capture.** Fuse, its ROMs' licence, loading screens
   as titles, key sequences and the ROM-font text check from the 2026-12-11
   run, measured cost. Depends on 4.
9. (a3a90a27) **C64 capture.** VICE, whether its ROMs may ship, autostart and
   warp, measured cost on rime's largest gap. Depends on 4.
10. (edd12b72) **DOS title screens.** DOSBox Pure, single-executable and
    `dosbox.conf` games, the in-memory `.dosz`, the 90 s boot. Depends on 4.

Phases 1 and 3 can go in parallel; 8, 9 and 10 in any order once 4 is in.

## Left open

- **Rime's CPU.** Unknown; phase 4 measures it on the first real run, and
  the CPU-time pacing makes the answer matter less.
- **Per-game hints** for games that blind input can't get into (µCity's new
  city): how many there are waits for phase 4's report.
- **Apple II and Amiga.** Apple II has 823 games without pictures on rime
  and no core chosen; Amiga needs a user-supplied Kickstart.
- **DOS beyond one executable:** a per-game launch line, and whether it
  belongs with `need_overrides` or its own setting.
- **Story panels that scroll.** Thwaite's opening panel over a scrolling
  town scored above its missiles. A text check (many small high-contrast
  shapes in a box) could mark such frames; whether it is worth it waits for
  phase 4's report.
- **SNES and Mega Drive:** which GPL core, once the gaps there are worth it
  (1 and 5 games on rime).

## Sources

- libretro API: [libretro.h](https://github.com/libretro/RetroArch/blob/master/libretro-common/include/libretro.h)
  (`retro_run`, `retro_video_refresh_t`, `retro_serialize`,
  `retro_unserialize`, `RETRO_ENVIRONMENT_SET_PIXEL_FORMAT`,
  `GET_SYSTEM_DIRECTORY`, `GET_SAVE_DIRECTORY`, `need_fullpath`, its MIT
  licence), read 2026-12-14.
- RetroArch `retroarch.c` (`--max-frames`, `--max-frames-ss`,
  `--max-frames-ss-path`), 2026-12-14.
- Headless frontends: [libretro.py](https://github.com/JesseTG/libretro.py)
  (README, MIT), [stable-retro](https://github.com/Farama-Foundation/stable-retro)
  (MIT), [nanoarch](https://github.com/heuripedes/nanoarch) (BSD-3).
- Core licences through GitHub's API on 2026-12-14: gambatte-libretro,
  libretro-fceumm, nestopia, QuickNES_Core (GPL-2), Mesen (GPL-3),
  libretro/SameBoy (MIT), mgba (MPL-2.0), vice-libretro, libretro-uae
  (GPL-2), fuse-libretro (GPL-3); the licence files of libretro/snes9x,
  libretro/picodrive, libretro/Genesis-Plus-GX and libretro/bsnes (GPL-3);
  [DOSBox Pure](https://codeberg.org/schelling/dosbox-pure) README (GPL-2 or
  later, ZIP loading, start menu, auto start, dosbox.conf).
- Debian trixie package pages for libretro-gambatte, -nestopia, -mgba,
  -snes9x, -genesisplusgx, -bsnes-mercury-accuracy, retroarch, dosbox,
  vice and spectrum-roms (versions, sizes, sections), 2026-12-14.
- libretro buildbot nightlies for Linux x86_64 (gambatte, sameboy, fceumm,
  nestopia, quicknes, mesen, mgba, dosbox_pure), 2026-12-14: sizes and the
  experiment's cores.
- libretro-thumbnails: four GB and NES pictures read from
  `raw.githubusercontent.com`; the README's rules as quoted in
  [Image sources](../research/image-sources.md).
- Test ROMs (GitHub releases): pinobatch/libbet v0.08 (zlib),
  AntonioND/ucity v1.3 (GPL-3), pinobatch/thwaite-nes v0.04 (GPL-3),
  NovaSquirrel/NovaTheSquirrel v1.0.6a (GPL-3).
- Code at 62f565e: `linernotes/art.py` (`lacks`, `view`, `files`, `order`,
  `fill`, `RETRY_DAYS`), `app.py` (`media`, `picture`, `_gem_pictures`,
  `ART_EVERY`, `_art`), `jobs.py`, `cartridge.py` (`READ_LIMIT`,
  `ZIP_MEMBER_LIMIT`), `gamelists.py` (`plan`), `store.py` (`art`,
  `cartridge`), `boxart.py` (`REPOS`), `screen.py`, the `Dockerfile` and
  `deploy/compose.yaml`; `web/static/app.js` (`credit`, the title and snap
  slots).
- The homelab notes on romart's emulator screenshots and the ZX ctypes
  frontend (2026-12-11) and romart's retirement (2026-12-14).
- [A dump-backed game catalogue](dump-backed-catalogue.md),
  [User-contributed corrections](corrections.md) and their tasks d4f52a6d,
  dd0c5926, 85fb9780.
- Task note: ae61f65d.

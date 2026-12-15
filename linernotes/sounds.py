"""How each machine sounded: its sound chip, the voices it had, and the composers who wrote for it.

A hand-kept list, since neither Wikidata nor the infoboxes say it in a form a page can draw: an
infobox's "Sound" line runs from "Nintendo S-SMP" to a list of output jacks. Each chip names its
voices by kind (a pulse wave, a triangle, noise, a sample, an FM voice, a drawn waveform), so the
page can draw one lane per voice, and says in a few lines why the machine's music sounds the way
it does. Who wrote for it reads the composers credited on your games for the system.
"""

from __future__ import annotations

from . import bands, follow

# kind: pulse, triangle, square, noise, sample, fm, wave (a waveform the composer drew), synth (a
# voice that picks its waveform and shapes it with an envelope),
# beeper (a one-bit speaker), software (mixed by a processor), cd (recorded CD audio).
CHIPS: dict[str, dict] = {
    "apple2": {"name": "One-bit speaker", "maker": "Apple", "year": 1977,
               "voices": [("beeper", 1, "A speaker the processor clicks on and off itself")],
               "text": "The Apple II could only click its speaker. Music meant the processor timing every click by hand, so most games played a few notes and fell silent."},
    "atari2600": {"name": "TIA", "maker": "Atari", "year": 1977,
                  "voices": [("square", 2, "Two voices of 32 pitches each, with 16 tone types from pure to buzzing")],
                  "text": "The chip that draws the picture also makes the sound: two voices of only 32 pitches each, few of them in tune with one another. That is why 2600 music sounds sour, and why most games kept to sound effects."},
    "atari5200": {"name": "POKEY", "maker": "Atari", "year": 1982,
                  "voices": [("square", 4, "Four voices, which can pair up for finer pitch")],
                  "text": "The sound chip of Atari's home computers: four voices, each with its own distortion settings, enough for real tunes where the 2600 had managed beeps."},
    "atari7800": {"name": "TIA", "maker": "Atari", "year": 1986,
                  "voices": [("square", 2, "The 2600's two voices; a few cartridges carried a POKEY for four more")],
                  "text": "Kept for 2600 compatibility, the TIA was the 7800's only sound, so its games sound much like the 2600's. A handful of cartridges, Ballblazer among them, brought their own POKEY chip."},
    "colecovision": {"name": "SN76489A", "maker": "Texas Instruments", "year": 1982,
                     "voices": [("square", 3, "Three square waves"), ("noise", 1, "Noise, for drums and explosions")],
                     "text": "Three square waves and noise: the same simple programmable sound generator Sega later put in the Master System."},
    "c64": {"name": "SID 6581", "maker": "MOS Technology", "year": 1982,
            "voices": [("synth", 3, "Three voices, each a triangle, sawtooth, pulse or noise wave with its own envelope"),
                       ("filter", 1, "A filter shared by the voices, like an analog synthesizer's")],
            "text": "Bob Yannes designed the SID as a real synthesizer: each voice has its own envelope, and a filter shapes the sound the way an analog keyboard does. Rob Hubbard and Martin Galway made it the most loved sound of the 8-bit computers."},
    "zxspectrum": {"name": "Beeper, then the AY-3-8912", "maker": "Sinclair; General Instrument", "year": 1982,
                   "voices": [("beeper", 1, "48K: a one-bit speaker the processor clicks itself"),
                              ("square", 3, "128K models: three square waves"), ("noise", 1, "128K models: noise")],
                   "text": "The 48K Spectrum could only switch its speaker on and off, so in-game music usually stopped the game while the processor played it. The 128K models from 1985 added General Instrument's three-voice AY chip."},
    "dos": {"name": "PC speaker, AdLib, Roland MT-32, Sound Blaster", "maker": "IBM; Yamaha; Roland; Creative", "year": 1981,
            "voices": [("beeper", 1, "The PC speaker (1981)"), ("fm", 9, "AdLib's Yamaha OPL2: nine FM voices (1987)"),
                       ("sample", 9, "Roland MT-32: eight sampled-and-synthesized parts and drums (1987)"),
                       ("sample", 1, "Sound Blaster: an 8-bit digital channel beside AdLib's FM (1989)")],
            "text": "A PC had only its beeper until sound cards arrived. AdLib's FM card and Roland's MT-32 both came in 1987 (Sierra scored its adventures for the MT-32), and Sound Blaster in 1989 played AdLib's music and digital speech, so games asked at the start which card you had."},
    "nes": {"name": "2A03", "maker": "Ricoh", "year": 1983,
            "voices": [("pulse", 2, "Two pulse waves, for melody and harmony"), ("triangle", 1, "A triangle wave, the bass"),
                       ("noise", 1, "Noise, the drums"), ("sample", 1, "One-bit delta samples (DPCM): drum hits, voices")],
            "text": "The sound is part of the console's processor: five fixed voices and no more. The triangle carried the bass and the noise the drums, and fast arpeggios on a pulse wave faked the chords no channel was left to play."},
    "mastersystem": {"name": "SN76489", "maker": "Texas Instruments", "year": 1985,
                     "voices": [("square", 3, "Three square waves"), ("noise", 1, "Noise"),
                                ("fm", 9, "Japanese models: Yamaha's YM2413, nine FM voices")],
                     "text": "Built into Sega's video chip: three square waves and noise. Japanese Master Systems added a Yamaha FM chip, and many games carry a second, richer score that only plays there."},
    "pcengine": {"name": "HuC6280", "maker": "Hudson Soft", "year": 1987,
                 "voices": [("wave", 6, "Six voices, each a 32-step waveform the composer drew; two can play noise"),
                            ("cd", 1, "CD-ROM²: CD audio and ADPCM speech")],
                 "text": "Composers drew their own waveforms, 32 steps each, so PC Engine music sits between the NES's fixed tones and the SNES's samples. The CD-ROM² add-on brought recorded soundtracks to a console first."},
    "megadrive": {"name": "YM2612 and SN76489", "maker": "Yamaha; Texas Instruments", "year": 1988,
                  "voices": [("fm", 6, "Six FM voices; one can play samples instead"),
                             ("square", 3, "Three square waves from the Master System's chip"), ("noise", 1, "Noise")],
                  "text": "FM synthesis makes a tone by letting one sine wave bend another, the method of Yamaha's DX7 keyboard. It gives the Mega Drive its punchy bass and metallic brass; the Master System's chip rides along beside it."},
    "gb": {"name": "Game Boy APU", "maker": "Nintendo", "year": 1989,
           "voices": [("pulse", 2, "Two pulse waves, one with a pitch sweep"), ("wave", 1, "A wave channel: 32 steps the composer draws"),
                      ("noise", 1, "Noise")],
           "text": "Four voices, mono through the speaker and stereo through the headphones. The wave channel let composers draw a tone of their own, often a soft bass."},
    "gbc": {"name": "Game Boy APU", "maker": "Nintendo", "year": 1998,
            "voices": [("pulse", 2, "Two pulse waves, one with a pitch sweep"), ("wave", 1, "A wave channel: 32 steps the composer draws"),
                       ("noise", 1, "Noise")],
            "text": "The Game Boy's own four voices, unchanged, so Game Boy Color music sounds just like the original's."},
    "lynx": {"name": "Mikey", "maker": "Epyx and Atari", "year": 1989,
             "voices": [("wave", 4, "Four voices whose tone comes from a shift register; each can also play 8-bit samples")],
             "text": "Four voices inside Mikey, the custom chip that also holds the Lynx's processor. Their shift-register tones give Lynx music its buzzy edge."},
    "amiga": {"name": "Paula", "maker": "Commodore", "year": 1985,
              "voices": [("sample", 4, "Four 8-bit sample channels, two left and two right")],
              "text": "Paula plays recorded sounds instead of making tones, which made the Amiga the home of the tracker: Ultimate Soundtracker (1987) and its heirs arranged samples into songs, and Amiga games sounded like real instruments years before consoles did."},
    "gamegear": {"name": "SN76489", "maker": "Texas Instruments", "year": 1990,
                 "voices": [("square", 3, "Three square waves, in stereo on headphones"), ("noise", 1, "Noise")],
                 "text": "The Master System's chip with stereo for the headphone jack; Game Gear versions of Master System games often sound the same."},
    "snes": {"name": "S-SMP", "maker": "Sony", "year": 1990,
             "voices": [("sample", 8, "Eight voices of compressed samples from 64 KB of sound RAM, with echo")],
             "text": "Designed at Sony by Ken Kutaragi, it plays recorded instruments rather than making tones, with echo and a filter in hardware. Every instrument of a song had to fit in 64 KB at once, which is why SNES strings and choirs sound soft and short."},
    "segacd": {"name": "RF5C164 and CD audio", "maker": "Ricoh", "year": 1991,
               "voices": [("sample", 8, "Eight voices of samples"), ("cd", 1, "CD audio")],
               "text": "On top of the Mega Drive's own chips: eight sample voices and full CD audio, so many Sega CD games play recorded soundtracks."},
    "jaguar": {"name": "Jerry", "maker": "Atari", "year": 1993,
               "voices": [("software", 1, "A DSP that synthesizes or mixes its voices in software, at CD quality")],
               "text": "A programmable signal processor rather than a fixed sound chip: it could make any sound in software, given the time to program it."},
    "sega32x": {"name": "PWM", "maker": "Sega", "year": 1994,
                "voices": [("sample", 2, "Two PWM sample channels, beside the Mega Drive's chips")],
                "text": "Two extra channels of samples on top of everything the Mega Drive already had."},
    "saturn": {"name": "SCSP (YMF292)", "maker": "Yamaha", "year": 1994,
               "voices": [("sample", 32, "32 voices of samples or FM"), ("cd", 1, "CD audio")],
               "text": "Thirty-two voices with its own 68000 processor to run them, and CD audio beside it: arcade-grade sound in a home console."},
    "psx": {"name": "SPU", "maker": "Sony", "year": 1994,
            "voices": [("sample", 24, "24 voices of compressed samples, 512 KB of sound RAM, reverb"), ("cd", 1, "CD audio")],
            "text": "Twenty-four sample voices with reverb in hardware, plus CD audio: composers could sequence instruments on the chip or stream a recorded track from the disc."},
    "n64": {"name": "No sound chip", "maker": "SGI and Nintendo", "year": 1996, "chipless": True,
            "voices": [("software", 1, "The graphics coprocessor mixes samples in software, as many voices as time allows")],
            "text": "The N64 had no sound chip: its graphics coprocessor also mixed the audio, so every voice cost time the picture could have used, and samples had to fit on the cartridge, so many N64 soundtracks use short, muffled samples."},
    "dreamcast": {"name": "AICA", "maker": "Yamaha", "year": 1998,
                  "voices": [("sample", 64, "64 voices, with an ARM7 processor and 2 MB of RAM of its own")],
                  "text": "Sixty-four voices and a processor of its own: the last of Sega's sound chips, with room for almost anything a composer asked."},
    "ngpc": {"name": "T6W28", "maker": "Toshiba", "year": 1999,
             "voices": [("square", 3, "Three square waves"), ("noise", 1, "Noise"), ("sample", 2, "Two 6-bit sample channels")],
             "text": "A stereo cousin of Texas Instruments' SN76489 with two sample channels added: 8-bit sound at the very end of the 8-bit era."},
    "ps2": {"name": "SPU2", "maker": "Sony", "year": 2000,
            "voices": [("sample", 48, "48 voices of samples, two PlayStation sound chips in one")],
            "text": "Two PlayStation sound chips joined together, though many games mixed their own music in software or streamed it from the disc."},
    "gba": {"name": "Game Boy APU and Direct Sound", "maker": "Nintendo", "year": 2001,
            "voices": [("pulse", 2, "Two pulse waves"), ("wave", 1, "A wave channel"), ("noise", 1, "Noise"),
                       ("sample", 2, "Two 8-bit sample channels the processor mixes into")],
            "text": "The Game Boy's four voices plus two channels of 8-bit samples. Most games mixed many instruments into those two in software, which cost processor time and gave GBA music its grainy sound."},
    "gamecube": {"name": "DSP", "maker": "Macronix", "year": 2001,
                 "voices": [("sample", 64, "64 voices of compressed samples")],
                 "text": "A sound processor of 64 voices, freeing the main processor from mixing music."},
}

WRITERS = 6  # composers shown for a chip


def chip(system: str) -> dict | None:
    """The chip of `system` as ``{name, maker, year, voices: [{kind, count, text}], text}``, or None."""
    c = CHIPS.get(system)
    if not c:
        return None
    return {**c, "voices": [{"kind": k, "count": n, "text": t} for k, n, t in c["voices"]]}


def writers(store, system: str, n: int = WRITERS) -> list[dict]:
    """The composers credited on your games for `system` (with no library, on the games read for the
    systems you follow: follow.games_sql), most games first: ``[{qid, games}]``."""
    counts: dict[str, int] = {}
    sql, args = follow.games_sql(store)
    for r in store.all(f"""SELECT DISTINCT o.qid, i.facts FROM ({sql}) o JOIN items i ON i.qid = o.qid
                           WHERE o.system = ?""", (*args, system)):
        for pid in bands._ids(bands._facts(r["facts"]), "P86"):
            counts[pid] = counts.get(pid, 0) + 1
    return [{"qid": q, "games": c} for q, c in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:n]]

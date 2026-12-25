# Pressings

A **pressing** is Liner Notes' monthly data pack: the history behind retro games, read once a month from public sources and published here as a release, so every install of [Liner Notes](https://github.com/Deep-Cuts/liner-notes) starts with it instead of asking Wikimedia for the same things on its own. Each release is tagged by month (`2027-01`); a fix or a takedown between months is `2027-01.1`.

## What's in one

- `index.json`: the table of contents. Every file with its sha256, size, row counts and when each source was read.
- `shared.jsonl.gz`: the machines, studios, people's and companies' names, year articles, hidden gems and what games need (light guns, paddles and so on).
- `<system>.jsonl.gz`: a system's Wikidata catalogue and credits, its No-Intro or Redump dump lists, libretro-database's names and the names of the pictures libretro-thumbnails has.
- `<system>.articles.jsonl.gz`: the Wikipedia articles of that system's games, each with its title and revision.
- `<system>.tosec.jsonl.gz`: for the home computers, TOSEC's names for their files (games, educational programs, compilations and collections) by 16-hex sha1 prefix, so installs without a DAT folder still name their files.
- `<system>.frames.tar`: title screens and gameplay frames from [Picture Disc](https://github.com/Deep-Cuts/picture-disc), where there are any. These are real screenshots, captured automatically from the games. Software suggests which ones to show, and a person chooses every picture before it's published. See [Fair use](#fair-use).
- `CREDITS.md`: every source, what was taken, which version and its licence.
- `LICENCE.md`: the licence of the pressing as a whole.

The data files are gzipped JSON lines. The first line is a header; each line after it names its table in `t`.

## Sources and licences

The pressing as a whole is CC BY-SA 4.0, because it carries Wikipedia's text and libretro-database's names. Wikidata's parts are CC0. No-Intro's and Redump's dump lists and Retool's clone lists keep their own terms. MAME gives facts only. TOSEC's file lists carry no licence from TOSEC and are carried with credit. Each release's `CREDITS.md` has the details, with the version of every source it read.

IGDB's data is not in it. Neither is any box art or screenshot from other sites: Liner Notes fetches those from their source when someone looks.

## Using one by hand

Liner Notes fetches the latest pressing by itself. To use one offline, download a release's files into a folder and point the install at it:

```sh
gh release download --repo Deep-Cuts/pressings --dir pressing
LINER_NOTES_PRESSINGS=$PWD/pressing python3 -m linernotes
```

`python3 -m linernotes press check pressing` reads a pressing through and says what it holds, without writing anything.

## How it is built

Each pressing is packed from one commit of the pressings' private source repository (masters) with Liner Notes' own `press pack`, on the maintainer's computer, and published here as a release. Masters holds the rows as sorted text, so a month's change is only what moved. Its data is read with Liner Notes' own readers, one request at a time, from a User-Agent that names the build and a contact. The same commit always packs to the same bytes, and `press check` reads every release through before it is published.

## Fair use

The frames are here only as fair use: to identify each game and show its history beside its article in Liner Notes, for criticism, review, news reporting and teaching. They are never published as an image set of their own. A person chose every one. We claim no rights in them: each game and its screens belong to their publisher. They are not for commercial use. Anyone who holds the rights can have one taken down, as below.

## Taking something out

See [TAKEDOWN.md](TAKEDOWN.md).

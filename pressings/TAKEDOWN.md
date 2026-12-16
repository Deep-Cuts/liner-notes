# Taking something out of a pressing

If something in a pressing is yours and you want it out (an article's text, an item, a dump's entry, a picture's name or a captured frame), ask and it goes.

## How to ask

- Open an issue in this repository saying what it is (a game's name, the system and, if you have them, the Wikidata id, the dump's sha1 or the picture's file name) and why.
- If you'd rather not ask in public, write to TAKEDOWN-ADDRESS-TO-COME.

## What happens

1. It goes into `withdrawn.tsv` in this repository, with the day and your request.
2. Every pressing from then on leaves it out, and each release's `index.json` lists it.
3. Installs of Liner Notes delete their copy the next time they merge a pressing. What an install read from the source itself is its own.
4. If it can't wait for the next month, a release tagged `YYYY-MM.1` comes out at once without it.

Picture Disc's frames have their own takedown list as well, at [Deep-Cuts/picture-disc](https://github.com/Deep-Cuts/picture-disc). Asking either place is enough.

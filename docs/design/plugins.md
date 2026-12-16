# Plugins

Designed 2026-12-15. Question: Liner Notes is public and is a way to manage,
search and learn about games, never to obtain them. Until today the core
could also fetch a requested game and file it into the library, through
programs the owner runs at home. The owner still uses that on his own
install, so it has to keep working there without being part of the project.
This note says what a plugin is, how one is found and loaded, the small
interface it gets, how the page shows a plugin's controls without the core
naming any plugin, how the interface is versioned, and what happens when a
plugin breaks.

Read against `main` at 9539684. The fetching code is lifted out of the core
in the same change that builds the hooks; it now lives outside the project,
privately, and is not listed anywhere.

## In short

- **Kodi's model.** A clean core; users install what they choose. **The
  project lists and ships no plugin that obtains games**, links to none,
  and the core never downloads, updates or suggests a plugin. There is no
  marketplace and no index.
- **A plugin is a Python package in `<data folder>/plugins/<name>/`.** The
  data folder is already the volume every install keeps, so installing one
  needs no image change: copy the folder in and restart. With no `plugins`
  folder nothing is loaded and nothing changes.
- **Two names and one call.** The package sets `API = 1` and defines
  `register(host)`. Everything a plugin may do goes through `host`: routes
  under `/api/plugins/<name>/`, a request handler, a Settings summary,
  schedule work, events, a job lane, the log, Discord, and one script and
  one stylesheet for the page.
- **The page loads the plugin's own script.** The core lists loaded plugins
  in `/api/settings`; the page adds each one's `ui.js` (and `ui.css`) from
  the same origin, which the existing `script-src 'self'` policy allows.
  The script calls `LinerNotes.register(name, hooks)`, and the core calls
  those hooks at a few fixed places: a request's state and actions, a
  request's details, a panel under the Requests list, and a Settings panel.
  The core's code names no plugin.
- **Requests are a wishlist in the core.** A request is `wanted` until the
  game is in the library (`done`), however it got there. A plugin may claim
  other states for the requests it is working on; the core shows them with
  the plugin's words, and gives them back to `wanted` if that plugin is
  gone.
- **A broken plugin never stops the app.** A plugin that fails to import,
  asks for an interface version this core doesn't have, or raises in
  `register` is logged under Activity and listed on Settings as not loaded;
  the rest of the app starts as usual. A hook that raises later is logged
  and skipped; the request, the page or the schedule pass goes on.
- **Four phases**, the first two built with this note.

## 1. Recorded decisions

Made by the owner on 2026-12-15; recorded here, not reopened.

- **Fetching games leaves the public app.** The core keeps requests as a
  list of the games you want, with its Discord messages ("Requested ...",
  "... is in the library"), and nothing that searches for, fetches or files
  a game.
- **It survives as a plugin on the owner's install**, in a private
  repository, installed into his data folder. His stored settings and his
  requests in flight keep working across the change.
- **Kodi's stance on add-ons.** The project ships and lists no plugin that
  obtains games. The README says so in its Plugins section, and names no
  plugin and no download program.
- **No marketplace.** Plugins are folders a person copies in. The core
  never fetches one.
- **Scope:** what the lifted plugin needs, plus room to grow by adding hooks
  without breaking the ones there.

## 2. What a plugin is

A folder `<data folder>/plugins/<name>/` holding a Python package:

```
plugins/
  example/
    __init__.py      API = 1; NAME, VERSION (optional); def register(host)
    ui.js            optional: the page's side
    ui.css           optional
    ...              any other modules, imported relatively (from . import x)
```

- **`<name>`** is the folder's name: lower-case letters, digits and `_`,
  starting with a letter, at most 32 characters. It names the plugin in
  routes, the log and Settings. Folders that don't fit (`.git`,
  `__pycache__`, `old-copy`) are skipped without a word.
- **Loaded once, at start**, in name order, at the end of `Service`'s
  start-up, so every command (`serve`, `scan`, `sync`, `card`) sees the same
  plugins. Each is imported as `linernotes_plugins.<name>` so its relative
  imports work and two plugins never share a module name.
- **Plugins run with the app's rights.** A plugin is code; installing one is
  installing a program. That is why the core never fetches one, and why
  the page's script for it comes only from the folder its owner put there.
- **Settings** come from the environment and `config.json`, as the core's
  do: `host.setting("LINER_NOTES_X", "x")` reads the variable, then the
  file's key. Secrets stay on the server; a plugin's Settings summary is
  what the page sees.

## 3. The interface, version 1

`register(host)` gets a `plugins.Host`. Registrations made in `register` take
effect only when it returns; if it raises, none of them do.

| On `host` | What it is |
|---|---|
| `name`, `folder` | The plugin's name and its folder |
| `store`, `config` | The database (`Store`) and the core's `Config` |
| `setting(env, key, default)` | A setting from the environment, else `config.json` |
| `log(message, kind=None)` | A line under Activity, filed under `kind` or the plugin's name |
| `notify(message)` | A message to the Discord webhook, if one is set (Markdown, as the core's) |
| `submit(job, title, work, lane=None)` | A background job (`work(job)`), in `lane` or the plugin's own lane `plugin:<name>` |
| `route(method, path, fn)` | `GET` or `POST /api/plugins/<name>/<path>`; `fn(args)` returns JSON. `args` is the query (GET) or the JSON body (POST) |
| `script(file)`, `style(file)` | The page's script and stylesheet, served from the plugin's folder |
| `every(seconds, fn)` | Called from the schedule's pass at most that often |
| `on(event, fn)` | `requests.viewed` (the page asked for requests), `close(timeout)` (the service is stopping; return False if work is still writing) |
| `requests(states, cancel, fields=None, on=None)` | The request handler: see section 5 |
| `settings(fn)` | `fn()` returns a JSON summary for the plugin's Settings panel |
| `needs(program, why)` | A program the plugin runs and what for (`"unpacking ROM sets"`); a tuple names stand-ins, any one of which will do (`("7z", "7zz", "7za")`). One the server lacks is logged at start and shown on Settings |
| `running()` | The names of the background jobs queued or running, in every lane |
| `md(text)` | Text made safe for a `notify` message: no Markdown, no links |
| `rescan(system, folder, library=None)` | Read one system's folder of a library (the first, unless named) again after filing into it, and match its never-matched games |
| `pin(key, qid)` | Hold a library game to a Wikidata item, as the page's "This is the game" does |
| `rerank()` | Rank every game again, so a new one gets its crest and stamp |
| `read_history(systems)` | Read those systems' history, when a contact is set and no reading is under way; held for resume while background reading is stopped |
| `open_request(system, title, qid=None, states=None)` | The open request for a game (by item, or by name alone), in those states |
| `requestable(system, title, qid=None)` | Raises `ValueError` with the page's words when the game can't be asked for there |
| `settle_wanted()` | Close the wanted requests whose games are now in the library, sending each on to its device |
| `device(id)`, `send(key, device_id)` | A device's row; queue a library game to go to it. `KeyError` when either is gone |
| `nointro` | The No-Intro DATs, falsy when the install reads none: `read(path, header)` a cartridge's hashes, `lookup(dat, facts)` its dump's name, `names(dat)`, `clones(dat)` Retool's clone groups. `dat` and `header` are a system's (`systems.get(id)`) |
| `service` | The core's `Service` itself. Not part of the interface: see section 6 |

Errors a route raises map as the core's do: `ValueError` is a 400 with its
message, `KeyError` a 404, `plugins.Upstream` (a program the plugin talks to
said no or could not be reached) a 502, anything else a 500 with the
traceback in the server log.

## 4. On the page

**Why a script, not a JSON slot.** A slot the plugin describes in JSON
(buttons with labels and endpoints) is the safer idea on paper, but the
lifted plugin's main control is a search dialog with grouped results,
chips, a raw-names toggle and a device picker, and its requests have a
"pick one of these files" step. Describing those in JSON means building a
small UI language in the core for one plugin. A plugin-served script is
simpler and no less safe: it comes from the same server, out of a folder
only the owner writes, and the plugin's Python already runs with the app's
rights. The page never loads a script from anywhere else.

**Loading.** `/api/settings` lists `plugins`: for each loaded plugin its
name, title, version, the script and stylesheet URLs if any, and its
Settings summary; and `plugins_failed` with the reason for each one that
didn't load. The page adds the stylesheets and scripts once, at start. A
script calls:

```js
LinerNotes.register("example", {
  requestState(r) {},          // {cls, icon, label, pct, bar} for a state it claimed
  requestActions(r, ctx) {},   // buttons for a wanted request (game page and Requests list)
  requestDetail(r, reload) {}, // nodes under a request's state on the Requests list
  async requestsPanel(reload) {}, // {node, busy} under the Requests list
  settings(info) {},           // nodes for its panel on Settings
});
```

`LinerNotes` also offers the page's own helpers (`h`, `svg`, `ICON`, `api`,
`toast`, `modal`, `busyButton`, `fmtBytes`, `ago`, `plural`, `render`,
`pollJobs`, `DEV`, `itemHref`, `gameHref`), so a plugin's controls look like
the rest. Every hook call is wrapped: one that throws is logged to the
console and skipped. Once a script registers, a Requests or game page on
screen is drawn again so its buttons appear.

## 5. Requests as a wishlist

A request is `(system, title, qid or sha1, device, state, detail, progress)`.

- **The core's states** are `wanted` and `done`. `want` adds one;
  `settle_wanted` marks it done when the game turns up in the library,
  sends it on to its device, and says so on Discord. Remove takes a wanted
  or done one off the list.
- **A plugin claims states** with `host.requests(states={...}, cancel=fn)`:
  `states` maps each state to the page's label for it (`"working": "Working
  on it"`). While a request is in a claimed state the core leaves it alone:
  no settling, and Remove becomes Stop, which calls the plugin's `cancel(row)`.
  The plugin moves the request back to `wanted` or on to `done` itself, in
  the same table.
- **`fields(row)`** adds what the page needs to a request (`/api/requests`,
  and the request on a game page); its keys go under `r.ext[<name>]` so two
  plugins never overwrite each other.
- **`on()`** says whether the plugin can act on requests now; the page shows
  Requests even without a library while one can.
- **When a plugin is gone** (removed, or failed to load), a request in a
  state nobody claims is shown as wanted, with its last detail, and Remove
  puts it back to `wanted`. Nothing is lost: put the plugin back and it
  picks up its rows.
- **Badges** count requests in claimed states, as they counted fetches.

A plugin keeps its own data in its own tables (prefixed with its name, or
the tables it already had), created with `CREATE TABLE IF NOT EXISTS` and
`ALTER TABLE ... ADD COLUMN` in `register`. The core never drops a table or
a column a plugin added.

## 6. Versioning

- **`API` is one integer.** The core accepts the versions in
  `plugins.SUPPORTED` (today `{1}`) and refuses the rest with "written for
  interface N; this Liner Notes has 1".
- **Adding is not breaking.** New `host` methods, new events, new page hooks
  and new optional arguments keep `API = 1`. Renaming or removing one, or
  changing what an argument means, is version 2, and the core keeps
  accepting 1 alongside it for at least one release where it can.
- **`host.service` is outside the contract.** It is the core's own
  `Service`, which changes in any release. The lifted plugin used it widely
  (matching a filed game, the No-Intro index, sending to a device), because
  it was core code the morning it moved out. Phase 3 named what it reached
  for as `host` methods (section 3), added under `API = 1`, and moved the
  plugin onto them. `host.service` stays, so a plugin written before them
  keeps loading; a plugin that still uses it is tied to the core versions
  it was tested with. A plugin that needs the named methods checks for one
  (`hasattr(host, "rescan")`) and refuses to load on an older core, which
  Settings then shows with its reason.

## 7. Failure isolation

- **Loading.** Import, the version check and `register` run inside one
  `try` per plugin. A failure is logged under Activity (`plugins: <name> was
  not loaded: <reason>`), kept for Settings, and the next plugin loads.
  Registrations from a failed `register` are dropped whole.
- **Afterwards.** Routes run inside the server's error mapping; schedule
  work runs after the core's own pass, each plugin in its own `try`, logged
  at most once an hour per message; event handlers and `fields` are wrapped
  the same way, so a broken plugin costs its own features and nothing else.
- **On the page**, each hook call is wrapped as section 4 says.
- **No plugin runs on a page request's critical path without a wrap.** A
  slow plugin route makes its own button slow; it never holds Discover.

## 8. Migration

On an install that used the built-in fetching (the owner's), nothing is
dropped or rewritten:

- **Tables.** `requests` keeps its columns; the core no longer creates the
  fetch-only ones on a new install, and the plugin adds them when missing.
  The set tables stay and the plugin creates them on installs that never
  had them. Rows in flight keep their states, which the plugin claims, so
  a download half way through when the new image starts is picked up by
  the plugin's first poll.
- **Settings.** They were environment variables (and `config.json` keys),
  never database rows. The plugin reads the same names, so the install's
  `env_file` keeps working unchanged.
- **The image** keeps its system tools, so the plugin's unpacking works
  without an image change (phase 4).

## 9. Phases

1. (done with this note) **Hooks in the core.** `plugins.py` (loader,
   `Host`, routes, schedule, events, request handler), the server's
   `/api/plugins/` routes, `/api/settings`' lists, the page's
   `LinerNotes.register` and its hook points, Settings' Plugins panel, the
   wishlist states; tests for loading, refusal, isolation, routes, states
   and the page's hooks.
2. (done with this note) **Lift fetching out.** The code, its tests and its
   page parts move into the private plugin unchanged in behaviour; the core,
   its README and its compose example lose every trace; the owner's install
   gets the plugin in its data folder.
3. (done 2026-12-16) **Name what the lifted plugin reaches for.** Its
   `host.service` calls became `host` methods (file into the library, match
   and pin, send to a device, the No-Intro DATs, the jobs line, requests),
   tested in `tests/test_plugins.py`. The plugin's 1.1.0 uses only them;
   its 1.0.0 still runs on this core through `host.service`. It still
   imports a few of the core's modules for plain helpers (`systems`,
   `names`, `match`, `library`'s system sets, `history.load_catalog`):
   module functions, not the running core.
4. (done 2026-12-16) **System tools.** A plugin says which programs it
   runs with `host.needs`; `/api/settings` lists them under each plugin's
   `needs` (`{program, why, found}`), Settings shows a missing one under
   the plugin's name, and start-up logs it. The image keeps carrying
   `innoextract` and `7zip` by default, now as the `EXTRAS` build
   argument: measured on python:3.13-slim (Debian 13), innoextract adds
   9.2 MB with its Boost libraries and 7zip 10.4 MB, 19.6 MB of a
   218.8 MB image (4.5 MB of 54 MB compressed). `--build-arg EXTRAS=`
   leaves them out. They stay by default because the owner's install
   builds from this Dockerfile and its plugin needs both; dropping them
   from the default waits until that build passes `EXTRAS` itself.

## Left open

- **The image's tools.** Two unpacking programs only the lifted plugin
  uses stay in the default image (phase 4), as the `EXTRAS` build
  argument. Leaving them out by default is one line, once the owner's
  build passes `--build-arg EXTRAS="innoextract 7zip"`.
- **Plugin settings on the page.** Settings come from the environment, as
  the core's operator settings do. A plugin that wants page-editable
  settings can store them itself today; a shared form waits for a second
  plugin that needs one.
- **Reloading without a restart.** Plugins load once at start; adding,
  updating or removing one means a restart, which an install's update does
  anyway.

## Sources

- Code at 9539684: `linernotes/app.py` (`Service.__init__`, `want`,
  `settle_wanted`, `requests`, `cancel_request`, `badges`, `mode`, `_tick`,
  `close`), `linernotes/store.py` (the `requests` table),
  `linernotes/config.py`, `linernotes/web/server.py` (`CSP`, `do_GET`,
  `_fail`), `linernotes/web/static/app.js` (`requestState`, `itemActions`,
  `reqCard`, the Requests route, `requestRow`, Settings).
- Kodi's add-on model: the core ships a small official repository and the
  user decides what else to install; the project does not list or support
  third-party add-ons that obtain content.

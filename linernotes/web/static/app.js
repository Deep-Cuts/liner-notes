// Liner Notes: the page. Plain JavaScript, no build step.
"use strict";

// -- helpers --------------------------------------------------------------------------------
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style") el.style.cssText = v; // CSSOM, which the CSP allows; a style attribute it would block
    else if (k === "html") el.innerHTML = v; // only ever server-sanitised article HTML
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const svg = (path) => {
  const el = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  el.setAttribute("viewBox", "0 0 24 24");
  el.setAttribute("aria-hidden", "true");
  el.innerHTML = path;
  return el;
};
const ICON = {
  send: '<path d="M4 12 20 4l-5 16-3-7z"/><path d="m12 13 8-9"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  handheld: '<rect x="6" y="2.5" width="12" height="19" rx="2.5"/><rect x="8.5" y="5" width="7" height="6" rx="1"/><path d="M9.5 15.5h2M10.5 14.5v2"/>',
  ext: '<path d="M14 5h5v5M19 5l-8 8M17 14v5H5V7h5"/>',
  back: '<path d="M15 5 8 12l7 7"/>',
  next: '<path d="m9 5 7 7-7 7"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>',
  disc: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="2.2"/>',
  scan: '<path d="M4 8V5h3M17 5h3v3M20 16v3h-3M7 19H4v-3M7 12h10"/>',
  trash: '<path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/>',
  sync: '<path d="M19 8a7.5 7.5 0 0 0-13.5-1.5M5 16a7.5 7.5 0 0 0 13.5 1.5"/><path d="M5 4v3.5h3.5M19 20v-3.5h-3.5"/>',
};

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  let data = null;
  try { data = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok) throw new Error((data && data.error) || `${res.status} ${res.statusText}`);
  return data;
}

// The art tag changes when the scraper changes a game's pictures, so cached images never go stale.
const media = (g, i = "cover") => `/media?key=${encodeURIComponent(g.key)}&i=${i}${g.art ? `&v=${g.art}` : ""}`;

const gameHref = (key) => `#/game/${encodeURIComponent(key)}`;
const fmtBytes = (n) => {
  if (!n && n !== 0) return "";
  const u = ["bytes", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n < 10 && i ? n.toFixed(1) : Math.round(n)} ${u[i]}`;
};
const fmtDate = (s) => {
  if (!s) return "";
  const [y, m, d] = s.replace(/^-/, "").split("-");
  if (!m) return y;
  const dt = new Date(Date.UTC(+y, +m - 1, +(d || 1)));
  const opts = d ? { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" }
                 : { year: "numeric", month: "long", timeZone: "UTC" };
  return dt.toLocaleDateString(undefined, opts);
};
const ago = (t) => {
  if (!t) return "never";
  const s = Date.now() / 1000 - t;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
};

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("on");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("on"), 3200);
}

function card(g) {
  const art = h("div", { class: "art" });
  if (g.cover) {
    const img = h("img", { src: media(g), alt: "", loading: "lazy", decoding: "async" });
    img.addEventListener("error", () => { img.remove(); art.append(h("div", { class: "noart" }, g.name)); });
    // A grid where most covers are landscape (Spectrum loading screens) gets landscape slots,
    // so the screens don't stand under an empty band.
    img.addEventListener("load", () => {
      art.classList.toggle("wide", img.naturalWidth > img.naturalHeight);
      const grid = art.closest(".grid, .shelf-row");
      if (grid) grid.classList.toggle("wide-art", $$(".art.wide", grid).length * 2 > $$(".art", grid).length);
    });
    art.append(img);
  } else {
    art.append(h("div", { class: "noart" }, g.name));
  }
  const badges = [
    g.notes ? h("span", { class: "badge", title: "Has a Wikipedia history" }, "NOTES") : null,
    g.on ? h("span", { class: "badge dev", title: `On ${g.on_names}` }, g.on === 1 ? "ON HANDHELD" : `ON ${g.on} HANDHELDS`) : null,
  ].filter(Boolean);
  if (badges.length) art.append(h("div", { class: "badges" }, badges));
  const also = g.also && g.also.length ? g.also : null; // a shelf shows a game on several systems once
  return h("a", { class: "card", href: gameHref(g.key) }, art,
    h("div", { class: "t" }, g.name),
    h("div", { class: "s", title: also ? `Also on ${also.join(", ")}` : null },
      [g.year, g.system_name].filter(Boolean).join(" · ") + (also ? ` +${also.length}` : "")));
}

const plural = (n, word) => `${Number(n).toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

function shelf(title, games, link, make = card) {
  return h("section", { class: "shelf" },
    h("div", { class: "shelf-head" }, h("h2", {}, title), link || null),
    h("div", { class: "shelf-row" }, games.map((g) => make(g))));
}

function loading() {
  return h("div", { class: "grid" }, Array.from({ length: 12 }, () =>
    h("div", { class: "skeleton", style: "aspect-ratio:3/4" })));
}

function failed(err) {
  return h("div", { class: "empty" }, h("h2", {}, "That did not load"), h("p", {}, String(err.message || err)));
}

// Overlays (lightbox, modal, menus) close when the page changes.
const overlays = new Set();
function closeOverlays() { for (const close of [...overlays]) close(); }

const smooth = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

function setRail(open) {
  $("#rail").classList.toggle("open", open);
  $("#menu").setAttribute("aria-expanded", String(open));
}

// Any action that fails without its own handler still says so.
window.addEventListener("unhandledrejection", (e) => {
  const msg = e.reason && e.reason.message ? e.reason.message : String(e.reason || "Something went wrong");
  toast(msg);
});

// Background refreshes leave a page alone while the reader is typing in it.
const editing = () => {
  const a = document.activeElement;
  return !!(a && a.matches && a.matches("input, textarea, select")) || // anywhere, the search box too
    !!$("#main [data-dirty]") || !$("#modal").hidden || !$("#lightbox").hidden;
};
const refresh = () => { if (!editing()) render({ quiet: true }); };

// -- router -----------------------------------------------------------------------------------
const routes = [];
const route = (re, fn) => routes.push([re, fn]);
let heroTimer = null;

async function render({ quiet = false } = {}) {
  if (location.hash && !location.hash.startsWith("#/")) return; // an in-page anchor, not a route
  clearInterval(heroTimer);
  closeOverlays();
  const asked = location.hash;
  const hash = location.hash.slice(1) || "/";
  const [path, query] = hash.split("?");
  const params = new URLSearchParams(query || "");
  const main = $("#main");
  for (const a of $$(".rail nav a")) {
    const nav = a.dataset.nav;
    const on = (nav === "home" && path === "/") || (nav !== "home" && path.startsWith("/" + nav.replace(/s$/, "")));
    a.classList.toggle("on", on);
  }
  setRail(false);
  for (const [re, fn] of routes) {
    const m = path.match(re);
    if (m) {
      main.replaceChildren(path.startsWith("/game/") ? gameSkeleton() : loading());
      try {
        const view = await fn(m.slice(1).map(decodeURIComponent), params);
        if (location.hash !== asked) return; // the reader moved on while this loaded
        main.replaceChildren(view);
      } catch (e) {
        if (location.hash !== asked) return;
        main.replaceChildren(failed(e));
      }
      if (!quiet) {
        window.scrollTo(0, 0);
        main.focus({ preventScroll: true }); // tells a screen reader the page changed
      }
      return;
    }
  }
  main.replaceChildren(h("div", { class: "empty" }, h("h2", {}, "Nothing here")));
}

// -- home ---------------------------------------------------------------------------------------
route(/^\/$/, async () => {
  const d = await api("/api/home");
  const wrap = h("div", {});
  if (d.counts) $("#counts").textContent =
    `${plural(d.counts.games || 0, "game")} · ${plural(d.counts.systems || 0, "system")} · ${(d.counts.notes || 0).toLocaleString()} with notes`;
  if (!d.counts || !d.counts.games) {
    wrap.append(h("div", { class: "panel welcome" },
      h("div", {},
        h("h1", { class: "page-title" }, "Welcome to Liner Notes"),
        h("p", { class: "lede" }, "Nothing is in the library yet. Point Liner Notes at a folder laid out the way EmulationStation front ends expect (one folder per system, with optional gamelist.xml and images), then read it."),
        h("button", { class: "btn primary", onclick: async () => { await api("/api/scan", {}); pollJobs(true); toast("Reading the library"); } }, svg(ICON.scan), "Read the library")),
      h("div", { class: "muted" }, h("p", {}, "Library folders are set with LINER_NOTES_LIBRARY. See the README."))));
    return wrap;
  }
  const chips = h("div", { class: "filters status-chips" });
  const onWay = h("div", {});
  wrap.append(chips, onWay);
  const od = d.on_devices || { games: 0, devices: [] };
  // replaceChildren prints a null as the text "null", so leave the absent chips out.
  const statusChips = (going) => chips.replaceChildren(...[
    h("span", { class: "chip" }, "Everything on this page is on your server"),
    od.games ? h("a", { class: "chip teal", href: "#/on-devices" }, svg(ICON.handheld),
      od.devices.length === 1 ? `${od.games.toLocaleString()} on ${od.devices[0].name}` : `${od.games.toLocaleString()} on your devices`) : null,
    going ? h("a", { class: "chip accent", href: "#/requests" }, `${going} on the way`) : null].filter(Boolean));
  statusChips(0);
  if (requestsOn) {
    const showWay = async (rows) => {
      rows = rows || await api("/api/requests");
      const going = rows.filter((r) => ["downloading", "importing", "choose"].includes(r.state));
      statusChips(going.length);
      onWay.replaceChildren(going.length ? shelf("On the way", going,
        h("a", { class: "chip", href: "#/requests" }, "All requests"), wayCard) : "");
      clearTimeout(requestsTimer);
      if (going.some((r) => r.state !== "choose")) watchRequests(showWay, () => ["", "#", "#/"].includes(location.hash));
    };
    showWay().catch(() => {});
  }
  if (d.heroes.length) wrap.append(hero(d.heroes));
  if (d.needs_contact) {
    wrap.append(h("div", { class: "panel row", style: "margin-bottom:28px" },
      h("div", { class: "spacer" },
        h("b", {}, "History is one step away. "),
        h("span", { class: "muted" }, "Add a contact on the Settings page and Liner Notes will gather each game's Wikipedia history and Wikidata credits, politely and once.")),
      h("a", { class: "btn primary", href: "#/settings" }, "Open Settings")));
  }
  for (const s of d.shelves) wrap.append(shelf(s.title, s.games));
  return wrap;
});

function hero(items) {
  const el = h("section", { class: "hero", "aria-roledescription": "carousel" });
  const dots = h("div", { class: "dots" });
  let at = 0;
  const slides = items.map((it, i) => {
    // The screenshot sits whole on the right, over the matte: a gameplay shot (shot 0 is usually the title
    // screen), never cropped or zoomed. A small native capture is enlarged by a whole number, kept sharp.
    const shot = it.shots ? h("img", { src: media(it, it.shots > 1 ? 1 : 0), alt: "", decoding: "async" }) : null;
    if (shot) {
      shot.addEventListener("load", () => pixelFit(shot));
      shot.addEventListener("error", () => shot.remove());
    }
    const poster = h("img", { class: "poster", src: media(it), alt: "" });
    poster.addEventListener("error", () => poster.remove());
    // A landscape "cover" (a ZX Spectrum loading screen) is a screen, not a sleeve; the screenshot stands in.
    poster.addEventListener("load", () => { if (shot && poster.naturalWidth > poster.naturalHeight) poster.remove(); });
    const s = h("div", { class: "slide" + (i === 0 ? " on" : ""), "aria-hidden": i === 0 ? "false" : "true" },
      h("div", { class: "copy" }, poster,
        h("div", { class: "words" },
          h("div", { class: "kicker" }, [it.system_name, it.year].filter(Boolean).join(", ")),
          h("h2", {}, it.name),
          it.developer || it.genre ? h("div", { class: "meta" }, [it.developer, it.genre].filter(Boolean).join(" · ")) : null,
          it.blurb ? h("p", {}, it.blurb) : null,
          it.from_wikipedia && it.article ? h("div", { class: "attrib-mini" }, "From Wikipedia's ",
            h("a", { href: it.article_url, target: "_blank", rel: "noopener" }, it.article),
            ", ", h("a", { href: "https://creativecommons.org/licenses/by-sa/4.0/", target: "_blank", rel: "noopener" }, "CC BY-SA 4.0")) : null,
          h("a", { class: "btn primary", href: gameHref(it.key) }, svg(ICON.disc), h("span", {}, `See ${it.name}`)))),
      shot ? h("div", { class: "screen" }, shot) : null);
    if (i !== 0) $$("a", s).forEach((a) => a.setAttribute("tabindex", "-1"));
    const dot = h("button", { class: i === 0 ? "on" : "", "aria-label": `Show ${it.name}`, onclick: () => show(i) });
    dots.append(dot);
    return s;
  });
  function show(i) {
    slides[at].classList.remove("on");
    slides[at].setAttribute("aria-hidden", "true");
    $$("a", slides[at]).forEach((a) => a.setAttribute("tabindex", "-1"));
    dots.children[at].classList.remove("on");
    at = (i + slides.length) % slides.length;
    slides[at].classList.add("on");
    slides[at].setAttribute("aria-hidden", "false");
    $$("a", slides[at]).forEach((a) => a.removeAttribute("tabindex"));
    dots.children[at].classList.add("on");
  }
  el.append(...slides);
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let paused = reduce;
  if (slides.length > 1) {
    const pause = h("button", { class: "pause", "aria-pressed": String(paused) }, paused ? "Play" : "Pause");
    pause.addEventListener("click", () => {
      paused = !paused;
      pause.textContent = paused ? "Play" : "Pause";
      pause.setAttribute("aria-pressed", String(paused));
    });
    dots.prepend(pause);
    el.append(dots);
    const timer = setInterval(() => {
      if (!el.isConnected) { clearInterval(timer); return; } // the reader left before it showed
      if (!paused && !el.matches(":hover") && !el.contains(document.activeElement)) show(at + 1);
    }, 9000);
    heroTimer = timer;
  }
  return el;
}

// Enlarge a small native capture (Spectrum 256x192, Game Boy 160x144) by the largest whole number that fits its
// box, with hard pixel edges. Anything else, such as the library's pre-scaled 940x529 JPEGs, scales smoothly.
function pixelFit(img) {
  const box = img.parentElement;
  const w = img.naturalWidth, ht = img.naturalHeight;
  if (!box || !w || !ht || w > 640) return;
  const n = Math.floor(Math.min(box.clientWidth / w, box.clientHeight / ht));
  if (n < 2) return;
  img.style.width = `${w * n}px`;
  img.style.height = `${ht * n}px`;
  img.classList.add("pixel");
}

// -- systems ------------------------------------------------------------------------------------
route(/^\/systems$/, async () => {
  const list = await api("/api/systems");
  return h("div", {},
    h("h1", { class: "page-title" }, "Systems"),
    h("p", { class: "lede" }, "Every machine on your shelf, oldest first, with how much of its history Liner Notes has found."),
    list.length ? null : h("div", { class: "empty" }, h("h2", {}, "No systems yet"),
      h("p", {}, "Once the library has been read, each system folder shows up here. ", h("a", { href: "#/settings" }, "Read the library"))),
    h("div", { class: "systems" }, list.map((s) => h("a", { class: "sys", href: `#/system/${encodeURIComponent(s.id)}` },
      s.year ? h("span", { class: "y" }, s.year) : null,
      h("h3", {}, s.name),
      h("div", { class: "m" }, [s.maker, plural(s.games, "game")].filter(Boolean).join(" · ")),
      h("div", { class: "meter", title: `${s.notes} with notes` }, h("i", { style: `width:${s.games ? Math.round(100 * s.notes / s.games) : 0}%` })),
      h("div", { class: "m" }, `${s.notes.toLocaleString()} with liner notes`)))));
});

route(/^\/system\/([^/]+)$/, async ([id], params) => {
  const all = await api("/api/systems");
  const sys = all.find((s) => s.id === id);
  if (!sys) return h("div", { class: "empty" }, h("h2", {}, "No such system in the library"),
    h("p", {}, h("a", { href: "#/systems" }, "See every system")));
  return browse({ title: sys.name, sub: [sys.maker, sys.year].filter(Boolean).join(", "), system: id, notes: sys.notes, params });
});

route(/^\/on-devices$/, async (_m, params) => {
  const devices = await api("/api/devices");
  return browse({ title: devices.length === 1 ? `On ${devices[0].name}` : "On your devices",
    sub: "Games from your library that are on a device now, as of each device's last look.", params, devices });
});

route(/^\/search$/, async (_m, params) => {
  const q = params.get("q") || "";
  if (document.activeElement !== $("#q")) $("#q").value = q;
  if (!q.trim()) {
    setTimeout(() => $("#q").focus(), 0);
    return h("div", { class: "empty" }, h("h2", {}, "Search the library"),
      h("p", {}, "Type a game, a person or a company in the box above."));
  }
  const all = await api("/api/systems");
  return browse({ title: `Search: ${q}`, q, notes: all.reduce((n, s) => n + s.notes, 0), params });
});

const LETTERS = [..."ABCDEFGHIJKLMNOPQRSTUVWXYZ", "#"];

// A grid of games with filters: one system (with an A to Z index), or the results of a search.
// The filters are kept in the address, so going back to the list finds it as it was.
function browse({ title, sub, system = "", q = "", notes: noteCount = 0, params, devices = null }) {
  const own = !!(system || devices); // a list with its own filter box, not search results
  const searching = !own;
  const withNotes = noteCount > 0; // notes-based controls only once some game has them
  const state = { offset: 0, letter: system ? (params.get("letter") || "").toUpperCase().slice(0, 1) : "" };
  const grid = h("div", { class: "grid" });
  const more = h("button", { class: "btn", style: "margin:26px auto 0;display:none" }, "Show more");
  const count = h("span", { class: "muted" });
  const search = own ? h("input", { class: "text", type: "search", placeholder: "Filter by name, maker or credit", "aria-label": "Filter by name, maker or credit", value: params.get("q") || "" }) : null;
  const decade = h("select", { "aria-label": "Decade" }, h("option", { value: "" }, "Any decade"),
    [1950, 1960, 1970, 1980, 1990, 2000, 2010, 2020].map((d) => h("option", { value: d, selected: String(d) === params.get("decade") }, `${d}s`)));
  const sorts = [searching ? ["relevance", "Best match"] : null, ["name", "By name"], ["year", "By year"],
    ["added", "Recently added"], withNotes ? ["notes", "Longest notes"] : null].filter(Boolean);
  const defaultSort = sorts[0][0];
  const asked = sorts.some(([v]) => v === params.get("sort")) ? params.get("sort") : defaultSort;
  const sort = h("select", { "aria-label": "Sort" }, sorts.map(([v, l]) => h("option", { value: v, selected: v === asked }, l)));
  const flags = [["shots", "Has screenshots", "Games with at least one screenshot"],
    ["credits", "Has credits", "Games whose Wikidata entry credits people or companies"],
    ["matched", "Matched", "Games matched to Wikidata"],
    withNotes ? ["notes", "Only games with liner notes", "Games with a Wikipedia history"] : null]
    .filter(Boolean).map(([name, label, hint]) => {
      const box = h("input", { type: "checkbox", checked: params.get(name) === "1" });
      return { name, box, el: h("label", { class: "toggle", title: hint }, box, label) };
    });
  const devSel = devices && devices.length > 1 ? h("select", { "aria-label": "Device" }, h("option", { value: "all" }, "Any device"),
    devices.map((d) => h("option", { value: d.id, selected: String(d.id) === params.get("device") }, d.name))) : null;
  const letters = system ? h("nav", { class: "letters", "aria-label": "Games by first letter" }) : null;
  const paintLetters = (have) => {
    const on = new Set(have);
    letters.replaceChildren(...["", ...LETTERS].map((l) => h("button", {
      type: "button", "aria-pressed": String(state.letter === l), disabled: !!l && !on.has(l) && state.letter !== l,
      "aria-label": l === "" ? "All letters" : l === "#" ? "Names starting with a number or symbol" : `Names starting with ${l}`,
      onclick: () => { state.letter = l; changed(); },
    }, l || "All")));
  };
  const text = () => (own ? search.value.trim() : q);
  const filtered = () => !!(decade.value || state.letter || (devSel && devSel.value !== "all") || flags.some((f) => f.box.checked));
  const query = () => {
    const p = new URLSearchParams();
    if (text()) p.set("q", text());
    if (decade.value) p.set("decade", decade.value);
    if (sort.value !== defaultSort) p.set("sort", sort.value);
    for (const f of flags) if (f.box.checked) p.set(f.name, "1");
    if (state.letter) p.set("letter", state.letter);
    if (devSel && devSel.value !== "all") p.set("device", devSel.value);
    return p;
  };
  let seq = 0;
  async function load(reset) {
    const mine = ++seq; // only the latest request may touch the grid
    if (reset) state.offset = 0;
    more.disabled = true;
    const p = query();
    if (system) p.set("system", system);
    if (devices && !p.has("device")) p.set("device", "all");
    p.set("sort", sort.value);
    p.set("offset", state.offset);
    p.set("limit", 120);
    if (reset && letters) p.set("letters", "1");
    let d;
    try { d = await api("/api/games?" + p); }
    finally { if (mine === seq) more.disabled = false; }
    if (mine !== seq) return;
    if (reset) grid.replaceChildren();
    if (d.letters) paintLetters(d.letters);
    grid.append(...d.games.map(card));
    state.offset += d.games.length;
    count.textContent = plural(d.total, "game");
    more.style.display = state.offset < d.total ? "flex" : "none";
    if (!d.total) grid.replaceChildren(nothing());
  }
  // An empty result says what to try next rather than only "no".
  function nothing() {
    const t = text();
    const steps = [];
    if (filtered()) steps.push(h("button", { class: "btn", onclick: () => {
      decade.value = ""; state.letter = "";
      if (devSel) devSel.value = "all";
      for (const f of flags) f.box.checked = false;
      changed();
    } }, "Clear the filters"));
    if (system && t) steps.push(h("a", { class: "btn", href: `#/search?q=${encodeURIComponent(t)}` }, "Search every system"));
    if (t && requestsOn) steps.push(h("a", { class: "btn primary", href: `#/requests?${new URLSearchParams(system ? { title: t, system } : { title: t })}` }, `Request ${t}`));
    if (t) steps.push(h("a", { class: "btn ghost", href: `https://www.wikidata.org/w/index.php?search=${encodeURIComponent(t)}`, target: "_blank", rel: "noopener noreferrer" }, "Find it on Wikidata", svg(ICON.ext)));
    if (devices && !t && !filtered()) {
      return h("div", { class: "empty", style: "grid-column:1/-1" },
        h("h2", {}, "Nothing from your library is on a device yet"),
        h("p", {}, "Send a game from its page, or have Liner Notes look at what a device already holds."),
        h("div", { class: "row next" }, h("a", { class: "btn", href: "#/devices" }, "Devices")));
    }
    return h("div", { class: "empty", style: "grid-column:1/-1" },
      h("h2", {}, t ? `Nothing in the library matches “${t}”` : "No games match"),
      h("p", {}, filtered() ? "The filters may be hiding it." : t ? "It may be under another name, or not in the library yet." : "Try fewer filters."),
      steps.length ? h("div", { class: "row next" }, steps) : null);
  }
  function changed() {
    const p = query();
    const path = system ? `/system/${encodeURIComponent(system)}` : devices ? "/on-devices" : "/search";
    history.replaceState(history.state, "", `#${path}${p.toString() ? "?" + p : ""}`);
    load(true).catch((e) => grid.replaceChildren(failed(e)));
  }
  let t;
  if (search) search.addEventListener("input", () => { clearTimeout(t); t = setTimeout(changed, 250); });
  for (const el of [decade, sort, devSel, ...flags.map((f) => f.box)].filter(Boolean)) el.addEventListener("change", changed);
  more.addEventListener("click", () => { if (!more.disabled) load(false).catch((e) => toast(e.message)); });
  load(true).catch((e) => grid.replaceChildren(failed(e)));
  return h("div", {},
    h("h1", { class: "page-title" }, title),
    sub ? h("p", { class: "lede" }, sub) : null,
    system && requestsOn ? h("p", { style: "margin:-6px 0 16px" }, h("a", { class: "chip", href: `#/system/${encodeURIComponent(system)}/missing` }, "Games you don't have")) : null,
    h("div", { class: "filters" }, search, devSel, decade, sort, flags.map((f) => f.el), h("span", { class: "spacer" }), count),
    letters, grid, more);
}

// -- timeline -------------------------------------------------------------------------------------
route(/^\/timeline$/, async () => {
  const d = await api("/api/timeline");
  // A run of quiet years (fewer than 4 games each) shares one row, so the early and late
  // years don't each take a screen of mostly empty strip.
  const rows = [];
  for (const y of d.years) {
    const last = rows[rows.length - 1];
    if (y.games < 4 && last && last.quiet) Object.assign(last, { to: y.year, games: last.games + y.games, notes: last.notes + y.notes });
    else rows.push({ from: y.year, to: y.year, games: y.games, notes: y.notes, quiet: y.games < 4 });
  }
  const span = (r) => (r.from === r.to ? String(r.from) : `${r.from}-${r.to}`);
  const decades = [...new Set(d.years.map((y) => Math.floor(y.year / 10) * 10))];
  const list = h("div", {});
  const observer = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      observer.unobserve(e.target);
      const { from, to } = e.target.dataset;
      const y = from === to ? from : `${from}-${to}`;
      const strip = $(".strip", e.target);
      api(`/api/year?year=${from}${to !== from ? `&to=${to}` : ""}`).then((r) => {
        strip.replaceChildren(...r.games.slice(0, 18).map(card));
        if (r.games.length > 18) strip.append(h("a", { class: "btn small more", href: `#/year/${y}` }, `All ${r.games.length}`));
      }).catch((err) => strip.replaceChildren(h("p", { class: "muted" }, `Could not load ${y}: ${err.message}`)));
    }
  }, { rootMargin: "400px" });
  for (const r of rows) {
    const launched = d.launches.filter((l) => l.year >= r.from && l.year <= r.to)
      .map((l) => (r.from === r.to ? `${l.name} launches` : `${l.name} launches in ${l.year}`));
    const row = h("section", { class: "year", id: `y${r.from}`, "data-from": r.from, "data-to": r.to },
      h("div", {},
        h("a", { class: r.from === r.to ? "n" : "n range", href: `#/year/${span(r)}`, style: "text-decoration:none" }, span(r)),
        h("div", { class: "c" }, `${plural(r.games, "game")}${r.notes ? `, ${r.notes} with notes` : ""}`),
        launched.length ? h("div", { class: "launch" }, launched.join(". ")) : null),
      h("div", { class: "strip" }, h("div", { class: "skeleton", style: "width:112px;aspect-ratio:3/4" })));
    list.append(row);
    observer.observe(row);
  }
  return h("div", {},
    h("h1", { class: "page-title" }, "Timeline"),
    h("p", { class: "lede" }, "The library year by year, by first release. Teal notes mark a machine's launch."),
    h("div", { class: "decades" }, decades.map((dd) => h("button", { class: "chip", onclick: () => {
      const first = rows.find((r) => r.to >= dd);
      if (first) document.getElementById(`y${first.from}`).scrollIntoView({ behavior: smooth(), block: "start" });
    } }, `${dd}s`))),
    d.years.length ? list : h("div", { class: "empty" }, "No release years yet. They come from gamelist.xml files and from Wikidata."));
});

route(/^\/year\/(\d{4})(?:-(\d{4}))?$/, async ([y, to]) => {
  if (!/^\d{4}$/.test(to)) to = ""; // the router hands over a missing group as "undefined"
  const d = await api(`/api/year?year=${y}${to ? `&to=${to}` : ""}`);
  const span = to && to !== y ? `${y}-${to}` : String(y);
  return h("div", {},
    h("h1", { class: "page-title" }, span),
    h("p", { class: "lede" }, `${plural(d.games.length, "game")} first released ${to && to !== y ? `from ${y} to ${to}` : `in ${y}`}.`),
    h("div", { class: "grid" }, d.games.map(card)));
});

// -- game ------------------------------------------------------------------------------------------
// The page opens like an album: title and actions on top, then the box and the game's screen side by side.
route(/^\/game\/(.+)$/, async ([key]) => {
  const [g, jobs] = await Promise.all([
    api(`/api/game?key=${encodeURIComponent(key)}`),
    api("/api/jobs").catch(() => null),
  ]);
  // The cover's shape decides the layout and its colour tints the header. Only a game that has one
  // asks for it (no 404 for the rest), and a slow one still shows, as a portrait box with no tint.
  const cover = g.cover ? await loadImage(media(g), 4000) : null;
  document.title = `${g.name} · Liner Notes`;
  const shown = !!g.cover;
  // A landscape "cover" (a Spectrum loading screen, a scan of a wide box) is a screen, not a poster.
  const wide = !!(cover && cover.naturalWidth > cover.naturalHeight);
  const frames = [];
  if (wide) frames.push({ src: media(g), label: "Cover" });
  // Shot 0 is usually the title screen, so with two or more the stage opens on the second.
  const lead = g.shots >= 2 ? 1 : 0;
  for (let i = 0; i < g.shots; i++) frames.push({ src: media(g, i), label: `Screenshot ${i + 1}` });
  // A lone shot is often a menu (Joe Blade IV asks for a joystick); a loading screen says more.
  const start = g.shots >= 2 ? lead + (wide ? 1 : 0) : 0;

  const top = h("section", { class: "game-top" });
  const hue = cover ? tint(cover) : null;
  if (hue) top.style.setProperty("--tint", hue);

  const devs = [g.developer, g.publisher && g.publisher !== g.developer ? g.publisher : null].filter(Boolean).join(" / ");
  const meta = h("div", { class: "game-meta" }, h("div", {},
    h("span", {}, h("a", { href: `#/system/${encodeURIComponent(g.system)}` }, g.system_name)),
    g.released ? h("span", {}, fmtDate(g.released)) : g.year ? h("span", {}, g.year) : null,
    devs ? h("span", {}, devs) : null,
    g.genre ? h("span", {}, g.genre) : null,
    g.players ? h("span", {}, `${g.players} player${g.players === "1" ? "" : "s"}`) : null));
  // Wikidata's name only when it says something the title doesn't.
  const known = g.match.label && !sameName(g.match.label, g.name)
    ? h("div", { class: "wd" }, `Known to Wikidata as ${g.match.label}.`) : null;
  const onChips = deviceChips(g);
  const mini = shown && !wide ? h("img", { class: "mini", src: media(g), alt: "" }) : null;
  top.append(h("div", { class: "game-band" },
    h("div", { class: "game-title" + (mini ? "" : " no-mini") }, mini,
      h("div", { class: "copy" }, h("h1", {}, g.name), meta, known, alsoLine(g)),
      h("div", { class: "actions" }, sendMenu(g), ...onChips)),
    spread(g, shown && !wide, frames, start),
    frames.length ? carousel(g, [frames[start], ...frames.filter((f, i) => i !== start)]) : null));

  const people = g.facts.filter((f) => f.group === "people");
  const companies = g.facts.filter((f) => f.group === "companies");
  const work = g.facts.filter((f) => f.group === "work");
  const credits = [...companies, ...people];
  const about = g.description ? [h("h2", { class: "sec" }, "About the game"), h("div", { class: "box-copy" }, g.description)] : [];
  const notes = h("div", { class: "notes" });
  const side = h("aside", { class: "side" });
  const panel = (title, ...kids) => h("div", { class: "panel" }, h("h3", {}, title), ...kids);
  const kind = g.article ? "article" : g.facts.length ? "facts" : "plain";

  if (kind === "article") {
    notes.append(...article(g).filter(Boolean));
    if (g.description) notes.append(h("h2", { class: "sec", style: "margin-top:34px" }, "About the game"), h("div", { class: "box-copy" }, g.description));
    if (credits.length) side.append(panel("Credits", factList(credits, creditLink)));
  } else if (kind === "facts") {
    const why = historyNote(g, historyJob(jobs));
    notes.append(factsSummary(g), ...(why ? [h("p", { class: "note history" }, why)] : []), ...about);
    if (credits.length) notes.append(h("section", { class: "credits" }, h("h2", { class: "sec" }, "Credits"), factList(credits, creditLink)));
  } else {
    notes.append(...about);
    const details = [["Released", g.released ? fmtDate(g.released) : g.year], ["Developer", g.developer],
      ["Publisher", g.publisher], ["Genre", g.genre], ["Players", g.players]].filter(([, v]) => v);
    if (details.length) side.append(panel("Details", h("dl", { class: "facts" },
      details.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]))));
  }
  if (g.releases.length) side.append(releasesPanel(g.releases));
  if (work.length) side.append(panel("The work", factList(work, workLink)));
  side.append(panel("Further reading",
    h("div", { class: "links" }, g.links.map((l) => h("a", { href: l.url, target: "_blank", rel: "noopener noreferrer" }, l.label, svg(ICON.ext))))));
  if (g.transfers.length) side.append(panel("Sent to devices",
    g.transfers.map((t) => h("div", { class: "release" }, h("span", {}, t.device), h("span", { class: `state ${t.state}` }, t.state)))));

  return h("div", { class: "game" }, top,
    h("div", { class: "game-body" + (kind === "plain" ? " solo" : "") }, notes.children.length ? notes : null, side),
    gameFoot(g, kind === "plain" ? historyNote(g, historyJob(jobs)) : null));
});

function gameSkeleton() {
  return h("div", { class: "game-skel", "aria-hidden": "true" },
    h("div", { class: "skeleton t1" }), h("div", { class: "skeleton t2" }),
    h("div", { class: "skel-spread" }, h("div", { class: "skeleton sk-box" }), h("div", { class: "skeleton sk-stage" })),
    h("div", { class: "skeleton line" }), h("div", { class: "skeleton line" }), h("div", { class: "skeleton line short" }));
}

// Resolves with the decoded picture, or null if it fails or takes too long; the page never waits more than that.
function loadImage(src, ms = 1500) {
  return new Promise((resolve) => {
    const img = new Image();
    const t = setTimeout(() => resolve(null), ms);
    img.onload = () => { clearTimeout(t); resolve(img); };
    img.onerror = () => { clearTimeout(t); resolve(null); };
    img.src = src;
  });
}

// The header is a flat, very dark matte in the cover's strongest hue: read from a few pixels, averaged as
// angles weighted by how colourful each pixel is. A grey or unreadable cover gives null (the CSS falls back).
function tint(img) {
  try {
    const c = document.createElement("canvas");
    c.width = c.height = 24;
    const ctx = c.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(img, 0, 0, 24, 24);
    const px = ctx.getImageData(0, 0, 24, 24).data;
    let x = 0, y = 0, w = 0;
    for (let i = 0; i < px.length; i += 4) {
      const r = px[i] / 255, gr = px[i + 1] / 255, b = px[i + 2] / 255;
      const max = Math.max(r, gr, b), chroma = max - Math.min(r, gr, b);
      if (chroma < 0.08) continue;
      const hue = 60 * (max === r ? ((gr - b) / chroma + 6) % 6 : max === gr ? (b - r) / chroma + 2 : (r - gr) / chroma + 4);
      x += Math.cos(hue * Math.PI / 180) * chroma;
      y += Math.sin(hue * Math.PI / 180) * chroma;
      w += chroma;
    }
    if (w < 6) return null;
    const hue = (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;
    const agree = Math.hypot(x, y) / w; // 1 when the whole cover is one hue
    return `hsl(${Math.round(hue)} ${Math.round(18 + 24 * agree)}% 12%)`;
  } catch (e) { return null; }
}

// Old captures (a Game Boy's 160x144, a Spectrum's 256x192) are enlarged by whole steps with crisp pixels;
// anything else, the scraper's 940x529 JPEGs included, is fitted smoothly at its own shape.
function fitPixels(img, bw, bh) {
  const nw = img.naturalWidth, nh = img.naturalHeight;
  const k = nw && nw <= 640 ? Math.floor(Math.min(bw / nw, bh / nh)) : 0;
  img.classList.toggle("px", k >= 2);
  img.style.width = k >= 2 ? `${nw * k}px` : "";
  img.style.height = k >= 2 ? `${nh * k}px` : "";
}

function spread(g, poster, frames, start) {
  if (!poster && !frames.length) return null;
  const box = poster ? h("div", { class: "game-box" }, h("img", { src: media(g), alt: `${g.name} box art` })) : null;
  if (!frames.length) return h("div", { class: "spread box-only" }, box);
  let at = start;
  const img = h("img", { alt: "" });
  const stage = h("button", { class: "stage", "aria-label": "Show larger", onclick: () => lightbox(g.name, frames, at) }, img);
  const fit = () => fitPixels(img, stage.clientWidth, stage.clientHeight);
  img.addEventListener("load", fit);
  if (window.ResizeObserver) new ResizeObserver(fit).observe(stage);
  const thumbs = frames.length > 1 ? h("div", { class: "thumbs" }, frames.map((f, i) =>
    h("button", { "aria-label": f.label, onclick: () => show(i) }, h("img", { src: f.src, alt: "", loading: "lazy" })))) : null;
  function show(i) {
    at = i;
    img.src = frames[i].src;
    img.alt = frames[i].label;
    if (thumbs) [...thumbs.children].forEach((b, j) => { b.classList.toggle("on", j === i); b.setAttribute("aria-pressed", String(j === i)); });
  }
  show(start);
  return h("div", { class: "spread" + (box ? "" : " solo") }, box, h("div", { class: "gallery" }, stage, thumbs));
}

// Below 820px the screens are one full-width row to swipe through, the stage's picture first.
function carousel(g, frames) {
  const count = h("span", { class: "count", "aria-hidden": "true" }, `1 / ${frames.length}`);
  const track = h("div", { class: "track" }, frames.map((f, i) =>
    h("button", { "aria-label": `${f.label}, show larger`, onclick: () => lightbox(g.name, frames, i) },
      h("img", { src: f.src, alt: "", loading: "lazy" }))));
  track.addEventListener("scroll", () => {
    count.textContent = `${Math.round(track.scrollLeft / Math.max(1, track.clientWidth)) + 1} / ${frames.length}`;
  }, { passive: true });
  return h("div", { class: "carousel" }, track, frames.length > 1 ? count : null);
}

// Names compared the way matching does, loosely: case, punctuation and a leading "Disney's" don't count.
const nameKey = (s) => (s || "").replace(/^\s*[A-Z][\w.]*(?:\s[A-Z][\w.]*)?['’]s\s+(?=\S)/, "").toLowerCase()
  .normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/^the\s+|,\s*the$/g, "").replace(/[^a-z0-9]+/g, "");
const sameName = (a, b) => nameKey(a) === nameKey(b);

function alsoLine(g) {
  if (!g.also || !g.also.length) return null;
  const per = {};
  for (const a of g.also) per[a.system_name] = (per[a.system_name] || 0) + 1;
  const label = (a) => !sameName(a.name, g.name) ? `${a.name} (${a.system_name})`
    : per[a.system_name] > 1 ? `${a.system_name} (${a.key.split("/").pop()})` : a.system_name;
  return h("div", { class: "also" }, "Also in your library: ",
    g.also.map((a, i) => [i ? ", " : "", h("a", { class: "local", href: gameHref(a.key) }, label(a))]));
}

const searchHref = (q) => `#/search?q=${encodeURIComponent(q)}`;
const creditLink = (v) => h("a", { href: searchHref(v.text), title: `${v.text} in your library` }, v.text);
const workLink = (v) => v.key ? h("a", { class: "local", href: gameHref(v.key), title: "In your library" }, v.text)
  : v.wiki ? h("a", { href: wikiUrl(v.wiki), target: "_blank", rel: "noopener noreferrer" }, v.text) : v.text;
const factList = (fs, link) => h("dl", { class: "facts" }, fs.map((f) => [h("dt", {}, f.label),
  h("dd", {}, f.values.map((v, i) => [i ? ", " : "", link(v)]))]));

function releasesPanel(rs) {
  const row = (r) => h("div", { class: "release" + (r.here ? " here" : "") }, h("span", {}, fmtDate(r.date)),
    h("span", {}, [r.places.join(", "), r.platform].filter(Boolean).join(" · "), r.here ? h("span", { class: "this" }, " (this system)") : null));
  const head = h("h3", {}, "Releases");
  if (rs.length <= 8) return h("div", { class: "panel" }, head, rs.map(row));
  const first = rs.filter((r, i) => i === 0 || r.here);
  return h("div", { class: "panel" }, head, first.map(row),
    h("details", { class: "more-releases" }, h("summary", {}, `All ${rs.length} releases`), rs.map(row)));
}

function article(g) {
  const art = g.article;
  const toc = h("div", { class: "toc" });
  const body = h("div", { class: "article" });
  body.append(h("div", { class: "lead", html: art.lead }));
  art.sections.forEach((s, i) => {
    const id = `s${i}`;
    const tag = s.level <= 2 ? "h3" : s.level === 3 ? "h4" : "h5";
    body.append(h(tag, { id }, s.title));
    if (s.html) body.append(h("div", { html: s.html }));
    if (s.level <= 2) toc.append(h("button", { class: "chip", onclick: () => document.getElementById(id).scrollIntoView({ behavior: smooth() }) }, s.title));
  });
  for (const a of $$("a", body)) {
    const t = a.dataset.wiki;
    if (t && g.local_links[t]) {
      a.href = gameHref(g.local_links[t]);
      a.classList.add("local");
      a.title = "In your library";
    } else {
      a.target = "_blank";
      a.rel = "noopener noreferrer";
    }
  }
  return [h("h2", { class: "sec" }, "Liner notes"), toc.children.length > 1 ? toc : null, body,
    h("p", { class: "attrib" }, "From the Wikipedia article ",
      h("a", { href: art.url, target: "_blank", rel: "noopener noreferrer" }, art.title),
      art.revid ? [" (", h("a", { href: art.revision_url, target: "_blank", rel: "noopener noreferrer" }, `revision ${art.revid}`), ")"] : null,
      ", by its contributors, under ",
      h("a", { href: "https://creativecommons.org/licenses/by-sa/4.0/", target: "_blank", rel: "noopener noreferrer" }, "CC BY-SA 4.0"),
      `. Read ${ago(art.fetched_at)}; reduced to its prose.`)];
}

// A few sentences from Wikidata's facts, and nothing they don't say: who made it, when, what came before and after.
function factsSummary(g) {
  const by = Object.fromEntries(g.facts.map((f) => [f.prop, f.values]));
  const link = (v) => v.key ? h("a", { class: "local", href: gameHref(v.key), title: "In your library" }, v.text)
    : h("a", { href: searchHref(v.text) }, v.text);
  const list = (vs, max = 3) => {
    const items = vs.slice(0, max).map(link);
    if (vs.length > max) items.push("others");
    return items.map((x, i) => [i === 0 ? "" : i === items.length - 1 ? " and " : ", ", x]);
  };
  const years = g.releases.map((r) => parseInt(r.date, 10)).filter((y) => y > 0);
  const year = years.length ? Math.min(...years) : g.year;
  let genre = by.P136 ? by.P136[0].text : "";
  if (genre && !/(\bgames?|'em up|platformer|shooter|simulator|roguelike)$/i.test(genre)) genre += " game";
  const what = [year, genre || "game"].filter(Boolean).join(" ");
  // The facts describe the Wikidata item, so name it as Wikidata does (a file may be called "MK2").
  const out = [`${g.match.label || g.name} is ${/^[aeiou]/i.test(what) ? "an" : "a"} ${what}`];
  const devs = by.P178 || [];
  const pubs = (by.P123 || []).filter((p) => !devs.some((d) => d.text === p.text));
  if (devs.length) out.push(" by ", list(devs));
  if (pubs.length) out.push(devs.length ? ", published by " : " published by ", list(pubs));
  if (by.P86) out.push(", with music by ", list(by.P86));
  out.push(".");
  const roles = [["P170", "created"], ["P287", "designed"], ["P57", "directed"], ["P162", "produced"], ["P943", "programmed"]]
    .filter(([p]) => by[p]).map(([p, verb]) => [`${verb} by `, list(by[p])]);
  if (roles.length) out.push(" It was ", roles.map((r, i) => [i === 0 ? "" : i === roles.length - 1 ? " and " : ", ", r]), ".");
  if (by.P179) {
    const s = by.P179[0];
    out.push(" It is part of the ", s.key ? link(s) : s.text, /series$/i.test(s.text) ? "." : " series.");
  }
  if (by.P155) out.push(" It follows ", list(by.P155), by.P156 ? [" and is followed by ", list(by.P156)] : null, ".");
  else if (by.P156) out.push(" It is followed by ", list(by.P156), ".");
  if (by.P144) out.push(" It is based on ", list(by.P144), ".");
  return h("p", { class: "summary" }, out);
}

// What the history sync is doing now, from the jobs list: reading credits, reading articles, or something else.
function historyJob(jobs) {
  const j = (jobs || []).find((x) => x.lane === "wiki" && (x.state === "running" || x.state === "queued"));
  if (!j) return null;
  const m = /^(Credits and dates|Reading Wikipedia): (\d+) of (\d+)/.exec(j.progress || "");
  if (!m) return { phase: "other" };
  return { phase: m[1] === "Credits and dates" ? "credits" : "articles", at: `${(+m[2]).toLocaleString()} of ${(+m[3]).toLocaleString()}` };
}

// Why there is no history on the page yet, said only as far as the data goes.
function historyNote(g, job) {
  const st = g.history || {};
  if (!st.matched || g.article) return null;
  // Wikipedia's title without its disambiguator: "Aerostar", not "Aerostar (video game)".
  const title = (g.match.enwiki || "").replace(/\s*\([^)]*\)$/, "");
  const has = title ? `Wikipedia has an article on ${title}.` : "";
  if (!g.contact) return `${has} Add a contact on the Settings page and Liner Notes will ${title ? "read it" : "gather its credits"}.`.trim();
  if (!st.facts_fetched) {
    if (job && job.phase === "credits") return `Credits are on their way (${job.at}).${title ? ` After them, Liner Notes will read Wikipedia's article on ${title}.` : ""}`;
    if (job) return `Credits are on their way.${title ? ` After them, Liner Notes will read Wikipedia's article on ${title}.` : ""}`;
    return `${has} Liner Notes will read ${title ? "it and " : ""}the credits the next time it gathers history.`.trim();
  }
  if (!title) return `Wikipedia has no English article on ${g.match.label || g.name} yet.`;
  if (st.article_failed) return `${has} Reading it failed, so Liner Notes will try again later.`;
  if (job && job.phase === "credits") return `${has} Liner Notes will read it after the credits (${job.at}).`;
  if (job && job.phase === "articles") return `${has} Liner Notes is reading articles now (${job.at}) and will reach it.`;
  if (job) return `${has} Liner Notes will read it as it gathers history.`;
  return `${has} Liner Notes will read it the next time it gathers history.`;
}

// The quiet end of the page: the file, and where the history came from (or a way to find it).
function gameFoot(g, why) {
  const fileBody = h("div", {}, h("p", { class: "muted" }, "Reading the file…"));
  const file = h("details", { class: "file" },
    h("summary", {}, "File ", h("span", { class: "faint" }, [g.path, fmtBytes(g.size)].filter(Boolean).join(" · "))), fileBody);
  file.addEventListener("toggle", () => {
    if (file.open && !file.dataset.read) { file.dataset.read = "1"; loadCartridge(g, fileBody); }
  });
  const find = h("button", { class: "linkish", onclick: () => picker(g) }, g.match.qid ? "Wrong game?" : "Find it");
  const line = g.match.qid
    ? h("p", { class: "provenance" }, `Matched to Wikidata as ${g.match.label || g.match.qid}`,
        g.match.method === "pinned" ? " (chosen by hand)" : "", ". ", find)
    : h("p", { class: "provenance" }, "Not matched to Wikidata. ", find);
  return h("div", { class: "game-foot" }, why ? h("p", { class: "provenance" }, why) : null, line, file);
}

const wikiUrl = (t) => "https://en.wikipedia.org/wiki/" + encodeURIComponent(t.replace(/ /g, "_"));

async function loadCartridge(g, el) {
  try {
    const c = await api(`/api/cartridge?key=${encodeURIComponent(g.key)}`);
    const rows = (c.facts || []).map(([k, v]) => [k, v]);
    if (c.dat) rows.unshift(["No-Intro", c.dat]);
    if (c.size) rows.push(["File size", fmtBytes(c.size)]);
    if (c.crc32) rows.push(["CRC32", c.crc32]);
    if (c.sha1) rows.push(["SHA-1", c.sha1]);
    el.replaceChildren(rows.length ? h("dl", { class: "facts mono" }, rows.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]))
                                   : h("p", { class: "muted" }, c.note || "No header to read for this system."));
  } catch (e) {
    el.replaceChildren(h("p", { class: "muted" }, e.message));
  }
}

// The "On <device>" chips beside a game's Send button; past two devices, one chip counts them.
function deviceChips(g) {
  return g.on_devices.length > 2
    ? [h("span", { class: "chip teal", title: g.on_devices.map((d) => d.name).join(", ") }, svg(ICON.check), `On ${g.on_devices.length} devices`)]
    : g.on_devices.map((d) => h("span", { class: "chip teal" }, svg(ICON.check), `On ${d.name}`));
}

function sendMenu(g) {
  const wrap = h("div", { class: "menu-wrap" });
  const label = h("span", {}, "Send to device");
  const btn = h("button", { class: "btn primary", "aria-expanded": "false" }, svg(ICON.send), label);
  // The button shows how its sends are going (pollJobs announces each poll), one or several
  // devices at once. When a send lands, the "On <device>" chip is added here and now, so it
  // never waits on a page refresh that an open lightbox or a focused box would hold back.
  const active = new Map(); // transfer id -> { device, state, pct }
  const show = () => {
    const all = [...active.values()];
    btn.classList.toggle("sending", all.length > 0);
    if (!all.length) {
      label.textContent = "Send to device";
      return btn.style.removeProperty("--sent");
    }
    const pct = Math.round(all.reduce((n, t) => n + t.pct, 0) / all.length);
    const running = all.some((t) => t.state === "running");
    label.textContent = all.length > 1
      ? `Sending to ${all.length} devices… ${running ? pct + "%" : ""}`.trim()
      : running ? (all[0].pct ? `Sending… ${all[0].pct}%` : "Sending…") : "Queued…";
    btn.style.setProperty("--sent", `${pct}%`);
  };
  const landed = (deviceId, device) => {
    if (!g.on_devices.some((d) => d.id === deviceId)) g.on_devices.push({ id: deviceId, name: device });
    const actions = wrap.parentElement;
    if (!actions) return;
    for (const c of actions.querySelectorAll(":scope > .chip.teal")) c.remove();
    actions.append(...deviceChips(g));
  };
  let shown = false; // a button that was on the page and has left it (the page changed) stops listening
  const on = (e) => {
    if (btn.isConnected) shown = true;
    else if (shown) return window.removeEventListener("linernotes:jobs", on);
    for (const [tid, t] of active) {
      const j = e.detail.find((x) => x.name === `transfer:${tid}`);
      if (!j) continue;
      if (j.state === "queued" || j.state === "running") {
        t.state = j.state;
        t.pct = j.state === "running" ? parseInt(j.progress, 10) || 0 : 0;
        continue;
      }
      active.delete(tid);
      if (!shown) continue;
      const r = j.result || {};
      if (j.state === "failed") toast(`Could not send to ${t.device}: ${j.error}`);
      else if (r.cancelled || j.state === "stopped") toast("Sending stopped");
      else if (r.waiting) toast(`${t.device} is offline; ${g.name} goes when it is back`);
      else { landed(t.deviceId, t.device); toast(`${g.name} is on ${t.device}`); }
    }
    show();
    if (!active.size) window.removeEventListener("linernotes:jobs", on);
  };
  const track = (tid, deviceId, device) => {
    if (!active.size) window.addEventListener("linernotes:jobs", on);
    active.set(tid, { deviceId, device, state: "queued", pct: 0 });
    show();
  };
  for (const t of g.transfers || []) if (["queued", "sending"].includes(t.state)) track(t.id, t.device_id, t.device);
  let open = null;
  const close = () => {
    if (!open) return;
    open.remove(); open = null; btn.setAttribute("aria-expanded", "false");
    overlays.delete(close); document.removeEventListener("keydown", esc);
  };
  const esc = (e) => { if (e.key === "Escape") { close(); btn.focus(); } };
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (open) return close();
    const on = new Set(g.on_devices.map((d) => d.id));
    open = h("div", { class: "dropdown" },
      g.devices.length ? h("div", { class: "h" }, "Send to") : null,
      g.devices.map((d) => h("button", { "data-name": d.name, onclick: async () => {
        close();
        try { const r = await api("/api/send", { key: g.key, device: d.id }); track(r.id, d.id, d.name); pollJobs(true); }
        catch (err) { toast(err.message); }
      } }, svg(on.has(d.id) ? ICON.check : ICON.send), d.name, on.has(d.id) ? h("span", { class: "faint" }, " (again)") : null)),
      g.on_devices.length ? h("div", { class: "h" }, "Remove from") : null,
      g.on_devices.map((d) => h("button", { class: "danger", "data-name": d.name, onclick: async () => {
        close();
        if (!confirm(`Remove ${g.name} from ${d.name}? The file is deleted from the device.`)) return;
        try { await api("/api/remove", { key: g.key, device: d.id }); toast(`Removing from ${d.name}`); pollJobs(true); }
        catch (err) { toast(err.message); }
      } }, svg(ICON.trash), d.name)),
      h("a", { href: "#/devices" }, svg(ICON.scan), g.devices.length ? "Manage devices" : "Add a device first"));
    if (g.devices.length > 8) {
      const filter = h("input", { class: "text", type: "search", placeholder: "Filter devices", "aria-label": "Filter devices" });
      filter.addEventListener("click", (e) => e.stopPropagation());
      filter.addEventListener("input", () => {
        const q = filter.value.trim().toLowerCase();
        for (const b of open.querySelectorAll("button[data-name]")) b.hidden = !!q && !b.dataset.name.toLowerCase().includes(q);
      });
      open.prepend(filter);
      setTimeout(() => filter.focus(), 0);
    }
    wrap.append(open);
    btn.setAttribute("aria-expanded", "true");
    overlays.add(close);
    document.addEventListener("keydown", esc);
    const first = $("button, a", open);
    if (first) first.focus();
    setTimeout(() => document.addEventListener("click", close, { once: true }));
  });
  wrap.append(btn);
  return wrap;
}

function lightbox(title, frames, i) {
  const lb = $("#lightbox");
  const n = frames.length;
  let at = i;
  const img = h("img", { alt: "" });
  const label = h("span", { class: "muted" });
  const fit = () => fitPixels(img, innerWidth * 0.92, innerHeight * 0.84);
  img.addEventListener("load", fit);
  const show = () => { img.src = frames[at].src; img.alt = frames[at].label; label.textContent = `${at + 1} of ${n}`; };
  const back = document.activeElement;
  const close = () => {
    lb.hidden = true; lb.replaceChildren(); document.removeEventListener("keydown", key);
    removeEventListener("resize", fit);
    overlays.delete(close);
    if (back && back.focus) back.focus();
  };
  const key = (e) => {
    if (e.key === "Escape") close();
    if (e.key === "Tab") trapFocus(e, lb);
    if (e.key === "ArrowRight") { at = (at + 1) % n; show(); }
    if (e.key === "ArrowLeft") { at = (at - 1 + n) % n; show(); }
  };
  lb.replaceChildren(img, h("div", { class: "bar" },
    n > 1 ? h("button", { class: "btn small", onclick: (e) => { e.stopPropagation(); at = (at - 1 + n) % n; show(); } }, svg(ICON.back), "Previous") : null,
    label,
    n > 1 ? h("button", { class: "btn small", onclick: (e) => { e.stopPropagation(); at = (at + 1) % n; show(); } }, "Next", svg(ICON.next)) : null,
    h("button", { class: "btn small", onclick: close }, svg(ICON.close), "Close")));
  lb.onclick = (e) => { if (e.target === lb) close(); };
  lb.setAttribute("role", "dialog");
  lb.setAttribute("aria-modal", "true");
  lb.setAttribute("aria-label", `Pictures of ${title}`);
  document.addEventListener("keydown", key);
  addEventListener("resize", fit);
  overlays.add(close);
  show();
  lb.hidden = false;
  $("button:last-of-type", lb).focus();
}

function trapFocus(e, box) {
  const items = $$("button, a[href], input, select, textarea", box).filter((x) => !x.disabled && x.offsetParent !== null);
  if (!items.length) return;
  const first = items[0], last = items[items.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}

function modal(...content) {
  const m = $("#modal");
  const back = document.activeElement;
  const close = () => {
    m.hidden = true; m.replaceChildren(); document.removeEventListener("keydown", esc);
    overlays.delete(close);
    if (back && back.focus) back.focus();
  };
  const esc = (e) => { if (e.key === "Escape") close(); if (e.key === "Tab") trapFocus(e, m); };
  const box = h("div", { class: "box", role: "dialog", "aria-modal": "true", "aria-labelledby": "modal-title" }, ...content);
  const title = $("h2", box);
  if (title) title.id = "modal-title";
  m.replaceChildren(box);
  m.onclick = (e) => { if (e.target === m) close(); };
  document.addEventListener("keydown", esc);
  overlays.add(close);
  m.hidden = false;
  const first = $("input, button", box);
  if (first) first.focus();
  return close;
}

async function picker(g) {
  const list = h("div", {}, h("p", { class: "muted" }, "Looking…"));
  const q = h("input", { class: "text", type: "search", placeholder: "Search Wikidata by name", "aria-label": "Search Wikidata by name", value: g.name, style: "flex:1" });
  const close = modal(
    h("h2", {}, "Which game is this?"),
    h("p", { class: "muted" }, g.match.qid
      ? "Liner Notes matched names against Wikidata's games for this system. Pick the right one, search for it, or say this game is not on Wikidata."
      : "Liner Notes found no confident match among Wikidata's games for this system. Pick one, or search for it."),
    h("form", { class: "row", style: "margin:14px 0", onsubmit: (e) => { e.preventDefault(); load(q.value); } }, q, h("button", { class: "btn" }, "Search")),
    list,
    h("div", { class: "row", style: "margin-top:16px" },
      // Only when the current match is wrong: it removes the match and the credits that came with it.
      g.match.qid ? h("button", { class: "btn ghost", onclick: () => {
        if (confirm(`Say ${g.name} is not on Wikidata? Its match to ${g.match.label || g.match.qid} and the credits from it are removed.`)) choose(null);
      } }, "Not on Wikidata") : null,
      g.match.method === "pinned" ? h("button", { class: "btn ghost", onclick: () => choose("auto") }, "Let Liner Notes decide") : null,
      h("span", { class: "spacer" }),
      h("button", { class: "btn", onclick: () => close() }, "Close")));
  async function choose(qid) {
    try {
      await api("/api/pin", { key: g.key, qid });
      close();
      toast(qid ? "Saved. Reading its history…" : "Saved.");
      pollJobs(true);
      setTimeout(refresh, qid ? 4000 : 200);
    } catch (e) { toast(e.message); }
  }
  async function load(text) {
    list.replaceChildren(h("p", { class: "muted" }, "Looking…"));
    try {
      const c = await api(`/api/candidates?key=${encodeURIComponent(g.key)}${text ? "&q=" + encodeURIComponent(text) : ""}`);
      list.replaceChildren(...(c.length ? c.map((x) => h("div", { class: "cand" },
        h("div", { class: "grow" }, h("b", {}, x.label || x.qid), " ",
          h("span", { class: "faint" }, [x.year, x.description, x.qid].filter(Boolean).join(" · ")),
          x.enwiki ? h("div", { class: "note" }, `Wikipedia: ${x.enwiki}`) : null),
        x.qid === g.match.qid ? h("span", { class: "chip accent" }, "Current") :
          h("button", { class: "btn small", onclick: () => choose(x.qid) }, "Use this"))) :
        [h("p", { class: "muted" }, "Nothing found. Try another spelling.")]));
    } catch (e) { list.replaceChildren(h("p", { class: "muted" }, e.message)); }
  }
  load("");
}

// -- requests ---------------------------------------------------------------------------------------
// Off unless the server has Prowlarr and SABnzbd set up; the page asks once.
let requestsOn = false;
let requestsTimer = null;

// One timer for the Requests page: while something is on its way it
// reloads the list (only the list, so a half-typed request survives), and
// waits while a dialog is open rather than giving up.
function watchRequests(reload, still = () => location.hash.split("?")[0] === "#/requests") {
  clearTimeout(requestsTimer);
  requestsTimer = setTimeout(() => {
    if (!still()) return;
    if (!$("#modal").hidden || !$("#lightbox").hidden) watchRequests(reload, still);
    else reload().catch(() => watchRequests(reload, still));
  }, 4000);
}

// A request on Discover's "On the way" shelf: no cover yet, so a sleeve.
function wayCard(r) {
  const queued = r.state === "downloading" && /^(Queued|Paused|Grabbing|Fetching)/i.test(r.detail || "");
  const label = r.state === "choose" ? "Pick a file" : r.state === "importing" ? "Filing into the library"
    : queued ? "Waiting in SABnzbd" : `Downloading · ${Math.round(r.progress || 0)}%`;
  return h("a", { class: `card req ${r.state}`, href: "#/requests", title: r.detail || "" },
    h("div", { class: "art sleeve" },
      h("span", { class: "badge st" }, r.state === "choose" ? "NEEDS YOU" : "REQUESTED"),
      h("div", { class: "sl-sys" }, r.system_name), h("div", { class: "sl-t" }, r.title)),
    h("div", { class: "t" }, r.title),
    h("div", { class: `s state ${queued ? "queued" : r.state}` }, label),
    r.state === "downloading" && !queued ? h("div", { class: "progress", role: "progressbar", "aria-valuenow": Math.round(r.progress || 0), "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": "Downloaded" },
      h("i", { style: `width:${Math.max(2, Math.min(100, r.progress || 0))}%` })) : null);
}

// A button that stays disabled while its call is in flight.
function busyButton(attrs, label, fn) {
  const b = h("button", { ...attrs, onclick: async () => {
    if (b.disabled) return;
    b.disabled = true;
    try { await fn(); } catch (e) { toast(e.message); } finally { b.disabled = false; }
  } }, label);
  return b;
}

route(/^\/requests$/, async (_m, params) => {
  if (!requestsOn) return requestsOff();
  const [list, syslist, devices] = await Promise.all([api("/api/requests"), api("/api/requests/systems"), api("/api/devices")]);
  const sys = h("select", { name: "system", "aria-label": "System" },
    h("option", { value: "" }, "Pick a system"),
    syslist.map((s) => h("option", { value: s.id, selected: s.id === params.get("system") }, s.name)));
  const title = h("input", { class: "text", name: "title", placeholder: "The game's name", "aria-label": "The game's name", autocomplete: "off", value: params.get("title") || null });
  const form = h("form", { class: "request-form", onsubmit: (e) => {
    e.preventDefault();
    if (!sys.value) return toast("Pick a system first");
    if (title.value.trim().length < 2) return toast("Type the game's name");
    findRelease({ system: sys.value, title: title.value.trim(), devices });
  } },
    h("label", { class: "field" }, "System", sys),
    h("label", { class: "field" }, "Game", title),
    h("button", { class: "btn primary" }, "Find it"));
  const listBox = h("div", {});
  async function reload(rows) {
    rows = rows || await api("/api/requests");
    listBox.replaceChildren(rows.length ? h("table", { class: "list" },
      h("thead", {}, h("tr", {}, h("th", {}, "Game"), h("th", {}, "State"), h("th", {}, ""))),
      h("tbody", {}, rows.map((r) => requestRow(r, reload)))) :
      h("p", { class: "muted" }, "Nothing requested yet."));
    clearTimeout(requestsTimer);
    if (rows.some((r) => ["downloading", "importing"].includes(r.state))) watchRequests(reload);
  }
  await reload(list);
  return h("div", {},
    h("h1", { class: "page-title" }, "Requests"),
    h("p", { class: "lede" }, "Ask for a game you don't have. Liner Notes looks for it with your Prowlarr, fetches it with your SABnzbd, checks it against the No-Intro DATs and files it in the library, then sends it on to a device if you like."),
    h("div", { class: "panel" }, form,
      h("p", { class: "note", style: "margin-top:10px" }, "Or open a system and choose ", h("b", {}, "Games you don't have"), " to pick from everything Wikidata lists for it.")),
    h("div", { class: "panel", style: "margin-top:22px" },
      h("h3", { style: "font:600 20px var(--serif);margin-bottom:10px" }, "On the way and done"),
      listBox));
});

function requestRow(r, reload) {
  const act = (label, cls, fn) => busyButton({ class: `btn small ${cls}`, "aria-label": `${label} ${r.title}` }, label,
    async () => { if (await fn() !== false) await reload(); });
  const finished = ["done", "failed", "cancelled"].includes(r.state);
  return h("tr", {},
    h("td", {},
      r.game_key ? h("a", { href: gameHref(r.game_key) }, r.game || r.title) : h("b", {}, r.title),
      h("div", { class: "note" }, [r.system_name, r.device ? `then to ${r.device}` : ""].filter(Boolean).join(" · ")),
      r.release ? h("div", { class: "note" }, `${r.release}${r.size ? " · " + fmtBytes(r.size) : ""}${r.indexer ? " · " + r.indexer : ""}`) : null),
    h("td", {},
      h("span", { class: `state ${r.state}` }, r.state === "choose" ? "pick a file" : r.state),
      r.detail ? h("div", { class: "note" }, r.detail) : null,
      r.state === "downloading" ? h("div", { class: "progress", role: "progressbar", "aria-valuenow": Math.round(r.progress), "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": "Downloaded" },
        h("i", { style: `width:${Math.max(2, Math.min(100, r.progress))}%` })) : null,
      r.state === "choose" ? h("div", { style: "margin-top:8px" }, r.files.map((f) => h("div", { class: "cand" },
        h("div", { class: "grow" }, h("b", {}, f.dat || f.path), h("div", { class: "note" }, [f.dat ? f.path : "", fmtBytes(f.size), f.dat ? "verified dump" : ""].filter(Boolean).join(" · "))),
        busyButton({ class: "btn small", "aria-label": `Take ${f.dat || f.path}` }, "Take this", async () => {
          await api("/api/requests/choose", { id: r.id, path: f.path });
          toast("Filing it"); pollJobs(true); await reload();
        })))) : null,
      h("div", { class: "note" }, ago(r.updated_at))),
    h("td", {}, finished ? act("Clear", "ghost", () => api("/api/requests/cancel", { id: r.id }))
      : act("Cancel", "ghost", async () => {
        if (!confirm(`Stop fetching ${r.title}? What was downloaded is deleted.`)) return false;
        await api("/api/requests/cancel", { id: r.id });
      })));
}

function requestsOff() {
  return h("div", { class: "empty" }, h("h2", {}, "Requests are off"),
    h("p", {}, "They need your own Prowlarr and SABnzbd. The README's Requests section says how to set them up."));
}

route(/^\/system\/([^/]+)\/missing$/, async ([id]) => {
  if (!requestsOn) return requestsOff();
  const devices = await api("/api/devices");
  const list = h("div", { class: "missing-list" });
  const count = h("span", { class: "muted" });
  const more = h("button", { class: "btn", style: "margin:20px auto 0;display:none" }, "Show more");
  const search = h("input", { class: "text", type: "search", placeholder: "Filter by name", "aria-label": "Filter by name" });
  let offset = 0, seq = 0, sysName = id;
  async function load(reset) {
    const mine = ++seq;
    if (reset) offset = 0;
    const d = await api(`/api/missing?system=${encodeURIComponent(id)}&q=${encodeURIComponent(search.value)}&offset=${offset}`);
    if (mine !== seq) return;
    sysName = d.system.name;
    title.textContent = `${d.system.name}: games you don't have`;
    if (reset) list.replaceChildren();
    if (!d.catalog) list.replaceChildren(h("p", { class: "muted" }, "Liner Notes hasn't read Wikidata's list for this system yet. Gather history on the Settings page first, or request a game by name on the Requests page."));
    list.append(...d.games.map((g) => h("div", { class: "cand" },
      h("span", { class: "yr" }, g.year || ""),
      h("div", { class: "grow" }, h("b", {}, g.label), g.enwiki ? h("div", { class: "note" }, h("a", { href: wikiUrl(g.enwiki), target: "_blank", rel: "noopener" }, "Wikipedia")) : null),
      g.requested && !["failed", "cancelled"].includes(g.requested) ? h("span", { class: "chip accent" }, g.requested === "done" ? "Requested" : "On the way") :
        h("button", { class: "btn small", "aria-label": `Request ${g.label}`, onclick: () => findRelease({ system: id, title: g.label, qid: g.qid, devices }) }, "Request"))));
    offset += d.games.length;
    count.textContent = plural(d.total, "game");
    more.style.display = offset < d.total ? "flex" : "none";
    if (d.catalog && !d.total) list.replaceChildren(h("p", { class: "muted" }, search.value ? "No games match." : "You have every game Wikidata lists for it."));
  }
  const title = h("h1", { class: "page-title" }, "Games you don't have");
  let t;
  search.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => load(true).catch((e) => toast(e.message)), 250); });
  more.addEventListener("click", () => load(false).catch((e) => toast(e.message)));
  await load(true);
  return h("div", {}, title,
    h("p", { class: "lede" }, `Every ${sysName} game Wikidata knows of that the library doesn't have, by name. `, h("a", { href: `#/system/${encodeURIComponent(id)}` }, "Back to the library")),
    h("div", { class: "filters" }, search, h("span", { class: "spacer" }), count), list, more);
});

function findRelease({ system, title, qid, devices }) {
  const results = h("div", {}, h("p", { class: "muted" }, "Asking Prowlarr… this can take a minute."));
  const q = h("input", { class: "text", type: "search", value: title, "aria-label": "Search for", style: "flex:1" });
  const dev = h("select", { "aria-label": "Then send it to" }, h("option", { value: "" }, "Just the library"),
    (devices || []).map((d) => h("option", { value: d.id }, `Then send it to ${d.name}`)));
  const close = modal(
    h("h2", {}, `Find ${title}`),
    h("p", { class: "muted" }, "Pick the release that is this one game. Single games for this system come first; collections and other systems are marked."),
    h("form", { class: "row", style: "margin:14px 0", onsubmit: (e) => { e.preventDefault(); load(); } }, q, h("button", { class: "btn" }, "Search")),
    h("div", { class: "row", style: "margin-bottom:6px" }, dev),
    results,
    h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: () => close() }, "Close")));
  let seq = 0;
  async function load() {
    const mine = ++seq;
    results.replaceChildren(h("p", { class: "muted" }, "Asking Prowlarr… this can take a minute."));
    try {
      const list = await api("/api/requests/search", { system, title: q.value });
      if (mine !== seq) return;
      results.replaceChildren(...(list.length ? list.map((r) => h("div", { class: "cand" },
        h("div", { class: "grow" }, h("b", {}, r.title),
          h("div", { class: "note" }, [fmtBytes(r.size), r.indexer, r.category, r.age ? `${r.age} days old` : ""].filter(Boolean).join(" · ")),
          r.warnings.map((w) => h("div", { class: "warn" }, w))),
        busyButton({ class: "btn small", "aria-label": `Request ${r.title}` }, "Request", async () => {
          await api("/api/requests", { token: r.token, title, qid, device: dev.value || null });
          close();
          toast(`Requested ${title}`);
          if (location.hash === "#/requests") render({ quiet: true }); else location.hash = "#/requests";
        }))) :
        [h("p", { class: "muted" }, "Nothing that looks like this game. Try a shorter or different name.")]));
    } catch (e) { if (mine === seq) results.replaceChildren(h("p", { class: "muted" }, e.message)); }
  }
  load();
}

// -- devices ----------------------------------------------------------------------------------------
route(/^\/devices$/, async () => {
  const [list, key, transfers] = await Promise.all([api("/api/devices"), api("/api/devices/key"), api("/api/transfers")]);
  const wrap = h("div", {},
    h("h1", { class: "page-title" }, "Devices"),
    h("p", { class: "lede" }, "Knulli handhelds on your network. Liner Notes sees what is on each one and can send games to it, with box art, over SSH."));
  // Devices down the wide column, the form to add one beside them.
  wrap.append(h("div", { class: "devices" },
    h("div", { class: "device-list" }, list.length ? list.map(deviceCard) :
      h("div", { class: "panel" }, h("p", { class: "muted", style: "margin:0" }, "No devices yet. Set one up with the steps below, then add it with the form."))),
    h("div", { class: "panel" }, h("h3", { style: "font:600 20px var(--serif);margin-bottom:12px" }, "Add a Knulli device"), deviceForm({}, key.key))));
  wrap.append(h("div", { class: "panel", style: "margin-top:22px" },
    h("h3", { style: "font:600 20px var(--serif);margin-bottom:14px" }, "Setting up a device"),
    h("ol", { class: "steps" },
      h("li", {}, "On the handheld: ", h("b", {}, "System Settings → Services"), ", turn on SSH. Its address is under Network Settings."),
      h("li", {}, "Install this key on it, once. From any computer on your network (Knulli's root password is ", h("code", {}, "linux"), " unless you changed it):",
        h("pre", { class: "key" }, `ssh root@<handheld address> "mkdir -p /userdata/system/.ssh && echo '${key.key}' >> /userdata/system/.ssh/authorized_keys"`),
        h("button", { class: "btn small", onclick: (e) => copyText(key.key, e.currentTarget.previousElementSibling) }, "Copy the key")),
      h("li", {}, "Add it here and press ", h("b", {}, "Check"), ", then ", h("b", {}, "Look at games"), "."),
      h("li", {}, "If Check says the key was refused and the handheld's card is exFAT (Knulli's SHARE partition, readable from Windows), ssh can't use keys kept there. Edit the device and give its root password instead."))));
  wrap.append(h("div", { class: "panel", style: "margin-top:22px" },
    h("div", { class: "row", style: "margin-bottom:10px" }, h("h3", { style: "font:600 20px var(--serif)" }, "Transfers"), h("span", { class: "spacer" }),
      transfers.some((t) => t.state === "waiting") ? h("button", { class: "btn small", onclick: async () => { await api("/api/transfers/retry", {}); pollJobs(true); toast("Trying again"); } }, "Try waiting ones now") : null),
    transfers.length ? h("table", { class: "list" }, h("thead", {}, h("tr", {}, h("th", {}, "Game"), h("th", {}, "Device"), h("th", {}, "State"), h("th", {}, ""))),
      h("tbody", {}, transfers.map((t) => h("tr", {},
        h("td", {}, h("a", { href: gameHref(t.game_key) }, t.game || t.game_key)),
        h("td", {}, t.device),
        h("td", {}, h("span", { class: `state ${t.state}` }, t.state), t.detail ? h("div", { class: "note" }, t.detail) : null, h("div", { class: "note" }, ago(t.updated_at))),
        h("td", {}, ["queued", "waiting", "sending"].includes(t.state) ? h("button", { class: "btn small ghost", onclick: async () => { await api("/api/transfers/cancel", { id: t.id }); render(); } }, "Cancel") : null)))))
      : h("p", { class: "muted" }, "Nothing sent yet. Open a game and use Send to device.")));
  return wrap;
});

function deviceCard(d) {
  const st = d.status || {};
  const status = st.online ? h("span", { class: "status on" }, h("i", {}), `Online${st.version ? " · " + st.version : ""}`)
    : st.error ? h("span", { class: "status off" }, h("i", {}), st.error)
    : h("span", { class: "status" }, h("i", {}), "Not checked yet");
  const act = (path, label) => async () => {
    try { await api(path, { id: d.id }); toast(label); pollJobs(true); setTimeout(refresh, 2500); }
    catch (e) { toast(e.message); }
  };
  const el = h("div", { class: "panel device" },
    h("div", { class: "row" }, h("h3", {}, d.name), h("span", { class: "spacer" }), status),
    h("p", { class: "muted", style: "margin:6px 0 12px" }, `${d.user}@${d.host}:${d.port} · ${d.roms_path}${d.has_password ? " · signs in with a password" : ""}`),
    st.free ? h("p", { class: "note" }, `${fmtBytes(st.free)} free · last seen ${ago(d.seen_at)}`) : null,
    d.systems.length ? h("ul", { class: "sys-counts", "aria-label": "Games on it by system" }, d.systems.map((s) =>
      h("li", { title: `${s.known} of them match the library` }, h("span", {}, s.name), h("span", { class: "n" }, s.games.toLocaleString())))) :
      h("p", { class: "note" }, d.scanned_at ? "No games found on it." : "Not looked at yet."),
    h("div", { class: "row", style: "margin-top:12px" },
      h("button", { class: "btn small", onclick: act("/api/devices/probe", "Checking") }, "Check"),
      h("button", { class: "btn small", onclick: act("/api/devices/scan", "Looking at its games") }, svg(ICON.scan), "Look at games"),
      h("button", { class: "btn small ghost", onclick: () => {
        const close = modal(h("h2", {}, `Edit ${d.name}`), deviceForm(d, null, () => close()));
      } }, "Edit"),
      h("span", { class: "spacer" }),
      h("button", { class: "btn small ghost danger", onclick: async () => {
        if (!confirm(`Forget ${d.name}? Nothing on the device is touched.`)) return;
        await api("/api/devices/delete", { id: d.id }); render();
      } }, "Forget")));
  return el;
}

function deviceForm(d, key, done) {
  const f = (name, label, value, attrs = {}) => h("label", { class: "field" }, label, h("input", { class: "text", name, value: value ?? "", ...attrs }));
  const folders = h("textarea", { name: "folders", rows: 3, placeholder: '{"arcade": "fbneo"}' }, d.folders && Object.keys(d.folders).length ? JSON.stringify(d.folders) : "");
  const form = h("form", { class: "form-grid", onsubmit: async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    try {
      data.folders = data.folders.trim() ? JSON.parse(data.folders) : {};
    } catch (err) { return toast("Folder overrides must be JSON, like {\"arcade\": \"fbneo\"}"); }
    if (d.id) data.id = d.id;
    try { await api("/api/devices", data); toast("Saved"); if (done) done(); render(); }
    catch (err) { toast(err.message); }
  } },
    f("name", "Name", d.name, { required: true, placeholder: "RG35XX Plus" }),
    f("host", "Address", d.host, { required: true, placeholder: "192.168.1.40 or knulli.local" }),
    f("user", "User", d.user || "root"),
    f("port", "SSH port", d.port || 22, { type: "number", min: 1, max: 65535 }),
    f("roms_path", "ROM folder", d.roms_path || "/userdata/roms"),
    f("password", "Password (only if the key is refused)", "", { type: "password", autocomplete: "new-password",
      placeholder: d.has_password ? "Saved (type a new one to replace it)" : "Leave empty to use the key" }),
    d.has_password ? h("label", { class: "toggle", style: "align-self:end" }, h("input", { type: "checkbox", name: "forget_password" }), "Forget the saved password") : null,
    h("label", { class: "field", style: "grid-column:1/-1" }, "Folder overrides (optional, JSON: system id to folder name)", folders),
    h("div", { class: "row", style: "grid-column:1/-1" }, h("button", { class: "btn primary" }, d.id ? "Save" : "Add device"),
      d.id ? h("button", { class: "btn ghost", type: "button", onclick: async () => { await api("/api/devices/forget-host-key", { id: d.id }); toast("Host key forgotten"); } }, "Forget host key") : null));
  form.addEventListener("input", () => { form.dataset.dirty = "1"; });
  return form;
}

// -- settings ----------------------------------------------------------------------------------------
route(/^\/settings$/, async () => {
  const [s, events] = await Promise.all([api("/api/settings"), api("/api/events")]);
  const contact = h("input", { class: "text", value: s.contact, placeholder: "you@example.org or https://example.org/about", style: "width:100%" });
  const interval = h("input", { class: "text", type: "number", min: "0.5", step: "0.5", value: s.interval, style: "width:100px" });
  const discord = h("input", { class: "text", type: "url", placeholder: s.discord ? "Saved (paste a new one to replace it)" : "https://discord.com/api/webhooks/…", style: "width:100%" });
  const hours = h("input", { class: "text", type: "number", min: "0", value: s.auto_library_hours, style: "width:100px" });
  const auto = h("input", { type: "checkbox", checked: s.auto_history });
  auto.addEventListener("change", () => save({ auto_history: auto.checked }));
  const save = async (body, msg) => { try { await api("/api/settings", body); toast(msg || "Saved"); } catch (e) { toast(e.message); } };
  return h("div", {},
    h("h1", { class: "page-title" }, "Settings"),
    h("div", { class: "settings" },
      h("div", { class: "panel" },
        h("h2", {}, "History from Wikipedia"),
        h("p", { class: "muted" }, "Wikimedia asks every program that reads its sites to say who runs it, so they can get in touch if something goes wrong. Liner Notes sends only this contact, one request at a time, at most one per the pause below, and reads each article once (later only articles that changed)."),
        h("label", { class: "field" }, "Your contact: an email address, a web page or a User: page (several joined with ;)", contact),
        h("div", { class: "row", style: "margin-top:12px" },
          h("label", { class: "field" }, "Seconds between requests", interval),
          h("span", { class: "spacer" }),
          h("button", { class: "btn", onclick: () => save({ contact: contact.value, interval: +interval.value }) }, "Save")),
        h("div", { class: "row", style: "margin-top:18px" },
          h("button", { class: "btn primary", onclick: async () => {
            await save({ contact: contact.value, interval: +interval.value }, "Saved");
            try { await api("/api/sync", {}); toast("Gathering history"); pollJobs(true); } catch (e) { toast(e.message); }
          } }, svg(ICON.sync), "Gather history now"),
          h("label", { class: "toggle" }, auto, "Also after each library read")),
        h("p", { class: "note", style: "margin-top:14px" }, "Text from Wikipedia is shown with its article, revision and licence (CC BY-SA 4.0). The Cutting Room Floor is only linked, never fetched: it is a small volunteer wiki that asks not to be scraped.")),
      h("div", { class: "panel" },
        h("h2", {}, "Library"),
        h("p", { class: "muted" }, s.requests.on ? "Liner Notes writes here only to file a requested game, always into the first library below, and never replaces a file." : "Read-only. Liner Notes never changes files in the library."),
        s.libraries.map((l) => h("p", {}, h("b", {}, l.name), " ", h("code", {}, l.path))),
        s.dats ? h("p", { class: "note" }, "No-Intro DATs: ", h("code", {}, s.dats)) : null,
        h("div", { class: "row", style: "margin-top:12px" },
          h("label", { class: "field" }, "Read it again every (hours, 0 = never)", hours),
          h("span", { class: "spacer" }),
          h("button", { class: "btn", onclick: () => save({ auto_library_hours: +hours.value }) }, "Save"),
          h("button", { class: "btn primary", onclick: async () => { await api("/api/scan", {}); toast("Reading the library"); pollJobs(true); } }, svg(ICON.scan), "Read now"))),
      h("div", { class: "panel" },
        h("h2", {}, "Requests"),
        s.requests.on ? [
          h("p", { class: "muted" }, "On. Searches go to your Prowlarr, downloads to your SABnzbd; the keys stay on the server."),
          h("p", { class: "note" }, `Prowlarr ${s.requests.prowlarr} · SABnzbd ${s.requests.sabnzbd}, category `, h("code", {}, s.requests.category)),
          h("p", { class: "note" }, "Finished downloads: ", h("code", {}, s.requests.downloads)),
        ] : [
          h("p", { class: "muted" }, "Off. To ask for games you don't have, give Liner Notes your own Prowlarr and SABnzbd (see the README)."),
          s.requests.missing.length < 5 ? h("p", { class: "note" }, "Still missing: ", s.requests.missing.join(", ")) : null,
        ]),
      h("div", { class: "panel" },
        h("h2", {}, "Discord"),
        h("p", { class: "muted" }, "A webhook to tell a channel when a game reaches a device, or a request arrives."),
        h("label", { class: "field" }, "Webhook URL", discord),
        h("div", { class: "row", style: "margin-top:12px" },
          h("span", { class: "spacer" }),
          s.discord ? h("button", { class: "btn ghost", onclick: () => save({ discord: "" }, "Removed") }, "Remove") : null,
          h("button", { class: "btn", onclick: () => save({ discord: discord.value }) }, "Save"))),
      h("div", { class: "panel" },
        h("h2", {}, "Activity"),
        h("div", { class: "log" }, events.length ? events.map((e) => h("div", {}, h("b", {}, new Date(e.at * 1000).toLocaleString()), e.message)) : h("p", { class: "muted" }, "Nothing yet.")),
        h("p", { class: "note", style: "margin-top:10px" }, `Liner Notes ${s.version}`))));
});

// -- jobs ---------------------------------------------------------------------------------------------
let jobsTimer = null;
const jobsSeen = new Map(); // job id -> its state at the last poll
const jobsPace = new Map(); // job id -> where its counted step stood when first seen: { phase, n, t }

// "Reading Wikipedia: 197 of 5272 (Lego Racers)" -> { phase: "Reading Wikipedia", n: 197, of: 5272 }
function counted(progress) {
  const m = /^([^:]+):\s*(\d+) of (\d+)/.exec(progress || "");
  return m ? { phase: m[1], n: +m[2], of: +m[3] } : null;
}

// A rough time left, from how fast the step has moved while this page watched it.
function timeLeft(j, c) {
  const now = Date.now() / 1000;
  const from = jobsPace.get(j.id);
  if (!from || from.phase !== c.phase || c.n < from.n) { jobsPace.set(j.id, { phase: c.phase, n: c.n, t: now }); return ""; }
  const rate = (c.n - from.n) / (now - from.t);
  if (now - from.t < 15 || rate <= 0) return "";
  const s = (c.of - c.n) / rate;
  return s < 90 ? "About a minute left" : s < 5400 ? `About ${Math.round(s / 60)} min left` : `About ${Math.round(s / 3600)} h left`;
}

// What a history sync is doing, since its steps run one after another and articles come last.
function jobNote(progress) {
  const p = progress || "";
  if (p.startsWith("Wikidata catalogue")) return "Matching games first, then credits, then articles.";
  if (p.startsWith("Credits and dates")) return "Articles start after credits.";
  if (p.startsWith("Checking articles")) return "New articles come next.";
  return "";
}

function jobView(j) {
  const c = counted(j.progress);
  const pct = c ? 100 * c.n / Math.max(c.of, 1) : /^\d+%$/.test(j.progress) ? parseInt(j.progress, 10) : null;
  const note = j.name === "history" ? jobNote(j.progress) : "";
  const left = c ? timeLeft(j, c) : "";
  const kids = [h("b", {}, h("span", { class: "dot" }), j.title),
    j.progress ? h("div", {}, j.progress) : null,
    note ? h("div", { class: "why" }, note) : null,
    left ? h("div", { class: "why" }, left) : null,
    h("div", { class: pct === null ? "bar" : "bar known" }, h("i", pct === null ? {} : { style: `width:${Math.max(2, pct).toFixed(1)}%` }))];
  return j.lane === "wiki" ? h("a", { class: "job", href: "#/settings", title: "History settings and the activity log" }, kids)
    : h("div", { class: "job" }, kids);
}

const gameOnScreen = () => {
  if (!location.hash.startsWith("#/game/")) return null;
  try { return decodeURIComponent(location.hash.slice(7)); } catch (e) { return null; }
};

// A quiet re-render that leaves the reader where they were on the page.
async function refreshInPlace() {
  if (editing()) return;
  const y = window.scrollY;
  await render({ quiet: true });
  window.scrollTo(0, y);
}

async function pollJobs(soon) {
  clearTimeout(jobsTimer);
  let next = 15000;
  try {
    const jobs = await api("/api/jobs");
    const live = jobs.filter((j) => j.state === "running" || j.state === "queued");
    const recentFail = jobs.filter((j) => j.state === "failed" && Date.now() / 1000 - j.finished < 120);
    $("#jobs").replaceChildren(...live.slice(0, 3).map(jobView),
      ...recentFail.slice(0, 1).map((j) => h("div", { class: "job" }, h("b", { style: "color:var(--bad)" }, j.title), j.error)));
    // Jobs that finished since the last poll, including ones too quick to be seen running.
    const ended = jobs.filter((j) => !live.includes(j) && (jobsSeen.has(j.id) ? ["running", "queued"].includes(jobsSeen.get(j.id)) : pollJobs.primed));
    jobsSeen.clear();
    for (const j of jobs) jobsSeen.set(j.id, j.state);
    for (const id of [...jobsPace.keys()]) if (!live.some((j) => j.id === id)) jobsPace.delete(id);
    pollJobs.primed = true;
    window.dispatchEvent(new CustomEvent("linernotes:jobs", { detail: jobs }));
    if (live.length) next = 2500;
    const key = gameOnScreen();
    if (key && ended.some((j) => j.key === key && j.state === "done")) refreshInPlace();
    else if (pollJobs.wasLive && !live.length && location.hash.startsWith("#/devices")) refresh();
    pollJobs.wasLive = live.length > 0;
  } catch (e) { /* offline for a moment */ }
  jobsTimer = setTimeout(pollJobs, soon ? 1200 : next);
}

function copyText(text, fallbackEl) {
  // The clipboard API exists only on https and localhost; on a LAN address,
  // select the text so a plain copy works.
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(() => toast("Copied"), () => selectIn(fallbackEl));
  } else selectIn(fallbackEl);
}
function selectIn(el) {
  if (!el) return;
  const r = document.createRange();
  r.selectNodeContents(el);
  const sel = getSelection();
  sel.removeAllRanges();
  sel.addRange(r);
  toast("Selected: press Ctrl+C (or Cmd+C) to copy");
}

// -- start ----------------------------------------------------------------------------------------------
// The long placeholder doesn't fit beside the menu button on a phone.
const narrow = matchMedia("(max-width: 820px)");
const placeholder = () => { $("#q").placeholder = narrow.matches ? "Search" : "Search games, people and companies"; };
narrow.addEventListener("change", placeholder);
placeholder();
$("#search").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("#q").value.trim();
  if (q) location.hash = `#/search?q=${encodeURIComponent(q)}`;
});
$("#menu").addEventListener("click", (e) => {
  e.stopPropagation();
  setRail(!$("#rail").classList.contains("open"));
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("#rail").classList.contains("open")) { setRail(false); $("#menu").focus(); }
});
document.addEventListener("click", (e) => {
  if ($("#rail").classList.contains("open") && !e.target.closest("#rail")) setRail(false);
});
$(".skip").addEventListener("click", (e) => { e.preventDefault(); $("#main").focus(); });
window.addEventListener("hashchange", () => { document.title = "Liner Notes"; render(); });
// Requests show up only when the server has them set up.
api("/api/settings").then((s) => {
  requestsOn = !!(s.requests && s.requests.on);
  $('.rail nav a[data-nav="requests"]').hidden = !requestsOn;
  if (requestsOn && /^#\/(requests|system\/)/.test(location.hash)) render({ quiet: true });
}).catch(() => {});
render();
pollJobs();

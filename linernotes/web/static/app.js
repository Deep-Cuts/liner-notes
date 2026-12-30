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
  alert: '<path d="M12 6v8M12 18h.01"/>',
  down: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5"/><path d="M5 19h14"/>',
  bell: '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15z"/><path d="M10 21h4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  shuffle: '<path d="M4 7h3.5c4 0 5 10 9 10H20M17 14l3 3-3 3M4 17h3.5c1.6 0 2.7-1.6 3.6-3.6M20 7h-3.5c-1.6 0-2.7 1.6-3.6 3.6M17 4l3 3-3 3"/>',
  hide: '<path d="M4 4l16 16"/><path d="M9.5 5.4A9 9 0 0 1 12 5c5 0 8.5 4.5 9.5 7a13 13 0 0 1-3 4.2M6.3 6.8A13 13 0 0 0 2.5 12c1 2.5 4.5 7 9.5 7a9 9 0 0 0 4.1-1"/>',
};

// What the page fetches on its own (a timer, a refresh after a job ends) says so with X-Poll. The
// server counts only the rest as someone using the page, and slows the history sync while they do;
// an open tab polling away must not keep it slow for good.
let polling = null; // the self-started load under way, if any
let asking = 0; // the page's own requests under way, which a restored page waits for (draw)
async function unasked(fn) {
  const me = {};
  polling = me;
  try { return await fn(); } finally { if (polling === me) polling = null; }
}

// -- adult games ----------------------------------------------------------------------------
let ADULT_MODE = "hide";
const adultRevealSet = new Set();
const adultId = (g) => {
  if (!g) return "";
  if (g.key) return `game:${g.key}`;
  if (g.qid) return `item:${g.system || ""}:${g.qid}`;
  if (g.ref) return `dump:${g.system || ""}:${g.ref}`;
  if (g.sha1) return `sha1:${g.system || ""}:${g.sha1}`;
  return "";
};
const isAdultBlurred = (g) => !!(g && g.adult && (g.adult_content || ADULT_MODE) === "blur" && !adultRevealSet.has(adultId(g)));
const isAdultHidden = (g) => !!(g && g.adult && (g.adult_content || ADULT_MODE) === "hide" && !adultRevealSet.has(adultId(g)));
function revealAdult(g) {
  const id = adultId(g);
  if (!id) return;
  adultRevealSet.add(id);
  const esc = window.CSS && typeof CSS.escape === "function" ? CSS.escape(id) : id.replace(/"/g, '\\"');
  document.querySelectorAll(`[data-adult-id="${esc}"]`).forEach((el) => {
    el.classList.remove("adult-blur");
    el.querySelectorAll(".adult-pill").forEach((p) => p.remove());
  });
}
function markAdultMedia(el, g, { pill = true } = {}) {
  if (!el || !isAdultBlurred(g)) return el;
  el.classList.add("adult-wrap", "adult-blur");
  el.dataset.adultId = adultId(g);
  if (pill && !el.querySelector(".adult-pill")) {
    el.append(h("button", {
      type: "button",
      class: "adult-pill",
      onclick: (e) => {
        e.preventDefault();
        e.stopPropagation();
        revealAdult(g);
      },
    }, "Adult · click to reveal"));
  }
  return el;
}
function adultGate(g) {
  return h("div", { class: "panel adult-gate" },
    h("h1", {}, "Adult game"),
    h("p", { class: "muted" }, `${g.name || "This game"} is marked as an adult game and is hidden by your current setting.`),
    h("div", { class: "row", style: "margin-top:16px; gap:10px" },
      h("button", { class: "btn primary", type: "button", onclick: () => { revealAdult(g); render({ quiet: true }); } }, "Show anyway"),
      h("a", { class: "btn ghost", href: "#/settings" }, "Adult games setting")));
}
function adultToggle(g) {
  if (!g.adult_subject) return null;
  const next = g.adult ? "0" : "1";
  return busyButton({ class: "btn ghost", type: "button" }, g.adult ? "Not adult" : "Mark as adult", async () => {
    await api("/api/corrections", {
      system: g.system,
      kind: "adult",
      subject: g.adult_subject,
      value: next,
    });
    if (next === "1") adultRevealSet.delete(adultId(g));
    toast(next === "1" ? `${g.name} marked as adult.` : `${g.name} marked as not adult.`);
    render({ quiet: true });
  });
}

async function api(path, body, { poll = false } = {}) {
  const headers = { "X-Poll": poll || polling ? "1" : "0" };  // on every call: the server knows the page by it
  const opts = body === undefined ? { headers } : {
    method: "POST", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const counts = poll ? 0 : 1;
  asking += counts;
  try {
    const res = await fetch(path, opts);
    let data = null;
    try { data = await res.json(); } catch (e) { /* not JSON */ }
    if (!res.ok) throw new Error((data && data.error) || `${res.status} ${res.statusText}`);
    return data;
  } finally { asking -= counts; }
}

// The art tag changes when the scraper changes a game's pictures, or a fetched one arrives, so cached
// images never go stale. i is "cover", a screenshot's number, or a fetched "box", "title" or "snap".
const media = (g, i = "cover") => `/media?key=${encodeURIComponent(g.key)}&i=${i}${g.art ? `&v=${g.art}` : ""}`;

const gameHref = (key) => `#/game/${encodeURIComponent(key)}`;
// A collection of numbered disks (C64CD'96), which a shelf shows as one card.
const collectionHref = (system, name) => `#/collection/${encodeURIComponent(system)}/${encodeURIComponent(name)}`;
// The page for a game you don't have, from a system's Wikidata catalogue.
const itemHref = (system, qid) => `#/item/${encodeURIComponent(system)}/${encodeURIComponent(qid)}`;
// The cover libretro-thumbnails has for a game you don't have, through the server's cache.
const boxSrc = (g) => `/media/box?system=${encodeURIComponent(g.system)}&qid=${encodeURIComponent(g.qid)}&v=${g.box}`;
// A title screen or snap for a game you don't have; its tag changes when one arrives or pictures are forgotten.
const itemSrc = (g, i) => `/media/item?system=${encodeURIComponent(g.system)}&qid=${encodeURIComponent(g.qid)}&i=${i}&v=${g.art}`;
// One of Picture Disc's takes for a game you don't have: a Wikidata game's by its item, a dump-only one's by
// its page key. A take's id names its picture, so it is the tag.
const takeSrc = (g, take) => `/media/item?system=${encodeURIComponent(g.system)}&${g.qid ? `qid=${encodeURIComponent(g.qid)}` : `ref=${encodeURIComponent(g.ref)}`}&i=pd-${take}&v=${take}`;
// A card's picture for a game you don't have: its box, else Picture Disc's title screen (g.frame).
const wantSrc = (g) => (g.box ? boxSrc(g) : g.frame ? takeSrc(g, g.frame) : "");
const fmtBytes = (n) => {
  if (!n && n !== 0) return "";
  const u = ["bytes", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n < 10 && i ? n.toFixed(1) : Math.round(n)} ${u[i]}`;
};
// An epoch time as the reader's own clock shows it: "14:20", or "2:20 PM".
const fmtClock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const fmtDate = (s) => {
  if (!s) return "";
  const [y, m, d] = s.replace(/^-/, "").split("-");
  if (!m) return y;
  const dt = new Date(Date.UTC(+y, +m - 1, +(d || 1)));
  const opts = d ? { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" }
                 : { year: "numeric", month: "long", timeZone: "UTC" };
  return dt.toLocaleDateString(undefined, opts);
};
// An epoch time as a day: "12 December 2026".
const fmtDay = (t) => new Date(t * 1000).toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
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

// The devices a card's hover can send to; read once at start and again on the Devices page.
// How the page presents itself (Service.mode, in /api/badges): whether the server has a library, so the
// page says "your shelf" and offers Send; whether Request is offered (a library, or a plugin that acts on
// requests); whether the setup chose to explore; and the systems followed. Kept current by pollBadges.
const MODE = { library: true, send: true, request: true, exploring: false, followed: [], picked: [] };
function applyMode(b) {
  if (b.adult_content) ADULT_MODE = b.adult_content;
  for (const k of Object.keys(MODE)) if (k in b) MODE[k] = b[k];
  for (const a of $$(".rail nav a")) {
    const nav = a.dataset.nav;
    a.hidden = (nav === "requests" && !MODE.request) || ((nav === "devices" || nav === "storage") && !MODE.send);
  }
}
const modeReady = api("/api/badges", undefined, { poll: true }).then(applyMode, () => {});
const DEV = { list: [] };
const loadDevices = () => api("/api/devices").then((l) => { DEV.list = l.map((d) => ({ id: d.id, name: d.name })); }, () => {});
const devicesReady = loadDevices();

// A game's rank crest (I to V, bottom right) and wax stamp (bottom left), set over its cover's corners.
// A game with no Wikidata match has neither; most games have no stamp.
function cornerBadges(g) {
  return [
    g.stamp ? h("img", { class: "corner-badge stamp", src: `/static/badges/stamp-${g.stamp}.png`, alt: `Stamped ${g.stamp_label}`, decoding: "async", loading: "lazy" }) : null,
    g.rank ? h("img", { class: "corner-badge rank", src: `/static/badges/rank-${g.rank}.png`, alt: `Ranked ${g.rank_label}`, decoding: "async", loading: "lazy" }) : null,
  ];
}

// The hover's line naming the crest and stamp.
const rankLine = (g) => (g.rank ? h("span", { class: "hrank" }, [g.rank_label, g.stamp_label].filter(Boolean).join(" · ")) : null);

// A system's name under a cover: in full when the line has room for it, else its short name, which every
// cover's corner uses too.
const sysWord = (g) => ((g.system_name || "").length <= 11 ? g.system_name : g.short || g.system_name);

// A cover with its system in the top left corner and where the game is in the top right, as Seerr's
// cards carry MOVIE and a status. Hovering shows the year, the maker, the first lines of the notes and
// what can be done with it here.
function card(g) {
  const el = h("div", { class: "card" });
  const art = cover(el, cardCover(g), g);
  const also = g.also && g.also.length ? g.also : null; // a shelf shows a game on several systems once
  const of = g.collection;
  el.append(h("a", { href: of ? collectionHref(g.system, of.name) : gameHref(g.key) }, art,
    h("div", { class: "t" }, g.name),
    h("div", { class: "s", title: also ? `${g.system_name}, also on ${also.join(", ")}` : g.system_name },
      [g.year, sysWord(g)].filter(Boolean).join(" · ") + (also ? ` +${also.length}` : ""),
      g.copies > 1 ? h("span", { class: "copies", title: `${g.copies} copies of it in your library, listed on its page` }, ` ×${g.copies}`) : null,
      of ? h("span", { class: "copies" }, ` · ${plural(of.disks, "disk")}`) : null)),
    h("div", { class: "over" }, h("div", { class: "box" },
      h("span", { class: "pill" }, g.short || g.system_name),
      g.on ? h("span", { class: "st dev", role: "img", title: `On ${g.on_names}`, "aria-label": `On ${g.on_names}` }, svg(ICON.handheld))
        : h("span", { class: "st have", role: "img", title: "On your server", "aria-label": "On your server" }, svg(ICON.check)),
      ...cornerBadges(g),
      h("div", { class: "hov" },
        h("span", { class: "hy" }, [g.year, g.developer].filter(Boolean).join(" · ")),
        h("span", { class: "ht" }, g.name),
        rankLine(g),
        g.blurb ? h("p", {}, g.blurb) : null,
        of ? null : cardAction(g)))));
  return el;
}

// A game without a picture is a plain record sleeve: its system's colour, the title in the serif, the
// year and system at the foot. Never a hole or a broken-image icon, and no spinners.
function sleeve(g) {
  return h("div", { class: "sleeve", style: `--h:${hueOf(g.system || "")}`, "aria-hidden": "true" },
    h("b", {}, g.name), h("small", {}, [g.year, g.short || g.system_name].filter(Boolean).join(" · ")));
}

// A picture laid over its sleeve: it fades in once it loads and the sleeve fades out; if it never
// comes, it is removed and the sleeve is what stays.
function overSleeve(src, sl, { lazy = true, onload = null, onerror = null } = {}) {
  const img = h("img", { src, alt: "", class: "fade", loading: lazy ? "lazy" : null, decoding: "async" });
  img.addEventListener("load", () => { img.classList.add("in"); sl.classList.add("gone"); if (onload) onload(img); });
  img.addEventListener("error", () => { img.remove(); sl.classList.remove("gone"); if (onerror) onerror(); });
  return img;
}

const WIDE = 1.12; // a picture this much wider than tall is a screen, not a cover; a CD's case is about square

// The picture on a card, which tells the card its shape once it loads so the badges sit on its corners.
function cover(el, src, g) {
  const sl = sleeve(g);
  const art = h("div", { class: "art" }, sl);
  // A picture that doesn't come (a box that may still be fetched often isn't there) gives way to the next.
  const all = g.key ? cardPictures(g) : [];
  const spare = all[all.indexOf(src) + 1];
  if (src) art.append(overSleeve(src, sl, {
    onerror: () => { if (spare) art.replaceWith(cover(el, spare, g)); else el.style.removeProperty("--r"); },
    // A landscape picture (a title screen, a loading screen) is set at the top of its game's sleeve with
    // the title under it, so it stands as tall as the covers beside it rather than under an empty band.
    onload: (img) => {
      if (!img.naturalHeight) return;
      const r = img.naturalWidth / img.naturalHeight;
      el.style.setProperty(r > WIDE ? "--screen" : "--r", r.toFixed(4));
      art.classList.toggle("wide", r > WIDE);
      if (r > WIDE) sl.classList.remove("gone");
    },
  }));
  if (src) markAdultMedia(art, g);
  return art;
}

// How the last request for a game you don't have is going: wanted (a bell), filed, or in a state a plugin
// is moving it through, in the plugin's words (its requestState hook, else the label the server gives).
// `where.card` asks for Discover's card, which may show a bar. Null when there is none, or it failed.
function requestState(r, where = {}) {
  if (!r || r.state === "failed") return null;
  if (r.state === "done") return { cls: "have", icon: ICON.check, label: "Requested and filed", pct: 0 };
  if (r.state === "wanted") return { cls: "req", icon: ICON.bell, label: "Requested", pct: 0 };
  const own = pluginOne("requestState", r, where);
  if (own) return own;
  const pct = Math.round(r.progress || 0);
  return { cls: "dl", icon: null, label: r.label ? r.label[0].toUpperCase() + r.label.slice(1) : "Being worked on", pct };
}

// Whether a plugin is working on a request: the page keeps watching it until it is wanted or done again.
const requestBusy = (r) => !!r && !["wanted", "done", "failed", "cancelled"].includes(r.state);

// Put a game you don't have on the list of games you want. The request waits until the game turns up in
// the library, however it gets there.
async function wantGame(g) {
  const r = await api("/api/requests", { system: g.system, title: g.name, qid: g.qid || null, ref: g.qid ? null : g.ref || null });
  toast(r.already ? `${g.name} is already requested` : `Requested ${g.name}`);
  return { id: r.id, state: r.state, progress: 0, ext: {} };
}

// A game you don't have: its box from libretro-thumbnails, no badge until it is asked for, then how the
// request is going (requestState). It opens the game's page; hover offers Request and Not interested,
// as Seerr offers Request and its blocklist.
function wantCard(g) {
  const el = h("div", { class: "card want" });
  const art = cover(el, wantSrc(g), g);
  const rs = requestState(g.request);
  let st = null;
  if (rs) {
    st = h("span", { class: `st ${rs.cls}`, role: "img", title: rs.label, "aria-label": rs.label }, rs.icon ? svg(rs.icon) : null);
    if (rs.cls === "dl") st.style.setProperty("--p", `${rs.pct}%`);
  }
  const asked = !!rs;
  el.append(h("a", { href: itemHref(g.system, g.qid) }, art,
    h("div", { class: "t" }, g.name),
    h("div", { class: "s", title: g.system_name }, [g.year, sysWord(g)].filter(Boolean).join(" · ")),
    g.language ? h("div", { class: "s lang", title: "Going by the names of its known dumps" }, g.language) : null),
    h("div", { class: "over" }, h("div", { class: "box" },
      h("span", { class: "pill" }, g.short || g.system_name),
      st,
      ...cornerBadges(g),
      h("div", { class: "hov" },
        h("span", { class: "hy" }, [g.year, g.system_name].filter(Boolean).join(" · ")),
        h("span", { class: "ht" }, g.name),
        rankLine(g),
        g.links > 1 ? h("p", {}, `Written about in ${g.links} Wikipedias.`) : null,
        h("div", { class: "acts" },
          !asked && MODE.request && g.dumped !== 0 ? h("button", { class: "btn primary", type: "button", "aria-label": `Request ${g.name}`,
            onclick: async () => {
              try { g.request = await wantGame(g); el.replaceWith(wantCard(g)); } catch (e) { toast(e.message); }
            } }, svg(ICON.bell), h("span", {}, "Request")) : null,
          !asked ? h("button", { class: "btn ghost icon", type: "button", title: "Not interested", "aria-label": `Not interested in ${g.name}`, onclick: async () => {
            try {
              await api("/api/not-interested", { qid: g.qid, on: true });
              el.remove();
              toast(`${g.name} won't be suggested again. Settings can bring it back.`);
            } catch (e) { toast(e.message); }
          } }, svg(ICON.hide)) : null)))));
  return el;
}

// A game you don't have that only a name list knows (libretro-database), or only the dump lists (with
// `ref`, it opens its page: #/item/<system>/d-...): the card shows what is known (year, maker, genre) and
// offers a request and a look on Wikidata.
function nameCard(g) {
  const el = h("div", { class: "card want" });
  const art = cover(el, g.ref ? wantSrc(g) : "", g);
  const rs = requestState(g.request);
  const st = rs ? h("span", { class: `st ${rs.cls}`, role: "img", title: rs.label, "aria-label": rs.label }, rs.icon ? svg(rs.icon) : null) : null;
  if (rs && rs.cls === "dl") st.style.setProperty("--p", `${rs.pct}%`);
  const maker = g.developer && g.publisher && g.developer !== g.publisher ? `${g.developer} for ${g.publisher}` : g.developer || g.publisher;
  el.append(h(g.ref ? "a" : "div", g.ref ? { href: itemHref(g.system, g.ref) }
    : { class: "plain", tabindex: "0", "aria-label": [g.name, g.year, g.system_name, maker].filter(Boolean).join(", ") }, art,
    h("div", { class: "t" }, g.name),
    h("div", { class: "s", title: g.system_name }, [g.year, sysWord(g)].filter(Boolean).join(" · ")),
    g.language ? h("div", { class: "s lang", title: "Going by the names of its known dumps" }, g.language) : null),
    h("div", { class: "over" }, h("div", { class: "box" },
      h("span", { class: "pill" }, g.short || g.system_name),
      st,
      h("div", { class: "hov" },
        h("span", { class: "hy" }, [g.year, g.genre].filter(Boolean).join(" · ")),
        h("span", { class: "ht" }, g.name),
        maker ? h("p", {}, maker) : null,
        h("div", { class: "acts" },
          !rs && MODE.request ? h("button", { class: "btn primary", type: "button", "aria-label": `Request ${g.name}`,
            onclick: async () => {
              try { g.request = await wantGame(g); el.replaceWith(nameCard(g)); } catch (e) { toast(e.message); }
            } }, svg(ICON.bell), h("span", {}, "Request")) : null,
          h("a", { class: "btn ghost icon", href: `https://www.wikidata.org/w/index.php?search=${encodeURIComponent(g.name)}`, target: "_blank", rel: "noopener noreferrer",
            title: "Find it on Wikidata", "aria-label": `Find ${g.name} on Wikidata` }, svg(ICON.ext)),
          h("button", { class: "btn ghost icon", type: "button", title: "Add it to Wikidata", "aria-label": `Add ${g.name} to Wikidata`,
            onclick: () => newItem(`system=${encodeURIComponent(g.system)}&title=${encodeURIComponent(g.name)}`, g.name) }, svg(ICON.plus)),
          g.ref && !rs ? h("button", { class: "btn ghost icon", type: "button", title: "Not interested", "aria-label": `Not interested in ${g.name}`, onclick: async () => {
            try {
              await api("/api/not-interested", { system: g.system, ref: g.ref, on: true });
              el.remove();
              toast(`${g.name} won't be shown again. Its page can bring it back.`);
            } catch (e) { toast(e.message); }
          } }, svg(ICON.hide)) : null)))));
  return el;
}

// Below a search's library results: the games you don't have whose names match, from every name
// the dump lists, libretro-database and Wikidata know for your systems. Hidden while nothing matches.
function knownSection(q) {
  const grid = h("div", { class: "grid" });
  const more = h("button", { class: "btn", style: "margin:26px auto 0;display:none" }, "Show more");
  const count = h("span", { class: "sub" });
  const credit = h("p", { class: "muted credit" });
  const sec = h("section", { class: "shelf known", style: "display:none" },
    h("div", { class: "shelf-head" }, h("h2", {}, "Not on your shelf"), count), grid, more, credit);
  let offset = 0;
  const before = drawnBefore("known");
  async function load(reset) {
    more.disabled = true;
    let d;
    try { d = await api(`/api/known?q=${encodeURIComponent(q)}&offset=${reset ? 0 : offset}`); }
    finally { more.disabled = false; }
    if (reset) { grid.replaceChildren(); offset = 0; }
    grid.append(...d.games.map((g) => (g.qid ? wantCard(g) : nameCard(g))));
    offset += d.games.length;
    keepDrawn("known", offset, grid);
    count.textContent = plural(d.total, "game");
    more.style.display = offset < d.total ? "flex" : "none";
    sec.style.display = d.total ? "" : "none";
    const src = d.source;
    const out = (href, text) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);
    credit.replaceChildren("Names from the ", out("https://no-intro.org", "No-Intro"), ", ",
      out("http://redump.org", "Redump"), " and ", out("https://www.mamedev.org", "MAME"),
      " dump lists; names, years and makers from ", out(src.url, src.name), " (",
      out(src.license_url, src.license), ") and Wikidata.");
  }
  more.addEventListener("click", () => { if (!more.disabled) load(false).catch((e) => toast(e.message)); });
  (async () => { await load(true); while (offset < before && more.style.display !== "none") await load(false); })()
    .catch((e) => toast(e.message));
  return sec;
}

// Send from the cover: straight to the one device, or to the game's page to pick one of several.
function cardAction(g) {
  const devs = DEV.list;
  if (!devs.length) return null;
  if (devs.length > 1) return h("a", { class: "btn primary", href: gameHref(g.key) }, svg(ICON.send), h("span", {}, "Send to…"));
  const d = devs[0];
  if ((g.on_names || "").split(", ").includes(d.name)) return h("span", { class: "on-it" }, `On ${d.name}`);
  return h("button", { class: "btn primary", type: "button", title: `Send to ${d.name}`, "aria-label": `Send ${g.name} to ${d.name}`, onclick: async (e) => {
    const b = e.currentTarget;
    b.disabled = true;
    try { await api("/api/send", { key: g.key, device: d.id }); toast(`Sending ${g.name} to ${d.name}`); pollJobs(true); }
    catch (err) { toast(err.message); }
    finally { b.disabled = false; }
  } }, svg(ICON.send), h("span", {}, "Send"));
}

const plural = (n, word) => `${Number(n).toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

// A titled row that scrolls sideways, with "See all" when it has a page of its own.
function shelf(title, items, { link = "", all = "See all", sub = "", make = card, row = "shelf-row" } = {}) {
  return h("section", { class: "shelf" },
    h("div", { class: "shelf-head" }, h("h2", {}, link ? h("a", { href: link }, title) : title),
      sub ? h("span", { class: "sub" }, sub) : null,
      link ? h("a", { class: "all", href: link }, all, svg(ICON.next)) : null),
    h("div", { class: row }, items.map((x) => make(x))));
}

function loading() {
  return h("div", { class: "grid" }, Array.from({ length: 12 }, () =>
    h("div", { class: "skeleton", style: "aspect-ratio:3/4" })));
}

function failed(err) {
  return h("div", { class: "empty" }, h("h2", {}, "That did not load"), h("p", {}, String(err.message || err)));
}

// A page that isn't there, or didn't load, with the ways on from it.
function lost(title, text) {
  return h("div", { class: "empty" }, h("h1", {}, title), text ? h("p", {}, text) : null,
    h("div", { class: "row next" }, h("a", { class: "btn primary", href: "#/" }, "Go to Discover"),
      h("button", { class: "btn", type: "button", onclick: () => $("#q").focus() }, "Search the library")));
}

// Overlays (lightbox, modal, menus) close when the page changes.
const overlays = new Set();
function closeOverlays() { for (const close of [...overlays]) close(); }

const smooth = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

function setRail(open) {
  $("#rail").classList.toggle("open", open);
  $("#menu").setAttribute("aria-expanded", String(open));
  if (open) ($(".rail nav a.on") || $(".rail nav a")).focus();
}

// Where the reader was on a page, kept in its history entry: how far down, and how many cards each of its
// lists had drawn. Going back finds both again; a page opened by a link starts at the top.
history.scrollRestoration = "manual";
let drawing = false;
let placeTimer = 0;
const place = () => (history.state && history.state.place) || {};
const keepPlace = (now) => history.replaceState({ ...history.state, place: { ...place(), ...now } }, "");
const keepScroll = () => { clearTimeout(placeTimer); placeTimer = 0; if (!drawing) keepPlace({ y: Math.round(window.scrollY) }); };
window.addEventListener("scroll", () => { if (!placeTimer) placeTimer = setTimeout(keepScroll, 400); }, { passive: true });
document.addEventListener("click", keepScroll, true); // before a link is followed
window.addEventListener("pagehide", keepScroll);
window.addEventListener("popstate", () => { clearTimeout(placeTimer); placeTimer = 0; });

// How many cards a list had when the reader left it, and a note of how many it has now. `list` tells
// apart the lists of one page.
const drawnBefore = (list) => (drawing && (place().drawn || {})[list]) || 0;
const keepDrawn = (list, n, grid) => { if (grid.isConnected) keepPlace({ drawn: { ...place().drawn, [list]: n } }); };

// Scrolls to where the reader was, and again as the page grows to that height, until they scroll themselves.
const ENDS = ["wheel", "touchstart", "keydown", "pointerdown", "hashchange"];
function goBackTo(y) {
  window.scrollTo(0, y);
  if (Math.abs(window.scrollY - y) < 2) return;
  const stop = () => { grows.disconnect(); clearTimeout(limit); for (const e of ENDS) window.removeEventListener(e, stop); };
  const grows = new ResizeObserver(() => { window.scrollTo(0, y); if (Math.abs(window.scrollY - y) < 2) stop(); });
  const limit = setTimeout(stop, 4000);
  for (const e of ENDS) window.addEventListener(e, stop, { passive: true });
  grows.observe($("#main"));
}

// Until the page has asked for nothing for a moment, or `ms` have passed.
async function settled(ms) {
  for (let quiet = 0, t = performance.now(); quiet < 2 && performance.now() - t < ms;) {
    await new Promise((ok) => setTimeout(ok, 30));
    quiet = asking ? 0 : quiet + 1;
  }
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
// The same, when nobody asked for it just now.
const refreshUnasked = (at = "") => { if (!editing() && location.hash.startsWith(at)) render({ quiet: true, poll: true }); };

// -- router -----------------------------------------------------------------------------------
const routes = [];
const route = (re, fn) => routes.push([re, fn]);

// A render someone asked for (a click, a link) ends the tagging of a self-started one under way.
async function render({ quiet = false, poll = false } = {}) {
  if (poll) return unasked(() => draw(quiet));
  polling = null;
  return draw(quiet);
}

let tab = "Liner Notes"; // the title of the page on screen
async function draw(quiet) {
  if (location.hash && !location.hash.startsWith("#/")) return; // an in-page anchor, not a route
  closeOverlays();
  await devicesReady;
  await modeReady;
  const asked = location.hash;
  const back = quiet ? 0 : place().y || 0; // read before anything here can move the page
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
  // Setup takes the whole window: the rail and the search bar wait until it is done or left.
  document.body.classList.toggle("setup", path.startsWith("/welcome"));
  for (const [re, fn] of routes) {
    const m = path.match(re);
    if (m) {
      // The welcome's column stays empty while its next screen loads: no shelf of skeletons there.
      const mine = drawing = {};
      if (!quiet) main.replaceChildren(path.startsWith("/game/") || path.startsWith("/item/") ? gameSkeleton() : path.startsWith("/welcome") ? h("div", { class: "welcome-flow" }) : loading());
      try {
        const view = await fn(m.slice(1).map((x) => x && decodeURIComponent(x)), params);
        if (back) await settled(3000); // its lists and late parts are in before the page shows, so nothing moves under the reader
        if (location.hash !== asked) { document.title = tab; return; } // the reader moved on while this loaded
        const y = window.scrollY;
        main.replaceChildren(view);
        if (quiet) window.scrollTo(0, y);
      } catch (e) {
        if (location.hash !== asked || quiet) return; // a redraw nobody waits on leaves the page as it was
        main.replaceChildren(lost("That did not load", String(e.message || e)));
      } finally {
        if (drawing === mine) drawing = false;
      }
      nameTab(path);
      tab = document.title;
      if (!quiet) {
        goBackTo(back);
        if (document.activeElement !== $("#q")) main.focus({ preventScroll: true }); // tells a screen reader the page changed
      }
      return;
    }
  }
  main.replaceChildren(lost("Nothing here", "No page has this address."));
  nameTab(path);
  if (!quiet) window.scrollTo(0, 0);
}

// The tab takes the page's heading, unless the page has named it already.
function nameTab(path) {
  const title = path !== "/" && document.title === "Liner Notes" && $("#main h1");
  if (title) document.title = `${title.textContent} · Liner Notes`;
}

// -- home ---------------------------------------------------------------------------------------
// Discover, laid out like Seerr's: shelves under the search bar, newest first, then what is on its
// way, what is on a device, what you don't have, today in history, a tile per system, and the long reads.
route(/^\/$/, async () => {
  const d = await api("/api/home");
  if (d.mode) applyMode(d.mode);
  const wrap = h("div", { class: "discover" });
  const followed = (d.mode && d.mode.followed) || [];
  const library = !!(d.counts && d.counts.games);
  if (d.counts) $("#counts").textContent = library || !followed.length
    ? `${plural(d.counts.games || 0, "game")} · ${plural(d.counts.systems || 0, "system")}` : `Exploring ${plural(followed.length, "system")}`;
  // A new install has one line here until its owner has been through the welcome (#/welcome), in place of
  // the empty-library panel and the contact banner.
  if (!d.setup_done) {
    wrap.append(h("div", { class: "panel row finish-setup" },
      h("div", { class: "spacer" },
        h("b", {}, "A few questions before Liner Notes reads from the web. "),
        h("span", { class: "muted" }, library ? "Who to name as the contact, where to start, and which pictures to fetch."
          : "Which systems to explore, and who to name as the contact.")),
      h("a", { class: "btn primary", href: "#/welcome" }, "Finish setting up")));
    if (!library) return wrap;
  } else if (!library && followed.length) {
    // Exploring: no shelf of your own, so Discover starts from the systems you follow.
    wrap.append(exploreHead(followed));
  } else if (!library) {
    wrap.append(h("div", { class: "panel welcome" },
      h("div", {},
        h("h1", { class: "page-title" }, "Welcome to Liner Notes"),
        h("p", { class: "lede" }, "Nothing is in the library yet, and no systems are followed. Follow the systems you'd like to read about, or point Liner Notes at a folder laid out the way EmulationStation front ends expect (one folder per system, with optional gamelist.xml and images), then read it."),
        h("div", { class: "row" }, h("a", { class: "btn primary", href: "#/settings/follow" }, "Pick systems to explore"),
          h("button", { class: "btn", onclick: async () => { await api("/api/scan", {}); pollJobs(true); toast("Reading the library"); } }, svg(ICON.scan), "Read the library"))),
      h("div", { class: "muted" }, h("p", {}, "Library folders are set with LINER_NOTES_LIBRARY. See the README."))));
    return wrap;
  }
  if (d.setup_done && d.needs_contact) {
    wrap.append(h("div", { class: "panel row", style: "margin:10px 0 28px" },
      h("div", { class: "spacer" },
        h("b", {}, "History is one step away. "),
        h("span", { class: "muted" }, "Add a contact on the Settings page and Liner Notes will gather each game's Wikipedia history and Wikidata credits, politely and once.")),
      h("a", { class: "btn primary", href: "#/settings" }, "Open Settings")));
  }
  const by = Object.fromEntries(d.shelves.map((x) => [x.id, x]));
  const put = (x) => { if (x) wrap.append(shelf(x.title, x.games, { link: x.link })); };
  const requested = h("div", {});
  // One game's story, then the rest of the games first released on this day, yours and not. The shelf
  // leaves out the game the spotlight shows.
  const day = by.today ? shelf(by.today.title, by.today.games, { sub: by.today.sub, make: dayCard }) : null;
  if (d.spotlight) wrap.append(spotlight(d.spotlight, (g) => {
    if (!day) return;
    const cards = $$(".card", day);
    for (const c of cards) c.hidden = c.dataset.qid === g.qid;
    day.hidden = cards.every((c) => c.hidden);
  }));
  if (day) wrap.append(day);
  put(by.recent);
  wrap.append(requested);
  put(by.devices);
  // The story bands, each in its place between the shelves once /api/bands answers.
  const slot = (id) => { const box = h("div", { "data-band": id }); wrap.append(box); return box; };
  slot("lineage");
  // What you don't have: one system's canon at a time (the canon band), or where there is none to tell, a
  // shelf of every system's best-known games. With no library there is nothing to miss: both, as two things.
  const all = d.missing && d.missing.games.length ? { link: "#/missing", all: `All ${d.missing.total.toLocaleString()}` } : {};
  const missing = !all.link ? null : shelf(library ? "Missing from your shelf" : "The best-known games", d.missing.games,
    { ...all, sub: library ? "Each system's best-known games that you don't have yet, in turn"
      : "Each system you follow, by how many Wikipedias write about each game, in turn", make: wantCard });
  if (missing && !library) wrap.append(missing);
  const canon = slot("canon");
  const noCanon = () => { if (missing && library) canon.replaceChildren(missing); };
  if (d.systems.length) wrap.append(shelf("Systems", d.systems, { link: "#/systems", all: `All ${d.systems.length}`, make: tile, row: "tiles" }));
  slot("launch");
  // Hidden gems come after the systems once some are ready; until then there is nothing here at all.
  const gemsBox = h("div", {});
  wrap.append(gemsBox);
  api("/api/gems").then((g) => gemsBox.replaceChildren(...hiddenGems(g.gems))).catch(() => {});
  slot("people");
  put(by.rich);
  slot("world");
  put(by.random);
  slot("cartridge");
  slot("techniques");
  slot("engines");
  slot("studios");
  slot("flops");
  api("/api/bands").then((r) => {
    for (const b of r.bands) {
      const box = $(`[data-band="${b.id}"]`, wrap);
      if (box && STORY[b.id]) box.replaceChildren(storyBand(b, STORY, b.id === "canon" && library ? all : {}));
    }
    if (!canon.children.length) noCanon();
  }).catch(noCanon);
  const show = async () => {
    const rows = (await api("/api/requests")).filter((r) => r.state !== "cancelled").slice(0, 12);
    requested.replaceChildren(...(rows.length ? [shelf("Recent requests", rows, { link: "#/requests", all: "All requests", make: reqCard, row: "reqs" })] : []));
    clearTimeout(requestsTimer);
    if (rows.some(requestBusy)) watchRequests(show, () => ["", "#", "#/"].includes(location.hash));
  };
  show().catch(() => {});
  return wrap;
});

// Discover's head while exploring: the systems you follow, a way to follow more, and how to add a library.
function exploreHead(followed) {
  const names = followed.map((f) => f.short || f.name);
  const shown = names.length > 6 ? [...names.slice(0, 5), `${names.length - 5} more`] : names;
  return h("div", { class: "explore-head" },
    h("h1", { class: "page-title" }, "Discover"),
    h("a", { class: "explore-pill", href: "#/systems", title: followed.map((f) => f.name).join(", ") }, `Exploring ${andList(shown)}`),
    h("a", { class: "explore-more", href: "#/settings/follow" }, "Follow more"),
    h("span", { class: "spacer" }),
    h("button", { class: "btn", type: "button", onclick: () => addLibrary() }, "Add a library"));
}

// How a library is added: it is set on the server, not from the page.
function addLibrary() {
  const ok = h("button", { class: "btn primary", type: "button" }, "Close");
  const close = modal(h("h2", {}, "Add a library"),
    h("p", {}, "Liner Notes reads games from a folder on the server, laid out the way EmulationStation front ends expect: one folder per system, with optional gamelist.xml and images."),
    h("p", {}, "Point LINER_NOTES_LIBRARY at it (in Docker, mount the folder at ", h("code", {}, "/library"), "), restart, and read it from Settings. What has been read so far stays, and your games join the systems you follow; Request and Send appear once there is a library."),
    h("p", { class: "muted" }, "The README has the details."),
    h("div", { class: "row" }, h("span", { class: "spacer" }), ok));
  ok.addEventListener("click", () => close());
}

// Hidden gems: one cult classic the canon passed over, from the games you have and those you don't. The
// server hands over a few ready ones (article and pictures already stored), drawn a system first;
// "Another" goes to the next without asking the network, and tells the server it was shown, so one
// more is readied in the background. Nothing at all while none are ready: no frame, no spinner.
function hiddenGems(gems) {
  if (!gems || !gems.length) return [];
  let at = 0;
  const band = h("div", { class: "feature-band feature-band--gem" });
  const show = (again) => {
    const g = gems[at];
    const href = g.key ? gameHref(g.key) : itemHref(g.system, g.qid);
    const glow = g.shot || g.cover;
    if (glow) band.style.setProperty("--glow", `url("${glow}")`);
    else band.style.removeProperty("--glow");
    band.classList.toggle("no-cover", !g.cover);
    const [wall, side] = wideParts(band, g, g.cover, g.shots && g.shots.length ? g.shots : g.shot ? [g.shot] : []);
    band.replaceChildren(
      h("div", { class: "feature-glow", "aria-hidden": "true" }),
      h("div", { class: "feature-text" },
        h("div", { class: "feature-kicker" }, h("span", {}, g.key ? "On your shelf" : "Cult classic"), " ",
          [g.year, g.system_name].filter(Boolean).join(" · ")),
        h("h3", { class: "feature-title" }, h("a", { href }, g.name)),
        g.lead ? h("p", { class: "feature-story" }, g.lead) : null,
        wideColumns(g),
        g.why ? h("blockquote", { class: "feature-quote" }, h("p", {}, g.why)) : null,
        wideAlbum(g),
        h("div", { class: "feature-actions" },
          h("a", { class: "btn primary", href }, svg(ICON.disc), h("span", {}, "Read the liner notes")),
          gems.length > 1 ? h("button", { class: "btn ghost feature-again", type: "button", title: "Another hidden gem", "aria-label": "Another hidden gem", onclick: () => {
            at = (at + 1) % gems.length;
            show(true);
            api("/api/gems/seen", { title: gems[at].title }).catch(() => {});
          } }, svg(ICON.shuffle), h("span", {}, "Another")) : null),
        h("div", { class: "feature-attrib" }, "From Wikipedia's ", h("a", { href: g.wiki_url, target: "_blank", rel: "noopener" }, g.wiki), " · CC BY-SA 4.0")),
      wall,
      h("div", { class: "feature-media" },
        g.cover ? markAdultMedia(h("div", { class: "adult-slot" }, zoomable(h("img", { class: "feature-sleeve", src: g.cover, alt: `${g.name} box art`, decoding: "async" }))), g) : null,
        g.shot ? markAdultMedia(h("div", { class: "feature-tv" }, featureShot(g.shot)), g) : null),
      side);
    if (again) { const b = $(".feature-again", band); if (b) b.focus(); }
    // The next one's pictures load now, so "Another" shows it whole at once.
    const next = gems[(at + 1) % gems.length];
    for (const src of [next.cover, next.shot]) if (src) new Image().src = src;
  };
  show(false);
  return [h("section", { class: "shelf gems", "aria-label": "Hidden gems" },
    h("div", { class: "shelf-head" }, h("h2", {}, "Hidden gems"), h("span", { class: "sub" }, "Cult classics that never made the canon")),
    featureRoom(band))];
}

// A screen shown whole, never cropped: its own size or a whole-number enlargement (the CSS works it out
// from --w and --h, its size in pixels), sharp-edged when it is a low-resolution one. One that won't load
// takes its frame with it, unless `onError` says otherwise.
function featureShot(src, onError) {
  const img = zoomable(h("img", { class: "feature-shot", src, alt: "", decoding: "async" }));
  img.addEventListener("load", () => {
    img.style.setProperty("--w", img.naturalWidth);
    img.style.setProperty("--h", img.naturalHeight);
    img.classList.toggle("lowres", img.naturalWidth <= 512);
    img.classList.add("in");
  });
  img.addEventListener("error", onError || (() => { if (img.parentNode) img.parentNode.remove(); }));
  return img;
}

// A system's tile: its name, and how much of what Wikidata lists for it is on the server.
const HUE = { nes: 0, fds: 10, snes: 262, n64: 140, gb: 95, gbc: 300, gba: 245, virtualboy: 352, gamecube: 270,
  megadrive: 220, mastersystem: 205, gamegear: 190, sega32x: 230, segacd: 212, saturn: 200, dreamcast: 28,
  psx: 215, ps2: 225, psp: 235, pcengine: 18, arcade: 330, neogeo: 45, atari2600: 30, atari5200: 36,
  atari7800: 24, lynx: 40, jaguar: 8, zxspectrum: 168, c64: 232, amiga: 12, dos: 120, ngpc: 280, colecovision: 50,
  nds: 250, "3ds": 355, wii: 188, wiiu: 196, xbox: 105, xbox360: 128, ps3: 228, vita: 240 };
const hueOf = (id) => HUE[id] ?? [...id].reduce((n, c) => (n * 31 + c.charCodeAt(0)) % 360, 7);
function tile(sy) {
  const known = typeof sy.missing === "number";
  const pct = known ? Math.round(100 * sy.games / Math.max(1, sy.games + sy.missing)) : 100;
  return h("a", { class: "tile", href: `#/system/${encodeURIComponent(sy.id)}`, style: `--h:${hueOf(sy.id)}` },
    h("b", {}, sy.name),
    h("div", {},
      h("div", { class: "m" }, !MODE.library ? (known ? `${plural(sy.missing, "game")} listed` : "Not read yet")
        : known ? `${sy.games.toLocaleString()} on your server · ${sy.missing.toLocaleString()} to find` : plural(sy.games, "game")),
      known && MODE.library ? h("div", { class: "bar" }, h("i", { style: `width:${pct}%` })) : null));
}

// A card on the shelf of the games released on this day: yours, or one you don't have.
function dayCard(g) {
  const el = g.key ? card(g) : wantCard(g);
  el.dataset.qid = g.qid || "";
  return el;
}

// -- the spotlight -------------------------------------------------------------------------------
// One game released on this day, owned or not, told from what is already here: its story's first lines,
// a few credits, its cover beside a screen, on a glow taken from that screen. It is a feature band, the
// large kind (Hidden gems is the small one), so the screen is sized as theirs is. The server sends the
// day's pick and a few more, so "Another" needs nothing from it. Small bars under the screen flip between
// screens; the server lists gameplay first, since the first screenshot is usually the title.
const spotHref = (g) => (g.key ? gameHref(g.key) : itemHref(g.system, g.qid));
const spotCover = (g) => (g.key ? media(g) : boxSrc(g));
const spotShot = (g, i) => (g.key ? media(g, i) : itemSrc(g, i));
const CC_BY_SA = "https://creativecommons.org/licenses/by-sa/4.0/";

// On a wide band (1400 pixels and up, a container query on .feature-room) it opens out: a game with
// two screens or more is a Gatefold (its story, a wall of its screens, its credits and release dates
// down the side), and one with fewer is a Booklet (its cover large, the article's opening in columns).
// Narrower, it is the band above. Both forms are in the page; the CSS shows one.
function spotlight(sp, onShow = () => {}) {
  const el = h("section", { class: "feature-band feature-band--spot", "aria-label": sp.kind === "today" ? "A game released on this day" : "A game from the archive" });
  const room = featureRoom(el);
  let at = 0;
  const show = (i, again) => {
    at = (i + sp.games.length) % sp.games.length;
    const g = sp.games[at];
    el.replaceChildren(...spotBody(el, sp, g, () => show(at + 1, true)));
    if (again) { const b = $(".feature-again", el); if (b) b.focus(); }
    onShow(g);
  };
  show(0, false);
  return room;
}

function spotBody(el, sp, g, another) {
  el.style.removeProperty("--glow");
  const glow = (src) => el.style.setProperty("--glow", `url("${src}")`);
  const rs = !g.key ? requestState(g.request) : null;
  const request = !g.key && !rs && MODE.request
    ? h("button", { class: "btn feature-req", type: "button", title: `Request ${g.name}`, "aria-label": `Request ${g.name}`,
        onclick: async (e) => {
          const b = e.currentTarget;
          try {
            g.request = await wantGame(g);
            const now = requestState(g.request);
            b.replaceWith(h("span", { class: `spill ${now.cls}` }, svg(now.icon || ICON.down), now.label));
          } catch (err) { toast(err.message); }
        } },
      svg(ICON.bell), h("span", {}, "Request"))
    : rs ? h(rs.cls === "need" ? "a" : "span", { class: `spill ${rs.cls}`, href: rs.cls === "need" ? "#/requests" : null }, svg(rs.icon || ICON.down), rs.label) : null;
  const text = h("div", { class: "feature-text" },
    h("div", { class: "feature-kicker" }, h("span", {}, sp.kind === "today" ? "On this day" : "From the archive"), " ",
      [g.year, g.system_name].filter(Boolean).join(" · ")),
    h("h2", { class: "feature-title" }, h("a", { href: spotHref(g) }, g.name)),
    g.lead ? h("p", { class: "feature-story" }, g.lead) : null,
    wideColumns(g),
    g.credits.length ? h("dl", { class: "feature-credits" }, g.credits.map((c) => h("div", {},
      h("dt", {}, c.label), h("dd", {}, c.work ? h("i", {}, c.text) : c.text, c.year ? ` (${c.year})` : null)))) : null,
    wideAlbum(g),
    h("div", { class: "feature-actions" },
      h("a", { class: "btn primary", href: spotHref(g) }, svg(ICON.disc), h("span", {}, "Read the liner notes")),
      request,
      sp.games.length > 1 ? h("button", { class: "btn ghost feature-again", type: "button", title: "Another game", "aria-label": "Another game", onclick: another },
        svg(ICON.shuffle), h("span", {}, "Another")) : null),
    h("div", { class: "feature-attrib" }, "From Wikipedia's ",
      h("a", { href: g.article.url, target: "_blank", rel: "noopener noreferrer" }, g.article.title), " · ",
      h("a", { href: CC_BY_SA, target: "_blank", rel: "noopener noreferrer" }, "CC BY-SA 4.0")));

  const pics = h("div", { class: "feature-media" });
  el.classList.toggle("no-cover", !g.cover);
  if (g.cover) {
    const sl = zoomable(h("img", { class: "feature-sleeve", src: spotCover(g), alt: `${g.name} box art`, decoding: "async" }));
    sl.addEventListener("error", () => { sl.remove(); el.classList.add("no-cover"); });
    pics.append(isAdultBlurred(g) ? markAdultMedia(h("div", { class: "adult-slot" }, sl), g) : sl);
  }
  const shots = [...g.shots];
  if (shots.length) {
    let i = 0;
    // A screen that won't load leaves; with none left, the cover stands alone.
    const img = featureShot(spotShot(g, shots[0]), () => {
      shots.splice(i, 1);
      if (!shots.length) { tv.remove(); if (g.cover) glow(spotCover(g)); return; }
      paint();
      flip(Math.min(i, shots.length - 1));
    });
    const ticks = h("div", { class: "feature-ticks" });
    const flip = (j) => {
      i = j;
      img.src = spotShot(g, shots[i]);
      img.alt = `${g.name}, picture ${i + 1}`;
      glow(img.src);
      [...ticks.children].forEach((b, n) => { b.classList.toggle("on", n === i); b.setAttribute("aria-pressed", String(n === i)); });
    };
    const paint = () => ticks.replaceChildren(...(shots.length > 1 ? shots.map((_, n) =>
      h("button", { type: "button", "aria-label": `Picture ${n + 1}`, onclick: () => flip(n) })) : []));
    const tv = markAdultMedia(h("div", { class: "feature-tv" }, img, ticks), g);
    pics.append(tv);
    paint();
    flip(0);
  } else if (g.cover) {
    glow(spotCover(g));
  }

  const [wall, side] = wideParts(el, g, g.cover ? spotCover(g) : "", (g.shots || []).map((n) => spotShot(g, n)));
  return [h("div", { class: "feature-glow", "aria-hidden": "true" }), text, wall, pics, side];
}

// -- story bands ---------------------------------------------------------------------------------
// One subject at a time from bands.py: a few lines of story on the left, the games it is about on the
// right as Discover's own cards (yours, or one you don't have with Request). The server sends the day's
// subject and a few more, so "Another" needs nothing from it. STORY says how each band tells its subject.
const ORDINAL = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth"];
const COUNT = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
const countWord = (n) => COUNT[n] || n.toLocaleString();
const cardHref = (g) => (g.key ? gameHref(g.key) : g.bare ? null : itemHref(g.system, g.qid));
// What a game of yours shows, best first: its box (its own, a copy's, or one libretro-thumbnails may have:
// g.fill), else Picture Disc's title screen (g.frame), else the library's first screenshot (g.shot).
const cardPictures = (g) => [g.cover || g.fill ? media(g) : "", g.frame ? media(g, `pd-${g.frame}`) : "", g.shot ? media(g, 0) : ""].filter(Boolean);
const cardCover = (g) => (g.key ? cardPictures(g)[0] || "" : wantSrc(g));
function storyCard(g, on = false) {
  const el = g.bare
    ? h("div", { class: "card bare" }, h("div", { class: "art" }, h("div", { class: "bare-cover" }, g.name)),
        h("div", { class: "t" }, g.name), g.year ? h("div", { class: "s" }, g.year) : null)
    : dayCard(g);
  el.classList.toggle("on", on);
  return el;
}

function storyBand(b, told = STORY, { link = "", all = "" } = {}) {
  const STORY = told; // Discover's bands, or the Systems page's (MACHINE_STORY)
  const band = h("div", { class: `story-band story-${b.id}` });
  let at = 0;
  const show = (again) => {
    const it = b.items[at], v = STORY[b.id].tell(it);
    const glow = Array.isArray(it.games) ? it.games.map(cardCover).find(Boolean) : null;
    if (glow) band.style.setProperty("--glow", `url("${glow}")`);
    else band.style.removeProperty("--glow");
    band.replaceChildren(
      h("div", { class: "feature-glow", "aria-hidden": "true" }),
      h("div", { class: "feature-text" },
        h("div", { class: "feature-kicker" }, h("span", {}, v.kicker[0]), " ", v.kicker[1] || ""),
        h("h3", { class: "feature-title" }, v.href ? h("a", { href: v.href }, v.title) : v.title),
        v.text ? h("p", { class: "feature-story" }, v.text) : null,
        v.quote ? h("blockquote", { class: "feature-quote" }, h("p", {}, v.quote)) : null,
        v.facts || null,
        h("div", { class: "feature-actions" },
          v.href ? h("a", { class: "btn primary", href: v.href }, svg(ICON.disc), h("span", {}, v.action || "Read the liner notes")) : null,
          b.items.length > 1 ? h("button", { class: "btn ghost feature-again", type: "button", title: STORY[b.id].again || "Another",
            "aria-label": STORY[b.id].again || "Another", onclick: () => { at = (at + 1) % b.items.length; show(true); } },
          svg(ICON.shuffle), h("span", {}, "Another")) : null)),
      h("div", { class: "story-media" }, v.media));
    if (again) { const x = $(".feature-again", band); if (x) x.focus(); }
  };
  show(false);
  return h("section", { class: "shelf story", "aria-label": STORY[b.id].name },
    h("div", { class: "shelf-head" }, h("h2", {}, STORY[b.id].name), h("span", { class: "sub" }, STORY[b.id].sub),
      link ? h("a", { class: "all", href: link }, all, svg(ICON.next)) : null), band);
}

const span = (a, b) => (a && b && a !== b ? `${a} to ${b}` : a || b || "");
const Cap = (t) => t[0].toUpperCase() + t.slice(1);
const isoDay = (s) => { const [y, m, d] = s.split("-"); return Date.UTC(+y, +m - 1, +d); };
const andList = (xs) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);
// A game's regions as lanes on one calendar: months along the top (years when the wait ran past a
// year and a half), and in each lane the cover set on the day the game reached that place.
function worldLanes(it, g) {
  const t0 = new Date(isoDay(it.lanes[0].date)), t1 = new Date(isoDay(it.lanes[it.lanes.length - 1].date));
  const long = it.gap > 540;
  const d0 = long ? Date.UTC(t0.getUTCFullYear(), 0, 1) : Date.UTC(t0.getUTCFullYear(), t0.getUTCMonth(), 1);
  const d1 = long ? Date.UTC(t1.getUTCFullYear() + 1, 0, 1) : Date.UTC(t1.getUTCFullYear(), t1.getUTCMonth() + 1, 1);
  const frac = (d) => (d - d0) / (d1 - d0), pc = (d) => `${(100 * frac(d)).toFixed(2)}%`;
  // A mark in the calendar's last third hangs its cover and words to the left of its day.
  const at = (d) => (frac(d) > 0.62 ? `right:${(100 - 100 * frac(d)).toFixed(2)}%` : `left:${pc(d)}`);
  const ticks = [];
  for (let y = new Date(d0).getUTCFullYear(), m = new Date(d0).getUTCMonth(); Date.UTC(y, m, 1) < d1; long ? y++ : m++) {
    const at = new Date(Date.UTC(y, m, 1)), mo = at.getUTCMonth();
    ticks.push(h("span", { style: `left:${pc(at.getTime())}` }, long ? String(at.getUTCFullYear())
      : at.toLocaleDateString(undefined, { month: "short", timeZone: "UTC", ...(mo === 0 || !ticks.length ? { year: "numeric" } : {}) })));
  }
  const src = cardCover(g), start = isoDay(it.lanes[0].date);
  return h("div", { class: "world" }, h("div", { class: "world-months" }, ticks),
    it.lanes.map((l, i) => {
      const late = Math.round((isoDay(l.date) - start) / 864e5);
      return h("div", { class: "world-lane" }, h("b", { title: l.place }, l.place),
        h("div", { class: "world-track" }, markAdultMedia(h("a", { class: `world-mark${frac(isoDay(l.date)) > 0.62 ? " flip" : ""}`, href: cardHref(g), style: at(isoDay(l.date)), title: fmtDate(l.date) },
          src ? h("img", { src, alt: "", decoding: "async", loading: "lazy" }) : null,
          h("em", {}, i ? `${late.toLocaleString()} days later` : "Day one")), g, { pill: false })));
    }));
}
const xml = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
// A cartridge's board as its header describes it: the green board and its edge contacts, the
// coprocessor large, the ROM, mapper and save memory in a column, and the battery as a coin cell.
function cartBoard(b) {
  const parts = [];
  let x = 70;
  const chipBox = (w, y, hgt, label, sub) => parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${hgt}" rx="4" fill="#141414"/>`
    + `<rect x="${x}" y="${y}" width="${w}" height="4" fill="#3a3a3a"/>`
    + `<text x="${x + w / 2}" y="${y + hgt / 2 + (sub ? -2 : 6)}" text-anchor="middle" class="b-main">${xml(label)}</text>`
    + (sub ? `<text x="${x + w / 2}" y="${y + hgt / 2 + 22}" text-anchor="middle" class="b-sub">${xml(sub)}</text>` : ""));
  const wide = (t) => Math.min(230, Math.max(120, 10 * t.length + 36));
  if (b.chip) {
    const pins = Array.from({ length: 16 }, (_, i) => `<rect x="${x + 8 + i * 8.5}" y="52" width="3" height="8" fill="#c8c8c8"/>`
      + `<rect x="${x + 8 + i * 8.5}" y="210" width="3" height="8" fill="#c8c8c8"/>`).join("");
    parts.push(pins);
    chipBox(150, 60, 150, b.chip.split(" (")[0], b.chip.includes("(") ? b.chip.split("(")[1].replace(")", "") : "Coprocessor");
    x += 190;
  }
  const column = [`ROM${b.rom ? ` · ${b.rom}` : ""}`, b.mapper, b.save ? `${b.battery ? "SRAM" : "Save"} · ${b.save}` : b.battery ? "SRAM" : ""].filter(Boolean);
  const cw = Math.max(...column.map(wide));
  column.forEach((t, i) => chipBox(cw, 62 + i * 64, 50, t));
  x += cw + 40;
  if (b.battery) {
    parts.push(`<circle cx="${x + 58}" cy="120" r="58" fill="url(#cell)"/><circle cx="${x + 58}" cy="120" r="44" fill="none" stroke="#c8c8cc" stroke-width="2"/>`
      + `<text x="${x + 58}" y="126" text-anchor="middle" class="b-cell">CR2032</text>`);
    x += 150;
  }
  b.extras.forEach((t, i) => chipBox(wide(t), 62 + i * 64, 50, t));
  if (b.extras.length) x += Math.max(...b.extras.map(wide)) + 40;
  const w = Math.max(720, x + 30), pads = Math.floor((w - 180) / 13.2);
  const traces = Array.from({ length: 12 }, (_, i) => `<path d="M${120 + i * (w - 240) / 12} 262 V${236 - (i % 4) * 12} H${150 + i * (w - 260) / 12}" stroke="#2f8a50" stroke-width="2.5" fill="none"/>`).join("");
  const el = h("div", { class: "cart-board" });
  el.innerHTML = `<svg viewBox="0 0 ${w} 330" aria-hidden="true">
    <defs><linearGradient id="cell" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#e8e8ec"/><stop offset="1" stop-color="#6a6a70"/></linearGradient></defs>
    <ellipse cx="${w / 2}" cy="318" rx="${w / 2 - 30}" ry="10" fill="#00000077"/>
    <path d="M30 20 H${w - 30} V250 H${w - 80} V300 H80 V250 H30 Z" fill="#1d6b3a"/><path d="M30 20 H${w - 30} V28 H30 Z" fill="#2f8a50"/>
    <path d="M80 290 H${w - 80} V300 H80 Z" fill="#0f4a25"/>${traces}
    ${Array.from({ length: pads }, (_, i) => `<rect x="${96 + i * 13.2}" y="262" width="8" height="34" rx="1.5" fill="#d9b44a"/>`).join("")}
    ${parts.join("")}</svg>`;
  return el;
}
// "an SA-1", "a DSP": a name in capitals is read out letter by letter.
const aWord = (t) => (/^(?:8|11|18)\b|^8\d/.test(t) ? "an" : /^[A-Z0-9]{2,}|^[A-Z]-/.test(t) ? (/^[AEFHILMNORSX8]/.test(t) ? "an" : "a")
  : /^[aeiou]/i.test(t) && !/^(one|uni)/i.test(t) ? "an" : "a");
// The bands speak of "your shelf" when the server has a library; with none, of the best-known games of
// the systems you follow, which are what the reading has gone through (follow.games_sql).
const yours = (mine, theirs) => (MODE.library ? mine : theirs);
const STORY = {
  canon: {
    get name() { return yours("Missing from your shelf", "The canon"); },
    get sub() { return yours("Each system's best-known games that aren't on your shelf", "Each system's best-known games"); },
    again: "Another system",
    tell: (it) => {
      const name = it.games[0].system_name, n = it.missing, have = it.canon - it.missing;
      return MODE.library ? {
        kicker: ["Canon you're missing", name], href: `#/system/${encodeURIComponent(it.system)}/missing`, action: "See what's missing",
        title: `${Cap(countWord(n))} of the ${name}'s canon ${n === 1 ? "is" : "are"} not on your shelf`,
        text: `Rank V on the ${name}, by how many Wikipedias write about each game: ${countWord(it.canon)} games, `
          + `${have ? `${countWord(have)} of them yours, here or on another system` : "none of them yours yet"}.${MODE.request ? " Request one and it goes to your handheld when it arrives." : ""}`,
        media: h("div", { class: "story-row" }, it.games.map((g) => storyCard(g))),
      } : {
        kicker: ["The canon", name], href: `#/system/${encodeURIComponent(it.system)}/missing`, action: "See them all",
        title: `${Cap(countWord(it.canon))} games make the ${name}'s canon`,
        text: `Rank V on the ${name}: the games the most Wikipedias write about, and the ones its history is told with.`,
        media: h("div", { class: "story-row" }, it.games.map((g) => storyCard(g))),
      };
    },
  },
  techniques: {
    name: "How they did it",
    get sub() { return `The techniques behind how games looked and moved, and ${yours("your games", "the best-known games")} their articles say used them`; },
    again: "Another technique",
    tell: (it) => ({
      kicker: ["How they did it", it.first && it.last && it.last > it.first ? `${yours("on your shelf ", "")}${it.first} to ${it.last}` : ""],
      title: `${Cap(countWord(it.count))} of ${yours("your", "the best-known")} games used ${it.name}`,
      text: it.text, href: `#/search?q=${encodeURIComponent(it.name)}`, action: "See them all",
      media: h("div", { class: "story-row" }, it.games.map((g) => storyCard(g))),
    }),
  },
  engines: {
    name: "Built with",
    get sub() { return `The engines games were made on, and ${yours("your games", "the best-known games")} built with each`; },
    again: "Another engine",
    tell: (it) => ({
      kicker: ["Built with", `${it.maker}, ${it.year}`],
      title: `${Cap(countWord(it.count))} of ${yours("your", "the best-known")} games were built with ${it.name}`,
      text: engineText(it), href: `#/search?q=${encodeURIComponent(it.name)}`, action: "See them all",
      media: h("div", { class: "story-row" }, it.games.map((g) => storyCard(g))),
    }),
  },
  studios: {
    name: "Studio lineage",
    get sub() { return `The studios that made ${yours("your games", "the best-known games")}, where they came from and where they went`; },
    again: "Another studio",
    tell: (it) => ({
      kicker: ["Studio lineage", studioYears(it)],
      title: `${it.name} made ${countWord(it.count)} of ${yours("your", "the best-known")} games`,
      text: it.text, href: `#/search?q=${encodeURIComponent(it.name)}`, action: "See them all",
      media: h("div", { class: "story-row" }, it.games.map((g) => storyCard(g))),
    }),
  },
  flops: {
    name: "Famous flops", sub: "The games history remembers for the wrong reasons", again: "Another flop",
    tell: (it) => {
      const g = it.games[0];
      return {
        kicker: ["Famous flops", [g.year, g.system_name].filter(Boolean).join(" · ")], href: cardHref(g),
        title: g.name, text: it.opening, quote: it.quote,
        media: h("div", { class: "story-row story-solo" }, storyCard(g)),
      };
    },
  },
  cartridge: {
    name: "Inside the cartridge", again: "Another cartridge",
    get sub() { return yours("What the boards of your games carry", "The chips some cartridges carried beside their program"); },
    tell: (it) => {
      const g = it.games[0], b = it.board, low = (t) => t[0].toLowerCase() + t.slice(1);
      const title = b.chip ? `${g.name} carries ${aWord(b.chip)} ${b.chip.split(" (")[0]} chip`
        : b.battery ? `${g.name} keeps its saves alive on a battery`
          : b.extras.length ? `${g.name} carries ${aWord(b.extras[0])} ${low(b.extras[0])}`
            : `${g.name} saves to ${aWord(b.save)} ${b.save} chip`;
      const parts = [b.chip && `the ${b.chip} coprocessor`, b.mapper && `${aWord(b.mapper)} ${b.mapper} mapper`,
        b.rom && `${b.rom} of program`, b.battery ? `battery-backed memory${b.save ? ` (${b.save})` : ""}` : b.save && `${aWord(b.save)} ${b.save} save chip`,
        ...b.extras.map((t) => `${aWord(t)} ${low(t)}`)].filter(Boolean);
      const rows = [["Header title", b.title], ["Coprocessor", b.chip], ["Mapper", b.mapper], ["ROM", b.rom],
        ["Save", b.battery ? `${b.save || "RAM"}, battery` : b.save], ["Also", b.extras.join(", ")]].filter((r) => r[1]);
      return {
        kicker: ["Inside the cartridge", [g.year, g.system_name].filter(Boolean).join(" · ")], href: cardHref(g),
        // With no library there is no header to read: libretro-database or MAME lists the chip (bands._listed_chips).
        title, text: it.source === "libretro" ? `libretro-database and MAME list ${andList(parts)} on its board.` : `Its header names ${andList(parts)}.`,
        facts: h("dl", { class: "story-spec" }, rows.map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v)))),
        media: cartBoard(b),
      };
    },
  },
  world: {
    name: "Around the world", sub: "How long a game took to reach each region", again: "Another game",
    tell: (it) => {
      const g = it.games[0], last = it.lanes[it.lanes.length - 1];
      return {
        kicker: ["Around the world", [it.lanes[0].date.slice(0, 4), g.system_name].filter(Boolean).join(" · ")], href: cardHref(g),
        title: `${andList(last.place.split(", "))} waited ${it.gap.toLocaleString()} days for ${g.name}`,
        text: `Released in ${andList(it.lanes.map((l) => `${andList(l.place.split(", "))} on ${fmtDate(l.date)}`))}.`,
        media: worldLanes(it, g),
      };
    },
  },
  launch: {
    name: "Launch day", sub: "The games each system came out with", again: "Another system",
    tell: (it) => {
      const name = it.games[0].system_name, n = it.launch, rest = it.games.slice(n);
      const when = it.days === 0 ? ", to the day" : it.days > 0 ? `; its anniversary is in ${countWord(it.days)} day${it.days === 1 ? "" : "s"}`
        : `; its anniversary was ${countWord(-it.days)} day${it.days === -1 ? "" : "s"} ago`;
      return {
        kicker: ["Launch day", `${fmtDate(it.date)} · ${it.place}`], href: `#/system/${encodeURIComponent(it.system)}`,
        action: "See the system",
        title: `The ${name} came out with ${countWord(n)} game${n === 1 ? "" : "s"}`,
        text: `First sold in ${it.place} ${it.years} years ago${when}.` + (!MODE.library ? ""
          : it.owned === n ? ` ${n === 1 ? "It is" : n === 2 ? "Both are" : "All of them are"} on your shelf.`
            : it.owned ? ` ${Cap(countWord(it.owned))} of them ${it.owned === 1 ? "is" : "are"} on your shelf.` : " None of them is on your shelf yet."),
        media: h("div", { class: "story-row" }, it.games.slice(0, n).map((g) => storyCard(g, true)),
          rest.length ? [h("div", { class: "story-sep" }, yours("Its first year on your shelf", "Its first year's best known")), rest.map((g) => storyCard(g))] : null),
      };
    },
  },
  people: {
    name: "The people behind",
    get sub() { return yours("The composers, directors and designers on your shelf", "The composers, directors and designers behind the systems you follow"); },
    again: "Another person",
    tell: (it) => ({
      kicker: ["The people behind", it.role], title: it.name, href: `#/search?q=${encodeURIComponent(it.name)}`,
      action: "Search their games",
      text: `${it.role} on ${countWord(it.total)} games Liner Notes knows${it.first ? `, ${span(it.first, it.last)}` : ""}.` + (!MODE.library ? ""
        : ` ${it.owned === it.total ? "Every one" : `${countWord(it.owned)[0].toUpperCase()}${countWord(it.owned).slice(1)} of them`} `
        + `${it.owned === 1 ? "is" : "are"} on your shelf.`),
      media: h("div", { class: "story-row" }, it.games.map((g) => storyCard(g))),
    }),
  },
  lineage: {
    name: "Lineage", sub: "Where a game sits in its series", again: "Another series",
    tell: (it) => {
      const f = it.games[it.position - 1];
      const mine = !MODE.library ? "" : it.owned === it.count ? "All of them are on your shelf." : `${countWord(it.owned)[0].toUpperCase()}${countWord(it.owned).slice(1)} of them ${it.owned === 1 ? "is" : "are"} on your shelf.`;
      return {
        kicker: ["Where it sits", it.series], href: cardHref(f),
        title: `${f.name} is the ${ORDINAL[it.position] || `no. ${it.position}`} of ${countWord(it.count)}`,
        text: `Each game here follows the one before it, as Wikidata records the line.${mine ? ` ${mine}` : ""}`,
        media: h("div", { class: "story-chain" }, it.games.map((g, i) => [
          i ? h("i", { class: "story-link", "aria-hidden": "true" }) : null, storyCard(g, i === it.position - 1)])),
      };
    },
  },
};

// -- the wide forms of a feature band --------------------------------------------------------------
// On a band 1400 pixels and wider (a container query on .feature-room) a game with two screens or more
// is a Gatefold (its story, a wall of its screens, its makers and release dates down the side), and one
// with fewer a Booklet (its cover large, the article's opening in columns). The parts are in the page at
// every width; the CSS shows them. `g` carries story, sleeve, releases and the crest (Service._wide).
function wideParts(el, g, coverSrc, shotSrcs) {
  // What the band's pictures open in the lightbox: the box, then every screen (featureRoom listens).
  el.zoom = { g, frames: [
    ...(coverSrc ? [{ src: coverSrc, label: `${g.name} box art` }] : []),
    ...shotSrcs.map((src, i) => ({ src, label: `${g.name}, picture ${i + 1}` }))] };
  el.classList.toggle("gatefold", shotSrcs.length >= 2);
  el.classList.toggle("booklet", shotSrcs.length < 2);
  el.classList.toggle("has-columns", (g.story || []).length > 0);
  // The wall holds the cover and every screen, as many whole ones as fit on one line (the rest wrap out
  // of sight); they load only once the wide form shows them. The screens share one height: a large
  // capture (not native pixels) is held to the height the first native screen came out at, so a 640 by
  // 480 grab doesn't tower over its 320 by 240 neighbours.
  const wall = h("div", { class: "feature-wall" });
  if (coverSrc) {
    const sl = zoomable(h("img", { class: "feature-sleeve", src: coverSrc, alt: `${g.name} box art`, decoding: "async", loading: "lazy" }));
    sl.addEventListener("error", () => sl.remove());
    wall.append(isAdultBlurred(g) ? markAdultMedia(h("div", { class: "adult-slot" }, sl), g) : sl);
  }
  shotSrcs.forEach((src, i) => {
    const img = featureShot(src, () => img.remove());
    img.loading = "lazy";
    img.alt = `${g.name}, picture ${i + 1}`;
    img.addEventListener("load", () => requestAnimationFrame(() => {
      if (img.classList.contains("lowres") && !wall.style.getPropertyValue("--wall-h") && img.offsetHeight)
        wall.style.setProperty("--wall-h", `${img.offsetHeight}px`);
    }));
    wall.append(isAdultBlurred(g) ? markAdultMedia(h("div", { class: "adult-slot" }, img), g, { pill: i === 0 }) : img);
  });
  const sleeve = g.sleeve || [], releases = g.releases || [];
  const side = h("aside", { class: "feature-side" },
    g.rank ? h("div", { class: "feature-rank" },
      h("img", { src: `/static/badges/rank-${g.rank}.png`, alt: "", decoding: "async", loading: "lazy" }),
      h("span", {}, `${g.rank_label} on ${g.system_name}`, g.stamp_label ? h("small", {}, g.stamp_label) : null)) : null,
    sleeve.length ? h("dl", { class: "feature-sleeve-credits" }, sleeve.map((c) => h("div", {}, h("dt", {}, c.label), h("dd", {}, c.text)))) : null,
    releases.length ? h("div", { class: "feature-releases" }, releaseLanes(releases)) : null);
  el.classList.toggle("no-side", !side.children.length);
  return [wall, side];
}
const wideColumns = (g) => (g.story || []).length ? h("div", { class: "feature-columns" }, g.story.map((t) => h("p", {}, t))) : null;
const wideAlbum = (g) => (g.sleeve || []).length ? h("p", { class: "feature-album" }, g.sleeve.map((c, n) => [n ? " · " : null,
  `${ALBUM[c.label] || c.label} `, h("b", {}, c.text)])) : null;
// A feature band in its room: the container the wide forms measure. A box or screen in the band opens
// the lightbox at that picture, as on a game's page (or reveals an adult game's first).
const ZOOMABLE = ".feature-sleeve, .feature-shot";
function featureRoom(band) {
  const open = (e) => {
    const img = e.target.closest(ZOOMABLE);
    const z = band.zoom;
    if (!img || !z || !z.frames.length) return;
    e.preventDefault();
    if (isAdultBlurred(z.g)) { revealAdult(z.g); return; }
    const src = img.getAttribute("src");
    // A screen that failed to load left its frame list; skip it so arrows don't land on a blank.
    const frames = z.frames.filter((f) => f.src === src || !f.gone);
    if (!frames.some((f) => f.src === src)) frames.push({ src, label: img.alt || z.g.name });
    lightbox(z.g.name, frames, frames.findIndex((f) => f.src === src), z.g);
  };
  band.addEventListener("click", open);
  band.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target.matches(ZOOMABLE)) open(e); });
  band.addEventListener("error", (e) => {
    const z = band.zoom, src = e.target.getAttribute && e.target.getAttribute("src");
    if (z && e.target.matches && e.target.matches(ZOOMABLE)) for (const f of z.frames) if (f.src === src) f.gone = true;
  }, true);
  return h("div", { class: "feature-room" }, band);
}
// A band picture reachable from the keyboard too.
const zoomable = (img) => { img.tabIndex = 0; img.setAttribute("role", "button"); return img; };

// How a record sleeve says who did what: "Music by", "Directed by".
const ALBUM = { Studio: "Made at", Director: "Directed by", Designer: "Designed by", Producer: "Produced by",
  Music: "Music by", Programmer: "Programmed by", Publisher: "Published by", Series: "In the series" };

// The first release in each region as bars on one calendar: each starts on its date and runs to the
// end, so a region that waited has a shorter bar.
function releaseLanes(rs) {
  const day = (s) => { const [y, m, d] = s.replace(/^-/, "").split("-"); return Date.UTC(+y, +(m || 1) - 1, +(d || 1)); };
  const first = day(rs[0].date), last = day(rs[rs.length - 1].date), span = Math.max(1, last - first);
  return [h("h3", {}, "Released"), ...rs.map((r) => {
    const late = Math.round((day(r.date) - first) / 864e5);
    return h("div", { class: "feature-lane" },
      h("span", { class: "where", title: r.place }, r.place),
      h("span", { class: "track" }, h("i", { style: `margin-left:${(75 * (day(r.date) - first) / span).toFixed(1)}%` })),
      h("span", { class: "when", title: fmtDate(r.date) }, late && rs[0].date.length >= 10 && r.date.length >= 10 ? `+${late} days` : fmtDate(r.date)));
  })];
}

// -- machines ------------------------------------------------------------------------------------
// The Systems page's stories and the top of each system's page (machines.py): the Family tree, The
// engineers, One chip many machines, Rivals, the machine's sleeve, What the carts carried and Under
// the hood. Each machine wears its maker's colours.
const MAKER_COLOURS = { Nintendo: ["#e8453c", "#f29a6a"], Sega: ["#2a6ad8", "#6aa2f0"], Sony: ["#6a7ad8", "#a8b2f0"],
  Atari: ["#d8742a", "#f2b26a"], NEC: ["#3aa88a", "#7cd4bc"], SNK: ["#c8a030", "#ecd27a"], Coleco: ["#3a8ab0", "#7cc0dc"],
  Mattel: ["#b0503a", "#dc907c"], Bandai: ["#9a5ac8", "#c89aec"], Commodore: ["#5a7ab0", "#9ab4dc"], Sinclair: ["#c84a6a", "#ec8aa2"],
  Apple: ["#7a9a4a", "#b2cc86"], Amstrad: ["#b07a3a", "#dcb27c"], Microsoft: ["#4a9a6a", "#86cca2"] };
const OTHER_COLOURS = ["#8a8a96", "#c8c8d2"];
const makerColours = (maker) => MAKER_COLOURS[Object.keys(MAKER_COLOURS).find((k) => (maker || "").includes(k))] || OTHER_COLOURS;
const sysHref = (id) => `#/system/${encodeURIComponent(id)}`;
const millions = (n) => (n >= 1e6 ? `${+(n / 1e6).toFixed(n >= 1e7 ? 1 : 2)} million` : `${Math.round(n / 1e3).toLocaleString()} thousand`);
const dollars = (n) => `$${Number.isInteger(n) ? n : n.toFixed(2)}`;
const TENS = ["", "ten", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"];
const TEENS = ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"];
const numberWord = (n) => (n <= 10 ? countWord(n) : n < 20 ? TEENS[n - 10] : n < 100
  ? TENS[Math.floor(n / 10)] + (n % 10 ? `-${COUNT[n % 10]}` : "") : n.toLocaleString());

// A machine as a small coloured tile: its year and maker, its short name, a line under it.
function machineTile(m, line, { off = false, year = m.start ?? m.year } = {}) {
  const [c1, c2] = makerColours(m.maker);
  const kids = [h("small", {}, [year, m.maker].filter(Boolean).join(" · ")), h("b", {}, m.short || m.name), h("span", {}, line)];
  const style = `--c1:${c1};--c2:${c2}`;
  return off ? h("div", { class: "mt off", style, title: `${m.name}: ${yours("not on your shelf", "not followed")}` }, kids)
    : h("a", { class: "mt", style, href: sysHref(m.system), title: m.name }, kids);
}
// With no library, a machine's count is its games read so far (machines._shelf_counts).
const onShelf = (n) => yours(`${n.toLocaleString()} on your shelf`, `${plural(n, "game")} read`);

// The Family tree: every machine on the shelf as a bar from launch to the end of production, a lane
// for each maker. Pointing at a bar fills the panel at the top right; a bar opens its system.
function familyTree(t) {
  const all = t.lanes.flatMap((l) => l.machines);
  if (all.length < 2) return null;
  const y0 = t.start - 1, y1 = t.end + 2, x = (y) => (100 * (y - y0)) / (y1 - y0);
  const MIN = (y1 - y0) * 0.075; // a bar keeps room for its name, so the lanes pack by that width
  const tip = h("div", { class: "tree-tip", "aria-live": "polite" });
  const showTip = (m, bar) => {
    $$(".tree-bar.on", wrap).forEach((b) => b.classList.remove("on"));
    if (bar) bar.classList.add("on");
    const rows = [["Made", m.end > m.start ? `${m.start} to ${m.end}` : m.start], ["CPU", m.cpu],
      m.sold ? ["Sold", millions(m.sold)] : null, m.price ? ["At launch", dollars(m.price)] : null,
      m.follows.length ? ["Follows", m.follows.map((s) => byId[s]?.name || s).join(", ")] : null,
      [yours("Your shelf", "Read so far"), plural(m.games, "game")]].filter((r) => r && r[1]);
    tip.replaceChildren(h("b", {}, m.name), h("dl", {}, rows.map(([a, b]) => [h("dt", {}, a), h("dd", {}, b)])));
  };
  const byId = Object.fromEntries(all.map((m) => [m.system, m]));
  const years = [];
  for (let y = Math.ceil(y0 / 5) * 5; y < y1; y += 5) years.push(y);
  const lanes = t.lanes.map((l) => {
    const ends = []; // each row's last end, for packing
    const bars = l.machines.map((m) => {
      let row = ends.findIndex((e) => e <= m.start);
      if (row < 0) { row = ends.length; ends.push(0); }
      ends[row] = Math.max(m.end + 1, m.start + MIN);
      const [c1, c2] = makerColours(m.maker);
      const bar = h("a", { class: "tree-bar", href: sysHref(m.system), "aria-label": `${m.name}, ${m.start} to ${m.end}, ${plural(m.games, "game")} ${yours("on your shelf", "read")}`,
        style: `left:${x(m.start).toFixed(2)}%;width:${(x(m.end + 1) - x(m.start)).toFixed(2)}%;top:${8 + row * 36}px;`
          + `--c1:${c1};--c2:${c2};opacity:${(0.55 + 0.45 * Math.min(1, Math.log10(m.games + 1) / 3)).toFixed(2)}` },
        m.short, h("em", {}, m.games.toLocaleString()));
      bar.addEventListener("mouseenter", () => showTip(m, bar));
      bar.addEventListener("focus", () => showTip(m, bar));
      return bar;
    });
    return h("div", { class: "tree-lane", style: `height:${ends.length * 36 + 14}px` },
      h("b", {}, l.name, h("small", {}, plural(l.machines.reduce((n, m) => n + m.games, 0), "game"))), bars);
  });
  const first = all.reduce((a, b) => (a.start <= b.start ? a : b)), last = all.reduce((a, b) => (a.start >= b.start ? a : b));
  const span = t.end - t.start + 1;
  const wrap = h("section", { class: "tree", "aria-label": "The family tree" },
    h("div", { class: "tree-head" },
      h("div", { class: "feature-kicker" }, h("span", {}, "The family tree"), " ", `${plural(all.length, "machine")} · ${plural(t.games, "game")}`),
      h("h2", { class: "feature-title" }, `${Cap(numberWord(span))} years of machines, from the ${first.name} to the ${last.name}`),
      h("p", { class: "feature-story" }, "Each bar runs from launch to the end of production, grouped by maker. Point at a machine for its chip, its sales and its launch price; open it for its page.")),
    tip,
    h("div", { class: "tree-scroll" }, h("div", { class: "tree-chart" },
      h("div", { class: "tree-axis" }, years.map((y) => h("span", { style: `left:${x(y).toFixed(2)}%` }, y))),
      h("div", { class: "tree-body" }, years.map((y) => h("i", { class: "tree-grid", style: `left:${x(y).toFixed(2)}%` })), lanes))));
  const most = all.reduce((a, b) => (a.games >= b.games ? a : b));
  showTip(most, null);
  return wrap;
}

const MACHINE_STORY = {
  engineers: {
    name: "The engineers", again: "Another engineer",
    get sub() { return yours("The people who designed your machines", "The people who designed the machines you follow"); },
    tell: (it) => {
      const mine = it.machines.filter((m) => m.mine);
      const parts = [];
      it.machines.forEach((m, i) => {
        if (i) parts.push(h("i", { class: "step-link", "aria-hidden": "true" }));
        parts.push(h("div", { class: "step" }, h("div", { class: "step-year" }, m.year),
          machineTile(m, m.mine ? onShelf(m.games) : yours("Not on your shelf", "Not followed"), { off: !m.mine, year: m.year }),
          m.part ? h("div", { class: "ic" }, m.part) : null,
          h("p", {}, h("b", {}, m.name), m.what)));
      });
      return {
        kicker: ["The engineers", it.role],
        title: `${it.games.toLocaleString()} of ${yours("your", "the best-known")} games run on ${it.name}'s work`,
        text: it.lead || `${it.name} worked on the ${andList(it.machines.map((m) => m.name))}.`,
        media: h("div", { class: "career" }, h("div", { class: "monogram", "aria-hidden": "true" },
          it.name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2)), parts),
        href: mine.length ? sysHref(mine[0].system) : null, action: mine.length ? `The ${mine[0].name}` : null,
      };
    },
  },
  chips: {
    name: "One chip, many machines", again: "Another chip",
    get sub() { return yours("Processor families your machines share", "Processor families the machines you follow share"); },
    tell: (it) => {
      const n = it.machines.length;
      const sats = it.machines.map((m, i) => {
        const a = -Math.PI / 2 + (i / n) * Math.PI * 2;
        const [c1, c2] = makerColours(m.maker);
        return h("a", { class: "sat", href: sysHref(m.system), title: m.name,
          style: `left:${(50 + Math.cos(a) * 38).toFixed(1)}%;top:${(50 + Math.sin(a) * 40).toFixed(1)}%;--c1:${c1};--c2:${c2}` },
          h("b", {}, m.short), h("span", {}, `${m.chip} · ${m.games.toLocaleString()}`));
      });
      return {
        kicker: ["One chip, many machines", `${it.maker}, ${it.year}`],
        title: `The ${it.name} runs ${it.games.toLocaleString()} of ${yours("your", "the best-known")} games`,
        text: `${it.line} ${Cap(numberWord(n))} of ${yours("your machines", "the machines you follow")} run it or a version of it, from the ${it.machines[0].name} to the ${it.machines[n - 1].name}.`,
        media: h("div", { class: "orbit" }, h("div", { class: "die" }, h("b", {}, it.name), h("small", {}, `${it.maker} · ${it.year}`)), sats),
      };
    },
  },
  rivals: {
    name: "Rivals", sub: "Machines that fought for the same shelf", again: "Another rivalry",
    tell: (it) => {
      const sold = it.machines.filter((m) => m.sold), [a, b] = sold, top = a.sold;
      const ratio = a.sold / b.sold;
      const title = ratio >= 2 ? `The ${a.name} outsold the ${b.name} ${numberWord(Math.round(ratio))} to one`
        : `The ${a.name} outsold the ${b.name} by ${millions(a.sold - b.sold)}`;
      const priced = it.machines.filter((m) => m.price);
      const text = [`${it.name}, ${it.years}: ${andList(it.machines.map((m) => `the ${m.name}`))}.`,
        priced.length >= 2 ? `At launch in the United States, ${andList(priced.map((m) => `the ${m.name} cost ${dollars(m.price)}`))}.` : "",
        `${yours("Your shelf keeps", "Read so far:")} ${andList(it.machines.map((m) => `${m.games.toLocaleString()} ${m.name} games`))}.`].filter(Boolean).join(" ");
      return {
        kicker: ["Rivals", `${it.name}, ${it.years}`], title, text,
        media: h("div", { class: "race" }, it.machines.map((m) => h("div", { class: "race-row" },
          machineTile(m, m.end > m.start ? `${m.start} to ${m.end}` : String(m.start)),
          h("div", {}, m.sold ? h("div", { class: "race-bar", style: `width:${Math.max(8, (100 * m.sold) / top).toFixed(1)}%` }, millions(m.sold))
            : h("div", { class: "race-none" }, "Sales not on record")),
          h("dl", { class: "story-spec" }, [m.price ? ["At launch", dollars(m.price)] : null, m.cpu ? ["CPU", m.cpu] : null,
            [yours("Your shelf", "Read so far"), plural(m.games, "game")]].filter(Boolean).map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v))))))),
        href: sysHref(a.system), action: `The ${a.name}`,
      };
    },
  },
};
const MACHINE_ORDER = ["engineers", "chips", "rivals"];

// The top of a system's page: its record sleeve (who made it, who designed it, its chip, its price
// and sales) beside its life, the catalogue's games per year with yours in amber (with no library,
// the games read so far: machines.life).
function machineSleeve(sys, m) {
  const specs = [
    m.designers.length ? ["Designed by", andList([...new Set(m.designers.map((d) => d.name))])] : null,
    m.cpu ? ["CPU", m.cpu] : null,
    m.launch ? ["Launched", `${fmtDate(m.launch.date)}, ${m.launch.place}`] : null,
    m.price ? ["At launch", dollars(m.price)] : null,
    m.sold ? ["Sold", millions(m.sold)] : null,
    m.follows.length ? ["Follows", m.follows.map((s) => h("a", { href: sysHref(s) }, m.names[s] || s))] : null,
    m.followed.length ? ["Followed by", m.followed.map((s) => h("a", { href: sysHref(s) }, m.names[s] || s))] : null,
  ].filter(Boolean);
  const life = m.life || [];
  const peak = Math.max(1, ...life.map((y) => y.games));
  const every = life.length > 24 ? 5 : life.length > 12 ? 2 : 1;
  const [c1, c2] = makerColours(m.maker);
  return h("section", { class: "story-band machine-sleeve", style: `--c1:${c1};--c2:${c2}`, "aria-label": `The ${m.name}` },
    h("div", { class: "feature-glow", "aria-hidden": "true" }),
    h("div", { class: "feature-text" },
      h("div", { class: "feature-kicker" }, h("span", {}, m.maker), " ", m.end > m.start ? `${m.start} to ${m.end}` : String(m.start)),
      h("h1", { class: "feature-title" }, m.name),
      m.lead ? h("p", { class: "feature-story" }, m.lead) : null,
      specs.length ? h("dl", { class: "story-spec sleeve-spec" }, specs.map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v)))) : null,
      h("div", { class: "feature-actions" },
        sys.games ? h("button", { class: "btn primary", type: "button", onclick: () => {
          const shelf = $("#shelf");
          if (shelf) { shelf.scrollIntoView({ behavior: smooth() }); shelf.focus({ preventScroll: true }); }
        } }, `Browse ${plural(sys.games, "game")}`) : null,
        typeof sys.missing === "number" && sys.missing ? h("a", { class: "btn", href: `${sysHref(sys.id)}/missing` },
          sys.games ? `${sys.missing.toLocaleString()} missing from your shelf` : `All ${plural(sys.missing, "game")}`) : null,
        followButton(sys))),
    life.length > 1 ? h("div", { class: "story-media life-wrap" },
      h("p", { class: "life-note" }, sys.games ? [h("b", {}, "Your shelf"), " against the catalogue, by year"]
        : !MODE.library && life.some((y) => y.mine) ? [h("b", {}, "The best-known games"), " against the catalogue, by year"] : "The catalogue, by year"),
      h("div", { class: "life", role: "img", "aria-label": `The catalogue's ${m.name} games by year, from ${life[0].year} to ${life[life.length - 1].year}, with ${yours("yours", "the best-known games")}` },
        life.map((y, i) => h("div", { title: `${y.year}: ${y.mine.toLocaleString()} of ${plural(y.games, "game")}`, style: `height:${((86 * y.games) / peak).toFixed(1)}%` },
          h("u", { style: `height:${y.games ? ((100 * y.mine) / y.games).toFixed(1) : 0}%` }),
          i % every === 0 ? h("span", {}, `'${String(y.year).slice(2)}`) : null)))) : h("div"));
}

// What the carts carried: the parts the headers of your cartridges name, added up for the system.
// With no library, the chips libretro-database and MAME list on the boards of the games read (machines._listed_carts).
const CART_KIND = { chip: "Coprocessor", extra: "On the board", battery: "Save", save: "Save", mapper: "Mapper" };
function machineCarts(m) {
  const c = m.carts;
  if (!c || !c.parts.length) return null;
  const chips = c.parts.filter((p) => p.kind === "chip").reduce((n, p) => n + p.count, 0);
  const listed = c.source === "libretro";
  const title = listed ? `${Cap(numberWord(chips))} of the best-known ${m.short} carts ${chips === 1 ? "carries" : "carry"} a second processor`
    : chips ? `${Cap(numberWord(chips))} of your ${m.short} carts carry a second processor`
    : `${Cap(numberWord(c.games))} of your ${m.short} carts carry more than their game`;
  return h("section", { class: "story-band machine-panel carts-band", "aria-label": "What the carts carried" },
    h("div", { class: "feature-text" },
      h("div", { class: "feature-kicker" }, h("span", {}, "What the carts carried"), " ", m.short),
      h("h2", { class: "feature-title" }, title),
      h("p", { class: "feature-story" }, listed ? `The chips libretro-database and MAME list on the boards of ${plural(c.read, "game")} read so far.`
        : `From the headers of ${plural(c.read, "cartridge")} on your shelf read so far.`)),
    h("div", { class: "pcb" }, c.parts.slice(0, 9).map((p) => h("div", { class: `ic pcb-${p.kind}` },
      h("small", {}, CART_KIND[p.kind]), h("b", {}, p.name), h("em", {}, p.count.toLocaleString()),
      h("span", {}, p.examples.join(", "))))));
}

// Under the hood: the machine's infobox drawn as a mainboard, one part to a chip.
const HOOD_NAMES = { cpu: "CPU", memory: "Memory", graphics: "Graphics", sound: "Sound", display: "Display", media: "Media", power: "Power" };
function machineHood(m) {
  if (!m.hood || !m.hood.length) return null;
  const cpu = m.hood.find((p) => p.part === "cpu");
  return h("section", { class: "story-band machine-panel", "aria-label": "Under the hood" },
    h("div", { class: "feature-text" },
      h("div", { class: "feature-kicker" }, h("span", {}, "Under the hood"), " ", m.short),
      h("h2", { class: "feature-title" }, cpu ? cpu.text.split(";")[0] : `Inside the ${m.name}`),
      h("p", { class: "feature-story" }, "The parts its Wikipedia article lists.")),
    h("div", { class: "board" }, h("i", { class: "board-traces", "aria-hidden": "true" }),
      m.hood.map((p) => h("div", { class: `ic board-${p.part}` }, h("small", {}, HOOD_NAMES[p.part] || p.label), h("b", {}, p.text)))));
}

// How it sounded: the machine's sound chip, one lane per kind of voice with its waveform drawn
// across it, and the composers credited on your games for the system (sounds.py).
const VOICE = { pulse: "Pulse", square: "Square", triangle: "Triangle", noise: "Noise", sample: "Samples", fm: "FM", synth: "Synth voice",
  wave: "Drawn wave", beeper: "Beeper", software: "Software", cd: "CD audio", filter: "Filter" };
function wavePath(kind) {
  const W = 240, mid = 20, pts = [];
  const at = (n, f) => { for (let i = 0; i <= n; i++) { const x = (W * i) / n; pts.push([x, f(x, i)]); } };
  const steps = (period, duty) => { let d = ""; for (let x = 0; x < W; x += period) d += `L${x},8 L${Math.min(W, x + period * duty)},8 L${Math.min(W, x + period * duty)},32 L${Math.min(W, x + period)},32 `; return `M0,32 ${d}`; };
  if (kind === "pulse") return steps(30, 0.25);
  if (kind === "square") return steps(30, 0.5);
  if (kind === "beeper") return steps(24, 0.12);
  if (kind === "synth") { let d = "M0,32"; for (let x = 0; x < W; x += 40) d += ` L${x + 40},8 L${x + 40},32`; return d; } // a sawtooth
  if (kind === "triangle") at(16, (x, i) => (i % 2 ? 8 : 32));
  else if (kind === "noise") at(48, (x, i) => mid + 13 * Math.sin(i * 12.9898 + i * i * 0.37) * Math.cos(i * 4.1));
  else if (kind === "fm") at(120, (x) => mid - 12 * Math.sin(x / 7 + 2.4 * Math.sin(x / 5)));
  else if (kind === "wave") at(32, (x) => mid - Math.round(4 * (Math.sin(x / 12) + 0.5 * Math.sin(x / 5))) * 3);
  else if (kind === "filter") at(60, (x) => (x < 130 ? 12 : 12 + ((x - 130) / 110) ** 1.6 * 22));
  else if (kind === "cd") at(120, (x) => mid - 7 * Math.sin(x / 6) - 4 * Math.sin(x / 2.3) - 2 * Math.sin(x / 1.1));
  else at(80, (x) => mid - 6 * Math.sin(x / 5) - 5 * Math.sin(x / 2.1 + 1) * Math.sin(x / 31)); // sample, software
  if (kind === "wave") return pts.map(([x, y], i) => `${i ? "H" : "M0,"}${i ? `${x.toFixed(1)} V${y}` : y}`).join(" ");
  return pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
}
function machineSound(m) {
  const c = m.sound;
  if (!c) return null;
  const total = c.voices.reduce((n, v) => n + (v.kind === "filter" || v.kind === "cd" ? 0 : v.count), 0);
  return h("section", { class: "story-band machine-panel sound-band", "aria-label": "How it sounded" },
    h("div", { class: "feature-text" },
      h("div", { class: "feature-kicker" }, h("span", {}, "How it sounded"), " ", [c.maker, c.year].filter(Boolean).join(", ")),
      h("h2", { class: "feature-title" }, c.name),
      h("p", { class: "feature-story" }, c.text),
      c.writers.length ? h("div", { class: "sound-writers" }, h("small", {}, `Who wrote for it, ${yours(`on your ${m.short} games`, `on the best-known ${m.short} games`)}`),
        h("ul", { class: "fit-people" }, c.writers.filter((w) => w.name).map((w) => h("li", {}, h("i", { "aria-hidden": "true" }, initials(w.name)),
          h("div", {}, h("a", { href: `#/search?q=${encodeURIComponent(w.name)}` }, w.name), h("span", {}, plural(w.games, "game"))))))) : null),
    h("div", { class: "voices", role: "img", "aria-label": `${c.name}: ${c.voices.map((v) => `${v.count} ${VOICE[v.kind] || v.kind}`).join(", ")}` },
      total > 1 ? h("p", { class: "voices-total" }, h("b", {}, Cap(numberWord(total))), total === 1 ? " voice" : " voices at once") : null,
      c.voices.map((v) => h("div", { class: `voice voice-${v.kind}` },
        h("div", { class: "voice-name" }, h("b", {}, VOICE[v.kind] || v.kind), v.count > 1 ? h("em", {}, `×${v.count}`) : null),
        h("div", { class: "voice-wave", html: `<svg viewBox="0 0 240 40" preserveAspectRatio="none" aria-hidden="true"><path d="${wavePath(v.kind)}"/></svg>` }),
        h("p", {}, v.text)))));
}

// What the screen could hold: the machine's palette as a field of swatches, its resolution, colours
// and sprites, and the trick or limit that gave its games their look (screens.py).
function paletteColours(d) {
  if (d.list) return d.list;
  const out = [];
  if (d.ntsc) {
    const [hues, levels] = d.ntsc; // the first hue is the greys
    for (let l = 0; l < levels; l++) for (let h = 0; h < hues; h++) {
      const light = 18 + (64 * l) / Math.max(1, levels - 1);
      out.push(h === 0 ? `hsl(0 0% ${light}%)` : `hsl(${((h - 1) * 360) / (hues - 1)} 62% ${light}%)`);
    }
    return out;
  }
  const [r, g, b] = d.rgb, max = (bits) => (1 << bits) - 1;
  const step = (bits) => Math.max(1, Math.ceil((1 << bits) / 10)); // past 4,096 colours, a sample
  const every = r + g + b > 12;
  for (let i = 0; i <= max(r); i += every ? step(r) : 1)
    for (let j = 0; j <= max(g); j += every ? step(g) : 1)
      for (let k = 0; k <= max(b); k += every ? step(b) : 1)
        out.push(`rgb(${Math.round((255 * i) / max(r))} ${Math.round((255 * j) / max(g))} ${Math.round((255 * k) / max(b))})`);
  return out;
}
function paletteCanvas(d) {
  const cols = paletteColours(d), probe = document.createElement("canvas").getContext("2d");
  const hsl = cols.map((c) => { // sort into a field: greys first, then by hue, dark to light
    probe.fillStyle = c; const hex = probe.fillStyle, v = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
    const mx = Math.max(...v), mn = Math.min(...v), l = (mx + mn) / 2, dd = mx - mn;
    let hue = 0;
    if (dd) hue = mx === v[0] ? ((v[1] - v[2]) / dd) % 6 : mx === v[1] ? (v[2] - v[0]) / dd + 2 : (v[0] - v[1]) / dd + 4;
    return { c: hex, grey: dd < 0.08, hue: Math.round(((hue * 60 + 360) % 360) / 30), l };
  }).sort((a, b) => (b.grey - a.grey) || (a.hue - b.hue) || (a.l - b.l));
  // About twice as wide as it is tall, and in even rows where the count allows: 16 colours are two rows of eight.
  const n = hsl.length, wide = Math.min(64, Math.max(4, Math.ceil(Math.sqrt(n * 2.4))));
  const even = Array.from({ length: 64 }, (_, i) => i + 1).filter((a) => n % a === 0 && a >= wide * 0.7 && a <= wide * 1.5);
  const across = even.sort((a, b) => Math.abs(a - wide) - Math.abs(b - wide))[0] || wide, down = Math.ceil(n / across);
  const size = Math.max(6, Math.min(44, Math.floor(560 / across)));
  const cv = h("canvas", { class: "palette", width: across * size, height: down * size, role: "img", "aria-label": `${n} colours` });
  const ctx = cv.getContext("2d");
  hsl.forEach((x, i) => { ctx.fillStyle = x.c; ctx.fillRect((i % across) * size, Math.floor(i / across) * size, size - (size > 10 ? 2 : 1), size - (size > 10 ? 2 : 1)); });
  return cv;
}
const bigCount = (n) => (n >= 1e6 ? `${+(n / 1e6).toFixed(1)} million` : n.toLocaleString());
function machineScreen(m) {
  const s = m.screen;
  if (!s) return null;
  const sample = s.palette > 4096;
  return h("section", { class: "story-band machine-panel screen-band", "aria-label": "What the screen could hold" },
    h("div", { class: "feature-text" },
      h("div", { class: "feature-kicker" }, h("span", {}, "What the screen could hold"), " ", m.short),
      h("h2", { class: "feature-title" }, s.colours === s.palette ? `${bigCount(s.colours)} colours` : `${bigCount(s.colours)} colours at once, from ${bigCount(s.palette)}`),
      h("h3", { class: "screen-trick" }, s.trick),
      h("p", { class: "feature-story" }, s.text),
      h("dl", { class: "story-spec" }, [["Resolution", s.res],
        // With every colour on screen at once, the heading has said it.
        ...(s.colours === s.palette ? [] : [["On screen", `${bigCount(s.colours)} colours`], ["Palette", `${bigCount(s.palette)} colours`]]),
        ["Sprites", s.sprites]]
        .map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v))))),
    h("figure", { class: "screen-palette" }, paletteCanvas(s.draw),
      h("figcaption", {}, s.draw.ntsc ? "Made from a TV signal, so these shades are approximate" : sample ? `A sample of the ${bigCount(s.palette)}` : `All ${bigCount(s.palette)}`)));
}

// -- systems ------------------------------------------------------------------------------------
route(/^\/systems$/, async () => {
  // The stories come from the database alone; a page without them still lists every system.
  const [list, told] = await Promise.all([api("/api/systems"), api("/api/machines").catch(() => ({}))]);
  const bands = MACHINE_ORDER.filter((id) => (told[id] || []).length)
    .map((id) => storyBand({ id, items: told[id] }, MACHINE_STORY));
  return h("div", {},
    h("h1", { class: "page-title" }, "Systems"),
    h("p", { class: "lede" }, MODE.library ? "Every machine on your shelf, oldest first, with how much of its catalogue you have."
      : ["Every machine you follow, oldest first, with how many games Wikidata lists for it. ", h("a", { href: "#/settings/follow" }, "Follow more")]),
    list.length ? null : h("div", { class: "empty" }, h("h2", {}, "No systems yet"),
      h("p", {}, "Follow the systems you'd like to read about, or read a library, and they show up here. ", h("a", { href: "#/settings/follow" }, "Pick systems to explore"))),
    told.tree ? familyTree(told.tree) : null,
    bands,
    bands.length || told.tree ? h("h2", { class: "systems-head" }, "Every system") : null,
    h("div", { class: "systems" }, list.map((s) => h("a", { class: "sys", href: `#/system/${encodeURIComponent(s.id)}` },
      s.year ? h("span", { class: "y" }, s.year) : null,
      h("h3", {}, s.name),
      h("div", { class: "m" }, [s.maker, s.games || MODE.library ? plural(s.games, "game")
        : typeof s.missing === "number" ? `${plural(s.missing, "game")} listed` : "Not read yet"].filter(Boolean).join(" · ")),
      // How much of the system's catalogue is on the shelf: the games here against those plus the
      // ones still missing. A system whose catalogue isn't read has nothing to measure against.
      typeof s.missing === "number" && (s.games || MODE.library) ? h("div", { class: "meter", role: "img",
        "aria-label": `${s.games.toLocaleString()} of ${(s.games + s.missing).toLocaleString()} games`,
        title: `${s.games.toLocaleString()} of ${(s.games + s.missing).toLocaleString()} games` },
        h("i", { style: `width:${(100 * s.games / Math.max(1, s.games + s.missing)).toFixed(1)}%` })) : null,
      s.games || MODE.library ? h("div", { class: "m" }, `${s.notes.toLocaleString()} with liner notes`) : null,
      typeof s.missing === "number" && s.missing && (s.games || MODE.library)
        ? h("div", { class: "m find" }, `${s.missing.toLocaleString()} you don't have`) : null))));
});

route(/^\/system\/([^/]+)$/, async ([id], params) => {
  const [all, m] = await Promise.all([api("/api/systems"), api(`/api/machine?system=${encodeURIComponent(id)}`).catch(() => null)]);
  const sys = all.find((s) => s.id === id);
  if (!sys) return notFollowed(id);
  // A system you follow with no games here: its best-known games in place of your shelf's.
  const games = async () => (sys.games ? browse({ title: "On your shelf", system: id, notes: sys.notes, params, heading: "h2" })
    : [await bestKnown(sys), await dumpOnlyShelf(sys)]);
  if (!m || !m.name) {
    if (sys.games) return h("div", {}, browse({ title: sys.name, sub: [sys.maker, sys.year].filter(Boolean).join(", "), system: id, notes: sys.notes, params }), systemFixes(sys));
    return h("div", {}, h("div", { class: "row system-head" }, h("h1", { class: "page-title" }, sys.name), h("span", { class: "spacer" }), followButton(sys)),
      h("p", { class: "lede" }, [sys.maker, sys.year].filter(Boolean).join(", ")), await games(), systemFixes(sys));
  }
  // The machine's sleeve on top, then the games it is known for, its sound, screen and board (side by side
  // on a wide window), what its carts carried, then the games.
  const facts = [machineSound(m), machineScreen(m), machineHood(m)].filter(Boolean);
  const [known, shelved] = await Promise.all([sys.games > KNOWN_ROW ? yourBest(sys) : null, games()]);
  return h("div", {}, machineSleeve(sys, m), known,
    facts.length ? h("div", { class: `machine-facts facts-${facts.length}` }, facts) : null, machineCarts(m),
    sys.games ? h("div", { id: "shelf", tabindex: "-1", role: "region", "aria-label": "On your shelf" }, shelved) : shelved, systemFixes(sys));
});

// A row of the best-known games you have on a system, above its history; the whole shelf is further down.
const KNOWN_ROW = 18;
async function yourBest(sys) {
  const d = await api(`/api/best_known?system=${encodeURIComponent(sys.id)}&n=${KNOWN_ROW}`).catch(() => null);
  if (!d || d.games.length < 6) return null;
  const row = shelf("Best known on your shelf", d.games, { sub: "By how many Wikipedias write about each game" });
  row.classList.add("one-system");
  return row;
}

// Follow on a system's page: its games are read in the background, the best known first. A system with
// games on your shelf is followed already.
function followButton(sys) {
  if (sys.games) return null;
  let on = !!sys.picked;
  const b = busyButton({ class: "btn", type: "button" }, h("span", {}, on ? "Following" : "Follow"), async () => {
    const v = await api("/api/follow", { system: sys.id, on: !on });
    on = !on;
    applyMode(v);
    b.querySelector("span").textContent = on ? "Following" : "Follow";
    b.setAttribute("aria-pressed", String(on));
    toast(on ? `Following the ${sys.name}: its games are read in the background, the best known first` : `No longer following the ${sys.name}`);
  });
  b.setAttribute("aria-pressed", String(on));
  b.title = on ? "Stop following" : "Read this system's games in the background, the best known first";
  return b;
}

// A system you don't follow yet: what it is, and Follow.
async function notFollowed(id) {
  const f = await api("/api/follow").catch(() => ({ systems: [] }));
  const s = (f.systems || []).find((x) => x.id === id);
  if (!s) return lost("No such system", h("a", { href: "#/systems" }, "See every system"));
  return h("div", { class: "empty" }, h("h2", {}, `You don't follow the ${s.name} yet`),
    h("p", {}, `Follow it and Liner Notes reads its games from Wikidata in the background, the best known first, then their articles and credits.`),
    h("p", {}, busyButton({ class: "btn primary", type: "button" }, "Follow", async () => {
      await api("/api/follow", { system: id, on: true });
      toast(`Following the ${s.name}`);
      render({ quiet: true });
    })));
}

// A followed system's best-known games, as Discover's cards: for a system with none on your shelf.
async function bestKnown(sys) {
  const d = await api(`/api/missing?system=${encodeURIComponent(sys.id)}&sort=known&limit=60`).catch(() => null);
  const head = h("div", { class: "shelf-head" }, h("h2", {}, `Best known on the ${sys.name}`),
    h("span", { class: "sub" }, "By how many Wikipedias write about each game"),
    d && d.total > (d.games || []).length ? h("a", { class: "all", href: `${sysHref(sys.id)}/missing` }, `All ${d.total.toLocaleString()}`) : null);
  if (!d || !d.catalog) return h("section", { class: "shelf" }, head,
    h("p", { class: "muted" }, "Its list of games hasn't been read from Wikidata yet. It comes with the next reading in the background."));
  return h("section", { class: "shelf" }, head, h("div", { class: "grid one-system" }, d.games.map(wantCard)));
}

// Under a followed system's best-known games: those only the dump lists know there, a dozen by name.
// Hidden when there are none, as on a system whose dumps aren't read.
async function dumpOnlyShelf(sys) {
  const d = await api(`/api/dump_only?system=${encodeURIComponent(sys.id)}&limit=12`).catch(() => null);
  if (!d || !d.total) return null;
  return h("section", { class: "shelf" },
    h("div", { class: "shelf-head" }, h("h2", {}, "Known from the dump lists"),
      h("span", { class: "sub" }, `${sys.name} games Wikidata has no entry for yet`),
      h("a", { class: "all", href: `${sysHref(sys.id)}/dumps` }, `All ${d.total.toLocaleString()}`)),
    h("div", { class: "grid one-system" }, d.games.map(nameCard)));
}

// Every game only the dump lists know on one system, by name, those in a language you read first.
route(/^\/system\/([^/]+)\/dumps$/, async ([id]) => {
  const grid = h("div", { class: "grid one-system" });
  const count = h("span", { class: "muted" });
  const more = h("button", { class: "btn", style: "margin:20px auto 0;display:none" }, "Show more");
  const search = h("input", { class: "text", type: "search", placeholder: "Filter by name", "aria-label": "Filter by name" });
  const title = h("h1", { class: "page-title" }, "Known from the dump lists");
  const lede = h("p", { class: "lede" });
  let offset = 0, seq = 0, anew = true; // anew: a first page is owed until one arrives, whatever failed on the way
  async function load(reset) {
    const mine = ++seq;
    anew = anew || reset;
    offset = anew ? 0 : $$(".card", grid).length; // a game passed on has left the server's list too
    const d = await api(`/api/dump_only?system=${encodeURIComponent(id)}&q=${encodeURIComponent(search.value)}&offset=${offset}`);
    if (mine !== seq) return;
    reset = anew;
    anew = false;
    const name = d.system.name;
    title.textContent = `${name}: known from the dump lists`;
    lede.replaceChildren(`Games that came out on the ${name}, going by verified dumps of real copies, that Wikidata has no entry for yet. `,
      d.foreign === 1 ? "The one game in a language you don't read comes after the rest. "
        : d.foreign ? `The ${d.foreign.toLocaleString()} games in a language you don't read come after the rest. ` : "",
      h("a", { href: sysHref(id) }, "Back to the system"));
    if (reset) grid.replaceChildren();
    grid.append(...d.games.map(nameCard));
    offset += d.games.length;
    keepDrawn("dumps", offset, grid);
    count.textContent = plural(d.total, "game");
    more.style.display = offset < d.total ? "flex" : "none";
    if (!d.total) grid.replaceChildren(h("p", { class: "muted" }, search.value ? "No games match." : "The dump lists know no game here that Wikidata doesn't."));
  }
  let t;
  search.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => load(true).catch((e) => toast(e.message)), 250); });
  more.addEventListener("click", () => load(false).catch((e) => toast(e.message)));
  const before = drawnBefore("dumps");
  await load(true);
  while (offset < before && more.style.display !== "none") await load(false);
  return h("div", {}, title, lede, h("div", { class: "filters" }, search, h("span", { class: "spacer" }), count), grid, more);
});

route(/^\/all$/, async (_m, params) => {
  const all = await api("/api/systems");
  return browse({ title: "The library", sub: "Every game on your server.", every: true,
    notes: all.reduce((n, s) => n + s.notes, 0), params });
});

// The disks of one collection, which the shelf shows as one card.
route(/^\/collection\/([^/]+)\/(.+)$/, async ([system, name], params) => browse({ title: name, system, collection: name, params,
  sub: "A collection of disks, each with several programs on it. A disk that holds one game only is also listed on that game's page." }));

route(/^\/on-devices$/, async (_m, params) => {
  const devices = await api("/api/devices");
  const held = new Map(devices.flatMap((d) => d.systems.filter((x) => x.known).map((x) => [x.id, x.name])));
  return browse({ title: devices.length === 1 ? `On ${devices[0].name}` : "On your devices",
    held: [...held].sort((a, b) => a[1].localeCompare(b[1])),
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
  return h("div", {}, personFor(q), browse({ title: `Search: ${q}`, q, notes: all.reduce((n, s) => n + s.notes, 0), params }));
});

const STAMPS = [["infamous", "Infamous"], ["remake", "Remake"], ["port", "Port"], ["import", "Import"], ["cult", "Cult classic"]];

// Filter a list by wax stamp: any, one stamp, or the games with none.
function stampSelect(value) {
  return h("select", { "aria-label": "Stamp" }, h("option", { value: "" }, "Any stamp"),
    STAMPS.map(([v, l]) => h("option", { value: v, selected: v === value }, l)),
    h("option", { value: "none", selected: value === "none" }, "No stamp"));
}

const LETTERS = [..."ABCDEFGHIJKLMNOPQRSTUVWXYZ", "#"];

// A grid of games with filters: one system (with an A to Z index), the results of a search, what is on your
// devices (`held`, the systems there), or the games of some `years`, [first, last].
// The filters are kept in the address, so going back to the list finds it as it was.
function browse({ title, sub, system = "", q = "", notes: noteCount = 0, params, devices = null, held = [], every = false, collection = "", years = null, heading = "h1" }) {
  const own = !!(system || devices || every || years); // a list with its own filter box, not search results
  const searching = !own;
  const withNotes = noteCount > 0; // notes-based controls only once some game has them
  const state = { offset: 0, letter: system ? (params.get("letter") || "").toUpperCase().slice(0, 1) : "" };
  const grid = h("div", { class: system ? "grid one-system" : "grid" });
  const more = h("button", { class: "btn", style: "margin:26px auto 0;display:none" }, "Show more");
  const count = h("span", { class: "muted" });
  const search = own ? h("input", { class: "text", type: "search", placeholder: "Filter by name, maker or credit", "aria-label": "Filter by name, maker or credit", value: params.get("q") || "" }) : null;
  const decade = h("select", { "aria-label": "Decade", hidden: !!years }, h("option", { value: "" }, "Any decade"),
    [1950, 1960, 1970, 1980, 1990, 2000, 2010, 2020].map((d) => h("option", { value: d, selected: String(d) === params.get("decade") }, `${d}s`)));
  const sorts = [searching ? ["relevance", "Best match"] : null, years ? ["known", "Best known first"] : null,
    ["name", "By name"], years && years[0] === years[1] ? null : ["year", "By year"],
    ["added", "Recently added"], ["rank", "By rank"], withNotes ? ["notes", "Longest notes"] : null].filter(Boolean);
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
  const stampSel = stampSelect(params.get("stamp") || "");
  const devSel = devices && devices.length > 1 ? h("select", { "aria-label": "Device" }, h("option", { value: "all" }, "Any device"),
    devices.map((d) => h("option", { value: d.id, selected: String(d.id) === params.get("device") }, d.name))) : null;
  const sysSel = held.length > 1 ? h("select", { "aria-label": "System" }, h("option", { value: "" }, "Any system"),
    held.map(([id, name]) => h("option", { value: id, selected: id === params.get("system") }, name))) : null;
  const letters = system && !collection ? h("nav", { class: "letters", "aria-label": "Games by first letter" }) : null;
  const paintLetters = (have) => {
    const on = new Set(have);
    letters.replaceChildren(...["", ...LETTERS].map((l) => h("button", {
      type: "button", "aria-pressed": String(state.letter === l), disabled: !!l && !on.has(l) && state.letter !== l,
      "aria-label": l === "" ? "All letters" : l === "#" ? "Names starting with a number or symbol" : `Names starting with ${l}`,
      onclick: () => { state.letter = l; changed(); },
    }, l || "All")));
  };
  const text = () => (own ? search.value.trim() : q);
  const filtered = () => !!(decade.value || stampSel.value || state.letter || (devSel && devSel.value !== "all") || (sysSel && sysSel.value) || flags.some((f) => f.box.checked));
  const query = () => {
    const p = new URLSearchParams();
    if (text()) p.set("q", text());
    if (decade.value) p.set("decade", decade.value);
    if (stampSel.value) p.set("stamp", stampSel.value);
    if (sort.value !== defaultSort) p.set("sort", sort.value);
    for (const f of flags) if (f.box.checked) p.set(f.name, "1");
    if (state.letter) p.set("letter", state.letter);
    if (devSel && devSel.value !== "all") p.set("device", devSel.value);
    if (sysSel && sysSel.value) p.set("system", sysSel.value);
    return p;
  };
  let seq = 0, meant = "";
  const before = drawnBefore("games"); // going back to a list draws it as long as it was
  async function load(reset) {
    const mine = ++seq; // only the latest request may touch the grid
    if (reset) state.offset = 0;
    more.disabled = true;
    const p = query();
    if (system) p.set("system", system);
    if (collection) p.set("collection", collection);
    if (devices && !p.has("device")) p.set("device", "all");
    p.set("sort", sort.value);
    p.set("offset", state.offset);
    p.set("limit", Math.min(500, Math.max(120, drawing ? before - state.offset : 0)));
    if (years) { p.set("year", years[0]); p.set("to", years[1]); }
    if (reset && letters) p.set("letters", "1");
    let d;
    try { d = await api("/api/games?" + p); }
    catch (e) {
      if (mine !== seq) return;
      if (reset) {
        more.style.display = "none";
        count.textContent = "";
      }
      throw e;
    } finally { if (mine === seq) more.disabled = false; }
    if (mine !== seq) return;
    if (reset) grid.replaceChildren();
    if (d.letters) paintLetters(d.letters);
    grid.append(...d.games.map(card));
    state.offset += d.games.length;
    meant = d.meant || "";
    keepDrawn("games", state.offset, grid);
    count.textContent = plural(d.total, collection ? "disk" : "game");
    more.style.display = state.offset < d.total ? "flex" : "none";
    if (!d.total) grid.replaceChildren(nothing());
  }
  // An empty result says what to try next rather than only "no".
  function nothing() {
    const t = text();
    const steps = [];
    if (meant) steps.push(own ? h("button", { class: "btn primary", onclick: () => { search.value = meant; changed(); } }, `Did you mean ${meant}?`)
      : h("a", { class: "btn primary", href: searchHref(meant) }, `Did you mean ${meant}?`));
    if (filtered()) steps.push(h("button", { class: "btn", onclick: () => {
      decade.value = ""; stampSel.value = ""; state.letter = "";
      if (devSel) devSel.value = "all";
      if (sysSel) sysSel.value = "";
      for (const f of flags) f.box.checked = false;
      changed();
    } }, "Clear the filters"));
    if (system && t) steps.push(h("a", { class: "btn", href: `#/search?q=${encodeURIComponent(t)}` }, "Search every system"));
    if (t) steps.push(h("a", { class: meant ? "btn" : "btn primary", href: `#/requests?${new URLSearchParams(system ? { title: t, system } : { title: t })}` }, `Request ${t}`));
    if (t) steps.push(h("a", { class: "btn ghost", href: `https://www.wikidata.org/w/index.php?search=${encodeURIComponent(t)}`, target: "_blank", rel: "noopener noreferrer" }, "Find it on Wikidata", svg(ICON.ext)));
    if (devices && !t && !filtered()) {
      return h("div", { class: "empty", style: "grid-column:1/-1" },
        h("h2", {}, "Nothing from your library is on a device yet"),
        h("p", {}, "Send a game from its page, or have Liner Notes look at what a device already holds."),
        h("div", { class: "row next" }, h("a", { class: "btn", href: "#/devices" }, "Devices")));
    }
    return h("div", { class: "empty", style: "grid-column:1/-1" },
      h("h2", {}, t ? `Nothing in the library matches “${t}”` : "No games match"),
      h("p", {}, filtered() ? "The filters may be hiding it." : meant ? "Nothing here is spelled that way." : t ? "It may be under another name, or not in the library yet." : "Try fewer filters."),
      steps.length ? h("div", { class: "row next" }, steps) : null);
  }
  function changed() {
    if (!grid.isConnected) return; // the reader left within the wait after a key
    const p = query();
    const path = collection ? collectionHref(system, collection).slice(1) : system ? `/system/${encodeURIComponent(system)}` : devices ? "/on-devices" : every ? "/all" : years ? `/year/${yearSpan(...years)}` : "/search";
    history.replaceState(history.state, "", `#${path}${p.toString() ? "?" + p : ""}`);
    load(true).catch((e) => grid.replaceChildren(failed(e)));
  }
  let t;
  if (search) search.addEventListener("input", () => { clearTimeout(t); t = setTimeout(changed, 250); });
  for (const el of [decade, stampSel, sort, devSel, sysSel, ...flags.map((f) => f.box)].filter(Boolean)) el.addEventListener("change", changed);
  more.addEventListener("click", () => { if (!more.disabled) load(false).catch((e) => toast(e.message)); });
  (async () => { await load(true); while (drawing && state.offset < before && more.style.display !== "none") await load(false); })()
    .catch((e) => grid.replaceChildren(failed(e)));
  return h("div", {},
    h(heading, { class: "page-title" }, title),
    sub ? h("p", { class: "lede" }, sub) : null,
    collection ? h("p", { style: "margin:-6px 0 16px" }, h("a", { class: "chip", href: sysHref(system) }, "Back to the system")) : null,
    system && !collection ? h("p", { style: `margin:${sub ? "-6px" : "12px"} 0 16px` }, h("a", { class: "chip", href: `#/system/${encodeURIComponent(system)}/missing` }, "Games you don't have")) : null,
    h("div", { class: "filters" }, search, devSel, sysSel, decade, stampSel, sort, flags.map((f) => f.el), h("span", { class: "spacer" }), count),
    letters, grid, more, searching && q.trim() ? knownSection(q) : null);
}

// -- timeline -------------------------------------------------------------------------------------
const yearSpan = (from, to) => (from === to ? String(from) : `${from}-${to}`);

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
  const decades = [...new Set(d.years.map((y) => Math.floor(y.year / 10) * 10))];
  const list = h("div", {});
  const observer = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      observer.unobserve(e.target);
      const { from, to } = e.target.dataset;
      const y = from === to ? from : `${from}-${to}`;
      const strip = $(".strip", e.target);
      api(`/api/year?year=${from}&best=18${to !== from ? `&to=${to}` : ""}`).then((r) => {
        strip.replaceChildren(...r.games.map((g) => (g.key ? card(g) : wantCard(g))));
        if (r.total > r.games.length) strip.append(h("a", { class: "btn small more", href: `#/year/${y}` }, `All ${r.total.toLocaleString()}`));
      }).catch((err) => strip.replaceChildren(h("p", { class: "muted" }, `Could not load ${y}: ${err.message}`)));
    }
  }, { rootMargin: "400px" });
  // A year comes to rest under the top bar and the decades, which stay in sight.
  const jump = (el) => {
    const bars = $(".topbar").offsetHeight + $(".decades").offsetHeight;
    window.scrollTo({ top: window.scrollY + el.getBoundingClientRect().top - bars, behavior: smooth() });
  };
  for (const r of rows) {
    const launched = d.launches.filter((l) => l.year >= r.from && l.year <= r.to)
      .map((l) => (r.from === r.to ? `${l.name} launches` : `${l.name} launches in ${l.year}`));
    // A year of its own gets its headline and story (years.py) and the machines on sale that year.
    const told = r.from === r.to ? (d.stories || {})[r.from] : null;
    const ribbon = r.from === r.to ? machineRibbon((d.machines || []).filter((m) => m.start <= r.from && r.from <= m.end), r.from) : null;
    const row = h("section", { class: `year${told ? " told" : ""}`, id: `y${r.from}`, "data-from": r.from, "data-to": r.to },
      h("div", {},
        h("a", { class: r.from === r.to ? "n" : "n range", href: `#/year/${yearSpan(r.from, r.to)}`, style: "text-decoration:none" }, yearSpan(r.from, r.to)),
        h("div", { class: "c" }, `${plural(r.games, "game")}${r.notes ? `, ${r.notes} with notes` : ""}`),
        told ? h("div", { class: "year-told" }, h("h3", {}, h("a", { href: `#/year/${r.from}` }, told.headline)),
          told.story ? h("p", {}, told.story) : null) : null,
        launched.length && !ribbon ? h("div", { class: "launch" }, launched.join(". ")) : null),
      h("div", { class: "year-right" }, ribbon,
        h("div", { class: "strip" }, h("div", { class: "skeleton", style: "width:112px;aspect-ratio:3/4" }))));
    list.append(row);
    observer.observe(row);
  }
  return h("div", {},
    h("h1", { class: "page-title" }, "Timeline"),
    h("p", { class: "lede" }, MODE.library ? "The library year by year, by first release: what happened, the machines on sale (lit the year they launched) and your best-known games."
      : "The systems you follow year by year, by first release: what happened, the machines on sale (lit the year they launched) and the best-known games."),
    h("div", { class: "decades" }, decades.map((dd) => h("button", { class: "chip", onclick: () => {
      const first = rows.find((r) => r.to >= dd);
      if (first) jump(document.getElementById(`y${first.from}`));
    } }, `${dd}s`))),
    d.years.length ? list : h("div", { class: "empty" }, "No release years yet. They come from gamelist.xml files and from Wikidata."));
});

route(/^\/year\/(\d{4})(?:-(\d{4}))?$/, async ([y, to], params) => {
  const from = +y, last = Math.max(from, +(to || y)), span = yearSpan(from, last);
  // With a library, a list to filter; while exploring, the best-known games of the systems you follow.
  const [d, r] = await Promise.all([api(`/api/year?year=${from}&to=${last}${MODE.library ? "&best=1" : ""}`),
    from === last ? api(`/api/year_review?year=${y}`).catch(() => null) : null]);
  const told = r && (r.headline || r.calendar.length || r.best.length) ? yearReview(r, d.total) : null;
  const sub = `${plural(d.total, "game")} first released ${from === last ? `in ${y}` : `from ${from} to ${last}`}.`;
  if (!d.total) return h("div", { class: "year-page" }, told, told ? null : h("h1", { class: "page-title" }, span), h("p", { class: "lede" }, sub));
  const games = MODE.library ? browse({ title: told ? `All ${d.total.toLocaleString()}` : span, sub, years: [from, last], params, heading: told ? "h2" : "h1" })
    : [told ? h("h2", { class: "page-title" }, `All ${d.total.toLocaleString()}`) : h("h1", { class: "page-title" }, span), h("p", { class: "lede" }, sub),
      h("div", { class: "grid" }, d.games.map((g) => (g.key ? card(g) : wantCard(g))))];
  return h("div", { class: "year-page" }, told, games);
});

// -- history on more pages --------------------------------------------------------------------------
// The Timeline's year stories and a year's review (years.py), Where it fits on a game's page and the
// person a search names (fits.py). Each loads beside its page and leaves the page as it was when it
// has nothing to say.

// The machines on sale in a year, as small pills in their makers' colours; the year's new ones lit.
function machineRibbon(on, year, label = null) {
  if (!on.length) return null;
  return h("div", { class: "ribbon" }, label ? h("small", {}, label) : null,
    on.map((m) => { const [c1, c2] = makerColours(m.maker);
      return h("a", { class: `mp${m.start === year ? " new" : ""}`, href: sysHref(m.system), title: m.name, style: `--c1:${c1};--c2:${c2}` }, m.short); }));
}

// A year's calendar: its months along the top and each event hung from its day, in up to three rows
// so neighbours don't overlap. An event shows its game's cover, or its machine.
function yearCalendar(r) {
  const rows = [], GAP = 17; // percent of the year an event needs to itself in a row
  const placed = r.calendar.map((e) => {
    const x = (100 * (e.month - 1 + ((e.day || 15) - 0.5) / 31)) / 12;
    let row = rows.findIndex((last) => x - last >= GAP);
    if (row < 0) row = rows.length < 3 ? rows.length : rows.indexOf(Math.min(...rows));
    rows[row] = x;
    return { e, x, row };
  });
  return h("div", { class: "cal" },
    h("div", { class: "cal-months" }, ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].map((m) => h("span", {}, m))),
    h("div", { class: "cal-events", style: `height:${Math.max(1, rows.length) * 196}px` }, placed.map(({ e, x, row }) => {
      const c = e.card, m = e.machine ? r.machines[e.machine] : null;
      const src = c ? cardCover(c) : "";
      const href = c ? cardHref(c) : m ? sysHref(m.system) : null;
      const [c1, c2] = makerColours(m ? m.maker : "");
      return markAdultMedia(h(href ? "a" : "div", { class: "cal-ev", href, title: `${e.when}: ${e.text}`,
        style: `--x:${x.toFixed(1)}%;top:${row * 196}px;--stem:${row * 196 + 18}px` },
        src ? h("img", { src, alt: "", loading: "lazy", decoding: "async" })
          : m ? h("span", { class: "cal-mt", style: `--c1:${c1};--c2:${c2}` }, m.short) : h("span", { class: "cal-dot" }),
        h("b", {}, c ? c.name : m ? m.name : e.when), h("span", { class: "cal-text" }, `${e.when}: ${e.text}`)), c, { pill: false });
    })));
}

// The top of a year's page: the year's story beside its calendar, then its best-known games.
function yearReview(r, games) {
  const names = (ids) => andList(ids.map((s) => r.machines[s].name));
  const specs = [[yours("Your shelf", "Best known"), plural(games, "game")], r.launched.length ? ["Launched", names(r.launched)] : null,
    r.retired.length ? ["Made last", names(r.retired)] : null, ["On sale", plural(r.alive.length, "machine") + yours(" of yours", " you follow")]].filter(Boolean);
  const glow = [...r.best, ...r.calendar.map((e) => e.card).filter(Boolean)].map(cardCover).find(Boolean);
  return [h("section", { class: "story-band year-band", "aria-label": `${r.year} in review`, style: glow ? `--glow:url("${glow}")` : null },
    h("div", { class: "feature-glow", "aria-hidden": "true" }),
    h("div", { class: "feature-text" },
      h("div", { class: "feature-kicker" }, h("span", {}, String(r.year)), " The year in review"),
      h("h1", { class: "feature-title" }, r.headline || String(r.year)),
      r.story || r.lead ? h("p", { class: "feature-story" }, r.story || r.lead) : null,
      h("dl", { class: "story-spec" }, specs.map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v)))),
      h("div", { class: "feature-actions" },
        r.article ? h("a", { class: "btn primary", href: `https://en.wikipedia.org/wiki/${encodeURIComponent(r.article.replace(/ /g, "_"))}`, target: "_blank", rel: "noopener" },
          svg(ICON.ext), h("span", {}, `"${r.article}"`)) : null,
        h("a", { class: "btn ghost", href: `#/year/${r.year - 1}` }, `‹ ${r.year - 1}`),
        h("a", { class: "btn ghost", href: `#/year/${r.year + 1}` }, `${r.year + 1} ›`))),
    h("div", { class: "story-media year-media" }, r.calendar.length ? yearCalendar(r) : null,
      machineRibbon(r.alive.map((s) => ({ ...r.machines[s], start: r.launched.includes(s) ? r.year : 0 })), r.year, "On sale"))),
  r.best.length ? shelf("Most written about", r.best, { sub: "The year's best-known games on your systems, by how many Wikipedias write about them",
    make: (g) => storyCard(g) }) : null].filter(Boolean);
}

// Where it fits: a game's series, people, cartridge part and machine, one tile each.
const ROLE_VERB = { Composer: "scored", Director: "directed", Designer: "designed", Producer: "produced", Programmer: "programmed" };
const initials = (name) => name.split(/\s+/).filter(Boolean).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
function fitTile(kicker, sub, title, ...kids) {
  return h("div", { class: "fit-tile" }, h("div", { class: "feature-kicker" }, h("span", {}, kicker), " ", sub || ""),
    h("h3", {}, title), ...kids);
}
// What goes beside the article on a wide window: how the game was made and its covers, and Where it fits
// when that is one tile or there is no article. Taken away when there turns out to be nothing, so the
// article can have the room.
function besideNotes(key, fit, g = null) {
  const parts = [behindGame(key), coversAround(key, g)];
  const el = h("div", { class: "beside" }, parts);
  Promise.all([fit, ...parts].map((x) => x.ready)).then(() => {
    const game = el.parentElement;
    if (fit.querySelectorAll(".fit-tile").length === 1 || (game && !game.querySelector(".notes"))) el.prepend(fit);
    if (![...el.children].some((x) => x.children.length)) el.remove();
  });
  return el;
}
function whereItFits(key) {
  const el = h("section", { class: "fit", "aria-label": "Where it fits" });
  el.ready = api(`/api/fit?key=${encodeURIComponent(key)}`).then((f) => {
    const tiles = [];
    if (f.series) {
      const s = f.series, n = s.games.length;
      tiles.push(fitTile("In the series", s.name, `${Cap(ORDINAL[s.at + 1] || `number ${s.at + 1}`)} of ${countWord(n)}${s.owned > 1 ? `, ${countWord(s.owned)} on your shelf` : ""}`,
        h("div", { class: "fit-chain" }, s.games.map((g, i) => [i ? h("i", { class: "story-link", "aria-hidden": "true" }) : null, storyCard(g, i === s.at)]))));
    }
    if (f.people) {
      const top = f.people[0];
      tiles.push(fitTile("The people", plural(f.people.length, "credit"),
        top.games > 1 ? `Its ${top.role.toLowerCase()} ${ROLE_VERB[top.role] || "made"} ${countWord(top.games)} of your games` : "Who made it",
        h("ul", { class: "fit-people" }, f.people.map((p) => h("li", {}, h("i", { "aria-hidden": "true" }, initials(p.name)),
          h("div", {}, h("a", { href: `#/search?q=${encodeURIComponent(p.name)}` }, p.name),
            h("span", {}, [p.role, p.games > 1 ? `${plural(p.games, "game")} of yours` : null,
              p.best ? `also ${p.best}` : null].filter(Boolean).join(" · "))))))));
    }
    if (f.chip) {
      const c = f.chip, short = f.machine ? f.machine.short : "";
      const what = c.kind === "battery" ? "a battery to keep its saves" : c.kind === "mapper" ? `the ${c.name} mapper` : `${aWord(c.name)} ${c.name}`;
      tiles.push(fitTile(c.kind === "chip" ? "On the same chip" : "Inside the cartridge", c.name,
        c.count > 1 ? `One of ${c.count.toLocaleString()} ${short} carts of yours with ${what}` : `Your only ${short} cart with ${what}`,
        h("div", { class: "fit-board" }, h("div", { class: "ic" }, c.name),
          c.examples.length ? h("div", { class: "fit-others" }, c.examples.map((x) => h("span", {}, x)),
            c.count - 1 > c.examples.length ? h("a", { href: sysHref(c.system) }, `+${(c.count - 1 - c.examples.length).toLocaleString()} more`) : null) : null)));
    }
    if (f.machine) {
      const m = f.machine, life = m.life || [];
      const peak = Math.max(1, ...life.map((y) => y.games)), nth = m.year ? m.year - m.start + 1 : 0;
      tiles.push(fitTile("Its machine", m.name,
        nth >= 1 && m.year <= m.end ? `Year ${numberWord(nth)} of the ${m.short}'s life` : `On the ${m.name}`,
        life.length > 1 ? h("a", { class: "fit-life", href: sysHref(m.system), "aria-label": `The ${m.name}'s games by year` },
          life.map((y, i) => h("div", { class: y.year === m.year ? "on" : "", style: `height:${((100 * y.games) / peak).toFixed(0)}%`, title: `${y.year}: ${plural(y.games, "game")}` },
            y.year === m.year || life.length <= 12 || ((i === 0 || i === life.length - 1) && Math.abs(y.year - m.year) > 2)
              ? h("span", {}, `'${String(y.year).slice(2)}`) : null))) : null,
        h("p", {}, [m.end > m.start ? `${m.start} to ${m.end}` : m.start, m.cpu, m.sold ? `${millions(m.sold)} sold` : null].filter(Boolean).join(" · "))));
    }
    if (!tiles.length) return;
    el.replaceChildren(h("div", { class: "fit-head" }, h("h2", { class: "sec" }, "Where it fits"),
      h("span", {}, "What Liner Notes already knows, one step out from this game")), h("div", { class: "fit-tiles" }, tiles));
  }).catch(() => {});
  return el;
}

// Behind the game: how it was made, its art and its music, each opening a section of the article
// below (making.py). Quotes are Wikipedia's, signed as such.
function behindQuote(sec) {
  const go = sec.at != null ? () => { const el = document.getElementById(`s${sec.at}`); if (el) el.scrollIntoView({ behavior: smooth() }); } : null;
  return [h("blockquote", { class: "behind-quote" }, h("p", {}, sec.quote)),
    h("div", { class: "behind-from" }, "From Wikipedia's article",
      go ? h("button", { class: "btn small ghost", type: "button", onclick: go }, `Read all of ${sec.title}`) : null)];
}
// Around the world: the covers a game had in Japan, North America and Europe side by side, when
// they differ (boxart.regions). A cover libretro cannot give is left out; one left alone, the band goes.
const REGION_NAME = { Japan: "Japan", USA: "North America", Europe: "Europe" };
function coversAround(key, g = null) {
  const el = h("section", { class: "around", "aria-label": "Around the world" });
  el.ready = api(`/api/covers?key=${encodeURIComponent(key)}`).then((c) => {
    if ((c.regions || []).length < 2) return;
    const row = h("div", { class: "around-row" });
    const drop = (fig) => { fig.remove(); if (row.children.length < 2) el.replaceChildren(); };
    for (const r of c.regions) {
      const fig = markAdultMedia(h("figure", { class: "around-cover", onclick: () => { if (isAdultBlurred(g)) revealAdult(g); } }), g, { pill: false });
      fig.append(h("img", { src: r.url, alt: `${REGION_NAME[r.region] || r.region} cover`, loading: "lazy", decoding: "async",
        onerror: () => drop(fig) }), h("figcaption", {}, h("b", {}, REGION_NAME[r.region] || r.region), h("small", {}, r.title)));
      row.append(fig);
    }
    el.replaceChildren(h("div", { class: "feature-kicker" }, h("span", {}, "Around the world"), " its covers in each region"), row);
  }).catch(() => {});
  return el;
}
function behindGame(key) {
  const el = h("section", { class: "behind", "aria-label": "Behind the game" });
  el.ready = api(`/api/behind?key=${encodeURIComponent(key)}`).then((b) => {
    const cards = [];
    if (b.making) {
      const m = b.making;
      cards.push(h("div", { class: "behind-card making" },
        h("div", { class: "feature-kicker" }, h("span", {}, "The making of"), " ", m.title || ""),
        m.quote ? behindQuote(m) : null,
        m.works.map((w) => h("div", { class: "behind-works" }, h("small", {}, w.label),
          h("div", { class: "behind-row" }, w.games.map((g) => storyCard(g))))),
        (m.techniques || []).length ? h("div", { class: "behind-works" }, h("small", {}, "Techniques its article names"),
          h("div", { class: "behind-tech" }, m.techniques.map((t) => h("a", { class: "chip", href: `#/search?q=${encodeURIComponent(t.name)}` }, t.name)))) : null,
        (m.engines || []).length ? h("div", { class: "behind-works" }, h("small", {}, "Built with"),
          h("div", { class: "behind-tech" }, m.engines.map((e) => h("a", { class: "chip", href: `#/search?q=${encodeURIComponent(e.name)}` }, e.name)))) : null));
    }
    if (b.art) cards.push(h("div", { class: "behind-card art" },
      h("div", { class: "feature-kicker" }, h("span", {}, "Its art"), " ", b.art.title), behindQuote(b.art)));
    if (b.music) {
      const mu = b.music;
      cards.push(h("div", { class: "behind-card music" },
        h("div", { class: "feature-kicker" }, h("span", {}, "The music"), " ", mu.title || ""),
        mu.composers.length ? h("ul", { class: "fit-people" }, mu.composers.map((p) => h("li", {}, h("i", { "aria-hidden": "true" }, initials(p.name)),
          h("div", {}, h("a", { href: `#/search?q=${encodeURIComponent(p.name)}` }, p.name),
            h("span", {}, p.games > 1 ? `Scored ${countWord(p.games)} of your games` : "Composer"))))) : null,
        mu.chip ? h("a", { class: "behind-chip", href: sysHref(mu.chip.system) }, mu.chip.name ? h("span", { class: "ic" }, mu.chip.name) : null,
          h("span", {}, mu.chip.line)) : null,
        mu.quote ? behindQuote(mu) : null));
    }
    if (!cards.length) return;
    el.replaceChildren(h("div", { class: "fit-head" }, h("h2", { class: "sec" }, "Behind the game"),
      h("span", {}, "How it was made and how it sounds, from its article and credits")), h("div", { class: "behind-cards" }, cards));
  }).catch(() => {});
  return el;
}

// An engine's lines, and how many games Wikipedia lists for it when that is more than yours.
function engineText(it) {
  return it.known && it.known > it.count ? `${it.text} Wikipedia lists ${it.known.toLocaleString()} games built with it.` : it.text;
}

// A studio's years as its item gives them: "1985 to 2003", "since 1969", or "".
function studioYears(it) {
  return it.founded && it.closed ? `${it.founded} to ${it.closed}` : it.founded ? `since ${it.founded}` : it.closed ? `until ${it.closed}` : "";
}
// The studios it grew out of, became or belonged to, as chips (those with games of yours open their
// own card), then where its people went.
function studioLinks(p) {
  const chips = (p.links || []).map((l) => h(l.count >= 3 ? "a" : "span", { class: "chip", href: l.count >= 3 ? `#/search?q=${encodeURIComponent(l.name)}` : null },
    h("small", {}, l.role), " ", l.name));
  const moves = (p.moves || []).map((m) => h("li", {}, h("a", { href: `#/search?q=${encodeURIComponent(m.name)}` }, m.name),
    ` went on to ${m.to_name}`, m.year ? ` (${m.year})` : ""));
  return [chips.length ? h("div", { class: "studio-links" }, chips) : null,
    moves.length ? h("div", { class: "studio-moves" }, h("small", {}, "Where its people went"), h("ul", {}, moves)) : null];
}

// The person a search names: who they are, then their games on your shelf along a line from the
// first to the last. An engineer gets The engineers' band for them.
function personCard(p) {
  if (p.kind === "engineer") {
    return storyBand({ id: "engineers", items: [{ ...p, games: p.machines.reduce((n, m) => n + (m.mine ? m.games : 0), 0) }] }, MACHINE_STORY);
  }
  const tech = p.kind === "technique", engine = p.kind === "engine", studio = p.kind === "studio";
  const games = p.games, n = Math.min(games.length, 9);
  const shown = Array.from({ length: n }, (_, i) => games[Math.round((i * (games.length - 1)) / Math.max(1, n - 1))]);
  const verb = tech || engine ? "" : studio ? "made" : ROLE_VERB[p.role] || "made";
  const kicker = tech ? "How they did it" : engine ? "Built with" : studio ? "Studio" : p.role;
  const title = tech ? `${Cap(countWord(p.count))} of your games used ${p.name}`
    : engine ? `${Cap(countWord(p.count))} of your games were built with ${p.name}` : `${p.name} ${verb} ${countWord(p.count)} of your games`;
  const story = tech ? p.text : engine ? engineText(p) : studio ? p.text || `${Cap(countWord(p.count))} of your games name ${p.name} as their developer.`
    : p.lead || (p.reading ? "Reading about them…" : `${Cap(countWord(p.count))} of your games credit ${p.name}.`);
  const line = h("div", { class: "person-line" }, h("i", { class: "person-axis", "aria-hidden": "true" }),
    [...new Set(shown)].map((g, i, all) => markAdultMedia(h("a", { class: `person-game ${i % 2 ? "lo" : "hi"}`, href: cardHref(g) || null,
      style: `--x:${(all.length > 1 ? (100 * i) / (all.length - 1) : 50).toFixed(1)}%` },
      h("em", {}, g.year || ""), cardCover(g) ? h("img", { src: cardCover(g), alt: "", loading: "lazy", decoding: "async" }) : h("span", { class: "bare-cover" }, g.name),
      h("b", {}, g.name)), g, { pill: false })));
  return h("section", { class: "story-band person-band", "aria-label": p.name },
    h("div", { class: "feature-glow", "aria-hidden": "true" }),
    h("div", { class: "feature-text" }, h("div", { class: "monogram", "aria-hidden": "true" }, initials(p.name)),
      h("div", { class: "feature-kicker" }, h("span", {}, kicker), " ", engine ? `${p.maker}, ${p.year}` : studio ? studioYears(p) : p.first && p.last && p.last > p.first ? `${p.first} to ${p.last}` : p.first || ""),
      h("h2", { class: "feature-title" }, title),
      h("p", { class: "feature-story" }, story),
      studio ? studioLinks(p) : null,
      p.title ? h("div", { class: "feature-actions" }, h("a", { class: "btn ghost", href: `https://en.wikipedia.org/wiki/${encodeURIComponent(p.title.replace(/ /g, "_"))}`, target: "_blank", rel: "noopener" },
        svg(ICON.ext), h("span", {}, "Wikipedia"))) : null),
    h("div", { class: "story-media" }, line));
}
function personFor(q) {
  const el = h("div", { class: "person-slot" });
  const load = (again) => api(`/api/person?q=${encodeURIComponent(q)}`).then((p) => {
    if (!p || !p.name) return;
    el.replaceChildren(personCard(p));
    if (p.reading && again) setTimeout(() => { if (el.isConnected) load(again - 1); }, 6000);
  }).catch(() => {});
  load(3);
  return el;
}

// -- game ------------------------------------------------------------------------------------------
// The page opens like an album: title and actions on top, then the box and the game's screen side by side.
route(/^\/game\/(.+)$/, async ([key]) => {
  const [g, jobs] = await Promise.all([
    api(`/api/game?key=${encodeURIComponent(key)}`),
    api("/api/jobs").catch(() => null),
  ]);
  // The cover's shape decides the layout and its colour tints the header. Only a game that has one
  // asks for it (no 404 for the rest), and a slow one still shows, as a portrait box with no tint.
  // Opening a game whose history is missing or stale asks for it now; a quick poll
  // sees the read end, and pollJobs then refreshes this page in place.
  shownQid = { key: g.key, qid: g.match.qid };
  if (g.adult_content) ADULT_MODE = g.adult_content;
  if (isAdultHidden(g)) {
    document.title = "Adult game · Liner Notes";
    return adultGate(g);
  }
  if (g.fetching) pollJobs(true);
  const cover = g.cover ? await loadImage(media(g), 4000) : null;
  document.title = `${g.name} · Liner Notes`;
  // Pictures fetched from libretro-thumbnails fill only what the library lacks; they arrive while the page
  // is open, each over its sleeve, and are never waited for.
  const fill = g.fill || [];
  const fetchedBox = !g.cover && fill.includes("box");
  const shown = !!g.cover || fetchedBox;
  // A landscape "cover" (a Spectrum loading screen, a scan of a wide box) is a screen, not a poster.
  const wide = !!(cover && cover.naturalWidth > cover.naturalHeight);
  const frames = [];
  if (wide) frames.push({ src: media(g), label: "Cover" });
  // Shot 0 is usually the title screen, so with two or more the stage opens on the second.
  const lead = g.shots >= 2 ? 1 : 0;
  for (let i = 0; i < g.shots; i++) frames.push({ src: media(g, i), label: `Screenshot ${i + 1}` });
  // Then Picture Disc's takes for this very file (title screen, then gameplay, each by rank), then
  // libretro-thumbnails' for a slot neither fills.
  const takes = g.frames || [];
  for (const f of takes) frames.push({ src: media(g, `pd-${f.take}`), label: f.kind === "title" ? "Title screen" : "In the game", snap: f.kind === "snap" });
  if (!g.shots) for (const [kind, label] of [["title", "Title screen"], ["snap", "In the game"]]) {
    if (fill.includes(kind)) frames.push({ src: media(g, kind), label, fetched: true });
  }
  // A lone shot is often a menu (Joe Blade IV asks for a joystick); a loading screen says more.
  // Picture Disc's and fetched ones open on the gameplay.
  const firstSnap = frames.findIndex((f) => f.snap);
  const start = g.shots >= 2 ? lead + (wide ? 1 : 0) : !g.shots && firstSnap >= 0 ? firstSnap
    : frames.length && frames[0].fetched ? frames.length - 1 : 0;

  const top = h("section", { class: "game-top" });
  const setTint = (img) => { const hue = img ? tint(img) : null; if (hue) top.style.setProperty("--tint", hue); };
  setTint(cover);

  const devs = [g.developer, g.publisher && g.publisher !== g.developer ? g.publisher : null].filter(Boolean).join(" / ");
  const meta = h("div", { class: "game-meta" }, h("div", {},
    h("span", {}, h("a", { href: `#/system/${encodeURIComponent(g.system)}` }, g.system_name)),
    g.released ? h("span", {}, fmtDate(g.released)) : g.year ? h("span", {}, g.year) : g.dumps && g.dumps.year ? h("span", {}, g.dumps.year) : null,
    devs ? h("span", {}, devs) : null,
    g.genre ? h("span", {}, g.genre) : null,
    g.players ? h("span", {}, `${g.players} player${g.players === "1" ? "" : "s"}`) : null));
  // Wikidata's name only when it says something the title doesn't.
  const known = g.match.label && !sameName(g.match.label, g.name)
    ? h("div", { class: "wd" }, `Known to Wikidata as ${g.match.label}.`) : null;
  const onChips = deviceChips(g);
  const mini = shown && !wide ? h("img", { class: "mini", src: media(g), alt: "" }) : null;
  const miniWrap = mini && isAdultBlurred(g)
    ? markAdultMedia(h("span", { class: "adult-mini-wrap", onclick: () => revealAdult(g) }, mini), g, { pill: false })
    : mini;
  const titleBand = h("div", { class: "game-title" + (miniWrap ? "" : " no-mini") }, miniWrap,
    h("div", { class: "copy" }, h("h1", {}, g.name), meta, known, alsoLine(g), collectionLine(g), piecesLine(g), compilationLine(g), standing(g)),
    h("div", { class: "actions" }, sendMenu(g), adultToggle(g), ...onChips));
  if (mini) mini.addEventListener("error", () => { (miniWrap || mini).remove(); titleBand.classList.add("no-mini"); });
  top.append(h("div", { class: "game-band" }, titleBand,
    spread(g, g.cover && !wide ? "library" : fetchedBox ? "fetched" : null, frames, start, setTint),
    frames.length ? carousel(g, [frames[start], ...frames.filter((f, i) => i !== start)]) : null));

  const people = g.facts.filter((f) => f.group === "people");
  const companies = g.facts.filter((f) => f.group === "companies");
  const work = g.facts.filter((f) => f.group === "work");
  const credits = [...companies, ...people];
  const about = g.description ? [h("h2", { class: "sec" }, "About the game"), h("div", { class: "box-copy" }, g.description)] : [];
  const notes = h("div", { class: "notes" });
  const chapters = h("div", { class: "notes chapters" }); // the article after its opening
  const side = h("aside", { class: "side" });
  const panel = (title, ...kids) => h("div", { class: "panel" }, h("h3", {}, title), ...kids);
  const kind = g.article ? "article" : g.facts.length ? "facts" : "plain";
  const reading = readingCard(g);

  if (kind === "article") {
    notes.append(...article(g, chapters));
    if (g.description) chapters.append(h("h2", { class: "sec", style: "margin-top:34px" }, "About the game"), h("div", { class: "box-copy" }, g.description));
    if (credits.length) side.append(panel("Credits", factList(credits, creditLink), fromWikidata(g.match.qid)));
  } else if (kind === "facts") {
    const why = historyNote(g, historyJob(jobs));
    notes.append(factsSummary(g), reading || (why ? h("p", { class: "note history" }, why) : ""), ...about);
    if (credits.length) notes.append(h("section", { class: "credits" }, h("h2", { class: "sec" }, "Credits"), factList(credits, creditLink), fromWikidata(g.match.qid)));
  } else {
    notes.append(...[reading, ...about].filter(Boolean));
    const details = [["Released", g.released ? fmtDate(g.released) : g.year], ["Developer", g.developer],
      ["Publisher", g.publisher], ["Genre", g.genre], ["Players", g.players]].filter(([, v]) => v);
    if (details.length) side.append(panel("Details", h("dl", { class: "facts" },
      details.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])), sourceLine("From your library's gamelist.")));
  }
  if (g.old_credits) side.prepend(oldCreditsPanel(g.old_credits));
  if (g.releases.length) side.append(releasesPanel(g.releases, fromWikidata(g.match.qid)));
  side.append(...dumpPanels(g));
  side.append(panel("What it needs", needsPanel(g)));
  if (g.rank) side.append(panel("Stamp", stampChooser(g)));
  if (work.length) side.append(panel("The work", factList(work, workLink), fromWikidata(g.match.qid)));
  if (g.links.length) side.append(furtherReading(g.links));
  if (g.transfers.length) side.append(panel("Sent to devices",
    g.transfers.map((t) => h("div", { class: "release" }, h("span", {}, t.device), h("span", { class: `state ${t.state}` }, t.state)))));

  const fit = whereItFits(g.key);
  return h("div", { class: "game" }, top, fit, besideNotes(g.key, fit, g),
    h("div", { class: "game-body" + (kind === "plain" && !reading ? " solo" : "") }, notes.children.length ? notes : null, chapters.children.length ? chapters : null, side),
    goFurther(g), gameFoot(g, kind === "plain" ? historyNote(g, historyJob(jobs)) : null));
});

// Credits in the gamelist that may be Liner Notes' own, written for a match since found wrong
// (gamelists.find_old_credits): the owner takes them out or keeps them.
const OLD_TAGS = { developer: "developer", publisher: "publisher", genre: "genre", releasedate: "release date" };
const oldText = (tag, text) => tag === "releasedate" ? fmtDate(`${text.slice(0, 4)}-${text.slice(4, 6)}-${text.slice(6, 8)}`) : text;
const oldWhat = (c) => {
  const tags = Object.keys(c.tags).map((t) => OLD_TAGS[t] || t);
  return tags.length > 1 ? `${tags.slice(0, -1).join(", ")} and ${tags[tags.length - 1]}` : tags[0];
};
const settleOld = async (keys, take) => {
  const r = await api("/api/old_credits", { keys, take });
  toast(take ? "They come out with the next write into the library" : "Kept as they are");
  return r;
};

function oldCreditsPanel(c) {
  const many = Object.keys(c.tags).length > 1;
  return h("div", { class: "panel old-credits" }, h("h3", {}, "From an earlier match"),
    h("p", { class: "muted" }, `The ${oldWhat(c)} in your gamelist ${many ? "are" : "is"} what ${c.from === "igdb" ? "IGDB" : "Wikidata"} says of `,
      h("b", {}, c.label), ", a game this one was once matched to by mistake. Liner Notes probably wrote them then, before it kept a record of what it writes."),
    h("dl", { class: "facts" }, Object.entries(c.tags).map(([t, v]) => [h("dt", {}, (OLD_TAGS[t] || t).replace(/^./, (x) => x.toUpperCase())), h("dd", {}, oldText(t, v))])),
    h("div", { class: "row", style: "margin-top:10px" },
      busyButton({ class: "btn small" }, many ? "Take them out" : "Take it out", async () => { await settleOld([c.key], true); render({ quiet: true }); }),
      h("span", { class: "spacer" }),
      busyButton({ class: "btn small ghost" }, many ? "They're right" : "It's right", async () => { await settleOld([c.key], false); render({ quiet: true }); })),
    h("p", { class: "hint muted" }, "Taken out, they give way to what the game's own match says, if anything."));
}

async function oldCreditsList() {
  const list = await api("/api/old_credits");
  const rows = h("div", { class: "old-list" });
  const paint = () => rows.replaceChildren(...list.map((c) => h("div", { class: "old-row" },
    h("div", { class: "old-what" }, h("a", { href: gameHref(c.key), onclick: () => close() }, c.name),
      h("span", { class: "muted" }, ` ${c.system_name}`),
      h("div", { class: "hint muted" }, Object.entries(c.tags).map(([t, v]) => oldText(t, v)).join(" · "), `, as ${c.from === "igdb" ? "IGDB" : "Wikidata"} has `, h("i", {}, c.label))),
    busyButton({ class: "btn small" }, "Take out", async () => { await settleOld([c.key], true); list.splice(list.indexOf(c), 1); paint(); }),
    busyButton({ class: "btn small ghost" }, "Keep", async () => { await settleOld([c.key], false); list.splice(list.indexOf(c), 1); paint(); }))));
  paint();
  const all = busyButton({ class: "btn primary" }, "Take them all out", async () => {
    await settleOld(list.map((c) => c.key), true);
    list.length = 0;
    close();
    render({ quiet: true });
  });
  const close = modal(
    h("h2", {}, "Credits from earlier matches"),
    h("p", {}, "Before Liner Notes kept a record of what it writes into the library, it filled these games' credits from a game they were matched to by mistake, or so it seems: they are word for word what that game has. A scraper may have written the same, so nothing changes until you say."),
    h("p", { class: "note" }, "Taken out, a credit is replaced with what the game's own match gives, or left empty. One you have changed since stays."),
    rows,
    h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }),
      h("button", { class: "btn", onclick: () => { close(); render({ quiet: true }); } }, "Close"), list.length > 1 ? all : null));
}

// The crest and stamp under the title, with why: "Ranked IV (Essential) for NES: top 12% by Wikimedia
// coverage and article depth; stamped PORT (earlier 1993 MS-DOS release)".
function standing(g) {
  if (!g.rank) return null;
  const why = g.rank_reason + (g.stamp ? `; stamped ${g.stamp_label.toUpperCase()}${g.stamp_reason ? ` (${g.stamp_reason})` : ""}` : "");
  return h("div", { class: "standing" },
    h("img", { class: "crest", src: `/static/badges/rank-${g.rank}.png`, alt: `Ranked ${g.rank_label}` }),
    g.stamp ? h("img", { class: "crest", src: `/static/badges/stamp-${g.stamp}.png`, alt: `Stamped ${g.stamp_label}` }) : null,
    h("p", {}, why + "."));
}

// Choose the stamp by hand, or hand it back to the rules.
function stampChooser(g) {
  const sel = h("select", { "aria-label": "Stamp" },
    h("option", { value: "auto", selected: g.stamp_chosen == null }, "Decided by the rules"),
    h("option", { value: "none", selected: g.stamp_chosen === "none" }, "No stamp"),
    g.stamps.map((x) => h("option", { value: x.id, selected: g.stamp_chosen === x.id }, x.name)));
  sel.addEventListener("change", async () => {
    sel.disabled = true;
    try { await api("/api/stamp", { key: g.key, stamp: sel.value }); render(); }
    catch (e) { toast(e.message); sel.disabled = false; }
  });
  return h("div", {}, sel, h("p", { class: "muted hint" }, "Stamps say what kind of release a game is: a famous flop, a remake, a port from an earlier platform, an import or a cult classic. Most games have none."));
}

// What a game needs to be played (needs.py): facts about the game, whoever's device. Required ones
// decide where it plays; optional ones only say it works with the device. Change any of them by hand.
const NEED_SOURCE = { system: "every game on this system", mame: "MAME", wikipedia: "Wikipedia", you: "set by you" };
function needsPanel(g) {
  const box = h("div", { class: "needs" });
  const paint = () => {
    const req = g.needs.filter((n) => n.level === "required");
    const opt = g.needs.filter((n) => n.level === "optional");
    const chip = (n) => h("span", { class: "chip" + (n.level === "required" ? " accent" : ""), title: `From ${NEED_SOURCE[n.source] || n.source}` }, n.label);
    box.replaceChildren(...[
      req.length ? h("div", { class: "need-row" }, h("span", { class: "faint" }, "Needs"), ...req.map(chip)) : null,
      opt.length ? h("div", { class: "need-row" }, h("span", { class: "faint" }, "Works with"), ...opt.map(chip)) : null,
      !req.length && !opt.length ? h("p", { class: "muted hint" }, "A plain controller, as far as anyone has said.") : null,
      h("button", { class: "btn small ghost", type: "button", onclick: edit }, "Change")].filter(Boolean));
  };
  const edit = () => {
    const now = Object.fromEntries(g.needs.map((n) => [n.id, n]));
    const rows = g.need_kinds.map((k) => {
      const cur = now[k.id];
      const sel = h("select", { "aria-label": k.label },
        h("option", { value: "auto" }, cur && cur.source !== "you" ? `As found (${cur.level})` : cur ? "As found" : "As found (not needed)"),
        h("option", { value: "required", selected: cur && cur.source === "you" && cur.level === "required" }, "Needed"),
        h("option", { value: "optional", selected: cur && cur.source === "you" && cur.level === "optional" }, "Works with it"),
        h("option", { value: "none", selected: (g.needs_cleared || []).includes(k.id) && !cur }, "Not needed"));
      sel.addEventListener("change", async () => {
        sel.disabled = true;
        try {
          const r = await api("/api/needs", { key: g.key, need: k.id, level: sel.value === "auto" ? null : sel.value });
          g.needs = r.needs;
          g.needs_cleared = r.cleared;
          paint();
        } catch (e) { toast(e.message); }
        sel.disabled = false;
      });
      return h("label", { class: "field" }, k.label, sel);
    });
    modal(h("h2", {}, `What ${g.name} needs`),
      h("p", { class: "muted" }, "\"Needed\" decides which devices it plays on; \"works with it\" only says so. \"As found\" goes back to what the system, MAME or Wikipedia say."),
      h("div", { class: "form-grid" }, rows));
  };
  paint();
  return box;
}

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

// Old captures (a Game Boy's 160x144, a Spectrum's 256x192, an NES's 256x240) are enlarged to fill
// the stage responsively using sharp-bilinear prescaling: first upscaled by an integer factor m with
// crisp nearest-neighbor pixels on an offscreen canvas (capped at PRESCALE_DIM), then fitted smoothly
// by CSS so pixels stay sharp and even at any viewport size without leaving unused margins.
const prescaled = new Map();  // `${base}@${m}` -> data URL of the picture enlarged m* with crisp pixels
const PRESCALE_MAX = 48;
const PRESCALE_DIM = 2560;
function fitPixels(img, bw, bh, fill = false) {
  if (!bw || !bh || !img.naturalWidth || !img.naturalHeight) return;
  const src = img.getAttribute("src") || "";
  const curM = Number(img.dataset.scale) || 1;
  const isPre = curM > 1 && !!img.dataset.base && src.startsWith("data:");
  const base = isPre ? img.dataset.base : src;
  const nw = img.naturalWidth / (isPre ? curM : 1);
  const nh = img.naturalHeight / (isPre ? curM : 1);
  const small = nw > 0 && nw <= 640;
  const s = Math.min(bw / nw, bh / nh);
  img.classList.remove("px");
  if (fill && s > 1) {
    img.style.width = `${Math.round(nw * s)}px`;
    img.style.height = `${Math.round(nh * s)}px`;
  } else {
    img.style.width = "";
    img.style.height = "";
  }
  if (!small || s <= 1) {
    delete img.dataset.wantScale;
    if (isPre) {
      delete img.dataset.base;
      delete img.dataset.scale;
      img.src = base;
    }
    return;
  }
  const dpr = Math.min(2, (typeof window !== "undefined" && window.devicePixelRatio) || 1);
  const target = s * dpr;
  const near = Math.round(target);
  const want = Math.abs(target - near) < 0.02 ? Math.max(2, near) : Math.max(2, Math.ceil(target));
  const cap = Math.max(2, Math.floor(PRESCALE_DIM / Math.max(nw, nh)));
  const m = Math.min(want, cap);
  img.dataset.wantScale = String(m);
  if (isPre && curM === m) return;
  prescale(img, base, nw, nh, m, isPre ? null : img);
}

function prescale(img, base, nw, nh, m, sourceImg) {
  const key = `${base}@${m}`;
  const applyUrl = (url) => {
    img.dataset.base = base;
    img.dataset.scale = String(m);
    img.src = url;
  };
  if (prescaled.has(key)) { applyUrl(prescaled.get(key)); return; }
  const drawPrescaled = (srcEl) => {
    try {
      const c = h("canvas", { width: Math.round(nw * m), height: Math.round(nh * m) });
      const ctx = c.getContext("2d");
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(srcEl, 0, 0, c.width, c.height);
      const url = c.toDataURL("image/png");  // data:, which the CSP's img-src allows (blob: it doesn't)
      if (prescaled.size >= PRESCALE_MAX) prescaled.delete(prescaled.keys().next().value);
      prescaled.set(key, url);
      if (shownSrc(img) === base && Number(img.dataset.wantScale) === m) applyUrl(url);
    } catch (e) { /* unreadable image stays smoothly scaled */ }
  };
  if (sourceImg) { drawPrescaled(sourceImg); return; }
  const orig = new Image();
  orig.onload = () => {
    if (shownSrc(img) === base && Number(img.dataset.wantScale) === m) drawPrescaled(orig);
  };
  orig.src = base;
}

// The address a picture element shows, before any prescaling.
const shownSrc = (img) => {
  const src = img.getAttribute("src") || "";
  return Number(img.dataset.scale) > 1 && img.dataset.base && src.startsWith("data:") ? img.dataset.base : src;
};

// poster: "library" for the library's cover, "fetched" for a box from libretro-thumbnails, which comes
// over its sleeve and tints the header (onBox) when it lands. Fetched frames that libretro turns out not
// to have leave quietly; with none left the gallery goes too.
// src is the box's address: the game's own, or, for a game you don't have, Discover's cover.
function spread(g, poster, frames, start, onBox, src = media(g)) {
  if (!poster && !frames.length) return null;
  const setBoxRatio = (im) => { if (im.naturalWidth && im.naturalHeight) im.style.setProperty("--r", im.naturalWidth / im.naturalHeight); };
  let box = null;
  if (poster === "fetched") {
    const sl = sleeve(g);
    box = h("div", { class: "game-box fetched" }, sl);
    box.append(overSleeve(src, sl, { lazy: false, onload: (im) => { setBoxRatio(im); im.alt = `${g.name} box art`; onBox(im); } }));
  } else if (poster) {
    const boxImg = h("img", { src, alt: `${g.name} box art` });
    boxImg.addEventListener("load", () => setBoxRatio(boxImg));
    if (boxImg.complete) setBoxRatio(boxImg);
    box = h("div", { class: "game-box" }, boxImg);
  }
  if (box && isAdultBlurred(g)) {
    markAdultMedia(box, g);
    box.addEventListener("click", () => { if (isAdultBlurred(g)) revealAdult(g); });
  }
  if (!frames.length) return h("div", { class: "spread box-only" }, box);
  let at = start;
  const img = h("img", { alt: "", class: "fade" });
  const stage = h("button", { class: "stage", "aria-label": "Show larger", onclick: () => {
    if (isAdultBlurred(g)) { revealAdult(g); return; }
    lightbox(g.name, [...frames], at, g);
  } }, img);
  markAdultMedia(stage, g);
  const fit = () => fitPixels(img, stage.clientWidth, stage.clientHeight);
  img.addEventListener("load", () => { img.classList.add("in"); fit(); });
  img.addEventListener("error", () => { if (frames[at] && frames[at].fetched) drop(frames[at]); });
  if (window.ResizeObserver) new ResizeObserver(fit).observe(stage);
  const thumbs = frames.length > 1 ? h("div", { class: "thumbs" }, frames.map((f) => {
    const t = h("img", { src: f.src, alt: "", loading: "lazy" });
    if (f.fetched) t.addEventListener("error", () => drop(f));
    return markAdultMedia(h("button", { "aria-label": f.label, onclick: () => {
      if (isAdultBlurred(g)) revealAdult(g);
      show(frames.indexOf(f));
    } }, t), g, { pill: false });
  })) : null;
  const gallery = h("div", { class: "gallery" }, stage, thumbs);
  const el = h("div", { class: "spread" + (box ? "" : " solo") }, box, gallery);
  function show(i) {
    if (i < 0) return;
    at = i;
    if (shownSrc(img) !== frames[i].src) {
      delete img.dataset.base;
      delete img.dataset.scale;
      delete img.dataset.wantScale;
      img.src = frames[i].src;
    }
    img.alt = frames[i].label;
    if (thumbs) [...thumbs.children].forEach((b, j) => { b.classList.toggle("on", j === i); b.setAttribute("aria-pressed", String(j === i)); });
  }
  function drop(f) {
    const i = frames.indexOf(f);
    if (i < 0) return;
    frames.splice(i, 1);
    if (thumbs) { thumbs.children[i].remove(); thumbs.hidden = frames.length < 2; }
    if (!frames.length) {
      gallery.remove();
      if (box) el.className = "spread box-only"; else el.remove();
      return;
    }
    show(i < at ? at - 1 : Math.min(at, frames.length - 1));
  }
  show(start);
  return el;
}

// Below 820px the screens are one full-width row to swipe through, the stage's picture first.
function carousel(g, frames) {
  const count = h("span", { class: "count", "aria-hidden": "true" }, `1 / ${frames.length}`);
  const track = h("div", { class: "track" }, frames.map((f) => {
    const img = h("img", { src: f.src, alt: "", loading: "lazy" });
    const b = markAdultMedia(h("button", { "aria-label": `${f.label}, show larger`, onclick: () => {
      if (isAdultBlurred(g)) { revealAdult(g); return; }
      lightbox(g.name, frames, frames.indexOf(f), g);
    } }, img), g, { pill: false });
    const fit = () => fitPixels(img, b.clientWidth, b.clientHeight);
    img.addEventListener("load", fit);
    if (img.complete) fit();
    if (window.ResizeObserver) new ResizeObserver(fit).observe(b);
    if (f.fetched) img.addEventListener("error", () => {
      frames.splice(frames.indexOf(f), 1);
      b.remove();
      if (!frames.length) el.remove();
      count.hidden = frames.length < 2;
      count.textContent = `1 / ${frames.length}`;
    });
    return b;
  }));
  track.addEventListener("scroll", () => {
    count.textContent = `${Math.round(track.scrollLeft / Math.max(1, track.clientWidth)) + 1} / ${frames.length}`;
  }, { passive: true });
  const el = h("div", { class: "carousel" }, track, frames.length > 1 ? count : null);
  return el;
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

// The collection this is a disk of, with the rest of its disks.
const collectionLine = (g) => (g.collection ? h("div", { class: "also" }, "One of the disks of ",
  h("a", { class: "local", href: collectionHref(g.system, g.collection.name) }, g.collection.name), ` (${plural(g.collection.disks, "disk")})`) : null);

// The loose files that belong to this game's disk, or, on such a file's own page, the game it belongs to.
function piecesLine(g) {
  if (g.piece_of) {
    return h("div", { class: "also" }, "Not a game by itself: a file copied off the disk of ",
      h("a", { class: "local", href: gameHref(g.piece_of.key) }, g.piece_of.name), ", which is in your library.");
  }
  if (!g.pieces || !g.pieces.length) return null;
  return h("details", { class: "also" },
    h("summary", {}, `${plural(g.pieces.length, "loose file")} from its disk also in your library`),
    g.pieces.map((p, i) => [i ? ", " : "", h("a", { class: "local", href: gameHref(p.key) }, p.name)]));
}

const searchHref = (q) => `#/search?q=${encodeURIComponent(q)}`;
const creditLink = (v) => h("a", { href: searchHref(v.text), title: `${v.text} in your library` }, v.text);
const workLink = (v) => v.key ? h("a", { class: "local", href: gameHref(v.key), title: "In your library" }, v.text)
  : v.wiki ? h("a", { href: wikiUrl(v.wiki), target: "_blank", rel: "noopener noreferrer" }, v.text) : v.text;
const factList = (fs, link) => h("dl", { class: "facts" }, fs.map((f) => [h("dt", {}, f.label),
  h("dd", {}, f.values.map((v, i) => [i ? ", " : "", link(v)]))]));

function releasesPanel(rs, source = null) {
  const row = (r) => h("div", { class: "release" + (r.here ? " here" : "") }, h("span", {}, fmtDate(r.date)),
    h("span", {}, [r.places.join(", "), r.platform].filter(Boolean).join(" · "), r.here ? h("span", { class: "this" }, " (this system)") : null));
  const head = h("h3", {}, "Releases");
  if (rs.length <= 8) return h("div", { class: "panel" }, head, rs.map(row), source);
  const first = rs.filter((r, i) => i === 0 || r.here);
  return h("div", { class: "panel" }, head, first.map(row),
    h("details", { class: "more-releases" }, h("summary", {}, `All ${rs.length} releases`), rs.map(row)), source);
}

// The year on a game's page: the one its dumps give for this system, and the first on any system when that is
// earlier (the catalogue's year is the first anywhere: Pac-Man on the PSP reads 1980).
function yearHere(g, first) {
  const here = g.dumps && g.dumps.year;
  if (!here) return first ? h("span", {}, first) : null;
  return [h("span", { title: `On the ${g.system_name}, going by its verified dumps` }, here),
    first && first < here ? h("span", { title: "Its first release on any system" }, `first out ${first}`) : null];
}

// A game the dump lists put on a compilation here: "Out on the PS2 only in Samurai Shodown Anthology."
function compilationLine(g) {
  const d = g.dumps;
  if (!d || !d.on.length) return null;
  return h("div", { class: "also" }, d.count ? "Also in " : `Out on the ${g.system_name} only in `,
    d.on.map((c, i) => [i ? (i === d.on.length - 1 ? " and " : ", ") : "", dumpLink(g.system, c)]), ".");
}

// A game the dump lists name: its page, when it has one (a Wikidata game's, or a dump-only game's), else its name.
function dumpLink(system, c) {
  const id = c.qid || c.ref;
  return id ? h("a", { href: itemHref(system, id) }, c.name) : c.name;
}

// What the dump lists say beside a page: where the game came out and under which names, with its discs'
// serials; and on a compilation, the games on it.
function dumpPanels(g) {
  const d = g.dumps;
  if (!d) return [];
  const out = [];
  if (d.parts.length) out.push(h("div", { class: "panel" }, h("h3", {}, "The games on it"),
    h("ul", { class: "parts" }, d.parts.map((c) => h("li", {}, dumpLink(g.system, c))))));
  if (!d.releases.length) return out;
  const serials = (r) => (r.serials.length > 2 ? `${r.serials.slice(0, 2).join(", ")} and ${r.serials.length - 2} more` : r.serials.join(", "));
  const row = (r) => h("div", { class: "release" }, h("span", {}, r.region),
    h("span", {}, r.names.join(", "), r.serials.length ? h("span", { class: "serial" }, serials(r)) : null));
  const words = { proto: "prototype", demo: "demo", addon: "add-on" };
  const unsold = Object.entries(d.unsold || {}).map(([k, n]) => plural(n, words[k] || k));
  const hint = h("p", { class: "hint muted" }, `Going by ${plural(d.count, "verified dump")} in ${d.sources.join(" and ")}'s ${d.sources.length > 1 ? "lists" : "list"}`,
    unsold.length ? `, ${unsold.join(" and ")} among them.` : ".");
  const head = h("h3", {}, "Around the world");
  out.unshift(d.releases.length <= 8 ? h("div", { class: "panel dump-regions" }, head, d.releases.map(row), hint)
    : h("div", { class: "panel dump-regions" }, head, d.releases.slice(0, 4).map(row),
      h("details", { class: "more-releases" }, h("summary", {}, `All ${d.releases.length} regions`), d.releases.slice(4).map(row)), hint));
  return out;
}

// Prose cut into leaves, each about a screen of text: on a wide window a leaf is set in two columns, like
// a booklet's page, so reading one never means scrolling back up. A heading stays with what follows it.
const LEAF = 3000, LEAF_SHORT = 600; // characters
function leaves(blocks) {
  const size = (els) => els.reduce((n, el) => n + el.textContent.length, 0);
  const heading = (el) => /^H\d$/.test(el.nodeName);
  const out = [[]];
  for (const el of blocks) {
    const now = out[out.length - 1];
    if (size(now) && size(now) + el.textContent.length > LEAF && !heading(now[now.length - 1])) out.push([el]);
    else now.push(el);
  }
  // A last line or two goes on the leaf before it.
  if (out.length > 1 && size(out[out.length - 1]) < LEAF_SHORT) out[out.length - 2].push(...out.pop());
  return out.filter((els) => els.length).map((els) => h("div", { class: `leaf${size(els) < LEAF_SHORT ? " short" : ""}` }, els));
}
const blocksOf = (html) => [...h("div", { html }).childNodes].filter((n) => n.textContent.trim());

// The article: returns its opening, and puts its chapters in `chapters`.
function article(g, chapters) {
  const art = g.article;
  const toc = h("div", { class: "toc" });
  const opening = h("div", { class: "article" }, leaves(blocksOf(art.lead)));
  if (opening.firstChild) opening.firstChild.classList.add("lead");
  const body = h("div", { class: "article" });
  let blocks = [];
  const turn = () => { body.append(...leaves(blocks)); blocks = []; };
  art.sections.forEach((s, i) => {
    const id = `s${i}`;
    const tag = s.level <= 2 ? "h3" : s.level === 3 ? "h4" : "h5";
    if (s.level <= 2) { turn(); body.append(h(tag, { id }, s.title)); } else blocks.push(h(tag, { id }, s.title));
    if (s.html) blocks.push(...blocksOf(s.html));
    if (s.level <= 2) toc.append(h("button", { class: "chip", onclick: () => document.getElementById(id).scrollIntoView({ behavior: smooth() }) }, s.title));
  });
  turn();
  for (const a of [...$$("a", opening), ...$$("a", body)]) {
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
  chapters.append(body,
    h("p", { class: "attrib" }, "From the Wikipedia article ",
      h("a", { href: art.url, target: "_blank", rel: "noopener noreferrer" }, art.title),
      art.revid ? [" (", h("a", { href: art.revision_url, target: "_blank", rel: "noopener noreferrer" }, `revision ${art.revid}`), ")"] : null,
      ", by its contributors, under ",
      h("a", { href: "https://creativecommons.org/licenses/by-sa/4.0/", target: "_blank", rel: "noopener noreferrer" }, "CC BY-SA 4.0"),
      // A copy from the monthly pressing says which; the revision link still leads to its authors.
      art.pressing ? `, from the ${art.pressing} pressing. Reduced to its prose.` : `. Read ${ago(art.fetched_at)}; reduced to its prose.`));
  return [h("h2", { class: "sec" }, "Liner notes"), toc.children.length > 1 ? toc : null, opening].filter(Boolean);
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

// Where the notes will land while the page reads them: what it reads now, what comes next, and ghost lines
// for the article. A page that already has its article reads quietly, and says so in the foot instead.
function readingCard(g) {
  if (!readsNow(g)) return null;
  const st = g.history || {};
  const title = (g.match.enwiki || "").replace(/\s*\([^)]*\)$/, "");
  const credits = !st.facts_fetched || !title;
  const phase = (label, state) => h("div", { class: `phase ${state}` },
    h("div", { class: "k" }, state === "done" ? svg(ICON.check) : h("i", {}), label), h("div", { class: "bar" }, h("i", {})));
  return h("section", { class: "reading", role: "status" },
    h("h2", {}, record(), credits ? "Reading its credits" : "Reading Wikipedia's article"),
    h("p", { class: "sub" }, credits ? (title ? `then Wikipedia's article on ${title}` : "from Wikidata") : `on ${title}`),
    h("div", { class: "phases" + (title ? "" : " one") },
      phase("Credits and dates", credits ? "on" : "done"),
      title ? phase(`Wikipedia: ${title}`, credits ? "next" : "on") : null),
    h("div", { class: "ghost", "aria-hidden": "true" }, Array.from({ length: 7 }, () => h("i", {}))));
}

const readsNow = (g) => g.fetching && !g.article;

// A record on the platter, turning at 33 1/3 while something is read.
function record() {
  const el = svg('<circle class="disc" cx="12" cy="12" r="11.2"/><circle class="groove" cx="12" cy="12" r="9"/>' +
    '<circle class="groove" cx="12" cy="12" r="7.2"/><path class="sheen" d="M12 12 12 .8A11.2 11.2 0 0 1 21.7 6.4Z"/>' +
    '<circle class="label" cx="12" cy="12" r="4.3"/><circle class="hole" cx="12" cy="12" r="1"/>');
  el.classList.add("record");
  return el;
}

// Why there is no history on the page yet, said only as far as the data goes.
function historyNote(g, job) {
  const st = g.history || {};
  if (!st.matched || g.article) return null;
  // Wikipedia's title without its disambiguator: "Aerostar", not "Aerostar (video game)".
  const title = (g.match.enwiki || "").replace(/\s*\([^)]*\)$/, "");
  const has = title ? `Wikipedia has an article on ${title}.` : "";
  if (!g.contact) return `${has} Add a contact on the Settings page and Liner Notes will ${title ? "read it" : "gather its credits"}.`.trim();
  if (readsNow(g)) return null;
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
  const find = g.match.qid ? wrongLink(g) : h("button", { class: "linkish", onclick: () => picker(g) }, "Find it");
  const line = g.match.qid
    ? h("p", { class: "provenance" }, `Matched to Wikidata as ${g.match.label || g.match.qid}`,
        g.match.method === "pinned" ? " (chosen by hand)" : g.match.method === "dump" ? " (known by its verified dump)" : "", ". ", find)
    : h("p", { class: "provenance" }, "Not matched to Wikidata. ", find, " · ",
        h("button", { class: "linkish", onclick: () => newItem(`key=${encodeURIComponent(g.key)}`, g.name) }, "Not there? Add it"));
  return h("div", { class: "game-foot" }, why ? h("p", { class: "provenance" }, why) : null, line, correctedLine(g),
    readLine(g, { scope: "game", key: g.key }),
    picturesLine(g), (g.frames || []).length ? h("p", { class: "provenance" }, discCredit(g.frames)) : null,
    g.fill && g.fill.length ? h("p", { class: "provenance" }, credit()) : null, file);
}

// When the game's history was last read, and Refresh: its credits again, its article if it changed, and
// the pictures libretro didn't have. Nothing is read again on its own, except on opening a page whose
// credits are 90 days old or whose article was last checked 30 days ago.
function readLine(g, body) {
  const st = g.history || {};
  if (g.fetching) return readsNow(g) ? null : h("p", { class: "provenance" }, "Reading its history now.");
  const refresh = busyButton({ class: "linkish" }, st.matched ? "Refresh" : "Look for its pictures again", async () => {
    const out = await api("/api/refresh", body);
    toast(out.reading ? "Reading it again" : out.pictures ? "Its pictures will be asked for again" : "Nothing more to ask for");
    if (out.reading) pollJobs(true);
    render({ quiet: true });
  });
  const when = !st.matched ? "" : st.read_at ? `History last read ${fmtDay(st.read_at)}. ` : "History not read yet. ";
  return h("p", { class: "provenance" }, when, refresh);
}

// Where a library game's own pictures came from: its scraper's, and IGDB's where Liner Notes filled a gap.
function picturesLine(g) {
  const from = g.pictures_from || [];
  if (!from.length) return null;
  return h("p", { class: "provenance" }, "Pictures from your library",
    from.includes("igdb") ? [", with ", h("a", { href: "https://www.igdb.com", target: "_blank", rel: "noopener noreferrer" }, "IGDB"), "'s where it had none"] : null,
    ". Game art belongs to its publishers.");
}

// The line under a panel saying where its facts came from.
const sourceLine = (...kids) => h("p", { class: "hint muted source" }, ...kids);
const fromWikidata = (qid) => qid ? sourceLine("From ", h("a", { href: `https://www.wikidata.org/wiki/${encodeURIComponent(qid)}`, target: "_blank", rel: "noopener noreferrer" }, "Wikidata"), ".") : null;

// Wikipedia and Wikidata, where the page's notes and credits come from.
const furtherReading = (links) => h("div", { class: "panel" }, h("h3", {}, "Further reading"),
  h("div", { class: "links" }, links.map((l) => h("a", { href: l.url, target: "_blank", rel: "noopener noreferrer" }, l.label, svg(ICON.ext)))));

// Go further: the sites that know this game, grouped by what a visit gives you, each with a line on what it
// is (further.py), and searches where a site has no page for it. Links only; these sites keep the history
// Liner Notes reads, and a visit helps them.
function goFurther(g) {
  const f = g.further || { groups: [], searches: [] };
  const ext = { target: "_blank", rel: "noopener noreferrer" };
  const n = f.groups.reduce((k, gr) => k + gr.sites.length, 0);
  if (!n && !f.searches.length) return null;
  return h("section", { class: "further", "aria-label": "Go further" },
    h("div", { class: "fit-head" }, h("h2", { class: "sec" }, "Go further"),
      h("span", {}, n ? `${Cap(countWord(n))} ${n === 1 ? "site knows" : "sites know"} this game. They keep its history; pay them a visit.`
        : "Wikidata names no site's page for it yet, but a search may find one.")),
    n ? h("div", { class: "further-groups" }, f.groups.map((gr) => h("div", { class: "further-group" },
      h("div", { class: "feature-kicker" }, gr.label),
      h("ul", {}, gr.sites.map((s) => h("li", {}, h("a", { href: s.url, ...ext }, h("b", {}, s.label), svg(ICON.ext)),
        h("span", {}, s.about))))))) : null,
    f.searches.length ? h("p", { class: "further-search" }, n ? "Not on these yet? Search " : "Search ",
      f.searches.map((s, i) => [i ? (i === f.searches.length - 1 ? " or " : ", ") : "", h("a", { href: s.url, ...ext }, s.label)]), ".") : null);
}

// Shown wherever pictures from libretro-thumbnails may be on the page, as its own README credits them.
const credit = () => [h("a", { href: "https://github.com/libretro-thumbnails/libretro-thumbnails", target: "_blank", rel: "noopener noreferrer" }, "Pictures from libretro-thumbnails"),
  " (volunteers, MobyGames, Fandom). Game art belongs to its publishers."];

// Under Picture Disc's takes, as its design and the fair-use framing (masters.md section 8) ask. A take from a file no dump list names yet is still
// from this very file (the same sha1), just not a verified one; on the page of a game you don't have, from
// a dump of it.
const discCredit = (takes, yours = true) => [h("a", { href: "https://github.com/Deep-Cuts/picture-disc", target: "_blank", rel: "noopener noreferrer" }, "Captured by Picture Disc"),
  !takes.every((t) => t.list === "unlisted") ? " from a verified dump" : yours ? " from this same file" : " from a dump of it",
  " and chosen by a person. The game belongs to its publisher."];

// A game you don't have's takes as a page's frames, title screen first.
const takeFrames = (g) => (g.frames || []).map((f) => ({ src: takeSrc(g, f.take), label: f.kind === "title" ? "Title screen" : "In the game", snap: f.kind === "snap" }));

const wikiUrl = (t) => "https://en.wikipedia.org/wiki/" + encodeURIComponent(t.replace(/ /g, "_"));

async function loadCartridge(g, el) {
  try {
    const c = await api(`/api/cartridge?key=${encodeURIComponent(g.key)}`);
    const rows = (c.facts || []).map(([k, v]) => [k, v]);
    if (c.dat) rows.unshift(["No-Intro", c.dat]);
    else if (c.dump) rows.unshift([{ redump: "Redump", tosec: "TOSEC" }[c.dump.source] || "No-Intro", c.dump.name]);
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
      g.devices.map((d) => h("button", { "data-name": d.name, class: d.fit && d.fit.verdict !== "fine" ? `fit-${d.fit.verdict}` : null, onclick: async () => {
        close();
        if (d.fit && d.fit.verdict === "no" && !confirm(`${g.name} won't play on ${d.name}: it ${d.fit.reasons.join(", ")}. Send it anyway?`)) return;
        try { const r = await api("/api/send", { key: g.key, device: d.id }); track(r.id, d.id, d.name); pollJobs(true); }
        catch (err) { toast(err.message); }
      } }, svg(on.has(d.id) ? ICON.check : ICON.send),
        h("span", { class: "fit-name" }, d.name, on.has(d.id) ? h("span", { class: "faint" }, " (again)") : null,
          d.fit && d.fit.verdict !== "fine" ? h("small", {}, `${d.fit.verdict === "no" ? "Won't play: it" : "Awkward: it"} ${d.fit.reasons.join(", ")}`) : null))),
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

function lightbox(title, frames, i, game = null) {
  const lb = $("#lightbox");
  const n = frames.length;
  let at = i;
  const img = h("img", { alt: "" });
  const mediaEl = game && isAdultBlurred(game)
    ? markAdultMedia(h("div", { class: "adult-lb-wrap", onclick: (e) => { if (isAdultBlurred(game)) { e.stopPropagation(); revealAdult(game); } } }, img), game)
    : img;
  const label = h("span", { class: "muted" });
  const fit = () => fitPixels(img, innerWidth * 0.92, innerHeight * 0.84, true);
  img.addEventListener("load", fit);
  const show = () => {
    if (shownSrc(img) !== frames[at].src) {
      delete img.dataset.base;
      delete img.dataset.scale;
      delete img.dataset.wantScale;
      img.src = frames[at].src;
    }
    img.alt = frames[at].label; label.textContent = `${at + 1} of ${n}`;
  };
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
  lb.replaceChildren(mediaEl, h("div", { class: "bar" },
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
    // A known dump: the pin says which game that dump is too, an is of yours (Service._pin_dump).
    g.known_dump ? h("p", { class: "faint" }, `Your copy is ${g.known_dump.source}'s ${g.known_dump.name}, so the game you pick is saved as a correction of that dump too: Missing and search follow it, and you can share it.`,
      g.match.method === "pinned" ? " Let Liner Notes decide takes it back." : "") : null,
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
      const out = await api("/api/pin", { key: g.key, qid });
      close();
      toast(qid ? `Saved${out.job && qid !== "auto" ? ", and its dump corrected" : ""}. Reading its history…` : "Saved.");
      pollJobs(true);
      // Show the new match now; the read it queued (keyed by this game) refreshes the page again when it ends.
      refresh();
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

// -- corrections (docs/design/corrections.md) -------------------------------------------------------------
// Something wrong? at the foot of a Wikidata game's page: it never came out on this system, it is a hack or
// another kind, its name or its year here is wrong, or (a library game) it is a different game, which is the
// picker. A wrong credit only links to Wikidata, where credits live. Saving corrects this install at once
// and shares nothing; Undo at the foot of the page takes it back.
const CORRECT_KINDS = [["hack", "A hack"], ["bootleg", "A bootleg"], ["unreleased", "A prototype, never released"],
  ["homebrew", "Homebrew"], ["unlicensed", "Unlicensed"], ["aftermarket", "An aftermarket release"],
  ["not_game", "Not a game"], ["sold", "A game, as it was sold"]];
// Saving one of these replaces a correction of yours of the kinds beside it (corrections.save).
const CORRECT_RIVALS = { not_on: ["not_on", "kind"], kind: ["not_on", "kind"], name: ["name"], year: ["year"] };

function wrongLink(g) {
  return h("button", { class: "linkish", onclick: () => somethingWrong(g) }, "Something wrong?");
}

function somethingWrong(g) {
  if (g.ref) return somethingWrongDump(g);
  const c = g.corrected; // null when the system's catalogue doesn't list the game: only its match can be wrong
  const qid = g.match.qid;
  const where = g.system_name;
  const form = h("div", { class: "wrong-form" });
  const save = busyButton({ class: "btn primary", hidden: true }, "Save", () => send());
  const pick = (id, label) => {
    const radio = h("input", { type: "radio", name: "wrong", value: id });
    radio.addEventListener("change", () => { if (radio.checked) show(id); });
    return h("li", {}, h("label", { class: "toggle" }, radio, label));
  };
  const close = modal(
    h("h2", {}, `What's wrong with ${g.name}?`),
    h("p", { class: "muted" }, "Correct it here and Liner Notes shows it your way at once, on this install only. You can undo it at the foot of the page."),
    h("ul", { class: "wrong-list" },
      g.key ? pick("different", "It's a different game") : null,
      c ? [pick("not_on", `It never came out on the ${where}`),
        pick("kind", "It's a hack, a bootleg, a prototype or homebrew"),
        pick("name", "Its name is wrong"),
        pick("year", `It came out on the ${where} in another year`)] : null,
      pick("credit", "A credit is wrong"),
      g.frame_fix ? pick("picture", "A picture is wrong") : null,
      c && c.dump_lists && c.dump_lists.length ? pick("dump", "A dump of it is wrong or missing") : null),
    c ? null : h("p", { class: "note" }, `Liner Notes' list of ${where} games doesn't have ${g.match.label || qid}, so only the match itself can be corrected here.`),
    form,
    h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }),
      h("button", { class: "btn", onclick: () => close() }, "Close"), save));
  let field = null;
  let kind = null;
  const evidence = h("textarea", { rows: "2", maxlength: "2000", style: "width:100%;resize:vertical",
    placeholder: "A link, or what you know: a store listing, a manual, a review", "aria-label": "How do you know?" });
  let asked = null; // your copy's header and hashes, once, for How do you know? (never its name or path)
  const fromCopy = () => asked || (asked = (async () => {
    if (!g.key) return;
    try {
      const f = await api(`/api/cartridge?key=${encodeURIComponent(g.key)}`);
      if (f.evidence && !evidence.value) evidence.value = f.evidence;
    } catch (e) { /* the field stays empty: it is optional */ }
  })());
  let frame = null; // "A picture is wrong": the takes, side by side (frameFix)
  function show(id) {
    kind = id;
    field = null;
    if (id === "different") { close(); picker(g); return; }
    save.hidden = id === "credit" || id === "dump";
    if (id === "picture") { frame = frameFix(g); form.replaceChildren(frame.el); return; }
    if (id === "dump") {
      // Dumps are the lists' own: a report to them, with your copy's header and hashes to copy. Nothing is saved.
      const facts = h("pre", { class: "key share-text", hidden: true });
      form.replaceChildren(h("p", { class: "muted" }, "Dumps come from the dump lists, which take reports from people who have the game. Tell them, with your copy's facts below if you have it."),
        dumpListsNote(c.dump_lists, "Tell "), facts);
      const fill = () => { if (kind === "dump" && evidence.value) { facts.textContent = evidence.value; facts.hidden = false; } };
      fromCopy().then(fill);
      return;
    }
    if (id === "credit") {
      form.replaceChildren(h("p", { class: "muted" }, "Credits are Wikidata's own statements, each a link to a person or company, so the fix belongs there, where everyone gets it. ",
        h("a", { href: `https://www.wikidata.org/wiki/${encodeURIComponent(qid)}`, target: "_blank", rel: "noopener noreferrer" }, `Open ${g.match.label || g.name} on Wikidata`), "."));
      return;
    }
    if (id === "kind") {
      // The kind it has now is left out; "as it was sold" only when it has another.
      field = h("select", { "aria-label": "What it is" },
        CORRECT_KINDS.filter(([k]) => (k === "sold" ? "" : k) !== c.kind).map(([k, label]) => h("option", { value: k }, label)));
    } else if (id === "name") {
      field = h("input", { class: "text", type: "text", value: c.label || g.name, maxlength: "200", style: "width:100%", "aria-label": "Its name" });
    } else if (id === "year") {
      field = h("input", { class: "text", type: "number", min: "1947", max: String(new Date().getFullYear() + 2), value: c.year || "",
        style: "width:110px", "aria-label": `The year it came out on the ${where}` });
    }
    const mine = c.list.filter((x) => x.source === "yours" && !x.aside && CORRECT_RIVALS[id].includes(x.kind));
    form.replaceChildren(...[
      field ? h("label", { class: "wrong-field" }, h("span", { class: "faint" },
        { kind: "It is", name: "Its name", year: `Out on the ${where} in` }[id]), field) : null,
      h("label", { class: "wrong-field" }, h("span", { class: "faint" }, "How do you know? (optional)"), evidence),
      mine.length ? h("p", { class: "note" }, `This replaces your correction of ${fmtDay(mine[0].at)}: ${mine[0].says}.`) : null,
    ].filter(Boolean));
    fromCopy();
    (field || evidence).focus();
  }
  async function send() {
    if (kind === "picture") { if (await frame.send()) close(); return; }
    const value = field ? field.value : "";
    const out = await api("/api/corrections", { system: g.system, kind, subject: qid, value, evidence: evidence.value });
    close();
    corrected(out, out.replaced && out.replaced.length ? "Corrected, in place of your earlier correction." : "Corrected. Undo is at the foot of the page.");
  }
}

// After a correction is saved, undone or set aside: a correction of the dumps joins the system's games
// again in the background (Service.rejoin), and the page is drawn again when that ends (gameOnScreen).
function corrected(out, said) {
  if (out && out.job) {
    toast(`${said.replace(/\.$/, "")}. Joining the games again…`);
    pollJobs(true);
  } else toast(said);
  refreshInPlace();
}

// Something wrong? on a game only the dump lists know: it is a Wikidata game or another game of the lists
// (is, same), one of its dumps is another game (apart), or its kind, name or year here is wrong (on a dump:
// corrections.py). Nothing is shared on Save.
function somethingWrongDump(g) {
  const c = g.corrected || { list: [], dumps: [], dump_lists: [] };
  const subject = `sha1:${g.sha1}`;
  const where = g.system_name;
  const form = h("div", { class: "wrong-form" });
  const save = busyButton({ class: "btn primary", hidden: true }, "Save", () => send());
  const pick = (id, label) => {
    const radio = h("input", { type: "radio", name: "wrong", value: id });
    radio.addEventListener("change", () => { if (radio.checked) show(id); });
    return h("li", {}, h("label", { class: "toggle" }, radio, label));
  };
  const close = modal(
    h("h2", {}, `What's wrong with ${g.name}?`),
    h("p", { class: "muted" }, "Correct it here and Liner Notes shows it your way at once, on this install only. You can undo it at the foot of the page."),
    h("ul", { class: "wrong-list" },
      pick("same", "It's the same game as another"),
      c.dumps.length > 1 ? pick("apart", "One of its dumps is another game") : null,
      pick("kind", "It's a hack, a bootleg, a prototype or homebrew"),
      pick("name", "Its name is wrong"),
      pick("year", `It came out on the ${where} in another year`),
      g.frame_fix ? pick("picture", "A picture is wrong") : null,
      c.dump_lists.length ? pick("dump", "A dump of it is wrong or missing") : null),
    form,
    h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }),
      h("button", { class: "btn", onclick: () => close() }, "Close"), save));
  let id = null, field = null, chosen = null;
  const evidence = h("textarea", { rows: "2", maxlength: "2000", style: "width:100%;resize:vertical",
    placeholder: "A link, or what you know: a store listing, a manual, a review", "aria-label": "How do you know?" });
  const know = h("label", { class: "wrong-field" }, h("span", { class: "faint" }, "How do you know? (optional)"), evidence);
  const replaces = (kinds, subj) => {
    const mine = c.list.filter((x) => x.source === "yours" && !x.aside && kinds.includes(x.kind) && x.subject === subj);
    return mine.length ? h("p", { class: "note" }, `This replaces your correction of ${fmtDay(mine[0].at)}: ${mine[0].says}.`) : null;
  };
  let frame = null; // "A picture is wrong" (frameFix)
  function show(which) {
    id = which; field = null; chosen = null;
    save.hidden = which === "dump" || which === "same";
    if (which === "picture") { frame = frameFix(g); form.replaceChildren(frame.el); return; }
    if (which === "dump") {
      form.replaceChildren(h("p", { class: "muted" }, "Dumps come from the dump lists, which take reports from people who have the game. Tell them what's wrong."),
        dumpListsNote(c.dump_lists, "Tell "));
      return;
    }
    if (which === "same") {
      // Its main title first: "Return to Castle Wolfenstein - Operation Resurrection" finds Return to Castle Wolfenstein.
      const q = h("input", { class: "text", type: "search", value: g.name.split(/ - |: /)[0], style: "flex:1",
        placeholder: `Search the ${where}'s games`, "aria-label": `Search the ${where}'s games` });
      const list = h("div", { class: "same-list" });
      const load = async () => {
        list.replaceChildren(h("p", { class: "muted" }, "Looking…"));
        try {
          const found = await api(`/api/corrections/same?system=${encodeURIComponent(g.system)}&ref=${encodeURIComponent(g.ref)}&q=${encodeURIComponent(q.value)}`);
          list.replaceChildren(...(found.length ? found.map((x) => {
            const row = h("label", { class: "cand same-cand" },
              h("input", { type: "radio", name: "same", onchange: () => { chosen = x; save.hidden = false; } }),
              h("div", { class: "grow" }, h("b", {}, x.name), " ",
                h("span", { class: "faint" }, [x.year, x.qid ? `Wikidata, ${x.qid}` : "known from its dumps",
                  x.qid && x.dumped === 0 ? "no known dump" : null].filter(Boolean).join(" · "))));
            return row;
          }) : [h("p", { class: "muted" }, `No ${where} game by that name. Try another spelling, or its name in another region.`)]));
        } catch (e) { list.replaceChildren(h("p", { class: "muted" }, e.message)); }
      };
      form.replaceChildren(...[
        h("form", { class: "row", onsubmit: (e) => { e.preventDefault(); chosen = null; save.hidden = true; load(); } }, q, h("button", { class: "btn" }, "Search")),
        list, know, replaces(["is", "same"], subject)].filter(Boolean));
      load();
      q.focus();
      return;
    }
    if (which === "apart") {
      field = h("select", { "aria-label": "The dump that is another game" },
        c.dumps.map((d) => h("option", { value: d.sha1 }, d.name)));
    } else if (which === "kind") {
      field = h("select", { "aria-label": "What it is" },
        CORRECT_KINDS.filter(([k]) => (k === "sold" ? "" : k) !== c.kind).map(([k, label]) => h("option", { value: k }, label)));
    } else if (which === "name") {
      field = h("input", { class: "text", type: "text", value: c.label || g.name, maxlength: "200", style: "width:100%", "aria-label": "Its name" });
    } else if (which === "year") {
      field = h("input", { class: "text", type: "number", min: "1947", max: String(new Date().getFullYear() + 2), value: c.year || "",
        style: "width:110px", "aria-label": `The year it came out on the ${where}` });
    }
    form.replaceChildren(...[
      h("label", { class: "wrong-field" }, h("span", { class: "faint" },
        { apart: "This dump is a game of its own", kind: "It is", name: "Its name", year: `Out on the ${where} in` }[which]), field),
      which === "apart" ? h("p", { class: "note" }, "It leaves this game and becomes one of its own, which Liner Notes then joins to Wikidata by its own name.") : null,
      know,
      which === "apart" ? null : replaces([which], subject),
    ].filter(Boolean));
    field.focus();
  }
  async function send() {
    if (id === "picture") { if (await frame.send()) close(); return; }
    let body;
    if (id === "same") {
      if (!chosen) return;
      body = chosen.qid ? { kind: "is", subject, value: chosen.qid } : { kind: "same", subject, value: `sha1:${chosen.sha1}` };
    } else if (id === "apart") body = { kind: "apart", subject: `sha1:${field.value}`, value: "" };
    else body = { kind: id, subject, value: field.value };
    const out = await api("/api/corrections", { system: g.system, ...body, evidence: evidence.value });
    close();
    corrected(out, out.replaced && out.replaced.length ? "Corrected, in place of your earlier correction." : "Corrected. Undo is at the foot of the page.");
  }
}

// "A picture is wrong": every take Picture Disc captured of the game's dump, side by side by kind, those you
// turned down before among them. A take is a button: pressing it marks it wrong and asks why (Picture Disc's
// reasons, as its wrong-frame form lists them); None of these turns down a whole kind. Saving keeps one
// picture correction of yours on the dump (corrections.py): what it names leaves the page on this install,
// the next take of its kind or libretro's picture standing in. Nothing is sent; Share at the foot of the
// page fills in Picture Disc's form. {el, send}: send saves, or takes back the correction once nothing is
// marked, and says whether it did either.
const FRAME_REASONS = [["wrong", "Another game"], ["boot", "The machine's screen"], ["text", "A loader or listing"],
  ["story", "Story, not play"], ["blank", "Blank or fading"], ["title", "Still the title"], ["other", "Something else"]];

function frameFix(g) {
  const fx = g.frame_fix;
  const src = (take) => (g.key ? media(g, `pd-${take}`) : takeSrc(g, take));
  const marks = new Map(fx.takes.filter((t) => t.wrong).map((t) => [t.take, t.wrong])); // take -> reason
  const none = new Map(Object.entries(fx.none || {})); // kind -> reason, for every take of it
  const reason = (now, set, label) => {
    const sel = h("select", { "aria-label": label }, FRAME_REASONS.map(([k, l]) => h("option", { value: k }, l)));
    sel.value = now;
    sel.addEventListener("change", () => set(sel.value));
    return sel;
  };
  const words = h("textarea", { rows: "2", maxlength: "2000", style: "width:100%;resize:vertical",
    placeholder: "What it shows instead, or what you expected to see", "aria-label": "Anything else" });
  if (fx.correction && fx.correction.evidence) words.value = fx.correction.evidence;
  const groups = [["title", "Title screen", "None of these is its title screen"], ["snap", "In the game", "None of these shows it being played"]]
    .filter(([kind]) => fx.takes.some((t) => t.kind === kind)).map(([kind, head, noneLabel]) => {
      const takes = fx.takes.filter((t) => t.kind === kind);
      const grid = h("div", { class: "take-grid" });
      const all = h("input", { type: "checkbox" });
      const allWhy = h("span", { class: "take-why" });
      const draw = () => {
        const off = none.has(kind);
        all.checked = off;
        allWhy.replaceChildren(...(off ? [reason(none.get(kind), (v) => none.set(kind, v), `Why none of the ${head.toLowerCase()} pictures fits`)] : []));
        grid.replaceChildren(...takes.map((t, i) => {
          const wrong = off || marks.has(t.take);
          const tile = h("button", { type: "button", class: "take" + (wrong ? " wrong" : ""), "aria-pressed": String(wrong), disabled: off,
            title: wrong ? "Marked wrong: press to keep it" : "Press if this picture is wrong",
            "aria-label": `${head} ${i + 1}${wrong ? ", marked wrong" : ""}`,
            onclick: () => { if (marks.has(t.take)) marks.delete(t.take); else marks.set(t.take, "wrong"); draw(); } },
          h("img", { src: src(t.take), alt: "", loading: "lazy", class: t.width && t.width <= 512 ? "px" : null }));
          return h("div", { class: "take-cell" }, tile,
            !off && marks.has(t.take) ? reason(marks.get(t.take), (v) => marks.set(t.take, v), `Why ${head.toLowerCase()} ${i + 1} is wrong`)
              : h("span", { class: "faint take-ok" }, off ? "Turned down" : "Fine"));
        }));
      };
      all.addEventListener("change", () => { if (all.checked) none.set(kind, "wrong"); else none.delete(kind); draw(); });
      draw();
      return h("div", { class: "take-group" }, h("div", { class: "faint take-head" }, head), grid,
        h("div", { class: "take-none" }, h("label", { class: "toggle" }, all, noneLabel), allWhy));
    });
  const el = h("div", { class: "wrong-form" },
    h("p", { class: "muted" }, "These are real screenshots, captured automatically from the game by Picture Disc. Software suggests which ones to show, and a person checks every picture before it's published. Press any that's wrong: Liner Notes stops showing it here, and the next one, or another source's, takes its place."),
    ...groups,
    h("label", { class: "wrong-field" }, h("span", { class: "faint" }, "Anything else? (optional)"), words),
    h("p", { class: "note" }, "This stays on this install. To tell Picture Disc, use Share beside it at the foot of the page."));
  async function send() {
    const value = [...[...none].map(([kind, why]) => `${kind}:*:${why}`),
      ...fx.takes.filter((t) => marks.has(t.take) && !none.has(t.kind)).map((t) => `${t.kind}:${t.take}:${marks.get(t.take)}`)];
    if (!value.length) {
      if (!fx.correction) { toast("Press a picture that's wrong first."); return false; }
      corrected(await api("/api/corrections", { undo: fx.correction.id }), "Taken back: every picture shows again.");
      return true;
    }
    const out = await api("/api/corrections", { system: g.system, kind: "picture", subject: `sha1:${fx.sha1}`, value: value.join(" "), evidence: words.value });
    corrected(out, "Hidden on this install. Share at the foot of the page tells Picture Disc.");
    return true;
  }
  return { el, send };
}

// The corrections of a Wikidata game on its page's foot: "Corrected by you: never came out on the PSP. Undo".
function correctedLine(g) {
  const fix = g.frame_fix && g.frame_fix.correction;
  const list = ((g.corrected || {}).list || []).concat(fix ? [fix] : []).filter((x) => !x.aside);
  if (!list.length) return null;
  const state = (x) => (x.state === "agrees" ? " (the sources agree now)" : x.state === "waiting" ? " (waiting for its catalogue)" : "");
  const one = (x) => h("span", { title: `Corrected on ${fmtDay(x.at)}` }, `${x.says}${state(x)}. `);
  const undo = (x) => busyButton({ class: "linkish" }, "Undo", async () => {
    corrected(await api("/api/corrections", { undo: x.id }), "Taken back.");
  });
  // Nothing to share once the sources say so too.
  const share = (x) => (x.state === "agrees" ? null : [" · ", h("button", { class: "linkish", onclick: () => shareCorrection(x) }, "Share")]);
  const yours = list.filter((x) => x.source === "yours");
  const shared = list.filter((x) => x.source === "shared");
  // A shared one you set aside reads so, with Bring it back (the undo of your set-aside); one of
  // yours on the same thing already wins, so it gets no button.
  const asides = ((g.corrected || {}).list || []).filter((x) => x.source === "yours" && x.aside);
  const setAside = (x) => busyButton({ class: "linkish" }, "Set aside", async () => {
    corrected(await api("/api/corrections", { aside: x.id }), "Set aside on this install.");
  });
  const sharedOne = (x) => {
    const by = `Liner Notes' shared list${x.ref ? ` (${x.ref})` : ""}`;
    const aside = asides.find((y) => y.kind === x.kind && y.subject === x.subject);
    if (aside) {
      return [h("span", { title: `Set aside on ${fmtDay(aside.at)}` }, `Set aside: ${by} says it ${x.says}. `),
        busyButton({ class: "linkish" }, "Bring it back", async () => {
          corrected(await api("/api/corrections", { undo: aside.id }), "Brought back.");
        })];
    }
    const mine = yours.some((y) => y.kind === x.kind && y.subject === x.subject);
    return [`Corrected by ${by}: `, one(x), mine ? null : setAside(x)];
  };
  return h("p", { class: "provenance" },
    yours.length ? ["Corrected by you: ", ...yours.flatMap((x, i) => [i ? " · " : "", one(x), undo(x), share(x)])] : null,
    shared.map((x, i) => [i || yours.length ? " · " : "", ...sharedOne(x)]));
}

// Share: the correction drafted for the source that has it wrong, shown exactly as it will be sent, then opened
// in the user's own browser under their own account (corrections.share). Wikidata's go to QuickStatements, what
// no source can say to a GitHub issue for the shared list, and a kind may point at the dump lists too. Liner
// Notes posts nothing; the button only opens the draft.
async function shareCorrection(x) {
  const body = h("div", {}, h("p", { class: "muted" }, "Drafting it…"));
  const close = modal(h("h2", {}, "Share your correction"), body,
    h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: () => close() }, "Close")));
  let d;
  try { d = await api(`/api/corrections/share?id=${encodeURIComponent(x.id)}`); }
  catch (e) { body.replaceChildren(h("p", { class: "muted" }, e.message)); return; }
  const ext = (href, label, primary) => h("a", { class: primary ? "btn primary" : "btn", href, target: "_blank", rel: "noopener noreferrer" }, svg(ICON.ext), h("span", {}, label));
  const sent = (what, text) => h("details", { class: "file", style: "margin-top:10px" }, h("summary", {}, what), h("pre", { class: "key share-text" }, text));
  const parts = [h("p", { class: "muted" }, `${d.sentence || `${d.name} ${d.correction.says}`}. Liner Notes sends nothing itself: it opens a draft in your browser, under your own account, for you to read, change and send.`)];
  if (d.note) parts.push(h("p", { class: "note" }, d.note));
  const w = d.wikidata;
  if (w) {
    parts.push(h("h3", { class: "share-to" }, "On Wikidata"),
      h("p", { class: "muted" }, "Liner Notes reads this from Wikidata, so fixing it there fixes it for everyone. QuickStatements opens with it filled in; check it there and run it. Once Wikidata has it, the next catalogue read agrees with you."),
      h("dl", { class: "facts", style: "margin:12px 0" },
        h("dt", {}, "Item"), h("dd", {}, h("a", { href: `https://www.wikidata.org/wiki/${encodeURIComponent(w.item)}`, target: "_blank", rel: "noopener noreferrer" }, w.item)),
        ...w.statements.flatMap((s) => [h("dt", {}, { remove: "Take away", add: "Add", set: "Set" }[s.change] + " " + s.what.toLowerCase()), h("dd", {}, s.shown)]),
        w.reference ? [h("dt", {}, "Reference"), h("dd", {}, w.reference, h("span", { class: "faint" }, ", read today"))] : null),
      sent("The commands it runs", w.commands),
      h("div", { class: "row", style: "margin-top:12px" }, ext(w.url, "Open in QuickStatements", true)));
  }
  const r = d.report;
  if (r) {
    parts.push(h("h3", { class: "share-to" }, w ? "And to Liner Notes' shared list" : "To Liner Notes' shared list"),
      h("p", { class: "muted" }, "No source can say this, so it goes to the list every Liner Notes reads. GitHub opens a new issue with it filled in, under your GitHub account; whoever keeps the list checks it and adds the line."),
      h("dl", { class: "facts", style: "margin:12px 0" }, h("dt", {}, "Title"), h("dd", {}, r.title), h("dt", {}, "Label"), h("dd", {}, "corrections")),
      sent("What the issue says", r.body),
      h("div", { class: "row", style: "margin-top:12px" }, ext(r.url, "Open a GitHub issue", !w)));
  }
  if ((d.frames || []).length) {
    // One form a take: Picture Disc's takes one take an issue.
    parts.push(h("h3", { class: "share-to" }, "To Picture Disc"),
      h("p", { class: "muted" }, `Picture Disc keeps a list of frames people found wrong, which its next release leaves out for everyone. GitHub opens its wrong-frame form filled in, under your GitHub account${d.frames.length > 1 ? ", one for each picture" : ""}.`),
      ...d.frames.map((f, i) => h("div", { class: "share-frame" },
        h("dl", { class: "facts", style: "margin:12px 0 6px" }, h("dt", {}, "Title"), h("dd", {}, f.title),
          h("dt", {}, "Take"), h("dd", { class: "mono" }, f.take === "*" ? `none of its ${f.kind === "title" ? "title screens" : "gameplay pictures"}` : f.take),
          h("dt", {}, "Why"), h("dd", {}, (FRAME_REASONS.find(([k]) => k === f.reason) || [, f.reason])[1])),
        sent("What the issue says", f.words),
        h("div", { class: "row", style: "margin-top:10px" }, ext(f.url, d.frames.length > 1 ? `Open issue ${i + 1} of ${d.frames.length}` : "Open a GitHub issue", i === 0)))));
  }
  if (d.dumps.length) parts.push(dumpListsNote(d.dumps, "If a dump list flags it wrongly too, tell "));
  body.replaceChildren(...parts);
}

// "Tell No-Intro: DAT-o-MATIC, how to submit." for the dump lists a system's dumps come from.
function dumpListsNote(lists, lead) {
  return h("p", { class: "note", style: "margin-top:14px" }, lead, ...lists.flatMap((l, i) => [i ? "; or " : "", `${l.name}: `,
    ...l.links.flatMap((k, j) => [j ? ", " : "", h("a", { href: k.url, target: "_blank", rel: "noopener noreferrer" }, k.label)])]), ".");
}

// Under a system's games, and only when it has any, one line in the footer's voice: "4 corrections on the
// Super NES: 3 yours, 1 shared. See them" (corrections.of_system). It fills in after the page is drawn, so a
// system with none costs the page nothing it waits for; See them opens the list (systemFixesList).
function systemFixes(sys) {
  const line = h("p", { class: "provenance" });
  const foot = h("div", { class: "game-foot system-foot", hidden: true }, line);
  async function count() {
    const d = await api(`/api/corrections/system?system=${encodeURIComponent(sys.id)}&limit=0`).catch(() => null);
    foot.hidden = !d || !d.total;
    if (foot.hidden) return;
    const whose = d.yours && d.shared ? `: ${d.yours.toLocaleString()} yours, ${d.shared.toLocaleString()} shared`
      : d.yours ? (d.yours === 1 ? ", yours" : ", all yours") : d.shared === 1 ? ", from the shared list" : ", all from the shared list";
    line.replaceChildren(...[`${plural(d.total, "correction")} on the ${d.system.name}${whose}. `,
      d.check ? h("span", { class: "fix-check", title: "Said never to have come out here, though a verified dump joins the game all the same." },
        `${d.check.toLocaleString()} to check. `) : null,
      h("button", { class: "linkish", type: "button", onclick: () => systemFixesList(d, count) }, "See them")].filter(Boolean));
  }
  count();
  return foot;
}

// The list behind that line: each correction on one quiet row (the game, what it says, whose and when, and
// its state when it isn't simply applied) with Undo and Share for yours, Set aside or Bring it back for the
// shared list's. Those to check come first. Filters by whose and by name keep a long shared list (the Game
// Boy Color's runs to hundreds) as easy to read as a short one. `after` counts the footer's line again.
function systemFixesList(first, after) {
  const sys = first.system;
  const STEP = 60;
  let who = "", offset = 0, seq = 0, d = first;
  const rows = h("div", { class: "fix-rows" });
  const more = h("button", { class: "btn small", type: "button", style: "margin:14px auto 0;display:none" }, "Show more");
  const chipsBox = h("div", { class: "fix-chips", role: "group", "aria-label": "Show" });
  const q = h("input", { class: "text", type: "search", placeholder: "Filter by name", "aria-label": "Filter by name" });
  const search = h("div", { class: "fix-search" }, q);
  const close = modal(h("h2", {}, `Corrections on the ${sys.name}`),
    h("p", { class: "muted" }, "What you and Liner Notes' shared list say the sources have wrong here. Yours win over the shared list's, and one of the shared list's you disagree with can be set aside on this install. Each game's own page has them too."),
    chipsBox, search, rows, more,
    h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }), h("button", { class: "btn", type: "button", onclick: () => close() }, "Close")));
  function chips() {
    const one = (id, label, n) => n || id === who ? h("button", { class: `chip${id === who ? " accent" : ""}`, type: "button", "aria-pressed": String(id === who),
      onclick: () => { if (who !== id) { who = id; load(true); } } }, label, h("span", { class: "faint" }, n.toLocaleString())) : null;
    chipsBox.replaceChildren(...[one("", "All", d.total),
      d.yours && d.shared ? one("yours", "Yours", d.yours) : null,
      d.yours && d.shared ? one("shared", "Shared list", d.shared) : null,
      one("check", "To check", d.check)].filter(Boolean));
    chipsBox.hidden = chipsBox.children.length < 2;  // one chip filters nothing
    search.hidden = d.total <= 12;
  }
  const state = (x) => x.check ? h("span", { class: "fix-state check", title: "It says the game never came out here, but a verified dump of it joins it all the same. Check which is right." }, "a dump joins it")
    : x.state === "agrees" ? h("span", { class: "fix-state", title: "The sources say so too now. It is kept, in case they change back." }, "sources agree now")
    : x.state === "waiting" ? h("span", { class: "fix-state", title: "Its game isn't in what Liner Notes has read for this system yet. It applies once it is." }, "waiting")
    : x.state === "aside" ? h("span", { class: "fix-state", title: "You set it aside on this install." }, "set aside")
    : x.beaten ? h("span", { class: "fix-state", title: "A correction of yours on the same thing wins over it." }, "yours wins") : null;
  const act = (text, x, body, said) => busyButton({ class: "linkish", type: "button", "aria-label": `${text}: ${x.name}` }, text,
    async () => { done(await api("/api/corrections", body), said); });
  function row(x) {
    // Whose only where it tells something: always for yours (with its day), for the shared list's when yours
    // are in the list too or it came from an issue. A row with nothing more to say stays on one line.
    const by = x.source === "yours" ? `Yours, ${fmtDay(x.at)}` : d.yours || x.ref ? `Shared list${x.ref ? ` ${x.ref}` : ""}` : null;
    const note = [by, state(x)].filter(Boolean);
    const acts = x.source === "yours"
      ? [act("Undo", x, { undo: x.id }, "Taken back."),
        // Nothing to share once the sources say so too.
        x.state === "agrees" ? null : h("button", { class: "linkish", type: "button", "aria-label": `Share: ${x.name}`, onclick: () => shareCorrection(x) }, "Share")]
      : x.aside_id ? [act("Bring it back", x, { undo: x.aside_id }, "Brought back.")]
      : x.beaten ? [] : [act("Set aside", x, { aside: x.id }, "Set aside on this install.")];
    return h("div", { class: `fix-row${x.state === "aside" || x.state === "agrees" ? " quiet" : ""}` },
      h("div", { class: "grow" },
        x.key ? h("a", { href: itemHref(sys.id, x.key), onclick: () => close() }, h("b", {}, x.name)) : h("b", {}, x.name),
        " ", h("span", { class: "says" }, x.says.replace(` on the ${sys.name}`, " here")),
        note.length ? h("div", { class: "note" }, note.map((n, i) => [i ? " · " : null, n])) : null),
      h("div", { class: "fix-acts" }, acts.filter(Boolean).map((b, i) => [i ? " · " : null, b])));
  }
  async function load(reset) {
    const mine = ++seq;
    const from = reset ? 0 : offset;
    const got = await api(`/api/corrections/system?system=${encodeURIComponent(sys.id)}&who=${who}&q=${encodeURIComponent(q.value)}&offset=${from}&limit=${reset ? Math.max(STEP, offset) : STEP}`);
    if (mine !== seq) return;
    d = got;
    if (reset) rows.replaceChildren();
    rows.append(...d.list.map(row));
    offset = from + d.list.length;
    if (!d.shown) rows.replaceChildren(h("p", { class: "muted", style: "padding:10px 0" }, q.value ? "None match." : d.total ? "None of these now." : "No corrections left here."));
    more.style.display = offset < d.shown ? "flex" : "none";
    chips();
  }
  // After Undo, Set aside or Bring it back: the list and the footer's line counted again; a correction of the
  // dumps joins the system's games again in the background, as on a game's page.
  function done(out, said) {
    if (out && out.job) { toast(`${said.replace(/\.$/, "")}. Joining the games again…`); pollJobs(true); } else toast(said);
    load(true).catch((e) => toast(e.message));
    after();
  }
  let t;
  q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => load(true).catch((e) => toast(e.message)), 200); });
  more.addEventListener("click", () => load(false).catch((e) => toast(e.message)));
  chips();
  load(true).catch((e) => rows.replaceChildren(h("p", { class: "muted" }, e.message)));
}

// In the "No known dump" group: a quiet Not on the <system> under each card, which saves that the game never
// came out there (a not_on of yours) and turns into Undo, as Not interested does on a game's page. The card
// stays, dimmed, until the page is drawn again, when the game has left the group.
function noDumpCard(g) {
  const el = wantCard(g);
  let id = null;
  // A cover is narrow: "Not on the SNES" for the Super Nintendo Entertainment System, the whole name in its title.
  const where = g.system_name.length > 14 && g.short ? g.short : g.system_name;
  const b = busyButton({ class: "linkish not-on", type: "button", title: `Say ${g.name} never came out on the ${g.system_name}` },
    `Not on the ${where}`, async () => {
      if (id === null) {
        const out = await api("/api/corrections", { system: g.system, kind: "not_on", subject: g.qid });
        id = out.correction.id;
      } else {
        await api("/api/corrections", { undo: id });
        id = null;
      }
      el.classList.toggle("set-off", id !== null);
      b.textContent = id === null ? `Not on the ${where}` : "Undo";
      b.title = id === null ? `Say ${g.name} never came out on the ${g.system_name}` : `Take back: ${g.name} never came out on the ${g.system_name}`;
    });
  el.append(b);
  return el;
}

// On an install with IGDB set up, the "No known dump" group marks the games IGDB lists on their system
// (igdb_hint.py): a hint while reviewing that one may be there under another name, never stored. Asked
// for a few dozen cards at a time after they are drawn, since working out a name takes a moment; `on`
// runs once IGDB answers at all.
async function markIgdb(games, cards, on) {
  for (let i = 0; i < games.length; i += 40) {
    const part = games.slice(i, i + 40);
    let d;
    try { d = await api(`/api/igdb_hint?games=${encodeURIComponent(part.map((g) => `${g.system}:${g.qid}`).join(","))}`); }
    catch (e) { return; }
    if (!d.on) return;
    on();
    part.forEach((g, j) => {
      const name = d.known[`${g.system}:${g.qid}`];
      if (!name || !cards[i + j].isConnected) return;
      cards[i + j].querySelector(".not-on").before(h("span", { class: "igdb-hint",
        title: `IGDB lists ${name} on the ${g.system_name}. It may be in the dump lists under another name, or only on a compilation: a hint to look again, not proof.` },
        "IGDB lists it here"));
    });
  }
}

const igdbLede = (system) => ` A dot marks the ones IGDB lists ${system ? "here" : "on their system"} too: a hint to look for another name before you say it never came out.`;

// What a value a correction replaced says on hover, under its faint dotted underline (.fixed): who
// corrected it, when, and what the source has. null when no correction holds for it.
function fixedTitle(g, field) {
  const c = g.corrected;
  const col = { name: "label", year: "year" }[field];
  if (!c || !(col in c.fixed)) return null;
  const by = c.list.find((x) => x.kind === field && !x.aside && !x.state);
  const was = c.fixed[col];
  const who = by && by.source === "shared" ? "Liner Notes' shared list" : "you";
  const source = g.ref ? "The dump lists" : "Wikidata";
  return `Corrected by ${who}${by ? ` on ${fmtDay(by.at)}` : ""}. ${was ? `${source} ${g.ref ? "say" : "says"} ${was}.` : `${source} ${g.ref ? "give" : "gives"} none.`}`;
}

// A game Wikidata has no item for: the item drafted from what Liner Notes knows (newitem.py), opened in
// QuickStatements for the owner to check and run under their own Wikidata account. Liner Notes edits nothing.
async function newItem(query, name) {
  const body = h("div", {}, h("p", { class: "muted" }, "Drafting it…"));
  const close = modal(h("h2", {}, `Add ${name} to Wikidata`), body,
    h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }), h("button", { class: "btn", onclick: () => close() }, "Close")));
  let d;
  try { d = await api(`/api/new_item?${query}`); }
  catch (e) { body.replaceChildren(h("p", { class: "muted" }, e.message)); return; }
  if (d.exists) {
    body.replaceChildren(h("p", {}, "Wikidata has it already, as ",
      h("a", { href: `https://www.wikidata.org/wiki/${d.exists}`, target: "_blank", rel: "noopener noreferrer" }, d.exists),
      ". It needs matching, not making: use Find it on the game's page."));
    return;
  }
  const from = (s) => s.source ? h("span", { class: "faint" }, ` · from ${s.source}`) : null;
  const rows = [
    h("dt", {}, "Label"), h("dd", {}, d.label),
    h("dt", {}, "Description"), h("dd", {}, d.description),
    ...d.statements.flatMap((s) => [h("dt", {}, s.what), h("dd", {}, s.shown, from(s))]),
  ];
  const cited = d.statements.some((s) => s.cited);
  const unsourced = d.statements.some((s) => s.gamelist);
  body.replaceChildren(h("div", {},
    h("p", { class: "muted" }, "Wikidata has no item for this game yet. You can make one under your own Wikidata account: QuickStatements opens with it filled in from what Liner Notes knows. Check it there, change what you like, then run it. Once the item is there, the next catalogue read finds it and the game matches as usual."),
    h("dl", { class: "facts", style: "margin:16px 0" }, ...rows),
    d.todo.length ? h("p", { class: "note" }, "Left for you, as Liner Notes doesn't know their Wikidata items: ",
      ...d.todo.flatMap((t, i) => [i ? "; " : "", `${t.what.toLowerCase()} ${t.name} (${t.prop}, `,
        h("a", { href: t.search, target: "_blank", rel: "noopener noreferrer" }, "find its item"), ")"]),
      ". Add each in QuickStatements as one more line: LAST, the property and the item's Q-number, with a tab between.") : null,
    cited ? h("p", { class: "note" }, "Facts from ", h("a", { href: d.source.file, target: "_blank", rel: "noopener noreferrer" }, d.source.name),
      " carry it as their reference, with the day it was read.") : null,
    unsourced ? h("p", { class: "note" }, "Your library's gamelist has no public page to cite, so its facts go in without a reference. Add one if you can.") : null,
    h("details", { class: "file", style: "margin-top:12px" }, h("summary", {}, "The commands it runs"), h("pre", { class: "key" }, d.commands)),
    h("div", { class: "row", style: "margin-top:14px" },
      h("a", { class: "btn primary", href: d.url, target: "_blank", rel: "noopener noreferrer" }, svg(ICON.ext), h("span", {}, "Open in QuickStatements")))));
}

// -- a game you don't have ---------------------------------------------------------------------------
// Laid out as a game's page: Discover's cover, a title screen and a snap from libretro-thumbnails, the
// Wikipedia article and the credits, with Request in place of Send. Opening it reads its history now, as
// opening a game does. A game the library has on this system opens its own page instead.
route(/^\/item\/([^/]+)\/(Q\d+)$/, async ([system, qid]) => {
  // open=1: this is the page, so its history is read now if it is missing or stale. A card's preview leaves it out.
  const here = location.hash;
  const g = await api(`/api/item?system=${encodeURIComponent(system)}&qid=${encodeURIComponent(qid)}&open=1`);
  if (g.owned) {
    if (location.hash === here) location.replace(gameHref(g.owned)); // in place, so Back doesn't land here and bounce again
    return gameSkeleton();
  }
  if (g.adult_content) ADULT_MODE = g.adult_content;
  if (isAdultHidden(g)) {
    document.title = "Adult game · Liner Notes";
    return adultGate(g);
  }
  if (g.fetching) pollJobs(true);
  document.title = `${g.name} · Liner Notes`;
  // Picture Disc's takes first (title screen, then gameplay, each by rank), then what libretro may have for
  // a slot no take fills; one it turns out not to have leaves quietly. Opens on the gameplay.
  const frames = takeFrames(g).concat([["title", "Title screen"], ["snap", "In the game"]].filter(([kind]) => (g.fill || []).includes(kind))
    .map(([kind, label]) => ({ src: itemSrc(g, kind), label, fetched: true, snap: kind === "snap" })));
  const start = Math.max(0, frames.findIndex((f) => f.snap));

  const top = h("section", { class: "game-top" });
  const setTint = (img) => { const hue = img ? tint(img) : null; if (hue) top.style.setProperty("--tint", hue); };
  const by = Object.fromEntries(g.facts.map((f) => [f.prop, f.values]));
  const first = (p) => (by[p] && by[p].length ? by[p][0].text : "");
  const devs = [first("P178"), first("P123") && first("P123") !== first("P178") ? first("P123") : null].filter(Boolean).join(" / ");
  const meta = h("div", { class: "game-meta" }, h("div", {},
    h("span", {}, h("a", { href: `#/system/${encodeURIComponent(g.system)}/missing`, title: `${g.system_name} games you don't have` }, g.system_name)),
    fixedTitle(g, "year") ? h("span", { class: "fixed", title: fixedTitle(g, "year") }, g.year) : yearHere(g, g.year),
    devs ? h("span", {}, devs) : null,
    first("P136") ? h("span", {}, first("P136")) : null));
  const elsewhere = g.elsewhere.length ? h("div", { class: "also" }, "In your library on ",
    g.elsewhere.map((a, i) => [i ? ", " : "", h("a", { class: "local", href: gameHref(a.key) }, a.system_name)]), ".") : null;
  const mini = g.box ? h("img", { class: "mini", src: boxSrc(g), alt: "" }) : null;
  const miniWrap = mini && isAdultBlurred(g)
    ? markAdultMedia(h("span", { class: "adult-mini-wrap", onclick: () => revealAdult(g) }, mini), g, { pill: false })
    : mini;
  const titleBand = h("div", { class: "game-title" + (miniWrap ? "" : " no-mini") }, miniWrap,
    h("div", { class: "copy" }, h("h1", {}, fixedTitle(g, "name") ? h("span", { class: "fixed", title: fixedTitle(g, "name") }, g.name) : g.name), meta, elsewhere, compilationLine(g), standing(g)),
    itemActions(g));
  if (mini) mini.addEventListener("error", () => { (miniWrap || mini).remove(); titleBand.classList.add("no-mini"); });
  top.append(h("div", { class: "game-band" }, titleBand,
    spread(g, g.box ? "fetched" : null, frames, start, setTint, g.box ? boxSrc(g) : ""),
    frames.length ? carousel(g, [frames[start], ...frames.filter((f, i) => i !== start)]) : null));

  const people = g.facts.filter((f) => f.group === "people");
  const companies = g.facts.filter((f) => f.group === "companies");
  const work = g.facts.filter((f) => f.group === "work");
  const credits = [...companies, ...people];
  const notes = h("div", { class: "notes" });
  const chapters = h("div", { class: "notes chapters" }); // the article after its opening
  const side = h("aside", { class: "side" });
  const panel = (title, ...kids) => h("div", { class: "panel" }, h("h3", {}, title), ...kids);
  const kind = g.article ? "article" : g.facts.length ? "facts" : "plain";
  const why = itemNote(g);
  const reading = readingCard(g);
  if (kind === "article") {
    notes.append(...article(g, chapters));
    if (credits.length) side.append(panel("Credits", factList(credits, creditLink), fromWikidata(g.qid)));
  } else if (kind === "facts") {
    notes.append(factsSummary(g), reading || (why ? h("p", { class: "note history" }, why) : ""));
    if (credits.length) notes.append(h("section", { class: "credits" }, h("h2", { class: "sec" }, "Credits"), factList(credits, creditLink), fromWikidata(g.qid)));
  } else if (reading) notes.append(reading);
  if (g.releases.length) side.append(releasesPanel(g.releases, fromWikidata(g.qid)));
  side.append(...dumpPanels(g));
  if (work.length) side.append(panel("The work", factList(work, workLink), fromWikidata(g.qid)));
  if (g.links.length) side.append(furtherReading(g.links));

  return h("div", { class: "game" }, top,
    h("div", { class: "game-body" + (kind === "plain" && !reading ? " solo" : "") }, notes.children.length ? notes : null, chapters.children.length ? chapters : null, side),
    goFurther(g),
    h("div", { class: "game-foot" },
      kind === "plain" && why ? h("p", { class: "provenance" }, why) : null,
      h("p", { class: "provenance" }, `${MODE.library ? "Not in your library. " : ""}Wikidata lists it among ${g.system_name} games, as `,
        h("a", { href: `https://www.wikidata.org/wiki/${encodeURIComponent(g.qid)}`, target: "_blank", rel: "noopener noreferrer" }, g.qid), ". ",
        wrongLink(g)),
      correctedLine(g),
      readLine(g, { scope: "item", system: g.system, qid: g.qid }),
      (g.frames || []).length ? h("p", { class: "provenance" }, discCredit(g.frames, false)) : null,
      g.box || frames.some((f) => f.fetched) ? h("p", { class: "provenance" }, credit()) : null));
});

// -- a game only the dump lists know ---------------------------------------------------------------------
// Any of its dumps' sha1 names it: #/item/<system>/d-<12 or more of a sha1>. A quiet page of what the dumps
// and libretro's database say (when, where, by whom, under which names), with Request and Not interested as
// on a Wikidata game's. Once it joins a Wikidata game the page gives way to that one's; once a library file
// is one of its dumps, to the file's.
route(/^\/item\/([^/]+)\/(d-[0-9a-fA-F]{12,40})$/, async ([system, ref]) => {
  const here = location.hash;
  const g = await api(`/api/dump_item?system=${encodeURIComponent(system)}&ref=${encodeURIComponent(ref)}`);
  if (g.owned || g.item) {
    if (location.hash === here) location.replace(g.owned ? gameHref(g.owned) : itemHref(system, g.item));
    return gameSkeleton();
  }
  if (g.adult_content) ADULT_MODE = g.adult_content;
  if (isAdultHidden(g)) {
    document.title = "Adult game · Liner Notes";
    return adultGate(g);
  }
  document.title = `${g.name} · Liner Notes`;
  const d = g.dumps;
  const regions = d ? d.regions : [];
  const maker = g.developer && g.publisher && g.developer !== g.publisher ? `${g.developer} / ${g.publisher}` : g.developer || g.publisher;
  const meta = h("div", { class: "game-meta" }, h("div", {},
    h("span", {}, h("a", { href: `${sysHref(g.system)}/dumps`, title: `${g.system_name} games known from the dump lists` }, g.system_name)),
    g.year ? h("span", {}, fixedTitle(g, "year") ? h("span", { class: "fixed", title: fixedTitle(g, "year") }, g.year) : g.year) : null,
    regions.length ? h("span", {}, regions.length > 3 ? `${regions.slice(0, 2).join(", ")} and ${regions.length - 2} more` : regions.join(", ")) : null,
    maker ? h("span", {}, maker) : null,
    g.genre ? h("span", {}, g.genre) : null));
  // Picture Disc's takes, when a dump of it was captured: opens on the gameplay.
  const frames = takeFrames(g);
  const start = Math.max(0, frames.findIndex((f) => f.snap));
  const top = h("section", { class: "game-top" });
  const setTint = (img) => { const hue = img ? tint(img) : null; if (hue) top.style.setProperty("--tint", hue); };
  top.append(h("div", { class: "game-band" },
    h("div", { class: "game-title no-mini" },
      h("div", { class: "copy" }, h("h1", {}, fixedTitle(g, "name") ? h("span", { class: "fixed", title: fixedTitle(g, "name") }, g.name) : g.name), meta,
        g.language ? h("div", { class: "also" }, g.language, ".") : null),
      itemActions(g)),
    spread(g, null, frames, start, setTint, ""),
    frames.length ? carousel(g, [frames[start], ...frames.filter((f, i) => i !== start)]) : null));

  // One sentence of what is known, then what isn't.
  const where = regions.length ? ` in ${regions.length > 1 ? `${regions.slice(0, -1).join(", ")} and ${regions[regions.length - 1]}` : regions[0]}` : "";
  const by = maker ? `, from ${g.developer && g.publisher && g.developer !== g.publisher ? `${g.developer} for ${g.publisher}` : maker}` : "";
  const summary = h("p", { class: "summary" }, g.kind === "proto" || g.kind === "demo" || g.kind === "not_game"
    ? `${g.name} was dumped from a ${g.system_name} ${g.kind === "not_game" ? "cartridge or disc" : g.kind === "demo" ? "demo" : "prototype"}${g.year ? ` dated ${g.year}` : ""}${by}.`
    : `${g.name} came out on the ${g.system_name}${g.year ? ` in ${g.year}` : ""}${where}${by}.`);
  const notes = h("div", { class: "notes" }, summary,
    g.kind_note ? h("p", { class: "note history" }, g.kind_note) : null,
    h("p", { class: "note history" }, g.joined
      ? `Verified dumps of real copies are all Liner Notes shows of it until Wikidata files its item under the ${g.system_name}: there is no article, credits${frames.length ? "" : " or pictures"} here yet.`
      : `Verified dumps of real copies are all Liner Notes knows of it: Wikidata has no entry for it yet, so there is no article${frames.length ? " or credits" : ", credits or pictures"} here.`));
  const details = [["Released", g.year], ["Developer", g.developer], ["Publisher", g.publisher], ["Genre", g.genre],
    ["Languages", (g.language_names || []).join(", ")]].filter(([, v]) => v);
  const side = h("aside", { class: "side" }, ...dumpPanels(g),
    details.length ? h("div", { class: "panel" }, h("h3", {}, "Details"), h("dl", { class: "facts" }, details.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]))) : null);
  const source = d && d.sources.length ? d.sources.join(" and ") : "the dump lists";
  return h("div", { class: "game" }, top,
    h("div", { class: "game-body" }, notes, side),
    goFurther(g),
    h("div", { class: "game-foot" },
      h("p", { class: "provenance" }, `${MODE.library ? "Not in your library. " : ""}`,
        // MAME's list of machines gives its year and maker itself; No-Intro's and Redump's lean on libretro's.
        ...(source === "MAME" ? [`Known from MAME's list of the ${g.system_name}'s machines, year and maker with it. `]
          : [`Known from ${source}'s verified dumps for the ${g.system_name}; year and makers from `,
            h("a", { href: "https://github.com/libretro/libretro-database", target: "_blank", rel: "noopener noreferrer" }, "libretro-database"), ". "]),
        // A correction can join it to an item the system's catalogue doesn't list yet.
        ...(g.joined ? ["Corrected to Wikidata's ", h("a", { href: `https://www.wikidata.org/wiki/${encodeURIComponent(g.joined)}`, target: "_blank", rel: "noopener noreferrer" }, g.joined),
          `, which Wikidata doesn't file under the ${g.system_name} yet. `]
          : ["Wikidata has no entry for it yet: ",
            h("a", { href: `https://www.wikidata.org/w/index.php?search=${encodeURIComponent(g.name)}`, target: "_blank", rel: "noopener noreferrer" }, "look for it there"), " or ",
            h("a", { href: "#", onclick: (e) => { e.preventDefault(); newItem(`system=${encodeURIComponent(g.system)}&title=${encodeURIComponent(g.name)}`, g.name); } }, "add it"), ". "]),
        wrongLink(g)),
      correctedLine(g),
      frames.length ? h("p", { class: "provenance" }, discCredit(g.frames, false)) : null));
});

// Why a game you don't have has no history on its page yet. The history sync reads only the library, so
// this page's own reads are the only ones it gets: each time it is opened, when something is missing or stale.
function itemNote(g) {
  const st = g.history || {};
  if (g.article) return null;
  const title = (g.match.enwiki || "").replace(/\s*\([^)]*\)$/, "");
  const has = title ? `Wikipedia has an article on ${title}.` : "";
  if (!g.contact) return `${has} Add a contact on the Settings page and Liner Notes will read ${title ? "it and " : ""}the credits when you open this page.`.trim();
  if (readsNow(g)) return null;
  if (!st.facts_fetched) return `${has} Liner Notes couldn't read ${title ? "it or " : ""}the credits just now, and will try again when you open this page a little later.`.trim();
  if (!title) return `Wikipedia has no English article on ${g.name} yet.`;
  if (st.article_failed) return `${has} Reading it failed, so Liner Notes will try again later.`;
  return `${has} Liner Notes will read it when you open this page a little later.`;
}

// Request in place of Send: the button while nothing is asked for, then how the request is going, kept up to
// date while a plugin works on it. A wanted game offers what plugins add (requestActions) and can be taken
// off the list. "Needs you" leads to the Requests page. Once the game is filed under this item, the page
// gives way to the game's own.
function itemActions(g) {
  const box = h("div", { class: "actions" });
  const paint = (r) => {
    const rs = requestState(r);
    if (!rs) {
      // Without a library or a plugin that acts on requests there is nowhere for a request to go: reading is
      // the one action.
      // Nor for a game no dump list has on this system: nothing could fill it.
      const ask = !MODE.request ? [] : g.dumped === 0
        ? [h("span", { class: "nodump-note", title: "Wikidata files it here, but no verified dump of it is known for this system." },
            `No known dump for the ${g.system_name}`)]
        : [busyButton({ class: "btn primary", type: "button" }, h("span", {}, "Request"), async () => paint(await wantGame(g)))];
      box.replaceChildren(...ask, notInterested(g));
      const tog = adultToggle(g);
      if (tog) box.append(tog);
      return;
    }
    box.replaceChildren(h(rs.cls === "need" ? "a" : "span", { class: `spill ${rs.cls}`, href: rs.cls === "need" ? "#/requests" : null, title: r.detail || null },
      svg(rs.icon || ICON.down), rs.label));
    if (r.state === "wanted") {
      box.append(...pluginAll("requestActions", r, { system: g.system, title: g.name, qid: g.qid, id: r.id, item: true }));
      box.append(busyButton({ class: "btn ghost", type: "button" }, "Remove request", async () => {
        await api("/api/requests/cancel", { id: r.id });
        toast(`${g.name} is off your requests`);
        paint(null);
      }));
      if (r.detail) box.append(h("p", { class: "note", style: "flex-basis:100%" }, r.detail));
    }
    const tog = adultToggle(g);
    if (tog) box.append(tog);
    if (requestBusy(r)) watch();
  };
  // Asked every few seconds while the page shows it, and no longer once the page has gone.
  const watch = () => watchRequests(async () => {
    const now = (await api(`/api/requests/item?system=${encodeURIComponent(g.system)}&${g.ref ? "ref" : "qid"}=${encodeURIComponent(g.ref || g.qid)}`)).request;
    if (now && now.state === "done") {
      // Filed: the page gives way to the game's own, unless the reader is busy in it; then wait.
      if (editing()) return watch();
      return refreshInPlace();
    }
    paint(now);
  }, () => box.isConnected);
  paint(g.request);
  return box;
}

// Not interested, from the page as from the cover's hover; here it can be taken back too.
function notInterested(g) {
  return busyButton({ class: "btn ghost", type: "button" }, g.not_interested ? "Suggest it again" : "Not interested", async () => {
    await api("/api/not-interested", g.ref ? { system: g.system, ref: g.ref, on: !g.not_interested } : { qid: g.qid, on: !g.not_interested });
    g.not_interested = !g.not_interested;
    toast(g.not_interested ? `${g.name} won't be suggested again.` : `${g.name} can be suggested again.`);
    refreshInPlace();
  });
}

// -- requests ---------------------------------------------------------------------------------------
// Requests are a list of the games you want and always on. A plugin may work on one (plugins.py); its
// script adds its buttons and details through the hooks below.
let requestsTimer = null;

// One timer for the Requests page: while something is on its way it
// reloads the list (only the list, so a half-typed request survives), and
// waits while a dialog is open rather than giving up.
function watchRequests(reload, still = () => location.hash.split("?")[0] === "#/requests") {
  clearTimeout(requestsTimer);
  requestsTimer = setTimeout(() => {
    if (!still()) return;
    if (!$("#modal").hidden || !$("#lightbox").hidden) watchRequests(reload, still);
    else unasked(reload).catch(() => watchRequests(reload, still));
  }, 4000);
}

// A request on Discover, after Seerr's request cards: what was asked for, when, and how it is going.
function reqCard(r) {
  const rs = r.state === "done" ? { cls: "have", icon: ICON.check, label: "In your library" }
    : r.state === "failed" ? { cls: "failed", icon: ICON.alert, label: r.detail ? `Failed: ${r.detail}` : "Failed" }
    : requestState(r, { card: true });
  const pct = Math.round(r.progress || 0);
  const pic = r.game_key ? media({ key: r.game_key, art: r.art }) : r.box ? boxSrc(r) : null;
  const img = pic ? h("img", { src: pic, alt: "", loading: "lazy" }) : null;
  if (img) img.addEventListener("error", () => img.parentElement.remove());
  return h("a", { class: "rq", href: r.state === "done" && r.game_key ? gameHref(r.game_key) : "#/requests", title: r.detail || null },
    pic ? h("div", { class: "bg", style: `background-image:url("${pic}")` }) : null,
    h("div", { class: "in" },
      h("div", { class: "tx" },
        h("span", { class: "yy" }, r.system_name),
        h("span", { class: "tt" }, r.game || r.title),
        h("span", { class: "by" }, `Requested ${ago(r.created_at)}${r.device ? ` · then to ${r.device}` : ""}`),
        h("span", { class: `spill ${rs.cls}` }, svg(rs.icon || ICON.down), rs.label),
        rs.bar ? h("div", { class: "pb", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": "Progress" },
          h("i", { style: `width:${Math.max(2, Math.min(100, pct))}%` })) : null),
      img ? h("div", { class: "thumb" }, img) : null));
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
  const [list, syslist] = await Promise.all([api("/api/requests"), api("/api/requests/systems")]);
  const sys = h("select", { name: "system", "aria-label": "System" },
    h("option", { value: "" }, "Pick a system"),
    syslist.map((s) => h("option", { value: s.id, selected: s.id === params.get("system") }, s.name)));
  const title = h("input", { class: "text", name: "title", placeholder: "The game's name", "aria-label": "The game's name", autocomplete: "off", value: params.get("title") || null });
  const ask = h("button", { class: "btn primary" }, "Request");
  const form = h("form", { class: "request-form", onsubmit: async (e) => {
    e.preventDefault();
    if (!sys.value) return toast("Pick a system first");
    if (title.value.trim().length < 2) return toast("Type the game's name");
    if (ask.disabled) return;
    ask.disabled = true;
    try {
      await wantGame({ system: sys.value, name: title.value.trim(), qid: null });
      title.value = "";
      await reload();
    } catch (err) { toast(err.message); } finally { ask.disabled = false; }
  } },
    h("label", { class: "field" }, "System", sys),
    h("label", { class: "field" }, "Game", title),
    ask);
  const listBox = h("div", {});
  const panelsBox = h("div", {});
  let shown = []; // the rows on the page: {id, says, tr}
  async function reload(rows) {
    rows = rows || await api("/api/requests");
    // What plugins show under the list, each {node, busy}; one that fails is left out.
    const panels = (await Promise.all(pluginAll("requestsPanel", reload).map((p) => Promise.resolve(p).catch((e) => {
      console.error(e);
      return null;
    })))).filter(Boolean);
    panelsBox.replaceChildren(...panels.map((p) => p.node).filter(Boolean));
    // Only the rows that changed are drawn again, so what the reader has open or focused in the others stays.
    const now = rows.map((r) => ({ id: r.id, says: JSON.stringify(r), r }));
    if (now.length && now.length === shown.length && now.every((n, i) => n.id === shown[i].id)) {
      now.forEach((n, i) => {
        if (n.says === shown[i].says) { n.tr = shown[i].tr; return; }
        n.tr = requestRow(n.r, reload);
        shown[i].tr.replaceWith(n.tr);
      });
    } else {
      for (const n of now) n.tr = requestRow(n.r, reload);
      listBox.replaceChildren(now.length ? h("table", { class: "list" },
        h("thead", {}, h("tr", {}, h("th", {}, "Game"), h("th", {}, "State"), h("th", {}, ""))),
        h("tbody", {}, now.map((n) => n.tr))) :
        h("p", { class: "muted" }, "Nothing requested yet."));
    }
    shown = now;
    clearTimeout(requestsTimer);
    if (rows.some(requestBusy) || panels.some((p) => p.busy)) watchRequests(reload);
  }
  await reload(list);
  return h("div", {},
    h("h1", { class: "page-title" }, "Requests"),
    h("p", { class: "lede" }, "The games you want. A request waits here until the game turns up in your library, however it gets there, and then goes on to a device if you picked one."),
    h("div", { class: "panel" }, form,
      h("p", { class: "note", style: "margin-top:10px" }, "Or open a system and choose ", h("b", {}, "Games you don't have"), " to pick from everything Wikidata lists for it.")),
    h("div", { class: "panel requests", style: "margin-top:22px" },
      h("h3", { style: "font:600 20px var(--serif);margin-bottom:10px" }, "Wanted, on the way and done"),
      listBox),
    panelsBox);
});

// What is said under a request. Why it failed is for whoever runs the server, so it waits behind a click.
function requestNote(r) {
  if (!r.detail) return null;
  const why = r.state === "failed" ? r.detail : (/^Last fetch failed: (.+)$/s.exec(r.detail) || [])[1];
  return why ? h("details", { class: "note why" }, h("summary", {}, r.state === "failed" ? "Why it failed" : "The last try to fetch it failed"), why)
    : h("div", { class: "note" }, r.detail);
}

function requestRow(r, reload) {
  const act = (label, cls, fn) => busyButton({ class: `btn small ${cls}`, "aria-label": `${label} ${r.title}` }, label,
    async () => { if (await fn() !== false) await reload(); });
  const finished = ["done", "failed", "cancelled"].includes(r.state);
  const label = { wanted: "requested" }[r.state] || r.label || r.state;
  return h("tr", {},
    h("td", {},
      r.game_key ? h("a", { href: gameHref(r.game_key) }, r.game || r.title) : r.qid ? h("a", { href: itemHref(r.system, r.qid) }, h("b", {}, r.title)) : h("b", {}, r.title),
      h("div", { class: "note" }, [r.system_name, r.device ? `then to ${r.device}` : ""].filter(Boolean).join(" · "))),
    h("td", {},
      h("span", { class: `state ${requestBusy(r) ? "busy" : r.state}` }, label),
      requestNote(r),
      ...pluginAll("requestDetail", r, reload),
      h("div", { class: "note" }, ago(r.updated_at))),
    h("td", { class: "acts" },
      finished ? act("Clear", "ghost", () => api("/api/requests/cancel", { id: r.id }))
      : r.state === "wanted" ? [
        ...pluginAll("requestActions", r, { system: r.system, title: r.title, qid: r.qid, id: r.id, reload }),
        act("Remove", "ghost", async () => {
          if (!confirm(`Take ${r.title} off your requests?`)) return false;
          await api("/api/requests/cancel", { id: r.id });
        })]
      : act("Stop", "ghost", async () => {
        if (!confirm(`Stop working on ${r.title}? The game stays requested.`)) return false;
        await api("/api/requests/cancel", { id: r.id });
      })));
}

// Games you don't have, as covers, best known first: for one system or for every system at once.
route(/^\/system\/([^/]+)\/missing$/, async ([id], params) => wantPage(id, params));
route(/^\/missing$/, async (_m, params) => wantPage("", params));

async function wantPage(system, params) {
  const grid = h("div", { class: system ? "grid one-system" : "grid" });
  const count = h("span", { class: "muted" });
  const more = h("button", { class: "btn", style: "margin:20px auto 0;display:none" }, "Show more");
  const search = h("input", { class: "text", type: "search", placeholder: "Filter by name", "aria-label": "Filter by name", value: params.get("q") || "" });
  const orders = [system ? null : ["mixed", "Each system in turn"], ["rank", "By rank"], ["known", "Best known first"], ["name", "By name"]].filter(Boolean);
  const sort = h("select", { "aria-label": "Order" }, orders.map(([v, l]) => h("option", { value: v, selected: v === params.get("sort") }, l)));
  const stampSel = stampSelect(params.get("stamp") || "");
  const title = h("h1", { class: "page-title" }, MODE.library ? "Missing from your shelf" : "The best-known games");
  const lede = h("p", { class: "lede" });
  // The games no dump list has for their system: after the rest, in a group of their own, never requested.
  const noGrid = h("div", { class: system ? "grid one-system" : "grid" });
  const noMore = h("button", { class: "btn", style: "margin:20px auto 0;display:none" }, "Show more");
  const noCount = h("span", { class: "sub" });
  const noLede = h("p", { class: "lede" });
  const noBox = h("section", { class: "nodump", style: "display:none" },
    h("div", { class: "shelf-head" }, h("h2", {}, "No known dump"), noCount), noLede, noGrid, noMore);
  const query = (offset) => `/api/missing?system=${encodeURIComponent(system)}&q=${encodeURIComponent(search.value)}&sort=${sort.value}&stamp=${stampSel.value}&offset=${offset}`;
  let offset = 0, seq = 0, noOffset = 0, noSeq = 0, noOff = "", noShown = new Set(), igdbOn = false;
  let anew = true; // a first page is owed until one arrives, whatever failed on the way
  const before = drawnBefore("missing"), noBefore = drawnBefore("nodump");
  // The filters are kept in the address, as a shelf's are.
  function changed() {
    if (!grid.isConnected) return; // the reader left within the wait after a key
    const p = new URLSearchParams();
    if (search.value.trim()) p.set("q", search.value.trim());
    if (stampSel.value) p.set("stamp", stampSel.value);
    if (sort.value !== orders[0][0]) p.set("sort", sort.value);
    history.replaceState(history.state, "", `#${system ? `/system/${encodeURIComponent(system)}` : ""}/missing${p.toString() ? `?${p}` : ""}`);
    load(true).catch((e) => toast(e.message));
  }
  async function loadNo(reset) {
    const mine = ++noSeq;
    // A game said not to be on its system leaves the list, and where systems take turns the rest of its
    // system moves up: look again from the top for what isn't here yet.
    const off = reset ? "" : $$(".card", noGrid).flatMap((c, i) => c.classList.contains("set-off") ? [i] : []).join();
    const shown = new Set(reset ? [] : noShown), games = [];
    let at = off === noOff && !reset ? noOffset : 0, d;
    do {
      d = await api(`${query(at)}&nodump=1`);
      if (mine !== noSeq) return;
      at += d.games.length;
      for (const g of d.games) if (!shown.has(g.qid)) { shown.add(g.qid); games.push(g); }
    } while (d.games.length && at < d.total && games.length < 60);
    if (reset) noGrid.replaceChildren();
    [noOffset, noOff, noShown] = [at, off, shown];
    const where = d.system ? `the ${d.system.name}` : "your systems";
    noLede.textContent = `Wikidata files these under ${where}, but no verified dump of them is known there. Most came out on another system or never came out at all; a few go by another name in the dump lists, or only came out on a compilation. They aren't suggested, and can't be requested. When you know one never came out ${d.system ? "here" : "on its system"}, say so under its cover and it leaves this list.`;
    if (igdbOn) noLede.append(igdbLede(d.system));
    const cards = games.map(noDumpCard);
    noGrid.append(...cards);
    markIgdb(games, cards, () => {
      if (igdbOn || mine !== noSeq) return;
      igdbOn = true;
      noLede.append(igdbLede(d.system));
    });
    keepDrawn("nodump", noOffset, noGrid);
    noCount.textContent = plural(d.total, "game");
    noMore.style.display = noOffset < d.total ? "flex" : "none";
    noBox.style.display = d.total ? "" : "none";
  }
  async function load(reset) {
    const mine = ++seq;
    if (reset) {
      ++noSeq;
      noBox.style.display = "none";
    }
    anew = anew || reset;
    offset = anew ? 0 : $$(".card", grid).length; // a game passed on has left the server's list too
    const d = await api(query(offset));
    if (mine !== seq) return;
    reset = anew;
    anew = false;
    const after = " Games no verified dump backs on their console, handheld or arcade board wait at the end, in a group of their own.";
    if (d.system && !MODE.library) {
      title.textContent = `${d.system.name}: its games`;
      lede.replaceChildren(`Every ${d.system.name} game Wikidata lists, the best known first. `,
        h("a", { href: `#/system/${encodeURIComponent(system)}` }, "Back to the system"));
    } else if (d.system) {
      title.textContent = `${d.system.name}: games you don't have`;
      lede.replaceChildren(`Every ${d.system.name} game Wikidata lists that isn't on your server on any system, the best known first. `,
        h("a", { href: `#/system/${encodeURIComponent(system)}` }, "Back to the library"));
    } else if (!MODE.library) {
      lede.replaceChildren("Every game Wikidata lists for the systems you follow. How many Wikipedias write about a game decides its place within its system, and the systems take turns, so the NES isn't buried under the 2000s. Homebrew, hacks, bootlegs and games that never came out are left out." + after);
    } else {
      lede.replaceChildren("Every game Wikidata lists for your systems that isn't on your server. How many Wikipedias write about a game decides its place within its system, and the systems take turns, so the NES isn't buried under the 2000s. Homebrew, hacks, bootlegs and games that never came out are left out, and Settings chooses which systems to suggest from." + after);
    }
    if (reset) grid.replaceChildren();
    if (!d.catalog) {
      grid.replaceChildren(h("p", { class: "muted" }, MODE.library ? "Liner Notes hasn't read Wikidata's lists yet. Gather history on the Settings page first."
        : "Liner Notes hasn't read Wikidata's lists yet. They come with the reading in the background, once setup is finished."));
      count.textContent = "";
      more.style.display = "none";
      return;
    }
    grid.append(...d.games.map(wantCard));
    offset += d.games.length;
    keepDrawn("missing", offset, grid);
    count.textContent = plural(d.total, "game");
    more.style.display = offset < d.total ? "flex" : "none";
    if (!d.total) grid.replaceChildren(h("p", { class: "muted" }, search.value ? "No games match." : MODE.library ? "You have every game Wikidata lists." : "Wikidata lists no games here."));
    if (offset >= d.total && (reset || d.games.length)) await loadNo(true);  // the list is done: the group under it
  }
  let t;
  search.addEventListener("input", () => { clearTimeout(t); t = setTimeout(changed, 250); });
  for (const el of [sort, stampSel]) el.addEventListener("change", changed);
  more.addEventListener("click", () => load(false).catch((e) => toast(e.message)));
  noMore.addEventListener("click", () => loadNo(false).catch((e) => toast(e.message)));
  await load(true);
  while (offset < before && more.style.display !== "none") await load(false);
  while (noOffset && noOffset < noBefore && noMore.style.display !== "none") await loadNo(false);
  return h("div", {}, title, lede, h("div", { class: "filters" }, search, stampSel, sort, h("span", { class: "spacer" }), count), grid, more, noBox);
}

// -- devices ----------------------------------------------------------------------------------------
route(/^\/devices$/, async () => {
  const [list, key, transfers, models] = await Promise.all([api("/api/devices"), api("/api/devices/key"), api("/api/transfers"),
    api("/api/devices/models")]);
  DEV.list = list.map((d) => ({ id: d.id, name: d.name }));
  DEV.models = models;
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
      h("li", {}, "Add it here and press ", h("b", {}, "Check"), ", then ", h("b", {}, "Read its games"), "."),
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
    try { await api(path, { id: d.id }); toast(label); pollJobs(true); setTimeout(refreshUnasked, 2500, "#/devices"); }
    catch (e) { toast(e.message); }
  };
  const here = d.systems.reduce((n, x) => n + x.games, 0), others = here - d.systems.reduce((n, x) => n + x.known, 0);
  const el = h("div", { class: "panel device" },
    h("div", { class: "row" }, h("h3", {}, d.name), h("span", { class: "spacer" }), status),
    h("p", { class: "muted", style: "margin:6px 0 12px" }, `${d.user}@${d.host}:${d.port} · ${d.roms_path}${d.has_password ? " · signs in with a password" : ""}`),
    st.disks && st.disks.length ? diskMeters(st.disks, d.seen_at)
      : st.free ? h("p", { class: "note" }, `${fmtBytes(st.free)} free · last seen ${ago(d.seen_at)}`) : null,
    h("p", { class: "note" }, d.model || d.has ? `${d.model || "Described by hand"}${d.has ? ": " + d.has : ""}`
      : "No model set: every game is offered to it. Edit it to say which handheld it is."),
    d.systems.length ? h("ul", { class: "sys-counts", "aria-label": "Games on it by system" }, d.systems.map((s) =>
      h("li", { title: `${s.known.toLocaleString()} of them ${s.known === 1 ? "is" : "are"} in your library` },
        s.known ? h("a", { href: `#/on-devices?${new URLSearchParams(DEV.list.length > 1 ? { device: d.id, system: s.id } : { system: s.id })}` }, s.name) : h("span", {}, s.name),
        h("span", { class: "n" }, s.games.toLocaleString())))) :
      h("p", { class: "note" }, d.scanned_at ? "No games found on it." : "Not looked at yet."),
    others ? h("p", { class: "note" }, `${others.toLocaleString()} of its ${here.toLocaleString()} files aren't in your library, so they have no page here.`) : null,
    h("div", { class: "row", style: "margin-top:12px" },
      here > others ? h("a", { class: "btn small primary", href: `#/on-devices${DEV.list.length > 1 ? `?device=${d.id}` : ""}` }, "See its games") : null,
      h("button", { class: "btn small", onclick: act("/api/devices/probe", "Checking") }, "Check"),
      h("button", { class: "btn small", onclick: act("/api/devices/scan", "Reading its games") }, svg(ICON.scan), "Read its games"),
      h("button", { class: "btn small", onclick: () => planModal(d) }, "What suits it"),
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

// Space on each card a device has in it, one row a card, the one holding its ROM folder first: its
// name, a bar of what is used, what is free. The bar wears the card's colour from Storage, turning
// amber when nearly full and red when full.
function diskMeters(disks, seenAt) {
  // Knulli's own partition is SHARE; a card with no label of its own mounts as NO_LABEL.
  const name = (k) => {
    const last = k.path.split("/").pop();
    return (k.card && k.card.name) || (!k.path.startsWith("/media/") ? "Games card"
      : last === "SHARE" ? "System card" : /^no[_ ]?label$/i.test(last) ? "Second card" : last);
  };
  const rows = [...disks].sort((a, b) => b.main - a.main).map((k) => {
    const total = k.used + k.free;
    const pct = total ? (100 * k.used) / total : 0;
    const level = pct >= 98 ? "out" : pct >= 90 ? "low" : "";
    const games = k.games ? plural(k.games, "game") : "";
    const label = h("b", {}, name(k));
    return h("li", { class: `disk${level ? " " + level : ""}`, style: k.card ? `--h:${k.card.hue}` : null,
      title: `${name(k)} (${k.path}): ${fmtBytes(k.used)} used, ${fmtBytes(k.free)} free of ${fmtBytes(k.size)}` },
      h("div", { class: "nm" }, svg(CARD_ICON),
        h("div", {}, k.card && k.known ? h("a", { class: "local", href: `#/storage/card/${k.card.id}` }, label) : label,
          // A game on two cards is counted once, on the one it plays from: no count rather than "none".
          ((t) => t ? h("small", {}, t) : null)([games, k.main && disks.length > 1 ? "ROM folder" : ""].filter(Boolean).join(" · ")))),
      h("div", { class: "bar", role: "meter", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.round(pct),
        "aria-label": `${name(k)}, ${Math.round(pct)}% used` }, h("i", { style: `width:${Math.max(pct, 1).toFixed(1)}%` })),
      h("div", { class: "fig" }, h("div", {}, h("b", {}, fmtBytes(k.free)), ` free of ${fmtBytes(k.size)}`),
        level ? h("div", { class: "tag" }, h("i"), level === "out" ? "Full" : "Nearly full") : null));
  });
  return h("div", { class: "disks-wrap" },
    h("ul", { class: "disks", "aria-label": "Space on its cards" }, rows),
    h("p", { class: "note" }, `As of ${ago(seenAt)}. Check to read it again.`));
}

function deviceForm(d, key, done) {
  const f = (name, label, value, attrs = {}) => h("label", { class: "field" }, label, h("input", { class: "text", name, value: value ?? "", ...attrs }));
  const folders = h("textarea", { name: "folders", rows: 3, placeholder: '{"arcade": "fbneo"}' }, d.folders && Object.keys(d.folders).length ? JSON.stringify(d.folders) : "");
  const form = h("form", { class: "form-grid", onsubmit: async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    data.profile = {};
    for (const k of Object.keys(data)) if (k.startsWith("p_")) { data.profile[k.slice(2)] = data[k]; delete data[k]; }
    try {
      data.folders = data.folders.trim() ? JSON.parse(data.folders) : {};
    } catch (err) { return toast("Folder overrides must be JSON, like {\"arcade\": \"fbneo\"}"); }
    if (d.id) data.id = d.id;
    if (form.dataset.saving) return;
    form.dataset.saving = "1";
    try { await api("/api/devices", data); toast("Saved"); if (done) done(); render(); }
    catch (err) { toast(err.message); }
    finally { form.dataset.saving = ""; }
  } },
    f("name", "Name", d.name, { required: true, placeholder: "RG35XX Plus" }),
    f("host", "Address", d.host, { required: true, placeholder: "192.168.1.40 or knulli.local" }),
    f("user", "User", d.user || "root"),
    f("port", "SSH port", d.port || 22, { type: "number", min: 1, max: 65535 }),
    f("roms_path", "ROM folder", d.roms_path || "/userdata/roms"),
    f("password", "Password (only if the key is refused)", "", { type: "password", autocomplete: "new-password",
      placeholder: d.has_password ? "Saved (type a new one to replace it)" : "Leave empty to use the key" }),
    d.has_password ? h("label", { class: "toggle", style: "align-self:end" }, h("input", { type: "checkbox", name: "forget_password" }), "Forget the saved password") : null,
    profileFields(d.profile || {}),
    h("label", { class: "field", style: "grid-column:1/-1" }, "Folder overrides (optional, JSON: system id to folder name)", folders),
    h("div", { class: "row", style: "grid-column:1/-1" }, h("button", { class: "btn primary" }, d.id ? "Save" : "Add device"),
      d.id ? h("button", { class: "btn ghost", type: "button", onclick: async () => { await api("/api/devices/forget-host-key", { id: d.id }); toast("Host key forgotten"); } }, "Forget host key") : null));
  form.addEventListener("input", () => { form.dataset.dirty = "1"; });
  return form;
}

// Which handheld it is, for what suits it (needs.py): a known model, or what it has, said by hand.
function profileFields(p) {
  const models = (DEV.models && DEV.models.models) || [];
  const custom = h("div", { class: "form-grid", style: "grid-column:1/-1", hidden: p.model !== "custom" },
    h("label", { class: "field" }, "Analog sticks", h("select", { name: "p_sticks" },
      [0, 1, 2].map((n) => h("option", { value: n, selected: (p.sticks || 0) === n }, String(n))))),
    h("label", { class: "field" }, "Screens", h("select", { name: "p_screens" },
      [1, 2].map((n) => h("option", { value: n, selected: (p.screens || 1) === n }, String(n))))),
    ...[["touch", "Touchscreen"], ["keyboard", "Keyboard"], ["mouse", "Mouse"], ["analog_triggers", "Analog triggers"],
      ["mic", "Microphone"], ["motion", "Motion sensing"]].map(([k, label]) =>
      h("label", { class: "toggle" }, h("input", { type: "checkbox", name: `p_${k}`, value: "1", checked: !!p[k] }), label)));
  const sel = h("select", { name: "p_model" },
    h("option", { value: "", selected: !p.model }, "Not set (offer it every game)"),
    models.map((m) => h("option", { value: m.id, selected: p.model === m.id }, `${m.name} (${m.has})`)),
    h("option", { value: "custom", selected: p.model === "custom" }, "Another: say what it has"));
  sel.addEventListener("change", () => { custom.hidden = sel.value !== "custom"; });
  return h("div", { style: "grid-column:1/-1;display:contents" },
    h("label", { class: "field", style: "grid-column:1/-1" }, "Model (decides which games suit it)", sel), custom);
}

// What of the library suits a device by its profile, system by system, and how to write it to a card.
async function planModal(d) {
  const body = h("div", {}, h("p", { class: "muted" }, "Working it out…"));
  modal(h("h2", {}, `What suits ${d.name}`), body);
  let plan;
  try { plan = await api(`/api/devices/plan?id=${d.id}`); }
  catch (e) { return body.replaceChildren(h("p", { class: "muted" }, e.message)); }
  const left = plan.systems.reduce((n, s) => n + s.left_out, 0);
  body.replaceChildren(
    h("p", { class: "muted" }, plan.device.model
      ? `${plan.games.length.toLocaleString()} games, ${fmtBytes(plan.bytes)}. ${left.toLocaleString()} left out because they won't play on it.`
      : `No model is set, so every game counts: ${plan.games.length.toLocaleString()} games, ${fmtBytes(plan.bytes)}. Edit the device to say which handheld it is.`),
    h("table", { class: "list" }, h("thead", {}, h("tr", {}, h("th", {}, "System"), h("th", {}, "Games"), h("th", {}, "Size"), h("th", {}, "Left out"))),
      h("tbody", {}, plan.systems.map((s) => h("tr", {},
        h("td", {}, s.name, h("div", { class: "note" }, `roms/${s.folder}`)),
        h("td", {}, s.games.toLocaleString(), s.awkward ? h("div", { class: "note" }, `${s.awkward.toLocaleString()} awkward`) : null),
        h("td", {}, fmtBytes(s.bytes)),
        h("td", {}, s.left_out ? s.left_out.toLocaleString() : "", s.why.map((w) => h("div", { class: "note" }, `${w.games.toLocaleString()}: ${w.reason}`)),
          s.doubles ? h("div", { class: "note" }, `${s.doubles.toLocaleString()} more share a file name with one that goes`) : null))))),
    h("p", { class: "note", style: "margin-top:12px" }, "To fill a card for its second slot in a computer, run this where Liner Notes runs and unpack it onto the card:"),
    h("pre", { class: "key" }, `python3 -m linernotes card ${d.id} | tar -x -C /path/to/card`));
}

// -- storage ----------------------------------------------------------------------------------------
// Where games sit (storage.py): the library at home, and the cards you've named, each drawn as an SD
// card with a paper label. A card is read only when you ask: Fill a card, in Chrome or Edge, reads it
// through the File System Access API and copies straight from the library what it lacks.
const CARD_HUES = [214, 6, 140, 35, 280, 50, 330, 180];
const CARD_SIZES = [8, 16, 32, 64, 128, 256, 512, 1000];
const LABEL_FILE = ".liner-notes-card";
// Sizes as printed on cards and disks: a thousand, not 1,024.
const fmtSize = (n) => (n >= 1e12 ? `${(n / 1e12).toFixed(1)} TB` : n >= 1e9 ? `${(n / 1e9).toFixed(n < 1e10 ? 1 : 0)} GB`
  : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : `${Math.max(1, Math.round((n || 0) / 1e3))} KB`);
const capLabel = (n) => (!n ? "" : n >= 1e12 ? `${+(n / 1e12).toFixed(1)} TB` : `${Math.round(n / 1e9)} GB`);
const capBig = (n) => (!n ? "" : n >= 1e12 ? `${+(n / 1e12).toFixed(1)}T` : String(Math.round(n / 1e9)));
const sdHref = (c) => `#/storage/card/${c.id}`;
const dayWord = (t) => {
  const d = new Date(t * 1000), now = new Date();
  const days = Math.round((new Date(now.toDateString()) - new Date(d.toDateString())) / 864e5);
  return days === 0 ? `today at ${fmtClock(t)}` : days === 1 ? "yesterday"
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: days > 300 ? "numeric" : undefined });
};
const seenLine = (c) => (!c.seen_at ? "Not read yet" : c.seen_by === "browser"
  ? `Seen through a browser on ${c.seen_where}, ${dayWord(c.seen_at)}` : `Seen in ${c.seen_where} (over SSH), ${dayWord(c.seen_at)}`);

// The card itself: a label with its name, size and what it's for, and a gauge of how full it is
// (amber for what the next fill adds).
function sdCard(c, { add = 0, blank = false } = {}) {
  const pct = (n) => Math.min(100, (100 * n) / c.capacity).toFixed(1);
  const gauge = c.capacity ? h("div", { class: "gauge", title: `${fmtSize(c.used || 0)} of ${capLabel(c.capacity)} used` },
    h("i", { style: `width:${pct(c.used || 0)}%` }), add ? h("b", { style: `width:${pct(add)}%` }) : null) : null;
  return h("div", { class: "sdw", style: `--h:${c.hue ?? 40}` },
    h("div", { class: `sd${blank ? " blank" : ""}`, role: "img", "aria-label": blank ? "A card with no label" : `${c.name}, ${capLabel(c.capacity) || "SD card"}` },
      h("div", { class: "pins" }, Array.from({ length: 8 }, () => h("i"))), h("div", { class: "grip" }),
      h("div", { class: "stk" }, blank ? h("div", { class: "nm" }, "no label") : [
        h("div", { class: "nm" }, c.name),
        h("div", { class: "cap" }, [capLabel(c.capacity), c.device].filter(Boolean).join(" · ")),
        h("div", { class: "big" }, capBig(c.capacity)), gauge])));
}

const CARD_ICON = '<path d="M7 3h8l4 4v14H7z"/><path d="M9.5 3v3M12 3v3M14.5 3v3"/>';
const HOME_ICON = '<path d="M4 11 12 4l8 7v9h-5v-6H9v6H4z"/>';

route(/^\/storage$/, async () => {
  const s = await api("/api/storage");
  document.title = "Storage · Liner Notes";
  const lib = s.library;
  const top = lib.systems.slice(0, 36);
  const most = (top[0] && top[0].bytes) || 1;
  const home = h("section", { class: "home" },
    h("div", {}, h("span", { class: "pill-s" }, svg(HOME_ICON), "At home"),
      h("h2", {}, "The library"),
      h("p", { class: "muted", style: "margin:6px 0 0" }, "The home copy every card holds a part of, chosen by what the card is for."),
      h("div", { class: "stats" },
        h("div", {}, h("b", {}, lib.games.toLocaleString()), h("span", {}, "files")),
        h("div", {}, h("b", {}, fmtSize(lib.bytes)), h("span", {}, "in all")),
        h("div", {}, h("b", {}, lib.systems.length), h("span", {}, "systems")),
        lib.disk ? h("div", {}, h("b", {}, fmtSize(lib.free)), h("span", {}, "free where it sits")) : null)),
    h("div", {},
      h("div", { class: "spines", role: "img", "aria-label": `Systems by size: ${top.slice(0, 5).map((x) => `${x.name} ${fmtSize(x.bytes)}`).join(", ")}` },
        top.map((x) => h("i", { style: `--h:${hueOf(x.id)};flex-grow:${Math.max(x.bytes, most / 250)};height:${(28 + 72 * Math.sqrt(x.bytes / most)).toFixed(1)}%`,
          title: `${x.name}: ${fmtSize(x.bytes)}` }))),
      h("div", { class: "spine-key" }, top.slice(0, 6).map((x) => h("span", { style: `--h:${hueOf(x.id)}` }, `${x.name} ${fmtSize(x.bytes)}`)))));
  const objs = s.cards.map((c) => h("a", { class: "obj", href: sdHref(c) }, sdCard(c),
    h("span", { class: "t" }, c.name),
    h("span", { class: "s" }, c.device_id
      ? ["Filled for ", h("b", {}, c.device), c.seen_at ? (c.missing ? ` · ${c.missing.toLocaleString()} to add` : " · up to date") : ""]
      : "Filled for nothing yet", h("br"), seenLine(c))));
  return h("div", {},
    h("h1", { class: "page-title" }, "Storage"),
    h("p", { class: "lede" }, "Where your games sit: the library at home, and every card you've named. A card is read only when you ask, so each shows how it was when last seen."),
    home,
    h("div", { class: "shelf-head" }, h("h2", {}, "The crate"),
      h("span", { class: "sub" }, s.cards.length ? `${plural(s.cards.length, "card")} · as last seen` : "No cards yet"),
      h("a", { class: "all", href: "#/storage/fill" }, "Fill a card", svg(ICON.next))),
    h("div", { class: "crate" }, objs,
      h("a", { class: "slot", href: "#/storage/fill" }, svg(ICON.plus), h("b", {}, s.cards.length ? "Another card?" : "Your first card"),
        "Put it in this computer's reader and fill it from here.")),
    h("p", { class: "note", style: "margin-top:26px;max-width:80ch" }, "Cards are never searched for. A card is read when you fill it here in Chrome or Edge. A handheld has no games of its own: it plays whatever card is in it."));
});

// A card's page: the card as the cover, its plan as a tally, what's on it as a track listing.
route(/^\/storage\/card\/([0-9a-f]{8,32})$/, async ([id]) => {
  const c = await api(`/api/card?id=${id}`);
  document.title = `${c.name} · Liner Notes`;
  const p = c.plan;
  const free = c.capacity ? Math.max(0, c.capacity - c.used) : 0;
  const top = h("div", { class: "game-top", style: `--tint:hsl(${c.hue} 40% 13%)` }, h("div", { class: "game-band" },
    h("div", { class: "card-top" }, sdCard(c, { add: p ? p.missing.bytes : 0 }),
      h("div", { class: "game-title", style: "margin:0" }, h("div", { class: "copy" },
        h("div", { class: "pill-s", style: "margin-bottom:10px" }, "SD card"),
        h("h1", {}, c.name),
        h("div", { class: "game-meta" }, h("div", {}, [capLabel(c.capacity), c.files ? `${c.games.toLocaleString()} games` : "",
          c.files ? `${fmtSize(c.used)} used` : "", c.capacity && c.files ? `${fmtSize(free)} free` : ""].filter(Boolean).map((t) => h("span", {}, t)))),
        h("p", { class: "muted", style: "margin:12px 0 0;max-width:62ch" },
          c.device_id ? ["Filled for the ", h("a", { class: "local", href: "#/devices" }, c.device), ". "] : "Filled for nothing yet. ",
          `${seenLine(c)}.`),
        h("div", { class: "actions row", style: "margin-top:16px" },
          h("a", { class: "btn primary", href: "#/storage/fill" }, svg(ICON.down), "Fill from this browser"),
          h("button", { class: "btn", onclick: () => editCard(c) }, c.device_id ? "Change what it's for" : "Choose what it's for"),
          h("button", { class: "btn ghost", onclick: () => editCard(c) }, "Rename")))))));
  const notes = h("div", { class: "notes" });
  if (p) {
    const fits = c.files ? `${c.name} holds ${(p.games - p.missing.count).toLocaleString()} of the ${p.games.toLocaleString()} games that suit the ${c.device}.`
      : `${p.games.toLocaleString()} games suit the ${c.device}, ${fmtSize(p.bytes)} in all. Nothing has been read from ${c.name} yet.`;
    const left = p.left_out.reduce((n, s) => n + s.games, 0);
    const mini = (title, items, more, line) => (items.length ? h("div", {}, h("h3", {}, title),
      h("ul", { class: "mini-list" }, items.slice(0, 5).map(line), more > 5 ? h("li", { class: "faint" }, `and ${(more - 5).toLocaleString()} more`) : null)) : null);
    notes.append(h("h2", { class: "sec" }, "Against its plan"),
      h("p", { class: "summary" }, fits, c.files && p.missing.count ? ` ${plural(p.missing.count, "game")} would come on with the next fill.` : "",
        p.gone.count ? ` ${plural(p.gone.count, "game")} on it ${p.gone.count === 1 ? "is" : "are"} no longer in the library.` : ""),
      h("div", { class: "tally" },
        h("div", { class: p.missing.count ? "miss" : "zero" }, h("b", {}, p.missing.count.toLocaleString()), h("span", {}, "to add"), h("small", {}, fmtSize(p.missing.bytes))),
        h("div", { class: p.gone.count ? "gone" : "zero" }, h("b", {}, p.gone.count.toLocaleString()), h("span", {}, "no longer in the library"), h("small", {}, p.gone.count ? fmtSize(p.gone.bytes) : "on the card, gone from home")),
        h("div", { class: "left" }, h("b", {}, left.toLocaleString()), h("span", {}, "left out"), h("small", {}, `won't play on the ${c.device}`))),
      h("div", { class: "lists" },
        // A few games by name; many, by system, which says more at a glance.
        ...[["To add", p.missing], ["No longer in the library", p.gone]].map(([title, x]) => (x.count > 8 && x.systems.length > 1
          ? mini(title, x.systems, x.systems.length, (s) => h("li", {}, h("span", {}, h("b", {}, s.games.toLocaleString()), ` ${s.name}`), h("small", {}, fmtSize(s.bytes))))
          : mini(title, x.items, x.count, (g) => h("li", {}, h("span", {}, g.name), h("small", {}, g.system))))),
        mini("Left out, won't play there", p.left_out, p.left_out.length, (s) => h("li", {}, h("span", {}, h("b", {}, s.games.toLocaleString()), ` ${s.name}`), h("small", {}, s.why)))));
  } else {
    notes.append(h("h2", { class: "sec" }, "What it's for"),
      h("p", { class: "summary" }, `Say which handheld ${c.name} is for, and Liner Notes fills it with the games that suit that handheld and leaves out what won't play there. The card can still go in any handheld.`),
      h("button", { class: "btn primary", onclick: () => editCard(c) }, "Choose what it's for"));
  }
  if (c.tracks.length) {
    notes.append(h("h2", { class: "sec", style: "margin-top:34px" }, "On the card"),
      h("ol", { class: "tracks" }, c.tracks.map((t) => h("li", {}, h("span", {}, t.name), h("span", { class: "d" }),
        h("small", {}, `${t.games.toLocaleString()} · ${fmtSize(t.bytes)}`, t.add ? [" · ", h("span", { class: "plus" }, `+${t.add.toLocaleString()}`)] : "")))),
      h("p", { class: "note" }, `As read ${c.seen_at ? dayWord(c.seen_at) : ""}.${p && p.missing.count ? " Amber is what the next fill adds." : ""}`));
  }
  const side = h("aside", { class: "side" },
    h("div", { class: "panel" }, h("h3", {}, "The card"), h("dl", { class: "facts" },
      c.capacity ? [h("dt", {}, "Size"), h("dd", {}, capLabel(c.capacity))] : null,
      h("dt", {}, "Used"), h("dd", {}, c.files ? fmtSize(c.used) : "Not read yet"),
      c.capacity && c.files ? [h("dt", {}, "Free"), h("dd", {}, `about ${fmtSize(free)}`)] : null,
      h("dt", {}, "Last filled"), h("dd", {}, c.filled_at ? `${dayWord(c.filled_at)}, from ${c.filled_where}` : "Not from here yet"))),
    h("div", { class: "panel" }, h("h3", {}, "Last seen"), h("p", { style: "margin:0;font:16px/1.45 var(--serif)" }, `${seenLine(c)}.`),
      c.seen_by === "browser" ? h("p", { class: "note", style: "margin:6px 0 0" }, "Seen through a browser, so the server never tries to reach it. Fill it from a browser again to bring this up to date.") : null),
    c.device_id ? h("div", { class: "panel" }, h("h3", {}, "Filled for"),
      h("a", { class: "minicard", href: "#/devices" }, h("span", { class: "ico" }, svg(ICON.handheld)), h("span", {}, h("b", {}, c.device), h("small", {}, "decides what belongs on it"))),
      h("p", { class: "note", style: "margin:10px 0 0" }, "What it's for decides the plan. The card can still go in any handheld.")) : null,
    h("div", { class: "panel" }, h("h3", {}, "How it's known"), h("dl", { class: "facts" },
      h("dt", {}, "Label"), h("dd", {}, h("code", {}, `${LABEL_FILE} · ${c.id.slice(0, 8)}`)))),
    h("div", { class: "panel" }, h("button", { class: "btn small ghost danger", onclick: async () => {
      if (!confirm(`Forget ${c.name}? Nothing on the card is touched.`)) return;
      await api("/api/cards/forget", { id: c.id }); location.hash = "#/storage";
    } }, "Forget this card"), h("p", { class: "note" }, "Nothing on the card is touched.")));
  return h("div", {}, top, h("div", { class: "game-body" }, notes, side));
});

// Name, colour, size and what it's for: the same fields name a new card and change a known one.
function cardFields(c, devices) {
  const sizes = c.capacity && !CARD_SIZES.includes(Math.round(c.capacity / 1e9)) ? [...CARD_SIZES, Math.round(c.capacity / 1e9)].sort((a, b) => a - b) : CARD_SIZES;
  return [
    h("label", { class: "field" }, "Its name", h("input", { class: "text", name: "name", required: true, maxlength: 40, value: c.name || "", placeholder: "Blue 128" })),
    h("label", { class: "field" }, "Its size", h("select", { name: "capacity" },
      h("option", { value: "0", selected: !c.capacity }, "Not sure"),
      sizes.map((g) => h("option", { value: String(g * 1e9), selected: Math.round((c.capacity || 0) / 1e9) === g }, g >= 1000 ? `${g / 1000} TB` : `${g} GB`)))),
    h("fieldset", { class: "field", style: "grid-column:1/-1;border:0;padding:0;margin:0" }, h("legend", {}, "Its colour"),
      h("div", { class: "swatches" }, CARD_HUES.map((hue, i) => h("label", { style: `--h:${hue}`, title: `Colour ${i + 1}` },
        h("input", { type: "radio", name: "hue", value: String(hue), checked: (c.hue ?? CARD_HUES[0]) === hue, "aria-label": `Colour ${i + 1}` }))))),
    h("label", { class: "field", style: "grid-column:1/-1" }, "What it's for", h("select", { name: "device_id" },
      devices.map((d) => h("option", { value: String(d.id), selected: c.device_id === d.id }, d.name)),
      h("option", { value: "", selected: !c.device_id }, "Nothing yet: just keep track of it"))),
  ];
}
const cardData = (form) => {
  const d = Object.fromEntries(new FormData(form));
  return { name: d.name.trim(), capacity: +d.capacity || 0, hue: +(d.hue ?? CARD_HUES[0]), device_id: d.device_id ? +d.device_id : null };
};

function editCard(c) {
  const form = h("form", { class: "form-grid", onsubmit: async (e) => {
    e.preventDefault();
    try { await api("/api/cards", { card: c.id, ...cardData(form) }); close(); toast("Saved"); render({ quiet: true }); }
    catch (err) { toast(err.message); }
  } }, cardFields(c, c.devices),
    h("p", { class: "note", style: "grid-column:1/-1;margin:0" }, "The label on the card takes the new name the next time you fill it."),
    h("div", { class: "row", style: "grid-column:1/-1" }, h("button", { class: "btn primary" }, "Save")));
  const close = modal(h("h2", {}, c.name), form);
}

// -- filling a card from this browser -----------------------------------------------------------------
// One fill at a time, kept here so leaving the page doesn't stop it: the page draws whatever state it's in.
const FILL = { state: "start" };
const canFill = () => typeof window.showDirectoryPicker === "function";
function browserName() {
  const ua = navigator.userAgent;
  const guess = /Windows/.test(ua) ? "Windows PC" : /Mac OS/.test(ua) ? "Mac" : /CrOS/.test(ua) ? "Chromebook" : /Linux/.test(ua) ? "Linux desktop" : "this computer";
  try { return localStorage.getItem("liner-notes.browser") || guess; } catch (e) { return guess; }
}
// The last card picked, so Chrome can hand it back with one click to allow.
function lastCard(value) {
  return new Promise((ok) => {
    const r = indexedDB.open("liner-notes", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("handles");
    r.onerror = () => ok(null);
    r.onsuccess = () => {
      const tx = r.result.transaction("handles", value === undefined ? "readonly" : "readwrite");
      const req = value === undefined ? tx.objectStore("handles").get("card") : tx.objectStore("handles").put(value, "card");
      tx.oncomplete = () => ok(value === undefined ? req.result || null : value);
      tx.onerror = () => ok(null);
    };
  });
}

async function readLabel(dir) {
  try {
    const f = await (await dir.getFileHandle(LABEL_FILE)).getFile();
    const d = JSON.parse(await f.text());
    return d && typeof d.id === "string" && /^[0-9a-f]{8,32}$/.test(d.id) ? d : null;
  } catch (e) { return null; }
}

async function writeLabel(dir, text) {
  const w = await (await dir.getFileHandle(LABEL_FILE, { create: true })).createWritable();
  await w.write(text);
  await w.close();
}

// Every file under the card's roms and bios folders, with its size: a full card is a hundred thousand.
async function listCard(dir, tick) {
  const handles = [];
  async function walk(d, prefix) {
    const subs = [];
    for await (const [name, x] of d.entries()) {
      if (name.startsWith(".")) continue;
      if (x.kind === "directory") subs.push([name, x]); else handles.push([prefix + name, x]);
    }
    tick(handles.length);
    for (const [name, x] of subs) await walk(x, `${prefix}${name}/`);
  }
  for (const top of ["roms", "bios"]) {
    let d = null;
    try { d = await dir.getDirectoryHandle(top); } catch (e) {
      for await (const [name] of dir.entries()) if (name === top) throw e; // and this throws when the card is gone
      continue;
    }
    await walk(d, `${top}/`);
  }
  const out = new Array(handles.length);
  let next = 0, done = 0;
  await Promise.all(Array.from({ length: 24 }, async () => {
    while (next < handles.length) {
      const i = next++;
      out[i] = [handles[i][0], 0]; // one that can't be read is there all the same: no save is copied over as missing
      try { out[i][1] = (await handles[i][1].getFile()).size; } catch (e) { /* 0 */ }
      if (++done % 500 === 0) tick(handles.length, done);
    }
  }));
  if (out.some((f) => !f[1])) for await (const x of dir.entries()) if (x) break; // throws when the card is gone
  return out;
}

// While copying, only the gauge and the progress are drawn again, so the Stop button stays put under the pointer.
const fillPaint = () => {
  const prog = $("#fillprog");
  if (FILL.state === "copying" && prog) {
    const parts = copyingParts();
    $("#fillwell").replaceChildren(parts.card);
    prog.replaceChildren(...parts.prog);
    return;
  }
  const box = $("#fillbox");
  if (box) box.replaceChildren(fillView());
};
function fillSet(changes) { Object.assign(FILL, changes); fillPaint(); }
function fillFail(e) { fillSet({ state: FILL.card ? "ready" : "start", error: e.message || String(e) }); }

async function pickCard() {
  let dir;
  try { dir = await window.showDirectoryPicker({ id: "liner-notes-card", mode: "readwrite" }); }
  catch (e) { if (e.name !== "AbortError") fillFail(e); return; }
  openCard(dir);
}

async function againCard(last) {
  try {
    if ((await last.dir.requestPermission({ mode: "readwrite" })) !== "granted") return;
    openCard(last.dir);
  } catch (e) { fillSet({ error: `${last.name} isn't in this computer's reader now, or it moved: pick it.` }); }
}

async function openCard(dir) {
  if (dir.name === "roms" || dir.name === "bios") return fillSet({ error: `That's the card's ${dir.name} folder. Pick the folder that holds it, the card's top folder.` });
  fillSet({ state: "reading", dir, card: null, label: null, files: null, plan: null, copy: [], error: "", count: 0, sized: 0 });
  try {
    const label = await readLabel(dir);
    const files = await listCard(dir, (count, sized = 0) => fillSet({ count, sized }));
    FILL.files = files;
    if (!label) return fillSet({ state: "new", label: null });
    let card;
    try { card = await api(`/api/card?id=${label.id}`); }
    catch (e) { card = await api("/api/cards", { id: label.id, name: label.name || "A card", hue: label.hue, capacity: label.capacity || 0 }); }
    await lastCard({ dir, id: card.id, name: card.name });
    await sendRead(card.id, label);
  } catch (e) { fillSet({ state: "start", error: e.message }); }
}

async function sendRead(id, label = FILL.label) {
  fillSet({ state: "comparing", label });
  const r = await api("/api/cards/read", { id, files: FILL.files, where: browserName() });
  fillSet({ state: "ready", card: r, plan: r.plan, copy: r.copy || [], folders: r.folders || {} });
}

async function labelCard(form) {
  const data = cardData(form);
  if (!data.name) return toast("Give it a name");
  const card = await api("/api/cards", data);
  await writeLabel(FILL.dir, card.label);
  await lastCard({ dir: FILL.dir, id: card.id, name: card.name });
  await sendRead(card.id, JSON.parse(card.label));
}

// Copy what the read said is missing or changed: the BIOS first, then each system's games, each
// folder's gamelist last, so the handheld never lists a game that isn't there yet.
async function fillCard() {
  const c = FILL.card;
  const rank = (p) => (p.startsWith("bios/") ? 0 : p.endsWith("/gamelist.xml") ? 2 : 1);
  const list = [...FILL.copy].sort((a, b) => rank(a[0]) - rank(b[0]) || (a[0] < b[0] ? -1 : 1));
  const per = {};
  for (const [p, n] of list) {
    const f = p.startsWith("roms/") ? p.split("/")[1] : "bios";
    const x = per[f] || (per[f] = { name: f === "bios" ? "BIOS" : FILL.folders[f] || f, total: 0, done: 0, files: 0, left: 0 });
    x.total += n; x.files++; x.left++;
  }
  fillSet({ state: "copying", list, per, done: 0, bytes: 0, total: list.reduce((n, x) => n + x[1], 0), copied: [], failed: [], stop: false, started: Date.now(), now: "" });
  if (c.label && JSON.stringify(FILL.label || {}) !== JSON.stringify(JSON.parse(c.label))) {
    try { await writeLabel(FILL.dir, c.label); } catch (e) { /* the label is a nicety; the games matter */ }
  }
  const dirs = new Map([["", FILL.dir]]);
  const dirFor = async (path) => {
    if (dirs.has(path)) return dirs.get(path);
    const i = path.lastIndexOf("/");
    const parent = await dirFor(i < 0 ? "" : path.slice(0, i));
    const d = await parent.getDirectoryHandle(path.slice(i + 1), { create: true });
    dirs.set(path, d);
    return d;
  };
  const guard = (e) => { e.preventDefault(); e.returnValue = ""; };
  addEventListener("beforeunload", guard);
  const paint = setInterval(fillPaint, 400);
  let next = 0, full = false;
  const there = new Set(FILL.files.map(([p]) => p));
  await Promise.all(Array.from({ length: 3 }, async () => {
    while (next < list.length && !FILL.stop && !full) {
      const [path, size] = list[next++];
      const f = path.startsWith("roms/") ? path.split("/")[1] : "bios";
      FILL.now = path;
      try {
        const i = path.lastIndexOf("/");
        const d = await dirFor(path.slice(0, i));
        if (rank(path) === 2 && there.has(path)) {
          // The handheld keeps favourites and play counts in it: the library's entries go into the card's own list.
          const file = await d.getFileHandle(path.slice(i + 1));
          const { text } = await api("/api/cards/list", { id: c.id, path, text: await (await file.getFile()).text() });
          const w = await file.createWritable();
          await w.write(text);
          await w.close();
          FILL.bytes += size;
          per[f].done += size;
        } else {
          const res = await fetch(`/api/cards/file?id=${c.id}&path=${encodeURIComponent(path)}`, { headers: { "X-Poll": "1" } });
          if (!res.ok) throw new Error(`${res.status}`);
          const w = await (await d.getFileHandle(path.slice(i + 1), { create: true })).createWritable();
          await res.body.pipeThrough(new TransformStream({ transform(chunk, ctl) { FILL.bytes += chunk.byteLength; per[f].done += chunk.byteLength; ctl.enqueue(chunk); } })).pipeTo(w);
        }
        FILL.copied.push(path);
      } catch (e) {
        FILL.failed.push(path);
        if (e.name === "QuotaExceededError") full = true;
      }
      per[f].left--;
      FILL.done++;
    }
  }));
  clearInterval(paint);
  removeEventListener("beforeunload", guard);
  try {
    const card = await api("/api/cards/filled", { id: c.id, copied: FILL.copied, failed: FILL.failed, where: browserName() });
    fillSet({ state: "done", card, full, secs: Math.round((Date.now() - FILL.started) / 1000) });
  } catch (e) { fillSet({ state: "done", card: c, full, error: e.message, secs: Math.round((Date.now() - FILL.started) / 1000) }); }
}

route(/^\/storage\/fill$/, async () => {
  document.title = "Fill a card · Liner Notes";
  if (!canFill()) FILL.state = "unsupported";
  else if (["done", "unsupported"].includes(FILL.state)) FILL.state = "start";
  if (FILL.state === "start") FILL.last = await lastCard();
  if (FILL.state === "start" || FILL.state === "new") FILL.devices = (await api("/api/storage")).devices;
  return h("div", {},
    h("h1", { class: "page-title" }, "Fill a card"),
    h("p", { class: "lede" }, "Put a card in this computer's reader. Liner Notes copies straight from the library to it, only what is missing or changed."),
    h("div", { id: "fillbox" }, fillView()));
});

function fillView() {
  const st = FILL.state;
  const c = FILL.card;
  const empty = (text, dim = false) => h("div", { class: "slot", style: dim ? "opacity:.5" : "" }, text);
  const well = (card) => h("div", { class: "well" }, card, h("div", { class: "mouth" }), h("p", { class: "note", style: "margin-top:10px" }, "This computer's card reader"));
  const err = FILL.error ? h("p", { class: "warnline", role: "alert" }, FILL.error) : null;
  const named = h("p", { class: "note", style: "margin-top:18px" }, "Nothing is written until you say so. This browser is ", h("b", {}, browserName()), " ",
    h("button", { class: "linkish", type: "button", onclick: () => {
      const v = prompt("What should Liner Notes call this browser?", browserName());
      if (v && v.trim()) { try { localStorage.setItem("liner-notes.browser", v.trim().slice(0, 40)); } catch (e) { /* kept for this visit only */ } fillPaint(); }
    } }, "rename"));
  if (st === "unsupported") {
    const cmd = "docker exec liner-notes python3 -m linernotes card DEVICE_ID | tar -x -C /path/to/card";
    const pre = h("pre", { class: "key" }, cmd);
    return h("div", { class: "reader" }, well(empty("Not in this browser", true)), h("div", {},
      h("h2", {}, "This browser can't fill a card"),
      h("p", {}, window.isSecureContext ? "Firefox and Safari don't let a page write to a folder. Chrome and Edge on a desktop do."
        : ["Chrome and Edge let a page write to a folder only when it is opened over https or on this computer. Open Liner Notes through its https address",
          location.hostname.match(/^[\d.]+$/) ? " rather than its IP address" : "", "."]),
      h("p", { class: "muted" }, "Or write the card where Liner Notes runs, the quicker way for a first fill of a hundred gigabytes too. DEVICE_ID is the handheld's number on the Devices page:"),
      pre, h("button", { class: "btn small", onclick: () => copyText(cmd, pre) }, "Copy the command")));
  }
  if (st === "start") {
    return h("div", { class: "reader" }, well(empty("Nothing picked yet")), h("div", {},
      h("h2", {}, "Which card?"),
      h("p", { style: "margin:0 0 14px" }, "Pick the card's top folder, the one Knulli calls ", h("code", {}, "/userdata"), " with ", h("code", {}, "roms"),
        " and ", h("code", {}, "bios"), " in it. Liner Notes reads its label to know which card it is."),
      err,
      // Chrome refuses anything under /run, where most Linux desktops mount cards (/run/media/<you>).
      /Linux/.test(navigator.userAgent) && !/Android|CrOS/.test(navigator.userAgent) ? h("p", { class: "note", style: "margin:0 0 14px" },
        "On Linux, Chrome won't open a card mounted under ", h("code", {}, "/run/media"), " (it calls those system files). Have cards mount under ",
        h("code", {}, "/media"), " instead: the README's Storage section has the one-line udisks rule.") : null,
      h("div", { class: "row" }, h("button", { class: "btn primary", onclick: pickCard }, svg(CARD_ICON), "Pick the card"),
        FILL.last ? h("button", { class: "btn", onclick: () => againCard(FILL.last) }, `${FILL.last.name} again`) : null),
      named));
  }
  if (st === "reading" || st === "comparing") {
    const line = st === "comparing" ? "Comparing it with its plan…" : FILL.sized ? `Measuring ${FILL.sized.toLocaleString()} of ${FILL.count.toLocaleString()} files…`
      : `Reading the card: ${FILL.count.toLocaleString()} files so far…`;
    return h("div", { class: "reader", "aria-busy": "true" }, well(empty(FILL.dir ? FILL.dir.name : "")), h("div", {},
      h("h2", {}, "Reading the card"), h("p", { class: "muted", role: "status" }, line),
      FILL.sized ? h("div", { class: "fillbar" }, h("i", { style: `width:${(100 * FILL.sized / Math.max(1, FILL.count)).toFixed(1)}%` })) : null));
  }
  if (st === "new") {
    const games = new Set(FILL.files.filter(([p]) => /^roms\/[^/]+\/[^/]+$/.test(p) && !/gamelist\.xml$/.test(p)).map(([p]) => p.split("/")[1]));
    const used = FILL.files.reduce((n, x) => n + x[1], 0);
    const draft = { name: "", hue: CARD_HUES[2], capacity: 0, device_id: (FILL.devices[0] || {}).id };
    const form = h("form", { class: "form-grid", style: "margin:16px 0 6px", onsubmit: async (e) => {
      e.preventDefault();
      const b = $("button.primary", form);
      b.disabled = true;
      try { await labelCard(form); } catch (er) { b.disabled = false; toast(er.message); }
    } }, cardFields(draft, FILL.devices),
      h("p", { class: "note", style: "grid-column:1/-1;margin:0" }, "Naming it writes one small file, ", h("code", {}, LABEL_FILE),
        ", at the top of the card. Nothing else changes. After that any browser knows it."),
      h("div", { class: "row", style: "grid-column:1/-1" }, h("button", { class: "btn primary" }, "Write the label"),
        h("button", { class: "btn ghost", type: "button", onclick: () => fillSet({ state: "start", dir: null, files: null }) }, "Not this card")));
    return h("div", { class: "reader" }, well(sdCard({ hue: 40 }, { blank: true })), h("div", {},
      h("span", { class: "seal new" }, "Not seen before"),
      h("h2", {}, "This card has no label"),
      h("p", { style: "margin:0 0 6px" }, `${FILL.dir.name}: `, FILL.files.length
        ? `${plural(FILL.files.length, "file")} in ${plural(games.size, "system folder")}, ${fmtSize(used)}.` : "no roms or bios folder on it yet."),
      err, form));
  }
  if (st === "ready") {
    const p = FILL.plan;
    if (!p) {
      const form = h("form", { class: "form-grid", style: "margin:14px 0 0", onsubmit: async (e) => {
        e.preventDefault();
        const id = new FormData(form).get("device_id");
        if (!id) return toast("Choose a handheld to fill it for");
        try { await api("/api/cards", { card: c.id, device_id: +id }); await sendRead(c.id); } catch (er) { toast(er.message); }
      } }, h("label", { class: "field", style: "grid-column:1/-1" }, "What it's for", h("select", { name: "device_id" },
        (c.devices || []).map((d) => h("option", { value: String(d.id) }, d.name)))),
        h("div", { class: "row", style: "grid-column:1/-1" }, h("button", { class: "btn primary" }, "Fill it for that"),
          h("a", { class: "btn ghost", href: sdHref(c) }, "Open the card instead")));
      return h("div", { class: "reader" }, well(sdCard(c)), h("div", {},
        h("span", { class: "seal" }, "Known by its label"), h("h2", {}, c.name),
        h("p", { class: "muted" }, `${plural(c.games || 0, "game")} on it, ${fmtSize(c.used)}. It isn't filled for a handheld yet: say which one, and Liner Notes fills it with what suits it.`),
        (c.devices || []).length ? form : h("p", {}, "Add your handheld on the ", h("a", { class: "local", href: "#/devices" }, "Devices"), " page first."), err));
    }
    const left = p.left_out.reduce((n, s) => n + s.games, 0);
    const free = c.capacity ? c.capacity - c.used : null;
    const after = free === null ? null : free - p.copy_bytes;
    const items = [
      p.missing.count ? h("li", {}, `Copy ${plural(p.missing.count, "game")} it doesn't have`, h("small", {}, fmtSize(p.missing.bytes))) : null,
      p.outdated.count ? h("li", {}, `Replace ${p.outdated.count.toLocaleString()} with newer files or pictures`, h("small", {}, fmtSize(p.outdated.bytes))) : null,
      p.gone.count ? h("li", {}, `Leave ${p.gone.count.toLocaleString()} that ${p.gone.count === 1 ? "is" : "are"} gone from the library`, h("small", {}, fmtSize(p.gone.bytes))) : null,
      left ? h("li", { class: "faint" }, `Pass over ${left.toLocaleString()} that won't play on the ${c.device}`) : null,
    ].filter(Boolean);
    return h("div", { class: "reader" }, well(sdCard(c, { add: p.copy_bytes })), h("div", {},
      h("span", { class: "seal" }, "Known by its label"),
      h("h2", {}, c.name),
      h("p", { class: "muted", style: "margin:0 0 6px" }, [`Filled for the ${c.device}`, c.filled_at ? `last filled ${dayWord(c.filled_at)}` : "",
        free !== null ? `about ${fmtSize(Math.max(0, free))} free` : ""].filter(Boolean).join(" · ")),
      items.length ? h("ul", { class: "notes-list" }, items) : null,
      err,
      p.copy_files ? h("div", { class: "row", style: "margin-top:18px" },
        h("button", { class: "btn primary", onclick: fillCard }, `Fill it: ${fmtSize(p.copy_bytes)}`),
        h("a", { class: "btn ghost", href: sdHref(c) }, "Open the card instead"))
        : h("div", { class: "row", style: "margin-top:18px" }, h("span", { class: "seal done" }, "Matches its plan"), h("a", { class: "btn ghost", href: sdHref(c) }, "Open the card")),
      after !== null && p.copy_files ? h("p", { class: after < 0 ? "warnline" : "note", style: "margin-top:10px" },
        after < 0 ? `That's ${fmtSize(-after)} more than the card has free. It fills until it's full; choose a smaller plan on the Devices page to fit it all.`
          : `About ${fmtSize(after)} free after.`) : null));
  }
  if (st === "copying") {
    const parts = copyingParts();
    const stop = h("button", { class: "btn", style: "margin-top:6px", disabled: FILL.stop, onclick: () => {
      FILL.stop = true; stop.disabled = true; stop.textContent = "Stopping after the files in hand…";
    } }, FILL.stop ? "Stopping after the files in hand…" : "Stop after the files in hand");
    return h("div", { class: "reader" }, h("div", { class: "well" }, h("div", { id: "fillwell" }, parts.card), h("div", { class: "mouth" }),
      h("p", { class: "note", style: "margin-top:10px" }, "This computer's card reader")),
      h("div", {}, h("h2", {}, `Filling ${c.name}`), h("div", { id: "fillprog" }, parts.prog),
        h("p", { class: "note" }, "Keep this tab open; other tabs are fine."), stop));
  }
  if (st === "done") {
    const p = c.plan;
    const ok = !FILL.failed.length && !FILL.stop && !FILL.full;
    const time = FILL.secs < 90 ? plural(FILL.secs, "second") : FILL.secs < 5400 ? plural(Math.round(FILL.secs / 60), "minute") : `${(FILL.secs / 3600).toFixed(1)} hours`;
    return h("div", { class: "reader" }, well(sdCard(c)), h("div", {},
      h("span", { class: `seal ${ok ? "done" : "new"}` }, ok ? "Filled today" : FILL.stop ? "Stopped" : "Partly filled"),
      h("h2", {}, ok && p && !p.missing.count ? `${c.name} matches its plan` : `${c.name} is ${ok ? "filled" : "partly filled"}`),
      h("p", { style: "margin:0 0 10px" }, `Copied ${plural(FILL.copied.length, "file")}, ${fmtSize(FILL.bytes)} in ${time}. It now holds ${plural(c.games || 0, "game")}`,
        c.capacity ? ` with about ${fmtSize(Math.max(0, c.capacity - c.used))} free.` : "."),
      FILL.full ? h("p", { class: "warnline" }, "The card ran out of room. Choose a smaller plan on the Devices page, or a bigger card.") : null,
      FILL.failed.length ? h("p", { class: "warnline" }, `${plural(FILL.failed.length, "file")} couldn't be copied. Fill it again to try them once more.`) : null,
      err,
      h("p", { class: "muted", style: "margin:0 0 14px" }, p && p.gone.count ? `${plural(p.gone.count, "game")} no longer in the library ${p.gone.count === 1 ? "is" : "are"} still on it. ` : "",
        "Eject the card in your computer before you take it out."),
      h("div", { class: "row" }, h("a", { class: "btn primary", href: sdHref(c) }, `Open ${c.name}`), h("a", { class: "btn ghost", href: "#/storage" }, "Back to the crate"))));
  }
  return h("div", {});
}

function copyingParts() {
  const c = FILL.card;
  const secs = (Date.now() - FILL.started) / 1000;
  const rate = FILL.bytes / Math.max(1, secs);
  const left = rate > 0 ? (FILL.total - FILL.bytes) / rate : 0;
  const eta = !FILL.bytes ? "" : left < 90 ? ` · about ${Math.max(1, Math.round(left))} s left` : left < 5400 ? ` · about ${Math.round(left / 60)} min left` : ` · about ${(left / 3600).toFixed(1)} h left`;
  const pct = 100 * FILL.bytes / Math.max(1, FILL.total);
  return {
    card: sdCard({ ...c, used: (c.used || 0) + FILL.bytes }, { add: Math.max(0, FILL.total - FILL.bytes) }),
    prog: [
      h("div", { class: "row", style: "margin:10px 0 6px" }, h("b", {}, `${FILL.done.toLocaleString()} of ${plural(FILL.list.length, "file")}`), h("span", { class: "spacer" }),
        h("span", { class: "muted" }, `${fmtSize(FILL.bytes)} of ${fmtSize(FILL.total)}${eta}`)),
      h("div", { class: "fillbar", role: "progressbar", "aria-label": "Copied", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(Math.round(pct)) },
        h("i", { style: `width:${pct.toFixed(1)}%` })),
      h("ul", { class: "sysprog" }, Object.values(FILL.per).map((x) => {
        const done = !x.left, now = !done && x.done > 0;
        return h("li", { class: done ? "" : now ? "now" : "wait" }, done ? svg(ICON.check) : h("span", { class: "dot" }), x.name,
          h("small", {}, done ? fmtSize(x.total) : `${fmtSize(x.done)} of ${fmtSize(x.total)}`));
      })),
      h("p", { class: "note", style: "margin-top:14px" }, "Now: ", h("code", {}, FILL.now || "…")),
      FILL.failed.length ? h("p", { class: "note" }, `${plural(FILL.failed.length, "file")} couldn't be copied so far.`) : null,
    ].filter(Boolean),
  };
}

// -- welcome -----------------------------------------------------------------------------------------
// The first run, one question a screen, over the whole window with the rail hidden: welcome (from my
// library, or just explore), which systems, the contact, which pictures, IGDB's keys (optional), and why
// it is slow. Exploring goes welcome, what to explore, the contact and the pace: its pictures follow the
// reading, of the kinds Settings has on (art.explored). Each screen has its picture beside the words (the sleeve, the postcard, the three
// kinds of picture, IGDB with and without, the two reading lanes), and a named step track runs along the
// top, redrawn when the welcome's choice changes. Next saves a screen's answer at once; Skip leaves it as
// it was; Back and the browser's Back return. The contact screen is left out when the server sets one
// (LINER_NOTES_CONTACT), the IGDB screen when the server gives its keys. Only the last screen marks setup
// done; until then Discover offers to finish.
route(/^\/welcome(?:\/(\d+))?$/, async ([n]) => {
  const w = await api("/api/welcome");
  document.title = "Setting up · Liner Notes";
  // The router hands over a missing step as "undefined".
  const at = Math.min(Math.max(/^\d+$/.test(n) ? +n : 1, 1), welcomeSteps(w).length) - 1;
  return welcomeScreen(w, at);
});

// The screens of the path the welcome's choice takes (w.explore).
const welcomeSteps = (w) => (w.explore ? [welcomeHello, welcomeExplore, welcomeContact, welcomePace]
  : [welcomeHello, welcomeSystems, welcomeContact, welcomePictures, welcomeIgdb, welcomePace])
  .filter((step) => (step !== welcomeContact || !w.contact_from_server)
    && (step !== welcomeIgdb || !(w.igdb && w.igdb.from_server)));

const STEP_NAMES = new Map([[welcomeHello, "Welcome"], [welcomeSystems, "Systems"], [welcomeExplore, "Systems"],
  [welcomeContact, "Your contact"], [welcomePictures, "Pictures"], [welcomeIgdb, "More pictures"], [welcomePace, "Pace"]]);

function welcomeScreen(w, at) {
  let steps = welcomeSteps(w);
  const step = steps[at](w);
  const goTo = (i) => { location.hash = `#/welcome/${i + 1}`; };
  const next = busyButton({ class: "btn primary wf-next", type: "button" },
    [h("span", { class: "wf-next-label" }, step.next || "Next"), h("span", { "aria-hidden": "true" }, "→")], async () => {
      if (step.save && (await step.save()) === false) return;
      if (step.done) step.done();
      else goTo(at + 1);
    });
  const skip = step.skip === null ? null : busyButton({ class: "btn ghost", type: "button" }, step.skip || "Skip", async () => {
    if (step.skipped) await step.skipped();
    if (!step.done) goTo(at + 1);
  });
  const track = h("ol", { class: "wf-track" });
  const paintTrack = () => {
    track.setAttribute("aria-label", `Setup, step ${at + 1} of ${steps.length}`);
    track.replaceChildren(...steps.map((s, i) => {
      const name = STEP_NAMES.get(s);
      const mark = h("b", {}, i < at ? [svg(ICON.check), h("span", { class: "sr" }, "done: ")] : String(i + 1));
      return h("li", { class: i < at ? "done" : i === at ? "now" : null, "aria-current": i === at ? "step" : null },
        i < at ? h("a", { href: `#/welcome/${i + 1}` }, mark, name) : [mark, h("span", {}, name)]);
    }));
  };
  paintTrack();
  // The welcome's choice picks the path: the track shows the screens it takes as soon as it changes.
  w.repath = () => { steps = welcomeSteps(w); paintTrack(); };
  // Enter in a text field means Next.
  const form = h("form", { class: "copy", onsubmit: (e) => { e.preventDefault(); next.click(); } }, step.body);
  const el = h("section", { class: `welcome-flow${step.wide ? " wide" : ""}` },
    h("header", { class: "wf-top" },
      h("div", { class: "wf-brand" }, h("img", { src: "/static/mark.svg", alt: "", width: 28, height: 28 }), h("span", {}, "Liner ", h("em", {}, "Notes"))),
      track,
      // Leaving, this month's pressing is merged all the same: it asks nothing of Wikimedia.
      h("a", { class: "wf-leave", href: "#/", onclick: () => { if (pressed(w) && !w.setup_done) api("/api/pressing", {}).catch(() => {}); },
        title: pressed(w) ? "This month's pressing is merged when you leave. Nothing else is read from the web on its own until setup is finished. Discover offers to finish it."
          : "Nothing is read from the web on its own until setup is finished. Discover offers to finish it." }, "Leave for now")),
    h("div", { class: "wf-body" },
      h("div", { class: "wf-words" },
        step.eyebrow ? h("p", { class: "wf-eyebrow" }, step.eyebrow) : null,
        step.beside ? h("div", { class: "wf-hrow" }, h("h1", {}, step.title), step.beside) : h("h1", {}, step.title),
        form),
      step.art ? h("div", { class: "wf-art" }, step.art) : null),
    h("footer", { class: "wf-foot" },
      at > 0 ? h("button", { class: "btn", type: "button", onclick: () => goTo(at - 1) }, svg(ICON.back), "Back") : null,
      h("div", { class: "wf-say" }, step.say || null), skip, next));
  if (step.mounted) step.mounted(el);
  return el;
}

const para = (...kids) => h("p", {}, ...kids);

// This month's pressing, as setup's screens see it (Service.pressing_view): "ready" with its month, size
// and the systems it covers; "none" while nothing is published, "away" when GitHub can't be reached.
const pressed = (w) => !!(w.pressing && w.pressing.state === "ready" && w.pressing.covered.length);
const megabytes = (b) => (b < 1e6 ? "under 1 MB" : `${(b / 1e6).toFixed(b < 1e7 ? 1 : 0)} MB`);

// The rail's "Finish setting up" line, on every page until setup is done (pollBadges keeps it current).
function showSetup(on) {
  const el = $("#setup-line");
  if (el) el.hidden = !on;
}

// "Run setup again", for Settings: the welcome's screens from the start, with the answers so far.
// Going through them changes nothing until a screen's Next; setup stays done throughout.
function runSetupAgain() {
  return h("a", { class: "btn ghost", href: "#/welcome" }, "Run setup again");
}

// The welcome's sleeve: a record half out of its jacket, with the library's size on the front.
const sleeveArt = (sub) => h("div", { class: "wf-sleeve", "aria-hidden": "true" },
  h("div", { class: "disc" }),
  h("div", { class: "jacket" },
    h("div", { class: "bands" }, h("i"), h("i"), h("i")),
    h("b", {}, "Liner Notes"), h("div", { class: "sub" }, sub),
    h("ol", {}, [["Side A", "The games"], ["Side B", "The people"], ["Bonus", "The machines"]]
      .map(([a, b]) => h("li", {}, h("span", {}, a), b)))));

function welcomeHello(w) {
  const c = w.counts || { games: 0, systems: 0 };
  const has = c.games > 0;
  // While the library is being read the counts fill in: the screen draws itself again when the read ends.
  const mounted = (el) => {
    if (!w.reading_library) return;
    const onJobs = (e) => {
      if (!el.isConnected) { window.removeEventListener("linernotes:jobs", onJobs); return; }
      if (e.detail.some((j) => j.lane === "library" && (j.state === "running" || j.state === "queued"))) return;
      window.removeEventListener("linernotes:jobs", onJobs);
      refreshInPlace();
    };
    window.addEventListener("linernotes:jobs", onJobs);
  };
  // With no games, "From my library" can't be picked: exploring is the way in until a library is read.
  let explore = !has || !!w.explore;
  const sleeveSub = () => (explore ? (has ? "Exploring" : "Just exploring, for now") : `${plural(c.games, "game")} on ${plural(c.systems, "system")}`);
  const art = sleeveArt(sleeveSub());
  const paths = (w.libraries || []).map((l) => l.path);
  const choose = (value) => {
    explore = value;
    for (const o of opts) o.el.classList.toggle("on", o.value === explore);
    $(".sub", art).textContent = sleeveSub();
    w.explore = explore;
    w.repath();
  };
  const option = (value, title, text, meta, off = false) => {
    const radio = h("input", { type: "radio", name: "wf-path", checked: value === explore, disabled: off });
    radio.addEventListener("change", () => { if (radio.checked) choose(value); });
    const el = h(off ? "div" : "label", { class: `wf-opt${value === explore ? " on" : ""}${off ? " off" : ""}` },
      radio, h("div", {}, h("b", {}, title), h("span", {}, text), meta ? h("div", { class: "meta" }, meta) : null));
    return { el, value };
  };
  const library = has
    ? option(false, "From my library", "Read the history of the games you have, fill in their missing pictures, and send games to your handhelds. You can still explore systems you don't own.",
      [...paths.map((p) => h("em", {}, p)), h("em", {}, plural(c.games, "game")), h("em", {}, plural(c.systems, "system"))])
    : option(false, "From my library",
      w.reading_library ? "Liner Notes is reading your library now. Its games show here when it is done."
        : ["No games in ", paths.length ? h("code", {}, paths.join(", ")) : "the library", " yet. Library folders are set on the server with LINER_NOTES_LIBRARY; see the README."],
      w.reading_library ? null : busyButton({ class: "btn", type: "button" }, [svg(ICON.scan), "Read the library again"], async () => {
        await api("/api/scan", {});
        toast("Reading the library");
        pollJobs(true);
        await refreshInPlace();
      }), true);
  const explorer = option(true, "Just explore", "No games needed. Pick the systems you care about and read their history, the best-known games first.");
  const opts = [library, explorer];
  return {
    eyebrow: "Setting up", title: "Welcome to Liner Notes", art, mounted, skip: null,
    say: has ? "You can change this later on Settings." : "Add a library on the server later: what has been read stays, and your games join in.",
    body: [
      h("p", { class: "lede" }, "The history behind video games: who made them, how they were made, and the machines they ran on."),
      h("fieldset", { class: "wf-path" }, h("legend", {}, "How would you like to start?"), (has ? opts : [explorer, library]).map((o) => o.el)),
    ],
    save: async () => {
      await api("/api/settings", { explore });
      return true;
    },
  };
}

// Which systems are read first: a timeline of the library's systems by era, each tile with its games
// and a bar for how many, numbered in the order they are ticked, which is the order they are read in.
function welcomeSystems(w) {
  const list = w.systems || [];
  const known = new Set(list.map((s) => s.id));
  let order = (w.first_systems || []).filter((id) => known.has(id));
  const most = Math.max(1, ...list.map((s) => s.games));
  const tiles = new Map();
  const queue = h("div", { class: "wf-queue" });
  const short = (id) => list.find((s) => s.id === id).short;
  const paint = () => {
    for (const [id, t] of tiles) {
      const k = order.indexOf(id);
      t.box.checked = k >= 0;
      t.el.classList.toggle("on", k >= 0);
      t.tick.textContent = k >= 0 ? String(k + 1) : "";
      t.place.textContent = k >= 0 ? `, read number ${k + 1}` : "";
    }
    queue.replaceChildren(...(order.length
      ? [h("span", {}, "Read first:"), ...order.map((id, k) => h("span", { class: "q" }, h("b", {}, String(k + 1)), short(id))),
        h("span", {}, order.length < list.length ? `then the other ${list.length - order.length}, most games first.` : "")]
      : [h("span", {}, "Nothing ticked: every system together, most games first.")]));
  };
  const tile = (s) => {
    const box = h("input", { type: "checkbox", class: "sr" });
    const tick = h("span", { class: "tick", "aria-hidden": "true" });
    const place = h("span", { class: "sr" });
    const el = h("label", { class: "sys", style: `--h:${hueOf(s.id)}`, title: s.name },
      box,
      h("span", { class: "r1" }, h("span", { class: "n" }, s.short, h("span", { class: "sr" }, `, ${plural(s.games, "game")}`), place), tick),
      h("span", { class: "r2", "aria-hidden": "true" }, h("span", {}, s.games.toLocaleString()),
        h("span", { class: "bar" }, h("i", { style: `width:${Math.max(1, Math.round(100 * Math.sqrt(s.games / most)))}%` }))));
    box.addEventListener("change", () => {
      order = box.checked ? [...order.filter((x) => x !== s.id), s.id] : order.filter((x) => x !== s.id);
      paint();
    });
    tiles.set(s.id, { el, box, tick, place });
    return el;
  };
  const eras = (w.eras || []).map((e) => ({ ...e, systems: list.filter((s) => s.era === e.id)
    .sort((a, b) => a.year - b.year || a.short.localeCompare(b.short)) })).filter((e) => e.systems.length);
  const grid = h("div", { class: "wf-eras", style: `--cols:${Math.max(eras.length, 1)}` }, eras.map((e) => {
    const years = e.systems.map((s) => s.year);
    const lo = Math.min(...years), hi = Math.max(...years);
    return h("fieldset", { class: "era" },
      h("legend", {}, h("span", { class: "yr" }, lo === hi ? String(lo) : `${lo} to ${hi}`), h("span", { class: "nm" }, e.name)),
      e.systems.map(tile));
  }));
  paint();
  return {
    eyebrow: list.length ? `Your ${plural(list.length, "system")}` : "Systems", title: "Where to start", wide: true,
    say: list.length ? queue : null,
    body: list.length ? [
      h("p", { class: "txt" }, "Want any systems read first? Tick them in the order you want. The rest follow at the same pace, most games first, and within each system the best-known games come first. Bars show how many games each has in your library."),
      grid,
    ] : [para("Once the library has been read, its systems show here.")],
    skip: list.length ? "Read all together" : null,
    skipped: async () => { await api("/api/settings", { first_systems: [] }); },
    save: async () => {
      await api("/api/settings", { first_systems: order });
      return true;
    },
  };
}

// What to explore: every system Wikidata lists games for, on the same timeline of eras, ticked to follow.
// Quick picks add a group at once (and take it away again when all of it is ticked). Systems with games on
// the shelf are followed already. Also on Settings (followGrid), which saves as it goes.
function followGrid(f, onChange = () => {}) {
  const list = f.systems || [];
  const shelf = new Set(list.filter((s) => s.games).map((s) => s.id));
  let chosen = list.filter((s) => s.picked && !shelf.has(s.id)).map((s) => s.id);
  const tiles = new Map();
  const on = (id) => shelf.has(id) || chosen.includes(id);
  const chips = (f.groups || []).filter((g) => g.systems.length).map((g) => {
    const b = h("button", { type: "button", class: "wf-pick", "aria-pressed": "false" }, g.name);
    b.addEventListener("click", () => {
      const all = g.systems.every(on);
      chosen = all ? chosen.filter((id) => !g.systems.includes(id)) : [...chosen, ...g.systems.filter((id) => !on(id))];
      paint();
      onChange(chosen);
    });
    return { b, g };
  });
  const paint = () => {
    for (const [id, t] of tiles) {
      t.box.checked = on(id);
      t.el.classList.toggle("on", on(id));
      t.tick.replaceChildren(...(on(id) ? [svg(ICON.check)] : []));
    }
    for (const { b, g } of chips) b.setAttribute("aria-pressed", String(g.systems.every(on)));
  };
  const tile = (s) => {
    const mine = shelf.has(s.id);
    const box = h("input", { type: "checkbox", class: "sr", disabled: mine });
    const tick = h("span", { class: "tick", "aria-hidden": "true" });
    const el = h("label", { class: `sys${mine ? " mine" : ""}`, style: `--h:${hueOf(s.id)}`, title: mine ? `${s.name}: on your shelf, so followed already` : s.name },
      box,
      h("span", { class: "r1" }, h("span", { class: "n" }, s.short, h("span", { class: "sr" }, `, ${s.year}${mine ? `, ${plural(s.games, "game")} on your shelf` : ""}`)), tick),
      h("span", { class: "r2", "aria-hidden": "true" }, h("span", {}, mine ? `${s.year} · ${s.games.toLocaleString()} yours` : String(s.year))));
    box.addEventListener("change", () => {
      chosen = box.checked ? [...chosen.filter((x) => x !== s.id), s.id] : chosen.filter((x) => x !== s.id);
      paint();
      onChange(chosen);
    });
    tiles.set(s.id, { el, box, tick });
    return el;
  };
  const eras = (f.eras || []).map((e) => ({ ...e, systems: list.filter((s) => s.era === e.id)
    .sort((a, b) => a.year - b.year || a.short.localeCompare(b.short)) })).filter((e) => e.systems.length);
  const grid = h("div", { class: "wf-eras", style: `--cols:${Math.max(eras.length, 1)}` }, eras.map((e) => {
    const years = e.systems.map((s) => s.year);
    const lo = Math.min(...years), hi = Math.max(...years);
    return h("fieldset", { class: "era" },
      h("legend", {}, h("span", { class: "yr" }, lo === hi ? String(lo) : `${lo} to ${hi}`), h("span", { class: "nm" }, e.name)),
      e.systems.map(tile));
  }));
  paint();
  return { grid, picks: h("div", { class: "wf-picks", role: "group", "aria-label": "Add a group of systems" }, h("span", {}, "Add"), chips.map((c) => c.b)),
    chosen: () => chosen, count: () => shelf.size + chosen.length, shelf: shelf.size };
}

function welcomeExplore(w) {
  const say = h("span", {});
  const words = (g) => {
    const n = g.count();
    say.textContent = n ? `${plural(n, "system")} followed. Discover fills in as they are read, and you can follow more from any system's page.`
      : "Nothing followed yet: tick the systems you'd like to read about.";
  };
  const g = followGrid(w.follow || {}, () => words(g));
  words(g);
  return {
    eyebrow: g.shelf ? "Beyond your shelf" : "No library needed", title: "What to explore", wide: true, skip: null,
    beside: g.picks, say,
    body: [
      h("p", { class: "txt" }, "Follow the systems you care about. Liner Notes reads each one's games from Wikidata, the best known first, then their articles, credits and covers.",
        g.shelf ? " Systems with games on your shelf are followed already." : ""),
      g.grid,
    ],
    save: async () => {
      if (!g.count()) { toast("Tick at least one system to explore."); return false; }
      await api("/api/settings", { followed_systems: g.chosen() });
      return true;
    },
  };
}

function welcomeContact(w) {
  const input = h("input", { class: "text", type: "text", value: w.contact || "", placeholder: "you@example.org or https://example.org/about",
    autocomplete: "email", spellcheck: "false", style: "width:100%" });
  // The postcard and the request line show the contact as it is typed, in the User-Agent the server sends.
  const example = w.example_contact || "you@example.org";
  const [before, after] = (w.user_agent || "").split(example);
  const shown = h("b", {}), from = h("span", { class: "you" });
  const show = () => { shown.textContent = from.textContent = input.value.trim() || example; };
  input.addEventListener("input", show);
  show();
  return {
    eyebrow: "Wikipedia and Wikidata", title: "Who to say is asking",
    art: h("div", { class: "wf-postcard" },
      h("div", { class: "pc", "aria-hidden": "true" },
        h("div", { class: "msg" }, h("p", {}, "Dear Wikimedia,"), h("p", {}, w.explore ? "I'd like to read about some old games, one page at a time."
          : "I'd like to read about the games on my shelf, one page at a time."),
          h("p", {}, "If I ever ask too much, write to me.")),
        h("div", { class: "to" }, h("div", {}, h("small", {}, "To"), "Wikipedia and Wikidata"), h("div", {}, h("small", {}, "From"), from)),
        h("div", { class: "stamp" }, h("i")),
        h("div", { class: "post" }, "ONE", h("br"), "PAGE AT", h("br"), "A TIME")),
      w.user_agent ? h("p", { class: "wire" }, h("span", { class: "k" }, "Sent with every request"), "User-Agent: ", before, shown, after) : null),
    body: [
      h("p", { class: "lede" }, "Wikipedia and Wikidata are run by a nonprofit, on donations."),
      h("p", { class: "txt" }, "They ask every program that reads them to say who runs it, so they can write to you rather than block you if something goes wrong. Liner Notes sends your contact with each request to Wikimedia, and nowhere else."),
      h("label", { class: "field" }, "Your contact: an email address, a web page, or your Wikipedia user page (User:Name)", input),
      // With this month's pressing the contact is for what it lacks; exploring without one has nothing to show: no Not now.
      h("p", { class: "note" }, pressed(w)
        ? `The contact is for the reading Liner Notes does itself. The ${w.pressing.month} pressing doesn't need one: without a contact it still fills ${w.explore ? "the systems you follow" : "your library's history"}, and you can add one on Settings later.`
        : w.explore ? "Exploring needs one: everything it shows about the systems you follow is read from Wikimedia. You can change it on Settings later."
          : "Without one, Liner Notes reads no history. Your library and its pictures work either way, and you can add a contact on Settings later."),
    ],
    skip: w.explore && !pressed(w) ? null : "Not now",
    save: async () => {
      if (!input.value.trim()) { toast(w.explore && !pressed(w) ? "Type a contact: exploring reads everything from Wikimedia." : "Type a contact, or choose Not now."); input.focus(); return false; }
      await api("/api/settings", { contact: input.value, during_setup: true }); // the last screen ends setup
      return true;
    },
  };
}

const PICTURE_KINDS = [["box", "The box"], ["title", "The title screen"], ["snap", "A screen from the game"]];

// Small drawings of the three kinds of picture, for the pictures and IGDB screens: an invented game's box,
// its title screen, and two screens from it.
const boxShot = () => h("span", { class: "wf-boxart" });
const titleShot = () => h("span", { class: "wf-crt t" }, h("b", {}, "GALAXIA"), h("span", {}, "PRESS START"));
const playShot = () => h("span", { class: "wf-crt s" }, h("s"), h("i", { style: "left:40%" }), h("i", { style: "left:52.5%" }),
  h("i", { style: "left:65%" }), h("u"));
const caveShot = () => h("span", { class: "wf-crt d" }, h("i"));
const noShot = (what, tall) => h("span", { class: `wf-none${tall ? " tall" : ""}` }, what);
const PICTURE_TILES = { box: ["The box", "When a page first shows the game", boxShot],
  title: ["The title screen", "In the background", titleShot], snap: ["A gameplay screen", "In the background", playShot] };

function welcomePictures(w) {
  const on = w.picture_kinds || [];
  const picks = PICTURE_KINDS.map(([k]) => ({ k, box: h("input", { type: "checkbox", checked: on.includes(k) }) }));
  for (const p of picks) p.box.addEventListener("change", () => p.box.closest(".pt").classList.toggle("on", p.box.checked));
  return {
    eyebrow: "History and pictures", title: "What gets fetched", wide: true, skip: null,
    body: [
      h("p", { class: "lede" }, "For each game, Liner Notes looks for two things."),
      h("div", { class: "wf-fetch" },
        h("div", { class: "hist" },
          h("h2", { class: "sec" }, "History"),
          h("div", { class: "always" },
            h("span", { class: `badge${w.contact ? "" : " wait"}` }, w.contact ? "With your contact" : "Waiting for a contact"),
            h("div", { class: "chips" }, h("span", {}, "The article"), h("span", {}, "Credits"), h("span", {}, "Release dates")),
            h("p", {}, "From Wikidata and English Wikipedia, for every game, once there is a contact.")),
          h("p", { class: "note" }, "Pictures your scraper saved always come first. What Liner Notes fetches is kept in its data folder",
            w.writable ? ", and copied into your library for games that have none, so a handheld shows them too" : "", ".")),
        h("div", { class: "pics", role: "group", "aria-labelledby": "wf-pics-h" },
          h("h2", { class: "sec", id: "wf-pics-h" }, "Pictures, where your library has none"),
          h("div", { class: "tiles" }, picks.map(({ k, box }) => {
            const [label, when, draw] = PICTURE_TILES[k];
            return h("label", { class: `pt${box.checked ? " on" : ""}` }, h("span", { class: "pic", "aria-hidden": "true" }, draw()),
              h("span", { class: "lab" }, box, h("span", {}, label, h("small", {}, when))));
          })),
          h("p", { class: "note" }, "From libretro-thumbnails on GitHub, the collection RetroArch uses. Discover's covers for games you don't have, and the pictures on their pages, come either way."))),
    ],
    save: async () => {
      await api("/api/settings", { picture_kinds: picks.filter((p) => p.box.checked).map((p) => p.k) });
      return true;
    },
  };
}

const TWITCH_CONSOLE = "https://dev.twitch.tv/console/apps";

// IGDB's keys inputs, for setup and Settings: the secret is never sent back to the page.
function igdbFields(ig) {
  const id = settingsField("igdb-id", "", { type: "text", autocomplete: "off", spellcheck: "false",
    placeholder: ig.on ? `Saved (${ig.client_id}): paste new keys to replace them` : "Client ID", style: "width:100%" });
  const secret = settingsField("igdb-secret", "", { type: "password", autocomplete: "off", placeholder: ig.on ? "Saved" : "Client Secret", style: "width:100%" });
  return { id, secret,
    body: [h("label", { class: "field" }, "Client ID", id), h("label", { class: "field" }, "Client Secret", secret)] };
}

function welcomeIgdb(w) {
  const ig = w.igdb || {};
  const f = igdbFields(ig);
  const typed = () => !!(f.id.value.trim() || f.secret.value.trim());
  const card = (cls, head, shots, text) => h("div", { class: `gp${cls}` },
    h("h3", {}, head, h("span", {}, "Galaxia, 1989")), h("div", { class: "strip", "aria-hidden": "true" }, shots), h("p", {}, text));
  return {
    eyebrow: "Optional", title: "More pictures", skip: null,
    art: h("div", { class: "wf-igdb" },
      card("", "libretro-thumbnails alone", [noShot("No box", true), titleShot(), noShot("No snap")],
        "A box, a title screen and a snap where the collection has them; for many games only some, or none."),
      card(" with", "With IGDB", [boxShot(), titleShot(), playShot(), caveShot()],
        "The box and several screenshots for most commercial games, old ones included.")),
    body: [
      h("p", { class: "lede" }, "Box art and screenshots from IGDB, the game database Twitch runs, for games your scraper left bare."),
      h("ol", { class: "wf-steps" },
        h("li", {}, h("span", {}, "Sign in at ", h("a", { href: TWITCH_CONSOLE, target: "_blank", rel: "noopener noreferrer" }, "dev.twitch.tv/console"),
          " with a free Twitch account. Twitch asks for two-factor sign-in first.")),
        h("li", {}, h("span", {}, "Register an application: any name, OAuth redirect ", h("code", {}, "http://localhost"), ", category Application Integration.")),
        h("li", {}, h("span", {}, "Copy its Client ID, make a new Client Secret, and paste both here."))),
      h("div", { class: "wf-keys" }, f.body),
      h("p", { class: "note" }, ig.on ? "Keys are saved. Paste new ones to replace them, or go on with the ones you have. " : "Leave both empty to go on without. ",
        "IGDB is free for personal, non-commercial use. Liner Notes asks it at most three times a second and fetches each picture once. The keys stay on the server: the page never shows the secret again."),
    ],
    mounted: (el) => {
      const label = el.querySelector(".wf-next-label");
      const relabel = () => { label.textContent = typed() ? "Save keys" : "Next"; };
      f.id.addEventListener("input", relabel);
      f.secret.addEventListener("input", relabel);
    },
    save: async () => {
      if (!typed()) return true;
      if (!f.id.value.trim() || !f.secret.value.trim()) {
        toast("Paste both keys, or leave both empty.");
        (f.id.value.trim() ? f.secret : f.id).focus();
        return false;
      }
      await api("/api/settings", { igdb_id: f.id.value, igdb_secret: f.secret.value });
      toast("IGDB is set up");
      return true;
    },
  };
}

// A strip of 20 seconds with a mark for each request: how the reading paces itself, drawn.
function paceRuler(marks, zone) {
  const at = (t) => `left:${(100 * t) / 20}%`;
  return h("div", { class: "ruler", "aria-hidden": "true" }, h("span", { class: "ln" }),
    zone ? [h("span", { class: "zone", style: at(zone.from) }), h("span", { class: "zl", style: at(zone.from) }, zone.label)] : null,
    marks.map(([t, cls]) => h("span", { class: `rq ${cls}`, style: at(t) })),
    [0, 5, 10, 15, 20].map((t) => h("span", { class: `tk${t === 0 ? " a" : t === 20 ? " z" : ""}`, style: at(t) }, `${t} s`)));
}

// The Pace screen's lead when this month's pressing covers what you follow: its size, then what is still
// read from Wikimedia, which is only what the pressing lacks.
function pressStats(w, e, spread) {
  const p = w.pressing;
  const whose = w.explore ? `the ${plural(p.covered.length, "system")} you follow` : `your ${plural(p.covered.length, "system")}`;
  const box = h("div", { class: "first" }, h("b", {}, p.bytes ? `About ${megabytes(p.bytes)}` : "Merged"),
    h("span", {}, p.bytes ? `from the ${p.month} pressing for ${whose}, ready in ${p.says === "no time" ? "moments" : p.says}` : `The ${p.month} pressing is in already`));
  const then = !w.contact ? h("div", {}, h("b", {}, "Then, with a contact"), h("span", {}, "Liner Notes reads what the pressing lacks. Add one on Settings when you're ready."))
    : !e.requests ? h("div", {}, h("b", {}, "Then, only news"), h("span", {}, "Liner Notes asks Wikimedia only about games that are new and articles that changed."))
      : h("div", {}, h("b", {}, e.says), h("span", {}, `then for what the pressing lacks, at your pace${spread}`));
  return h("div", { class: "wf-stats" }, box, then);
}

// The pressing's lane beside the reading's: one download for every system it covers, drawn as a bar of
// them; or, with none published or GitHub out of reach, what happens meanwhile. Nothing when switched off.
function pressLane(w) {
  const p = w.pressing || {};
  if (p.state === "none" || p.state === "away") return h("div", { class: "lane press quiet" },
    h("h3", {}, "This month's pressing", h("small", {}, p.state === "none" ? "Not published yet" : "Out of reach just now")),
    h("p", {}, p.state === "none"
      ? "A monthly pack of this history, read once for everyone. None is published yet, so Liner Notes reads it all itself, as below. Once one is, it merges in on its own, and nothing read here is read again."
      : "GitHub can't be reached just now, so the times here are for reading it all from Wikimedia. The pressing merges in later, on its own, and nothing read here is read again."));
  if (!pressed(w)) return null;
  const total = p.systems.reduce((n, sy) => n + sy.bytes, 0);
  const segs = p.systems.filter((sy) => sy.bytes > 0);
  return h("div", { class: "lane press" },
    h("h3", {}, "This month's pressing", h("small", {}, p.month)),
    h("p", {}, total ? `${megabytes(p.bytes)} for ${plural(p.covered.length, "system")}, read once for everyone and merged here when setup ends. No contact needed, and nothing asked of Wikimedia.`
      : `In already, for ${plural(p.covered.length, "system")}. Next month's merges in on its own.`,
      p.missing.length ? ` Not in it: ${andList(p.missing.map((id) => (((w.follow || {}).systems || []).find((s) => s.id === id) || { short: id }).short))}, read here as before.` : ""),
    total ? h("div", { class: "press-bar", "aria-hidden": "true" }, segs.map((sy) => h("span", { style: `flex:${sy.bytes}`, title: `${sy.short}: ${megabytes(sy.bytes)}` },
      sy.bytes / total > 0.06 ? h("small", {}, sy.abbr || sy.short) : null))) : null,
    total ? h("div", { class: "key", "aria-hidden": "true" }, h("span", {}, h("i"), "Each system's part, merged as it lands")) : null);
}

function welcomePace(w) {
  const e = w.estimate || {};
  const every = (s) => (s === 1 ? "1 request a second" : `1 request every ${s} seconds`);
  const slows = w.active_pace > w.interval;
  const pace = every(w.interval) + (slows ? ` while nobody is using the page and 1 every ${w.active_pace} seconds while someone is` : "");
  const games = (w.counts && w.counts.games) || 0;
  const reading = !!w.contact && e.requests > 0;
  // Exploring fills in title screens and snaps behind the reading; covers come when a page shows a game.
  const kinds = w.picture_kinds || [];
  const lane = w.explore ? kinds.some((k) => k !== "box") : kinds.length > 0;
  const kindNames = { title: "title screens", snap: "snaps" };
  const finish = async (start) => {
    await api("/api/settings", { setup_done: true });
    showSetup(false);
    if (start) {
      try { await api("/api/sync", {}); toast("Reading has begun"); pollJobs(true); }
      catch (err) { toast(err.message); }
    }
    location.hash = "#/";
  };
  const first = e.first || { systems: [], requests: 0 };
  const names = first.systems.map((id) => ((w.systems || []).find((s) => s.id === id) || { short: id }).short);
  const spread = e.days > 1 ? `, spread over ${e.days} days${e.ceiling_days >= e.days ? `, since it sends Wikimedia at most ${e.ceiling.toLocaleString()} background requests a day` : ""}` : "";
  const ex = e.explore || { systems: [], requests: 0 };
  const shortOf = (id) => (((w.follow || {}).systems || []).find((s) => s.id === id) || { short: id }).short;
  const exploring = w.explore ? (!ex.systems.length && !games
    ? para("No systems are followed yet, so there is nothing to read. Go back a step and tick the ones you'd like to read about.")
    : !w.contact
      ? para("History waits for a contact. Add one on Settings when you're ready, and Liner Notes starts from there.")
      : !e.requests
        ? para("Liner Notes has read all it can find for the systems you follow. From now on it asks only about what is new or changed.")
        : h("div", { class: "wf-stats" },
          ex.requests > 0 && ex.requests < e.requests
            ? h("div", { class: "first" }, h("b", {}, ex.says), h("span", {}, `for ${andList(ex.systems.map(shortOf))}, the best-known games first`)) : null,
          h("div", {}, h("b", {}, e.says), h("span", {}, ex.requests < e.requests ? `for everything you follow${spread}, then only what's new or changed`
            : `for ${andList(ex.systems.map(shortOf))}${spread}, the best-known games first, then only what's new or changed`)))) : null;
  const history_ = pressed(w) ? pressStats(w, e, spread) : exploring || (!games
    ? para("Nothing is in the library yet, so there is no history to read. Once the library has been read, Liner Notes reads its history at the pace set on Settings.")
    : !e.readable
      ? para("None of the systems in your library are ones Wikidata lists games for, so there is no history to read here. Pictures still come where libretro-thumbnails has them.")
      : !w.contact
        ? para("History waits for a contact. Add one on Settings when you're ready, and Liner Notes starts from there.")
        : !e.requests
          ? para("Liner Notes has read all it can find for this library. From now on it asks only about games that are new and articles that changed.")
          : h("div", { class: "wf-stats" },
            first.requests > 0 && first.requests < e.requests
              ? h("div", { class: "first" }, h("b", {}, first.says), h("span", {}, `for ${andList(names)}, read first`)) : null,
            h("div", {}, h("b", {}, e.says), h("span", {}, `for all ${plural((w.systems || []).length, "system")}${spread}, then only what's new or changed`))));
  const pictures = [];
  if (e.pictures) pictures.push(`Pictures come from GitHub, 1 every ${w.picture_pace} seconds: about ${e.pictures.toLocaleString()} ${e.picture_kinds.map((k) => kindNames[k]).join(" and ")}, ${e.pictures_say} in the background.`);
  if (!kinds.length && !w.explore) pictures.push("No pictures are fetched. Your library's own still show.");
  if (w.explore) pictures.push(lane ? "Title screens and snaps come from libretro-thumbnails as each game is read, the best-known first. Covers come when a page first shows a game."
    : "Covers come from libretro-thumbnails when a page first shows a game.");
  // The lanes: history at the idle pace, then a game opened (asked for at once) and the slower pace after it.
  const marks = [];
  for (let t = w.interval; t < 9.5; t += w.interval) marks.push([t, ""]);
  marks.push([9.5, "now"]);
  if (slows) for (let t = 9.5 + w.active_pace; t <= 20; t += w.active_pace) marks.push([t, "slow"]);
  else for (let t = 9.5 + w.interval; t <= 20; t += w.interval) marks.push([t, ""]);
  const minutes = Math.round((w.active_for || 120) / 60);
  const lanes = h("div", { class: "wf-lanes" }, pressLane(w),
    h("div", { class: "lane" },
      h("h3", {}, "History", h("small", {}, "Wikipedia and Wikidata")),
      h("p", {}, `${every(w.interval)} while nobody is using the page. Opening a game asks for it straight away`,
        slows ? `; for ${plural(minutes, "minute")} after, the background slows to 1 every ${w.active_pace} seconds.` : "."),
      paceRuler(marks, slows ? { from: 9.5, label: `For ${plural(minutes, "minute")} after you use the page` } : null),
      h("div", { class: "key", "aria-hidden": "true" }, h("span", {}, h("i"), "Background request"), h("span", {}, h("i", { class: "o" }), "The game you opened"))),
    lane ? h("div", { class: "lane" },
      h("h3", {}, "Pictures", h("small", {}, "libretro-thumbnails on GitHub")),
      h("p", {}, `1 every ${w.picture_pace} seconds, in the background.`, kinds.includes("box") ? " A box comes when a page first shows the game." : ""),
      paceRuler(Array.from({ length: Math.floor(20 / w.picture_pace) }, (_, i) => [(i + 1) * w.picture_pace, "g"]))) : null);
  return {
    eyebrow: "Last step", title: pressed(w) ? "Quick, then slow on purpose" : "Slow on purpose", art: lanes,
    body: [
      h("p", { class: "lede" }, pressed(w) ? "Most of it comes at once, in this month's pressing. The rest Liner Notes reads one page at a time, and remembers."
        : "Liner Notes reads one page at a time and remembers what it has read."),
      history_,
      h("p", { class: "note" }, reading ? `${pressed(w) ? "Then about" : "About"} ${e.requests.toLocaleString()} requests to Wikimedia${pressed(w) ? " for what the pressing lacks" : ""}, at ${pace}. ` : "",
        pictures.join(" "), pictures.length ? " " : "", "The times are rough, and the pace is set on Settings, as seconds between requests."),
      h("p", { class: "quote" }, "Wikimedia and GitHub serve everyone. A slow, steady reader is a good guest: one that never has to be asked to slow down."),
    ],
    say: reading ? "Either way, reading goes on in the background from now on." : pressed(w) ? "Either way, the pressing is merged as soon as you finish." : null,
    next: reading ? "Start reading" : "Finish",
    skip: reading ? "Just finish" : null,
    save: async () => { await finish(reading); return true; },
    done: () => {},
    skipped: () => finish(false),
  };
}

// -- settings ----------------------------------------------------------------------------------------
// The systems you follow and the welcome's choice, on Settings: the same timeline as setup's "What to
// explore", saved as it changes. A system just followed starts its reading in the background.
function followPanel(s) {
  const f = s.follow || {};
  const note = h("p", { class: "note" });
  let timer;
  const g = followGrid(f, (chosen) => {
    count();
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try { await api("/api/settings", { followed_systems: chosen }); toast(`Following ${plural(g.count(), "system")}`); } catch (e) { toast(e.message); }
    }, 600);
  });
  const count = () => {
    note.textContent = g.count() ? `${plural(g.count(), "system")} followed${g.shelf ? `, ${g.shelf} of them for the games on your shelf` : ""}. Each one's games are read from Wikidata in the background, the best known first.`
      : "Nothing followed yet. Tick a system and its games are read in the background, the best known first.";
  };
  count();
  const choice = (value, label) => {
    const radio = h("input", { type: "radio", name: "set-path", checked: !!s.explore === value });
    radio.addEventListener("change", async () => {
      if (!radio.checked) return;
      try { await api("/api/settings", { explore: value }); toast(value ? "Exploring" : "Starting from your library"); } catch (e) { toast(e.message); }
    });
    return h("label", { class: "toggle" }, radio, label);
  };
  return h("div", { class: "panel follow-panel", id: "follow" },
    h("h2", {}, "The systems you follow"),
    h("p", { class: "muted" }, "Liner Notes reads the history of every system with games on your shelf, and of any other system you follow here or from a system's page. You don't need a library to explore."),
    h("div", { class: "row" }, h("span", { class: "muted" }, "Setup starts"), choice(false, "From my library"), choice(true, "Just exploring"),
      h("span", { class: "spacer" }), runSetupAgain()),
    h("div", { class: "row follow-picks" }, g.picks),
    g.grid, note);
}

// Reading and pictures: what Wikimedia and libretro-thumbnails have given so far, what goes first,
// which pictures to fetch, and a way to pause the background or take back the room pictures use.
let refreshOpen = false; // kept while the panel is drawn again
// A settings field: what is typed in it and not saved yet stays when the page is drawn again around it.
const settingsField = (id, value, attrs) => h("input", { class: "text", id, value: $(`#${id}`)?.value ?? value, ...attrs });
function readingPanel(s, r, save) {
  const contact = settingsField("set-contact", s.contact, { placeholder: "you@example.org or https://example.org/about", style: "width:100%" });
  const interval = settingsField("set-interval", s.interval, { type: "number", min: "0.5", step: "0.5", style: "width:100px" });
  const auto = h("input", { type: "checkbox", checked: s.auto_history });
  auto.addEventListener("change", () => save({ auto_history: auto.checked }));
  const again = () => render({ quiet: true });

  // First systems are read in the order they were ticked.
  let first = [...(s.first_systems || [])];
  const firstBoxes = r.systems.map((sy) => {
    const box = h("input", { type: "checkbox", checked: first.includes(sy.id) });
    box.addEventListener("change", () => {
      first = box.checked ? [...first.filter((x) => x !== sy.id), sy.id] : first.filter((x) => x !== sy.id);
      save({ first_systems: first }, box.checked ? `${sy.name} is read first` : `${sy.name} takes its usual turn`);
    });
    return h("label", { class: "toggle" }, box, sy.name);
  });
  let kinds = [...(s.picture_kinds || PICTURE_KINDS.map(([k]) => k))];
  const kindBoxes = PICTURE_KINDS.map(([k, label]) => {
    const box = h("input", { type: "checkbox", checked: kinds.includes(k) });
    box.addEventListener("change", () => {
      kinds = PICTURE_KINDS.map(([x]) => x).filter((x) => (x === k ? box.checked : kinds.includes(x)));
      save({ picture_kinds: kinds });
    });
    return h("label", { class: "toggle" }, box, label);
  });

  const fetched = r.pictures.count + r.covers.count;
  const room = r.pictures.bytes + r.covers.bytes;
  const of = (n) => `${Number(n).toLocaleString()} of ${plural(r.games, "game")}`;
  // The systems picked to explore: their own line, or the only one with no library.
  const ex = r.explored || { games: 0 };
  const exOf = (n) => `${Number(n).toLocaleString()} of ${plural(ex.games, "game")} on the systems you follow`;
  const ledger = h("dl", { class: "facts ledger" },
    r.games || !ex.games ? [h("dt", {}, "Credits"), h("dd", {}, of(r.credits)), h("dt", {}, "Articles"), h("dd", {}, of(r.articles))] : null,
    ex.games ? [h("dt", {}, r.games ? "Exploring" : "Credits"), h("dd", {}, r.games ? `${exOf(ex.credits)} read, ${Number(ex.articles).toLocaleString()} with articles` : exOf(ex.credits)),
      r.games ? null : [h("dt", {}, "Articles"), h("dd", {}, exOf(ex.articles))]] : null,
    h("dt", {}, "Today"), h("dd", {}, `${Number(r.requests.today).toLocaleString()} of the day's ${Number(r.requests.ceiling).toLocaleString()} background requests to Wikimedia`),
    h("dt", {}, "Pictures"), h("dd", {}, fetched
      ? `${plural(r.pictures.count, "picture")} for game pages and ${plural(r.covers.count, "cover")} for games you don't have, ${fmtBytes(room)} in all`
      : "None fetched yet"));

  const gather = h("button", { class: "btn primary", onclick: async () => {
    await save({ contact: contact.value, interval: +interval.value }, "Saved");
    try { await api("/api/sync", {}); toast("Gathering history"); pollJobs(true); } catch (e) { toast(e.message); }
  } }, svg(ICON.sync), "Gather history now");
  const stop = busyButton({ class: "btn" }, "Stop for now", async () => {
    await api("/api/reading/stop", {});
    toast("Stopped for now");
    pollJobs(true);
    again();
  });
  const resume = busyButton({ class: "btn primary" }, "Resume", async () => {
    await api("/api/reading/resume", {});
    toast("Carrying on");
    pollJobs(true);
    again();
  });
  const forget = fetched ? busyButton({ class: "btn danger" }, `Forget fetched pictures (${fmtBytes(room)})`, async () => {
    if (!confirm(`Forget ${plural(fetched, "fetched picture")} (${fmtBytes(room)})? They are deleted from the data folder. Your library's own pictures stay where they are.`)) return;
    const out = await api("/api/pictures/forget", {});
    toast(out.stopped ? "Forgetting was cancelled before it began; nothing was deleted"
      : !out.done ? "Still forgetting; it finishes on its own"
      : out.failed ? `Forgot ${plural(out.pictures + out.covers, "picture")}; ${plural(out.failed, "picture")} could not be deleted (the activity log says why)`
      : `Forgot ${plural(out.pictures + out.covers, "picture")}`);
    again();
  }) : null;

  // Refresh: everything, the library, or one system, each with when it last ran to its end.
  const rf = r.refreshed || { systems: {} };
  const refreshRow = (label, st, body) => {
    st = st || {};
    const counted = st.began && st.of ? `${Number(st.done).toLocaleString()} of ${plural(st.of, "game")}` : "";
    const status = st.running ? `Refreshing now${counted ? `: ${counted}` : ""}`
      : st.began ? `Stopped part way${counted ? ` (${counted})` : ""}. Refresh carries on from there.`
      : st.at ? `Last refreshed ${fmtDay(st.at)}` : "Not refreshed since its first read";
    const btn = busyButton({ class: "btn small", "aria-label": `Refresh ${label}` }, "Refresh", async () => {
      await api("/api/refresh", body);
      toast(`Refreshing ${label}`);
      pollJobs(true);
      again();
    });
    btn.disabled = !!st.running || r.stopped;
    return h("tr", {}, h("td", {}, label), h("td", { class: "muted" }, status), h("td", { style: "text-align:right" }, btn));
  };
  // The systems wait behind a click, open while one of them is part way.
  const partWay = r.systems.some((sy) => { const st = rf.systems[sy.id] || {}; return st.running || st.began; });
  const refreshes = [h("table", { class: "list" }, h("tbody", {},
    refreshRow("Everything", rf.all, { scope: "all" }),
    refreshRow("Your library", rf.library, { scope: "library" }))),
  r.systems.length ? h("details", { class: "refresh-systems", open: partWay || refreshOpen, ontoggle: (e) => { refreshOpen = e.currentTarget.open; } },
    h("summary", {}, "One system at a time"),
    h("table", { class: "list" }, h("tbody", {}, r.systems.map((sy) => refreshRow(sy.name, rf.systems[sy.id], { scope: "system", system: sy.id }))))) : null];

  return h("div", { class: "panel" },
    h("h2", {}, "Reading and pictures"),
    h("p", { class: "muted" }, "History comes from Wikidata and Wikipedia, read slowly in the background. Pictures fill the gaps in your library and give Discover its covers for games you don't have."),
    ledger,
    r.stopped ? h("p", { class: "stopped-note" }, "Stopped for now. Pages you open still read their history and show their pictures; the rest waits until you resume, or until Liner Notes next starts.") : null,
    h("div", { class: "row", style: "margin-top:14px" },
      r.stopped ? resume : [gather, stop],
      h("label", { class: "toggle" }, auto, "Also after each library read")),
    s.setup_done ? null : h("p", { class: "note", style: "margin-top:8px" },
      r.stopped ? "After you resume, reading and pictures in the background still wait until setup is finished: "
        : "Reading and pictures in the background wait until setup is finished: ",
      h("a", { href: "#/welcome" }, "finish setting up"), ", save a contact here, or gather history once by hand."),
    h("h3", { class: "sub" }, "Refresh"),
    h("p", { class: "note" }, "Liner Notes reads each game's history and pictures once, and new games as they arrive. Nothing is read again on its own: refresh reads the credits again, an article only if it changed since, and asks libretro again for the pictures it didn't have. Pictures already here stay. A system covers its games you have and the pages you opened for those you don't; everything covers every system and the library. One game refreshes from its own page, and opening a page reads it again when its credits are 90 days old or its article was last checked 30 days ago."),
    refreshes,
    h("p", { class: "muted", style: "margin-top:22px" }, "Wikimedia asks every program that reads its sites to say who runs it, so they can get in touch if something goes wrong. Liner Notes sends only this contact, one request at a time, at most one per the pause below, and reads each article once (again only when you refresh and it changed)."),
    h("label", { class: "field" }, "Your contact: an email address, a web page or a User: page (several joined with ;)", contact),
    h("div", { class: "row", style: "margin-top:12px" },
      h("label", { class: "field" }, "Seconds between requests", interval),
      h("span", { class: "spacer" }),
      h("button", { class: "btn", onclick: () => save({ contact: contact.value, interval: +interval.value }) }, "Save")),
    firstBoxes.length ? [
      h("h3", { class: "sub" }, "Start with these systems"),
      h("p", { class: "note" }, "Their games are read first, in the order you tick them. The rest follow, the biggest folders first."),
      h("div", { class: "choices" }, firstBoxes)] : null,
    h("h3", { class: "sub" }, "Pictures where your library has none"),
    h("div", { class: "row" }, kindBoxes),
    h("p", { class: "note" }, "A picture comes when a page first shows it, and title screens and snaps also slowly in the background. They are kept in the data folder, and copied into the library for games that have none while writing into the library is on (under Library); the library's own pictures always win. These choices are for your own games: the covers Discover shows for games you don't have, and the pictures on their pages, come either way, when a page shows them or, for games that came out on this day, in the background."),
    h("div", { class: "row", style: "margin-top:12px" }, runSetupAgain(),
      h("span", { class: "note" }, "The first questions again (your contact, these systems, these pictures), with your answers so far.")),
    forget ? h("div", { class: "row", style: "margin-top:12px" }, forget,
      h("span", { class: "note" }, "They come back as pages show them, and in the background.")) : null,
    h("p", { class: "note", style: "margin-top:14px" }, credit()),
    h("p", { class: "note" }, "Text from Wikipedia is shown with its article, revision and licence (CC BY-SA 4.0). The Cutting Room Floor is only linked, never fetched: it is a small volunteer wiki that asks not to be scraped."));
}

// Settings' line for your corrections: Export downloads them in the shared list's format, Import reads such
// a file back after saying what it would do (corrections.import_text). The data folder keeps a copy too.
function correctionsPanel(s) {
  const file = h("input", { type: "file", accept: ".tsv,.txt,text/tab-separated-values,text/plain", hidden: true });
  file.addEventListener("change", async () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    try { importCorrections(await f.text()); } catch (e) { toast(e.message); }
  });
  const n = s.corrections || 0;
  return h("div", { class: "panel" },
    h("h2", {}, "Corrections"),
    h("p", { class: "muted" }, "What you told Liner Notes it has wrong. A copy is kept in the data folder too, so a database made anew gets them back."),
    h("div", { class: "row", style: "margin-top:12px" },
      h("span", { class: "muted" }, n ? `Your corrections: ${n.toLocaleString()}` : "No corrections of yours yet"),
      h("span", { class: "spacer" }),
      n ? h("a", { class: "btn ghost", href: "/api/corrections/export", download: "liner-notes-corrections.tsv" }, "Export") : null,
      h("button", { class: "btn ghost", onclick: () => file.click() }, "Import"), file));
}

async function importCorrections(text) {
  const out = await api("/api/corrections/import", { text, preview: true });
  const saves = out.new + out.newer;
  const go = busyButton({ class: "btn primary" }, saves === 1 ? "Import it" : `Import ${saves.toLocaleString()}`, async () => {
    const done = await api("/api/corrections/import", { text });
    close();
    toast(`Imported: ${done.said}`);
    render({ quiet: true });
  });
  const close = modal(
    h("h2", {}, "Import corrections"),
    h("p", {}, out.said),
    out.older ? h("p", { class: "note" }, "Where yours and the file's disagree, the newer one stays.") : null,
    out.problems.length ? h("p", { class: "note" }, out.problems.join(". ")) : null,
    h("div", { class: "row", style: "margin-top:16px" }, h("span", { class: "spacer" }),
      h("button", { class: "btn", onclick: () => close() }, saves ? "Cancel" : "Close"), saves ? go : null));
}

function adultPanel(s, save) {
  const current = s.adult_content || ADULT_MODE || "hide";
  ADULT_MODE = current;
  const count = Number(s.adult_count || 0);
  const opts = [
    ["hide", "Hide"],
    ["blur", "Show blurred"],
    ["show", "Show"],
  ];
  const radios = opts.map(([val, label]) => {
    const input = h("input", { type: "radio", name: "adult_content", value: val, checked: current === val });
    input.addEventListener("change", async () => {
      if (!input.checked) return;
      const msg = val === "hide" ? "Adult games hidden" : val === "blur" ? "Adult games shown blurred" : "Adult games shown";
      await save({ adult_content: val }, msg);
      adultRevealSet.clear();
      render({ quiet: true });
    });
    return h("label", { class: "adult-opt" }, input, h("span", {}, label));
  });
  return h("div", { class: "panel" },
    h("h2", {}, "Adult games"),
    h("p", { class: "muted" }, "Choose how games marked as adult appear on shelves, search, and pages."),
    h("div", { class: "adult-seg", role: "radiogroup", "aria-label": "Adult games" }, radios),
    h("p", { class: "note", style: "margin-top:10px" },
      count ? `${plural(count, "game")} flagged as adult. ` : "No games flagged as adult yet. ",
      "Blurred mode keeps adult games out of Spotlight and Hidden gems."));
}

route(/^\/settings(?:\/(follow))?$/, async ([part]) => {
  const [s, r, events] = await Promise.all([api("/api/settings"), api("/api/reading"), api("/api/events")]);
  if (s && s.adult_content) ADULT_MODE = s.adult_content;
  const follows = followPanel(s);
  // #/settings/follow (Discover's "Follow more") opens on the systems you follow.
  if (part === "follow" && !$(".settings")) setTimeout(() => { if (follows.isConnected) follows.scrollIntoView({ block: "start" }); }, 0);
  const discord = settingsField("set-discord", "", { type: "url", placeholder: s.discord ? "Saved (paste a new one to replace it)" : "https://discord.com/api/webhooks/…", style: "width:100%" });
  const hours = settingsField("set-hours", s.auto_library_hours, { type: "number", min: "0", style: "width:100px" });
  const others = h("input", { type: "checkbox", checked: s.other_languages });
  others.addEventListener("change", () => save({ other_languages: others.checked }));
  const fan = h("input", { type: "checkbox", checked: s.fan_translations });
  fan.addEventListener("change", () => save({ fan_translations: fan.checked }));
  const names = s.language_names || {};
  const lang = h("select", { class: "text" }, Object.keys(names).sort((a, b) => names[a].localeCompare(names[b]))
    .map((code) => h("option", { value: code, selected: (s.languages || ["en"])[0] === code }, names[code])));
  lang.addEventListener("change", () => save({ languages: [lang.value] }, `Games in ${names[lang.value]}`));
  const suggest = (s.suggest_systems || []).map((sy) => {
    const box = h("input", { type: "checkbox", checked: sy.on });
    box.addEventListener("change", () => save({ suggest: { [sy.id]: box.checked } }, box.checked ? `Suggesting ${sy.name} games` : `No more ${sy.name} suggestions`));
    return h("label", { class: "toggle" }, box, sy.name);
  });
  let last = Promise.resolve(); // one at a time: the later choice must land last
  const save = (body, msg) => (last = last.then(() => send(body, msg)));
  const send = async (body, msg) => {
    try {
      const updated = await api("/api/settings", body);
      if (updated && updated.adult_content) ADULT_MODE = updated.adult_content;
      toast(msg || "Saved");
    } catch (e) { toast(e.message); }
  };
  const once = h("input", { type: "checkbox", checked: s.hide_copies });
  once.addEventListener("change", () => save({ hide_copies: once.checked },
    once.checked ? "One card for each game" : "Every copy has its own card").then(() => render({ quiet: true })));
  const writes = h("input", { type: "checkbox", checked: s.write_library });
  writes.addEventListener("change", () => save({ write_library: writes.checked },
    writes.checked ? "Writing pictures and history into the library" : "The library is left as it is"));
  const anyWritable = Object.values(s.writable || {}).some(Boolean);
  const takes = h("input", { type: "checkbox", checked: s.write_frames });
  takes.addEventListener("change", () => save({ write_frames: takes.checked },
    takes.checked ? "Writing Picture Disc frames into the library" : "No more Picture Disc frames written"));
  const ig = s.igdb || {};
  const igf = igdbFields(ig);
  const igdbPanel = h("div", { class: "panel" },
    h("h2", {}, "IGDB"),
    h("p", { class: "muted" }, "Optional. Box art and several screenshots from IGDB for games your library and libretro-thumbnails have none for, matched by the IGDB id Wikidata gives each game, else by name.",
      anyWritable && s.write_library ? " They are written into the library with the rest." : ""),
    ig.from_server ? h("p", { class: "note" }, `On: the server gives the keys (client id ${ig.client_id}). ${Number(ig.matched).toLocaleString()} games matched so far.`)
      : [
        ig.on ? h("p", { class: "note" }, ig.refused ? "Twitch refused the saved keys. Paste new ones." : `On, with client id ${ig.client_id}. ${Number(ig.matched).toLocaleString()} games matched so far.`)
          : h("p", { class: "note" }, "Off. It takes a free Twitch developer app: register one at ",
            h("a", { href: TWITCH_CONSOLE, target: "_blank", rel: "noopener noreferrer" }, "dev.twitch.tv/console"),
            " (OAuth redirect http://localhost, category Application Integration), then paste its Client ID and a new Client Secret here."),
        igf.body,
        h("div", { class: "row", style: "margin-top:12px" },
          h("span", { class: "spacer" }),
          ig.on ? busyButton({ class: "btn ghost" }, "Remove the keys", async () => {
            await api("/api/settings", { igdb_id: "", igdb_secret: "" });
            toast("IGDB is off");
            render({ quiet: true });
          }) : null,
          busyButton({ class: "btn" }, "Save", async () => {
            await api("/api/settings", { igdb_id: igf.id.value, igdb_secret: igf.secret.value });
            for (const el of $$("#igdb-id, #igdb-secret")) el.value = ""; // those on screen: a redraw may have replaced these
            toast("IGDB is set up");
            render({ quiet: true });
          }))]);
  return h("div", {},
    h("h1", { class: "page-title" }, "Settings"),
    h("div", { class: "settings" },
      // Exploring, the systems you follow lead; with a library they come last, after everything it had.
      MODE.library ? null : follows,
      readingPanel(s, r, save),
      h("div", { class: "panel" },
        h("h2", {}, "Library"),
        h("p", { class: "muted" }, "Liner Notes adds to the library only what it lacks, and never replaces a file or a field that is there."),
        s.libraries.map((l) => h("p", {}, h("b", {}, l.name), " ", h("code", {}, l.path),
          (s.writable || {})[l.name] ? null : h("span", { class: "muted" }, " (read-only: nothing is written here)"))),
        h("label", { class: "toggle" }, once, "Hide duplicates"),
        h("p", { class: "note" }, "Several copies of one game on a system (another release, a tape and a disk, its second side) show as one card, the one with the best cover. So do loose files copied off a disk that is here too: its levels, pictures and music. The game's page links to the rest. A collection's numbered disks (C64CD'96 Disk 0001) are one card, which opens the list of them.",
          s.copies || s.pieces || s.collected ? ` ${s.hide_copies ? "Hidden now" : "Would hide"}: ${s.copies.toLocaleString()} copies, ${plural(s.pieces, "loose file")} and ${plural(s.collected, "disk")} of collections.` : ""),
        anyWritable ? h("label", { class: "toggle" }, writes, "Write pictures and history into the library") : null,
        anyWritable ? h("p", { class: "note" }, "For games whose gamelist has none: the box and screenshots (from IGDB when it is set up, else libretro-thumbnails), the lead of the Wikipedia article as the description, and the developer, publisher, genre and release day from Wikidata. A handheld then shows them too, whether the game reaches it by Send to device or on a card. Nothing already there is replaced.") : null,
        anyWritable && s.old_credits ? h("div", { class: "row", style: "margin-top:8px" },
          h("span", { class: "muted" }, `${plural(s.old_credits, "game")} may still have credits Liner Notes wrote for a wrong match`),
          h("span", { class: "spacer" }),
          busyButton({ class: "btn ghost" }, "Look at them", oldCreditsList)) : null,
        anyWritable && s.frames_here ? h("label", { class: "toggle" }, takes, "Write Picture Disc frames too") : null,
        anyWritable && s.frames_here ? h("p", { class: "note" }, "A game with no screenshots gets its Picture Disc title screen and gameplay ahead of libretro's.",
          " A frame you mark wrong later, or one Picture Disc takes down, comes back out of the library, unless the file has changed since.",
          s.write_library ? "" : " Needs the setting above.") : null,
        s.dats ? h("p", { class: "note" }, "No-Intro DATs: ", h("code", {}, s.dats)) : null,
        h("div", { class: "row", style: "margin-top:12px" },
          h("label", { class: "field" }, "Read it again every (hours, 0 = never)", hours),
          h("span", { class: "spacer" }),
          h("button", { class: "btn", onclick: () => save({ auto_library_hours: +hours.value }) }, "Save"),
          h("button", { class: "btn primary", onclick: async () => { await api("/api/scan", {}); toast("Reading the library"); pollJobs(true); } }, svg(ICON.scan), "Read now"))),
      igdbPanel,
      h("div", { class: "panel" },
        h("h2", {}, "Games you don't have"),
        h("p", { class: "muted" }, "Discover suggests games from Wikidata's list for each of your systems. Their covers come from the same place as the pictures under Reading and pictures."),
        h("label", { class: "field" }, "The language you play in", lang),
        h("p", { class: "note" }, "A game that never came out in it is left off Discover and the missing lists, going by the names of its known dumps (or, when those say nothing, its cover's). Search still finds it, last, with a note."),
        h("label", { class: "toggle" }, fan, "Count fan translations into it"),
        h("label", { class: "toggle" }, others, "Include games in other languages anyway"),
        suggest.length ? h("p", { class: "note", style: "margin:14px 0 6px" }, "Suggest games from these systems on Discover. A system's own page still lists all of them.") : null,
        suggest.length ? h("div", { class: "suggest-systems" }, suggest) : null,
        h("div", { class: "row", style: "margin-top:12px" },
          h("span", { class: "muted" }, s.not_interested ? `${plural(s.not_interested, "game")} marked Not interested` : "Nothing marked Not interested"),
          h("span", { class: "spacer" }),
          s.not_interested ? h("button", { class: "btn ghost", onclick: () => save({ clear_not_interested: true }, "They're back").then(() => render({ quiet: true })) }, "Suggest them again") : null)),
      correctionsPanel(s),
      adultPanel(s, save),
      h("div", { class: "panel" },
        h("h2", {}, "Requests"),
        h("p", { class: "muted" }, "Request a game you don't have and it waits on the Requests page until it is in your library.")),
      pluginsPanel(s),
      h("div", { class: "panel" },
        h("h2", {}, "Discord"),
        h("p", { class: "muted" }, "A webhook to tell a channel when a game reaches a device, or a request arrives."),
        h("label", { class: "field" }, "Webhook URL", discord),
        h("div", { class: "row", style: "margin-top:12px" },
          h("span", { class: "spacer" }),
          s.discord ? h("button", { class: "btn ghost", onclick: () => save({ discord: "" }, "Removed") }, "Remove") : null,
          h("button", { class: "btn", onclick: () => save({ discord: discord.value }) }, "Save"))),
      sourcesPanel(s),
      h("div", { class: "panel" },
        h("h2", {}, "Activity"),
        h("div", { class: "log" }, events.length ? events.map((e) => h("div", {}, h("b", {}, new Date(e.at * 1000).toLocaleString()), e.message)) : h("p", { class: "muted" }, "Nothing yet.")),
        h("p", { class: "note", style: "margin-top:10px" }, `Liner Notes ${s.version}`)),
      MODE.library ? follows : null));
});

// Where this comes from: each source the monthly pressing carries (Service.sources), with what it gives,
// its licence and a link, and with a pressing in use its month, its CREDITS.md and the takedown page.
function sourcesPanel(s) {
  const src = s.sources || { list: [] };
  const use = src.pressing || {};
  const out = (href, text) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);
  return h("div", { class: "panel sources" },
    h("h2", {}, "Where this comes from"),
    h("p", { class: "muted" }, use.month
      ? ["Much of it came in the ", out(src.home, `${use.month} pressing`), ", a monthly pack of these sources read once for everyone. What it lacks is read here, first hand."]
      : src.off ? "Everything here is read first hand from these sources. The monthly pressing is switched off."
        : "Everything here so far was read first hand from these sources. Once a monthly pressing is published, it brings the same, read once for everyone."),
    h("ul", { class: "source-list" }, src.list.map((x) => h("li", {}, out(x.url, x.name), h("span", { class: "gives" }, x.gives), out(x.licence_url, x.licence)))),
    h("p", { class: "note" }, use.month ? ["The pressing as a whole is under CC BY-SA 4.0. ", out(src.credits, "Its credits"),
      " name what was taken from each source and which version; to ask for something to leave every pressing, see ", out(src.takedown, "taking something down"), ". "] : "",
      "Liner Notes' code is MIT. IGDB's pictures come with your own key and are never in a pressing."));
}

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
  // A pause says why and until when (in the reader's time zone), so the bar doesn't look stuck;
  // the time left is measured afresh after it.
  const pause = j.pause ? j.pause + (j.pause_until ? `, back at ${fmtClock(j.pause_until)}` : "") : "";
  if (pause) jobsPace.delete(j.id);
  const left = c && !pause ? timeLeft(j, c) : "";
  const kids = [h("b", {}, h("span", { class: "dot" }), j.title),
    j.progress ? h("div", {}, j.progress) : null,
    pause ? h("div", { class: "why" }, pause) : note ? h("div", { class: "why" }, note) : null,
    left ? h("div", { class: "why" }, left) : null,
    h("div", { class: pct === null ? "bar" : "bar known" }, h("i", pct === null ? {} : { style: `width:${Math.max(2, pct).toFixed(1)}%` }))];
  return j.lane === "wiki" ? h("a", { class: "job", href: "#/settings", title: "History settings and the activity log" }, kids)
    : h("div", { class: "job" }, kids);
}

// The Wikidata item the game page on screen is about, once it has loaded (its reads go by the item).
let shownQid = { key: null, qid: null };
// The keys the open page's reads carry in the jobs list: a game's own (its pin) and app.read_key's for
// its Wikidata item; for a game you don't have, the item's from the address. A query after the
// address doesn't count, as the router ignores it.
const gameOnScreen = () => {
  try {
    const path = location.hash.split("?")[0];
    if (path.startsWith("#/game/")) {
      const key = decodeURIComponent(path.slice(7));
      return shownQid.key === key && shownQid.qid ? [key, `qid:${shownQid.qid}`] : [key];
    }
    const m = /^#\/item\/([^/]+)\/(Q\d+|d-[0-9a-fA-F]+)$/.exec(path);
    if (!m) return [];
    const sys = decodeURIComponent(m[1]);
    return m[2].startsWith("Q") ? [`qid:${m[2]}`, `rejoin:${sys}`] : [`rejoin:${sys}`];
  } catch (e) { return []; }
};

// A quiet re-render that leaves the reader where they were on the page.
let owed = null;
async function refreshInPlace() {
  owed = editing() ? location.hash : null; // held back while the reader types; pollJobs tries again
  if (owed === null) await render({ quiet: true, poll: true });
}

// The counts beside Requests and Devices in the sidebar.
async function pollBadges() {
  try {
    const b = await api("/api/badges", undefined, { poll: true });
    for (const el of $$(".rail nav .n")) {
      const n = b[el.dataset.count] || 0;
      el.hidden = !n;
      el.textContent = n;
    }
    showSetup(!!b.setup);
    applyMode(b);
  } catch (e) { /* offline for a moment */ }
}

async function pollJobs(soon) {
  clearTimeout(jobsTimer);
  let next = 15000;
  pollBadges();
  try {
    const jobs = await api("/api/jobs", undefined, { poll: true });
    const live = jobs.filter((j) => j.state === "running" || j.state === "queued");
    const recentFail = jobs.filter((j) => j.state === "failed" && Date.now() / 1000 - j.finished < 120);
    // Reads for an open page ("wiki-now") show on that page, not in the rail: they come and go too often.
    const rail = (j) => j.lane !== "wiki-now";
    $("#jobs").replaceChildren(...live.filter(rail).slice(0, 3).map(jobView),
      ...recentFail.filter(rail).slice(0, 1).map((j) => h("div", { class: "job" }, h("b", { style: "color:var(--bad)" }, j.title), j.error)));
    // Jobs that finished since the last poll, including ones too quick to be seen running.
    const ended = jobs.filter((j) => !live.includes(j) && (jobsSeen.has(j.id) ? ["running", "queued"].includes(jobsSeen.get(j.id)) : pollJobs.primed));
    jobsSeen.clear();
    for (const j of jobs) jobsSeen.set(j.id, j.state);
    for (const id of [...jobsPace.keys()]) if (!live.some((j) => j.id === id)) jobsPace.delete(id);
    pollJobs.primed = true;
    window.dispatchEvent(new CustomEvent("linernotes:jobs", { detail: jobs }));
    if (live.length) next = 2500;
    const keys = gameOnScreen();
    // Any end, not only "done": a read that failed (the gate closed mid-read) must not leave
    // the page saying it is reading.
    if (ended.some((j) => j.key && keys.includes(j.key)) || (owed === location.hash && !editing())) refreshInPlace();
    else if (pollJobs.wasLive && !live.length && location.hash.startsWith("#/devices")) refreshUnasked();
    else if (ended.some((j) => (j.name || "").startsWith("refresh:")) && location.hash.startsWith("#/settings")) refreshUnasked();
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
  if (q) { $("#q").blur(); location.hash = `#/search?q=${encodeURIComponent(q)}`; }
});
$("#menu").addEventListener("click", (e) => {
  e.stopPropagation();
  setRail(!$("#rail").classList.contains("open"));
});
document.addEventListener("keydown", (e) => {
  if (!$("#rail").classList.contains("open")) return;
  if (e.key === "Escape") { setRail(false); $("#menu").focus(); }
  if (e.key === "Tab") trapFocus(e, $("#rail"));
});
document.addEventListener("click", (e) => {
  if ($("#rail").classList.contains("open") && !e.target.closest("#rail")) setRail(false);
});
$(".skip").addEventListener("click", (e) => { e.preventDefault(); $("#main").focus(); });
window.addEventListener("hashchange", () => { document.title = tab = "Liner Notes"; render(); });
// -- plugins ----------------------------------------------------------------------------------------
// A plugin's script comes from this same server, out of the folder its owner put it in, and registers
// hooks by name: requestState(r, where), requestActions(r, ctx), requestDetail(r, reload),
// requestsPanel(reload) giving {node, busy}, and settings(info). The page calls them at those places and
// names no plugin itself. A hook that throws is logged and skipped (docs/design/plugins.md).
const PLUGINS = new Map();

function pluginHooks(hook) {
  return [...PLUGINS.entries()].filter(([, hooks]) => typeof hooks[hook] === "function");
}

function pluginCall(name, hooks, hook, args) {
  try { return hooks[hook](...args); } catch (e) { console.error(`plugin ${name}: ${hook}`, e); return null; }
}

// The first answer a plugin gives.
function pluginOne(hook, ...args) {
  for (const [name, hooks] of pluginHooks(hook)) {
    const out = pluginCall(name, hooks, hook, args);
    if (out) return out;
  }
  return null;
}

// Every plugin's answers, flattened, without the empty ones: safe to spread into append().
function pluginAll(hook, ...args) {
  return pluginHooks(hook).flatMap(([name, hooks]) => [pluginCall(name, hooks, hook, args)].flat()).filter(Boolean);
}

// The plugins the server loaded, each with its panel, and those it couldn't load and why.
function pluginsPanel(s) {
  const loaded = s.plugins || [], failed = s.plugins_failed || [];
  if (!loaded.length && !failed.length) return null;
  return h("div", { class: "panel" },
    h("h2", {}, "Plugins"),
    h("p", { class: "muted" }, "Installed on this server by its owner, from the data folder's plugins folder."),
    loaded.map((p) => h("div", { class: "plugin" },
      h("p", {}, h("b", {}, p.title || p.name), p.version ? h("span", { class: "muted" }, ` ${p.version}`) : null),
      // A program it runs that this server lacks: what it does with it won't work until it is installed.
      (p.needs || []).filter((n) => !n.found).map((n) => h("p", { class: "note" },
        "This server doesn't have ", h("b", {}, n.program), `, which it uses for ${n.why}.`)),
      ...(PLUGINS.has(p.name) && typeof PLUGINS.get(p.name).settings === "function"
        ? [pluginCall(p.name, PLUGINS.get(p.name), "settings", [p.settings])].flat().filter(Boolean) : []))),
    failed.map((p) => h("p", { class: "note" }, h("b", {}, p.name), ` was not loaded: ${p.why}`)));
}

let pluginsAsked = false;
function loadPlugins(s) {
  if (pluginsAsked) return;
  pluginsAsked = true;
  for (const p of s.plugins || []) {
    if (p.style) document.head.append(h("link", { rel: "stylesheet", href: p.style }));
    if (p.script) document.head.append(h("script", { src: p.script, defer: true }));
  }
}

// What a plugin's script gets: registration, and the page's own helpers so its controls look like the rest.
window.LinerNotes = {
  register(name, hooks) {
    PLUGINS.set(String(name), hooks || {});
    // Draw a page that has request controls again, so the plugin's appear.
    if (/^#\/(requests|item\/|settings)/.test(location.hash)) render({ quiet: true });
  },
  h, svg, ICON, api, toast, modal, busyButton, fmtBytes, ago, plural, render, pollJobs, watchRequests,
  requestState, itemHref, gameHref, DEV,
};

// Plugins' scripts and stylesheets, once, from this same server (docs/design/plugins.md).
api("/api/settings").then((s) => { if (s && s.adult_content) ADULT_MODE = s.adult_content; loadPlugins(s); }).catch(() => {});
render();
pollJobs();

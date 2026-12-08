/* A minimal home-screen launcher for Samsung Tizen TVs.
 * No framework, no build step. Paints from cache synchronously, then does
 * everything else (config refresh, app lookup) after first paint. */
(function () {
  "use strict";

  var VERSION = (window.FRAME_HOME_DEFAULTS && window.FRAME_HOME_DEFAULTS.appVersion) || "dev";
  var STORE_KEY = window.FRAME_HOME_STORE_KEY || "fh.config.v1";   // previews use their own key
  var TV_VIEWER = "org.tizen.tv-viewer";
  var MAIN_OP = "http://tizen.org/appcontrol/operation/main";
  var KEY = { LEFT: 37, UP: 38, RIGHT: 39, DOWN: 40, ENTER: 13, BACK: 10009, ESC: 27 };

  var tizen = window.tizen || null;
  var $ = function (id) { return document.getElementById(id); };
  var log = function () { if (window.console) console.log.apply(console, ["[fh]"].concat([].slice.call(arguments))); };

  // ---------- config ----------
  function loadCached() {
    try {
      var raw = localStorage.getItem(STORE_KEY);
      // A layout installed from the computer carries a newer stamp than the cached one and wins.
      var d = window.FRAME_HOME_DEFAULTS || {};
      if (raw) { var c = JSON.parse(raw); if (valid(c) && !((d.stamp || 0) > (c.stamp || 0))) return c; }
    } catch (e) { /* corrupt cache: fall through to defaults */ }
    return window.FRAME_HOME_DEFAULTS;
  }
  function valid(c) { return c && Array.isArray(c.rows) && c.rows.length && c.rows.every(function (r) { return Array.isArray(r.tiles); }); }

  var config = loadCached();
  var installed = null;   // { appId: {name, iconPath} } once known
  // Old builds cached TV icons and multi-MB background data URLs here; parsing them slowed every start.
  try { localStorage.removeItem("fh.icons.v1"); localStorage.removeItem("fh.bg.v2"); } catch (e) { /* ignore */ }
  var resolvedId = {};    // tile.id -> appId actually used on this TV

  // ---------- icons ----------
  var ICONS = {
    cast: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M3 18.5a2.5 2.5 0 0 1 2.5 2.5M3 14.5a6.5 6.5 0 0 1 6.5 6.5M3 10.5A10.5 10.5 0 0 1 13.5 21"/><path d="M3 7V5.5A1.5 1.5 0 0 1 4.5 4h15A1.5 1.5 0 0 1 21 5.5v13a1.5 1.5 0 0 1-1.5 1.5H17"/></svg>',
    gamepad: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M7 7h10a5 5 0 0 1 4.9 6l-.7 3.4a2.4 2.4 0 0 1-4.1 1.1L14.8 15H9.2l-2.3 2.5a2.4 2.4 0 0 1-4.1-1.1L2.1 13A5 5 0 0 1 7 7z"/><path d="M7.5 10v3M6 11.5h3"/><circle cx="16" cy="10.5" r=".6" fill="currentColor"/><circle cx="17.5" cy="12.5" r=".6" fill="currentColor"/></svg>',
    tv: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><rect x="2.5" y="5" width="19" height="12.5" rx="1.5"/><path d="M8 21h8M9 2.5l3 2.5 3-2.5"/></svg>',
    box: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3" y="8" width="18" height="8" rx="1.5"/><path d="M6.5 12h3" stroke-linecap="round"/><circle cx="17" cy="12" r=".7" fill="currentColor"/></svg>',
    game: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="4" y="3" width="16" height="18" rx="2"/><path d="M9 3v18M15 3v18" opacity=".5"/></svg>',
    art: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><rect x="2.5" y="4" width="19" height="16" rx="1"/><rect x="5.5" y="7" width="13" height="10"/><path d="M5.5 15l3.5-3.5 3 3 2-2 4.5 4.5"/><circle cx="15" cy="9.8" r="1"/></svg>',
    gear: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>',
    music: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M9 18V5l11-2v13"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/></svg>',
    play: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><circle cx="12" cy="12" r="9.5"/><path d="M10 8.5v7l6-3.5z"/></svg>'
  };
  // Text wordmarks for the streaming apps (no logo files shipped).
  var WORDMARKS = {
    netflix: '<span class="wordmark" style="color:#e50914;letter-spacing:1px">NETFLIX</span>',
    youtube: '<svg viewBox="0 0 28 20" style="width:96px;height:68px"><rect width="28" height="20" rx="5" fill="#ff0033"/><path d="M11 6l7 4-7 4z" fill="#fff"/></svg>',
    prime: '<span class="wordmark" style="color:#e9f2ff;font-weight:600;text-transform:lowercase">prime <span style="color:#1aa0ff">video</span></span>',
    disney: '<span class="wordmark" style="color:#f5f8ff;font-weight:600;font-style:italic">Disney<span style="color:#61d4ff">+</span></span>',
    appletv: '<span class="wordmark" style="color:#fff;font-weight:600">tv</span>'
  };
  var SHOW_LABEL = { youtube: true, appletv: true };

  // TV-supplied icons were often wrong or tiny, so "official" now means the bundled logo (t.fallback).
  function iconHtml(t) {
    var icon = t.icon === "official" ? (t.fallback || t.id) : (t.icon || "");
    if (/^(https?:|data:)/.test(icon) || /\.(svg|png|jpe?g|webp)$/i.test(icon)) return '<img class="logo" src="' + esc(icon) + '" alt="">';
    if (WORDMARKS[icon]) return WORDMARKS[icon];
    return ICONS[icon] || ICONS.play;
  }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return "&#" + c.charCodeAt(0) + ";"; }); }

  // ---------- render + focus ----------
  var rows = [];       // [[{tile, el}]], row index -1 = hidden row
  var hiddenRow = [];
  var pos = { r: 0, c: 0 };

  function tileEl(t) {
    var el = document.createElement("div");
    el.className = "tile";
    el.setAttribute("data-id", t.id);
    if (t.type === "continue") return continueEl(el, t);
    if (t.color) el.style.background = t.color;
    if (t.logoWhite) el.classList.add("logo-white");
    var key = t.icon === "official" ? (t.fallback || t.id) : t.icon;
    var isLogo = /\.(svg|png|jpe?g|webp)$/i.test(key || "");
    var showLabel = !isLogo && (!WORDMARKS[key] || SHOW_LABEL[key] || /^(https?:|data:)/.test(t.icon || ""));
    el.innerHTML = iconHtml(t) + (showLabel ? '<div class="label fh-label">' + esc(t.label || "") + "</div>" : "");
    return el;
  }

  function render(keepId) {
    document.documentElement.setAttribute("data-font", config.font || "syne");
    document.documentElement.setAttribute("data-label", config.labelFont || "figtree");
    weather();
    setTimeout(applyBackground, 800);   // tiles and clock first; the photo can follow
    var grid = $("grid"), hid = $("hidden");
    grid.innerHTML = ""; hid.innerHTML = "";
    rowEls = [];
    rows = buildRows().map(function (row) {
      var div = document.createElement("div");
      div.className = "row";
      var items = row.tiles.map(function (t) { var el = tileEl(t); div.appendChild(el); return { tile: t, el: el }; });
      grid.appendChild(div);
      rowEls.push(div);
      return items;
    });
    $("fade").style.visibility = rows.length > VISIBLE_ROWS ? "visible" : "hidden";
    hiddenRow = (config.hidden || []).map(function (t) { var el = tileEl(t); hid.appendChild(el); return { tile: t, el: el }; });
    markMissing();
    pos = { r: 0, c: 0 };
    scrollTop = 0;
    if (keepId) {
      rows.forEach(function (r, ri) { r.forEach(function (it, ci) { if (it.tile.id === keepId) pos = { r: ri, c: ci }; }); });
    }
    paintFocus();
  }

  // The layout's rows, with two things filled in from the TV itself:
  //  - a tile of type "inputs" becomes one tile per HDMI device that is actually plugged in
  //  - a "Continue watching" row appears under the app rows when apps report something to resume
  var PER_ROW = 5, VISIBLE_ROWS = 3, ROW_HEIGHT = 234;
  var rowEls = [], scrollTop = 0;
  function buildRows() {
    var out = [], lastApps = -1;
    config.rows.forEach(function (row) {
      var tiles = [];
      row.tiles.forEach(function (t) { if (t.type === "inputs") tiles = tiles.concat(inputTiles(t)); else tiles.push(t); });
      for (var i = 0; i < tiles.length; i += PER_ROW) out.push({ id: row.id, tiles: tiles.slice(i, i + PER_ROW) });
      if (tiles.length && /^apps/.test(row.id || "")) lastApps = out.length - 1;
    });
    if (continueItems.length) out.splice(lastApps + 1, 0, { id: "continue", tiles: continueItems.slice(0, PER_ROW) });
    return out;
  }

  function rowAt(r) { return r === -1 ? hiddenRow : rows[r]; }
  function current() { var row = rowAt(pos.r); return row && row[pos.c]; }
  var focusedEl = null;
  // Key-to-frame latency for focus moves; one summary per 12 moves goes to the Mac.
  var moveTimes = [];
  function measureMove() {
    var t = Date.now();
    requestAnimationFrame(function () { requestAnimationFrame(function () {
      moveTimes.push(Date.now() - t);
      if (moveTimes.length >= 12) { var m = moveTimes.slice().sort(function (a, b) { return a - b; }); perf("move-frame-ms median=" + m[6] + " max=" + m[11], m[6]); moveTimes = []; }
    }); });
  }
  var ring = null;
  function paintFocus(jump) {
    if (focusedEl) focusedEl.classList.remove("focus");
    var it = current();
    focusedEl = it ? it.el : null;
    if (focusedEl) focusedEl.classList.add("focus");
    var grid = $("grid");
    if (pos.r >= 0) {
      if (pos.r < scrollTop) scrollTop = pos.r;
      if (pos.r > scrollTop + VISIBLE_ROWS - 1) scrollTop = pos.r - VISIBLE_ROWS + 1;
      grid.style.transform = "translate3d(0," + (-scrollTop * ROW_HEIGHT) + "px,0)";
      for (var ri = 0; ri < rowEls.length; ri++) rowEls[ri].style.visibility = ri < scrollTop ? "hidden" : "";
    }
    if (!ring || ring.parentNode !== grid) { ring = document.createElement("div"); ring.id = "focusring"; grid.appendChild(ring); jump = true; }
    var inGrid = focusedEl && focusedEl.offsetParent === grid;
    ring.className = (jump ? "jump" : "") + (inGrid ? "" : " hidden");
    if (inGrid) ring.style.transform = "translate3d(" + focusedEl.offsetLeft + "px," + focusedEl.offsetTop + "px,0)";
  }

  function move(dr, dc) {
    var r = pos.r, c = pos.c;
    if (dc) {
      var row = rowAt(r);
      c = Math.max(0, Math.min(row.length - 1, c + dc));
    } else {
      var nr = r + dr;
      if (nr === -1 && hiddenRow.length) { r = -1; c = 0; }
      else if (nr >= 0 && nr < rows.length) {
        // Keep roughly the same horizontal position when switching rows.
        c = r === -1 ? 0 : Math.min(c, rows[nr].length - 1);
        r = nr;
      }
    }
    if (r !== pos.r || c !== pos.c) { pos = { r: r, c: c }; paintFocus(); measureMove(); }
  }

  // ---------- background ----------
  // config.backgrounds = [{url, title, credit}] rotates; config.background (one URL) also
  // works. Each image is downscaled to 1920x1080 and cached (a few at a time) as a data
  // URL, so Home paints instantly and keeps working when the Mac is asleep.
  // config.backgroundRotate: "home" (next image each time Home opens) or minutes.
  var BG_IDX_KEY = "fh.bgidx.v1", BG_MAX_CACHED = 4;
  var bgShown = null, bgTimer = null, bgWarm = {};
  function bgList() {
    var list = Array.isArray(config.backgrounds) ? config.backgrounds.filter(function (b) { return b && b.url; }) : [];
    if (!list.length && config.background) list = [{ url: config.background }];
    return list;
  }
  // Backgrounds are plain image URLs: bundled files (bg/...) load instantly from the package;
  // remote ones rely on the browser cache. No canvas re-encoding or localStorage (both block input).
  function loadBg(url, done) {
    if (bgWarm[url]) return done(url);
    var img = new Image();
    img.onload = function () { bgWarm[url] = true; done(url); };
    img.onerror = function () { done(null); };
    img.src = url;
  }
  function bgIndex(n) {
    if (config.backgroundRotate === "daily") {   // one image per day, same all day
      var off = typeof config.utcOffsetMin === "number" ? config.utcOffsetMin : -new Date().getTimezoneOffset();
      return Math.floor((Date.now() + off * 60000) / 86400000) % n;
    }
    var i = parseInt(localStorage.getItem(BG_IDX_KEY) || "0", 10) || 0;
    return ((i % n) + n) % n;
  }
  function applyBackground(advance) {
    var list = bgList();
    var dim = typeof config.backgroundDim === "number" ? config.backgroundDim : 0.45;
    $("bgshade").style.background = "linear-gradient(180deg, rgba(0,0,0," + (dim * 0.6) + ") 0%, rgba(0,0,0," + dim + ") 45%, rgba(0,0,0," + Math.min(1, dim + 0.2) + ") 100%)";
    clearTimeout(bgTimer);
    if (!list.length) { $("bg").style.visibility = "hidden"; $("credit").textContent = ""; bgShown = null; return; }
    var i = bgIndex(list.length);
    if (advance && list.length > 1) { i = (i + 1) % list.length; localStorage.setItem(BG_IDX_KEY, String(i)); }
    var entry = list[i];
    var mins = Number(config.backgroundRotate);
    if (mins > 0 && list.length > 1) bgTimer = setTimeout(function () { if (!document.hidden) applyBackground(true); }, mins * 60000);
    if (entry.url === bgShown) return;
    loadBg(entry.url, function (src) {
      if (!src) return;   // unreachable: keep whatever is showing
      var now = bgList()[bgIndex(bgList().length)];
      if (bgShown && (!now || now.url !== entry.url)) return;   // superseded by a newer pick
      bgShown = entry.url;
      $("bg").style.backgroundImage = 'url("' + src + '")';
      $("bg").style.visibility = "visible";
      $("credit").textContent = [entry.title, entry.credit].filter(Boolean).join("  ·  ");
      // Warm the next one so rotation is instant later.
      var next = list[(i + 1) % list.length];
      if (next && next.url !== entry.url && !bgWarm[next.url]) setTimeout(function () { loadBg(next.url, function () {}); }, 1500);
    });
  }

  // ---------- HDMI inputs: only what is plugged in ----------
  // The TV says which HDMI ports have a device and what it is called. The last answer is
  // remembered so the first paint is right; a fresh answer redraws only if something changed.
  var SRC_KEY = "fh.src.v1";
  var knownSources = [];
  try { knownSources = JSON.parse(localStorage.getItem(SRC_KEY) || "[]") || []; } catch (e) { knownSources = []; }
  function inputIcon(name) {
    if (/playstation|ps[345]|xbox|switch|nintendo|steam|console|game/i.test(name)) return "gamepad";
    if (/chromecast|cast|google/i.test(name)) return "cast";
    if (/apple|roku|fire|shield|box|cable|satellite|sky|iptv|dvr|blu-?ray|dvd/i.test(name)) return "box";
    return "tv";
  }
  function inputTiles(slot) {
    var names = (slot && slot.names) || {};
    return knownSources.map(function (s) {
      var label = names[s.number] || s.name || ("HDMI " + s.number);
      var icon = inputIcon(label);
      return { id: "hdmi" + s.number, type: "hdmi", label: label, icon: icon, port: s.number,
        color: icon === "gamepad" ? "#14213d" : "#1d2a24" };
    });
  }
  function refreshSources() {
    readSources(function (list) {
      if (!list.length) return;   // the TV did not answer: keep what we know
      var next = list.filter(function (s) { return s.fhConnected; }).map(function (s) {
        var name = String(s.editName || s.name || "");
        return { number: Number(s.number), name: /^hdmi\s*\d*$/i.test(name) ? "" : name };
      }).sort(function (a, b) { return a.number - b.number; });
      var text = JSON.stringify(next);
      if (text === JSON.stringify(knownSources)) return;
      knownSources = next;
      try { localStorage.setItem(SRC_KEY, text); } catch (e) { /* ignore */ }
      var it = current();
      render(it && it.tile.id);
    });
  }

  // ---------- Continue watching ----------
  // Apps that support it publish what you were watching to a small service on the TV itself
  // (the same feed Samsung's home screen reads). Nothing leaves the TV. Approach and endpoint
  // follow AeroTizen (MIT). Records are kept in memory only.
  var CW_ENDPOINT = "http://localhost:9013/?module=EBHelper&func=GetItems";
  var CW_META = "http://samsung.com/tv/metadata/";
  var continueItems = [], cwSeq = 0, cwRun = 0;
  function cwSources() {
    if (config.continueWatching === false || !tizen || !tizen.application) return [];
    var out = [];
    config.rows.forEach(function (row) { row.tiles.forEach(function (t) {
      if (t.type !== "app" || !t.storeId) return;
      var appId = resolvedId[t.id] || t.appId, ok = false;
      try {
        (tizen.application.getAppMetaData(appId) || []).forEach(function (m) {
          if ((m.key === CW_META + "app_support_continue_watching" && m.value === "true") ||
              (m.key === CW_META + "use.continue_watching" && m.value === "bg_service")) ok = true;
        });
      } catch (e) { ok = false; }
      if (ok) out.push({ appId: appId, storeId: String(t.storeId), name: t.label || "" });
    }); });
    return out;
  }
  function cwRead(source, done) {
    var x = new XMLHttpRequest(), settled = false;
    var finish = function (records) { if (!settled) { settled = true; done(records || []); } };
    x.onload = function () {
      try {
        if (x.status !== 200 || x.responseText.length > 2000000) return finish();
        var records = JSON.parse(x.responseText);
        finish(Array.isArray(records) ? records : []);
      } catch (e) { finish(); }
    };
    x.onerror = x.ontimeout = x.onabort = function () { finish(); };
    try {
      x.open("GET", CW_ENDPOINT + "&_fh=" + encodeURIComponent(source.storeId + "-" + Date.now() + "-" + (++cwSeq)), true);
      x.timeout = 5000;
      x.setRequestHeader("app_id", source.storeId);
      x.send();
    } catch (e) { finish(); }
  }
  function cwNormalize(source, records) {
    var seen = {}, out = [], now = Date.now() / 1000;
    var str = function (v, n) { return typeof v === "string" ? v.slice(0, n) : ""; };
    var num = function (v) { return typeof v === "number" && isFinite(v) && v >= 0 ? v : 0; };
    var img = function (v) { return typeof v === "string" && /^https?:\/\//i.test(v) ? v.slice(0, 4000) : ""; };
    records.slice(0, 200).forEach(function (r) {
      if (!r || typeof r !== "object") return;
      var store = typeof r.app_id === "number" ? String(r.app_id) : r.app_id;
      var title = str(r.content_title, 300), id = str(r.content_id, 500), payload = str(r.payload, 16000);
      if (store !== source.storeId || !title || !id || !payload) return;
      var t = num(r.timestamp); if (t > 100000000000) t = t / 1000;
      if (!(t > 0 && t <= now + 86400)) t = 0;
      var item = { id: "cw-" + source.storeId + "-" + id, type: "continue", label: title, appId: source.appId, source: source.name,
        payload: payload, image: img(r.image_url) || img(r.thumbnail_url) || img(r.background_url),
        duration: num(r.duration), playback: num(r.playback), season: num(r.season), episode: num(r.episode), at: t };
      if (!seen[id] || item.at > seen[id].at) seen[id] = item;
    });
    Object.keys(seen).forEach(function (k) { out.push(seen[k]); });
    return out;
  }
  function refreshContinue() {
    var sources = cwSources(), run = ++cwRun, pending = sources.length, all = [];
    if (!pending) { if (continueItems.length) { continueItems = []; var it0 = current(); render(it0 && it0.tile.id); } return; }
    sources.forEach(function (source) {
      cwRead(source, function (records) {
        if (run !== cwRun) return;
        all = all.concat(cwNormalize(source, records));
        if (--pending) return;
        all.sort(function (a, b) { return b.at - a.at; });
        var next = all.slice(0, PER_ROW);
        var sig = function (list) { return list.map(function (i) { return i.id + ":" + i.playback; }).join("|"); };
        if (sig(next) === sig(continueItems)) return;
        continueItems = next;
        var it = current();
        render(it && it.tile.id);
      });
    });
  }
  function continueEl(el, t) {
    el.className = "tile cw";
    var pct = t.duration > 0 ? Math.max(2, Math.min(100, Math.round(100 * t.playback / t.duration))) : 0;
    var ep = t.season && t.episode ? "S" + t.season + " E" + t.episode + "  ·  " : "";
    el.innerHTML = (t.image ? '<img class="cwart" src="' + esc(t.image) + '" alt="">' : "") +
      '<div class="cwshade"></div><div class="cwtext"><div class="cwtitle fh-label">' + esc(t.label) + '</div>' +
      '<div class="cwsrc fh-label">' + esc(ep + (t.source || "")) + "</div></div>" +
      (pct ? '<div class="cwbar"><i style="width:' + pct + '%"></i></div>' : "");
    var art = el.querySelector(".cwart");
    if (art) art.onerror = function () { art.style.display = "none"; };
    return el;
  }
  function openContinue(t, ok, fail) {
    try {
      var data = [new tizen.ApplicationControlData("PAYLOAD", [JSON.stringify({ values: t.payload })])];
      var control = new tizen.ApplicationControl("http://tizen.org/appcontrol/operation/view", null, null, null, data);
      tizen.application.launchAppControl(control, t.appId, ok, function () { launchApp(t.appId, ok, fail); });
    } catch (e) { launchApp(t.appId, ok, fail); }   // at worst, open the app itself
  }

  // ---------- scenes: fireplace, rainy window, snowy window ----------
  // Drawn in code on a small canvas that the TV scales up, so they cost no download and
  // very little processor. Any key closes one.
  var sceneOn = null, sceneRaf = 0;
  var SCENE_ICONS = {
    fireplace: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3c.5 3-2.5 4.5-2.5 7.5 0 1 .5 2 1.5 2.5-.2-1.5.6-2.6 1.5-3.2.2 1.7 2 2.4 2 4.700a3.5 3.5 0 0 1-7 0"/><path d="M12 3c3.5 2.5 5.5 5.5 5.5 9a5.5 5.5 0 0 1-11 0c0-1.5.5-2.8 1.2-3.8"/><path d="M4 21h16"/></svg>',
    rain: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><rect x="3.5" y="3" width="17" height="18" rx="1.5"/><path d="M12 3v18M3.5 12h17M7 6.500l-.8 2M16.5 6.500l-.8 2M8 15l-.8 2M17 15.500l-.8 2"/></svg>',
    snow: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><rect x="3.5" y="3" width="17" height="18" rx="1.5"/><path d="M12 3v18M3.5 12h17"/><path d="M7.5 7h.01M16 6.500h.01M8 16h.01M16.5 16.500h.01M6.5 9.500h.01M17.5 9h.01" stroke-width="2.4"/></svg>'
  };
  ICONS.fireplace = SCENE_ICONS.fireplace; ICONS.rain = SCENE_ICONS.rain; ICONS.snow = SCENE_ICONS.snow;
  function openScene(kind) {
    var host = $("scene"), cv = $("scenecanvas");
    if (!host || !cv || !cv.getContext) return toast("This TV cannot show scenes");
    closeScene();
    sceneOn = kind;
    host.className = "on " + kind;
    clearTimeout(idleTimer);
    var draw = kind === "fireplace" ? fireScene(cv) : fallScene(cv, kind === "snow");
    var last = 0;
    var loop = function (now) {
      if (!sceneOn) return;
      sceneRaf = requestAnimationFrame(loop);
      if (now - last < 40) return;   // about 24 frames a second is plenty
      last = now;
      draw(now);
    };
    sceneRaf = requestAnimationFrame(loop);
  }
  function closeScene() {
    if (!sceneOn) return false;
    sceneOn = null;
    cancelAnimationFrame(sceneRaf);
    $("scene").className = "";
    armIdle();
    return true;
  }
  // Fire: the classic "heat rises and cools" grid, coloured through a flame palette.
  function fireScene(cv) {
    var W = 96, H = 54;
    cv.width = W; cv.height = H;
    var ctx = cv.getContext("2d"), image = ctx.createImageData(W, H), heat = new Uint8Array(W * (H + 2)), pal = [];
    for (var i = 0; i < 256; i++) {
      var r = Math.min(255, i * 3), g = i < 85 ? 0 : Math.min(255, (i - 85) * 2.2), b = i < 190 ? 0 : (i - 190) * 3.4;
      pal.push([r, g | 0, b | 0]);
    }
    return function () {
      var x, y, base = W * (H + 1);
      for (x = 0; x < W; x++) {
        var edge = Math.min(x, W - 1 - x) / (W * 0.22);   // cooler toward the sides: a hearth, not a wall of fire
        heat[base + x] = Math.random() < 0.62 ? Math.min(255, 150 + Math.random() * 105) * Math.min(1, edge) : 0;
      }
      for (y = 0; y <= H; y++) {
        for (x = 0; x < W; x++) {
          var below = (y + 1) * W + x;
          var v = (heat[below] + heat[below - (x ? 1 : 0)] + heat[below + (x < W - 1 ? 1 : 0)] + heat[Math.min(base + x, below + W)]) / 4.09;
          heat[y * W + x] = v > 1.4 ? v - 1.4 * Math.random() : 0;
        }
      }
      var d = image.data;
      for (i = 0; i < W * H; i++) { var c = pal[heat[i]]; d[i * 4] = c[0]; d[i * 4 + 1] = c[1]; d[i * 4 + 2] = c[2]; d[i * 4 + 3] = 255; }
      ctx.putImageData(image, 0, 0);
    };
  }
  // Rain and snow: things falling past a window at night.
  function fallScene(cv, snow) {
    var W = 640, H = 360;
    cv.width = W; cv.height = H;
    var ctx = cv.getContext("2d"), bits = [], n = snow ? 150 : 110;
    var fresh = function (top) {
      var depth = 0.35 + Math.random() * 0.65;
      return { x: Math.random() * W, y: top ? -10 : Math.random() * H, z: depth,
        v: snow ? 0.5 + depth * 1.3 : 7 + depth * 9, sway: Math.random() * 6.3, len: 6 + depth * 14 };
    };
    for (var i = 0; i < n; i++) bits.push(fresh(false));
    return function (now) {
      ctx.clearRect(0, 0, W, H);
      for (var j = 0; j < bits.length; j++) {
        var b = bits[j];
        b.y += b.v;
        if (snow) {
          b.x += Math.sin(now / 1400 + b.sway) * 0.35;
          ctx.fillStyle = "rgba(255,255,255," + (0.35 + b.z * 0.6) + ")";
          ctx.beginPath(); ctx.arc(b.x, b.y, 0.8 + b.z * 1.9, 0, 6.3); ctx.fill();
        } else {
          b.x -= 1.2;
          ctx.strokeStyle = "rgba(200,220,255," + (0.12 + b.z * 0.3) + ")";
          ctx.lineWidth = 0.6 + b.z * 0.8;
          ctx.beginPath(); ctx.moveTo(b.x, b.y); ctx.lineTo(b.x + 2, b.y - b.len); ctx.stroke();
        }
        if (b.y > H + 20 || b.x < -10) bits[j] = fresh(true);
      }
    };
  }

  // ---------- toast ----------
  var toastTimer;
  function toast(msg) {
    var t = $("toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove("show"); }, 3200);
  }

  // ---------- actions ----------
  var busyEl = null, busyTimer;
  function busy(el) {
    clearBusy();
    busyEl = el; el.classList.add("busy");
    busyTimer = setTimeout(clearBusy, 4000);
  }
  function clearBusy() { clearTimeout(busyTimer); if (busyEl) busyEl.classList.remove("busy"); busyEl = null; }

  function launchApp(appId, ok, fail) {
    if (!tizen || !tizen.application) return fail("No Tizen runtime");
    var fallback = function (err) {
      try {
        tizen.application.launchAppControl(new tizen.ApplicationControl(MAIN_OP), appId, ok,
          function (e) { fail((e && (e.name || e.message)) || (err && err.name) || "launch failed"); });
      } catch (e) { fail(e.name || e.message || "launch failed"); }
    };
    try { tizen.application.launch(appId, ok, fallback); } catch (e) { fallback(e); }
  }

  // ---------- watcher (TVs whose Home button cannot be changed) ----------
  // config.watcher = true: tell the background service which app was opened, so it can bring
  // this screen back when that app closes. See service/index.js.
  var WATCHER = "http://127.0.0.1:47811";
  function watcherId() {
    try { return tizen.application.getCurrentApplication().appInfo.packageId + ".Watcher"; } catch (e) { return null; }
  }
  function startWatcher() {
    if (!tizen || !tizen.application || window.FRAME_HOME_PREVIEW) return;
    if (!config.watcher) { xhr("GET", WATCHER + "/off", null, function () {}); return; }
    xhr("GET", WATCHER + "/ping", null, function (res) {
      if (res) return;
      var id = watcherId();
      try { if (id) tizen.application.launch(id, function () {}, function () {}); } catch (e) { /* no service on this TV */ }
    });
  }
  function watch(appId) {
    if (config.watcher && appId && !window.FRAME_HOME_PREVIEW) xhr("GET", WATCHER + "/watch?app=" + encodeURIComponent(appId), null, function () {});
  }

  function activate(it) {
    if (!it) return;
    var t = it.tile;
    busy(it.el);
    var fail = function (why) { clearBusy(); toast("Couldn't open " + (t.label || t.id) + (why ? " (" + why + ")" : "")); log("fail", t.id, why); };
    var ok = function () { log("ok", t.id); };
    switch (t.type) {
      case "app": watch(resolvedId[t.id] || t.appId); return launchApp(resolvedId[t.id] || t.appId, ok, fail);
      case "samsung": return launchApp(t.appId || "com.samsung.tv.csfs", ok, fail);
      case "hdmi": return openHdmi(t, ok, fail);
      case "art": return artMode(ok, fail);
      case "scene": clearBusy(); return openScene(t.scene);
      case "continue": watch(t.appId); return openContinue(t, ok, fail);
      default: fail("unknown tile type");
    }
  }

  // HDMI: pick the source, then hand off to Samsung's own TV viewer so the TV
  // handles Game Mode, HDR and CEC exactly as if you'd used its Sources menu.
  function readSources(done) {
    var si = tizen && tizen.systeminfo;
    if (!si || !si.getPropertyValue) return done([]);
    try {
      si.getPropertyValue("VIDEOSOURCE", function (info) {
        var mark = function (list, on) { return (list || []).filter(function (s) { return s && s.type === "HDMI"; }).map(function (s) { s.fhConnected = on; return s; }); };
        done(mark(info.connected, true).concat(mark(info.disconnected, false)));
      }, function () { done([]); });
    } catch (e) { done([]); }
  }
  function pickSource(list, t) {
    var m = (t.match || "").toLowerCase();
    var byName = m && list.filter(function (s) { return String(s.editName || s.name || "").toLowerCase().indexOf(m) >= 0; })[0];
    return byName || list.filter(function (s) { return Number(s.number) === Number(t.port); })[0] || null;
  }
  function openHdmi(t, ok, fail) {
    var win = tizen && tizen.tvwindow;
    if (!win) return fail("no tvwindow");
    readSources(function (list) {
      var src = pickSource(list, t);
      if (!src) return fail("HDMI " + t.port + " not found");
      try {
        win.setSource(src, function () { launchApp(TV_VIEWER, ok, function () { embedSource(ok, fail); }); },
          function (e) { fail((e && e.name) || "setSource failed"); }, "MAIN");
      } catch (e) { fail(e.name || "setSource failed"); }
    });
  }
  // Fallback if the native viewer refuses to open: show the input full screen inside us.
  var embedded = false;
  function embedSource(ok, fail) {
    try {
      tizen.tvwindow.show(function () { embedded = true; document.documentElement.classList.add("embed"); ok(); },
        function (e) { fail((e && e.name) || "tvwindow.show failed"); }, ["0px", "0px", "1920px", "1080px"], "MAIN");
    } catch (e) { fail(e.name || "tvwindow.show failed"); }
  }
  function closeEmbed() {
    if (!embedded) return false;
    embedded = false;
    document.documentElement.classList.remove("embed");
    try { tizen.tvwindow.hide(function () {}, function () {}, "MAIN"); } catch (e) { /* already hidden */ }
    clearBusy();
    return true;
  }

  // Art Mode: launch the TV's own Art app (no Mac needed). Talking to the art service's
  // websocket from inside the TV hung that service until a restart, so we don't.
  // If the launch is refused, fall back to the Mac pressing power for us.
  var ART_APP = "org.tizen.art-app";
  function artMode(ok, fail) {
    launchApp(ART_APP, function () { perf("art via launch ok", 0); ok(); }, function (why) {
      perf("art via launch failed: " + why, 0);
      var base = (config.configUrl || "").replace(/\/$/, "");
      if (!base) return fail(why);
      xhr("POST", base + "/art", "{}", function (res) { if (res) ok(); else fail(why + "; Mac didn't answer"); });
    });
  }

  // ---------- installed apps (after paint) ----------
  function scanApps(done) {
    if (!tizen || !tizen.application || !tizen.application.getAppsInfo) return done && done();
    try {
      tizen.application.getAppsInfo(function (list) {
        installed = {};
        list.forEach(function (a) { installed[a.id] = a.name; });
        markMissing();
        refreshContinue();
        if (done) done(list);
      }, function () { if (done) done(); });
    } catch (e) { if (done) done(); }
  }
  function markMissing() {
    if (!installed) return;
    var byName = {};
    Object.keys(installed).forEach(function (id) { byName[String(installed[id]).toLowerCase()] = id; });
    rows.forEach(function (r) { r.forEach(function (it) {
      var t = it.tile;
      if (t.type !== "app") return;
      var id = installed[t.appId] ? t.appId : null;
      if (!id) (t.names || [t.label]).some(function (n) { id = byName[String(n).toLowerCase()]; return !!id; });
      if (id) resolvedId[t.id] = id;
      it.el.classList.toggle("missing", !id);
    }); });
  }

  // ---------- remote config + report to the Mac ----------
  function modelKey() {
    try { return tizen.systeminfo.getCapability("http://tizen.org/system/model_name") || "default"; } catch (e) { return "default"; }
  }
  function xhr(method, url, body, done) {
    var x = new XMLHttpRequest();
    x.open(method, url, true);
    x.timeout = 2500;
    x.onload = function () { done(x.status >= 200 && x.status < 300 ? x.responseText : null); };
    x.onerror = x.ontimeout = function () { done(null); };
    if (body) x.setRequestHeader("Content-Type", "text/plain");  // simple request, no CORS preflight
    x.send(body || null);
  }
  function refreshConfig() {
    var base = window.FRAME_HOME_CONFIG_URL !== undefined ? window.FRAME_HOME_CONFIG_URL
      : ("configUrl" in config ? config.configUrl : window.FRAME_HOME_DEFAULTS.configUrl) || "";
    base = base.replace(/\/$/, "");
    if (!base) return;
    xhr("GET", base + "/config/" + encodeURIComponent(modelKey()) + ".json", null, function (text) {
      if (!text) return;
      try {
        var next = JSON.parse(text);
        if (!valid(next) || text === localStorage.getItem(STORE_KEY)) return;
        localStorage.setItem(STORE_KEY, text);
        var it = current();
        config = next;
        render(it && it.tile.id); tick();
        log("config updated");
      } catch (e) { log("bad remote config"); }
    });
  }
  // Timing beacon to the Mac (data/perf.log) so slow starts/returns can be measured without a person.
  function perf(event, ms) {
    var base = (config.configUrl || "").replace(/\/$/, "");
    if (!base || window.FRAME_HOME_PREVIEW) return;
    xhr("POST", base + "/perf", JSON.stringify({ model: modelKey(), version: VERSION, event: event, ms: Math.round(ms), at: new Date().toISOString() }), function () {});
  }
  function report(apps) {
    var base = (config.configUrl || "").replace(/\/$/, "");
    if (!base || window.FRAME_HOME_PREVIEW) return;   // previews must not pose as a real TV
    readSources(function (sources) {
      xhr("POST", base + "/report", JSON.stringify({
        model: modelKey(), version: VERSION, at: new Date().toISOString(),
        apps: (apps || []).map(function (a) { return { id: a.id, name: a.name, iconPath: a.iconPath || "" }; }),
        sources: sources.map(function (s) { return { type: s.type, number: s.number, name: s.editName || s.name || "", signal: !!s.signal }; })
      }), function () {});
    });
  }

  // ---------- weather (Open-Meteo, no key) ----------
  // config.weather = { lat, lon, unit: "celsius"|"fahrenheit" }; omit or set false to hide.
  var WX_KEY = "fh.wx.v1", WX_EVERY = 15 * 60000, wxTimer;
  var WX = {
    sun: '<circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.5 1.5M17.2 17.2l1.5 1.5M5.3 18.7l1.5-1.5M17.2 6.8l1.5-1.5"/>',
    moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    cloud: '<path d="M7 18.5h10a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.2A3.4 3.4 0 0 0 7 18.5z"/>',
    partly: '<path d="M8.5 3.5v1.5M3.5 8.5H5M5 5l1 1M12 5l-1 1"/><path d="M5.6 11a3.2 3.2 0 1 1 6-2.3"/><path d="M9 20h9a3.5 3.5 0 0 0 .3-7 4.8 4.8 0 0 0-9.2 1A3 3 0 0 0 9 20z"/>',
    rain: '<path d="M7 15h10a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.2A3.4 3.4 0 0 0 7 15z"/><path d="M8 18l-1 2.5M12 18l-1 2.5M16 18l-1 2.5"/>',
    snow: '<path d="M7 14.5h10a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.2A3.4 3.4 0 0 0 7 14.5z"/><path d="M8 18.5h.01M12 18.5h.01M16 18.5h.01M10 21h.01M14 21h.01" stroke-width="2.6"/>',
    fog: '<path d="M4 9h16M6 13h12M4 17h16"/>',
    storm: '<path d="M7 14.5h10a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.2A3.4 3.4 0 0 0 7 14.5z"/><path d="M12.5 15.5l-2 3.5h3l-2 3.5"/>'
  };
  function wxIcon(code, day) {   // WMO weather codes
    if (code === 0 || code === 1) return day ? "sun" : "moon";
    if (code === 2) return "partly";
    if (code === 3) return "cloud";
    if (code === 45 || code === 48) return "fog";
    if ((code >= 71 && code <= 77) || code === 85 || code === 86) return "snow";
    if (code >= 95) return "storm";
    return "rain";   // 51-67 drizzle/rain, 80-82 showers
  }
  function showWeather(w) {
    var el = $("weather");
    if (!w) { el.innerHTML = ""; return; }
    el.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' +
      WX[wxIcon(w.code, w.day)] + '</svg><span>' + Math.round(w.temp).toString().replace("-", "\u2212") + "\u00b0</span>";
  }
  function weather() {
    clearTimeout(wxTimer);
    var c = config.weather;
    if (!c || c.lat == null || c.lon == null) return showWeather(null);
    var cached = null;
    try { cached = JSON.parse(localStorage.getItem(WX_KEY) || "null"); } catch (e) { cached = null; }
    var fresh = cached && cached.at > Date.now() - WX_EVERY && cached.lat === c.lat && cached.lon === c.lon && cached.unit === (c.unit || "celsius");
    if (cached && cached.at > Date.now() - 6 * 3600000) showWeather(cached);   // show stale-but-recent while refreshing
    if (fresh) { wxTimer = setTimeout(weather, cached.at + WX_EVERY - Date.now()); return; }
    xhr("GET", "https://api.open-meteo.com/v1/forecast?latitude=" + c.lat + "&longitude=" + c.lon +
      "&current=temperature_2m,weather_code,is_day&temperature_unit=" + (c.unit || "celsius"), null, function (text) {
      try {
        var cur = JSON.parse(text).current;
        var w = { at: Date.now(), lat: c.lat, lon: c.lon, unit: c.unit || "celsius", temp: cur.temperature_2m, code: cur.weather_code, day: !!cur.is_day };
        localStorage.setItem(WX_KEY, JSON.stringify(w));
        showWeather(w);
      } catch (e) { /* offline: keep whatever is shown */ }
      wxTimer = setTimeout(weather, WX_EVERY);
    });
  }

  // ---------- clock ----------
  var clockTimer;
  function tick() {
    // Use the Mac's UTC offset (config.utcOffsetMin) when known: the TV's own time zone may be wrong.
    var off = typeof config.utcOffsetMin === "number" ? config.utcOffsetMin : null;
    var d = off === null ? new Date() : new Date(Date.now() + off * 60000);
    var get = function (n) { return off === null ? d["get" + n]() : d["getUTC" + n](); };
    var h = get("Hours"), m = get("Minutes");
    var DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
    var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
    $("clock").textContent = ((h % 12) || 12) + ":" + (m < 10 ? "0" : "") + m;
    $("date").textContent = DAYS[get("Day")] + ", " + MONTHS[get("Month")] + " " + get("Date");
    clearTimeout(clockTimer);
    clockTimer = setTimeout(tick, (60 - d.getSeconds()) * 1000 + 50);
  }

  // ---------- keys ----------
  function registerKeys() {
    try {
      var keys = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"];
      var supported = tizen.tvinputdevice.getSupportedKeys().map(function (k) { return k.name; });
      tizen.tvinputdevice.registerKeyBatch(keys.filter(function (k) { return supported.indexOf(k) >= 0; }));
    } catch (e) { /* browser preview */ }
  }
  function flatTile(n) {
    var all = [].concat.apply([], rows);
    return all[n - 1];
  }
  // Idle → Art Mode: after config.artAfterMin minutes (default 5; 0 = off) with Frame Home in front and no keys.
  var idleTimer = null;
  function armIdle() {
    clearTimeout(idleTimer);
    var min = typeof config.artAfterMin === "number" ? config.artAfterMin : 5;
    if (min > 0 && !document.hidden && !window.FRAME_HOME_PREVIEW) idleTimer = setTimeout(function () {
      if (!document.hidden && !embedded && !sceneOn) { perf("idle-art", 0); artMode(function () {}, function () {}); }
    }, min * 60000);
  }
  document.addEventListener("keydown", function (e) {
    armIdle();
    if (trace && trace.events.length < 40) trace.events.push(["key" + e.keyCode, Date.now() - trace.t0]);
    if (returnAt) { perf("first-key-after-return", Date.now() - returnAt); returnAt = 0; }
    if (bootAt) { perf("first-key-after-boot", Date.now() - bootAt); bootAt = 0; }
    if (sceneOn) { closeScene(); e.preventDefault(); return; }
    if (embedded) {
      if (e.keyCode === KEY.BACK || e.keyCode === KEY.ESC || e.keyCode === KEY.ENTER) { closeEmbed(); e.preventDefault(); }
      return;
    }
    switch (e.keyCode) {
      case KEY.LEFT: move(0, -1); break;
      case KEY.RIGHT: move(0, 1); break;
      case KEY.UP: move(-1, 0); break;
      case KEY.DOWN: move(1, 0); break;
      case KEY.ENTER: activate(current()); break;
      case KEY.BACK: case KEY.ESC:
        if (pos.r !== 0 || pos.c !== 0) { pos = { r: 0, c: 0 }; paintFocus(); }
        break;   // Home screen: Back never exits; it returns to the first tile.
      default:
        if (e.keyCode >= 49 && e.keyCode <= 57) {   // 1-9 jumps straight to that tile
          var it = flatTile(e.keyCode - 48);
          if (it) { rows.forEach(function (r, ri) { var ci = r.indexOf(it); if (ci >= 0) pos = { r: ri, c: ci }; }); paintFocus(); activate(it); }
        } else return;
    }
    e.preventDefault();
  });

  // Pointer/touch (phone preview, or a remote with a pointer): tap = focus + open.
  document.addEventListener("click", function (e) {
    var el = e.target.closest && e.target.closest(".tile");
    if (sceneOn) { closeScene(); return; }
    if (!el || embedded) return;
    [-1].concat(rows.map(function (_, i) { return i; })).forEach(function (ri) {
      rowAt(ri).forEach(function (it, ci) { if (it.el === el) pos = { r: ri, c: ci }; });
    });
    paintFocus();
    activate(current());
  });

  // Coming back (Home pressed, or the launched app closed).
  var lastAdvance = 0;
  var returnAt = 0;
  // Diagnostics: for 15 s after a return, record when events and keys arrive and how late timers fire
  // (main-thread stalls), then send one summary to the Mac.
  var trace = null;
  function traceStart(kind) {
    if (trace) { trace.events.push([kind, Date.now() - trace.t0]); return; }
    trace = { t0: Date.now(), events: [[kind, 0]], maxLag: 0, lagAt: 0 };
    var last = Date.now();
    var iv = setInterval(function () {
      var now = Date.now(), lag = now - last - 100;
      if (lag > trace.maxLag) { trace.maxLag = lag; trace.lagAt = now - trace.t0; }
      last = now;
    }, 100);
    setTimeout(function () {
      clearInterval(iv);
      var t = trace; trace = null;
      perf("return-trace " + JSON.stringify({ events: t.events, maxTimerLagMs: t.maxLag, lagAtMs: t.lagAt }), 0);
    }, 15000);
  }
  function onReturn(ev) {
    returnAt = Date.now();
    traceStart(ev && ev.type || "return");
    if (config.backgroundRotate === "daily") setTimeout(applyBackground, 1500);   // no-op unless the day changed
    clearBusy();
    closeEmbed();
    closeScene();
    if (pos.r === -1) { pos = { r: 0, c: 0 }; paintFocus(); }
    tick();
    armIdle();
    setTimeout(refreshSources, 600);
    setTimeout(refreshContinue, 900);
  }
  document.addEventListener("visibilitychange", function (ev) {
    if (!document.hidden) { onReturn(ev); setTimeout(refreshConfig, 3000); return; }
    clearTimeout(idleTimer);
    // Leaving: switch the background now, so coming back does no image work at all.
    if (config.backgroundRotate === "home" && Date.now() - lastAdvance > 2000) { lastAdvance = Date.now(); applyBackground(true); }
  });
  window.addEventListener("appcontrol", onReturn);

  // ---------- boot ----------
  var bootAt = Date.now();
  render();
  tick();
  registerKeys();
  armIdle();
  var navStart = (window.performance && performance.timing && performance.timing.navigationStart) || bootAt;
  requestAnimationFrame(function () { requestAnimationFrame(function () { perf("boot-painted", Date.now() - navStart); }); });
  // Everything else waits until the screen is up and the remote works.
  setTimeout(refreshConfig, 1500);
  setTimeout(refreshSources, 1200);
  setTimeout(startWatcher, 3500);
  setTimeout(refreshContinue, 2500);
  // Listing all ~470 installed apps is slow on the TV: do it at most once a day.
  var SCAN_KEY = "fh.scan.v1", lastScan = Number(localStorage.getItem(SCAN_KEY) || 0);
  if (Date.now() - lastScan > 86400000) setTimeout(function () {
    scanApps(function (apps) { try { localStorage.setItem(SCAN_KEY, String(Date.now())); } catch (e) { /* ignore */ } report(apps); });
  }, 6000);

  window.FrameHome = { version: VERSION, get config() { return config; }, render: render, pos: function () { return pos; } };
})();

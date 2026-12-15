/* The setup screens. One page, one step at a time, no framework.
 *
 * Every step follows the same shape: say what is about to happen, do it, check it worked,
 * and if it did not, show a Problem (title, what happened, numbered things to do) that
 * comes from tvkit/problems.py. Nothing here invents its own error wording.
 */
(function () {
  "use strict";
  var BOOT = window.BOOT, B = BOOT.brand, NAME = B.name;
  var view = document.getElementById("view");
  var S = { tvs: [], myIp: null, art: null, tv: null, found: null, wizard: false };
  var timers = [], generation = 0;

  // ---------- small helpers ----------
  function h(tag, attrs) {
    var el = document.createElement(tag), kids = Array.prototype.slice.call(arguments, 2);
    for (var k in attrs || {}) {
      if (k === "class") el.className = attrs[k];
      else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] === true) el.setAttribute(k, "");
      else if (attrs[k] !== false && attrs[k] != null) el.setAttribute(k, attrs[k]);
    }
    (function add(list) {
      for (var i = 0; i < list.length; i++) {
        var c = list[i];
        if (c == null || c === false) continue;
        if (Array.isArray(c)) add(c); else el.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
      }
    })(kids);
    return el;
  }
  function btn(label, onclick, kind) { return h("button", { class: "btn " + (kind || ""), onclick: onclick }, label); }
  function link(label, onclick) { return h("button", { class: "link", onclick: onclick }, label); }
  function key(text) { return h("kbd", null, text); }
  function path() { return h("span", { class: "path" }, Array.prototype.join.call(arguments, "  ›  ")); }
  function note(kind) { return h("div", { class: "note " + kind }, Array.prototype.slice.call(arguments, 1)); }
  function busy(text) { return h("div", { class: "status" }, h("div", { class: "spin" }), h("span", null, text)); }
  function later(fn, ms) { var g = generation; timers.push(setTimeout(function () { if (g === generation) fn(); }, ms)); }
  function toast(text) {
    var t = document.getElementById("toast");
    t.textContent = text; t.hidden = false;
    clearTimeout(toast.timer); toast.timer = setTimeout(function () { t.hidden = true; }, 3500);
  }

  function api(pathname, body, method) {
    return fetch("/api/" + pathname, {
      method: method || "POST", headers: { "Content-Type": "application/json", "X-Token": BOOT.token },
      body: method === "GET" ? undefined : JSON.stringify(body || {})
    }).then(function (r) { return r.json(); }, function () {
      throw { problem: { code: "app_stopped", title: NAME + " stopped responding",
        body: "The window lost touch with the rest of the app.", steps: ["Quit " + NAME + " and open it again. Your progress is saved."], details: {} } };
    }).then(function (data) {
      if (!data.ok) throw { problem: data.problem || { title: "Something went wrong", body: "", steps: ["Try again."], details: {} } };
      return data;
    });
  }
  function withTv(extra) { var o = { tv: S.tv && S.tv.id }; for (var k in extra || {}) o[k] = extra[k]; return o; }

  // Run a long step and report each line of progress. Resolves with the result.
  function job(pathname, body, onSteps) {
    var g = generation;
    return api(pathname, body).then(function (d) {
      return new Promise(function (resolve, reject) {
        (function poll(id) {
          api("jobs/" + id, null, "GET").then(function (r) {
            if (onSteps) onSteps(r.job.steps, r.job);
            if (r.job.status === "done") return resolve(r.job.result);
            if (r.job.status === "failed") return reject({ problem: r.job.problem });
            if (g !== generation) return;                       // the person moved on
            setTimeout(function () { poll(id); }, 600);
          }, reject);
        })(d.job.id);
      });
    });
  }
  function progressList(el, steps, running) {
    el.textContent = "";
    steps.forEach(function (s, i) { el.appendChild(h("li", { class: running && i === steps.length - 1 ? "now" : "" }, s)); });
  }

  function refresh() {
    return api("state", null, "GET").then(function (d) {
      S.tvs = d.tvs; S.myIp = d.my_ip; S.art = d.art;
      if (S.tv) S.tv = S.tvs.filter(function (t) { return t.id === S.tv.id; })[0] || S.tv;
    });
  }
  function remember(tv) { if (tv) { S.tv = tv; S.tvs = S.tvs.filter(function (t) { return t.id !== tv.id; }).concat([tv]); } }

  // ---------- the frame every screen sits in ----------
  var STEPS = [["find", "Find your TV"], ["dev", "Developer Mode"], ["signin", "Samsung sign-in"], ["choose", "Choose tiles"],
    ["install", "Install"], ["homebtn", "Home button"], ["settings", "Quiet settings"], ["remove", "Remove apps"]];
  var screens = {};
  function show(name, arg) {
    generation++; timers.forEach(clearTimeout); timers = [];
    view.className = name === "choose" ? "wide" : "";
    view.textContent = "";
    var idx = STEPS.map(function (s) { return s[0]; }).indexOf(name);
    if (S.wizard && idx >= 0) {
      view.appendChild(h("ol", { class: "steps-bar" }, STEPS.map(function (s, i) {
        return h("li", { class: i === idx ? "now" : i < idx ? "done" : "" }, (i + 1) + ". " + s[1]);
      })));
    }
    S.screen = name;
    screens[name](arg);
    window.scrollTo(0, 0); view.focus({ preventScroll: true });
  }
  function add() { for (var i = 0; i < arguments.length; i++) if (arguments[i]) view.appendChild(arguments[i]); }

  // What to show when a step fails. `again` re-runs the step; `extra` adds step-specific buttons.
  function problem(p, again, extra) {
    p = (p && p.problem) || { title: "Something unexpected happened", body: String(p && p.message || p), steps: ["Try again."], details: {} };
    var box = h("div", { class: "problem", role: "alert" },
      h("h2", null, p.title), p.body ? h("p", null, p.body) : null,
      h("p", null, h("b", null, "What to do:")),
      h("ol", { class: "do" }, p.steps.map(function (s) { return h("li", null, s); })),
      p.details && p.details.detail ? h("p", { class: "small muted" }, "Technical detail: " + p.details.detail) : null,
      h("div", { class: "actions" },
        again ? btn("Try again", again) : null, extra || null,
        link("Copy details", copyDetails), link("Save a problem report", saveReport), link("Open the help page", function () { openUrl(B.help + "#" + (p.code || "")); })));
    return box;
  }
  function fail(container, again, extra) {
    return function (e) { container.textContent = ""; container.appendChild(problem(e, again, extra)); container.scrollIntoView({ block: "nearest" }); };
  }
  function copyDetails() {
    api("details", null, "GET").then(function (d) {
      var area = h("textarea"); area.value = d.text; document.body.appendChild(area); area.select();
      try { document.execCommand("copy"); toast("Copied. Paste it into a message to whoever is helping you."); } catch (e) { toast("Could not copy."); }
      area.remove();
    });
  }
  function saveReport() {
    api("report").then(function (d) { toast("Saved “" + d.name + "” in your Downloads folder."); }, function () { toast("Could not save the report."); });
  }
  function openUrl(url) { api("open-url", { url: url }).catch(function () {}); }

  function outlookNote(tv) {
    if (tv.home_outlook === "likely") return null;
    if (tv.home_outlook === "unlikely") return note("warn", h("p", null, h("b", null, "Worth knowing before you spend the time: "),
      "this is a " + tv.year + " model. On TVs from 2021 and earlier, Samsung usually does not let the Home button be changed. " +
      "You would still get the new home screen as an app you open, and " + NAME + " can try an experimental mode that brings it back " +
      "whenever you leave another app. Many people find it less useful without the Home button. It is your call whether to go on."));
    if (tv.home_outlook === "mixed") return note("warn", h("p", null, h("b", null, "Worth knowing: "),
      "this is a " + tv.year + " model. On Samsung's newest software the Home button change works on some TVs and not on others. " +
      NAME + " will try it, check it, and undo it cleanly if the TV refuses."));
    return note("", h("p", null, "The TV did not say which year it is from. The Home button change works on most 2022 to 2024 models. " +
      NAME + " will try it and undo it cleanly if the TV refuses."));
  }

  // ---------- all TVs ----------
  screens.home = function () {
    S.wizard = false; S.tv = null;
    if (!S.tvs.length) return show("welcome");
    add(h("h1", null, "Your TVs"));
    S.tvs.forEach(function (tv) {
      add(h("button", { class: "tv-pick", onclick: function () { S.tv = tv; show("tv"); } },
        h("span", null, h("b", null, tv.name || tv.model), h("span", { class: "muted" }, "  " + tv.model),
          tv.frame ? h("span", { class: "tag" }, "The Frame") : null,
          tv.update ? h("span", { class: "tag warn" }, "Update ready") : null),
        h("span", { class: "muted" }, statusLine(tv))));
    });
    add(h("div", { class: "actions" }, btn("Set up another TV", function () { S.wizard = true; show("find"); }, "second")));
  };
  function statusLine(tv) {
    if (!tv.signed_in) return "Setup not finished";
    if (!tv.installed) return "Home screen not installed yet";
    return tv.home === "ours" ? "Home button opens your home screen" : "Installed as an app";
  }
  function nextUnfinished(tv) {
    if (!tv.signed_in) return "signin";
    if (!tv.installed) return "choose";
    return null;
  }

  screens.welcome = function () {
    add(h("h1", null, "A calm home screen for your Samsung TV"),
      h("p", { class: "lead" }, NAME + " replaces the busy Samsung home screen with one that shows only your apps and inputs. " +
        "No ads, no rows of suggestions. On The Frame it also helps you put your own art on the TV."),
      h("div", { class: "card" }, h("h3", null, "What you need"),
        h("ol", { class: "do" },
          h("li", null, "A Samsung smart TV from 2019 or later, switched on, on the same Wi-Fi as this Mac."),
          h("li", null, "The TV's remote in your hand."),
          h("li", null, "A free Samsung account. You can make one during setup."),
          h("li", null, "About 15 minutes. One step needs you to unplug the TV for a minute."))),
      h("div", { class: "card" }, h("h3", null, "What it changes, and how to undo it"),
        h("p", null, "It installs one app on your TV and, if you choose, points the remote's Home button at it. " +
          "It saves the original setting first. “Put everything back” on this app's TV page undoes all of it."),
        h("p", { class: "muted small" }, "Samsung's own screen stays one press away as a tile called “TV menu”.")),
      h("div", { class: "actions" }, btn("Get started", function () { S.wizard = true; show("find"); })));
  };

  // ---------- 1. find ----------
  screens.find = function () {
    var out = h("div");
    add(h("h1", null, "Find your TV"), h("p", { class: "lead" }, "Turn the TV on so it is showing a picture, then let " + NAME + " look for it."), out);
    function search() {
      out.textContent = ""; out.appendChild(busy("Looking for Samsung TVs on your Wi-Fi. This takes a few seconds."));
      api("discover").then(function (d) {
        out.textContent = "";
        if (!d.tvs.length) { out.appendChild(problem({ problem: NO_TV }, search)); out.appendChild(manual()); return; }
        out.appendChild(h("p", null, d.tvs.length === 1 ? "Found one. Is this it?" : "Found these. Which one?"));
        d.tvs.forEach(function (tv) {
          out.appendChild(h("button", { class: "tv-pick", onclick: function () { picked(tv); } },
            h("span", null, h("b", null, tv.name), h("span", { class: "muted" }, "  " + tv.model + (tv.year ? ", " + tv.year : "")),
              tv.frame ? h("span", { class: "tag" }, "The Frame") : null),
            h("span", { class: "muted" }, tv.host)));
        });
        out.appendChild(h("div", { class: "actions" }, link("Look again", search)));
        out.appendChild(manual());
      }, fail(out, search));
    }
    function manual() {
      var input = h("input", { type: "text", placeholder: "192.168.1.23", "aria-label": "TV IP address", inputmode: "decimal" });
      var slot = h("div");
      function go() {
        slot.textContent = ""; slot.appendChild(busy("Checking that address"));
        api("look", { host: input.value }).then(function (d) { picked(d.tv); }, fail(slot, go));
      }
      input.addEventListener("keydown", function (e) { if (e.key === "Enter") go(); });
      return h("div", { class: "card", style: "margin-top:22px" }, h("h3", null, "Not listed? Type the TV's address"),
        h("p", { class: "small muted" }, "On the TV: ", path("Settings", "All Settings", "Connection", "Network", "Network Status", "IP Settings"),
          ". The IP address is four numbers with dots, like 192.168.1.23."),
        h("div", { class: "row" }, input, btn("Use this address", go, "second")), slot);
    }
    function picked(tv) { S.found = tv; show("found"); }
    search();
  };
  var NO_TV = { code: "no_tv_found", title: "No Samsung TV was found", body: NAME + " looked on your network and did not hear back from a Samsung TV.",
    steps: ["Make sure the TV is switched on and showing a picture, not in Art Mode or standby.",
      "Make sure this Mac and the TV are on the same Wi-Fi network. A guest network will not work.",
      "If macOS asked whether " + NAME + " may find devices on your local network and you chose Don't Allow, open System Settings, Privacy & Security, Local Network, and switch " + NAME + " on.",
      "Press Try again, or type the TV's address below."], details: {} };

  screens.found = function () {
    var tv = S.found, slot = h("div");
    add(h("h1", null, tv.name), h("p", { class: "lead" }, tv.model + (tv.year ? ", a " + tv.year + " model" : "") + (tv.frame ? ". It is a Frame, so you also get the art tools." : ".")),
      outlookNote(tv),
      !tv.frame ? note("", h("p", null, "This is not a Frame, so the art upload part is left out. Everything else works the same.")) : null,
      h("div", { class: "actions" }, btn("Continue with this TV", function () { show("dev"); }), link("Pick a different TV", function () { show("find"); })), slot);
  };

  // ---------- 2. developer mode ----------
  screens.dev = function () {
    var tv = S.found || S.tv, state = h("div"), ip = h("div", { class: "big-ip" }, S.myIp || "…");
    add(h("h1", null, "Turn on Developer Mode"),
      h("p", { class: "lead" }, "This is a switch Samsung builds into every TV. It lets this Mac install an app. You do it once, with the remote."),
      h("div", { class: "card" },
        h("ol", { class: "do" },
          h("li", null, "Press ", key("Home"), " on the remote and open ", h("b", null, "Apps"), "."),
          h("li", null, "With the Apps screen open, press ", key("1"), key("2"), key("3"), key("4"), key("5"),
            " on the remote. No number buttons? Press the ", key("123"), " button (or hold ", key("Volume"), " in) to get an on-screen number pad. A small Developer Mode box appears."),
          h("li", null, "Switch Developer Mode ", h("b", null, "On"), "."),
          h("li", null, "In “Host PC IP”, type this Mac's address exactly:", h("br"), ip),
          h("li", null, "Choose ", h("b", null, "OK"), "."),
          h("li", null, "Unplug the TV (or its One Connect box) from the wall, wait 60 seconds, and plug it back in. " +
            "Turning it off with the remote is not enough, because the TV only sleeps."),
          h("li", null, "Turn the TV on again and wait for a picture."))),
      h("div", { class: "card", "aria-live": "polite" }, h("h3", null, "What " + NAME + " sees right now"), state));
    var failures = 0;
    function check() {
      api("dev-status", { host: tv.host }).then(function (d) {
        failures = 0; ip.textContent = d.my_ip || S.myIp || "…";
        state.textContent = "";
        if (d.state === "off") state.appendChild(busy("Developer Mode is off. Follow steps 1 to 5 above. This updates by itself."));
        else if (d.state === "wrong_ip") state.appendChild(h("div", null, note("warn", h("p", null, "Developer Mode is on, but the TV has the address ",
          h("b", null, d.tv_has || "(blank)"), " and this Mac is ", h("b", null, d.my_ip), ". Open the Developer Mode box again (Apps, then 12345) and change Host PC IP to match, then do the unplug step.")), busy("Waiting for the address to match")));
        else if (d.state === "needs_restart") state.appendChild(h("div", null, note("", h("p", null, "The settings are right. The TV only needs its full restart now: unplug it from the wall for 60 seconds (step 6).")), busy("Waiting for the TV to come back after the restart")));
        else if (d.state === "ready") { state.appendChild(note("good", h("p", null, "Developer Mode is on and the TV is listening. Connecting…"))); return connect(); }
        later(check, 3000);
      }, function (e) {
        // The TV vanishing for a while is expected here: it is being unplugged.
        if (++failures < 40 && e.problem && /tv_unreachable|connection_lost|ip_changed/.test(e.problem.code || "")) {
          state.textContent = ""; state.appendChild(busy("The TV is not answering, which is normal while it restarts. Still watching for it."));
          return later(check, 3000);
        }
        fail(state, check)(e);
      });
    }
    function connect() {
      api("connect", { host: tv.host }).then(function (d) {
        remember(d.tv);
        show(d.tv.signed_in ? "choose" : "signin");
      }, fail(state, check));
    }
    check();
  };

  // ---------- 3. samsung sign-in ----------
  screens.signin = function () {
    var slot = h("div");
    add(h("h1", null, "Sign in to Samsung"),
      h("p", { class: "lead" }, "Samsung only lets a TV run apps that are signed for it. Signing in lets Samsung issue a free certificate for your TV."),
      h("div", { class: "card" },
        h("ol", { class: "do" },
          h("li", null, "Press the button below. Your web browser opens Samsung's own sign-in page."),
          h("li", null, "Sign in, or choose “Create account” if you do not have one."),
          h("li", null, "When the browser says you can close the page, come back here.")),
        h("p", { class: "small muted" }, "Your password goes to Samsung only. " + NAME + " never sees it. The certificate is saved on this Mac.")),
      slot);
    function start() {
      var list = h("ul", { class: "progress" }), cancelId = null;
      slot.textContent = "";
      slot.appendChild(h("div", null, busy("Waiting for you to finish signing in in your browser"), list,
        h("div", { class: "actions" }, link("Cancel", function () { if (cancelId) api("jobs/" + cancelId + "/cancel"); }))));
      job("sign-in", withTv(), function (steps, j) { cancelId = j.id; progressList(list, steps, true); }).then(function () {
        return refresh();
      }).then(function () { show("choose"); }, fail(slot, start));
    }
    slot.appendChild(h("div", { class: "actions" }, btn("Open Samsung sign-in", start)));
  };

  // ---------- 4. choose tiles ----------
  screens.choose = function () {
    var tv = S.tv, slot = h("div");
    add(h("h1", null, "Choose what goes on your home screen"), slot);
    slot.appendChild(busy("Asking the TV which apps it has"));
    function load() {
      api("apps", withTv()).then(function (d) { slot.textContent = ""; editor(slot, d.apps, d.layout, d.max_apps, d.max_sites); }, fail(slot, load));
    }
    load();

    function editor(root, apps, layout, max, maxSites) {
      var chosen = h("ul", { class: "tiles" }), others = h("div", { class: "chips" }), frame = h("iframe", { title: "Preview of your home screen", tabindex: "-1" });
      var count = h("span", { class: "muted small" });
      var webList = h("ul", { class: "tiles" }), webNote = h("p", { class: "small", role: "status" });
      var places = h("ul", { class: "places" }), placeNow = h("p", { class: "small" });
      function draw() {
        chosen.textContent = ""; others.textContent = "";
        layout.apps.forEach(function (a, i) {
          chosen.appendChild(h("li", null, h("span", { class: "n" }, String(i + 1)), h("span", { class: "name" }, a.label),
            h("button", { class: "icon-btn", title: "Move earlier", "aria-label": "Move " + a.label + " earlier", disabled: i === 0, onclick: function () { move(i, -1); } }, "↑"),
            h("button", { class: "icon-btn", title: "Move later", "aria-label": "Move " + a.label + " later", disabled: i === layout.apps.length - 1, onclick: function () { move(i, 1); } }, "↓"),
            h("button", { class: "icon-btn", title: "Take off", "aria-label": "Take " + a.label + " off the home screen", onclick: function () { layout.apps.splice(i, 1); changed(); } }, "✕")));
        });
        var on = {}; layout.apps.forEach(function (a) { on[a.appId] = 1; });
        apps.filter(function (a) { return !on[a.appId]; }).forEach(function (a) {
          others.appendChild(h("button", { class: "chip", disabled: layout.apps.length >= max, onclick: function () {
            layout.apps.push({ appId: a.appId, label: a.label, storeId: a.storeId }); changed(); } }, "+ " + a.label));
        });
        if (!others.childNodes.length) others.appendChild(h("span", { class: "muted small" }, "Every app on the TV is already on your home screen."));
        count.textContent = layout.apps.length + " of " + max;
        webList.textContent = "";
        layout.sites.forEach(function (s, i) {
          webList.appendChild(h("li", null, h("span", { class: "name" }, s.name, h("span", { class: "muted small" }, "  " + s.url.replace(/^https?:\/\//, "").replace(/\/$/, ""))),
            h("button", { class: "icon-btn", title: "Take off", "aria-label": "Take " + s.name + " off the home screen", onclick: function () { layout.sites.splice(i, 1); changed(); } }, "✕")));
        });
        placeNow.textContent = layout.weather ? "Showing weather for " + layout.weather.place + "." : "No weather on the home screen yet. Type your city below to add it.";
      }
      function move(i, by) { var a = layout.apps.splice(i, 1)[0]; layout.apps.splice(i + by, 0, a); changed(); }
      var pending;
      function changed() { draw(); clearTimeout(pending); pending = setTimeout(preview, 350); }
      function preview() {
        api("preview-config", withTv({ layout: layout })).then(function (d) {
          try { sessionStorage.setItem("preview.config", JSON.stringify(d.config)); } catch (e) { /* preview only */ }
          frame.src = "/preview/index.html?" + Date.now();
        }, function () {});
      }
      function toggle(label, hint, get, set) {
        var box = h("input", { type: "checkbox" }); box.checked = get();
        box.addEventListener("change", function () { set(box.checked); changed(); });
        return h("label", { class: "check" }, box, h("span", null, h("b", null, label), hint ? h("br") : null, hint ? h("span", { class: "muted small" }, hint) : null));
      }
      var web = h("input", { type: "text", placeholder: "example.com", "aria-label": "Website address", autocapitalize: "off", spellcheck: "false" });
      var webBtn = btn("Add", addSite, "second");
      web.addEventListener("keydown", function (e) { if (e.key === "Enter") addSite(); });
      function addSite() {
        if (!web.value.trim() || webBtn.disabled) return;
        if (layout.sites.length >= maxSites) { webNote.textContent = "That is the most there is room for. Take one off first."; return; }
        webBtn.disabled = true; webNote.textContent = "Looking at that website…";
        api("site", { url: web.value }).then(function (d) {
          webBtn.disabled = false;
          if (!d.site) { webNote.textContent = "That does not look like a website address. It should look like example.com."; return; }
          if (layout.sites.some(function (s) { return s.url === d.site.url; })) { webNote.textContent = "That one is already on your home screen."; return; }
          layout.sites.push({ url: d.site.url, name: d.site.name }); web.value = "";
          webNote.textContent = d.site.reached ? "" : "Added, but this Mac could not open it just now. Check the address is right.";
          changed();
        }, function () { webBtn.disabled = false; webNote.textContent = "Could not look at that website. Try again."; });
      }
      var city = h("input", { type: "text", placeholder: "City name", "aria-label": "City for the weather" }), cityTimer;
      city.addEventListener("input", function () {
        clearTimeout(cityTimer);
        cityTimer = setTimeout(function () {
          api("place?q=" + encodeURIComponent(city.value), null, "GET").then(function (d) {
            places.textContent = "";
            if (d.offline) places.appendChild(h("li", { class: "muted small" }, "Could not look that up. Check this Mac's internet connection."));
            d.places.forEach(function (p) {
              places.appendChild(h("li", null, h("button", { onclick: function () { layout.weather = p; city.value = ""; places.textContent = ""; changed(); } }, p.place)));
            });
          });
        }, 350);
      });
      var SCENES = [["fireplace", "Fireplace"], ["rain", "Rainy window"], ["snow", "Snowy window"]];
      var showWatcher = tv.home_outlook !== "likely" || tv.home !== "ours" && layout.watcher;
      var saveSlot = h("div");
      root.appendChild(h("div", { class: "choose" },
        h("div", null,
          h("div", { class: "card" }, h("div", { class: "row spread" }, h("h3", null, "Your apps, in order"), count), chosen,
            h("p", { class: "small muted" }, "Add from what is installed on the TV:"), others,
            h("p", { class: "small muted", style: "margin-top:12px" }, "Missing an app? Install it from the Apps screen on the TV first, then come back to this step.")),
          h("div", { class: "card" }, h("h3", null, "Websites"), webList,
            h("div", { class: "row" }, web, webBtn), webNote,
            h("p", { class: "small muted" }, "Puts a website on the TV as its own app, with a tile after your apps. It works best with sites made for a TV remote: " +
              "many ordinary sites expect a mouse. Anything you sign in to stays signed in on that TV.")),
          h("div", { class: "card" }, h("h3", null, "Extras"),
            toggle("Continue watching", "A row with the shows and movies you were last watching, from apps that share them with the TV. Picking one goes straight to it. YouTube is left out.",
              function () { return layout.continueWatching; }, function (v) { layout.continueWatching = v; }),
            SCENES.map(function (s) {
              return toggle(s[1] + " scene", "Opens a long, calm video in the TV\u2019s YouTube app.", function () { return layout.scenes.indexOf(s[0]) >= 0; },
                function (v) { layout.scenes = SCENES.map(function (x) { return x[0]; }).filter(function (k) { return k === s[0] ? v : layout.scenes.indexOf(k) >= 0; }); });
            }),
            tv.frame ? toggle("Art Mode tile, and return to art when idle", "After 5 minutes on the home screen with nothing pressed, the TV goes back to your art.",
              function () { return layout.art; }, function (v) { layout.art = v; layout.artAfterMin = v ? 5 : 0; }) : null,
            h("p", { class: "small muted" }, "HDMI devices appear by themselves the first time the TV sees them on, and stay while they are off. One that has not been seen for a month disappears.")),
          h("div", { class: "card" }, h("h3", null, "Weather"), placeNow,
            h("div", { class: "row" }, city, link("Remove weather", function () { layout.weather = null; changed(); })), places,
            h("p", { class: "small muted" }, "Only the city you type is looked up. The TV then asks Open-Meteo for the forecast directly.")),
          showWatcher ? h("div", { class: "card" }, h("h3", null, "If the Home button cannot be changed"),
            toggle("Come back to this home screen when I leave an app (experimental)",
              "A small helper on the TV notices when an app you opened from a tile closes, and reopens your home screen. " +
              "It does not work with every app. YouTube and Prime Video are known not to report when they close.",
              function () { return layout.watcher; }, function (v) { layout.watcher = v; })) : null,
          saveSlot),
        h("div", { class: "preview-box" }, h("div", { class: "preview" }, frame),
          h("p", { class: "small muted" }, "A preview. Backgrounds change daily. Continue watching and your real HDMI devices appear on the TV itself."))));
      saveSlot.appendChild(h("div", { class: "actions" },
        btn(tv.installed ? "Send to the TV" : "Install on the TV", function () {
          if (!layout.apps.length) return toast("Add at least one app first.");
          S.layout = layout; show("install");
        }),
        !S.wizard ? link("Cancel", function () { show("tv"); }) : null));
      draw(); preview();
    }
  };

  // ---------- 5. install ----------
  screens.install = function (mode) {
    var slot = h("div"), list = h("ul", { class: "progress" });
    add(h("h1", null, mode === "update" ? "Updating your TV" : "Sending your home screen to the TV"),
      h("p", { class: "lead" }, "Keep the TV on. This takes about a minute."), slot);
    function run() {
      slot.textContent = ""; slot.appendChild(h("div", { class: "card" }, busy("Working"), list));
      var p = mode === "update" ? job("update-tv", withTv(), steps) : job("install", withTv({ layout: S.layout }), steps);
      p.then(function (tv) { remember(tv); seen(); }, function (e) {
        var code = e.problem && e.problem.code, extra = null;
        if (code === "install_unconfirmed") extra = btn("I can see it on the TV", function () {
          api("confirm-installed", withTv()).then(function (d) { remember(d.tv); seen(); });
        }, "second");
        if (code === "install_cert_mismatch") extra = btn("Remove the old copy and try again", function () {
          slot.textContent = ""; slot.appendChild(busy("Removing the old copy"));
          api("remove-old-copy", withTv()).then(run, fail(slot, run));
        }, "second");
        fail(slot, run, extra)(e);
      });
    }
    function steps(s, j) { progressList(list, s, j.status === "running"); }
    function seen() {
      slot.textContent = "";
      var opened = h("div");
      slot.appendChild(h("div", { class: "card" }, h("h2", null, "It is on your TV"),
        h("p", null, NAME + " has asked the TV to open it. Look at the TV: do you see your new home screen?"), opened,
        h("div", { class: "actions" },
          btn("Yes, I see it", function () { show(S.wizard || S.tv.home !== "ours" && !S.tv.start_screen_done && S.wizard ? "homebtn" : "tv"); }),
          btn("No", function () { openIt(true); }, "second"))));
      openIt(false);
      function openIt(explain) {
        api("open-on-tv", withTv()).then(function () {
          if (explain) { opened.textContent = ""; opened.appendChild(note("", h("p", null, "Asked again. If it still does not appear, press ", key("Home"),
            " on the remote, open Apps, and look for “" + NAME + "” at the end of the list. If it is there, choose Yes above.")));
          }
        }, fail(opened, function () { openIt(explain); }));
      }
    }
    run();
  };

  // ---------- 6. home button ----------
  screens.homebtn = function () {
    var tv = S.tv, slot = h("div");
    add(h("h1", null, "Make the Home button open it"),
      h("p", { class: "lead" }, "Right now your home screen is an app you have to open. This step makes the remote's Home button, and switching the TV on, go straight to it."),
      outlookNote(tv),
      h("div", { class: "card" }, h("p", null, NAME + " saves what the Home button opens today, changes it, and checks that the change held. " +
        "If the TV refuses, nothing is changed. You can put it back at any time from this app."),
        h("p", { class: "small muted" }, "macOS may ask whether " + NAME + " can accept incoming connections. Choose Allow: the TV needs to send its answer back to this Mac.")),
      slot);
    function ask() {
      slot.textContent = "";
      slot.appendChild(h("div", { class: "actions" }, btn("Change the Home button", apply),
        link("Skip this. I will open it as an app", function () { show("settings"); })));
    }
    function apply() {
      var list = h("ul", { class: "progress" });
      slot.textContent = ""; slot.appendChild(h("div", { class: "card" }, busy("Working"), list));
      job("home/apply", withTv(), function (s, j) { progressList(list, s, j.status === "running"); }).then(function (r) {
        return refresh().then(function () { test(r); });
      }, function (e) {
        var code = e.problem && e.problem.code, extra = null;
        if (code === "home_unsupported") extra = [btn("Use the experimental come-back mode instead", watcherInstead, "second"),
          link("Continue without it", function () { show("settings"); })];
        else if (code === "home_remap_blocked") extra = [btn("Re-test now", recheck, "second"),
          btn("Use the come-back mode instead", watcherInstead, "second"),
          link("Continue without it", function () { show("settings"); })];
        fail(slot, apply, extra)(e);
      });
    }
    // Re-test (read-only) whether the TV will run the Home change now; a TV that blocks it today
    // may allow it after a change. Offered when a change was refused with home_remap_blocked.
    function recheck() {
      slot.textContent = ""; slot.appendChild(h("div", { class: "card" }, busy("Re-testing the TV")));
      api("home/recheck", withTv()).then(function (d) {
        slot.textContent = "";
        if (d.result && d.result.works) {
          slot.appendChild(h("div", { class: "card" },
            note("good", h("p", null, "Good news — the TV will allow the change now.")),
            h("div", { class: "actions" }, btn("Set the Home button", apply))));
        } else {
          slot.appendChild(h("div", { class: "card" },
            note("warn", h("p", null, "The TV still will not run the change. This is almost always a Samsung software update. ",
              NAME + " keeps working from Apps, and you can re-test again later.")),
            h("div", { class: "actions" }, btn("Re-test again", recheck, "second"),
              btn("Use the come-back mode instead", watcherInstead, "second"),
              link("Continue without it", function () { show("settings"); }))));
        }
      }, fail(slot, recheck));
    }
    function watcherInstead() {
      var layout = S.tv.layout || S.layout; layout.watcher = true; S.layout = layout; show("install");
    }
    function test(r) {
      slot.textContent = "";
      slot.appendChild(h("div", { class: "card" }, h("h2", null, "Now try it"),
        r.start_screen === "manual" ? startScreenSteps(true) : note("good", h("p", null, "“Start with Smart Hub Home” is on, so the TV will open your home screen when it is switched on.")),
        h("ol", { class: "do" },
          h("li", null, "Open any app from your home screen, for example Netflix."),
          h("li", null, "Press ", key("Home"), " on the remote.")),
        h("p", null, h("b", null, "Did your new home screen come back?")),
        h("div", { class: "actions" },
          btn("Yes, it works", function () { api("start-screen-done", withTv()).then(function (d) { remember(d.tv); show("settings"); }); }),
          btn("No, Samsung's screen appeared", didNotWork, "second"))));
    }
    function didNotWork() {
      slot.textContent = "";
      slot.appendChild(h("div", { class: "card" }, h("h2", null, "Try one more thing first"),
        h("ol", { class: "do" },
          h("li", null, "Press ", key("Home"), " twice, a second apart. Some TVs open Samsung's screen once more before the change takes hold."),
          h("li", null, "Still Samsung's screen? Unplug the TV from the wall for 60 seconds, plug it in, and press Home again.")),
        h("div", { class: "actions" },
          btn("It works now", function () { api("start-screen-done", withTv()).then(function (d) { remember(d.tv); show("settings"); }); }),
          btn("Still not working. Put it back", function () { restore(function () {
            slot.textContent = "";
            slot.appendChild(h("div", { class: "card" }, h("h2", null, "The Home button is back to Samsung's"),
              h("p", null, "This TV does not keep the change. Your home screen is still installed as an app. You can also try the experimental mode that reopens it when you leave another app."),
              h("div", { class: "actions" }, btn("Try the experimental mode", watcherInstead, "second"), btn("Continue", function () { show("settings"); }))));
          }); }, "second"))));
    }
    function restore(then) {
      slot.textContent = ""; slot.appendChild(busy("Putting the Home button back"));
      job("home/restore", withTv()).then(function () { return refresh(); }).then(then, fail(slot, function () { restore(then); }));
    }
    ask();
  };
  function startScreenSteps(on) {
    return note("warn", h("p", null, h("b", null, "One setting to change with the remote. "), "This TV did not let " + NAME + " change it for you."),
      h("ol", { class: "do" },
        h("li", null, "On the TV open ", path("Settings", "All Settings", "General & Privacy", "Start Screen Option"), ". On older models it is under ", path("Settings", "General", "Smart Features"), "."),
        h("li", null, "Turn ", h("b", null, "Start with Smart Hub Home"), on ? " On. That is what opens your home screen when the TV is switched on." : " Off. The TV then starts on whatever you were last watching instead of Samsung's screen."),
        h("li", null, "Turn ", h("b", null, "Autorun Last App"), " and ", h("b", null, "Autorun Samsung TV Plus"), " Off, if they are listed.")));
  }

  // ---------- 7. settings ----------
  screens.settings = function () {
    var tv = S.tv, done = (tv.settings_done || []).slice(), ours = tv.home === "ours";
    var auto = ours && tv.start_screen_done;
    var ITEMS = [
      ["start", "Start screen", auto ? null : startScreenSteps(ours),
        auto ? "Done for you: “Start with Smart Hub Home” is on, so switching the TV on opens your home screen." : null],
      ["privacy", "Stop the TV watching what you watch", h("ol", { class: "do" },
        h("li", null, "Open ", path("Settings", "All Settings", "General & Privacy", "Terms & Privacy", "Privacy Choices"), ". On older models: ", path("Settings", "Support", "Terms & Privacy"), "."),
        h("li", null, "Turn ", h("b", null, "Viewing Information Services"), " Off. This is what recognises what is on screen and reports it."),
        h("li", null, "Turn ", h("b", null, "Interest-Based Advertisements"), " Off."),
        h("li", null, "Turn Off anything named Personalised Content, Customisation Service or Recommendations. Turn Voice Recognition Services Off unless you talk to the TV."))],
      ["tvplus", "Hide Samsung TV Plus", h("ol", { class: "do" },
        h("li", null, "Open Samsung's screen (the “TV menu” tile on your home screen)."),
        h("li", null, "Highlight ", h("b", null, "Samsung TV Plus"), ", press ", key("Down"), " (or hold ", key("OK"), "), then choose ", h("b", null, "Disable"), " or Remove."),
        h("li", null, "It cannot be deleted, but this removes its tile and stops it starting by itself."))],
      ["dns", "Block ad servers (optional)", h("div", null, h("ol", { class: "do" },
        h("li", null, "Open ", path("Settings", "All Settings", "Connection", "Network", "Network Status", "IP Settings"), "."),
        h("li", null, "Change ", h("b", null, "DNS Setting"), " to “Enter manually”."),
        h("li", null, "Set ", h("b", null, "DNS Server"), " to ", h("span", { class: "big-ip", style: "font-size:26px;padding:6px 14px;margin:4px 0" }, "94.140.14.14"))),
        h("p", { class: "small muted" }, "That is AdGuard DNS, a free public service that refuses to look up known ad and tracking addresses. It needs no account and only affects this TV. " +
          "To undo it, set DNS Setting back to “Obtain automatically”. If an app stops loading after this change, undo it first."))]
    ];
    add(h("h1", null, "Quieten the rest of Samsung"),
      h("p", { class: "lead" }, "Samsung only lets these be changed with the remote, so " + NAME + " cannot do them for you. Each takes a minute. Tick them off as you go, or skip any you do not want."),
      h("p", { class: "small muted" }, "Menu names are from recent models. Samsung moves things between years, so look for the closest match."));
    var card = h("div", { class: "card" });
    ITEMS.forEach(function (item) {
      var box = h("input", { type: "checkbox" }); box.checked = done.indexOf(item[0]) >= 0 || !!item[3];
      box.disabled = !!item[3];
      box.addEventListener("change", function () {
        done = done.filter(function (d) { return d !== item[0]; }); if (box.checked) done.push(item[0]);
        api("settings-done", withTv({ done: done })).then(function (d) { remember(d.tv); });
      });
      card.appendChild(h("div", { class: "set" }, h("label", { class: "check" }, box, h("h3", null, item[1])),
        item[3] ? h("p", { class: "muted" }, item[3]) : item[2]));
    });
    add(card, h("div", { class: "actions" }, btn(S.wizard ? "Continue" : "Done", function () { show(S.wizard ? "remove" : "tv"); })));
  };

  // ---------- 8. remove apps ----------
  screens.remove = function () {
    var slot = h("div");
    add(h("h1", null, "Remove apps you never use"),
      h("p", { class: "lead" }, "Optional. Pick anything you do not want and " + NAME + " will ask the TV to remove it. Apps can be installed again from the Apps screen."), slot,
      h("div", { class: "actions" }, link(S.wizard ? "Skip this" : "Back", function () { show(S.wizard ? "done" : "tv"); })));
    function load() {
      slot.textContent = ""; slot.appendChild(busy("Asking the TV which apps can be removed"));
      api("removable", withTv()).then(function (d) {
        slot.textContent = "";
        if (!d.apps.length) return slot.appendChild(note("", h("p", null, "The TV did not list any apps that can be removed.")));
        var picked = {}, card = h("div", { class: "card" });
        d.apps.forEach(function (a) {
          var box = h("input", { type: "checkbox" });
          box.addEventListener("change", function () { picked[a.appId] = box.checked; });
          card.appendChild(h("label", { class: "check" }, box, h("span", null, h("b", null, a.label),
            a.suggested ? h("span", { class: "tag" }, "Rarely wanted") : null, a.onHome ? h("span", { class: "tag warn" }, "On your home screen") : null)));
        });
        slot.appendChild(card);
        slot.appendChild(h("div", { class: "actions" }, btn("Remove the ticked apps", function () {
          var ids = Object.keys(picked).filter(function (k) { return picked[k]; });
          if (!ids.length) return toast("Tick at least one app, or skip this step.");
          run(ids);
        }, "danger")));
      }, fail(slot, load));
    }
    function run(ids) {
      var list = h("ul", { class: "progress" });
      slot.textContent = ""; slot.appendChild(h("div", { class: "card" }, busy("Removing"), list));
      job("remove-apps", withTv({ apps: ids }), function (s, j) { progressList(list, s, j.status === "running"); }).then(function (r) {
        slot.textContent = "";
        if (r.removed.length) slot.appendChild(note("good", h("p", null, "Removed: " + r.removed.map(function (a) { return a.label; }).join(", ") + ".")));
        if (r.refused.length) slot.appendChild(h("div", { class: "card" }, h("h3", null, "The TV would not let " + NAME + " remove these"),
          h("p", null, r.refused.map(function (a) { return a.label; }).join(", ")),
          h("p", null, "That is normal: newer Samsung TVs only allow some apps to be deleted with the remote. To do it yourself:"),
          h("ol", { class: "do" },
            h("li", null, "Open Samsung's screen (the “TV menu” tile), then ", h("b", null, "Apps"), "."),
            h("li", null, "Choose the ", h("b", null, "Settings"), " gear at the top right."),
            h("li", null, "Highlight the app and choose ", h("b", null, "Delete"), ". If Delete is greyed out, Samsung does not allow that app to be removed; choose Disable or Remove from Home instead."))));
        if (r.layout_changed) slot.appendChild(note("warn", h("p", null, "One of those was on your home screen. Its tile will show as missing until you send the home screen to the TV again from “Change what is on the home screen”.")));
        slot.appendChild(h("div", { class: "actions" }, btn(S.wizard ? "Continue" : "Done", function () { show(S.wizard ? "done" : "tv"); })));
        refresh();
      }, fail(slot, function () { run(ids); }));
    }
    load();
  };

  // ---------- finished ----------
  screens.done = function () {
    var tv = S.tv; S.wizard = false;
    add(h("h1", null, "All set"),
      h("p", { class: "lead" }, tv.home === "ours" ? "Press Home on the remote any time to come back to your home screen."
        : "Your home screen is on the TV as an app called “" + NAME + "”."),
      tv.installed ? artCard(tv) : null,
      h("div", { class: "card" }, h("h3", null, "Keep this app"),
        h("p", null, "Open " + NAME + " again whenever you want to change your tiles, update the TV, or put things back. " +
          "The certificate for your TV lives on this Mac, so updates need this Mac.")),
      h("div", { class: "actions" }, btn("Finish", function () { show("tv"); })));
  };

  function artCard(tv) {
    var slot = h("div"), frame = !tv || tv.frame;
    function draw() {
      var a = S.art || {};
      slot.textContent = "";
      if (a.problem) slot.appendChild(note("warn", h("p", null, a.problem)));
      slot.appendChild(h("p", null, frame ? "Add your own pictures, pick from the starter collection of classic paintings, and set a slideshow. Pictures are fitted to the TV for you."
        : "A small page that lets anyone at home change the apps on the TV's home screen from a phone, without coming to this Mac."));
      if (frame) slot.appendChild(h("div", { class: "actions" },
        btn("Open the art page", function () {
          api("art/start", {}).then(function (d) { S.art = d.art; openUrl("http://127.0.0.1:" + (d.art.port || 8042) + "/"); draw(); }, fail(slot, draw));
        }, "second")));
      var box = h("input", { type: "checkbox" }); box.checked = !!a.shared;
      box.addEventListener("change", function () {
        api("art/start", { shared: box.checked }).then(function (d) { S.art = d.art; draw(); }, fail(slot, draw));
      });
      slot.appendChild(h("label", { class: "check" }, box, h("span", null, h("b", null, "Let phones and other computers at home use it too"), h("br"),
        h("span", { class: "muted small" }, a.shared && a.share_url ? "On now. From any device on your Wi-Fi, open " + a.share_url + (frame ? " for art, or " + a.share_url + "home to change the home screen," : "") + (a.keep_running ? " whenever this Mac is on and awake. " : " while " + NAME + " is open on this Mac. ") +
          "The browser will say “not secure”: the page never leaves your home network, and browsers cannot issue a certificate for a home address."
          : "Off. Turn it on to reach the page at http://" + B.local_host + "/ from any device on your Wi-Fi."))));
      var keep = h("input", { type: "checkbox" }); keep.checked = a.keep_running !== false;
      keep.addEventListener("change", function () {
        api("art/keep-running", { enabled: keep.checked }).then(function (d) { S.art = d.art; draw(); }, fail(slot, draw));
      });
      slot.appendChild(h("label", { class: "check" }, keep, h("span", null, h("b", null, "Keep it running when " + NAME + " is closed"), h("br"),
        h("span", { class: "muted small" }, keep.checked ? "On. The page starts with your Mac and stays in the background, so it works without opening " + NAME + ". Nothing appears in the Dock."
          : "Off. The page only works while this window is open."))));
    }
    draw();
    return h("div", { class: "card" }, h("h3", null, frame ? "Art for your Frame" : "Change the home screen from your phone"), slot);
  }

  // ---------- one TV ----------
  screens.tv = function () {
    var tv = S.tv, slot = h("div"); S.wizard = false;
    var todo = nextUnfinished(tv);
    add(h("h1", null, tv.name || tv.model), h("p", { class: "lead" }, tv.model + (tv.year ? ", " + tv.year : "") + ". " + statusLine(tv) + "."));
    if (todo) {
      add(note("warn", h("p", null, "Setup for this TV is not finished."),
        h("div", { class: "actions" }, btn("Carry on with setup", function () { S.wizard = true; S.found = tv; show(todo === "signin" ? "dev" : todo); }))));
    }
    if (tv.update && tv.installed) add(note("", h("p", null, h("b", null, "A newer home screen is ready for this TV. "), "Your tiles stay as they are."),
      h("div", { class: "actions" }, btn("Update TV", function () { show("install", "update"); }))));
    add(slot);
    var items = [];
    if (tv.installed) items.push(["Change what is on the home screen", "Apps, order, scenes, weather", function () { show("choose"); }]);
    if (tv.installed && tv.home !== "ours") items.push(["Make the Home button open it", "And start the TV on it", function () { show("homebtn"); }]);
    if (tv.home === "ours") items.push(["Give the Home button back to Samsung", "Your home screen stays as an app", function () { act("home/restore", {}, "Putting the Home button back", afterRestore); }]);
    if (tv.installed) items.push(["Quiet settings", "Privacy, TV Plus, ad blocking", function () { show("settings"); }]);
    if (tv.signed_in) items.push(["Remove apps", "Take unused apps off the TV", function () { show("remove"); }]);
    if (tv.installed) items.push(["Put everything back", "Remove the home screen and undo the Home button", putBack]);
    items.push(["Find this TV again", "If its address changed", function () {
      slot.textContent = ""; slot.appendChild(busy("Looking for this TV"));
      api("find-again", withTv()).then(function (d) { remember(d.tv); toast("Found it at " + d.tv.host + "."); show("tv"); }, fail(slot, function () { show("tv"); }));
    }]);
    items.push(["Forget this TV", "Remove it from this app only", function () {
      if (tv.installed) return toast("Use “Put everything back” first, so nothing is left on the TV.");
      api("forget", withTv()).then(refresh).then(function () { show("home"); });
    }]);
    add(tv.installed ? artCard(tv) : null,
      h("div", { class: "dash" }, items.map(function (i) { return h("button", { onclick: i[2] }, h("b", null, i[0]), h("span", null, i[1])); })),
      S.tvs.length > 1 ? h("div", { class: "actions" }, link("All TVs", function () { show("home"); })) : h("div", { class: "actions" }, link("Set up another TV", function () { S.wizard = true; show("find"); })));

    function act(pathname, body, label, then) {
      var list = h("ul", { class: "progress" });
      slot.textContent = ""; slot.appendChild(h("div", { class: "card" }, busy(label), list));
      return job(pathname, withTv(body), function (s, j) { progressList(list, s, j.status === "running"); })
        .then(function () { return refresh(); }).then(then || function () { show("tv"); }, function (e) {
          var extra = e.problem && e.problem.code === "home_no_backup" ? btn("Use Samsung's standard setting", function () { act(pathname, { use_default: true }, label, then); }, "second") : null;
          fail(slot, function () { act(pathname, body, label, then); }, extra)(e);
        });
    }
    function afterRestore() {
      slot.textContent = "";
      slot.appendChild(h("div", { class: "card" }, h("h2", null, "The Home button opens Samsung's screen again"), startScreenSteps(false),
        h("div", { class: "actions" }, btn("Done", function () { show("tv"); }))));
    }
    function putBack() {
      slot.textContent = "";
      slot.appendChild(h("div", { class: "card" }, h("h2", null, "Put everything back?"),
        h("p", null, "This gives the Home button back to Samsung and removes the home screen from the TV. Your choices stay saved on this Mac in case you come back."),
        h("div", { class: "actions" }, btn("Yes, put everything back", function () {
          var first = S.tv.home === "ours" ? act("home/restore", {}, "Putting the Home button back", function () {}) : Promise.resolve();
          first.then(function () { if (S.tv.home !== "ours") act("uninstall", {}, "Removing the home screen", function () {
            slot.textContent = "";
            slot.appendChild(h("div", { class: "card" }, h("h2", null, "Everything is back the way it was"),
              h("p", null, "To finish, you can also switch Developer Mode off on the TV: Apps, press 12345, switch it Off, and restart the TV."),
              h("div", { class: "actions" }, btn("Done", function () { show("tv"); }))));
          }); });
        }, "danger"), link("Cancel", function () { show("tv"); }))));
    }
  };

  // ---------- start ----------
  document.getElementById("go-home").addEventListener("click", function () { refresh().then(function () { show(S.tvs.length === 1 ? "tv0" : "home"); }); });
  screens.tv0 = function () { S.tv = S.tvs[0]; show("tv"); };
  document.getElementById("top-report").addEventListener("click", saveReport);
  document.getElementById("top-help").addEventListener("click", function () { openUrl(B.help); });
  refresh().then(function () {
    if (location.hash === "#choose" && S.tvs.length) { S.tv = S.tvs[0]; show("choose"); }   // for screenshots
    else show(S.tvs.length === 1 ? "tv0" : "home");
    api("app-update", null, "GET").then(function (d) {
      if (!d.update.available) return;
      var banner = document.getElementById("banner");
      banner.textContent = "";
      banner.appendChild(h("span", null, "A newer " + NAME + " (" + d.update.latest + ") is available. ", link("Get it", function () { openUrl(d.update.url); })));
      banner.hidden = false;
    }).catch(function () {});
  }, function (e) { view.appendChild(problem(e, function () { location.reload(); })); });
})();

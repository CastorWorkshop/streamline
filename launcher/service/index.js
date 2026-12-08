/* Watcher: for TVs whose Home button cannot be pointed at this home screen.
 *
 * When you open an app from a tile, the home screen tells this small background service
 * which app it was. The service then asks the TV (its own local status page, nothing leaves
 * the TV) whether that app is still on screen. Once the app has been seen and then goes
 * away, and this home screen is not showing, the service brings this home screen back.
 * That is what makes "press Home inside Netflix" land here instead of on Samsung's screen.
 *
 * It acts once per app you open, only for apps opened from a tile, never for HDMI inputs,
 * Art Mode or the TV menu, and never while the TV is in standby or Art Mode. Some apps
 * (YouTube is one) never report that they are on screen; for those it gives up quietly.
 *
 * The idea, and the use of the TV's local status page, come from AeroTizen (MIT).
 */
"use strict";

var http = require("http");

var PORT = 47811;
var POLL_MS = 1500;
var NEVER_SEEN_MS = 25000;   // an app that has not reported "visible" by now never will
var MISSES_NEEDED = 2;       // two looks in a row, so a brief flicker between screens is ignored

var launcherId = null;
var enabled = false;
var watched = null, seen = false, since = 0, misses = 0;
var capable = null;          // does this TV's status page answer at all?
var server = null, timer = null, busy = false;

function getJson(path, done) {
  var finished = false;
  var finish = function (value) { if (!finished) { finished = true; done(value); } };
  try {
    var req = http.get({ host: "127.0.0.1", port: 8001, path: path }, function (res) {
      var body = "";
      res.setEncoding("utf8");
      res.on("data", function (chunk) { if (body.length < 65536) body += chunk; });
      res.on("end", function () { try { finish(JSON.parse(body)); } catch (e) { finish(null); } });
    });
    req.on("error", function () { finish(null); });
    req.setTimeout(1200, function () { req.abort(); finish(null); });
  } catch (e) { finish(null); }
}

function appStatus(id, done) {
  getJson("/api/v2/applications/" + encodeURIComponent(id), function (value) {
    done(value && typeof value.running === "boolean" && typeof value.visible === "boolean" ? value : null);
  });
}

function stopWatching() { watched = null; seen = false; misses = 0; }

function tick() {
  if (!enabled || !watched || busy || !launcherId) return;
  busy = true;
  var id = watched;
  var done = function () { busy = false; };
  appStatus(id, function (app) {
    if (watched !== id) return done();
    if (!app) { if (Date.now() - since > NEVER_SEEN_MS) stopWatching(); return done(); }
    if (app.visible) { seen = true; misses = 0; return done(); }
    if (!seen) { if (Date.now() - since > NEVER_SEEN_MS) stopWatching(); return done(); }
    appStatus(launcherId, function (me) {
      if (watched !== id) return done();
      if (!me || me.visible) { stopWatching(); return done(); }   // already home, or the TV cannot say
      getJson("/api/v2/", function (info) {
        if (watched !== id) return done();
        var power = info && info.device && info.device.PowerState;
        if (power !== "on") { misses = 0; return done(); }          // standby or Art Mode: wait
        if (++misses < MISSES_NEEDED) return done();
        stopWatching();
        try { tizen.application.launch(launcherId, function () {}, function () {}); } catch (e) { /* nothing to do */ }
        done();
      });
    });
  });
}

function handle(req, res) {
  var url = String(req.url || "");
  var reply = function (value) {
    res.writeHead(200, { "Content-Type": "application/json", "Access-Control-Allow-Origin": "*" });
    res.end(JSON.stringify(value));
  };
  var match = /^\/watch\?app=([A-Za-z0-9._-]{3,128})$/.exec(url);
  if (match) {
    enabled = true;
    watched = match[1]; seen = false; misses = 0; since = Date.now();
    return reply({ ok: true, capable: capable });
  }
  if (url === "/off") { enabled = false; stopWatching(); return reply({ ok: true }); }
  if (url === "/ping") return reply({ ok: true, enabled: enabled, capable: capable, watching: watched });
  res.writeHead(404); res.end();
}

module.exports.onStart = function () {
  try { launcherId = tizen.application.getCurrentApplication().appInfo.packageId + ".Home"; } catch (e) { launcherId = null; }
  if (launcherId) appStatus(launcherId, function (me) { capable = !!me; });
  try {
    server = http.createServer(handle);
    server.on("error", function () { /* port taken: the home screen will see no watcher and carry on */ });
    server.listen(PORT, "127.0.0.1");
  } catch (e) { server = null; }
  timer = setInterval(tick, POLL_MS);
};
module.exports.onRequest = function () {};
module.exports.onExit = function () {
  if (timer) clearInterval(timer);
  try { if (server) server.close(); } catch (e) { /* closing anyway */ }
};

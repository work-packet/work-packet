// The watch wall (/watch, docs/watch-wall-plan.md) and the Watch buttons on other
// pages. The set you watch, the tiles' order and what you took off the wall are
// kept in this browser (localStorage); the wall's URL carries the set, to bookmark.
(function () {
  "use strict";
  var SET = "wpk.watch", LAYOUT = "wpk.watch.layout", AUTO = "wpk.watch.auto",
      HIDE = "wpk.watch.hide", LIVE = "wpk-live", LAYOUT_MAX = 200;

  function load(k, d) {
    try { var v = JSON.parse(localStorage.getItem(k)); return v == null ? d : v; } catch (e) { return d; }
  }
  function save(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  function watched() { var s = load(SET, []); return Array.isArray(s) ? s : []; }
  function setWatched(s) { save(SET, s); }
  function toggle(name) {
    var s = watched(), i = s.indexOf(name);
    if (i < 0) s.push(name); else s.splice(i, 1);
    setWatched(s);
    return i < 0;
  }

  // --- Watch buttons on other pages: [data-watch-name] ---------------------------
  function label(b) {
    var on = watched().indexOf(b.dataset.watchName) >= 0;
    b.textContent = on ? "Watching" : "Watch";
    b.classList.toggle("hi", on);
    b.title = on ? "On your watch wall (/watch): press to take it off" : "Put it on your watch wall (/watch)";
  }
  function labels() { document.querySelectorAll("[data-watch-name]").forEach(label); }
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-watch-name]");
    if (!b) return;
    e.preventDefault();
    toggle(b.dataset.watchName);
    labels();
  });
  document.addEventListener("wpk:swap", labels);
  function ready(fn) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fn);
    else fn();
  }
  ready(function () { labels(); var w = document.getElementById("wall"); if (w) wall(w); });

  // --- The wall ------------------------------------------------------------------
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function dur(s) {
    if (s == null) return "";
    s = Math.max(0, Math.round(s));
    if (s < 60) return s + "s";
    if (s < 3600) return Math.floor(s / 60) + "m";
    if (s < 86400) return Math.floor(s / 3600) + "h" + (Math.floor(s / 60) % 60 ? " " + Math.floor(s / 60) % 60 + "m" : "");
    return Math.floor(s / 86400) + "d";
  }
  function money(x) { return x ? "$" + (x < 10 ? x.toFixed(2) : x.toFixed(0)) : ""; }
  var SVG = "http://www.w3.org/2000/svg";
  function spark(rate) {
    var w = 62, h = 16, n = rate.length, max = Math.max.apply(null, rate.concat([1]));
    var s = document.createElementNS(SVG, "svg");
    s.setAttribute("class", "spark"); s.setAttribute("width", w); s.setAttribute("height", h);
    s.setAttribute("viewBox", "0 0 " + w + " " + h);
    var t = document.createElementNS(SVG, "title");
    t.textContent = "transcript events per minute, last " + n + " minutes";
    s.appendChild(t);
    rate.forEach(function (v, i) {
      if (!v) return;
      var r = document.createElementNS(SVG, "rect"), bh = Math.max(1.5, v / max * h);
      r.setAttribute("x", (i * w / n).toFixed(1)); r.setAttribute("width", Math.max(1, w / n - .6).toFixed(1));
      r.setAttribute("y", (h - bh).toFixed(1)); r.setAttribute("height", bh.toFixed(1));
      r.setAttribute("fill", "var(--running)");
      s.appendChild(r);
    });
    return s;
  }
  var ICON = {agent: "◆ agent", process: "⚙ process", waiting: "? waiting", queued: "⏳ queued",
              sleeping: "☾ sleeping", quiet: "quiet", idle: "idle", done: "✓", failed: "✗"};

  function wall(root) {
    var ms = +root.dataset.refreshMs || 3000, tiles = {}, last = {}, data = [], at = 0;
    var autoBox = document.getElementById("wauto"), pauseBtn = document.getElementById("wpause");
    var on = true, timer = null, busy = false, dragging = null;
    try { on = localStorage.getItem(LIVE) !== "off"; } catch (e) {}

    // ?w=a,b adds to the set (a bookmarked or shared wall).
    var q = new URLSearchParams(location.search).get("w");
    if (q) {
      var s = watched();
      q.split(",").forEach(function (n) { n = n.trim(); if (n && s.indexOf(n) < 0) s.push(n); });
      setWatched(s);
    }
    autoBox.checked = load(AUTO, true) !== false;
    autoBox.addEventListener("change", function () { save(AUTO, autoBox.checked); poll(); });
    function showPause() { pauseBtn.textContent = on ? "live" : "paused"; pauseBtn.style.opacity = on ? 1 : .6; }
    pauseBtn.addEventListener("click", function () {
      on = !on; try { localStorage.setItem(LIVE, on ? "on" : "off"); } catch (e) {}
      showPause(); if (on) poll();
    });
    showPause();
    document.getElementById("wclear").addEventListener("click", function () {
      var s = watched(), hide = load(HIDE, {});
      data.forEach(function (t) {
        if (t.kind !== "done" && t.kind !== "failed") return;
        var i = s.indexOf(t.name);
        if (i >= 0) s.splice(i, 1);
        hide[t.name] = key(t);
      });
      setWatched(s); save(HIDE, hide); draw();
    });

    function url() {      // the wall's URL carries the set you watch, in your order
      var s = watched(), o = order();
      s.sort(function (a, b) { return rank(o, a) - rank(o, b); });
      var u = location.pathname + (s.length ? "?w=" + s.map(encodeURIComponent).join(",") : "");
      if (u !== location.pathname + location.search) history.replaceState(null, "", u);
    }
    function order() { var l = load(LAYOUT, []); return Array.isArray(l) ? l : []; }
    function rank(o, name) {
      for (var i = 0; i < o.length; i++) if (o[i].name === name) return i;
      return 1e9;
    }
    // A tile you took off the wall stays off until its packet moves on.
    function key(t) { return [t.wpid || "", t.step || "", t.state].join(":"); }

    function poll() {
      if (busy || dragging) return;
      busy = true;
      var p = "/watch.json?w=" + watched().map(encodeURIComponent).join(",") + (autoBox.checked ? "&auto=1" : "");
      fetch(p, {cache: "no-store", credentials: "same-origin"})
        .then(function (r) { return r.json(); })
        .then(function (d) { data = d.tiles || []; at = d.at || Date.now() / 1000; draw(); })
        .catch(function () {})
        .then(function () { busy = false; });
    }
    function tick() {
      clearTimeout(timer);
      timer = setTimeout(tick, ms);
      if (on && !document.hidden) poll();
    }
    document.addEventListener("visibilitychange", function () { if (!document.hidden && on) poll(); });

    function shown() {
      var s = watched(), hide = load(HIDE, {}), changed = false;
      var out = data.filter(function (t) {
        if (s.indexOf(t.name) >= 0) return true;
        if (hide[t.name] === undefined) return true;
        if (hide[t.name] === key(t)) return false;
        delete hide[t.name]; changed = true;      // it moved on: back on the wall
        return true;
      });
      if (changed) save(HIDE, hide);
      var o = order(), seen = {};
      o.forEach(function (x) { seen[x.name] = 1; });
      out.forEach(function (t) { if (!seen[t.name]) o.push({name: t.name, size: 1}); });
      if (o.length > LAYOUT_MAX) {      // forget the longest-unseen that are not shown
        var here = {}; out.forEach(function (t) { here[t.name] = 1; });
        o = o.filter(function (x, i) { return here[x.name] || i >= o.length - LAYOUT_MAX; });
      }
      save(LAYOUT, o);
      out.sort(function (a, b) { return rank(o, a.name) - rank(o, b.name); });
      return out;
    }

    function draw() {
      if (dragging) return;
      var list = shown(), s = watched(), keep = {}, focus = document.activeElement;
      list.forEach(function (t, i) {
        var e = tiles[t.name];
        if (!e) {
          e = tiles[t.name] = el("article", "tile");
          e.tabIndex = 0;
          e.dataset.name = t.name;
        }
        fill(e, t, s.indexOf(t.name) >= 0);
        if (root.children[i] !== e) root.insertBefore(e, root.children[i] || null);
        keep[t.name] = 1;
      });
      Object.keys(tiles).forEach(function (n) {
        if (!keep[n]) { tiles[n].remove(); delete tiles[n]; delete last[n]; }
      });
      if (focus && focus.classList && focus.classList.contains("tile") && document.activeElement !== focus) focus.focus();
      document.getElementById("wempty").hidden = list.length > 0;
      var run = list.filter(function (t) { return t.state === "RUNNING"; }).length;
      var need = list.filter(function (t) { return t.kind === "waiting"; }).length;
      document.getElementById("wcount").textContent = list.length + " watched · " + run + " running" +
        (need ? " · " + need + " waiting on you" : "");
      url();
    }

    function fill(e, t, pinned) {
      var fin = !!t.result && (t.kind === "done" || t.kind === "failed");
      e.className = "tile k-" + t.kind + (fin ? " fin" : "");
      // A new transcript event: the tile glows for a moment.
      var sig = (t.rate || []).reduce(function (a, b) { return a + b; }, 0) + "|" + (t.now || "");
      if (last[t.name] !== undefined && last[t.name] !== sig && t.state === "RUNNING") {
        e.classList.add("glow");
        setTimeout(function () { e.classList.remove("glow"); }, 900);
      }
      last[t.name] = sig;
      e.textContent = "";

      var bar = el("header", "tbar");
      var a = el("a", "tn", t.name); a.href = t.live || t.url; a.title = "Live view of " + t.name;
      bar.appendChild(a);
      if (t.packet) bar.appendChild(el("span", "tsub", t.packet));
      bar.appendChild(el("span", "thost", t.remote ? t.host : ""));
      var pin = el("button", pinned ? "on" : "", pinned ? "●" : "○");
      pin.type = "button"; pin.dataset.op = "pin";
      pin.title = pinned ? "Watching: stays on the wall. Press to let auto mode decide" : "Shown by auto mode: press to keep it on the wall";
      bar.appendChild(pin);
      var x = el("button", "", "×"); x.type = "button"; x.dataset.op = "drop"; x.title = "Take it off the wall";
      bar.appendChild(x);
      e.appendChild(bar);

      if (fin) { result(e, t); return; }

      var r1 = el("div", "trow");
      r1.appendChild(el("span", "state " + (t.state === "RUNNING" ? "running" : t.state), t.state));
      var bits = [];
      if (t.step != null) bits.push("step " + t.step + (t.attempt > 1 ? "·a" + t.attempt : ""));
      if (t.since) bits.push(dur(at - t.since));
      if (t.ctx) bits.push("ctx " + Math.round(t.ctx / 1000) + "k");
      if (t.cost_usd) bits.push(money(t.cost_usd));
      r1.appendChild(el("span", "ell muted2", bits.join(" · ")));
      if (t.questions) {
        var qa = el("a", "tq", "?" + t.questions); qa.href = t.url + "#answer";
        qa.title = t.questions + " question" + (t.questions > 1 ? "s" : "") + " for you";
        r1.appendChild(qa);
      }
      if (t.rate && t.state === "RUNNING") r1.appendChild(spark(t.rate));
      e.appendChild(r1);

      if (t.outline) {
        var r2 = el("div", "trow"), ob = el("span", "obar");
        t.outline.bar.forEach(function (st) { ob.appendChild(el("i", st)); });
        r2.appendChild(ob);
        r2.appendChild(el("span", "muted2", t.outline.done + "/" + t.outline.total));
        e.appendChild(r2);
        if (t.outline.current) {
          var c = el("div", "trow"); c.appendChild(el("span", "ell tcur", "▸ " + t.outline.current));
          c.title = t.outline.current;
          e.appendChild(c);
        }
      }
      if (t.now && t.state === "RUNNING" && t.kind !== "agent") {
        var n = el("div", "trow"); n.appendChild(el("span", "ell muted2", t.now)); n.title = t.now;
        e.appendChild(n);
      }
      var act = el("div", "tact");
      var kind = ICON[t.kind] || t.kind;
      if (t.kind === "quiet") kind = "quiet " + dur(t.last_event_age);
      if (t.kind === "process" && t.pending && t.pending_s != null) kind = "⚙ " + dur(t.pending_s);
      act.appendChild(el("span", "kind", kind));
      var txt = el("span", "ell", t.text || ""); txt.title = t.text || "";
      act.appendChild(txt);
      if (t.kind === "process" && t.cpu != null) {
        act.appendChild(el("span", "muted2", Math.round(t.cpu) + "%"));
        var m = el("span", "meter"), mi = el("i");
        mi.style.width = Math.min(100, t.cpu / 4) + "%";
        m.title = Math.round(t.cpu) + "% CPU (100% is one core)";
        m.appendChild(mi); act.appendChild(m);
      }
      e.appendChild(act);
      if (t.error) e.appendChild(el("div", "muted2", "could not read: " + t.error));
    }

    function result(e, t) {
      var r = t.result;
      var b = el("div", "banner " + (r.ok ? "ok" : "bad"),
                 (r.ok ? "✓ COMPLETED" : "✗ " + (r.state || "STOPPED") + (r.why ? ": " + r.why : "")));
      b.title = b.textContent;
      e.appendChild(b);
      var bits = [];
      if (r.at) bits.push(dur(at - r.at) + " ago");
      if (r.wall_s) bits.push(dur(r.wall_s) + " of steps");
      if (r.steps) bits.push(r.steps + " step" + (r.steps > 1 ? "s" : ""));
      if (t.cost_usd) bits.push(money(t.cost_usd));
      e.appendChild(el("div", "muted2", bits.join(" · ")));
      if (t.outline) {
        var r2 = el("div", "trow"), ob = el("span", "obar");
        t.outline.bar.forEach(function (st) { ob.appendChild(el("i", st)); });
        r2.appendChild(ob);
        r2.appendChild(el("span", "muted2", t.outline.done + "/" + t.outline.total));
        e.appendChild(r2);
      }
      if (r.stopped_on) e.appendChild(el("div", "ell tcur", "stopped on ▸ " + r.stopped_on));
      if (r.summary) {
        var s = el("div", "ell", r.summary); s.title = r.summary;
        e.appendChild(s);
      }
      var links = el("div", "tact"), o = el("a", "", "Open packet"); o.href = t.url;
      links.appendChild(o);
      if (t.live) { var l = el("a", "", "steps and outline"); l.href = t.live; links.appendChild(l); }
      e.appendChild(links);
    }

    // Pin and take off.
    root.addEventListener("click", function (ev) {
      var b = ev.target.closest("button[data-op]"); if (!b) return;
      var tile = b.closest(".tile"), name = tile.dataset.name;
      if (b.dataset.op === "pin") toggle(name);
      else drop(name);
      draw();
    });
    function drop(name) {
      var s = watched(), i = s.indexOf(name), t = data.filter(function (x) { return x.name === name; })[0];
      if (i >= 0) s.splice(i, 1);
      setWatched(s);
      if (t) { var hide = load(HIDE, {}); hide[name] = key(t); save(HIDE, hide); }
    }

    // Order: the shown tiles' order becomes the layout's (others keep their place after).
    function saveOrder() {
      var names = Array.prototype.map.call(root.querySelectorAll(".tile[data-name]"), function (e) { return e.dataset.name; });
      var o = order(), here = {};
      names.forEach(function (n) { here[n] = 1; });
      var rest = o.filter(function (x) { return !here[x.name]; });
      var size = {}; o.forEach(function (x) { size[x.name] = x.size; });
      save(LAYOUT, names.map(function (n) { return {name: n, size: size[n] || 1}; }).concat(rest));
      url();
    }

    // Keyboard: arrows move between tiles, Shift+arrows move the tile, Enter opens it, x drops it.
    root.addEventListener("keydown", function (ev) {
      var tile = ev.target.closest && ev.target.closest(".tile");
      if (!tile || ev.target !== tile) return;
      var list = Array.prototype.slice.call(root.querySelectorAll(".tile")), i = list.indexOf(tile);
      var cols = Math.max(1, getComputedStyle(root).gridTemplateColumns.split(" ").length);
      var d = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -cols, ArrowDown: cols}[ev.key];
      if (d) {
        ev.preventDefault();
        var j = Math.max(0, Math.min(list.length - 1, i + d));
        if (j === i) return;
        if (ev.shiftKey) {
          root.insertBefore(tile, j > i ? list[j].nextSibling : list[j]);
          saveOrder(); tile.focus();
        } else list[j].focus();
      } else if (ev.key === "Enter") {
        var a = tile.querySelector("a.tn"); if (a) location.href = a.href;
      } else if (ev.key === "o") {
        var t = data.filter(function (x) { return x.name === tile.dataset.name; })[0];
        if (t) location.href = t.url;
      } else if (ev.key === "x" || ev.key === "Delete") {
        var next = list[i + 1] || list[i - 1];
        drop(tile.dataset.name); draw();
        if (next && next.isConnected) next.focus();
      }
    });

    // Drag by the title bar (pointer events, so touch works too).
    root.addEventListener("pointerdown", function (ev) {
      var bar = ev.target.closest(".tbar");
      if (!bar || ev.button !== 0 || ev.target.closest("a,button")) return;
      if (window.matchMedia("(max-width: 640px)").matches) return;
      var tile = bar.closest(".tile"), r = tile.getBoundingClientRect();
      var start = {x: ev.clientX, y: ev.clientY}, moved = false, holder = null;
      ev.preventDefault();
      function move(m) {
        if (!moved) {
          if (Math.abs(m.clientX - start.x) + Math.abs(m.clientY - start.y) < 5) return;
          moved = true;
          dragging = tile;
          holder = el("div", "tile holder");
          holder.style.height = r.height + "px";
          root.insertBefore(holder, tile);
          tile.classList.add("dragging");
          tile.style.width = r.width + "px"; tile.style.height = r.height + "px";
          document.documentElement.classList.add("wpk-dragging");
        }
        tile.style.left = (r.left + m.clientX - start.x) + "px";
        tile.style.top = (r.top + m.clientY - start.y) + "px";
        var over = document.elementFromPoint(m.clientX, m.clientY);
        over = over && over.closest && over.closest("#wall > .tile:not(.holder):not(.dragging)");
        if (!over) return;
        var o = over.getBoundingClientRect(), after = m.clientX > o.left + o.width / 2;
        root.insertBefore(holder, after ? over.nextSibling : over);
      }
      function up() {
        document.removeEventListener("pointermove", move);
        document.removeEventListener("pointerup", up);
        document.removeEventListener("pointercancel", up);
        if (!moved) return;
        root.insertBefore(tile, holder);
        holder.remove();
        tile.classList.remove("dragging");
        tile.style.left = tile.style.top = tile.style.width = tile.style.height = "";
        document.documentElement.classList.remove("wpk-dragging");
        dragging = null;
        saveOrder();
        tile.focus();
      }
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up);
      document.addEventListener("pointercancel", up);
    });

    poll();
    timer = setTimeout(tick, ms);
  }
})();

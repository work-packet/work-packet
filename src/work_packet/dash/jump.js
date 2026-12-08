// The jump box (docs/dash-redesign-plan.md step 8): Ctrl-K or "/" on any page opens
// a search over projects, boards and pages (/jump.json); arrows pick, Enter goes,
// Esc closes. On lists of rows (Home, Tidy, Activity), j / k move between rows and
// Enter (or o) opens the focused row's primary action.
(function () {
  "use strict";
  var items = null, shown = [], at = 0, box, input, list;

  function typing(t) {
    return t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" ||
                 t.isContentEditable);
  }

  function build() {
    box = document.createElement("div");
    box.id = "jump"; box.hidden = true;
    box.innerHTML = '<div class="jbox" role="dialog" aria-label="Jump to"><input type="text" ' +
      'autocomplete="off" spellcheck="false" placeholder="Jump to a project, board or page…" ' +
      'aria-label="Jump to"><ul role="listbox"></ul><div class="jhint">↑↓ pick · Enter go · ' +
      'Esc close · on lists: j / k move, Enter opens</div></div>';
    document.body.appendChild(box);
    input = box.querySelector("input"); list = box.querySelector("ul");
    box.addEventListener("mousedown", function (ev) { if (ev.target === box) close(); });
    input.addEventListener("input", function () { at = 0; render(); });
    input.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowDown") { ev.preventDefault(); at = Math.min(at + 1, shown.length - 1); render(); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); at = Math.max(at - 1, 0); render(); }
      else if (ev.key === "Enter") { ev.preventDefault(); go(shown[at]); }
      else if (ev.key === "Escape") { ev.preventDefault(); close(); }
    });
  }

  function score(it, words) {
    var t = it.t.toLowerCase(), k = it.k.toLowerCase(), s = 0;
    for (var i = 0; i < words.length; i++) {
      var w = words[i], p = t.indexOf(w);
      if (p < 0 && k.indexOf(w) < 0) return -1;
      s += p === 0 ? 3 : p > 0 ? 1 : 0;
    }
    return s;
  }

  function render() {
    var q = input.value.trim().toLowerCase(), words = q ? q.split(/\s+/) : [];
    var all = items || [];
    if (words.length) {
      shown = all.map(function (it) { return [score(it, words), it]; })
        .filter(function (x) { return x[0] >= 0; })
        .sort(function (a, b) { return b[0] - a[0]; })
        .map(function (x) { return x[1]; });
    } else {
      shown = all.filter(function (it) { return it.k === "page"; });
    }
    shown = shown.slice(0, 50);
    list.textContent = "";
    shown.forEach(function (it, i) {
      var li = document.createElement("li"), t = document.createElement("span"),
          k = document.createElement("span");
      t.textContent = it.t; k.className = "k"; k.textContent = it.k;
      li.appendChild(t); li.appendChild(k);
      if (i === at) { li.className = "on"; }
      li.addEventListener("mousedown", function (ev) { ev.preventDefault(); go(it); });
      list.appendChild(li);
    });
    var on = list.querySelector(".on");
    if (on) on.scrollIntoView({block: "nearest"});
  }

  function go(it) { if (it) location.href = it.u; }

  function open() {
    if (!box) build();
    box.hidden = false; input.value = ""; at = 0;
    input.focus();
    if (items) { render(); return; }
    render();
    fetch("/jump.json", {credentials: "same-origin"}).then(function (r) { return r.json(); })
      .then(function (d) { items = d.items || []; render(); }).catch(function () {});
  }

  function close() { if (box) box.hidden = true; }

  // j / k over the page's rows
  var cur = -1;
  function rows() {
    return Array.prototype.slice.call(document.querySelectorAll("li.arow, ul.feed li.ev"));
  }
  function move(d) {
    var rs = rows();
    if (!rs.length) return;
    if (cur >= 0 && rs[cur]) rs[cur].classList.remove("kfocus");
    cur = Math.max(0, Math.min(rs.length - 1, cur + d));
    rs[cur].classList.add("kfocus");
    rs[cur].scrollIntoView({block: "nearest"});
  }
  function openRow() {
    var r = rows()[cur];
    if (!r) return false;
    var a = r.querySelector(".primary") || r.querySelector("a[href]");
    if (a) { a.click(); return true; }
    return false;
  }

  document.addEventListener("keydown", function (ev) {
    if ((ev.ctrlKey || ev.metaKey) && (ev.key === "k" || ev.key === "K")) {
      ev.preventDefault(); open(); return;
    }
    if (typing(ev.target) || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.key === "/") { ev.preventDefault(); open(); }
    else if (ev.key === "j") { move(1); }
    else if (ev.key === "k") { move(-1); }
    else if ((ev.key === "Enter" || ev.key === "o") && cur >= 0 &&
             (document.activeElement === document.body || !document.activeElement)) {
      if (openRow()) ev.preventDefault();
    }
  });
  document.querySelectorAll("[data-jump]").forEach(function (b) {
    b.addEventListener("click", open);
  });
})();

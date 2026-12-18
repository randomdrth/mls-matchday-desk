/* Matchday Desk site script. No dependencies. Every page works without it. */
(function () {
  "use strict";
  var root = document.documentElement;
  root.classList.add("js");

  // ---- Theme toggle ----------------------------------------------------------------
  var KEY = "matchday-theme";
  var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;

  function current() {
    var t = root.dataset.theme;
    if (t === "light" || t === "dark") return t;
    return media && media.matches ? "light" : "dark";
  }
  function store(t) {
    try { localStorage.setItem(KEY, t); } catch (e) { /* storage unavailable */ }
  }
  var toggle = document.getElementById("theme-toggle");
  function label() {
    if (!toggle) return;
    var next = current() === "dark" ? "light" : "dark";
    toggle.querySelector(".theme-toggle-label").textContent =
      next === "light" ? "Light mode" : "Dark mode";
    toggle.setAttribute("aria-label", "Switch to " + next + " mode");
  }
  if (toggle) {
    toggle.hidden = false;
    label();
    toggle.addEventListener("click", function () {
      var next = current() === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      store(next);
      label();
    });
    if (media && media.addEventListener) media.addEventListener("change", label);
  }

  // ---- Explorer filters ------------------------------------------------------------
  var indexEl = document.getElementById("explorer-index");
  var form = document.getElementById("filters");
  if (!indexEl || !form) return;

  var index;
  try { index = JSON.parse(indexEl.textContent); } catch (e) { return; }

  function fill(id, items) {
    var sel = document.getElementById(id);
    items.forEach(function (it) {
      var o = document.createElement("option");
      o.value = it.id;
      o.textContent = it.label;
      sel.appendChild(o);
    });
  }
  fill("f-match", index.matches);
  fill("f-team", index.teams.map(function (t) { return { id: t, label: t }; }));
  fill("f-condition", index.conditions);

  var runs = {};
  index.runs.forEach(function (r) { runs[r.id] = r; });
  var count = document.getElementById("filter-count");
  var total = index.claims.filter(function (c) { return c.s !== "dropped"; }).length;

  // With JS, claims start collapsed: open one to see its cited facts.
  document.querySelectorAll(".claim > details").forEach(function (d) { d.open = false; });

  function values() {
    var v = {};
    form.querySelectorAll("select").forEach(function (s) { v[s.dataset.filter] = s.value; });
    return v;
  }

  function apply() {
    var f = values();
    var active = Object.keys(f).some(function (k) { return f[k]; });
    var runVisible = {};
    var matchVisible = {};
    var shown = 0;
    var dropped = 0;
    index.claims.forEach(function (c) {
      var r = runs[c.run];
      var ok =
        (!f.match || r.match === f.match) &&
        (!f.team || r.teams.indexOf(f.team) !== -1) &&
        (!f.condition || r.condition === f.condition) &&
        (!f.section || c.sec === f.section) &&
        (!f.status || (f.status === "revised" ? c.rev : c.s === f.status));
      document.getElementById(c.id).hidden = !ok;
      if (ok) {
        runVisible[c.run] = true;
        matchVisible[r.match] = true;
        if (c.s === "dropped") dropped++; else shown++;
      }
    });
    index.runs.forEach(function (r) {
      var el = document.getElementById(r.id);
      el.hidden = !runVisible[r.id];
      if (active && runVisible[r.id]) el.open = true;
    });
    document.querySelectorAll(".match").forEach(function (m) {
      m.hidden = !matchVisible[m.dataset.match];
    });
    var text = active
      ? "Showing " + shown + " of " + total + " claims"
      : "Showing all " + total + " claims";
    if (dropped) text += ", plus " + dropped + " dropped by the loop";
    count.textContent = text + ".";
  }

  form.hidden = false;
  form.addEventListener("change", apply);
  form.addEventListener("submit", function (e) { e.preventDefault(); });
  form.addEventListener("reset", function () { setTimeout(apply, 0); });
  apply();
})();

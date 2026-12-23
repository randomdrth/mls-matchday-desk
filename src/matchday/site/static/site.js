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

  // ---- Legend: collapsed on narrow screens ------------------------------------------
  var legend = document.getElementById("legend");
  if (legend && window.matchMedia && window.matchMedia("(max-width: 720px)").matches) {
    legend.open = false;
  }

  // ---- Match page filters ---------------------------------------------------------
  var indexEl = document.getElementById("explorer-index");
  var form = document.getElementById("filters");
  if (!indexEl || !form) return;

  var index;
  try { index = JSON.parse(indexEl.textContent); } catch (e) { return; }

  var sel = document.getElementById("f-condition");
  index.conditions.forEach(function (it) {
    var o = document.createElement("option");
    o.value = it.id;
    o.textContent = it.label;
    sel.appendChild(o);
  });

  var runs = {};
  index.runs.forEach(function (r) { runs[r.id] = r; });
  var count = document.getElementById("filter-count");
  var total = index.claims.filter(function (c) { return c.s !== "dropped"; }).length;

  // With JS, claims start collapsed (open one to see its facts) and only the first run
  // starts open. Without JS everything stays open.
  document.querySelectorAll(".claim > details").forEach(function (d) { d.open = false; });
  index.runs.forEach(function (r, i) { document.getElementById(r.id).open = i === 0; });

  function reveal(id) {
    var el = document.getElementById(id);
    if (!el || !el.classList.contains("claim")) return;
    var run = el.closest(".run");
    if (run) run.open = true;
    el.querySelector("details").open = true;
  }
  if (location.hash) reveal(location.hash.slice(1));
  window.addEventListener("hashchange", function () { reveal(location.hash.slice(1)); });
  document.querySelectorAll("[data-open]").forEach(function (a) {
    a.addEventListener("click", function () { reveal(a.dataset.open); });
  });

  function values() {
    var v = {};
    form.querySelectorAll("select").forEach(function (s) { v[s.dataset.filter] = s.value; });
    return v;
  }

  function apply() {
    var f = values();
    var active = Object.keys(f).some(function (k) { return f[k]; });
    var runVisible = {};
    var shown = 0;
    var dropped = 0;
    index.claims.forEach(function (c) {
      var r = runs[c.run];
      var ok =
        (!f.condition || r.condition === f.condition) &&
        (!f.section || c.sec === f.section) &&
        (!f.status || (f.status === "revised" ? c.rev : c.s === f.status));
      document.getElementById(c.id).hidden = !ok;
      if (ok) {
        runVisible[c.run] = true;
        if (c.s === "dropped") dropped++; else shown++;
      }
    });
    index.runs.forEach(function (r) {
      var el = document.getElementById(r.id);
      el.hidden = !runVisible[r.id];
      if (active && runVisible[r.id]) el.open = true;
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

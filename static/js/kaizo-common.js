// Kaizo : les confirmations (relancer, terminer) dans une vraie boîte de
// dialogue, « Annuler » sélectionné par défaut pour éviter les fausses manips.
(function () {
  "use strict";
  document.addEventListener("click", function (e) {
    var open = e.target.closest("[data-kz-confirm]");
    if (open) {
      var dialog = document.getElementById(open.getAttribute("data-kz-confirm"));
      if (dialog && dialog.showModal) dialog.showModal();
      else if (dialog && window.confirm(dialog.querySelector("h2").textContent)) dialog.querySelector("form").submit();
      return;
    }
    if (e.target.closest("[data-kz-cancel]")) { e.target.closest("dialog").close(); return; }
    // Un clic hors de la boîte la ferme.
    if (e.target.tagName === "DIALOG" && e.target.classList.contains("kz-confirm")) e.target.close();
  });
  // Entrée : l'action principale du hub (Continuer, Jouer le match), hors des champs de saisie.
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
    var tag = (e.target.tagName || "").toLowerCase();
    if (["textarea", "input", "select", "button", "a"].indexOf(tag) !== -1 || document.querySelector("dialog[open]")) return;
    var form = document.querySelector("form[data-kz-primary]");
    if (form) { e.preventDefault(); form.submit(); }
  });
  // Le wiki : filtrer les lignes et masquer les sections vides.
  var q = document.querySelector("[data-kz-filter]");
  if (q) {
    var norm = function (t) { return t.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, ""); };
    q.addEventListener("input", function () {
      var needle = norm(q.value.trim()), shown = 0;
      document.querySelectorAll(".kz-wiki-section").forEach(function (sec) {
        var any = false;
        sec.querySelectorAll("[data-kz-row]").forEach(function (row) {
          var ok = !needle || norm(row.textContent).indexOf(needle) !== -1;
          row.hidden = !ok;
          if (ok) { any = true; shown += 1; }
        });
        sec.hidden = !!needle && !any;
      });
      document.getElementById("kz-wiki-count").textContent = needle ? shown + " résultat" + (shown > 1 ? "s" : "") : "";
    });
  }

  // ----------------------------------------------------------------- Table des types
  // Un pentagone : un type à chaque coin, une flèche vers le type qu'il bat (×2).
  // Repliée derrière une icône fixe (hub et combat) ; Échap ou un clic ailleurs la referme.
  var SVGNS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs) {
    var e = document.createElementNS(SVGNS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    return e;
  }
  function typeMult(types, a, d) {
    var i = types.indexOf(a), j = types.indexOf(d), n = types.length;
    return (i + 1) % n === j ? 2 : (i - 1 + n) % n === j ? 0.5 : 1;
  }
  function fmt(x) { return String(x).replace(".", ","); }
  var pop = document.querySelector("[data-kz-typechart]");
  function render(mine, theirs) {
    var box = document.getElementById("kz-typechart");
    if (!pop || !box) return;
    var types = (pop.getAttribute("data-types") || "").split(",").filter(Boolean);
    if (!types.length) return;
    mine = mine || pop.getAttribute("data-mine") || "";
    theirs = theirs || pop.getAttribute("data-theirs") || "";
    var n = types.length, cx = 110, cy = 116, r = 74;
    var pts = types.map(function (t, i) {
      var a = -Math.PI / 2 + i * 2 * Math.PI / n;
      return [cx + r * Math.cos(a), cy + r * Math.sin(a)];
    });
    var root = svg("svg", { viewBox: "0 0 220 226", role: "img", "aria-labelledby": "kz-typechart-title" });
    var defs = svg("defs");
    [["kz-arrow", "#8892a6"], ["kz-arrow-good", "#52b788"], ["kz-arrow-bad", "#e5484d"]].forEach(function (m) {
      var marker = svg("marker", { id: m[0], viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "6", markerHeight: "6", orient: "auto" });
      marker.appendChild(svg("path", { d: "M0,0 L10,5 L0,10 z", fill: m[1] }));
      defs.appendChild(marker);
    });
    root.appendChild(defs);
    types.forEach(function (t, i) {
      var a = pts[i], b = pts[(i + 1) % n];
      var dx = b[0] - a[0], dy = b[1] - a[1], len = Math.sqrt(dx * dx + dy * dy), pad = 22;
      var hot = (t === mine && types[(i + 1) % n] === theirs) ? "is-good" : (t === theirs && types[(i + 1) % n] === mine) ? "is-bad" : "";
      root.appendChild(svg("line", { x1: a[0] + dx / len * pad, y1: a[1] + dy / len * pad, x2: b[0] - dx / len * pad, y2: b[1] - dy / len * pad,
        class: "kz-tc-edge " + hot, "marker-end": "url(#kz-arrow" + (hot === "is-good" ? "-good" : hot === "is-bad" ? "-bad" : "") + ")" }));
    });
    types.forEach(function (t, i) {
      var g = svg("g", { class: "kz-tc-node" + (t === mine ? " is-me" : "") + (t === theirs ? " is-opp" : ""), "data-type": t });
      g.appendChild(svg("circle", { cx: pts[i][0], cy: pts[i][1], r: "17" }));
      var label = svg("text", { x: pts[i][0], y: pts[i][1] + (pts[i][1] < cy - 10 ? -23 : 31), "text-anchor": "middle" });
      label.textContent = t;
      g.appendChild(label);
      var tag = svg("text", { x: pts[i][0], y: pts[i][1] + 4, "text-anchor": "middle", class: "kz-tc-tag" });
      tag.textContent = t === mine && t === theirs ? "LES 2" : t === mine ? "TOI" : t === theirs ? "ADV" : "";
      g.appendChild(tag);
      root.appendChild(g);
    });
    box.textContent = "";
    box.appendChild(root);
    var sum = document.getElementById("kz-typechart-sum");
    if (sum) {
      sum.textContent = mine && theirs
        ? "Tes attaques " + mine + " : ×" + fmt(typeMult(types, mine, theirs)) + " · les siennes " + theirs + " : ×" + fmt(typeMult(types, theirs, mine)) + "."
        : mine ? "Ton type : " + mine + "." : "";
    }
  }
  window.KaizoTypeChart = { render: render };
  if (pop) {
    render();
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && pop.open) { pop.open = false; pop.querySelector("summary").focus(); }
    });
    document.addEventListener("click", function (e) { if (pop.open && !pop.contains(e.target)) pop.open = false; });
  }
})();

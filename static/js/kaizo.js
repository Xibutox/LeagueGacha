// Kaizo : l'écran de combat. Le serveur résout chaque tour (cards/kaizo.py) ;
// ici on rejoue le journal ligne par ligne : le logo de l'attaquant fonce
// sur l'adversaire (ou le manque), les PV et les statuts suivent.
(function () {
  "use strict";
  var root = document.getElementById("kz-battle");
  if (!root) return;
  var state = JSON.parse(document.getElementById("kz-payload").textContent);
  var effects = state.effects || {};
  var csrf = document.querySelector("input[name=csrfmiddlewaretoken]").value;
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  // La vitesse du journal : normale, rapide ou instantanée (gardée d'une visite à l'autre).
  var SPEEDS = { normal: 1150, rapide: 520, instant: 0 };
  var speed = "normal";
  try { speed = window.localStorage.getItem("kz-speed") || (reduced ? "rapide" : "normal"); } catch (e) { /* stockage indisponible */ }
  if (!(speed in SPEEDS)) speed = "normal";
  var skipping = false;
  var still = reduced;
  function step() { return skipping ? 0 : SPEEDS[speed]; }
  function animated() { return !reduced && !skipping && speed !== "instant"; }
  var busy = false;

  function $(id) { return document.getElementById(id); }
  function el(tag, attrs, children) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") e.textContent = attrs[k]; else if (k === "class") e.className = attrs[k]; else e.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { if (c) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function typeBadge(node, type) { node.textContent = type; node.setAttribute("data-type", type); node.className = "kz-type"; }
  function signed(n) { return (n > 0 ? "+" : "") + n + " %"; }
  function setHp(bar, pct) {
    bar.style.width = Math.max(0, Math.min(100, pct)) + "%";
    bar.className = pct < 20 ? "is-low" : pct < 50 ? "is-mid" : "";
  }
  function crest(node, side) {
    node.textContent = "";
    node.setAttribute("data-type", side.type);
    if (side.logo) node.appendChild(el("img", { src: side.logo, alt: "" }));
    else node.appendChild(el("span", { text: side.short || side.name }));
  }
  // Les crans de stats, affichés en multiplicateur comme sur Showdown : +1 → ×1,5, −1 → ×0,67.
  function stageMult(n) { return n >= 0 ? (2 + n) / 2 : 2 / (2 - n); }
  function multText(x) { return "×" + String(Math.round(x * 100) / 100).replace(".", ","); }
  function stageBadges(node, stages) {
    if (!node) return;
    node.textContent = "";
    Object.keys(stages || {}).forEach(function (s) {
      var n = stages[s];
      if (!n) return;
      node.appendChild(el("span", { class: "sd-boost " + (n > 0 ? "is-up" : "is-down"),
        title: (state.stat_short[s] || s) + " " + (n > 0 ? "+" : "−") + Math.abs(n) + " cran" + (Math.abs(n) > 1 ? "s" : "") +
               " jusqu'à la fin de la manche",
        text: (state.stat_short[s] || s) + " " + multText(stageMult(n)) }));
    });
  }
  function statusBadges(node, list) {
    node.textContent = "";
    (list || []).forEach(function (s) {
      node.appendChild(el("span", { class: "kz-status", "data-effect": s.id, title: s.name + " : " + s.help, text: s.short }));
    });
  }

  // ----------------------------------------------------------------- Rendu
  function roleTag(role) {
    var icon = state.role_icons && state.role_icons[role];
    return el("span", { class: "kz-role" }, [icon ? el("img", { src: icon, alt: "", width: "16", height: "16", loading: "lazy" }) : null, el("b", { text: role })]);
  }
  function heldTag(key, hidden) {
    if (hidden) return el("span", { class: "kz-held is-hidden", title: "Un objet tenu, encore inconnu" }, [el("span", { class: "kz-held-q", text: "?" }), "Objet tenu inconnu"]);
    var item = key && state.held_items[key];
    if (!item) return el("span", { class: "kz-held is-none", text: "Aucun objet tenu" });
    return el("span", { class: "kz-held", title: item.text }, [el("img", { src: item.icon, alt: "", width: "24", height: "24" }), el("b", { text: item.name })]);
  }
  // La couleur d'une barre de stat, comme sur Showdown : du rouge (bas) au vert puis au bleu (haut).
  // ratio : la valeur rapportée à la meilleure stat de l'équipe (lisible dès le niveau 5).
  function statColor(ratio) { var h = Math.max(0, Math.min(150, Math.round(ratio * 150))); return "hsl(" + h + ", 78%, 50%)"; }
  function avatar(r) {
    var box = el("span", { class: "sd-avatar" });
    if (r.photo) box.appendChild(el("img", { src: r.photo, alt: "", width: "28", height: "28", loading: "lazy" }));
    else box.appendChild(el("span", { text: (r.ign || "?").slice(0, 2) }));
    var icon = state.role_icons && state.role_icons[r.role];
    if (icon) box.appendChild(el("img", { class: "sd-avatar-role", src: icon, alt: r.role, title: r.role, width: "14", height: "14" }));
    return box;
  }
  function renderPanels() {
    var me = state.me, opp = state.opp;
    typeBadge($("kz-me-ptype"), me.type);
    $("kz-me-talent").textContent = me.talent || "Aucun";
    $("kz-me-talent-help").textContent = me.talent_help || "";
    $("kz-me-identity").textContent = me.identity && me.identity.key ? me.identity.name + " : " + me.identity.text : "Aucune";
    var terrain = $("kz-terrain");
    if (terrain) {
      var t = state.terrain;
      terrain.hidden = !t;
      if (t) {
        terrain.setAttribute("data-type", t.type);
        terrain.textContent = t.name + " · " + t.type + " ×1,5 · " + t.turns + " tour" + (t.turns > 1 ? "s" : "");
      }
    }
    var xp = me.xp || { level: 1, pct: 0, have: 0, need: 0, next: 2 };
    $("kz-me-xptext").textContent = "N" + xp.level + " → " + xp.next;
    $("kz-me-xpfill").style.width = xp.pct + "%";
    $("kz-me-xp").setAttribute("aria-valuenow", String(Math.round(xp.pct)));
    $("kz-me-xp").title = "XP : " + xp.have + " / " + xp.need + " vers le niveau " + xp.next;
    $("kz-patch-row").hidden = !state.patch;
    $("kz-patch").textContent = state.patch ? state.patch.name + " : " + state.patch_text : "";
    var body = $("kz-me-sheet");
    body.textContent = "";
    var total = 0, stages = me.stages || {};
    var ref = Math.max(30, Math.max.apply(null, me.sheet.map(function (r) { return r.value; })) * 1.1);
    me.sheet.forEach(function (r) {
      total += r.value;
      var n = stages[r.key] || 0;
      var bar = el("span", { class: "sd-bar" });
      bar.style.width = Math.max(3, Math.min(100, 100 * r.value / ref)) + "%";
      bar.style.background = statColor(r.value / ref);
      var notes = [r.item ? el("span", { class: "sd-chip", title: "Équipement : " + r.item },
                                [r.item_icon ? el("img", { src: r.item_icon, alt: "", width: "14", height: "14" }) : null, r.item]) : null,
                   r.event ? el("span", { class: "sd-chip " + (r.event[1] < 0 ? "is-bad" : "is-good"), text: r.event[0] + " " + signed(r.event[1]) }) : null];
      body.appendChild(el("tr", {}, [
        el("td", {}, [avatar(r)]),
        el("td", { class: "sd-who" }, [el("span", { class: "sd-ign", text: r.ign }), el("span", { class: "sd-small sd-muted", text: r.role + " · N" + r.level })].concat(notes)),
        el("th", { scope: "row", title: r.stat, text: r.short }),
        el("td", { class: "sd-bar-cell" }, [bar]),
        el("td", { class: "num" }, [el("b", { text: String(r.value), style: "color:" + statColor(r.value / ref) }),
          n ? el("span", { class: "sd-boost " + (n > 0 ? "is-up" : "is-down"), text: multText(stageMult(n)) }) : null]),
      ]));
    });
    $("kz-me-total").textContent = String(total);
    var tb = $("kz-me-totalbar");
    tb.style.width = Math.min(100, 100 * total / (6 * ref)) + "%";
    var mh = $("kz-me-held");
    mh.textContent = "";
    mh.appendChild(heldTag(me.held));
    if (me.held && state.held_items[me.held]) mh.appendChild(el("span", { class: "sd-muted sd-small", text: " " + state.held_items[me.held].text }));
    typeBadge($("kz-opp-ptype"), opp.type);
    $("kz-opp-plevel").textContent = "~" + opp.level;
    var ob = $("kz-opp-sheet");
    ob.textContent = "";
    opp.roster.forEach(function (r) {
      ob.appendChild(el("li", { class: "sd-roster-row" + markClass(r.mark) }, [
        avatar(r),
        el("span", { class: "sd-who" }, [el("span", { class: "sd-ign", text: r.ign }), el("span", { class: "sd-small sd-muted", text: r.role }),
          r.event ? el("span", { class: "sd-chip " + (r.event[1] < 0 ? "is-bad" : "is-good"), text: r.event[0] + " " + signed(r.event[1]) }) : null]),
        r.id ? markButtons(r) : null]));
    });
    var oh = $("kz-opp-held");
    oh.textContent = "";
    oh.appendChild(heldTag(opp.held, opp.held_hidden));
    var rec = opp.record || [0, 0];
    $("kz-opp-record").textContent = rec[0] + rec[1] ? "Déjà affrontée : " + rec[0] + "–" + rec[1] + "." : "";
    var area = $("kz-team-note");
    if (document.activeElement !== area) area.value = opp.note || "";
    area.onchange = function () { saveNote({ team: opp.key, text: area.value }, function () { $("kz-note-saved").textContent = "Note enregistrée."; }); };
    $("kz-opp-items").textContent = opp.items ? opp.items + " objet" + (opp.items > 1 ? "s" : "") + " sur les joueurs" : "Aucun";
  }
  // ----------------------------------------------------------------- Carnet
  function markClass(mark) { return mark === "+" ? " is-plus" : mark === "-" ? " is-minus" : ""; }
  function saveNote(fields, done) {
    fetch(root.getAttribute("data-note-url"), {
      method: "POST", body: new URLSearchParams(fields), credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, "Accept": "application/json" },
    }).then(function (r) { if (r.ok && done) done(); });
  }
  function markButtons(r) {
    var box = el("span", { class: "kz-marks" });
    [["+", "Point fort"], ["-", "Point faible"]].forEach(function (m) {
      var b = el("button", { type: "button", class: "kz-mark " + (m[0] === "+" ? "is-up" : "is-down"), "aria-pressed": String(r.mark === m[0]),
                             "aria-label": m[1] + " : " + r.ign, text: m[0] === "-" ? "−" : "+" });
      b.addEventListener("click", function () {
        r.mark = r.mark === m[0] ? "" : m[0];
        saveNote({ member: r.id, mark: r.mark });
        Array.prototype.forEach.call(box.children, function (x, i) { x.setAttribute("aria-pressed", String(r.mark === ["+", "-"][i])); });
        box.closest(".sd-roster-row").className = "sd-roster-row" + markClass(r.mark);
      });
      box.appendChild(b);
    });
    return box;
  }
  function dots(n, total) { var s = ""; for (var i = 0; i < total; i++) s += i < n ? "●" : "○"; return s; }
  function renderScore(wins) {
    var need = Math.floor(state.bo / 2) + 1;
    var sc = $("kz-score");
    sc.textContent = "";
    sc.appendChild(el("span", { class: "sd-muted", text: (state.round ? state.round.charAt(0).toUpperCase() + state.round.slice(1) + " · " : "") + "Bo" + state.bo }));
    sc.appendChild(el("b", { text: (state.me ? state.me.short : "Toi") + " " }));
    sc.appendChild(el("span", { class: "sd-dots is-me", "aria-label": wins[0] + " manche" + (wins[0] > 1 ? "s" : "") + " gagnée" + (wins[0] > 1 ? "s" : ""), text: dots(wins[0], need) }));
    sc.appendChild(el("span", { class: "sd-dots is-opp", "aria-label": wins[1] + " manche" + (wins[1] > 1 ? "s" : "") + " perdue" + (wins[1] > 1 ? "s" : ""), text: dots(wins[1], need) }));
    sc.appendChild(el("b", { text: " " + (state.opp ? state.opp.short : "Adversaire") }));
  }
  function renderStatic() {
    if (!state.me) return;
    $("kz-me-name").textContent = state.me.name;
    $("kz-me-short").textContent = state.me.short || state.me.name;
    typeBadge($("kz-me-type"), state.me.type);
    $("kz-me-level").textContent = "N" + state.me.level;
    $("kz-opp-name").textContent = state.opp.name;
    typeBadge($("kz-opp-type"), state.opp.type);
    $("kz-opp-level").textContent = "N~" + state.opp.level;
    $("kz-turn").textContent = "Manche " + (state.manche_no || 1) + " · Tour " + (state.turn || 1);
    // Les événements du jour sont dans les fiches latérales.
    statusBadges($("kz-me-status"), state.me.status);
    statusBadges($("kz-opp-status"), state.opp.status);
    stageBadges($("kz-me-stages"), state.me.stages);
    stageBadges($("kz-opp-stages"), state.opp.stages);
    crest($("kz-me-crest"), state.me);
    crest($("kz-opp-crest"), state.opp);
    renderScore(state.wins);
  }
  function showHp(meHp, meMax, oppPct) {
    setHp($("kz-me-hp"), 100 * meHp / meMax);
    $("kz-me-hptext").textContent = "PV " + meHp + "/" + meMax;
    $("kz-me-hppct").textContent = Math.round(100 * meHp / meMax) + " %";
    $("kz-opp-hppct").textContent = Math.round(oppPct) + " %";
    $("kz-me-meter").setAttribute("aria-valuemax", meMax);
    $("kz-me-meter").setAttribute("aria-valuenow", meHp);
    setHp($("kz-opp-hp"), oppPct);
    $("kz-opp-meter").setAttribute("aria-valuenow", Math.round(oppPct));
  }
  var SVGNS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs, children) {
    var e = document.createElementNS(SVGNS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    (children || []).forEach(function (c) { e.appendChild(c); });
    return e;
  }
  // Les icônes de catégorie, comme dans Pokémon : l'éclat pour le physique, les ondes pour le spécial.
  function catIcon(cat) {
    if (cat === "statut") {
      return el("span", { class: "kz-cat", title: "Statut" }, [svg("svg", { viewBox: "0 0 20 20", width: "20", height: "20", "aria-hidden": "true" }, [
        svg("rect", { width: "20", height: "20", rx: "4", fill: "#7d8597" }),
        svg("path", { d: "M5 13l5-6 5 6", fill: "none", stroke: "#fff", "stroke-width": "2.2", "stroke-linecap": "round", "stroke-linejoin": "round" }),
      ]), el("span", { class: "sr-only", text: "Statut" })]);
    }
    var physical = cat === "physique";
    var icon = svg("svg", { viewBox: "0 0 20 20", width: "20", height: "20", "aria-hidden": "true" }, physical ? [
      svg("rect", { width: "20", height: "20", rx: "4", fill: "#c92a2a" }),
      svg("polygon", { points: "10,2 12,7.5 18,7 13.5,11 16,17 10,13.5 4,17 6.5,11 2,7 8,7.5", fill: "#ffb347" }),
    ] : [
      svg("rect", { width: "20", height: "20", rx: "4", fill: "#3b5bdb" }),
      svg("circle", { cx: "10", cy: "10", r: "6.5", fill: "none", stroke: "#c5d4ff", "stroke-width": "1.6" }),
      svg("circle", { cx: "10", cy: "10", r: "3.2", fill: "none", stroke: "#fff", "stroke-width": "1.6" }),
      svg("circle", { cx: "10", cy: "10", r: "1.1", fill: "#fff" }),
    ]);
    return el("span", { class: "kz-cat", title: physical ? "Physique" : "Spéciale" }, [icon,
      el("span", { class: "sr-only", text: physical ? "Physique" : "Spéciale" })]);
  }
  // L'efficacité contre l'adversaire, comme dans les Pokémon récents.
  function effBadge(type) {
    if (!state.opp || !state.types) return null;
    var x = typeMult(type, state.opp.type);
    if (x === 1) return null;
    return el("span", { class: "kz-eff " + (x > 1 ? "is-super" : "is-weak"),
                        text: x > 1 ? "Super efficace ×2" : "Pas très efficace ×0,5" });
  }
  // Les attaques, en boutons à la Showdown : nom au centre, type et puissance
  // dessous, puis les effets qui comptent pour choisir (efficacité, statut…).
  function moveTitle(m, fx) {
    var parts = [m.name + " (" + m.type + ", " + (m.cat === "statut" ? "statut" : m.cat) + ")"];
    if (m.cat !== "statut") parts.push("Puissance " + m.power + ", précision " + m.acc + " %");
    if (m.protect) parts.push(m.protect_text);
    if (m.terrain) parts.push(m.terrain_text);
    if (m.boost_text) parts.push(m.boost_text);
    if (fx) parts.push(fx.name + " " + m.chance + " % : " + fx.help);
    [m.drop_text, m.recoil_text, m.recharge_text].forEach(function (t) { if (t) parts.push(t); });
    return parts.join("\n");
  }
  function renderMoves() {
    var box = $("kz-moves");
    box.textContent = "";
    if (!state.me) return;
    var lock = state.me.lock;
    if (state.me.recharging) {
      var r = el("button", { type: "button", class: "kz-move sd-move is-recharge" }, [
        el("span", { class: "sd-move-name", text: "Recharger" }),
        el("span", { class: "sd-move-sub", text: "Ton équipe souffle après sa grosse attaque : elle passe ce tour." })]);
      r.addEventListener("click", function () { attack(lock !== null && lock !== undefined ? lock : 0); });
      box.appendChild(r);
      renderBag();
      return;
    }
    var heldName = state.me.held && state.held_items[state.me.held] ? state.held_items[state.me.held].name : "";
    state.me.moves.forEach(function (m, i) {
      var fx = m.effect ? effects[m.effect] : null;
      var stab = m.type === state.me.type && m.cat !== "statut";
      var locked = lock !== null && lock !== undefined && lock !== i;
      var tags = [
        m.cat === "statut" ? null : effBadge(m.type),
        stab ? el("span", { class: "sd-tag is-stab", title: "Même type que l'équipe", text: "STAB " + (state.me.stab || "×1.5").replace(".", ",") }) : null,
        fx ? el("span", { class: "sd-tag kz-effect", "data-effect": m.effect, text: fx.name + " " + m.chance + " %" }) : null,
        m.boost_text ? el("span", { class: "sd-tag", text: m.boost_text }) : null,
        m.protect ? el("span", { class: "sd-tag", text: "Protection" + (state.me.protect_chain ? " · 1 chance sur " + Math.pow(3, state.me.protect_chain) : "") }) : null,
        m.terrain ? el("span", { class: "sd-tag", text: "Âme · " + m.terrain + " ×1,5" }) : null,
        m.drop_text ? el("span", { class: "sd-tag is-cost", text: m.drop_text }) : null,
        m.recoil_text ? el("span", { class: "sd-tag is-cost", text: m.recoil_text }) : null,
        m.recharge ? el("span", { class: "sd-tag is-cost", text: "Recharge" }) : null,
        locked ? el("span", { class: "sd-tag is-cost", text: "Bloqué par " + heldName }) : null,
      ].filter(Boolean);
      var b = el("button", { type: "button", class: "kz-move sd-move" + (locked ? " is-locked" : ""), "data-type": m.type,
                             title: moveTitle(m, fx) }, [
        el("span", { class: "sd-move-name" }, [el("kbd", { class: "sd-key", "aria-hidden": "true", text: String(i + 1) }), m.name]),
        el("span", { class: "sd-move-sub" }, [catIcon(m.cat), el("span", { text: m.type }),
          el("span", { class: "sd-move-pp", text: m.cat === "statut" ? (m.boost && m.boost.target === "opp" ? m.acc + " %" : "—") : m.power + " · " + m.acc + " %" })]),
        tags.length ? el("span", { class: "sd-move-tags" }, tags) : null,
      ]);
      if (locked) b.disabled = true;
      b.addEventListener("click", function () { attack(i); });
      box.appendChild(b);
    });
    renderBag();
  }
  // Le sac : une potion par manche, à la place d'une attaque.
  function renderBag() {
    var bag = $("kz-bag");
    if (!bag) return;
    bag.textContent = "";
    var potions = (state.me && state.me.potions) || {};
    var keys = Object.keys(potions).filter(function (k) { return potions[k] > 0 && state.potion_items[k]; });
    bag.hidden = !keys.length;
    if (!keys.length) return;
    var full = state.me.hp >= state.me.max;
    var why = state.me.potion_used ? "Déjà une potion cette manche." : full ? "Tes PV sont au maximum." : "";
    bag.appendChild(el("h2", { class: "sd-label", text: "Sac" }));
    keys.forEach(function (k) {
      var p = state.potion_items[k];
      var b = el("button", { type: "button", class: "kz-potion-btn", title: why || p.text, "data-potion": k }, [
        el("img", { src: p.icon, alt: "", width: "24", height: "24" }), el("span", { text: p.name + " ×" + potions[k] })]);
      b.disabled = !!why;
      b.addEventListener("click", function () { drink(k); });
      bag.appendChild(b);
    });
  }

  // ----------------------------------------------------------------- Table des types
  // Un pentagone : un type à chaque coin, une flèche vers le type qu'il bat (×2).
  function renderTypeChart() {
    var box = $("kz-typechart");
    if (!box || !state.types) return;
    var types = state.types, n = types.length, cx = 110, cy = 116, r = 74;
    var pts = types.map(function (t, i) {
      var a = -Math.PI / 2 + i * 2 * Math.PI / n;
      return [cx + r * Math.cos(a), cy + r * Math.sin(a)];
    });
    var mine = state.me && state.me.type, theirs = state.opp && state.opp.type;
    var root = svg("svg", { viewBox: "0 0 220 226", role: "img", "aria-labelledby": "kz-typechart-title" }, [
      svg("defs", {}, [["kz-arrow", "#8892a6"], ["kz-arrow-good", "#52b788"], ["kz-arrow-bad", "#e5484d"]].map(function (m) {
        return svg("marker", { id: m[0], viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "6", markerHeight: "6", orient: "auto" },
          [svg("path", { d: "M0,0 L10,5 L0,10 z", fill: m[1] })]);
      }))]);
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
    var eff = mine && theirs ? [typeMult(mine, theirs), typeMult(theirs, mine)] : null;
    if (eff) {
      $("kz-typechart-sum").textContent = "Tes attaques " + mine + " : ×" + fmt(eff[0]) + " · les siennes " + theirs + " : ×" + fmt(eff[1]) + ".";
    }
  }
  function typeMult(a, d) {
    var t = state.types, i = t.indexOf(a), j = t.indexOf(d), n = t.length;
    return (i + 1) % n === j ? 2 : (i - 1 + n) % n === j ? 0.5 : 1;
  }
  function fmt(x) { return String(x).replace(".", ","); }

  // ----------------------------------------------------------------- Journal
  var INFLICT = { poison: "est empoisonné", brulure: "est brûlé", paralysie: "est paralysé", sommeil: "s'endort",
                  gel: "est gelé", confusion: "devient confus" };
  function names(line) {
    var me = state.me || {}, opp = state.opp || {};
    var mine = me.short || "Ton équipe", theirs = opp.short || "L'adversaire";
    return line.who === "me" ? [mine, theirs] : [theirs, mine];
  }
  function describe(line) {
    var n = names(line), who = n[0], target = n[1];
    switch (line.event) {
      case "sommeil": return who + " dort profondément.";
      case "reveil": return who + " se réveille !";
      case "gel": return who + " est gelé et ne peut pas attaquer.";
      case "degel": return who + " dégèle !";
      case "paralysie": return who + " est paralysé : il ne peut pas attaquer !";
      case "confusion": return who + " est confus et se blesse : " + line.dmg + " dégâts.";
      case "fin_confusion": return who + " n'est plus confus.";
      case "poison": return who + " souffre du poison : " + line.dmg + " dégâts.";
      case "brulure": return who + " souffre de sa brûlure : " + line.dmg + " dégâts.";
      case "objet": return who + " " + line.text;
      case "soin": return who + " " + line.text;
      case "talent": return who + " " + line.text;
      case "fin_terrain": return line.text;
      case "recharge": return who + " doit recharger et passe son tour.";
    }
    if (line.blocked) return who + " utilise " + line.move + ", mais " + target + " se protège !";
    if (line.protect) return line.hit ? who + " utilise " + line.move + " et se protège !" : who + " tente " + line.move + "… mais échoue !";
    if (!line.hit) return who + " tente " + line.move + "… raté !";
    if (line.status_move && line.terrain) {
      return /^tente/.test(line.text) ? who + " " + line.text : who + " utilise " + line.move + " et " + line.text;
    }
    if (line.status_move) {
      var changes = Object.keys(line.boost || {});
      if (!changes.length) return who + " utilise " + line.move + "… mais ça n'a plus d'effet.";
      var whose = line.boost_target === line.who ? "" : " de " + target;
      return who + " utilise " + line.move + " : " + changes.map(function (s) {
        var n = line.boost[s];
        return (state.stat_short[s] || s) + whose + " " + (n > 0 ? "+" : "−") + Math.abs(n);
      }).join(", ") + ".";
    }
    var extra = [];
    if (line.crit) extra.push("coup critique");
    if (line.eff > 1) extra.push("super efficace");
    if (line.eff < 1) extra.push("pas très efficace");
    var txt = who + " utilise " + line.move + " : " + line.dmg + " dégâts" + (extra.length ? " (" + extra.join(", ") + ")" : "") + ".";
    if (line.inflict) txt += " " + target + " " + INFLICT[line.inflict] + " !";
    var drop = Object.keys(line.drop || {});
    if (line.recoil) txt += " " + who + " subit " + line.recoil + " PV de contrecoup.";
    if (line.recharge) txt += " " + who + " devra recharger.";
    if (drop.length) txt += " " + who + " : " + drop.map(function (s) {
      var n = line.drop[s];
      return (state.stat_short[s] || s) + " " + (n > 0 ? "+" : "−") + Math.abs(n);
    }).join(", ") + ".";
    return txt;
  }

  // ----------------------------------------------------------------- Animations
  function center(node) { var r = node.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }
  function charge(line) {
    if (!animated() || !Element.prototype.animate) return;
    var from = line.who === "me" ? $("kz-me-crest") : $("kz-opp-crest");
    var to = line.who === "me" ? $("kz-opp-crest") : $("kz-me-crest");
    var a = center(from), b = center(to);
    var dx = b[0] - a[0], dy = b[1] - a[1];
    var end;
    if (line.hit) {
      end = "translate(" + dx * 0.78 + "px," + dy * 0.78 + "px) scale(1.12)";
    } else {
      // Le coup passe à côté : on dévie perpendiculairement et on file plus loin.
      var len = Math.sqrt(dx * dx + dy * dy) || 1;
      var ox = -dy / len * 90, oy = dx / len * 90;
      end = "translate(" + (dx * 0.9 + ox) + "px," + (dy * 0.9 + oy) + "px) scale(0.9)";
    }
    from.animate([{ transform: "none" }, { transform: end, offset: 0.45 }, { transform: "none" }],
                 { duration: 700, easing: "cubic-bezier(.5,0,.3,1)" });
    setTimeout(function () {
      if (line.hit) {
        to.animate([{ transform: "none" }, { transform: "translateX(-8px)" }, { transform: "translateX(8px)" },
                    { transform: "translateX(-4px)" }, { transform: "none" }], { duration: 320 });
        to.animate([{ filter: "none" }, { filter: "brightness(2.2)" }, { filter: "none" }], { duration: 320 });
      } else {
        to.animate([{ transform: "none" }, { transform: "translateY(-10px)" }, { transform: "none" }], { duration: 320 });
      }
    }, 300);
  }
  function pulse(line) {
    if (!animated() || !Element.prototype.animate) return;
    var node = line.who === "me" ? $("kz-me-crest") : $("kz-opp-crest");
    var color = { objet: "#f0c94d", poison: "#a27cf0", brulure: "#e5484d", paralysie: "#f0b429", sommeil: "#8892a6", gel: "#7cc8f0",
                  confusion: "#f08bd0", reveil: "#ffffff", degel: "#ffffff", fin_confusion: "#ffffff" }[line.event] || "#ffffff";
    node.animate([{ boxShadow: "0 0 0 0 " + color }, { boxShadow: "0 0 0 14px " + color + "00" }], { duration: 700 });
    if (line.dmg) node.animate([{ transform: "none" }, { transform: "rotate(-6deg)" }, { transform: "rotate(6deg)" }, { transform: "none" }], { duration: 400 });
  }

  // Le journal d'un tour, ligne par ligne. skip() termine le tour d'un coup
  // (clic sur la scène ou le journal, ou Échap / Espace pendant la lecture).
  var flush = null;
  function skip() { if (flush) { skipping = true; flush(); } }
  function playLog(lines, done) {
    var log = $("kz-log");
    var i = 0;
    var pendingShow = null, timerShow = null, timerNext = null;
    flush = function () {
      clearTimeout(timerShow);
      clearTimeout(timerNext);
      if (pendingShow) { var f = pendingShow; pendingShow = null; f(); }
      next();
    };
    function next() {
      if (i >= lines.length) { skipping = false; flush = null; done(); return; }
      var line = lines[i];
      if (line.event || (line.status_move && (line.terrain || line.protect || line.boost_target === line.who))) pulse(line); else charge(line);
      // Les PV bougent quand le coup arrive.
      var delay = line.event || !animated() ? 0 : Math.min(330, step() * 0.29);
      var show = function () {
        pendingShow = null;
        if (!skipping) play(soundFor(line));
        if (line.me_max) showHp(line.me_hp, line.me_max, line.opp_pct);
        var item = (line.event === "objet" && state.held_items[line.item]) ||
          (line.event === "soin" && state.potion_items && state.potion_items[line.item]);
        var p = el("p", { class: line.who === "me" ? "is-me" : "is-opp" }, [
          item ? el("img", { src: item.icon, alt: "", width: "18", height: "18", class: "kz-log-icon" }) : null, describe(line)]);
        if (line.event || line.inflict) p.className += " is-effect";
        logAdd(p);
      };
      i += 1;
      if (delay) { pendingShow = show; timerShow = setTimeout(show, delay); } else show();
      if (step()) timerNext = setTimeout(next, step()); else next();
    }
    next();
  }
  // Le journal se lit de haut en bas, tour par tour, comme sur Showdown.
  function logAdd(node) {
    var log = $("kz-log");
    log.appendChild(node);
    while (log.children.length > 120) log.removeChild(log.firstChild);
    log.scrollTop = log.scrollHeight;
  }
  function logHeading(text) { logAdd(el("h3", { class: "sd-log-turn", text: text })); }
  function setBusy(v) {
    busy = v;
    Array.prototype.forEach.call(document.querySelectorAll(".kz-move"), function (b) { b.disabled = v || b.classList.contains("is-locked"); });
    Array.prototype.forEach.call(document.querySelectorAll(".kz-potion-btn"), function (b) {
      b.disabled = v || !!(state.me && (state.me.potion_used || state.me.hp >= state.me.max));
    });
  }
  function drink(potion) { attack(0, potion); }
  function attack(i, potion) {
    if (busy) return;
    setBusy(true);
    var fields = { move: String(i) };
    if (potion) fields.potion = potion;
    fetch(root.getAttribute("data-attack-url"), {
      method: "POST", body: new URLSearchParams(fields), credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, "Accept": "application/json" },
    }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, data: j }; }); })
      .then(function (res) {
        if (!res.ok) {
          logAdd(el("p", { class: "is-error", text: res.data.error || "Erreur." }));
          setBusy(false);
          return;
        }
        var next = res.data;
        logHeading("Manche " + (state.manche_no || 1) + " · Tour " + (state.turn || 1));
        playLog(next.log || [], function () {
          if (!next.me) { finish(next); return; }
          state = next;
          renderStatic();
          renderMoves();
          renderPanels();
          showHp(state.me.hp, state.me.max, state.opp.hp_pct);
          if (next.manche_over) {
            logAdd(el("p", { class: "sd-log-manche " + (next.manche_over === "me" ? "is-win" : "is-loss"),
                             text: next.manche_over === "me" ? "Manche gagnée !" : "Manche perdue." }));
          }
          setBusy(false);
        });
      })
      .catch(function () { setBusy(false); });
  }
  function finish(data) {
    var r = data.result || {};
    $("kz-moves").hidden = true;
    $("kz-end").hidden = false;
    var text = (r.won ? "Victoire " : "Défaite ") + (r.wins ? r.wins[0] + "–" + r.wins[1] : "") + " contre " + (r.opp || "") + ".";
    if (r.points) text += " +" + r.points + " point" + (r.points > 1 ? "s" : "") + ".";
    if (r.note) text += " " + r.note;
    $("kz-end-text").textContent = text;
    if (r.wins && state.bo) renderScore(r.wins);
    play(r.won ? "win" : "loss");
    var loser = r.won ? $("kz-opp-crest") : $("kz-me-crest");
    if (loser) loser.classList.add("is-down");
    $("kz-end").scrollIntoView({ behavior: still ? "auto" : "smooth", block: "center" });
  }

  // ----------------------------------------------------------------- Sons
  // Des sons courts synthétisés (Web Audio, pas de fichier), coupables et
  // retenus d'une visite à l'autre.
  var sound = true;
  try { sound = window.localStorage.getItem("kz-sound") !== "off"; } catch (e) { /* stockage indisponible */ }
  var audio = null;
  function ctx() {
    if (!audio) {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      audio = new AC();
    }
    if (audio.state === "suspended") audio.resume();
    return audio;
  }
  function tone(freq, start, dur, type, vol, to) {
    var a = ctx(); if (!a) return;
    var t = a.currentTime + start, o = a.createOscillator(), g = a.createGain();
    o.type = type || "square";
    o.frequency.setValueAtTime(freq, t);
    if (to) o.frequency.exponentialRampToValueAtTime(to, t + dur);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(vol || 0.08, t + 0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g); g.connect(a.destination);
    o.start(t); o.stop(t + dur + 0.02);
  }
  function noise(start, dur, vol, from, to) {
    var a = ctx(); if (!a) return;
    var t = a.currentTime + start, len = Math.floor(a.sampleRate * dur);
    var buf = a.createBuffer(1, len, a.sampleRate), data = buf.getChannelData(0);
    for (var i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
    var src = a.createBufferSource(), f = a.createBiquadFilter(), g = a.createGain();
    src.buffer = buf; f.type = "bandpass"; f.frequency.setValueAtTime(from, t);
    if (to) f.frequency.exponentialRampToValueAtTime(to, t + dur);
    g.gain.setValueAtTime(vol, t); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    src.connect(f); f.connect(g); g.connect(a.destination);
    src.start(t);
  }
  var SOUNDS = {
    hit: function () { noise(0, 0.12, 0.25, 900); tone(150, 0, 0.14, "sine", 0.18, 55); },
    crit: function () { SOUNDS.hit(); tone(1320, 0.04, 0.16, "triangle", 0.07); },
    super: function () { SOUNDS.hit(); tone(660, 0.05, 0.08, "square", 0.05); tone(990, 0.13, 0.12, "square", 0.05); },
    weak: function () { noise(0, 0.1, 0.12, 400); tone(110, 0, 0.12, "sine", 0.12, 70); },
    miss: function () { noise(0, 0.28, 0.12, 300, 3000); },
    status: function () { tone(520, 0, 0.09, "triangle", 0.06); tone(390, 0.09, 0.09, "triangle", 0.06); tone(520, 0.18, 0.12, "triangle", 0.06); },
    heal: function () { tone(660, 0, 0.1, "sine", 0.07); tone(880, 0.08, 0.1, "sine", 0.07); tone(1100, 0.16, 0.16, "sine", 0.07); },
    win: function () { [523, 659, 784, 1047].forEach(function (f, i) { tone(f, i * 0.11, i === 3 ? 0.4 : 0.12, "square", 0.06); }); },
    loss: function () { [392, 330, 262].forEach(function (f, i) { tone(f, i * 0.16, i === 2 ? 0.45 : 0.16, "triangle", 0.08); }); },
  };
  function play(name) { if (sound && SOUNDS[name]) { try { SOUNDS[name](); } catch (e) { /* audio indisponible */ } } }
  function soundFor(line) {
    if (line.event === "objet" || line.event === "soin") return line.heal ? "heal" : line.dmg ? "weak" : "status";
    if (line.status_move) return line.hit ? "status" : "miss";
    if (line.event) return line.dmg ? "weak" : "status";
    if (!line.hit) return "miss";
    if (line.inflict) return "status";
    if (line.crit) return "crit";
    return line.eff > 1 ? "super" : line.eff < 1 ? "weak" : "hit";
  }
  function renderSound() {
    var b = $("kz-sound");
    if (!b) return;
    b.setAttribute("aria-pressed", String(sound));
    b.textContent = sound ? "Son activé" : "Son coupé";
  }

  // ----------------------------------------------------------------- Confort
  function renderSpeed() {
    Array.prototype.forEach.call(document.querySelectorAll("[data-kz-speed]"), function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-kz-speed") === speed));
    });
  }
  document.addEventListener("click", function (e) {
    if (e.target.closest("#kz-sound")) {
      sound = !sound;
      try { window.localStorage.setItem("kz-sound", sound ? "on" : "off"); } catch (err) { /* stockage indisponible */ }
      renderSound();
      if (sound) play("heal");
      return;
    }
    var b = e.target.closest("[data-kz-speed]");
    if (b) {
      speed = b.getAttribute("data-kz-speed");
      try { window.localStorage.setItem("kz-speed", speed); } catch (err) { /* stockage indisponible */ }
      renderSpeed();
  renderSound();
      return;
    }
    if (flush && e.target.closest("#kz-arena, #kz-log")) skip();
  });
  document.addEventListener("keydown", function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    var tag = (e.target.tagName || "").toLowerCase();
    if (tag === "textarea" || tag === "input" || tag === "select" || document.querySelector("dialog[open]")) return;
    if (flush && (e.key === " " || e.key === "Escape")) { e.preventDefault(); skip(); return; }
    if (/^[1-4]$/.test(e.key)) {
      var b = document.querySelectorAll(".kz-move")[Number(e.key) - 1];
      if (b && !b.disabled && !$("kz-moves").hidden) { e.preventDefault(); b.click(); }
      return;
    }
    if (e.key === "Enter" && !$("kz-end").hidden && tag !== "button") {
      e.preventDefault();
      window.location.href = $("kz-end-next").href;
    }
  });
  renderSpeed();
  // La table des types, repliée derrière son icône : Échap ou un clic ailleurs la referme.
  var pop = $("kz-typechart-pop");
  if (pop) {
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && pop.open) { pop.open = false; pop.querySelector("summary").focus(); } });
    document.addEventListener("click", function (e) { if (pop.open && !pop.contains(e.target)) pop.open = false; });
  }

  if (state.me) {
    logHeading("Bo" + state.bo + " contre " + state.opp.name);
    renderTypeChart();
    renderPanels();
    renderStatic();
    showHp(state.me.hp, state.me.max, state.opp.hp_pct);
    renderMoves();
  } else {
    finish(state);
  }
})();

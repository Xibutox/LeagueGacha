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
  var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var STEP = still ? 900 : 1150;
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
  function statusBadges(node, list) {
    node.textContent = "";
    (list || []).forEach(function (s) {
      node.appendChild(el("span", { class: "kz-status", "data-effect": s.id, title: s.name + " : " + s.help, text: s.short }));
    });
  }

  // ----------------------------------------------------------------- Rendu
  function renderPanels() {
    var me = state.me, opp = state.opp;
    typeBadge($("kz-me-ptype"), me.type);
    $("kz-me-talent").textContent = me.talent;
    $("kz-me-talent-help").textContent = me.talent_help || "";
    var body = $("kz-me-sheet");
    body.textContent = "";
    me.sheet.forEach(function (r) {
      var who = el("td", {}, [el("b", { text: r.role }), el("br"), el("span", { class: "small", text: r.ign })]);
      var stat = el("td", { class: "small" }, [r.stat,
        r.item ? el("span", { class: "kz-panel-note", text: r.item }) : null,
        r.event ? el("span", { class: "kz-panel-note " + (r.event[1] < 0 ? "is-bad" : "is-good"), text: r.event[0] + " " + signed(r.event[1]) }) : null]);
      body.appendChild(el("tr", {}, [who, stat, el("td", { class: "num", text: String(r.level) }), el("td", { class: "num", text: String(r.value) })]));
    });
    typeBadge($("kz-opp-ptype"), opp.type);
    $("kz-opp-plevel").textContent = "~" + opp.level;
    var ob = $("kz-opp-sheet");
    ob.textContent = "";
    opp.roster.forEach(function (r) {
      var who = el("td", { class: "small" }, [r.ign, r.event ? el("span", { class: "kz-panel-note " + (r.event[1] < 0 ? "is-bad" : "is-good"), text: r.event[0] + " " + signed(r.event[1]) }) : null]);
      var row = el("tr", { class: "kz-mark-row" + markClass(r.mark) }, [el("td", {}, [el("b", { text: r.role })]), who,
        el("td", { class: "num" }, r.id ? [markButtons(r)] : [])]);
      ob.appendChild(row);
    });
    var rec = opp.record || [0, 0];
    $("kz-opp-record").textContent = rec[0] + rec[1] ? "Déjà affrontée : " + rec[0] + "–" + rec[1] + "." : "";
    var area = $("kz-team-note");
    area.value = opp.note || "";
    area.onchange = function () { saveNote({ team: opp.key, text: area.value }, function () { $("kz-note-saved").textContent = "Note enregistrée."; }); };
    $("kz-opp-items").textContent = opp.items ? opp.items + " objet" + (opp.items > 1 ? "s" : "") + " équipé" + (opp.items > 1 ? "s" : "") + "." : "Aucun objet.";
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
        box.closest("tr").className = "kz-mark-row" + markClass(r.mark);
      });
      box.appendChild(b);
    });
    return box;
  }
  function dots(n, total) { var s = ""; for (var i = 0; i < total; i++) s += i < n ? "●" : "○"; return s; }
  function renderScore(wins) {
    var need = Math.floor(state.bo / 2) + 1;
    $("kz-score").textContent = (state.round ? state.round.charAt(0).toUpperCase() + state.round.slice(1) + " · " : "") +
      "Bo" + state.bo + " — toi " + dots(wins[0], need) + "  " + dots(wins[1], need) + " adversaire";
  }
  function renderStatic() {
    if (!state.me) return;
    $("kz-me-name").textContent = state.me.name;
    typeBadge($("kz-me-type"), state.me.type);
    $("kz-me-level").textContent = "niv. " + state.me.level;
    $("kz-opp-name").textContent = state.opp.name;
    typeBadge($("kz-opp-type"), state.opp.type);
    $("kz-opp-level").textContent = "niv. ~" + state.opp.level;
    // Les événements du jour sont dans les fiches latérales.
    statusBadges($("kz-me-status"), state.me.status);
    statusBadges($("kz-opp-status"), state.opp.status);
    crest($("kz-me-crest"), state.me);
    crest($("kz-opp-crest"), state.opp);
    renderScore(state.wins);
  }
  function showHp(meHp, meMax, oppPct) {
    setHp($("kz-me-hp"), 100 * meHp / meMax);
    $("kz-me-hptext").textContent = meHp + " / " + meMax + " PV";
    $("kz-me-meter").setAttribute("aria-valuemax", meMax);
    $("kz-me-meter").setAttribute("aria-valuenow", meHp);
    setHp($("kz-opp-hp"), oppPct);
    $("kz-opp-meter").setAttribute("aria-valuenow", Math.round(oppPct));
  }
  function renderMoves() {
    var box = $("kz-moves");
    box.textContent = "";
    if (!state.me) return;
    state.me.moves.forEach(function (m, i) {
      var fx = m.effect ? effects[m.effect] : null;
      var b = el("button", { type: "button", class: "kz-move", "data-type": m.type }, [
        el("b", { text: m.name }),
        el("span", { class: "small", text: m.type + " · " + m.cat + (m.type === state.me.type ? " · STAB" : "") }),
        el("span", { class: "small", text: "Puissance " + m.power + " · précision " + m.acc + " %" }),
        fx ? el("span", { class: "kz-effect", "data-effect": m.effect, title: fx.help, text: fx.name + " " + m.chance + " %" }) : null,
      ]);
      b.addEventListener("click", function () { attack(i); });
      box.appendChild(b);
    });
  }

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
    }
    if (!line.hit) return who + " tente " + line.move + "… raté !";
    var extra = [];
    if (line.crit) extra.push("coup critique");
    if (line.eff > 1) extra.push("super efficace");
    if (line.eff < 1) extra.push("pas très efficace");
    var txt = who + " utilise " + line.move + " : " + line.dmg + " dégâts" + (extra.length ? " (" + extra.join(", ") + ")" : "") + ".";
    if (line.inflict) txt += " " + target + " " + INFLICT[line.inflict] + " !";
    return txt;
  }

  // ----------------------------------------------------------------- Animations
  function center(node) { var r = node.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }
  function charge(line) {
    if (still || !Element.prototype.animate) return;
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
    if (still || !Element.prototype.animate) return;
    var node = line.who === "me" ? $("kz-me-crest") : $("kz-opp-crest");
    var color = { poison: "#a27cf0", brulure: "#e5484d", paralysie: "#f0b429", sommeil: "#8892a6", gel: "#7cc8f0",
                  confusion: "#f08bd0", reveil: "#ffffff", degel: "#ffffff", fin_confusion: "#ffffff" }[line.event] || "#ffffff";
    node.animate([{ boxShadow: "0 0 0 0 " + color }, { boxShadow: "0 0 0 14px " + color + "00" }], { duration: 700 });
    if (line.dmg) node.animate([{ transform: "none" }, { transform: "rotate(-6deg)" }, { transform: "rotate(6deg)" }, { transform: "none" }], { duration: 400 });
  }

  function playLog(lines, done) {
    var log = $("kz-log");
    var i = 0;
    (function next() {
      if (i >= lines.length) { done(); return; }
      var line = lines[i];
      if (line.event) pulse(line); else charge(line);
      // Les PV bougent quand le coup arrive.
      setTimeout(function () {
        if (line.me_max) showHp(line.me_hp, line.me_max, line.opp_pct);
        var p = el("p", { text: describe(line), class: line.who === "me" ? "is-me" : "is-opp" });
        if (line.event || line.inflict) p.className += " is-effect";
        log.insertBefore(p, log.firstChild);
        while (log.children.length > 8) log.removeChild(log.lastChild);
      }, line.event || still ? 0 : 330);
      i += 1;
      setTimeout(next, STEP);
    })();
  }
  function setBusy(v) {
    busy = v;
    Array.prototype.forEach.call(document.querySelectorAll(".kz-move"), function (b) { b.disabled = v; });
  }
  function attack(i) {
    if (busy) return;
    setBusy(true);
    fetch(root.getAttribute("data-attack-url"), {
      method: "POST", body: new URLSearchParams({ move: String(i) }), credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, "Accept": "application/json" },
    }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, data: j }; }); })
      .then(function (res) {
        if (!res.ok) {
          $("kz-log").insertBefore(el("p", { text: res.data.error || "Erreur." }), $("kz-log").firstChild);
          setBusy(false);
          return;
        }
        var next = res.data;
        playLog(next.log || [], function () {
          if (!next.me) { finish(next); return; }
          state = next;
          renderStatic();
          showHp(state.me.hp, state.me.max, state.opp.hp_pct);
          if (next.manche_over) {
            $("kz-log").insertBefore(el("p", { class: "kz-manche", text: next.manche_over === "me" ? "Manche gagnée !" : "Manche perdue." }), $("kz-log").firstChild);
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
    var loser = r.won ? $("kz-opp-crest") : $("kz-me-crest");
    if (loser) loser.classList.add("is-down");
    $("kz-end").scrollIntoView({ behavior: still ? "auto" : "smooth", block: "center" });
  }

  if (state.me) {
    renderPanels();
    renderStatic();
    showHp(state.me.hp, state.me.max, state.opp.hp_pct);
    renderMoves();
  } else {
    finish(state);
  }
})();

// Kaizo : l'écran de combat. Le serveur résout chaque tour (cards/kaizo.py) ;
// ici on affiche les barres de vie, les attaques et le journal, une ligne à
// la fois pour laisser le temps de lire.
(function () {
  "use strict";
  var root = document.getElementById("kz-battle");
  if (!root) return;
  var state = JSON.parse(document.getElementById("kz-payload").textContent);
  var csrf = document.querySelector("input[name=csrfmiddlewaretoken]").value;
  var busy = false;
  var STEP = 900;
  function $(id) { return document.getElementById(id); }
  function el(tag, attrs, children) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") e.textContent = attrs[k]; else if (k === "class") e.className = attrs[k]; else e.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function typeBadge(node, type) { node.textContent = type; node.setAttribute("data-type", type); }
  function eventsText(events) {
    var parts = Object.keys(events || {}).map(function (r) { return r + " : " + events[r][0] + " (" + (events[r][1] > 0 ? "+" : "") + events[r][1] + " %)"; });
    return parts.join(" · ");
  }
  function setHp(bar, pct) {
    bar.style.width = Math.max(0, pct) + "%";
    bar.className = pct < 20 ? "is-low" : pct < 50 ? "is-mid" : "";
  }

  function renderStatic() {
    if (!state.me) return;
    $("kz-me-name").textContent = state.me.name;
    typeBadge($("kz-me-type"), state.me.type);
    $("kz-me-level").textContent = "niv. " + state.me.level + " · " + state.me.talent;
    $("kz-opp-name").textContent = state.opp.name;
    typeBadge($("kz-opp-type"), state.opp.type);
    $("kz-opp-level").textContent = "niv. ~" + state.opp.level;
    var info = [];
    if (state.opp.items) info.push(state.opp.items + " objet" + (state.opp.items > 1 ? "s" : ""));
    if (eventsText(state.opp.events)) info.push(eventsText(state.opp.events));
    $("kz-opp-info").textContent = info.join(" · ");
    $("kz-me-info").textContent = eventsText(state.me.events);
    var dots = function (n, total) { var s = ""; for (var i = 0; i < total; i++) s += i < n ? "●" : "○"; return s; };
    var need = Math.floor(state.bo / 2) + 1;
    $("kz-score").textContent = (state.round ? state.round.charAt(0).toUpperCase() + state.round.slice(1) + " · " : "") +
      "Bo" + state.bo + " — toi " + dots(state.wins[0], need) + "  " + dots(state.wins[1], need) + " adversaire";
  }
  function renderHp() {
    setHp($("kz-me-hp"), 100 * state.me.hp / state.me.max);
    $("kz-me-hptext").textContent = state.me.hp + " / " + state.me.max + " PV";
    $("kz-me-meter").setAttribute("aria-valuemax", state.me.max);
    $("kz-me-meter").setAttribute("aria-valuenow", state.me.hp);
    setHp($("kz-opp-hp"), state.opp.hp_pct);
    $("kz-opp-meter").setAttribute("aria-valuenow", Math.round(state.opp.hp_pct));
  }
  function renderMoves() {
    var box = $("kz-moves");
    box.textContent = "";
    if (!state.me) return;
    state.me.moves.forEach(function (m, i) {
      var b = el("button", { type: "button", class: "kz-move", "data-type": m.type }, [
        el("b", { text: m.name }),
        el("span", { class: "small", text: m.type + " · " + m.cat + (m.type === state.me.type ? " · STAB" : "") }),
        el("span", { class: "small", text: "Puissance " + m.power + " · précision " + m.acc + " %" }),
      ]);
      b.addEventListener("click", function () { attack(i); });
      box.appendChild(b);
    });
  }
  function describe(line) {
    var who = line.who === "me" ? "Ton équipe" : "L'adversaire";
    if (!line.hit) return who + " tente " + line.move + "… raté !";
    var txt = who + " utilise " + line.move + " : " + line.dmg + " dégâts";
    var extra = [];
    if (line.crit) extra.push("coup critique");
    if (line.eff > 1) extra.push("super efficace");
    if (line.eff < 1) extra.push("pas très efficace");
    return txt + (extra.length ? " (" + extra.join(", ") + ")" : "") + ".";
  }
  function playLog(lines, done) {
    var log = $("kz-log");
    var i = 0;
    (function next() {
      if (i >= lines.length) { done(); return; }
      var p = el("p", { text: describe(lines[i]), class: lines[i].who === "me" ? "is-me" : "is-opp" });
      log.insertBefore(p, log.firstChild);
      while (log.children.length > 8) log.removeChild(log.lastChild);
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
    var body = new URLSearchParams({ move: String(i) });
    fetch(root.getAttribute("data-attack-url"), {
      method: "POST", body: body, credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, "Accept": "application/json" },
    }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, data: j }; }); })
      .then(function (res) {
        if (!res.ok) { $("kz-log").insertBefore(el("p", { text: res.data.error || "Erreur." }), $("kz-log").firstChild); setBusy(false); return; }
        var next = res.data;
        var ended = !next.me;
        // Les PV bougent au fil du journal : on garde l'état précédent pendant la lecture.
        playLog(next.log || [], function () {
          if (ended) { finish(next); return; }
          state = next;
          renderStatic();
          renderHp();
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
    if (r.wins && state.bo) {
      var need = Math.floor(state.bo / 2) + 1, dots = function (n) { var s = ""; for (var i = 0; i < need; i++) s += i < n ? "●" : "○"; return s; };
      $("kz-score").textContent = "Bo" + state.bo + " — toi " + dots(r.wins[0]) + "  " + dots(r.wins[1]) + " adversaire";
    }
    $("kz-end").scrollIntoView({ behavior: "smooth", block: "center" });
    setHp($("kz-opp-hp"), r.won ? 0 : state.opp.hp_pct);
    if (!r.won) setHp($("kz-me-hp"), 0);
  }

  renderStatic();
  renderHp();
  renderMoves();
  if (!state.me) finish(state);
})();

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
})();

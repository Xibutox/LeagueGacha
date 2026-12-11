// Barre du haut sur téléphone : les onglets défilent, on amène l'onglet actif à l'écran.
(function () {
  "use strict";
  var tabs = document.querySelector(".tabs");
  var active = tabs && tabs.querySelector(".tab.is-active");
  if (!active || tabs.scrollWidth <= tabs.clientWidth) return;
  var offset = active.getBoundingClientRect().left - tabs.getBoundingClientRect().left + tabs.scrollLeft;
  tabs.scrollLeft = offset - (tabs.clientWidth - active.offsetWidth) / 2;
})();

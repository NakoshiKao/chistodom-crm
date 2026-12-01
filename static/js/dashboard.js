/* Подсказки на графиках дашборда: наведение мышью, фокус с клавиатуры, касание. */
(function () {
  "use strict";
  var tip = document.getElementById("chart-tip");
  if (!tip) return;

  function show(el) {
    var r = el.getBoundingClientRect();
    tip.textContent = el.dataset.tip;
    tip.style.left = (r.left + r.width / 2) + "px";
    tip.style.top = r.top + "px";
    tip.hidden = false;
  }
  function hide() { tip.hidden = true; }

  document.querySelectorAll("[data-tip]").forEach(function (el) {
    var target = el.classList.contains("vbar-slot") ? el.querySelector(".vbar") || el : el;
    el.addEventListener("mouseenter", function () { show(target); });
    el.addEventListener("mouseleave", hide);
    el.addEventListener("focus", function () { show(target); });
    el.addEventListener("blur", hide);
    el.addEventListener("touchstart", function () { show(target); }, { passive: true });
  });
  window.addEventListener("scroll", hide, { passive: true });
})();

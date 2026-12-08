/* Пожелание клиента: дата «по» не раньше даты «с». */
(function () {
  "use strict";
  document.querySelectorAll("[data-wish]").forEach(function (box) {
    var from = box.querySelector("[data-wish-from]");
    var to = box.querySelector("[data-wish-to]");
    if (!from || !to) return;
    from.addEventListener("change", function () {
      to.min = from.value || from.min || "";
      if (from.value && to.value && to.value < from.value) to.value = "";
    });
  });
})();

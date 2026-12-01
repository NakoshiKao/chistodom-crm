/* Календарь: клик по пустому месту в колонке мастера открывает окно назначения выезда
   с этим мастером и временем (шаг 30 минут). */
(function () {
  "use strict";
  var dialog = document.getElementById("assign-dialog");
  if (!dialog) return;
  var form = dialog.querySelector("form");

  document.querySelectorAll(".cal-col").forEach(function (col) {
    col.addEventListener("click", function (e) {
      if (e.target.closest(".cal-item")) return;
      var rect = col.getBoundingClientRect();
      var minutes = Math.max(0, Math.floor((e.clientY - rect.top) / 30) * 30);
      var total = parseInt(col.dataset.lo, 10) * 60 + minutes;
      var hh = String(Math.floor(total / 60)).padStart(2, "0");
      var mm = String(total % 60).padStart(2, "0");
      form.querySelector('[name="master_id"]').value = col.dataset.master;
      form.querySelector('[name="time"]').value = hh + ":" + mm;
      dialog.showModal();
    });
  });

  var leadSelect = form.querySelector("[data-lead-select]");
  leadSelect.addEventListener("change", function () {
    var opt = leadSelect.options[leadSelect.selectedIndex];
    if (opt && opt.dataset.duration) form.querySelector('[name="duration"]').value = opt.dataset.duration;
  });
})();

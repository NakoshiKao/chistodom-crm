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

/* Перенос выезда перетаскиванием.
   День: можно сменить мастера (колонку) и время (шаг 15 минут). Неделя: день и мастера, время остаётся.
   Мышь — тянуть сразу; палец — подержать полсекунды, потом тянуть (иначе это обычная прокрутка).
   Перед сохранением — подтверждение; пересечения проверяет сервер, при конфликте выезд остаётся на месте. */
(function () {
  "use strict";
  var items = document.querySelectorAll("[data-drag]");
  if (!items.length || !window.CRM) return;
  var t = CRM.t;
  var STEP = 15, HOLD_MS = 450, MOVE_PX = 6;
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  var drag = null, suppressClick = false;

  function pad(n) { return String(n).padStart(2, "0"); }
  function hm(total) { return pad(Math.floor(total / 60)) + ":" + pad(total % 60); }
  function toMin(text) { var p = text.split(":"); return parseInt(p[0], 10) * 60 + parseInt(p[1], 10); }
  function fmtDate(iso) { var p = iso.split("-"); return p[2] + "." + p[1] + "."; }

  function target(x, y) {
    var el = document.elementFromPoint(x, y);
    return el && el.closest(".cal-col, .week-cell");
  }

  function place(e) {
    var d = drag;
    d.ghost.style.left = (e.clientX - d.dx) + "px";
    d.ghost.style.top = (e.clientY - d.dy) + "px";
    var cell = target(e.clientX, e.clientY);
    if (d.cell && d.cell !== cell) d.cell.classList.remove("drop-target");
    d.cell = cell;
    if (!cell) { d.label.textContent = ""; return; }
    cell.classList.add("drop-target");
    var start = d.start;
    if (cell.classList.contains("cal-col")) {       // день: время по высоте, 1 px = 1 минута
      var top = e.clientY - d.dy - cell.getBoundingClientRect().top;
      start = parseInt(cell.dataset.lo, 10) * 60 + Math.round(top / STEP) * STEP;
      start = Math.max(0, Math.min(start, 24 * 60 - d.duration));
    }
    d.newStart = start;
    d.label.textContent = hm(start) + "–" + hm(start + d.duration) + " · " + cell.dataset.masterName;
    // прокрутка страницы, если тянем к краю экрана
    if (e.clientY < 50) window.scrollBy(0, -12);
    else if (e.clientY > window.innerHeight - 50) window.scrollBy(0, 12);
  }

  function begin(e) {
    var d = drag, rect = d.item.getBoundingClientRect();
    d.active = true;
    d.dx = d.x0 - rect.left;
    d.dy = d.y0 - rect.top;
    d.ghost = d.item.cloneNode(true);
    d.ghost.className += " drag-ghost";
    d.ghost.removeAttribute("href");
    d.ghost.style.width = rect.width + "px";
    d.ghost.style.height = rect.height + "px";
    d.label = document.createElement("span");
    d.label.className = "drag-label";
    d.ghost.appendChild(d.label);
    document.body.appendChild(d.ghost);
    d.item.classList.add("dragging");
    document.body.classList.add("cal-dragging");
    if (navigator.vibrate && d.touch) navigator.vibrate(15);
    place(e);
  }

  function finish(e, cancelled) {
    var d = drag;
    drag = null;
    clearTimeout(d.timer);
    if (!d.active) return;
    suppressClick = true;
    setTimeout(function () { suppressClick = false; }, 50);
    d.ghost.remove();
    d.item.classList.remove("dragging");
    document.body.classList.remove("cal-dragging");
    if (d.cell) d.cell.classList.remove("drop-target");
    if (cancelled || !d.cell) return;
    var master = d.cell.dataset.master, date = d.cell.dataset.date, start = d.newStart;
    if (master === d.item.dataset.master && date === d.item.dataset.date && start === d.start) return;
    var question = t("js.move_job_confirm", {
      id: d.item.dataset.id, name: d.item.dataset.name, date: fmtDate(date),
      time: hm(start) + "–" + hm(start + d.duration), master: d.cell.dataset.masterName
    });
    if (!window.confirm(question)) return;
    fetch("/leads/" + d.item.dataset.id + "/schedule", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify({ master_id: master, date: date, time: hm(start), duration: String(d.duration) })
    }).then(function (resp) {
      return resp.json().catch(function () { return { ok: false, message: t("js.network_error") }; });
    }, function () { return { ok: false, message: t("js.network_error") }; })
      .then(function (res) {
        if (res.ok) { location.reload(); return; }
        CRM.toast(res.message || t("js.network_error"), "error");
      });
  }

  items.forEach(function (item) {
    item.addEventListener("pointerdown", function (e) {
      if (e.button !== 0 || drag) return;
      drag = { item: item, x0: e.clientX, y0: e.clientY, active: false, touch: e.pointerType === "touch",
               start: toMin(item.dataset.start), duration: parseInt(item.dataset.duration, 10) || 60 };
      drag.newStart = drag.start;
      if (drag.touch) {
        drag.timer = setTimeout(function () { if (drag && !drag.active) begin({ clientX: drag.x0, clientY: drag.y0 }); }, HOLD_MS);
      }
    });
    item.addEventListener("contextmenu", function (e) { if (drag) e.preventDefault(); });
  });

  document.addEventListener("pointermove", function (e) {
    if (!drag) return;
    if (drag.active) { place(e); return; }
    var moved = Math.abs(e.clientX - drag.x0) + Math.abs(e.clientY - drag.y0) > MOVE_PX;
    if (!moved) return;
    if (drag.touch) { clearTimeout(drag.timer); drag = null; return; }   // палец сдвинулся раньше — это прокрутка
    begin(e);
  });
  // пока тянем пальцем, страница не должна прокручиваться
  document.addEventListener("touchmove", function (e) { if (drag && drag.active) e.preventDefault(); }, { passive: false });
  document.addEventListener("pointerup", function (e) { if (drag) finish(e, false); });
  document.addEventListener("pointercancel", function (e) { if (drag) finish(e, true); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && drag) finish(e, true); });
  document.addEventListener("click", function (e) {
    if (suppressClick) { e.preventDefault(); e.stopPropagation(); }
  }, true);
})();

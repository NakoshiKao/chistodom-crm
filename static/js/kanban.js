/* Канбан: перетаскивание карточек (нативный HTML5 Drag and Drop) и выпадающий список «Переместить»
   для телефонов, где перетаскивание пальцем неудобно. */
(function () {
  "use strict";
  var board = document.getElementById("board");
  if (!board) return;
  var CRM = window.CRM, t = CRM.t;
  var dialog = document.getElementById("move-dialog");
  var form = document.getElementById("move-form");
  var dragged = null;

  function card(id) { return board.querySelector('.kcard[data-id="' + id + '"]'); }

  function updateCounts() {
    board.querySelectorAll(".col").forEach(function (col) {
      var count = col.querySelector("[data-count]");
      var n = col.querySelectorAll(".kcard").length;
      if (count) count.textContent = n + (count.textContent.indexOf("+") >= 0 ? "+" : "");
    });
  }

  function placeCard(el, status) {
    var body = board.querySelector('.col-body[data-drop="' + status + '"]');
    if (!body) return;
    el.dataset.status = status;
    body.insertBefore(el, body.firstChild);
    var sel = el.querySelector("select[data-move]");
    if (sel) {
      sel.value = "";
      Array.prototype.forEach.call(sel.options, function (o) { o.hidden = o.value === status; });
    }
    if (status === "paid" && sel) sel.closest(".kcard-move").remove();
    // сигнал относился к прежнему статусу
    el.classList.remove("sig-warn", "sig-danger");
    var sig = el.querySelector(".kcard-sig");
    if (sig) sig.remove();
    updateCounts();
  }

  function openDialog(el, target, sections, message) {
    form.reset();
    form.dataset.id = el.dataset.id;
    form.dataset.to = target;
    dialog.querySelectorAll("[data-section]").forEach(function (fs) {
      var on = sections.indexOf(fs.dataset.section) >= 0;
      fs.hidden = !on;
      fs.querySelectorAll("input, select").forEach(function (i) { i.disabled = !on; });
    });
    var other = dialog.querySelector("[data-other]");
    if (other) other.hidden = true;
    document.getElementById("move-title").textContent = t("js.move_to", { status: t("status." + target) });
    document.getElementById("move-sub").textContent = "#" + el.dataset.id + " · " + el.querySelector(".kcard-title").textContent;
    var dur = form.querySelector('[name="duration"]');
    if (dur && el.dataset.duration) dur.value = el.dataset.duration;
    var amount = form.querySelector('[name="amount"]');
    if (amount && el.dataset.total) amount.value = el.dataset.total;
    var err = document.getElementById("move-error");
    err.hidden = !message;
    err.textContent = message || "";
    dialog.showModal();
  }

  function move(el, target, extra) {
    if (!el || el.dataset.status === target) return;
    if (target === "rejected" && !(extra && (extra.reason || extra.reason_preset))) {
      openDialog(el, target, ["reject"]);
      return;
    }
    var payload = Object.assign({ to: target }, extra || {});
    el.classList.add("busy");
    CRM.post("/leads/" + el.dataset.id + "/status", payload).then(function (res) {
      el.classList.remove("busy");
      if (res.ok) {
        dialog.close();
        if (extra && (extra.master_id || extra.amount)) { location.reload(); return; }
        placeCard(el, target);
        CRM.toast(t("js.moved", { status: t("status." + target) }));
        return;
      }
      if (res.code === "need_data") { openDialog(el, target, res.need || []); return; }
      if (dialog.open) {
        var err = document.getElementById("move-error");
        err.textContent = res.message; err.hidden = false;
      } else {
        CRM.toast(res.message || t("js.network_error"), "error");
      }
      var sel = el.querySelector("select[data-move]");
      if (sel) sel.value = "";
    }, function () { el.classList.remove("busy"); });
  }

  dialog.addEventListener("close", function () {
    board.querySelectorAll("select[data-move]").forEach(function (sel) { sel.value = ""; });
  });

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var data = {};
    new FormData(form).forEach(function (v, k) { data[k] = v; });
    var preset = data.reason_preset;
    if (form.dataset.to === "rejected") {
      if (!preset || (preset === "other" && !String(data.reason || "").trim())) {
        var err = document.getElementById("move-error");
        err.textContent = t("err.reason_required"); err.hidden = false;
        return;
      }
    }
    move(card(form.dataset.id), form.dataset.to, data);
  });

  // ----- перетаскивание -----
  board.addEventListener("dragstart", function (e) {
    var el = e.target.closest && e.target.closest(".kcard");
    if (!el) return;
    dragged = el;
    el.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", el.dataset.id);
  });
  board.addEventListener("dragend", function () {
    if (dragged) dragged.classList.remove("dragging");
    dragged = null;
    board.querySelectorAll(".drop-over").forEach(function (b) { b.classList.remove("drop-over"); });
  });
  board.addEventListener("dragover", function (e) {
    var body = e.target.closest && e.target.closest(".col-body");
    if (!body || !dragged) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    board.querySelectorAll(".drop-over").forEach(function (b) { if (b !== body) b.classList.remove("drop-over"); });
    body.classList.add("drop-over");
  });
  board.addEventListener("dragleave", function (e) {
    var body = e.target.closest && e.target.closest(".col-body");
    if (body && !body.contains(e.relatedTarget)) body.classList.remove("drop-over");
  });
  board.addEventListener("drop", function (e) {
    var body = e.target.closest && e.target.closest(".col-body");
    if (!body || !dragged) return;
    e.preventDefault();
    body.classList.remove("drop-over");
    move(dragged, body.dataset.drop);
  });

  // ----- нажатие в любом месте карточки открывает заявку -----
  // Кроме списка «Переместить» и ссылок; Ctrl/⌘ — в новой вкладке; выделение текста не считается нажатием.
  board.addEventListener("click", function (e) {
    var el = e.target.closest && e.target.closest(".kcard");
    if (!el || el.classList.contains("busy") || e.button !== 0) return;
    if (e.target.closest(".kcard-move, a, button, select, input, label")) return;
    var sel = window.getSelection && window.getSelection();
    if (sel && String(sel).length > 0 && el.contains(sel.anchorNode)) return;
    var link = el.querySelector(".kcard-title");
    if (!link) return;
    if (e.ctrlKey || e.metaKey || e.shiftKey) window.open(link.href, "_blank", "noopener");
    else window.location.href = link.href;
  });

  // ----- «→ Erledigt» на карточке с прошедшим выездом -----
  board.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-quick]");
    if (!btn) return;
    move(btn.closest(".kcard"), btn.dataset.quick);
  });

  // ----- список «Переместить» на карточке -----
  board.addEventListener("change", function (e) {
    var sel = e.target;
    if (!sel.matches("select[data-move]") || !sel.value) return;
    move(sel.closest(".kcard"), sel.value);
  });
})();

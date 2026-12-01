/* Карточка заявки: живой расчёт суммы по услугам. Новая заявка: подсказка, если телефон уже есть в базе.
   Окончательная сумма всегда считается на сервере — здесь только предпросмотр. */
(function () {
  "use strict";
  var CRM = window.CRM;

  // ----- услуги и сумма -----
  var linesBody = document.getElementById("lines");
  if (linesBody) {
    var tpl = document.getElementById("line-tpl");
    var form = document.getElementById("services-form");

    var round = function (x) { return Math.round(x + 1e-9); };

    function rowPrice(tr) {
      var sel = tr.querySelector('select[name="service_id"]');
      var opt = sel.options[sel.selectedIndex];
      // У сохранённой строки цена фиксирована, пока не сменили услугу
      if (tr.dataset.price && tr.dataset.service === sel.value) return parseInt(tr.dataset.price, 10);
      return parseInt(opt.dataset.price, 10) || 0;
    }

    function recalc() {
      var subtotal = 0;
      linesBody.querySelectorAll("tr").forEach(function (tr) {
        var sel = tr.querySelector('select[name="service_id"]');
        var price = rowPrice(tr);
        var qty = CRM.parseNumber(tr.querySelector(".qty").value);
        var sum = round(qty * price);
        subtotal += sum;
        tr.querySelector("[data-price-cell]").textContent = CRM.formatEur(price);
        tr.querySelector("[data-sum]").textContent = CRM.formatEur(sum);
        var unit = tr.querySelector("[data-unit]");
        if (unit) unit.textContent = sel.options[sel.selectedIndex].dataset.unit || "";
      });
      var pctInput = form.querySelector('[name="discount_pct"]');
      var pct = Math.min(100, Math.max(0, parseInt(pctInput.value, 10) || 0));
      var discount = round(subtotal * pct / 100);
      form.querySelector("[data-subtotal]").textContent = CRM.formatEur(subtotal);
      form.querySelector("[data-discount]").textContent = "−" + CRM.formatEur(discount);
      form.querySelector("[data-total]").textContent = CRM.formatEur(subtotal - discount);
    }

    form.addEventListener("input", recalc);
    form.addEventListener("change", recalc);
    linesBody.addEventListener("click", function (e) {
      if (e.target.closest("[data-remove]")) { e.target.closest("tr").remove(); recalc(); }
    });
    var add = document.getElementById("add-line");
    if (add) add.addEventListener("click", function () {
      linesBody.appendChild(tpl.content.cloneNode(true));
      recalc();
      var last = linesBody.querySelector("tr:last-child select");
      if (last) last.focus();
    });
  }

  // ----- новая заявка: клиент с таким телефоном уже есть? -----
  var phone = document.querySelector("input[data-lookup]");
  if (phone) {
    var hint = document.getElementById("lookup-hint");
    var timer;
    phone.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        if (phone.value.replace(/\D/g, "").length < 6) { hint.hidden = true; return; }
        fetch(phone.dataset.lookup + "?phone=" + encodeURIComponent(phone.value), { headers: { Accept: "application/json" } })
          .then(function (r) { return r.json(); })
          .then(function (res) {
            if (!res.found) { hint.hidden = true; return; }
            hint.textContent = "";
            hint.append(CRM.t("js.client_exists") + " ");
            var a = document.createElement("a");
            a.href = res.url; a.textContent = res.name; a.target = "_blank";
            hint.append(a);
            hint.hidden = false;
            var name = document.querySelector('input[name="name"]');
            if (name && !name.value) name.value = res.name;
          }).catch(function () {});
      }, 350);
    });
  }
})();

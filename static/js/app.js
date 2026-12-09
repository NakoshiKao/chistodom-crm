/* Общие функции: переводы, запросы с CSRF-токеном, всплывающие сообщения, подтверждения. */
(function () {
  "use strict";
  var i18nEl = document.getElementById("i18n");
  var TEXTS = i18nEl ? JSON.parse(i18nEl.textContent) : {};

  function t(key, vars) {
    var s = TEXTS[key] || key;
    if (vars) Object.keys(vars).forEach(function (k) { s = s.split("{" + k + "}").join(vars[k]); });
    return s;
  }

  var csrfMeta = document.querySelector('meta[name="csrf-token"]');

  function post(url, data) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-CSRFToken": csrfMeta ? csrfMeta.content : ""
      },
      body: JSON.stringify(data || {})
    }).then(function (resp) {
      if (resp.status === 401 || resp.redirected) { location.reload(); return Promise.reject(); }
      return resp.json().catch(function () { return { ok: false, message: t("js.network_error") }; })
        .then(function (body) { body.httpStatus = resp.status; return body; });
    }, function () { return { ok: false, message: t("js.network_error") }; });
  }

  var toastTimer;
  function toast(message, kind) {
    var el = document.getElementById("toast");
    if (!el) return;
    el.textContent = message;
    el.className = "toast" + (kind === "error" ? " error" : "");
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, kind === "error" ? 7000 : 3500);
  }

  function formatEur(cents) {
    return new Intl.NumberFormat(document.documentElement.lang === "ru" ? "ru-RU" : "de-DE",
      { style: "currency", currency: "EUR" }).format((cents || 0) / 100);
  }

  function parseNumber(text) {
    var s = String(text || "").replace(/[\s€]/g, "");
    if (s.indexOf(",") >= 0 && s.indexOf(".") >= 0) s = s.replace(/\./g, "").replace(",", ".");
    else s = s.replace(",", ".");
    var n = parseFloat(s);
    return isNaN(n) ? 0 : n;
  }

  // Кнопка «Скопировать»: data-copy="#id" — текст поля попадает в буфер обмена
  document.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-copy]");
    if (!btn) return;
    var src = document.querySelector(btn.dataset.copy);
    if (!src) return;
    var text = src.value !== undefined ? src.value : src.textContent;
    var done = function () { toast(t("js.copied")); };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, function () { src.select && src.select(); });
    } else if (src.select) {
      src.select();
      try { document.execCommand("copy"); done(); } catch (err) { /* остаётся выделенным — скопируют сами */ }
    }
  });

  // Подтверждение для форм с data-confirm
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (form.dataset && form.dataset.confirm && !window.confirm(form.dataset.confirm)) e.preventDefault();
  });

  // Ссылка «WhatsApp» с просьбой об отзыве: открывается как обычная ссылка, а CRM в фоне отмечает, что попросили
  document.addEventListener("click", function (e) {
    var link = e.target.closest && e.target.closest("a[data-review]");
    if (!link) return;
    fetch(link.dataset.review, {
      method: "POST", credentials: "same-origin", keepalive: true,
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-CSRFToken": csrfMeta ? csrfMeta.content : "" },
      body: JSON.stringify({ channel: "whatsapp" })
    }).then(function (resp) {
      return resp.json().catch(function () { return { ok: false }; });
    }, function () { return { ok: false, message: t("js.network_error") }; }).then(function (res) {
      if (!res.ok) { toast(res.message || t("js.network_error"), "error"); return; }
      setTimeout(function () { location.reload(); }, link.hasAttribute("data-reload-after") ? 1200 : 2500);
    });
  });

  // Поле «своя причина» отказа появляется, если выбрано «Другое»
  document.addEventListener("change", function (e) {
    var sel = e.target;
    if (sel.name !== "reason_preset") return;
    var scope = sel.closest("form, fieldset");
    var other = scope && scope.querySelector("[data-other]");
    if (other) {
      other.hidden = sel.value !== "other";
      var input = other.querySelector("input");
      if (input) input.required = sel.value === "other";
    }
  });

  // Автоотправка формы выбора даты
  document.querySelectorAll("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });

  // Закрытие диалогов кнопкой data-close
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-close]");
    if (btn) { var dlg = btn.closest("dialog"); if (dlg) dlg.close("cancel"); }
  });

  // PWA: service worker (нужен для установки на телефон) и кнопка «Установить приложение» в профиле
  if ("serviceWorker" in navigator && window.isSecureContext) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () {});
    });
  }
  function showAll(sel, on) { document.querySelectorAll(sel).forEach(function (el) { el.hidden = !on; }); }
  function markInstalled() {
    showAll("[data-pwa-install]", false); showAll("[data-pwa-ios]", false);
    showAll("[data-pwa-manual]", false); showAll("[data-pwa-installed]", true);
  }
  var standalone = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
  if (standalone) {
    markInstalled();
  } else if (/iphone|ipad|ipod/i.test(navigator.userAgent)) {
    showAll("[data-pwa-ios]", true); showAll("[data-pwa-manual]", false);
  }
  var installPrompt = null;
  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    installPrompt = e;
    showAll("[data-pwa-install]", true); showAll("[data-pwa-manual]", false);
  });
  document.querySelectorAll("[data-pwa-install] button").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (!installPrompt) return;
      installPrompt.prompt();
      installPrompt.userChoice.then(function (choice) {
        installPrompt = null;
        if (choice.outcome === "accepted") markInstalled(); else showAll("[data-pwa-install]", false);
      });
    });
  });
  window.addEventListener("appinstalled", markInstalled);

  window.CRM = { t: t, post: post, toast: toast, formatEur: formatEur, parseNumber: parseNumber };
})();

/* Тема оформления: «auto» (как в системе), «light», «dark». Выбор хранится на этом устройстве.
   Подключается в <head> без defer, чтобы страница сразу открывалась в нужных цветах. */
(function () {
  "use strict";
  var KEY = "chistodom-theme";
  var root = document.documentElement;
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function pref() {
    var value = null;
    try { value = localStorage.getItem(KEY); } catch (e) { /* приватный режим */ }
    return value === "light" || value === "dark" ? value : "auto";
  }

  function isDark() {
    var p = pref();
    return p === "dark" || (p === "auto" && !!mq && mq.matches);
  }

  function apply() {
    var dark = isDark();
    root.setAttribute("data-theme", dark ? "dark" : "light");
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", dark ? "#171c25" : "#2457d6");
    var radios = document.querySelectorAll('input[name="theme"]');
    for (var i = 0; i < radios.length; i++) radios[i].checked = radios[i].value === pref();
  }

  function set(value) {
    try {
      if (value === "auto") localStorage.removeItem(KEY); else localStorage.setItem(KEY, value);
    } catch (e) { /* без сохранения — только до перезагрузки */ }
    apply();
  }

  apply();
  if (mq) {
    if (mq.addEventListener) mq.addEventListener("change", apply);
    else if (mq.addListener) mq.addListener(apply);
  }
  // другая вкладка поменяла тему
  window.addEventListener("storage", function (e) { if (e.key === KEY) apply(); });

  document.addEventListener("DOMContentLoaded", function () {
    apply();
    document.addEventListener("click", function (e) {
      var btn = e.target.closest && e.target.closest("[data-theme-toggle]");
      if (btn) set(isDark() ? "light" : "dark");
    });
    document.addEventListener("change", function (e) {
      if (e.target.name === "theme") set(e.target.value);
    });
  });
})();

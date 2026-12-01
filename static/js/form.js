/* Публичная форма: предпросмотр фото, проверка количества и размера, высота iframe для сайта. */
(function () {
  "use strict";
  var form = document.querySelector(".public-form");
  var MAX_BYTES = 5 * 1024 * 1024;

  if (form) {
    var input = form.querySelector("[data-photos]");
    var preview = form.querySelector("[data-preview]");
    var error = form.querySelector("[data-photo-error]");
    var maxCount = parseInt(form.dataset.maxPhotos, 10) || 3;
    var lang = document.documentElement.lang;
    var msgs = {
      de: { count: "Bitte höchstens " + maxCount + " Fotos auswählen.", size: "Jedes Foto darf höchstens 5 MB groß sein." },
      ru: { count: "Можно выбрать не больше " + maxCount + " фото.", size: "Каждое фото — не больше 5 МБ." }
    }[lang === "ru" ? "ru" : "de"];

    input.addEventListener("change", function () {
      preview.innerHTML = "";
      error.hidden = true;
      var files = Array.prototype.slice.call(input.files || []);
      var problem = null;
      if (files.length > maxCount) problem = msgs.count;
      files.forEach(function (f) { if (f.size > MAX_BYTES) problem = msgs.size; });
      if (problem) {
        error.textContent = problem; error.hidden = false; input.value = "";
        resize();
        return;
      }
      files.forEach(function (f) {
        if (!/^image\/(jpeg|png|webp)$/.test(f.type)) return;   // HEIC браузер не покажет — просто загрузим
        var img = document.createElement("img");
        img.alt = f.name;
        img.src = URL.createObjectURL(f);
        img.onload = function () { URL.revokeObjectURL(img.src); resize(); };
        preview.appendChild(img);
      });
      resize();
    });

    form.addEventListener("submit", function () {
      var btn = form.querySelector('button[type="submit"]');
      setTimeout(function () { btn.disabled = true; }, 0);   // защита от двойного нажатия
    });
  }

  // Сообщаем родительской странице высоту формы, чтобы iframe не обрезался
  function resize() {
    if (window.parent === window) return;
    window.parent.postMessage({ chistodomHeight: document.documentElement.scrollHeight + 4 }, "*");
  }
  window.addEventListener("load", resize);
  window.addEventListener("resize", resize);
  resize();
})();

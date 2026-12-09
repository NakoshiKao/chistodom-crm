/* Фото «до / после». Телефон снимает 4000×3000 и 5–10 МБ: уменьшаем в браузере до 2000 px
   и отправляем по одному — так влезает в лимит и быстрее по мобильному интернету.
   Без JS работает обычная форма с кнопкой «Hochladen». */
(function () {
  "use strict";
  var MAX = 2000;

  function shrink(file) {
    if (!window.createImageBitmap || !/^image\/(jpeg|png|webp)$/.test(file.type)) return Promise.resolve(file);
    return createImageBitmap(file, { imageOrientation: "from-image" }).then(function (bmp) {
      var k = Math.min(1, MAX / Math.max(bmp.width, bmp.height));
      var c = document.createElement("canvas");
      c.width = Math.round(bmp.width * k);
      c.height = Math.round(bmp.height * k);
      c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
      if (bmp.close) bmp.close();
      return new Promise(function (resolve) {
        c.toBlob(function (blob) { resolve(blob && blob.size < file.size ? blob : file); }, "image/jpeg", 0.85);
      });
    }).catch(function () { return file; });
  }

  function send(form, blob, name) {
    var fd = new FormData();
    fd.append("csrf_token", form.querySelector("[name=csrf_token]").value);
    fd.append("kind", form.querySelector("[name=kind]").value);
    fd.append("photos", blob, name);
    return fetch(form.action, {
      method: "POST", body: fd, credentials: "same-origin", headers: { "Accept": "application/json" }
    }).then(function (resp) {
      return resp.json().catch(function () {
        return { ok: false, message: CRM.t(resp.status === 413 ? "js.photo_too_big" : "js.network_error") };
      });
    }, function () { return { ok: false, message: CRM.t("js.network_error") }; });
  }

  document.querySelectorAll("[data-photo-upload]").forEach(function (form) {
    var input = form.querySelector("input[type=file]");
    var status = form.querySelector(".jp-status");
    form.classList.add("js-ready");            // кнопка «Hochladen» не нужна: грузим сразу после выбора
    input.addEventListener("change", function () {
      var files = Array.prototype.slice.call(input.files || []);
      if (!files.length) return;
      form.classList.add("busy");
      input.disabled = true;
      var done = 0, failed = null, chain = Promise.resolve();
      files.forEach(function (file, i) {
        chain = chain.then(function () {
          if (failed) return null;
          status.textContent = CRM.t("js.photo_progress", { n: i + 1, total: files.length });
          return shrink(file)
            .then(function (blob) { return send(form, blob, (file.name || "foto").replace(/\.\w+$/, "") + ".jpg"); })
            .then(function (res) { if (res.ok) done++; else failed = res.message; });
        });
      });
      chain.then(function () {
        if (failed) {
          status.textContent = failed;
          CRM.toast(failed, "error");
        }
        if (done) {
          setTimeout(function () { location.hash = "photos"; location.reload(); }, failed ? 3000 : 0);
          return;
        }
        form.classList.remove("busy");
        input.disabled = false;
        input.value = "";
      });
    });
  });
})();

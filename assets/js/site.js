// Кнопки «Скопировать ответ» и ссылки-якоря на карточке. Без библиотек.

// Переход к форме отзыва: событие feedback/<slug> в GoatCounter (на любой странице).
document.querySelectorAll("[data-feedback]").forEach(function (a) {
  a.addEventListener("click", function () {
    if (window.goatcounter && window.goatcounter.count) {
      window.goatcounter.count({ path: "feedback/" + a.dataset.feedback, title: "Открыли форму отзыва", event: true });
    }
  });
});

(function () {
  var card = document.querySelector("article.card");
  if (!card) return;
  var url = card.dataset.url;
  var slug = card.dataset.slug;

  // Текст раздела: все блоки после заголовка до следующего заголовка того же уровня.
  function sectionText(h) {
    var parts = [];
    for (var el = h.nextElementSibling; el && !/^H[1-2]$/.test(el.tagName); el = el.nextElementSibling) {
      if (el.classList.contains("copy-bar")) continue;
      parts.push(el.innerText.trim());
    }
    return parts.join("\n\n");
  }

  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    var ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); } finally { document.body.removeChild(ta); }
    return Promise.resolve();
  }

  function count(path, title) {
    if (window.goatcounter && window.goatcounter.count) {
      window.goatcounter.count({ path: path, title: title, event: true });
    }
  }

  ["comment", "debate"].forEach(function (id) {
    var h = document.getElementById(id);
    if (!h) return;
    var bar = document.createElement("div");
    bar.className = "copy-bar";
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "copy-btn";
    btn.textContent = "Скопировать ответ";
    btn.addEventListener("click", function () {
      var text = sectionText(h) + "\n\nИсточники и подробности: " + url + "#" + id;
      copy(text).then(function () {
        btn.textContent = "Скопировано ✓";
        setTimeout(function () { btn.textContent = "Скопировать ответ"; }, 2000);
      });
      count("copy/" + slug + "/" + id, "Скопировали ответ (" + id + ")");
    });
    bar.appendChild(btn);
    // ставим кнопку в конец раздела
    var last = h;
    for (var el = h.nextElementSibling; el && !/^H[1-2]$/.test(el.tagName); el = el.nextElementSibling) last = el;
    last.insertAdjacentElement("afterend", bar);
  });

  // Ссылка «#» у каждого заголовка с якорем: можно поделиться конкретным ответом.
  card.querySelectorAll("h1[id], h2[id], h3[id]").forEach(function (h) {
    var a = document.createElement("a");
    a.className = "anchor";
    a.href = "#" + h.id;
    a.setAttribute("aria-label", "Ссылка на этот раздел");
    a.textContent = "#";
    a.addEventListener("click", function () { count("anchor/" + slug + "/" + h.id, "Ссылка на раздел"); });
    h.appendChild(a);
  });
})();

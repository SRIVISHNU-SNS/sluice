/* Sluice landing page — tiny, dependency-free interactions. */
(function () {
  "use strict";

  var doc = document;
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- Copy the install command ---------- */
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      var area = doc.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      doc.body.appendChild(area);
      area.select();
      try {
        doc.execCommand("copy") ? resolve() : reject(new Error("copy failed"));
      } catch (err) {
        reject(err);
      } finally {
        doc.body.removeChild(area);
      }
    });
  }

  Array.prototype.forEach.call(doc.querySelectorAll("[data-copy]"), function (button) {
    button.addEventListener("click", function () {
      var target = doc.querySelector(button.getAttribute("data-copy"));
      if (!target) return;
      var wrap = button.closest(".install");
      var label = button.querySelector(".copy-label");
      copyText(target.textContent.trim()).then(function () {
        if (wrap) wrap.classList.add("copied");
        if (label) label.textContent = "Copied";
        window.setTimeout(function () {
          if (wrap) wrap.classList.remove("copied");
          if (label) label.textContent = "Copy";
        }, 1600);
      }).catch(function () {
        // Clipboard API and execCommand unavailable: select the command so it can be copied by hand.
        try {
          var range = doc.createRange();
          range.selectNodeContents(target);
          var selection = window.getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
        } catch (err) { /* nothing else to do */ }
        if (label) {
          label.textContent = "Selected";
          window.setTimeout(function () { label.textContent = "Copy"; }, 2000);
        }
      });
    });
  });

  /* ---------- Interface tabs (list + code panels) ---------- */
  var tabs = Array.prototype.slice.call(doc.querySelectorAll('[role="tab"][data-tab]'));
  var panels = Array.prototype.slice.call(doc.querySelectorAll("[data-panel]"));

  function selectTab(name, focus) {
    tabs.forEach(function (tab) {
      var active = tab.getAttribute("data-tab") === name;
      tab.setAttribute("aria-selected", active ? "true" : "false");
      tab.tabIndex = active ? 0 : -1;
      if (active && focus) tab.focus();
    });
    panels.forEach(function (panel) {
      panel.hidden = panel.getAttribute("data-panel") !== name;
    });
  }

  tabs.forEach(function (tab, index) {
    tab.addEventListener("click", function () {
      selectTab(tab.getAttribute("data-tab"), false);
    });
    tab.addEventListener("keydown", function (event) {
      var next = null;
      if (event.key === "ArrowDown" || event.key === "ArrowRight") next = (index + 1) % tabs.length;
      if (event.key === "ArrowUp" || event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
      if (event.key === "Home") next = 0;
      if (event.key === "End") next = tabs.length - 1;
      if (next === null) return;
      event.preventDefault();
      selectTab(tabs[next].getAttribute("data-tab"), true);
    });
  });

  /* ---------- Sticky nav hairline after scroll ---------- */
  var nav = doc.querySelector(".nav");
  if (nav) {
    var onScroll = function () {
      nav.classList.toggle("scrolled", window.scrollY > 8);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  /* ---------- Reveal on scroll, with a small stagger inside grids ---------- */
  var revealItems = Array.prototype.slice.call(doc.querySelectorAll(".reveal"));
  if (!reduceMotion && "IntersectionObserver" in window) {
    ["grid-cards", "stats", "footer-cols"].forEach(function (cls) {
      var host = doc.querySelector("." + cls);
      if (!host) return;
      Array.prototype.forEach.call(host.children, function (child, i) {
        if (child.classList.contains("reveal")) child.style.transitionDelay = (i * 55) + "ms";
      });
    });
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("in");
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12, rootMargin: "0px 0px -6% 0px" });
    revealItems.forEach(function (item) { observer.observe(item); });
  } else {
    revealItems.forEach(function (item) { item.classList.add("in"); });
  }
})();

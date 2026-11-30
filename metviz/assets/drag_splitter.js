/*
 * Column drag-splitter for the TSP multi-station and TRJ layouts.
 *
 * Looks for DOM elements with class "pn-col-splitter", then uses
 * previousElementSibling / nextElementSibling to find the left and right
 * panels.  Uses setProperty(..., 'important') so Bokeh's shadow-DOM
 * stylesheet (:host { flex: ... }) cannot override the user's drag position.
 *
 * Uses MutationObserver so it still wires handles that Panel renders after the
 * initial page load (ipywidgets / ipyleaflet maps are deferred).
 */
(function () {
  "use strict";

  function wire() {
    document.querySelectorAll(".pn-col-splitter").forEach(function (h) {
      if (h._splitterWired) return;
      h._splitterWired = true;

      h.addEventListener("mousedown", function (e) {
        e.preventDefault();

        var L = h.previousElementSibling;
        var R = h.nextElementSibling;
        if (!L || !R) return;

        // Walk up to find a parent with a usable width (the flex/grid row).
        var container = h.parentElement;
        var W = 0;
        for (var d = 0; d < 10 && container; d++) {
          W = container.getBoundingClientRect().width;
          if (W > 10) break;
          container = container.parentElement;
        }
        if (!W) return;

        var splitterW = h.getBoundingClientRect().width || 6;
        var usable = W - splitterW;
        var startX = e.clientX;
        var startLW = L.getBoundingClientRect().width;

        h.style.background = "#779";

        function doDrag(ev) {
          var newLW = startLW + ev.clientX - startX;
          var pct = (newLW / usable) * 100;
          pct = Math.min(80, Math.max(20, pct));
          var rPct = ((usable - newLW) / usable) * 100;
          rPct = Math.min(80, Math.max(20, rPct));
          // setProperty with 'important' beats Bokeh's shadow-DOM :host rules.
          L.style.setProperty("flex", "0 0 " + pct + "%", "important");
          L.style.setProperty("min-width", "0", "important");
          R.style.setProperty("flex", "0 0 " + rPct + "%", "important");
          R.style.setProperty("min-width", "0", "important");
        }

        function stopDrag() {
          document.removeEventListener("mousemove", doDrag);
          document.removeEventListener("mouseup", stopDrag);
          h.style.background = "#d0d0d0";
        }

        document.addEventListener("mousemove", doDrag);
        document.addEventListener("mouseup", stopDrag);
      });

      h.addEventListener("mouseenter", function () {
        h.style.background = "#9ab";
      });
      h.addEventListener("mouseleave", function (ev) {
        if (!ev.buttons) h.style.background = "#d0d0d0";
      });
    });
  }

  // Wire immediately, then again after a delay for deferred Panel/ipywidget renders.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      wire();
      setTimeout(wire, 800);
    });
  } else {
    wire();
    setTimeout(wire, 800);
  }

  // Also wire any splitter added after the initial render.
  var obs = new MutationObserver(function (mutations) {
    if (mutations.some(function (m) { return m.addedNodes.length > 0; })) {
      wire();
    }
  });
  obs.observe(document.documentElement, { childList: true, subtree: true });
})();

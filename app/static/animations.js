/* Canvas Pulse — Lottie wiring (self-hosted, no CDN).
 *
 * - Hero sunrise: #hero-anim loads animations/sunrise.json (loop).
 * - Done check: window.__cpCheckAnim(box) plays animations/check.json
 *   once in the card, then submits the form. Falls back to plain submit.
 * - Loading overlay: window.__cpShowLoading() plays
 *   animations/loading.json in #loading-anim while the server builds
 *   the briefing.
 *
 * Everything is guarded: if the player or a file fails, the page
 * still works — animations are decoration, never the flow.
 */
(function () {
  function init() {
    if (!window.lottie) return;
    var hero = document.getElementById("hero-anim");
    if (hero) {
      try {
        window.lottie.loadAnimation({
          container: hero, renderer: "svg", loop: true, autoplay: true,
          path: "/static/animations/sunrise.json"
        });
      } catch (e) {}
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }

  var loadingAnim = null;
  window.__cpShowLoading = function () {
    var box = document.getElementById("loading-anim");
    if (!box || !window.lottie) return;
    if (loadingAnim) { loadingAnim.play(); return; }
    try {
      loadingAnim = window.lottie.loadAnimation({
        container: box, renderer: "svg", loop: true, autoplay: true,
        path: "/static/animations/loading.json"
      });
    } catch (e) {}
  };

  window.__cpCheckAnim = function (box) {
    var form = box.form;
    var done = false;
    function submit() {
      if (!done) { done = true; form.submit(); }
    }
    if (!box.checked) { submit(); return; } // unchecking: immediate
    var card = box.closest ? box.closest(".item-card") : null;
    var slot = card ? card.querySelector(".check-anim") : null;
    if (!window.lottie || !slot) { submit(); return; }
    box.style.display = "none";
    slot.hidden = false;
    try {
      var anim = window.lottie.loadAnimation({
        container: slot, renderer: "svg", loop: false, autoplay: true,
        path: "/static/animations/check.json"
      });
      anim.addEventListener("complete", submit);
    } catch (e) { submit(); return; }
    setTimeout(submit, 1500); // safety: never hang the toggle
  };
})();

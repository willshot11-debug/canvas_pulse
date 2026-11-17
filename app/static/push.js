/* Canvas Pulse — morning notification opt-in (v10).
 *
 * The service worker (sw.js) already displays pushes; this wires the
 * subscribe button on the briefing page to the server:
 *   GET  /vapid-public-key   -> the VAPID public key (or 503: push off)
 *   POST /push/subscribe     -> store this browser's subscription
 *   POST /push/unsubscribe   -> forget this browser's subscription
 *
 * Fully guarded: no service worker / PushManager support, no VAPID
 * keys configured, or any error -> the card stays hidden and the
 * page works exactly as before. Nothing here is required to read
 * the briefing.
 */
(function () {
  function urlB64ToUint8Array(b64) {
    var padding = '='.repeat((4 - (b64.length % 4)) % 4);
    var b64url = (b64 + padding).replace(/-/g, '+').replace(/_/g, '/');
    var raw = window.atob(b64url);
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  function setStatus(msg) {
    var el = document.getElementById('push-status');
    if (el) el.textContent = msg;
  }

  function setToggle(enabled, busy) {
    var btn = document.getElementById('push-toggle');
    if (!btn) return;
    btn.disabled = !!busy;
    btn.textContent = busy
      ? 'Working…'
      : (enabled ? 'Turn off morning notifications' : 'Turn on morning notifications');
    btn.setAttribute('aria-pressed', enabled ? 'true' : 'false');
  }

  document.addEventListener('DOMContentLoaded', function () {
    var card = document.getElementById('push-card');
    if (!card) return;
    if (!('serviceWorker' in navigator) || !('PushManager' in window)) return;

    var registration = null;
    var subscription = null;

    function refreshUI() {
      var on = !!subscription;
      setToggle(on, false);
      setStatus(on
        ? 'On — your morning report line arrives as a notification.'
        : 'Off — turn it on and your #1 task lands on your lock screen each morning.');
    }

    function postJSON(path, data) {
      return fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data || {}),
      });
    }

    function enable() {
      setToggle(false, true);
      setStatus('Asking your browser for permission…');
      fetch('/vapid-public-key').then(function (resp) {
        if (!resp.ok) throw new Error('push not configured');
        return resp.json();
      }).then(function (cfg) {
        return registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlB64ToUint8Array(cfg.public_key),
        });
      }).then(function (sub) {
        subscription = sub;
        return postJSON('/push/subscribe', sub.toJSON());
      }).then(function (resp) {
        if (!resp.ok) throw new Error('subscribe failed');
        refreshUI();
      }).catch(function () {
        subscription = null;
        refreshUI();
        setStatus('Couldn\u2019t turn notifications on — check browser permission and try again.');
      });
    }

    function disable() {
      setToggle(true, true);
      var endpoint = subscription ? subscription.endpoint : '';
      var done = subscription
        ? subscription.unsubscribe().catch(function () {})
        : Promise.resolve();
      done.then(function () {
        return postJSON('/push/unsubscribe', { endpoint: endpoint });
      }).then(function () {
        subscription = null;
        refreshUI();
      }).catch(function () {
        subscription = null;
        refreshUI();
      });
    }

    navigator.serviceWorker.ready.then(function (reg) {
      registration = reg;
      return reg.pushManager.getSubscription();
    }).then(function (sub) {
      subscription = sub;
      // Only show the card once we know push can work here.
      card.hidden = false;
      refreshUI();
    }).catch(function () {
      // Push unavailable in this browser: card stays hidden.
    });

    document.getElementById('push-toggle').addEventListener('click', function () {
      if (subscription) disable();
      else enable();
    });
  });
})();

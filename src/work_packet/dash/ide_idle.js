// Web VS Code in a scheduler job: tell the board this tab is still open, so an
// IDE whose tabs are gone gives its job back (docs/ide-idle-plan.md). Every 30 s
// it posts to /ide/<key>/__wpk/active; nothing about what you do is sent. A
// background tab still beats (browsers slow its timers to once a minute at most);
// a closed tab, a computer asleep or off the network does not. Coming back to
// the front or online beats at once.
(function () {
  "use strict";
  var m = /^\/ide\/([0-9a-f]{12})\//.exec(location.pathname);
  if (!m) {
    return;
  }
  var url = "/ide/" + m[1] + "/__wpk/active";

  function send() {
    try {
      fetch(url, {method: "POST", keepalive: true}).catch(function () {});
    } catch (e) { /* the board is away: the next beat tries again */ }
  }

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") {
      send();
    }
  });
  window.addEventListener("online", send);
  send();
  setInterval(send, 30000);
})();

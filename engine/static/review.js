// The review (engine/review.py): "At this moment" puts the player's time in the
// note's field, and a note's time seeks the player. The listeners sit on the
// document, so the notes section office.js puts back in place keeps them.
// Without script the field is typed by hand and the button stays hidden.
//
// A recording going out in parts (engine/parts.py) has a player to a part and
// one to each join between parts, none of them the note's player. Their
// captions start on for the same reason, and a join's player is held to its
// stretch of the part (data-from, data-to, in seconds): it starts there, stops
// at the end of it, and starts there again. The address carries the same
// stretch as a media fragment, which is all there is without script.
(function () {
  "use strict";
  var players = document.querySelectorAll("video.episode:not([data-episode])");
  Array.prototype.forEach.call(players, function (video) {
    var caps = video.querySelector("track[kind=captions]");
    if (caps && caps.track && caps.track.mode !== "showing") caps.track.mode = "showing";
    if (!video.hasAttribute("data-from")) return;
    var from = +video.getAttribute("data-from"), to = +video.getAttribute("data-to");
    if (!(to > from)) return;
    video.addEventListener("play", function () {
      if (video.currentTime < from - 1 || video.currentTime >= to - 0.3) video.currentTime = from;
    });
    video.addEventListener("timeupdate", function () {
      if (!video.paused && video.currentTime >= to) video.pause();
    });
  });
})();

(function () {
  "use strict";
  var video = document.querySelector("video[data-episode]");
  if (!video) return;

  // The captions are a track marked default, which WebKit leaves off unless the
  // viewer's own settings ask for captions; a review is of the captions too, so
  // they start on. Once, at load: turned off in the player, they stay off.
  var caps = video.querySelector("track[kind=captions]");
  if (caps && caps.track && caps.track.mode !== "showing") caps.track.mode = "showing";

  function mmss(t) {
    t = Math.round(t);
    var h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, s = t % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0");
  }

  function reveal() {
    var here = document.querySelector("form[data-note] [data-here]");
    if (here) here.hidden = false;
  }
  reveal();
  document.addEventListener("office:swap", reveal);

  document.addEventListener("click", function (e) {
    var here = e.target.closest ? e.target.closest("form[data-note] [data-here]") : null;
    if (here) {
      var form = here.closest("form");
      var at = form.querySelector("[name=at]");
      at.value = mmss(video.currentTime);
      if (!video.paused) video.pause();
      var text = form.querySelector("textarea");
      if (text) text.focus();
      return;
    }
    var a = e.target.closest ? e.target.closest("a[data-t]") : null;
    if (!a) return;
    e.preventDefault();
    video.currentTime = +a.getAttribute("data-t");
    video.scrollIntoView({ block: "center", behavior: "smooth" });
    var p = video.play();
    if (p && p.catch) p.catch(function () {});
  });
})();

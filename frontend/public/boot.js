// Startup guard, written in plain old JavaScript so it runs in any browser. If the app hasn't started after
// a while (blocked or unsupported script, network trouble), explain it instead of leaving the screen empty.
// Loaded as a separate file because the Content-Security-Policy forbids inline scripts.
(function () {
  function fail(reason) {
    if (window.__jobradarStarted) return;
    var box = document.getElementById("boot");
    if (!box) return;
    box.innerHTML = "";
    var title = document.createElement("p");
    title.textContent = "JobRadar couldn't start in this browser.";
    title.style.fontWeight = "600";
    var why = document.createElement("p");
    why.textContent = reason;
    why.style.fontSize = "14px";
    var btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "Reload";
    btn.style.cssText = "margin:12px 0;padding:6px 14px;border-radius:8px;border:1px solid #94a3b8;background:#fff;cursor:pointer";
    btn.addEventListener("click", function () { location.reload(); });
    var tip = document.createElement("p");
    tip.textContent = "If this keeps happening, update your browser or try another one (Chrome, Edge, Safari or Firefox).";
    tip.style.fontSize = "13px";
    box.appendChild(title);
    box.appendChild(why);
    box.appendChild(btn);
    box.appendChild(tip);
  }
  window.addEventListener("error", function (e) {
    var t = e && e.target;
    if (t && (t.tagName === "SCRIPT" || t.tagName === "LINK")) fail("A file failed to load. Check your connection.");
  }, true);
  setTimeout(function () { fail("It is taking too long to load."); }, 15000);
})();

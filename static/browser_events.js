// ===== Browser activity detection (tab switch, window focus loss, fullscreen exit) =====
// IDEA (plain words): the browser tells us when the exam page is hidden or loses focus.
// We note WHEN the student left. When they come back, we know HOW LONG they were away
// and send ONE event to the server.

window.examActive = false;          // app.js sets this to true while an exam is running

function sendBrowserEvent(type, startedAtMs) {
  if (!window.examActive) return;                       // only count during an exam
  const seconds = (Date.now() - startedAtMs) / 1000;
  fetch('/api/browser-event', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ event_type: type, duration_seconds: seconds })
  });
}

// ---- 1. Tab switch / window focus loss ----
let leftAt = null;                  // time the student left (null = they are here)
let wasHidden = false;              // true if the whole tab became hidden

function studentLeft() {
  if (leftAt === null) leftAt = Date.now();
}
function studentBack() {
  if (leftAt === null) return;
  // hidden tab = TAB_SWITCH.  Only lost focus (e.g. clicked another window) = WINDOW_FOCUS_LOSS
  sendBrowserEvent(wasHidden ? 'TAB_SWITCH' : 'WINDOW_FOCUS_LOSS', leftAt);
  leftAt = null;
  wasHidden = false;
}

// fires when the tab is hidden/shown (switching tabs, minimising)
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { wasHidden = true; studentLeft(); }
  else studentBack();
});
// fires when the window loses/gets focus (Alt+Tab, clicking another app)
window.addEventListener('blur', studentLeft);
window.addEventListener('focus', () => { if (!document.hidden) studentBack(); });

// ---- 2. Fullscreen exit ----
let fullscreenWanted = false;       // becomes true once the student entered fullscreen
let leftFullscreenAt = null;

function enterFullscreen() {
  document.documentElement.requestFullscreen();
  fullscreenWanted = true;
}
document.addEventListener('fullscreenchange', () => {
  if (document.fullscreenElement) {                      // went (back) into fullscreen
    if (leftFullscreenAt !== null) sendBrowserEvent('FULLSCREEN_EXIT', leftFullscreenAt);
    leftFullscreenAt = null;
  } else if (fullscreenWanted && window.examActive) {    // left fullscreen during the exam
    leftFullscreenAt = Date.now();
  }
});

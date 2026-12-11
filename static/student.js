// ===== Student page: only two buttons, Begin and Submit =====
// browser_events.js (loaded before this file) does the real watching: tab switch, focus loss, fullscreen exit.
// It only records while window.examActive is true, so THIS file switches that on and off.
const $ = id => document.getElementById(id);

$('btnBegin').onclick = async () => {
  enterFullscreen();                                           // defined in browser_events.js
  const res = await fetch('/api/start', { method: 'POST' });
  const d = await res.json();
  if (!d.ok) { $('msg').textContent = 'Could not start the exam. Please tell your proctor.'; return; }
  window.examActive = true;                                    // start watching
  $('intro').hidden = true;
  $('paper').hidden = false;
};

$('btnSubmit').onclick = async () => {
  window.examActive = false;                                   // stop watching FIRST, so leaving fullscreen is not flagged
  await fetch('/api/stop', { method: 'POST' });
  if (document.fullscreenElement) document.exitFullscreen();
  $('paper').hidden = true;
  $('done').hidden = false;
};

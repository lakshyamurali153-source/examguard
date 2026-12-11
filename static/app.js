// ===== Dashboard logic. Pattern used everywhere: ask the server (fetch) -> draw the result =====
const $ = id => document.getElementById(id);
const TYPES = ['FACE_MISSING', 'MULTIPLE_FACES', 'LOOKING_AWAY', 'PHONE_DETECTED',
               'TAB_SWITCH', 'WINDOW_FOCUS_LOSS', 'FULLSCREEN_EXIT'];
const pretty = t => t.replaceAll('_', ' ');
const esc = s => String(s ?? '').replace(/[&<>"']/g,
  c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const getJSON = async (url, options) => (await fetch(url, options)).json();

let currentView = 'live';
let allEvents = [];

// ---------- tabs (views) ----------
function showView(name) {
  currentView = name;
  document.querySelectorAll('.view').forEach(v => v.hidden = (v.id !== 'view-' + name));
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.view === name));
  refreshData();
}
document.querySelectorAll('.tab').forEach(b => b.onclick = () => showView(b.dataset.view));

// ---------- buttons ----------
$('btnStop').onclick = async () => {
  await getJSON('/api/stop', { method: 'POST' });
  await loadSessions();
};
$('btnCal').onclick = () => getJSON('/api/recalibrate', { method: 'POST' });
$('btnCsv').onclick = () => { if ($('session').value) location.href = '/api/export/' + $('session').value; };
$('session').onchange = refreshData;
// admin only: the button exists only for admins, and the server checks the role again
if ($('btnDelete')) $('btnDelete').onclick = async () => {
  const sid = $('session').value;
  if (!sid || !confirm('Delete session ' + sid + '? It will be hidden and the delete is written to the audit log.')) return;
  await getJSON('/api/session/' + sid, { method: 'DELETE' });
  $('session').innerHTML = '';
  await loadSessions();
};
$('fType').onchange = $('fStatus').onchange = renderHistory;

TYPES.forEach(t => $('fType').insertAdjacentHTML('beforeend', `<option value="${t}">${pretty(t)}</option>`));

// ---------- sessions dropdown ----------
async function loadSessions(select) {
  const list = await getJSON('/api/sessions');
  const keep = select || $('session').value || (list[0] && list[0].session_id);
  $('session').innerHTML = list.map(s =>
    `<option value="${esc(s.session_id)}">${esc(s.session_id)} (${esc(s.status)})</option>`).join('');
  if (keep) $('session').value = keep;
  refreshData();
}

// ---------- status chips + active alerts (every 1 s) ----------
async function refreshLive() {
  try {
    const d = await getJSON('/api/live');
    const chip = (id, text, ok) => { $(id).textContent = text; $(id).classList.toggle('ok', ok); };
    chip('chipMon', d.running ? 'MONITORING' : 'STOPPED', d.running);
    chip('chipDb', d.mysql ? 'MySQL connected' : 'MySQL down', d.mysql);
    chip('chipKafka', d.kafka.connected ? 'Kafka connected' : 'Kafka off (direct mode)', d.kafka.connected);
    $('calib').textContent = d.calibrating ? 'Calibrating: look straight at the screen for 3 seconds...' : '';
    $('camErr').textContent = d.camera_error || '';
    $('active').innerHTML = d.alerts.length
      ? d.alerts.map(a => `<div class="alert"><span>${pretty(a.event_type)}</span><span>${a.since_seconds}s</span></div>`).join('')
      : 'No active alerts';
    $('pipe').textContent = `Kafka sent: ${d.kafka.sent} | processed: ${d.kafka.processed} | faces in view: ${d.faces}`;
  } catch (e) { console.error(e); }
}

// ---------- events (every 3 s) ----------
async function refreshData() {
  const sid = $('session').value;
  allEvents = sid ? await getJSON('/api/events?session_id=' + sid) : [];   // no session -> empty screen
  renderCards(); renderFeed(); renderHistory(); renderEvidence();
  if (currentView === 'report') renderReport(sid);
}

function renderCards() {
  const n = t => allEvents.filter(e => e.event_type === t).length;
  const cards = [['Total events', allEvents.length],
                 ['Confirmed', allEvents.filter(e => e.status === 'CONFIRMED').length],
                 ['Uncertain', allEvents.filter(e => e.status === 'UNCERTAIN').length],
                 ...TYPES.map(t => [pretty(t), n(t)])];
  $('cards').innerHTML = cards.map(([l, v]) => `<div class="metric">${l}<b>${v}</b></div>`).join('');
}

function renderFeed() {
  $('feedList').innerHTML = allEvents.slice(0, 8).map(e =>
    `<div class="feeditem"><span>${pretty(e.event_type)} <span class="tag ${e.status}">${e.status}</span></span>
     <span class="muted">${new Date(e.started_at).toLocaleTimeString()}</span></div>`).join('') || 'No events yet';
}

function renderHistory() {
  const t = $('fType').value, s = $('fStatus').value;
  const rows = allEvents.filter(e => (!t || e.event_type === t) && (!s || e.status === s));
  $('rows').innerHTML = rows.map(e => `<tr>
    <td>${new Date(e.started_at).toLocaleTimeString()}</td><td>${pretty(e.event_type)}</td><td>${esc(e.source)}</td>
    <td>${e.duration_seconds}s</td><td>${e.confidence == null ? '-' : e.confidence.toFixed(2)}</td>
    <td><span class="tag ${e.status}">${e.status}</span></td><td>${e.occurrences}x</td>
    <td>${e.evidence_path ? `<a href="/${esc(e.evidence_path)}" target="_blank">View</a>` : esc(e.evidence_status)}</td>
    <td>${e.kafka_offset == null ? '-' : e.kafka_partition + ':' + e.kafka_offset}</td></tr>`).join('')
    || '<tr><td colspan="9" class="muted">No events</td></tr>';
}

function renderEvidence() {
  const withImg = allEvents.filter(e => e.evidence_path);
  $('evGrid').innerHTML = withImg.map(e => `<div class="evcard">
    <a href="/${esc(e.evidence_path)}" target="_blank"><img src="/${esc(e.evidence_path)}" alt="evidence"></a>
    <div><b>${pretty(e.event_type)}</b><br>${new Date(e.started_at).toLocaleString()}<br>
    ${e.duration_seconds}s | <span class="tag ${e.status}">${e.status}</span></div></div>`).join('')
    || '<span class="muted">No evidence snapshots yet</span>';
}

async function renderReport(sid) {
  const r = await getJSON('/api/report/' + sid);
  const sc = r.scoring;
  $('reportBox').innerHTML = `
    <div class="reportgrid">
      <div><div class="muted">Integrity score</div><div class="score ${sc.risk}">${sc.score}</div>
        <div>Risk level: <b class="${sc.risk}">${sc.risk}</b></div>
        <p class="muted">Scoring version: ${esc(sc.config_version)}</p>
        <p>Total events: <b>${r.total_events}</b><br>Confirmed: <b>${r.confirmed}</b> | Uncertain: <b>${r.uncertain}</b><br>
        Flagged time: <b>${r.flagged_seconds}s</b><br>With evidence: <b>${r.with_evidence}</b> | Missing: <b>${r.missing_evidence}</b><br>
        Rejected: <b>${r.rejected}</b> | Duplicates ignored: <b>${r.duplicates}</b></p>
        <button class="grey" onclick="window.print()">Print / save PDF</button></div>
      <div class="scroll"><table><thead><tr><th>Rule</th><th>Confirmed</th><th>Uncertain</th><th>Weight</th><th>Points removed</th></tr></thead><tbody>
        ${sc.rules.map(x => `<tr><td>${pretty(x.event_type)}</td><td>${x.confirmed}</td><td>${x.uncertain}</td><td>${x.weight}</td><td><b>-${x.contribution}</b></td></tr>`).join('')}
      </tbody></table>
      <h2 style="margin-top:18px">Audit log (latest)</h2>
      <table><tbody>${r.audit.map(a => `<tr><td>${new Date(a.created_at).toLocaleTimeString()}</td><td>${esc(a.action)}</td><td class="muted">${esc(a.detail)}</td></tr>`).join('')
        || '<tr><td class="muted">No audit entries</td></tr>'}</tbody></table></div>
    </div>`;
}

// ---------- start ----------
loadSessions();
setInterval(refreshLive, 1000);
setInterval(refreshData, 3000);
refreshLive();

const $ = s => document.querySelector(s);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const ugx = n => 'UGX ' + Math.round(+n || 0).toLocaleString('en-US');

let apps = [], selected = null, lastKey = '';
let map = null, marker = null, line = null;

async function load() {
  try {
    const r = await fetch('/api/applications');
    if (r.status === 401) {
      window.location.assign('/lender/login');
      return;
    }
    if (!r.ok) throw new Error('Could not load applications');
    apps = await r.json();
    $('#status').classList.remove('off');
    $('#status').lastChild.textContent = ' Connected';
  } catch (e) {
    $('#status').classList.add('off');
    $('#status').lastChild.textContent = ' Offline';
    return;
  }
  drawList();
  drawDetail();
}

function drawList() {
  const list = $('#list');
  if (!apps.length) {
    list.innerHTML = '<p class="muted">No applications yet.</p>';
    return;
  }
  list.innerHTML = apps.map(a => `
    <button class="item ${a.id === selected ? 'on' : ''}" data-id="${a.id}">
      <div class="row"><b>${esc(a.name || 'New applicant')}</b><span class="chip ${a.status}">${a.status}</span></div>
      <small>${a.id} · ${a.amount ? ugx(a.amount) : 'no amount yet'}${a.live ? ' · live' : ''}</small>
    </button>`).join('');
  list.querySelectorAll('.item').forEach(b => b.onclick = () => {
    selected = b.dataset.id;
    lastKey = '';
    drawList();
    drawDetail();
  });
}

function drawDetail() {
  const a = apps.find(x => x.id === selected) || apps[0];
  if (!a) return;
  selected = a.id;
  const { loc, trail, live, updatedAt, ...rest } = a;
  const key = JSON.stringify(rest);
  if (key !== lastKey || !$('#locinfo')) {
    lastKey = key;
    $('#detail').innerHTML = detailHtml(a);
    wire(a);
  }
  drawLocation(a);
}

function detailHtml(a) {
  const r = a.result;
  const band = r.score >= 700 ? ['low', 'Low risk'] : r.score >= 550 ? ['med', 'Medium risk'] : ['high', 'High risk'];
  const bars = r.parts.map(p => `
    <div class="bar"><div>${p.name}<i class="${p.value < 0 ? 'neg' : ''}" style="width:${Math.max(Math.min(Math.abs(p.value) / 1.5 * 100, 100), 2)}%"></i></div>
    <b>${p.value >= 0 ? '+' : ''}${p.value.toFixed(2)}</b></div>`).join('');
  const attachments = a.attachments || {};
  const attachmentLink = key => attachments[key] && attachments[key].filename
    ? `<a href="/uploads/${encodeURIComponent(attachments[key].filename)}" target="_blank" rel="noopener">View file</a>`
    : '<span class="muted">Not uploaded</span>';
  const guarantors = [0, 1].map(index => {
    const g = (a.guarantors || [])[index] || {};
    const number = index + 1;
    return `<div class="guarantor-info">
      <h3>Guarantor ${number}</h3>
      <p><b>Name:</b> ${esc(g.name || '-')}<br>
        <b>Phone:</b> ${esc(g.phone || '-')}<br>
        <b>National ID:</b> ${esc(g.nin || '-')}</p>
      <p>ID copy: ${attachmentLink('g' + number + '_id')}</p>
      <p>Photo holding ID: ${attachmentLink('g' + number + '_holding')}</p>
    </div>`;
  }).join('');
  const imgs = ['id', 'selfie'].map(k => a[k + 'Ts']
    ? `<img src="/uploads/${a.id}_${k}.jpg?t=${a[k + 'Ts']}" data-k="${k}" alt="">`
    : '<img alt="">').join('');
  return `
    <div class="card row">
      <div><h3>${esc(a.name || 'New applicant')}</h3><span class="muted">${a.id} · ${esc(a.phone || 'no phone')} · ${esc(a.place || 'place not given')}</span></div>
      <span class="chip ${a.status}">${a.status}</span>
    </div>
    <div class="grid">
      <div class="card">
        <h2>Identity photos</h2>
        <div class="photos">${imgs}</div>
        <div class="row muted" style="margin-top:4px;font-size:13px"><span>National ID</span><span>Selfie with ID</span></div>
        <button class="line" id="ocr">Read ID text (OCR)</button>
        <div id="ocrout" class="muted" style="margin-top:8px"></div>
      </div>
      <div class="card">
        <h2>Credit score</h2>
        <div class="big ${band[0]}">${r.score}</div>
        <p><b>${band[1]}</b> · estimated repayment ${ugx(r.payment)} per month</p>
        ${bars}
      </div>
    </div>
    <div class="card">
      <h2>Guarantors and LC1 letter</h2>
      <div class="grid">${guarantors}</div>
      <p><b>LC1 letter:</b> ${attachmentLink('lc1_letter')}</p>
    </div>
    <div class="grid">
      <div class="card">
        <h2>Application</h2>
        <table>
          <tr><td>ID number</td><td>${esc(a.nin || '-')}</td></tr>
          <tr><td>Employment</td><td>${esc(a.emp || '-')}</td></tr>
          <tr><td>Monthly income</td><td>${ugx(a.income)}</td></tr>
          <tr><td>Existing repayments</td><td>${ugx(a.debt)}</td></tr>
          <tr><td>Mobile money inflow</td><td>${ugx(a.momo)}</td></tr>
          <tr><td>Loan requested</td><td>${ugx(a.amount)} over ${a.tenure || '-'} months</td></tr>
          <tr><td>Purpose</td><td>${esc(a.purpose || '-')}</td></tr>
        </table>
      </div>
      <div class="card">
        <h2>Checks</h2>
        ${a.flags.length ? a.flags.map(f => `<div class="flag">• ${f}</div>`).join('') : '<div class="ok">No issues found.</div>'}
        <h2 style="margin-top:16px">Matching lenders</h2>
        ${a.matches.length ? a.matches.map(l => `<div class="row"><span>${l.name}</span><b>${l.rate}% p.a.</b></div>`).join('') : '<span class="muted">No lender matches this profile yet.</span>'}
      </div>
    </div>
    <div class="card">
      <div class="row"><h2>Borrower location</h2><span id="livetag"></span></div>
      <div id="map"></div>
      <p id="locinfo" class="muted"></p>
    </div>
    <div class="card">
      <h2>Decision</h2>
      <textarea id="note" rows="2" placeholder="Message to the borrower">${esc(a.note || '')}</textarea>
      <div class="actions">
        <button class="act g" data-s="approved">Approve</button>
        <button class="act" data-s="counter">Counter-offer</button>
        <button class="act r" data-s="rejected">Reject</button>
      </div>
    </div>`;
}

function wire(a) {
  document.querySelectorAll('[data-s]').forEach(b => b.onclick = () =>
    fetch('/api/decision/' + a.id, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': document.querySelector('meta[name="csrf-token"]').content
      },
      body: JSON.stringify({ status: b.dataset.s, note: $('#note').value })
    }));
  document.querySelectorAll('.photos img[data-k]').forEach(i => i.onclick = () => window.open(i.src, '_blank'));
  $('#ocr').onclick = () => runOcr(a);
}

function drawLocation(a) {
  $('#livetag').innerHTML = a.live ? '<span class="live">● Live</span>' : '<span class="muted">Not live</span>';
  if (!a.loc) {
    $('#locinfo').textContent = 'The borrower has not shared a location yet. Stated place: ' + (a.place || '-');
    return;
  }
  const secs = Math.round((Date.now() - a.loc.t) / 1000);
  $('#locinfo').innerHTML = `${a.loc.la.toFixed(5)}, ${a.loc.lo.toFixed(5)} · accuracy ${a.loc.ac} m · updated ${secs < 60 ? secs + ' s' : Math.round(secs / 60) + ' min'} ago ·
    <a href="https://www.google.com/maps?q=${a.loc.la},${a.loc.lo}" target="_blank" rel="noopener">Open in Google Maps</a>`;
  const box = $('#map');
  const p = [a.loc.la, a.loc.lo];
  if (!map || map._container !== box) {
    if (map) map.remove();
    map = L.map(box).setView(p, 17);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);
    line = L.polyline([], { color: '#b4532a', weight: 3 }).addTo(map);
    marker = L.circleMarker(p, { radius: 9, color: '#fff', weight: 2, fillColor: '#b4532a', fillOpacity: 1 }).addTo(map);
  }
  marker.setLatLng(p);
  line.setLatLngs(a.trail || []);
  map.panTo(p);
}

async function runOcr(a) {
  const out = $('#ocrout');
  if (!a.idTs) { out.textContent = 'No ID photo has been uploaded yet.'; return; }
  out.textContent = 'Reading the card...';
  try {
    const { data } = await Tesseract.recognize('/uploads/' + a.id + '_id.jpg?t=' + a.idTs, 'eng');
    const text = data.text.toUpperCase().replace(/[^A-Z0-9\s]/g, ' ');
    const compact = text.replace(/\s/g, '');
    const nin = (a.nin || '').replace(/\s/g, '').toUpperCase();
    const ninHit = nin && compact.includes(nin);
    const found = compact.match(/C[MF][0-9A-Z]{12}/);
    const parts = (a.name || '').toUpperCase().split(/\s+/).filter(w => w.length > 2);
    const nameHits = parts.filter(w => text.includes(w)).length;
    out.innerHTML = `<table>
      <tr><td>ID number on card</td><td>${found ? found[0] : 'not detected'} <b class="${ninHit ? 'ok' : 'flag'}">${ninHit ? 'matches' : 'does not match'}</b></td></tr>
      <tr><td>Name words found</td><td>${nameHits} of ${parts.length} <b class="${parts.length && nameHits >= Math.ceil(parts.length / 2) ? 'ok' : 'flag'}">${parts.length && nameHits >= Math.ceil(parts.length / 2) ? 'matches' : 'check'}</b></td></tr>
    </table>`;
  } catch (e) {
    out.textContent = 'Could not read the card. Check the internet connection and try again.';
  }
}

load();
new EventSource('/api/events').onmessage = load;
setInterval(load, 15000);
setInterval(() => { const a = apps.find(x => x.id === selected); if (a && $('#locinfo')) drawLocation(a); }, 5000);

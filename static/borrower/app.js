const $ = s => document.querySelector(s);
const fields = ['name', 'phone', 'nin', 'emp', 'income', 'debt', 'momo', 'amount', 'tenure', 'purpose', 'place'];
const numeric = ['income', 'debt', 'momo', 'amount', 'tenure'];
const attachmentKeys = ['g1_id', 'g1_holding', 'g2_id', 'g2_holding', 'lc1_letter'];

let id = null;
$('#appid').textContent = 'Opening private application...';

const post = (url, body) => fetch(url, {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'X-CSRF-Token': document.querySelector('meta[name="csrf-token"]').content
  },
  body: JSON.stringify(body || {})
});

function phoneShareLink() {
  const shareOrigin = document.querySelector('meta[name="borrower-share-origin"]').content;
  return new URL(location.pathname + location.search + location.hash, shareOrigin);
}

function collect() {
  if (!id) return {};
  const o = {};
  fields.forEach(k => {
    const v = $('#' + k).value.trim();
    o[k] = numeric.includes(k) ? (+v || 0) : v;
  });
  o.guarantors = [1, 2].map(n => ({
    name: $('#g' + n + '_name').value.trim(),
    phone: $('#g' + n + '_phone').value.trim(),
    nin: $('#g' + n + '_nin').value.trim()
  }));
  return o;
}

const saveDraft = () => {
  if (!id) return Promise.resolve();
  return post('/api/apply/' + id, collect()).then(response => {
    if (!response.ok) throw new Error('Could not save application details');
    $('#err').textContent = '';
  }).catch(() => {
    $('#err').textContent = 'Could not save your changes. Check the connection and try again.';
  });
};
fields.forEach(k => $('#' + k).addEventListener('change', saveDraft));
document.querySelectorAll('[data-guarantor-field]').forEach(input => input.addEventListener('change', saveDraft));

/* photos */
function sharpness(canvas) {
  const w = 160, h = Math.round(canvas.height * w / canvas.width);
  const t = document.createElement('canvas');
  t.width = w; t.height = h;
  const x = t.getContext('2d');
  x.drawImage(canvas, 0, 0, w, h);
  const d = x.getImageData(0, 0, w, h).data;
  const g = [];
  for (let i = 0; i < d.length; i += 4) g.push(0.3 * d[i] + 0.59 * d[i + 1] + 0.11 * d[i + 2]);
  let s1 = 0, s2 = 0, n = 0;
  for (let y = 1; y < h - 1; y++) {
    for (let c = 1; c < w - 1; c++) {
      const i = y * w + c;
      const l = 4 * g[i] - g[i - 1] - g[i + 1] - g[i - w] - g[i + w];
      s1 += l; s2 += l * l; n++;
    }
  }
  return Math.round(s2 / n - (s1 / n) ** 2);
}

function scaled(source, sw, sh, max = 900) {
  const s = Math.min(1, max / Math.max(sw, sh));
  const c = document.createElement('canvas');
  c.width = Math.round(sw * s);
  c.height = Math.round(sh * s);
  c.getContext('2d').drawImage(source, 0, 0, c.width, c.height);
  return c;
}

function fileToCanvas(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onerror = reject;
    fr.onload = () => {
      const im = new Image();
      im.onerror = reject;
      im.onload = () => resolve(scaled(im, im.width, im.height));
      im.src = fr.result;
    };
    fr.readAsDataURL(file);
  });
}

function canvasToJpeg(canvas) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('Could not process image')), 'image/jpeg', 0.82);
  });
}

async function upload(kind, canvas) {
  const q = sharpness(canvas);
  const data = canvas.toDataURL('image/jpeg', 0.7);
  $('#p' + kind).src = data;
  $('#q' + kind).textContent = 'Uploading...';
  await post('/api/apply/' + id, collect());
  const r = await post('/api/photo/' + id + '/' + kind, { data, quality: q });
  $('#q' + kind).textContent = !r.ok ? 'Upload failed, try again' : q < 15 ? 'Photo is blurry, please retake' : 'Photo saved';
}

async function uploadAttachment(kind, file) {
  const status = $('#status_' + kind);
  const link = $('#view_' + kind);
  status.textContent = 'Uploading...';
  link.hidden = true;
  try {
    const draft = await post('/api/apply/' + id, collect());
    if (!draft.ok) throw new Error('Could not save application details');
    let payload = file;
    let filename = file.name;
    if (file.type.startsWith('image/')) {
      payload = await canvasToJpeg(await fileToCanvas(file));
      filename = file.name.replace(/\.[^.]+$/, '') + '.jpg';
    }
    const form = new FormData();
    form.append('file', payload, filename);
    const response = await fetch('/api/attachment/' + id + '/' + kind, {
      method: 'POST',
      headers: { 'X-CSRF-Token': document.querySelector('meta[name="csrf-token"]').content },
      body: form
    });
    if (!response.ok) throw new Error('Upload failed with status ' + response.status);
    const saved = await response.json();
    status.textContent = 'Uploaded: ' + file.name;
    link.href = '/uploads/' + encodeURIComponent(saved.filename);
    link.hidden = false;
  } catch (error) {
    status.textContent = String(error).includes('status 413')
      ? 'File is too large. Choose a smaller file (maximum 7 MB).'
      : 'Upload failed. Check the file type and connection, then try again.';
  }
}

attachmentKeys.forEach(kind => {
  $('#' + kind).addEventListener('change', event => {
    const file = event.target.files[0];
    if (file) uploadAttachment(kind, file);
  });
});

let stream = null, camKind = null;
async function openCamera(kind) {
  camKind = kind;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return $('#f' + kind).click();
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: kind === 'selfie' ? 'user' : 'environment', width: { ideal: 1280 } }
    });
    $('#vid').srcObject = stream;
    $('#cam').hidden = false;
  } catch (e) {
    $('#f' + kind).click();
  }
}
function closeCamera() {
  if (stream) stream.getTracks().forEach(t => t.stop());
  stream = null;
  $('#cam').hidden = true;
}
$('#snap').onclick = async () => {
  const v = $('#vid');
  const c = scaled(v, v.videoWidth, v.videoHeight);
  const kind = camKind;
  closeCamera();
  await upload(kind, c);
};
$('#camx').onclick = closeCamera;

['id', 'selfie'].forEach(k => {
  $('#b' + k).onclick = () => openCamera(k);
  $('#f' + k).onchange = async e => {
    const f = e.target.files[0];
    if (f) await upload(k, await fileToCanvas(f));
  };
});

/* location */
let watch = null, lastSent = 0;
function startGps() {
  if (!navigator.geolocation) {
    $('#gm').textContent = 'Location is not available on this device. Type your place above.';
    return;
  }
  $('#gm').textContent = 'Getting your location...';
  $('#gps').textContent = 'Stop sharing location';
  watch = navigator.geolocation.watchPosition(p => {
    const { latitude: la, longitude: lo, accuracy: ac } = p.coords;
    $('#gm').textContent = `Sharing ${la.toFixed(5)}, ${lo.toFixed(5)} (within ${Math.round(ac)} m)`;
    const now = Date.now();
    if (now - lastSent < 4000) return;
    lastSent = now;
    post('/api/location/' + id, { la, lo, ac }).catch(() => {});
  }, e => {
    $('#gm').textContent = e.code === 1
      ? 'Location is blocked. Allow it in your browser settings, or type your place above.'
      : 'Could not get your location. Type your place above.';
    stopGps(true);
  }, { enableHighAccuracy: true, maximumAge: 2000, timeout: 25000 });
}
function stopGps(silent) {
  if (watch !== null) navigator.geolocation.clearWatch(watch);
  watch = null;
  $('#gps').textContent = 'Share live location';
  if (!silent) {
    $('#gm').textContent = 'Location sharing stopped.';
    post('/api/location/' + id + '/stop').catch(() => {});
  }
}
$('#gps').onclick = () => (watch === null ? startGps() : stopGps());
$('#copyLink').onclick = async () => {
  if (!location.hash) {
    $('#linkStatus').textContent = 'Private link is unavailable. Reopen this application from its original link.';
    return;
  }
  const phoneLink = phoneShareLink();
  $('#phoneLink').value = phoneLink.href;
  $('#phoneLinkContainer').hidden = false;
  try {
    await navigator.clipboard.writeText(phoneLink.href);
    $('#linkStatus').textContent = 'Private link copied. Share it only with the borrower.';
  } catch (error) {
    $('#phoneLink').focus();
    $('#phoneLink').select();
    $('#linkStatus').textContent = 'Copy this phone-ready link and send it to the borrower.';
  }
};

/* submit and status */
$('#sub').onclick = async () => {
  const o = collect();
  if (!o.name || !o.nin || !o.income || !o.amount) {
    $('#err').textContent = 'Please fill in your name, ID number, income and loan amount.';
    return;
  }
  $('#err').textContent = '';
  o.status = 'submitted';
  await post('/api/apply/' + id, o);
  $('#sub').textContent = 'Submitted. Tap to send again';
  showStatus();
  $('#stat').scrollIntoView({ behavior: 'smooth' });
};

async function showStatus() {
  const r = await fetch('/api/applications/' + id);
  if (!r.ok) return;
  const a = await r.json();
  if (a.status === 'draft') return;
  const messages = {
    submitted: 'Your application is with a lender for review.',
    approved: 'Your application has been approved.',
    rejected: 'Your application was not approved.',
    counter: 'A lender has made a counter-offer.'
  };
  const note = a.note
    ? '<p><b>Message from lender:</b> ' + a.note.replace(/[&<>"]/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'
    }[c])) + '</p>'
    : '';
  $('#stat').innerHTML = `<div class="box"><h2>Application status</h2>
    <span class="chip ${a.status}">${a.status === 'counter' ? 'counter-offer' : a.status}</span>
    <p>${messages[a.status] || 'Your application status has been updated.'}</p>${note}</div>`;
}

async function restore() {
  const r = await fetch('/api/applications/' + id);
  if (!r.ok) return;
  const a = await r.json();
  fields.forEach(k => { if (a[k] !== undefined) $('#' + k).value = a[k]; });
  (a.guarantors || []).forEach((g, index) => {
    if (index > 1) return;
    ['name', 'phone', 'nin'].forEach(field => {
      if (g[field] !== undefined) $('#g' + (index + 1) + '_' + field).value = g[field];
    });
  });
  if (a.idTs) $('#pid').src = '/uploads/' + id + '_id.jpg?t=' + a.idTs;
  if (a.selfieTs) $('#pselfie').src = '/uploads/' + id + '_selfie.jpg?t=' + a.selfieTs;
  attachmentKeys.forEach(kind => {
    const attachment = (a.attachments || {})[kind];
    if (!attachment) return;
    $('#status_' + kind).textContent = 'File uploaded';
    $('#view_' + kind).href = '/uploads/' + encodeURIComponent(attachment.filename);
    $('#view_' + kind).hidden = false;
  });
  showStatus();
}

async function initialize() {
  const token = location.hash.slice(1);
  let response, application;
  if (token) {
    response = await post('/api/borrower/open', { access_token: token });
    if (!response.ok) throw new Error('Invalid private application link');
    application = await response.json();
  } else {
    response = await fetch('/api/borrower/current');
    if (response.status === 401) {
      response = await post('/api/borrower/start', {});
      if (!response.ok) throw new Error('Could not start a private application');
      application = await response.json();
      const url = new URL(location.href);
      url.hash = application.access_token;
      history.replaceState(null, '', url);
    } else {
      if (!response.ok) throw new Error('Could not restore the current application');
      application = await response.json();
    }
  }
  id = application.application_id;
  $('#appid').textContent = 'Application ' + id;
  await restore();
  const feed = new EventSource('/api/events');
  feed.onmessage = event => {
    if (JSON.parse(event.data).id === id) showStatus();
  };
}

initialize().catch(() => {
  $('#err').textContent = 'Could not open this private application. Check the link and try again.';
});

'use strict';

const clipboardLaunch = /^#clipboard\/([A-Za-z0-9_-]{43})$/.exec(location.hash);
if (clipboardLaunch) {
  sessionStorage.setItem('neoClipboardSession', clipboardLaunch[1]);
  history.replaceState(null, '', '#clipboard');
}

async function clipboardApi(path = '', method = 'GET', body = {}) {
  const token = sessionStorage.getItem('neoClipboardSession');
  if (!token) throw Error('Open Smart Clipboard from the NEO terminal with /clipboard.');
  const headers = {Authorization: 'Bearer ' + token};
  const options = {method, headers, cache: 'no-store'};
  if (method !== 'GET') {
    headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const response = await fetch('/api/clipboard' + path, options);
  const data = await response.json();
  if (!response.ok) throw Error(data.detail || 'Clipboard request failed.');
  return data;
}

let clipboardRenderVersion = 0;
async function refreshClipboard() {
  const version = ++clipboardRenderVersion;
  const device = $('clipboardDevice');
  const selected = device.value;
  const devices = await clipboardApi();
  if (version !== clipboardRenderVersion) return;
  device.replaceChildren(...devices.map(d => {
    const option = el('option', d.id);
    option.value = d.id;
    return option;
  }));
  if (devices.some(d => d.id === selected)) device.value = selected;
  const current = devices.find(d => d.id === device.value);
  if (!current) return;
  $('clipboardMode').value = current.mode;
  $('clipboardCloud').checked = current.cloud;
  $('clipboardStatus').textContent = current.mode === 'off' ? 'Paused' : current.online ? 'Connected' : 'Waiting for desktop agent';
  const base = '/' + encodeURIComponent(current.id);
  const rows = await clipboardApi(base + '?' + new URLSearchParams({q: $('clipboardQuery').value}));
  if (version !== clipboardRenderVersion) return;
  const container = $('clipboardHistory');
  container.replaceChildren();
  for (const row of rows) {
    const article = el('article', undefined, 'row');
    const info = [new Date(row.timestamp * 1000).toLocaleString(), row.device, row.kind, row.origin].join(' · ');
    const path = base + '/' + encodeURIComponent(row.id);
    const restore = button('Restore', async () => {
      if (!confirm('Replace the current clipboard with this text?')) return;
      await clipboardApi(path + '/restore', 'POST', {confirm: true});
      await refreshClipboard();
    });
    restore.disabled = current.mode === 'off';
    article.append(el('small', info), el('p', row.text, 'body'), restore,
      button('Delete', async () => {
        if (!confirm('Delete this history item?')) return;
        await clipboardApi(path, 'DELETE', {confirm: true});
        await refreshClipboard();
      }));
    container.append(article);
  }
  if (!rows.length) container.append(el('p', 'No matching items.'));
}

window.refreshClipboard = refreshClipboard;
$('clipboardDevice').onchange = () => safe(refreshClipboard);
$('clipboardControls').onsubmit = event => {
  event.preventDefault();
  safe(async () => {
    const path = '/' + encodeURIComponent($('clipboardDevice').value);
    const mode = $('clipboardMode').value;
    const cloud = $('clipboardCloud').checked;
    await clipboardApi(path + '/mode', 'POST', {mode, cloud});
    await refreshClipboard();
  });
};
$('clipboardSearch').onsubmit = event => {
  event.preventDefault();
  safe(refreshClipboard);
};
$('clipboardClear').onclick = () => safe(async () => {
  if (!confirm('Clear the clipboard history for the selected device?')) return;
  await clipboardApi('/' + encodeURIComponent($('clipboardDevice').value), 'DELETE', {confirm: true});
  await refreshClipboard();
});

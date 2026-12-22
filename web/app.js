'use strict';
const $ = id => document.getElementById(id);
let state = null, selected = null, boot = '', next = 0, timer = null, closedTask = '', editing = null, moving = '';

// ---------------------------------------------------------------- talking to Gamehost
async function request(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (res.status === 401) { showLogin(); throw Object.assign(Error(body.error), { signedOut: true }); }
  if (!res.ok) throw Object.assign(Error(body.error || 'Gamehost answered with an error.'), { confirm: body.confirm });
  return body;
}
const post = (path, data = {}) => request(path, {
  method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Gamehost': '1' }, body: JSON.stringify(data) });
const act = (name, data) => post('api/do/' + name, data);

// Run a button's work: report problems, then refresh straight away.
async function run(fn) {
  try { await fn(); } catch (e) { if (!e.signedOut) await say(e.message); }
  poll();
}

function say(text, { yes = 'OK', no = '' } = {}) {
  const d = $('message-dialog');
  $('message').textContent = text;
  $('message-yes').textContent = yes;
  $('message-no').hidden = !no;
  $('message-no').textContent = no;
  if (d.open) d.close();
  d.returnValue = '';
  d.showModal();
  return new Promise(done => d.addEventListener('close', () => done(d.returnValue === 'yes'), { once: true }));
}
$('message-yes').onclick = () => $('message-dialog').close('yes');
$('message-no').onclick = () => $('message-dialog').close('');

// ---------------------------------------------------------------- signing in
function showLogin() {
  clearTimeout(timer);
  document.querySelectorAll('dialog[open]').forEach(d => d.close());
  $('panel').hidden = $('nav').hidden = true;
  $('info').textContent = '';
  if ($('login').hidden) { $('login').hidden = false; $('login-pw').focus(); }
}
$('login-form').onsubmit = async e => {
  e.preventDefault();
  $('login-error').textContent = '';
  try {
    await post('api/login', { password: $('login-pw').value });
    $('login-pw').value = '';
    $('login').hidden = true;
    boot = '';
    poll();
  } catch (err) { $('login-error').textContent = err.message; }
};
$('logout').onclick = () => run(() => post('api/logout'));

// ---------------------------------------------------------------- live state
let polling = 0;
async function poll() {
  clearTimeout(timer);
  const mine = ++polling, server = selected;
  try {
    const q = new URLSearchParams({ server: server || '', after: next, boot });
    const s = await request('api/state?' + q);
    if (mine !== polling) return;             // a newer poll took over
    $('offline').hidden = true;
    state = s;
    render();
    if (s.log && s.log.server === selected) addLog(s.log);
    boot = s.boot;
  } catch (e) {
    if (mine !== polling || e.signedOut) return;
    $('offline').hidden = !state;
    if (!state) $('info').textContent = "Can't reach Gamehost. Trying again…";
  }
  timer = setTimeout(poll, 1500);
}

function uptime(s) {
  const d = Math.floor(s / 86400), h = Math.floor(s / 3600) % 24, m = Math.floor(s / 60) % 60;
  return d ? `${d}d ${h}h ${m}m` : h ? `${h}h ${m}m` : `${m}m ${s % 60}s`;
}
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const isUp = s => ['starting', 'running', 'restarting'].includes(s.state);

function render() {
  const { servers, task } = state;
  $('login').hidden = true;
  $('panel').hidden = $('nav').hidden = false;
  $('info').textContent = `Gamehost ${state.app} · ${state.node ? 'Node ' + state.node : 'Node.js not found'}`;
  if (!servers.some(s => s.id === selected)) select(servers.length ? servers[0].id : null);
  $('empty').hidden = servers.length > 0;
  $('start-all').disabled = !servers.some(s => ['stopped', 'crashed'].includes(s.state));
  $('stop-all').disabled = !servers.some(isUp);

  // Rows are kept between polls so focus and half-made clicks survive a refresh.
  const list = $('servers'), rows = new Map([...list.children].map(r => [r.dataset.id, r]));
  servers.forEach((s, i) => {
    const row = rows.get(s.id) || makeRow(s.id);
    rows.delete(s.id);
    if (list.children[i] !== row) list.insertBefore(row, list.children[i] || null);
    const p = row.parts;
    row.classList.toggle('selected', s.id === selected);
    p.name.setAttribute('aria-pressed', s.id === selected);
    p.title.textContent = s.name;
    p.detail.textContent = `Port ${s.port} · Gamecast ${s.version}` + (s.uptime != null ? ` · up ${uptime(s.uptime)}` : '');
    p.status.className = 'status ' + s.state;
    p.status.textContent = s.label;
    p.open.hidden = s.state !== 'running';
    p.open.href = `http://${location.hostname}:${s.port}/`;
    p.toggle.textContent = isUp(s) || s.state === 'stopping' ? 'Stop' : 'Start';
    p.toggle.disabled = s.state === 'stopping';
    p.restart.hidden = s.state !== 'running';
  });
  rows.forEach(r => r.remove());

  const cur = servers.find(s => s.id === selected);
  $('console').hidden = !cur;
  if (cur) $('console-title').textContent = 'Console — ' + cur.name;

  const key = task && state.boot + task.title + task.lines.length + task.state;
  $('task').hidden = !task || (task.state !== 'running' && closedTask === key);
  if (task) {
    $('task-title').textContent = task.title + { running: '…', done: ' — done', failed: ' — failed' }[task.state];
    $('task-close').hidden = task.state === 'running';
    $('task-close').onclick = () => { closedTask = key; $('task').hidden = true; };
    const text = task.lines.join('\n').trim();
    if ($('task-log').textContent !== text) { $('task-log').textContent = text; $('task-log').scrollTop = 1e9; }
  }
  renderContainer(state.container);
  document.querySelectorAll('#versions button').forEach(b => { b.disabled = !!task && task.state === 'running'; });
}

function makeRow(id) {
  const row = el('li'), p = row.parts = {};
  const current = () => state.servers.find(s => s.id === id);
  row.dataset.id = id;
  p.name = el('button', 'name');
  p.title = el('span');
  p.detail = el('small');
  p.name.append(p.title, p.detail);
  p.name.onclick = () => { select(id); render(); poll(); };
  p.status = el('span', 'status');
  p.open = el('a', 'button', 'Open league');
  p.open.target = '_blank';
  p.open.rel = 'noopener';
  p.toggle = el('button');
  p.toggle.onclick = () => run(() => { select(id); return act(isUp(current()) ? 'stop' : 'start', { id }); });
  p.restart = el('button', '', 'Restart');
  p.restart.onclick = () => run(() => act('restart', { id }));
  p.edit = el('button', '', 'Edit');
  p.edit.onclick = () => run(async () => openServer(id, (await act('get_server', { id })).config));
  row.append(p.name, p.status, p.open, p.toggle, p.restart, p.edit);
  return row;
}

function select(id) {
  if (id === selected) return;
  selected = id;
  next = 0;
  $('log').textContent = '';
}

function addLog({ lines, next: n, reset }) {
  const log = $('log'), follow = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  if (reset) log.textContent = '';
  if (lines.length) log.append(lines.join('\n') + '\n');
  while (log.childNodes.length > 2000) log.firstChild.remove();
  next = n;
  if (follow || reset) log.scrollTop = log.scrollHeight;
}

// ---------------------------------------------------------------- buttons
$('start-all').onclick = () => run(() => act('start_all'));
$('stop-all').onclick = () => run(async () => {
  if (await say('Stop every server? Each league is saved first.', { yes: 'Stop all', no: 'Cancel' })) await act('stop_all');
});
$('add').onclick = () => run(async () => openServer(null, (await act('new_server')).config));
$('clear-log').onclick = () => run(async () => { await act('clear_log', { id: selected }); $('log').textContent = ''; });
$('show-password').onclick = () => run(async () => {
  const { password } = await act('password', { id: selected });
  await say('Admin password for this league:\n\n' + password);
});
document.querySelectorAll('[data-close]').forEach(b => { b.onclick = () => b.closest('dialog').close(); });

// ---------------------------------------------------------------- add / edit
const form = $('server-form'), field = form.elements;
function openServer(id, c) {
  editing = id;
  $('server-title').textContent = id ? 'Edit server' : 'Add server';
  $('remove').hidden = !id;
  form.querySelector('.error').textContent = '';
  form.querySelector('details').open = false;
  field.version.replaceChildren(
    ...Object.entries(state.versions).map(([k, v]) => new Option(`${v.label} — ${v.about}`, k)),
    new Option('A specific Gamecast folder', 'custom'));
  for (const f of field) {
    if (!f.name) continue;
    if (f.type === 'checkbox') f.checked = c[f.name]; else f.value = c[f.name];
  }
  if (c.gamecast_dir) field.version.value = 'custom';
  field.version.onchange();
  $('server-dialog').showModal();
}
field.version.onchange = () => { $('custom-row').hidden = field.version.value !== 'custom'; };
// A required field inside the closed "More settings" can't show its message, so open it.
form.addEventListener('invalid', () => { form.querySelector('details').open = true; }, true);

form.onsubmit = async e => {
  e.preventDefault();
  const id = editing, config = {};
  for (const f of field) if (f.name) config[f.name] = f.type === 'checkbox' ? f.checked : f.value;
  const send = async confirmed => {
    try { return await act('save_server', { id, config, confirmed }); } catch (err) {
      if (!err.confirm) throw err;
      return await say(err.confirm, { yes: 'Switch anyway', no: 'Go back' }) ? send(true) : null;
    }
  };
  try {
    const saved = await send(false);
    if (!saved) return;
    $('server-dialog').close();
    select(saved.id);
    if (saved.restart && await say('This server is running. Restart it now to use the new settings?',
      { yes: 'Restart', no: 'Later' })) await run(() => act('restart', { id: saved.id }));
    else poll();
  } catch (err) { form.querySelector('.error').textContent = err.message; }
};
$('remove').onclick = () => run(async () => {
  const id = editing;
  if (!await say('Remove this server from Gamehost? Its data folder is kept.', { yes: 'Remove', no: 'Cancel' })) return;
  await act('remove_server', { id });
  $('server-dialog').close();
});

// ---------------------------------------------------------------- settings
const sform = $('settings-form');
$('settings-open').onclick = () => run(async () => {
  const s = await act('get_settings');
  sform.elements.source.replaceChildren(...Object.entries(s.sources).map(([k, v]) => new Option(v, k)));
  sform.elements.source.value = s.source;
  sform.elements.stop_timeout.value = s.stop_timeout;
  sform.querySelector('.error').textContent = '';
  const c = s.container;
  $('container-row').hidden = !c;
  if (c) $('container-row').querySelector('span').textContent = `Leagues on ports ${c.LEAGUE_PORTS} · panel on ${c.PANEL_PORT}`;
  $('versions').replaceChildren(...Object.entries(state.versions).map(([k, v]) => {
    const row = el('div', 'version'), b = el('button', '', v.installed ? 'Update' : 'Install');
    b.type = 'button';
    b.onclick = () => run(async () => {
      await saveSettings();                       // so it downloads from the source picked above
      await act('update_gamecast', { version: k });
      $('settings-dialog').close();
    });
    row.append(el('span', '', `${v.label} · ${v.installed ? 'installed' : 'not installed, ' + v.size}`), b);
    return row;
  }));
  $('settings-dialog').showModal();
});
const saveSettings = () => act('save_settings',
  { source: sform.elements.source.value, stop_timeout: sform.elements.stop_timeout.value });
sform.onsubmit = async e => {
  e.preventDefault();
  try { await saveSettings(); $('settings-dialog').close(); poll(); } catch (err) {
    sform.querySelector('.error').textContent = err.message;
  }
};

// ---------------------------------------------------------------- the Docker container's settings
const cform = $('container-form'), cfield = cform.elements;
$('container-open').onclick = () => run(async () => {
  const { config, zones } = await act('get_container');
  $('settings-dialog').close();
  $('zones').replaceChildren(...zones.map(z => new Option(z, z)));
  for (const f of cfield) {
    if (!f.name) continue;
    if (f.type === 'checkbox') f.checked = config[f.name]; else f.value = config[f.name];
  }
  cform.querySelector('.error').textContent = '';
  cform.querySelector('details').open = false;
  countPorts();
  $('container-dialog').showModal();
});
function countPorts() {
  const n = cfield.league_to.value - cfield.league_from.value + 1;
  $('league-count').textContent = n > 0 ? `Room for ${n} league${n === 1 ? '' : 's'}, one port each` : '';
}
cfield.league_from.oninput = cfield.league_to.oninput = countPorts;
cform.addEventListener('invalid', e => {
  if (cform.querySelector('details').contains(e.target)) cform.querySelector('details').open = true;
}, true);

cform.onsubmit = async e => {
  e.preventDefault();
  const error = cform.querySelector('.error'), config = {};
  error.textContent = '';
  for (const f of cfield) if (f.name) config[f.name] = f.type === 'checkbox' ? f.checked : f.value;
  const send = async confirmed => {
    try { return await act('save_container', { config, confirmed }); } catch (err) {
      if (!err.confirm) throw err;
      return await say(err.confirm, { yes: 'Save and restart', no: 'Go back' }) ? send(true) : null;
    }
  };
  try {
    const saved = await send(false);
    if (!saved) return;
    $('container-dialog').close();
    if (saved.unchanged) return;
    // Behind a reverse proxy the address in the browser stays as it is.
    const here = location.port || (location.protocol === 'https:' ? '443' : '80');
    moving = saved.panel_port !== saved.old_port && here === saved.old_port
      ? `${location.protocol}//${location.hostname}:${saved.panel_port}/` : '';
    poll();
  } catch (err) { if (!err.signedOut) error.textContent = err.message; }
};

function renderContainer(c) {
  const note = $('container-note'), closed = localStorage.getItem('gamehost-container');
  if (!c || !c.id || (c.state !== 'applying' && closed === c.id)) { note.hidden = true; return; }
  const text = note.querySelector('p');
  text.textContent = {
    applying: 'Restarting with the new container settings. This can take a minute or two.',
    done: 'The new container settings are in use.',
    failed: "The new container settings didn't work. " + c.message,
  }[c.state];
  if (c.state === 'applying' && moving) {
    const link = el('a', '', moving);
    link.href = moving;
    text.append(' The panel moves to ', link, '. If that never answers, come back to this address.');
  }
  $('container-note-close').hidden = c.state === 'applying';
  $('container-note-close').onclick = () => { localStorage.setItem('gamehost-container', c.id); note.hidden = true; };
  note.hidden = false;
}

// ---------------------------------------------------------------- theme
const setTheme = light => document.documentElement.classList.toggle('light', light);
setTheme(localStorage.getItem('gamehost-theme') === 'light');
$('theme').onclick = () => {
  const light = !document.documentElement.classList.contains('light');
  setTheme(light);
  localStorage.setItem('gamehost-theme', light ? 'light' : 'dark');
};

poll();

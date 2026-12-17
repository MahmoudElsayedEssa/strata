'use strict';
// Strata page, part 1 (step 7s): top bar, Device, New run. Live, Runs and Findings come in the next step.
// Everything the person sees is built with createElement and textContent: text from the server or the device is
// never read as markup. Every call goes to a relative address (the token is in the page path), and the page never
// sends the command line's blanket answer: a first run on a phone is asked in the dialog.
{
const PLACES = ['device', 'new-run', 'live', 'runs', 'findings'];
const STRESSORS = [
  ['rotation', 'Rotation'], ['dark_mode', 'Dark mode'], ['font_size', 'Large font'], ['large_screen', 'Large screen'],
  ['background', 'Send the app to the background'], ['dont_keep_activities', 'Do not keep activities'],
  ['offline', 'Network off'], ['permission_revoke', 'Take a permission away'], ['process_death', 'Kill the app process'],
];
const CHECK_ORDER = ['failure', 'warning', 'ok'];
const CHECK_LOOK = { ok: ['passed', 'ok', 'OK'], warning: ['aborted', 'warn', 'Warning'], failure: ['found', 'fail', 'Failed'] };
const RUN_STATUS = { running: ['running', 'Running'], completed: ['passed', 'Completed'], stopped: ['notrun', 'Stopped'],
  interrupted: ['aborted', 'Interrupted'], refused: ['notrun', 'Refused'] };
const BACKEND_WORD = { test: 'Test backend', production: 'Production', unknown: 'Unknown backend' };
const RULE_WORD = {
  test: 'Every recipe can run.',
  production: 'Only no-tap recipes can run: Strata never taps on production.',
  unknown: 'Treated like production until the calls are seen: no-tap recipes only.',
};
const MAX_SCREENS_SHOWN = 60;
const own = (table, key, fallback) => (Object.prototype.hasOwnProperty.call(table, key) ? table[key] : fallback);

const S = {
  device: null, deviceBusy: true, deviceError: null, checkedAt: null,
  catalogue: [], catalogueError: null, recipes: [], recipeProblems: [], plans: [], running: [], lastRun: null,
  sel: { screens: [], recipes: null, custom: {}, events: '', seed: '', limit: '', captures: 'normal', ack: false, query: '' },
  estimate: null, estimateError: null, estimating: false, estimateSeq: 0, estimateTimer: null,
  starting: false, asked: null, startError: null, restoreResult: null, restoring: false, showCommand: false,
  planNote: null, planError: null,
};
const N = {};

const $ = (selector, root = document) => root.querySelector(selector);

// -- building elements ---------------------------------------------------------------------------

const PROPS = new Set(['checked', 'disabled', 'value', 'hidden', 'selected', 'open']);
function append(el, kids) {
  for (const kid of kids) {
    if (kid == null || kid === false) continue;
    if (Array.isArray(kid)) append(el, kid);
    else el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
}
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === false || value == null) continue;
      if (/^on./i.test(key) && key !== 'on') throw new Error('An element gets no event attribute: ' + key);
      if (key === 'style') throw new Error('An element gets no style attribute.');
      if (key === 'class') el.className = value;
      else if (key === 'on') for (const [name, fn] of Object.entries(value)) el.addEventListener(name, fn);
      else if (PROPS.has(key)) el[key] = value;
      else el.setAttribute(key, value === true ? '' : String(value));
    }
  }
  append(el, kids);
  return el;
}
const fill = (el, ...kids) => { el.replaceChildren(); append(el, kids); };
const glyph = key => h('i', { class: 'st-glyph st-glyph-' + key, 'aria-hidden': 'true' });
const badge = (key, label) => h('span', { class: 'st-status st-status-' + key }, glyph(key), label);
const mono = text => h('span', { class: 'mono' }, text);
const fmt = n => (n == null ? '-' : Number(n).toLocaleString('en-US'));
const secs = s => (s < 90 ? Math.round(s) + ' s' : Math.round(s / 60) + ' min');
const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);

function backendBadge(cls, small) {
  if (!cls) return null;
  const word = own(BACKEND_WORD, cls, BACKEND_WORD.unknown);
  const title = cls === 'test' ? 'Every recipe is allowed' : 'No-tap recipes only';
  return h('span', { class: 'st-backend st-backend-' + (Object.prototype.hasOwnProperty.call(BACKEND_WORD, cls) ? cls : 'unknown'), title }, h('span', null, word));
}

function toast(message) {
  const el = h('div', { class: 'toast', role: 'status' }, message);
  $('#toasts').append(el);
  setTimeout(() => el.remove(), 4000);
}
function copy(text) {
  const done = () => toast('Copied');
  const failed = () => toast('Copying is not allowed here: select the text instead');
  if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, failed);
  else failed();
}
const cmd = text => h('div', { class: 'st-cmd' }, h('code', null, text),
  h('button', { class: 'st-copy', type: 'button', on: { click: () => copy(text) } }, 'Copy'));
function keepFocus(draw) {
  const id = document.activeElement && document.activeElement.id;
  draw();
  const again = id && document.getElementById(id);
  if (again) again.focus();
}

// -- talking to the server -----------------------------------------------------------------------

async function api(path, body) {
  const init = body === undefined ? { headers: { Accept: 'application/json' } }
    : { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(body) };
  let response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    return { ok: false, status: 0, data: { error: 'Strata could not be reached. Is the command that opened this page still running?' } };
  }
  let data = null;
  try {
    data = await response.json();
  } catch (error) {
    data = null;
  }
  return { ok: response.ok, status: response.status, data };
}
const errorText = r => (r.data && r.data.error) || ('Strata answered with status ' + r.status + '.');

// -- what the device says ------------------------------------------------------------------------

const deviceFacts = () => (S.device && S.device.device) || null;
const appFacts = () => (S.device && S.device.app) || null;
const backendFacts = () => (S.device && S.device.backend) || null;
const pending = () => (S.device && S.device.pending) || [];
const deviceReady = () => !!(deviceFacts() && appFacts() && appFacts().debuggable !== false);
const backendClass = () => (backendFacts() && backendFacts().class) || 'unknown';
const restricted = () => !backendFacts() || backendFacts().class !== 'test';

async function refreshDevice(launch) {
  const before = backendClass();
  S.deviceBusy = true;
  S.deviceError = null;
  drawEverything();
  const r = await api(launch ? 'api/device/launch' : 'api/device', launch ? {} : undefined);
  S.deviceBusy = false;
  if (r.ok && r.data) {
    S.device = r.data;
    S.checkedAt = new Date();
    if (backendClass() !== before) S.sel.ack = false;
  } else {
    S.deviceError = errorText(r);
  }
  drawEverything();
  scheduleEstimate();
}
async function refreshRuns() {
  const r = await api('api/runs');
  if (r.ok && r.data && Array.isArray(r.data.running)) {
    const before = S.running.length;
    S.running = r.data.running.filter(run => run.status === 'running');
    drawTop();
    if (before !== S.running.length) { drawBanner(); drawPlace(); }
    if (before > 0 && S.running.length === 0) refreshDevice(false);
  }
}
async function restoreNow() {
  if (S.restoring || S.running.length) return;
  S.restoring = true;
  drawEverything();
  const r = await api('api/restore', {});
  S.restoring = false;
  S.restoreResult = r.data && r.ok ? r.data : { error: errorText(r) };
  if (r.ok && r.data && r.data.exitCode === 0) toast('Device put back: ' + plural(r.data.putBack.length, 'change', 'changes') + ' restored');
  await refreshDevice(false);
}

// -- top bar and banner --------------------------------------------------------------------------

function drawTop() {
  const chips = [];
  if (S.running.length) {
    const first = S.running[0];
    const where = first.current && first.current.test ? ' (' + first.current.test + ')' : '';
    chips.push(h('a', { class: 'st-chip st-chip-live', href: '#live' }, glyph('running'), 'Run going' + where));
  }
  const d = deviceFacts();
  if (S.deviceBusy && !S.device) {
    chips.push(h('span', { class: 'st-chip' }, 'Checking the device'));
  } else if (!d) {
    chips.push(h('span', { class: 'st-chip', title: 'See the Device place for why' }, h('b', null, 'No device')));
  } else {
    chips.push(h('span', { class: 'st-chip', title: d.serial }, h('b', null, d.model),
      h('span', { class: 'st-chip-meta' }, 'API ' + d.api + ' · ' + (d.emulator ? 'emulator' : 'phone'))));
    const a = appFacts();
    if (a) {
      chips.push(h('span', { class: 'st-chip' }, h('b', { class: 'st-mono' }, a.package),
        h('span', { class: 'st-chip-meta' }, (a.versionName || 'unknown version') + (a.debuggable ? ' · debuggable' : ' · not debuggable'))));
    }
    chips.push(backendBadge(backendClass()));
  }
  fill($('#context'), chips);
}

function drawBanner() {
  const waiting = pending();
  const banner = $('#banner');
  if (!deviceFacts() || !waiting.length) { fill(banner); return; }
  const going = S.running.length > 0;
  const words = going
    ? [h('b', null, 'A run is going.'), ' The device shows ' + plural(waiting.length, 'change', 'changes') + ' while it runs: ' + waiting.map(x => x.key).join(', ') +
      '. They are put back when it ends; Restore now waits until then.']
    : [h('b', null, 'Device not restored.'), ' ' + plural(waiting.length, 'change', 'changes') +
      ' from an earlier run ' + (waiting.length === 1 ? 'is' : 'are') + ' waiting: ' + waiting.map(x => x.key).join(', ') + '.'];
  fill(banner, h('div', { class: 'st-banner', role: 'status' }, glyph(going ? 'running' : 'aborted'), h('span', null, words),
    h('a', { class: 'st-btn st-btn-sm', href: '#device' }, 'Show changes'),
    h('button', { class: 'st-btn st-btn-sm st-btn-primary', type: 'button', disabled: S.restoring || S.running.length > 0, on: { click: restoreNow } },
      S.restoring ? 'Putting back' : 'Restore now')));
}

// -- Device --------------------------------------------------------------------------------------

function pagehead(title, ...rest) {
  return h('div', { class: 'pagehead' }, h('h1', null, title), rest.length ? h('p', null, rest) : null);
}
function emptyArt() {
  return h('div', { class: 'st-empty-art', 'aria-hidden': 'true' }, h('i'), h('i'), h('i'), h('i'));
}
function factList(rows) {
  const list = h('dl', { class: 'facts' });
  for (const [name, value] of rows) list.append(h('dt', null, name), h('dd', null, value));
  return list;
}

function checkRow(c) {
  const [shape, tone, word] = own(CHECK_LOOK, c.state, CHECK_LOOK.warning);
  return h('div', { class: 'st-check st-check-' + tone }, glyph(shape), h('span', { class: 'st-check-title' }, c.title),
    h('span', { class: 'check-state' }, word),
    c.detail ? h('span', { class: 'st-check-detail' }, c.detail) : null,
    c.fix ? h('div', { class: 'st-check-fix' }, h('span', { class: 'note-line' }, 'What to do: ' + c.fix)) : null);
}

function backendSection() {
  const b = backendFacts();
  if (!b) return null;
  const cls = b.class || 'unknown';
  const evidence = b.evidence || [];
  const body = [h('p', null, h('b', null, own(RULE_WORD, cls, RULE_WORD.unknown)), cls === 'unknown' ? '' : ' Decided from the hosts the app called after it started.')];
  if (evidence.length) {
    const table = h('table', { class: 'st-table' },
      h('thead', null, h('tr', null, h('th', null, 'Host called'), h('th', null, 'Kind'), h('th', { class: 'st-n' }, 'Calls'))),
      h('tbody', null, evidence.map(e => h('tr', null, h('td', { class: 'mono' }, e.host), h('td', null, e.kind), h('td', { class: 'st-n' }, fmt(e.calls))))));
    body.push(h('div', { class: 'scroll' }, table));
  } else {
    body.push(h('p', { class: 'muted' }, 'No calls were seen yet.'));
    body.push(h('div', null, h('button', { class: 'st-btn', type: 'button', disabled: S.deviceBusy || !appFacts(), on: { click: () => refreshDevice(true) } },
      S.deviceBusy ? 'Watching the first calls' : 'Open the app and watch its calls')));
  }
  if (b.note) body.push(h('p', { class: 'small muted' }, b.note));
  return h('section', { class: 'section' },
    h('div', { class: 'sechead' }, h('h2', null, 'Backend'), backendBadge(cls)),
    h('div', { class: 'st-card' }, h('div', { class: 'st-card-body list' }, body)));
}

function pendingSection() {
  const waiting = pending();
  if (!waiting.length && !S.restoreResult) return null;
  const parts = [];
  if (waiting.length) {
    parts.push(h('div', { class: 'sechead' }, h('h2', null, 'Waiting to be put back'), h('span', null, S.running.length ? 'While a run is going' : 'From a run that ended without restoring')));
    parts.push(h('div', { class: 'st-card scroll' }, h('table', { class: 'st-table' },
      h('thead', null, h('tr', null, h('th', null, 'Change'), h('th', null, 'It was'))),
      h('tbody', null, waiting.map(x => h('tr', null, h('td', null, x.key), h('td', { class: 'mono' }, String(x.original))))))));
    parts.push(h('div', { class: 'row' },
      h('button', { class: 'st-btn st-btn-primary', type: 'button', disabled: S.restoring || S.running.length > 0, on: { click: restoreNow } }, S.restoring ? 'Putting back' : 'Restore now'),
      S.running.length ? h('span', { class: 'small muted' }, 'A run is going; this waits until it ends.') : null,
      h('span', { class: 'small muted' }, 'The same as'), cmd('strata restore')));
  }
  const result = S.restoreResult;
  if (result) {
    if (result.error) {
      parts.push(h('div', { class: 'st-callout st-callout-danger', role: 'alert' }, glyph('found'), h('span', { class: 'st-callout-title' }, 'Restore failed'), h('span', null, result.error)));
    } else if (result.problems && result.problems.length) {
      parts.push(h('div', { class: 'st-callout st-callout-danger', role: 'alert' }, glyph('found'),
        h('span', { class: 'st-callout-title' }, 'Some changes stayed on the device'),
        h('ul', { class: 'small' }, result.problems.map(p => h('li', null, p.key + ': expected ' + p.expected + ', found ' + p.actual)))));
    } else {
      parts.push(h('div', { class: 'st-callout', role: 'status' }, glyph('passed'), h('span', { class: 'st-callout-title' }, 'Device put back'),
        h('span', null, plural(result.putBack.length, 'change', 'changes') + ' restored and read back.')));
    }
  }
  return h('section', { class: 'section' }, parts);
}

function drawDevice() {
  const root = $('#device');
  const d = deviceFacts(), a = appFacts(), s = S.device;
  const checked = S.deviceBusy ? 'Checking' : (S.checkedAt ? 'Checked at ' + S.checkedAt.toTimeString().slice(0, 8) + '.' : '');
  const head = h('div', { class: 'pagehead' }, h('h1', null, 'Device'), h('p', null, checked + ' '),
    h('button', { class: 'st-btn st-btn-sm', type: 'button', disabled: S.deviceBusy, on: { click: () => refreshDevice(false) } }, 'Check again'));
  const parts = [head];
  if (S.deviceError) {
    parts.push(h('div', { class: 'st-callout st-callout-danger', role: 'alert' }, glyph('found'), h('span', { class: 'st-callout-title' }, 'The device could not be checked'), h('span', null, S.deviceError)));
  }
  if (!s) {
    if (!S.deviceError) parts.push(h('p', { class: 'loading' }, 'Checking the device and the app'));
    fill(root, parts);
    return;
  }
  if (!d) {
    parts.push(h('div', { class: 'st-card' }, h('div', { class: 'st-empty' }, emptyArt(), h('div', { class: 'st-empty-title' }, 'No device is ready'),
      h('div', { class: 'st-empty-text' }, 'Plug in a phone with USB debugging on, or start an emulator. Strata uses the one adb sees. The checks below say what is missing.'),
      cmd('adb devices'))));
  } else {
    parts.push(h('div', { class: 'grid2' },
      h('div', { class: 'st-card' }, h('div', { class: 'st-card-head' }, h('h3', null, d.model), h('span', { class: 'spacer' }), h('span', { class: 'muted small mono' }, d.serial)),
        h('div', { class: 'st-card-body' }, factList([['Maker', d.manufacturer || 'unknown'], ['Android', d.android + ' (API ' + d.api + ')'],
          ['Kind', d.emulator ? 'Emulator' : 'Phone'], ['Battery', d.batteryLevel == null ? 'unknown' : d.batteryLevel + '%']]))),
      h('div', { class: 'st-card' }, h('div', { class: 'st-card-head' }, h('h3', null, 'App'), h('span', { class: 'spacer' }),
        a ? (a.debuggable ? badge('passed', 'Debuggable') : badge('found', 'Not debuggable')) : badge('notrun', 'Not found')),
        h('div', { class: 'st-card-body' }, a ? factList([['Package', mono(a.package)], ['Version', (a.versionName || 'unknown') + ' (' + (a.versionCode == null ? 'unknown' : a.versionCode) + ')'],
          ['Starts with', mono(a.launcher || 'unknown')]]) : h('p', { class: 'muted' }, 'The app is not on this device. The checks below say what to do.')))));
    parts.push(backendSection());
  }
  const checks = (s.checks || []).slice().sort((x, y) => CHECK_ORDER.indexOf(x.state) - CHECK_ORDER.indexOf(y.state));
  parts.push(h('section', { class: 'section' },
    h('div', { class: 'sechead' }, h('h2', null, 'Checks'), h('span', null, checks.filter(c => c.state === 'ok').length + ' of ' + checks.length + ' ok')),
    h('div', { class: 'st-card' }, checks.map(checkRow)), cmd('strata doctor')));
  parts.push(pendingSection());
  fill(root, parts);
}

// -- New run: the choices ------------------------------------------------------------------------

const recipeBy = name => S.recipes.find(r => r.name === name);
const refused = r => restricted() && r.noTap !== true;
const pool = () => S.catalogue.filter(x => !(x.open && x.open.kind === 'app'));
const wholeApp = () => S.catalogue.find(x => x.open && x.open.kind === 'app');
const customOn = () => Object.keys(S.sel.custom).length > 0;
function defaultRecipes() {
  const names = S.recipes.map(r => r.name);
  if (restricted()) {
    const quiet = S.recipes.filter(r => r.noTap === true).map(r => r.name);
    return quiet.includes('sweep') ? ['sweep'] : quiet.slice(0, 1);
  }
  return ['taps', 'restore'].filter(name => names.includes(name));
}
function chosenRecipes() {
  return (S.sel.recipes || defaultRecipes()).map(recipeBy).filter(r => r && !refused(r)).map(r => r.name);
}
const MAX_SEED = 9007199254740991;
const MAX_EVENTS = 1000000;
const MAX_MINUTES = 10080;
// One rule for each number the form takes; the same text is read the same way by the field, the command and the request.
const wholeNumber = (text, low, high) => (/^[0-9]{1,16}$/.test(text) && Number(text) >= low && Number(text) <= high ? Number(text) : null);
const eventsValue = text => wholeNumber(text, 1, MAX_EVENTS);
const seedValue = text => wholeNumber(text, 0, MAX_SEED);
const minutesValue = text => (/^([0-9]+\.?[0-9]*|\.[0-9]+)$/.test(text) && Number(text) > 0 && Number(text) <= MAX_MINUTES ? Number(text) : null);
const eventsOk = text => text === '' || eventsValue(text) !== null;
const seedOk = text => text === '' || seedValue(text) !== null;
const limitOk = text => text === '' || minutesValue(text) !== null;
const RANGE_HINT = {
  events: 'Use a whole number from 1 to ' + MAX_EVENTS + '.', seed: 'Use a whole number from 0 to ' + MAX_SEED + '.',
  limit: 'Use a number above 0, at most ' + MAX_MINUTES + '.',
};

function customRecipe() {
  const stressors = {};
  for (const [key] of STRESSORS) if (S.sel.custom[key]) stressors[key] = S.sel.custom[key];
  const quiet = restricted();
  return {
    name: 'custom', description: 'Stressors chosen on the page.', noTap: quiet, events: eventsValue(S.sel.events) || 600, burst: 60, throttleMs: 250,
    mix: quiet ? { scroll: 85, back: 15 } : { tap: 60, scroll: 30, back: 10 }, stressors,
  };
}

const SAFE_WORD = /^[A-Za-z0-9_.:@%+=,\/-]+$/;
const APOSTROPHE = String.fromCharCode(39);
const quote = text => (SAFE_WORD.test(text) ? text : APOSTROPHE + text.split(APOSTROPHE).join(APOSTROPHE + '\\' + APOSTROPHE + APOSTROPHE) + APOSTROPHE);

function buildCommand() {
  const parts = ['strata run'];
  for (const id of S.sel.screens) parts.push('--screen ' + quote(id));
  for (const name of chosenRecipes()) parts.push('--recipe ' + quote(name));
  if (customOn()) parts.push('--recipe custom.json');
  const events = eventsValue(S.sel.events);
  if (events) parts.push('--events ' + events);
  if (seedValue(S.sel.seed) !== null) parts.push('--seed ' + seedValue(S.sel.seed));
  const limit = minutesValue(S.sel.limit);
  if (limit) parts.push('--max-minutes ' + limit);
  if (S.sel.captures === 'none') parts.push('--no-captures');
  if (restricted() && S.sel.ack) parts.push('--allow-production-backend');
  return parts.join(' ');
}

function requestBody() {
  const body = {
    screens: S.sel.screens.slice(), recipes: chosenRecipes(), noCaptures: S.sel.captures === 'none',
    allowProductionBackend: restricted() && S.sel.ack,
  };
  const events = eventsValue(S.sel.events);
  if (events) body.events = events;
  if (seedValue(S.sel.seed) !== null) body.seed = seedValue(S.sel.seed);
  const limit = minutesValue(S.sel.limit);
  if (limit) body.maxMinutes = limit;
  return body;
}

function badNumbers() {
  return !eventsOk(S.sel.events) || !seedOk(S.sel.seed) || !limitOk(S.sel.limit);
}

function startReasons() {
  const why = [];
  if (!deviceFacts()) why.push('Connect a device first.');
  else if (!appFacts()) why.push('The app is not on the device.');
  else if (appFacts().debuggable === false) why.push('The app is not debuggable.');
  if (S.running.length) why.push('A run is going on this device.');
  if (badNumbers()) why.push('Events, seed and time limit need numbers in range: see the hints under them.');
  if (!S.sel.screens.length) why.push('Pick at least one screen.');
  else if (!chosenRecipes().length && !customOn()) why.push('Pick at least one recipe.');
  if (customOn()) why.push('A custom recipe is not sent by the page yet: save it as a file and use the command.');
  if (deviceFacts() && restricted() && !S.sel.ack) why.push('Tick the acknowledgement for the ' + backendClass() + ' backend.');
  if (S.starting) why.push('Starting.');
  return why;
}

// -- New run: drawing ----------------------------------------------------------------------------

function screenMatches() {
  const query = S.sel.query.trim().toLocaleLowerCase();
  if (query) {
    return pool().filter(x => [x.id, x.name].concat(x.keywords || []).some(t => String(t).toLocaleLowerCase().includes(query)));
  }
  const chosen = new Set(S.sel.screens);
  return pool().filter(x => chosen.has(x.id)).concat(pool().filter(x => !chosen.has(x.id)));
}

function toggleScreen(id, on) {
  const whole = wholeApp();
  const next = new Set(S.sel.screens.filter(x => !whole || x !== whole.id));
  if (on) next.add(id); else next.delete(id);
  S.sel.screens = Array.from(next);
  changed();
}

function drawPicker() {
  const whole = wholeApp();
  const all = !!(whole && S.sel.screens.includes(whole.id));
  const rows = screenMatches().slice(0, MAX_SCREENS_SHOWN).map(x => h('label', { class: 'st-picker-item' },
    h('input', { type: 'checkbox', class: 'st-check-box', id: 'scr-' + x.id, checked: S.sel.screens.includes(x.id), disabled: all,
      on: { change: e => toggleScreen(x.id, e.target.checked) } }),
    h('span', null, x.name || x.id, h('small', null, x.id)),
    x.confirm === 'unconfirmed' ? h('span', { class: 'st-unconfirmed', title: 'Strata can open it but cannot prove it showed' }, 'not confirmed') : h('span')));
  const shown = screenMatches().length;
  fill(N.pickerList, S.catalogueError ? h('p', { class: 'st-withheld' }, S.catalogueError)
    : rows.length ? rows : h('p', { class: 'st-withheld' }, S.catalogue.length ? 'No screen matches.' : 'Loading the screens'));
  fill(N.pickerWhole, whole ? h('label', { class: 'st-picker-item whole' },
    h('input', { type: 'checkbox', class: 'st-check-box', id: 'scr-whole', checked: all,
      on: { change: e => { S.sel.screens = e.target.checked ? [whole.id] : []; changed(); } } }),
    h('span', null, 'Whole app', h('small', null, 'Input can go anywhere in the app')), h('span')) : null);
  fill(N.pickerFoot, h('span', null, all ? 'Whole app' : S.sel.screens.length + ' selected' + (shown > MAX_SCREENS_SHOWN ? ' · showing ' + MAX_SCREENS_SHOWN + ' of ' + shown : '')),
    S.sel.screens.length ? h('a', { href: '#new-run', on: { click: e => { e.preventDefault(); S.sel.screens = []; changed(); } } }, 'Clear') : null);
  N.screenCount.textContent = fmt(pool().length) + ' in the catalogue';
}

function toggleRecipe(r) {
  if (refused(r)) { toast('Taps are never sent to a ' + backendClass() + ' backend'); return; }
  const now = new Set(chosenRecipes());
  if (now.has(r.name)) now.delete(r.name); else now.add(r.name);
  S.sel.recipes = S.recipes.map(x => x.name).filter(x => now.has(x));
  changed();
}

function drawRecipes() {
  const chosen = new Set(chosenRecipes());
  const cards = S.recipes.map(r => {
    const off = refused(r);
    const layers = STRESSORS.map(([key, label]) => h('i', { class: r.stressors && r.stressors[key] > 0 ? 'on' : null, title: label }));
    return h('button', { class: 'st-recipe', type: 'button', role: 'checkbox', id: 'rec-' + r.name, 'aria-checked': String(chosen.has(r.name)),
      'aria-disabled': off ? 'true' : null, on: { click: () => toggleRecipe(r) } },
      h('span', { class: 'st-recipe-name' }, r.name), r.noTap ? h('span', { class: 'st-notap' }, 'No taps') : null,
      h('span', { class: 'st-recipe-desc' }, r.description || ''),
      off ? h('span', { class: 'st-recipe-why' }, 'Taps are not allowed on a ' + backendClass() + ' backend')
        : h('span', { class: 'st-recipe-layers', title: 'Stressors it uses' }, layers),
      h('span', { class: 'small muted' }, fmt(r.events) + ' events'));
  });
  fill(N.recipeCards, cards.length ? cards : h('p', { class: 'muted' }, 'Loading the recipes'));
  fill(N.recipeNote, S.recipeProblems.length ? 'Recipe files that could not be read: ' + S.recipeProblems.map(p => p.file).join(', ') + '.' : null);
  N.recipeHint.textContent = restricted() && deviceFacts() ? 'No-tap only on this backend' : 'Pick one or more';
}

function drawCustom() {
  const rows = STRESSORS.map(([key, label]) => {
    const rate = S.sel.custom[key];
    return h('div', { class: 'st-toggle-row' },
      h('input', { type: 'checkbox', class: 'st-toggle', id: 'str-' + key, 'aria-label': label, checked: !!rate,
        on: { change: e => { if (e.target.checked) S.sel.custom[key] = 0.3; else delete S.sel.custom[key]; changed(); } } }),
      h('span', null, label),
      h('input', { class: 'st-input st-input-mono st-rate', 'aria-label': label + ' rate, percent', inputmode: 'numeric', value: rate ? Math.round(rate * 100) + '%' : '0%',
        disabled: !rate, on: { change: e => {
          const n = parseInt(e.target.value, 10);
          if (n > 0) S.sel.custom[key] = Math.min(n, 100) / 100; else delete S.sel.custom[key];
          changed();
        } } }));
  });
  const extra = customOn() ? [h('div', { class: 'stage', role: 'note' },
    h('p', { class: 'note-line' }, 'The page cannot send a custom recipe yet. Save this as custom.json and run the command shown under Show command.'),
    h('pre', { class: 'recipe-json' }, JSON.stringify(customRecipe(), null, 2)))] : [];
  fill(N.customBody, rows, extra);
}

function planLines() {
  const lines = [];
  const events = eventsValue(S.sel.events);
  for (const id of S.sel.screens) {
    for (const name of chosenRecipes()) {
      const r = recipeBy(name);
      lines.push([id, name, events || (r && r.events)]);
    }
  }
  return lines;
}

function sum(parts, key) { return (parts || []).reduce((total, p) => total + (p[key] || 0), 0); }

function estimateBlock() {
  if (S.estimating) return h('p', { class: 'note-line', role: 'status' }, 'Estimating');
  if (S.estimateError) return h('p', { class: 'error-line', role: 'alert' }, S.estimateError);
  const e = S.estimate;
  if (!e) return h('p', { class: 'note-line' }, 'The estimate shows once a screen and a recipe are picked.');
  const t = e.estimate || {};
  const parts = t.parts || [];
  return h('div', { class: 'stage' },
    h('div', { class: 'estimate' }, h('span', null, 'Input (events x pace)'), h('span', null, secs(sum(parts, 'paceS'))),
      h('span', null, 'Burst boundaries'), h('span', null, secs(sum(parts, 'boundaryS'))),
      h('span', null, 'Opening screens'), h('span', null, secs(sum(parts, 'openS'))),
      h('span', { class: 'total' }, 'Estimate'), h('span', { class: 'total' }, 'about ' + secs(t.seconds || 0))),
    t.formula ? h('p', { class: 'note-line' }, 'Counted as ' + t.formula + '. It is an estimate.') : null,
    (e.refused || []).length ? h('div', null, h('span', { class: 'st-label' }, 'Left out here'),
      h('ul', { class: 'notes small' }, e.refused.map(x => h('li', null, x.test + ' (' + x.recipe + '): ' + x.reason)))) : null,
    h('div', null, h('span', { class: 'st-label' }, 'Skipped on this device'),
      (e.skipped || []).length ? h('ul', { class: 'notes small' }, e.skipped.map(x => h('li', null, x.stressor + ': ' + x.reason)))
        : h('p', { class: 'note-line' }, 'Nothing is skipped for these recipes.')),
    (e.captureNotes || []).length ? h('ul', { class: 'notes small' }, e.captureNotes.map(x => h('li', null, x))) : null);
}

function drawSide() {
  keepFocus(() => {
    const d = deviceFacts();
    const why = startReasons();
    const lines = planLines();
    const callouts = [];
    if (S.running.length) {
      callouts.push(h('div', { class: 'st-callout st-callout-warn', role: 'status' }, glyph('running'), h('span', { class: 'st-callout-title' }, 'A run is going on this device'),
        h('span', null, 'One run per device at a time. ', h('a', { href: '#live' }, 'Watch it'), ' or stop it first.')));
    }
    if (d && restricted()) {
      const production = backendClass() === 'production';
      callouts.push(h('div', { class: 'st-callout st-callout-hazard' }, glyph('aborted'),
        h('span', { class: 'st-callout-title' }, production ? 'This build talks to the production backend' : 'The backend is not known yet'),
        h('span', null, production ? 'Calls to a production host were seen.' : 'No calls were seen, so Strata treats it like production.',
          ' Strata will open, scroll and stress screens but never tap. Opening screens still makes the normal calls of the app.'),
        h('label', null, h('input', { type: 'checkbox', class: 'st-check-box', id: 'ack', checked: S.sel.ack,
          on: { change: e => { S.sel.ack = e.target.checked; changed(); } } }), 'I understand, run no-tap recipes only')));
    }
    const card = h('div', { class: 'st-card summary' },
      h('div', { class: 'st-card-head' }, h('h3', null, plural(lines.length, 'test', 'tests')), h('span', { class: 'spacer' }), d ? backendBadge(backendClass(), true) : null),
      h('div', { class: 'st-card-body' },
        lines.length ? h('div', { class: 'plan' }, lines.map((x, i) => h('div', null, h('span', { class: 'muted mono' }, i + 1), h('b', null, x[0] + ' · ' + x[1]), h('span', { class: 'muted' }, fmt(x[2])))))
          : h('p', { class: 'muted small' }, 'Tick screens and recipes to build the plan.'),
        estimateBlock(),
        d && !d.emulator ? h('p', { class: 'note-line' }, 'On a real phone Strata asks once before the first run and lists the settings it changes and puts back.') : null,
        h('button', { class: 'st-btn st-btn-primary', type: 'button', id: 'start-run', disabled: why.length > 0, on: { click: () => startRun(false) } }, S.starting ? 'Starting' : 'Start run'),
        S.startError ? h('p', { class: 'error-line', role: 'alert' }, S.startError) : null,
        why.length ? h('p', { class: 'why' }, why.join(' ')) : null,
        h('details', { open: S.showCommand, on: { toggle: e => { S.showCommand = e.target.open; } } }, h('summary', { class: 'small' }, 'Show command'),
          h('div', { class: 'top-gap' }, cmd(buildCommand()),
            h('p', { class: 'note-line' }, 'If you started strata ui with --profile or --runs, add the same to this command.')))));
    fill(N.side, callouts, card);
  });
}

function drawNewRunHead() {
  const d = deviceFacts(), a = appFacts();
  N.head.textContent = d ? d.model + ' · API ' + d.api + ' · ' + (d.emulator ? 'emulator' : 'phone') + (a ? ' · ' + a.package : '') : 'No device';
}

function drawPlans() {
  fill(N.planSelect, h('option', { value: '' }, S.plans.length ? 'Choose a plan' : 'No saved plans'), S.plans.map(name => h('option', { value: name }, name)));
  fill(N.planNote, S.planError ? h('span', { class: 'error-line', role: 'alert' }, S.planError) : S.planNote);
}

function drawNewRun() {
  ensureNewRun();
  drawNewRunHead();
  drawPicker();
  drawRecipes();
  drawCustom();
  drawPlans();
  drawSide();
}

function changed() {
  keepFocus(() => { drawPicker(); drawRecipes(); drawCustom(); });
  drawSide();
  scheduleEstimate();
}

function field(label, hint, input) {
  return h('label', { class: 'st-field' }, h('span', { class: 'st-label' }, label), input, h('span', { class: 'st-field-hint' }, hint));
}
function decimalText(text) {
  const cleaned = text.replace(/[^0-9.]/g, '');
  const dot = cleaned.indexOf('.');
  return dot < 0 ? cleaned : cleaned.slice(0, dot + 1) + cleaned.slice(dot + 1).replace(/\./g, '');
}
function digits(key, id, label, hint) {
  const note = h('span', { class: 'st-field-hint' }, hint);
  const show = () => {
    const ok = key === 'seed' ? seedOk : key === 'limit' ? limitOk : eventsOk;
    const bad = !ok(S.sel[key]);
    note.textContent = bad ? own(RANGE_HINT, key, 'Use a number in range.') : hint;
    note.className = bad ? 'st-field-hint error-line' : 'st-field-hint';
  };
  const input = h('input', { class: 'st-input st-input-mono', id, inputmode: 'numeric', value: S.sel[key], on: { input: e => {
    S.sel[key] = key === 'limit' ? decimalText(e.target.value) : e.target.value.replace(/\D/g, '');
    if (e.target.value !== S.sel[key]) e.target.value = S.sel[key];
    show();
    drawSide();
    scheduleEstimate();
  } } });
  N.checkers = (N.checkers || []).concat([show]);
  return h('label', { class: 'st-field' }, h('span', { class: 'st-label' }, label), input, note);
}

function ensureNewRun() {
  if (N.built) return;
  N.built = true;
  N.head = h('p');
  N.screenCount = h('span');
  N.pickerWhole = h('div');
  N.pickerList = h('div', { class: 'picker-list' });
  N.pickerFoot = h('div', { class: 'st-picker-foot' });
  N.recipeHint = h('span');
  N.recipeCards = h('div', { class: 'st-recipes' });
  N.recipeNote = h('p', { class: 'note-line' });
  N.customBody = h('div');
  N.side = h('aside', { class: 'sticky' });
  N.planSelect = h('select', { class: 'st-input', 'aria-label': 'Saved plans' });
  N.planNote = h('p', { class: 'note-line' });
  const search = h('input', { class: 'st-input', id: 'screen-search', type: 'search', placeholder: 'Search by name, id or keyword (English or Arabic)',
    'aria-label': 'Search screens', on: { input: e => { S.sel.query = e.target.value; drawPicker(); } } });
  const planName = h('input', { class: 'st-input', id: 'plan-name', 'aria-label': 'Plan name', placeholder: 'Name for the plan' });
  const caps = h('select', { class: 'st-input', id: 'f-caps', on: { change: e => { S.sel.captures = e.target.value; changed(); } } },
    h('option', { value: 'normal' }, 'For findings only'), h('option', { value: 'none' }, 'None'));
  const left = h('div', null,
    h('section', { class: 'section' }, h('div', { class: 'sechead' }, h('h2', null, 'Screens'), N.screenCount),
      h('div', { class: 'st-picker' }, h('div', { class: 'st-picker-search picker-tools' }, search), N.pickerWhole, N.pickerList, N.pickerFoot)),
    h('section', { class: 'section' }, h('div', { class: 'sechead' }, h('h2', null, 'Recipes'), N.recipeHint), N.recipeCards, N.recipeNote,
      h('details', { class: 'custom' }, h('summary', null, 'Custom: switch single stressors on and off'), N.customBody)),
    h('section', { class: 'section' }, h('h2', null, 'Limits'), h('div', { class: 'fields' },
      digits('events', 'f-events', 'Events per test', 'Blank: each recipe has its own'),
      digits('seed', 'f-seed', 'Seed', 'Blank: Strata draws one per test and keeps it'),
      digits('limit', 'f-limit', 'Time limit, min', 'Whole plan'),
      field('Captures', 'Screenshots can show account data', caps))),
    h('section', { class: 'section' }, h('h2', null, 'Plans'),
      h('div', { class: 'plan-tools' }, N.planSelect,
        h('button', { class: 'st-btn st-btn-sm', type: 'button', on: { click: loadPlan } }, 'Load'),
        planName, h('button', { class: 'st-btn st-btn-sm', type: 'button', on: { click: savePlan } }, 'Save plan')),
      N.planNote));
  fill($('#new-run'), h('div', { class: 'pagehead' }, h('h1', null, 'New run'), N.head), h('div', { class: 'cols' }, left, N.side));
}

// -- plans ---------------------------------------------------------------------------------------

async function loadPlans() {
  const r = await api('api/plans');
  S.plans = r.ok && r.data && Array.isArray(r.data.plans) ? r.data.plans : [];
  if (N.built) drawPlans();
}
async function savePlan() {
  S.planError = null;
  S.planNote = null;
  const name = $('#plan-name').value.trim();
  if (!name) S.planError = 'Give the plan a name first.';
  else if (!S.sel.screens.length || !chosenRecipes().length) S.planError = 'Pick at least one screen and one recipe first.';
  else if (customOn()) S.planError = 'A custom recipe cannot be saved in a plan by the page yet.';
  if (S.planError) { drawPlans(); return; }
  const r = await api('api/plans', Object.assign({ name }, requestBody()));
  if (r.ok) { S.planNote = 'Saved the plan ' + name + '.'; await loadPlans(); } else S.planError = errorText(r);
  drawPlans();
}
// What a plan file gives the Limits fields: only a whole number the field takes, else the field stays empty.
function planFields(plan, maxMinutes) {
  const tests = plan.tests;
  const same = (key, parse) => {
    const v = tests.length ? tests[0][key] : undefined;
    const text = typeof v === 'number' ? String(v) : '';
    return parse(text) !== null && tests.every(x => x[key] === v) ? text : '';
  };
  const uniform = key => tests.every(x => x[key] === tests[0][key]);
  const someWithoutSeed = tests.some(x => !Object.prototype.hasOwnProperty.call(x, 'seed'));
  const planSeed = someWithoutSeed && typeof plan.seed === 'number' && seedValue(String(plan.seed)) !== null ? String(plan.seed) : '';
  return {
    events: same('events', eventsValue), seed: same('seed', seedValue) || planSeed,
    limit: typeof maxMinutes === 'number' && minutesValue(String(maxMinutes)) !== null ? String(maxMinutes) : '',
    differ: !uniform('events') || !uniform('seed'),
    perTestMinutes: tests.some(x => x.maxMinutes != null),
  };
}
async function loadPlan() {
  S.planError = null;
  S.planNote = null;
  const name = N.planSelect.value;
  if (!name) { S.planError = 'Choose a plan to load.'; drawPlans(); return; }
  const r = await api('api/plans/' + encodeURIComponent(name));
  if (!r.ok || !r.data || !r.data.plan || !Array.isArray(r.data.plan.tests)) {
    S.planError = r.ok ? 'That plan could not be read.' : errorText(r);
    drawPlans();
    return;
  }
  const tests = r.data.plan.tests;
  const screens = [], names = [];
  let inline = 0;
  for (const t of tests) {
    if (!screens.includes(t.screen)) screens.push(t.screen);
    if (typeof t.recipe === 'string') { if (!names.includes(t.recipe)) names.push(t.recipe); } else inline += 1;
  }
  S.sel.screens = screens;
  S.sel.recipes = names;
  S.sel.custom = {};
  const fields = planFields(r.data.plan, r.data.maxMinutes);
  S.sel.events = fields.events;
  S.sel.seed = fields.seed;
  S.sel.limit = fields.limit;
  for (const [key, id] of [['events', 'f-events'], ['seed', 'f-seed'], ['limit', 'f-limit']]) $('#' + id).value = S.sel[key];
  $('#plan-name').value = name;
  N.checkers.forEach(show => show());
  changed();
  const shown = planLines().length;
  const leftOut = names.filter(n => !recipeBy(n) || refused(recipeBy(n)));
  const grid = inline === 0 && tests.length === screens.length * names.length &&
    tests.every((a, i) => tests.findIndex(b => b.screen === a.screen && b.recipe === a.recipe) === i);
  const notes = ['Loaded the plan ' + name + ': ' + plural(shown, 'test', 'tests') + ' (screens times recipes), as the plan card shows.'];
  if (!grid) notes.push('The file ' + (tests.length === shown ? 'has the same number of tests but ' : 'has ' + plural(tests.length, 'test', 'tests') + ' and ') +
    'is not a plain grid of screens and recipes; the page runs every screen with every recipe.');
  if (leftOut.length) notes.push('Recipes left out: ' + leftOut.join(', ') + ' (not a built-in recipe name, or not allowed on this backend).');
  if (inline) notes.push(plural(inline, 'test', 'tests') + ' with a recipe written inside the plan left out; run the plan file from the command line for those.');
  const lost = [];
  if (fields.differ) lost.push('events and seeds that differ per test');
  if (fields.perTestMinutes) lost.push('time limits on single tests');
  if (lost.length) notes.push(lost.join(' and ').replace(/^./, c => c.toUpperCase()) + ' do not carry over.');
  if (!fields.seed) notes.push('Seeds are drawn again unless you type one.');
  S.planNote = notes.join(' ');
  drawPlans();
}

// -- estimate and start --------------------------------------------------------------------------

function scheduleEstimate() {
  clearTimeout(S.estimateTimer);
  S.estimateSeq += 1;
  const ready = deviceReady() && S.sel.screens.length && chosenRecipes().length && !customOn();
  if (!ready) {
    S.estimate = null;
    S.estimateError = null;
    S.estimating = false;
    if (N.built) drawSide();
    return;
  }
  S.estimating = true;
  if (N.built) drawSide();
  S.estimateTimer = setTimeout(runEstimate, 300);
}
async function runEstimate() {
  const mine = S.estimateSeq;
  const r = await api('api/estimate', requestBody());
  if (mine !== S.estimateSeq) return;
  S.estimating = false;
  S.estimate = r.ok ? r.data : null;
  S.estimateError = r.ok ? null : errorText(r);
  drawSide();
}

async function startRun(consented, asked) {
  if (S.starting) return;
  if (consented && !asked) return;
  const body = Object.assign({}, consented ? asked : requestBody());
  if (consented) body.consent = true;
  S.starting = true;
  S.startError = null;
  drawSide();
  const r = await api('api/runs', body);
  S.starting = false;
  if (r.status === 409 && r.data && Array.isArray(r.data.consentNeeded)) {
    S.asked = Object.assign({}, body);
    delete S.asked.consent;
    drawSide();
    openConsent(r.data.consentNeeded);
    return;
  }
  S.asked = null;
  if (!r.ok) {
    S.startError = errorText(r);
    drawSide();
    return;
  }
  S.lastRun = r.data.runId;
  S.sel.ack = false;
  toast('Run ' + r.data.runId + ' started');
  await refreshRuns();
  location.hash = '#live';
  drawPlace();
}

function phoneName(d) {
  return (d && [d.model, d.serial && '(' + d.serial + ')'].filter(Boolean).join(' ')) || 'the connected phone';
}
function openConsent(keys) {
  const dialog = $('#consent');
  fill(dialog, h('h2', { id: 'consent-title' }, 'First run on this phone'),
    h('p', null, h('b', null, 'Phone: '), mono(phoneName(deviceFacts()))),
    h('p', null, 'Strata changes these settings during a run and puts each one back afterwards. It asks once for each phone.'),
    h('ul', null, keys.length ? keys.map(k => h('li', { class: 'mono' }, k)) : h('li', null, 'No setting is changed by this plan.')),
    h('p', { class: 'small muted' }, 'If a run is cut short, the Device place shows what is waiting to be put back.'),
    h('div', { class: 'row' },
      h('button', { class: 'st-btn', type: 'button', on: { click: () => dialog.close() } }, 'Cancel'),
      h('button', { class: 'st-btn st-btn-primary', type: 'button', on: { click: confirmConsent } }, 'Continue on this phone')));
  if (typeof dialog.showModal === 'function') dialog.showModal(); else dialog.setAttribute('open', '');
}
function confirmConsent() {
  const body = S.asked;
  $('#consent').close();
  startRun(true, body);
}

// -- the places ----------------------------------------------------------------------------------

function coming(title, id) {
  const root = $('#' + id);
  const parts = [pagehead(title), h('div', { class: 'st-card coming' }, h('div', { class: 'st-empty' }, emptyArt(),
    h('div', { class: 'st-empty-title' }, title + ' is coming in the next step.'),
    h('div', { class: 'st-empty-text' }, 'Runs keep going whether or not this page is open. The command line shows them now.'),
    cmd('strata status latest')))];
  if (id === 'live') {
    if (S.lastRun) parts.push(h('p', { class: 'note-line' }, 'Started: ', mono(S.lastRun), '.'));
    if (S.running.length) {
      parts.push(h('section', { class: 'section' }, h('h2', null, 'Runs going now'),
        h('div', { class: 'st-card st-card-body list' }, S.running.map(run => h('div', { class: 'row' }, badge(...RUN_STATUS.running), mono(run.folder),
          run.reason ? h('span', { class: 'small muted' }, run.reason) : null)))));
    }
  }
  fill(root, parts);
}

const VIEWS = {
  'device': drawDevice,
  'new-run': drawNewRun,
  'live': () => coming('Live', 'live'),
  'runs': () => coming('Runs', 'runs'),
  'findings': () => coming('Findings', 'findings'),
};
const place = () => {
  const name = location.hash.replace('#', '');
  return PLACES.includes(name) ? name : 'device';
};
function drawPlace() {
  const here = place();
  for (const name of PLACES) $('#' + name).hidden = name !== here;
  for (const link of document.querySelectorAll('.st-nav a')) {
    if (link.getAttribute('href') === '#' + here) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  }
  VIEWS[here]();
}
function drawEverything() {
  drawTop();
  drawBanner();
  drawPlace();
}

// -- start ---------------------------------------------------------------------------------------

async function loadCatalogue() {
  const r = await api('api/screens');
  if (r.ok && r.data && Array.isArray(r.data.screens)) S.catalogue = r.data.screens;
  else S.catalogueError = errorText(r);
  const recipes = await api('api/recipes');
  if (recipes.ok && recipes.data) { S.recipes = recipes.data.recipes || []; S.recipeProblems = recipes.data.problems || []; }
  if (N.built) changed();
}

$('#consent').addEventListener('close', () => { S.asked = null; });
window.addEventListener('hashchange', () => {
  drawPlace();
  $('#main').focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
const dark = window.matchMedia('(prefers-color-scheme: dark)');
const applyTheme = () => { document.documentElement.dataset.theme = dark.matches ? 'dark' : 'light'; };
applyTheme();
dark.addEventListener('change', applyTheme);

drawEverything();
loadCatalogue();
loadPlans();
refreshRuns();
refreshDevice(false);
setInterval(() => { if (!document.hidden) refreshRuns(); }, 5000);
}

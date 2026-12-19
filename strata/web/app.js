'use strict';
// Strata page: top bar, Device, New run (step 7s), Live, Runs and Findings (step 7t).
// Everything the person sees is built with createElement and textContent: text from the server or the device is
// never read as markup. Every call goes to a relative address (the token is in the page path), and the page never
// sends the command line's blanket answer: a first run on a phone is asked in the dialog.
{
function withArticle(word) {
  return (/^[aeiou]/.test(word) ? 'an ' : 'a ') + word;
}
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
const TEST_STATE = {
  running: ['running', 'Running'], passed: ['passed', 'Passed'], found: ['found', 'Found a problem'], aborted: ['aborted', 'Aborted'],
  error: ['error', 'Error'], notrun: ['notrun', 'Not run'],
};
const HISTORY_WORD = { new: ['new', 'New'], seen: ['seen', 'Seen before'], quiet: ['quiet', 'Not seen lately'], uncovered: ['uncovered', 'Not covered'] };
const LOOKS = [['status', RUN_STATUS], ['status', TEST_STATE], ['history', HISTORY_WORD]];
const BACKEND_WORD = { test: 'Test backend', production: 'Production', unknown: 'Unknown backend' };
const RULE_WORD = {
  test: 'Every recipe can run.',
  production: 'No-tap recipes can run. Taps only with the second box, at your own risk.',
  unknown: 'Treated like production until the calls are seen: taps only with the second box.',
};
const MAX_SCREENS_SHOWN = 60;
const own = (table, key, fallback) => (Object.prototype.hasOwnProperty.call(table, key) ? table[key] : fallback);
// A part a file did not give is said in words, never as the text 'undefined' or 'null'.
const said = (value, fallback) => (value == null || value === '' ? fallback : String(value));
// Every state word the files can hold (run status, test state, finding history) has a label and a shape; a word nobody listed is shown as it came.
function labelOf(word) {
  for (const [kind, table] of LOOKS) {
    const found = own(table, word, null);
    if (found) return [kind, found[0], found[1]];
  }
  return ['status', 'unknown', said(word, 'Not known')];
}

const S = {
  device: null, deviceBusy: true, deviceError: null, checkedAt: null,
  catalogue: [], catalogueError: null, recipes: [], recipeProblems: [], plans: [], running: [], lastRun: null,
  sel: { screens: [], recipes: null, custom: {}, events: '', seed: '', limit: '', captures: 'normal', ack: false, taps: false, query: '' },
  estimate: null, estimateError: null, estimating: false, estimateSeq: 0, estimateTimer: null,
  starting: false, asked: null, startError: null, restoreResult: null, restoring: false, showCommand: false,
  planNote: null, planError: null,
  past: [], pastKey: null, pastLoaded: false, runsNote: null, untilBy: {}, opened: {},
  findings: null, findingsError: null, findingsKey: null, findingsBusy: false, findingFilter: 'all', trends: null,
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
function stateBadge(word) {
  const [kind, look, label] = labelOf(word);
  return kind === 'history' ? h('span', { class: 'st-history st-history-' + look }, label) : badge(look, label);
}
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
    if (backendClass() !== before) {
      S.sel.ack = false;
      S.sel.taps = false;
    }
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
    S.past = (Array.isArray(r.data.runs) ? r.data.runs.filter(x => x && typeof x === 'object') : []).sort((a, b) => String(b.runId).localeCompare(String(a.runId)));
    const key = S.past.map(x => x.runId + ':' + x.status).join();
    const moved = key !== S.pastKey;
    S.pastKey = key;
    S.pastLoaded = true;
    S.runsNote = typeof r.data.note === 'string' ? r.data.note : null;
    drawTop();
    if (before !== S.running.length) { drawBanner(); drawPlace(); }
    else if (moved && ['runs', 'findings'].includes(place())) drawPlace();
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
      h('span', { class: 'st-chip-meta' }, (d.api == null ? '' : 'API ' + d.api + ' · ') + (d.emulator ? 'emulator' : 'phone'))));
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
const refused = r => restricted() && r.noTap !== true && !S.sel.taps;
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
  if (restricted() && S.sel.ack && S.sel.taps) parts.push('--allow-production-taps');
  return parts.join(' ');
}

function requestBody() {
  const body = {
    screens: S.sel.screens.slice(), recipes: chosenRecipes(), noCaptures: S.sel.captures === 'none',
    allowProductionBackend: restricted() && S.sel.ack,
    allowProductionTaps: restricted() && S.sel.ack && S.sel.taps,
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
  if (refused(r)) { toast('Tick the second box to send taps on this backend'); return; }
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
      off ? h('span', { class: 'st-recipe-why' }, 'Taps are not allowed on ' + withArticle(backendClass()) + ' backend')
        : h('span', { class: 'st-recipe-layers', title: 'Stressors it uses' }, layers),
      h('span', { class: 'small muted' }, fmt(r.events) + ' events'));
  });
  fill(N.recipeCards, cards.length ? cards : h('p', { class: 'muted' }, 'Loading the recipes'));
  fill(N.recipeNote, S.recipeProblems.length ? 'Recipe files that could not be read: ' + S.recipeProblems.map(p => p.file).join(', ') + '.' : null);
  N.recipeHint.textContent = restricted() && deviceFacts() ? ((S.sel.ack && S.sel.taps) ? 'Taps on: at your own risk' : 'No-tap only unless you tick the taps box') : 'Pick one or more';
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
  if (!N.built) return;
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
          ' Strata will open, scroll and stress screens, and taps only with the second box. Opening screens still makes the normal calls of the app.'),
        h('label', null, h('input', { type: 'checkbox', class: 'st-check-box', id: 'ack', checked: S.sel.ack,
          on: { change: e => { S.sel.ack = e.target.checked; changed(); } } }), 'I understand, run on this backend'),
        h('label', null, h('input', { type: 'checkbox', class: 'st-check-box', id: 'taps', checked: S.sel.taps,
          on: { change: e => { S.sel.taps = e.target.checked; changed(); } } }), 'Also send random taps on this backend, this run only, at my own risk')));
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
  const r = await api(body.target ? 'api/replay' : 'api/runs', body);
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
    if (body.target) {
      toast(errorText(r));  // a replay has no New run form to show the error in
    } else {
      S.startError = errorText(r);
      drawSide();
    }
    return;
  }
  S.lastRun = r.data.runId;
  S.sel.ack = false;
  S.sel.taps = false;
  toast((body.target ? 'Replay ' : 'Run ') + r.data.runId + ' started');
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

// -- Live: the run that goes on (FR-U3, FR-U7) -----------------------------------------------------------

const LIVE_POLL_MS = 1000;
const WAIT_DEVICE_S = 60;
const MAX_ROWS = 500;
const MAX_CELLS = 300;
const safeId = id => typeof id === 'string' && /^[A-Za-z0-9._][A-Za-z0-9._-]{0,63}$/.test(id);
const runPath = id => 'api/runs/' + encodeURIComponent(id);
const eventsPath = (id, from) => runPath(id) + '/events?from=' + from;
const reportPath = (id, shareable) => runPath(id) + '/report' + (shareable ? '?shareable=1' : '');
const LV = { id: null, next: 0, model: newModel(), detail: null, error: null, seq: 0, polling: false, done: false,
  stopBusy: false, stopLevel: 0, stopNote: null, sig: '' };

function newModel() {
  return { tests: [], total: null, findings: [], errors: [], t: 0, last: null, screen: null, ended: null };
}
function testOf(model, id) {
  let t = model.tests.find(x => x.id === id);
  if (!t) {
    t = { id, screen: null, recipe: null, planned: 0, bursts: [], state: 'running', reason: null };
    model.tests.push(t);
  }
  return t;
}
function burstOf(t, n) {
  let b = t.bursts.length && t.bursts[t.bursts.length - 1].n === n ? t.bursts[t.bursts.length - 1] : t.bursts.find(x => x.n === n);
  if (!b) {
    b = { n, done: false, events: null, rssMb: null, stressor: null, recovery: false, findings: [], cut: null };
    t.bursts.push(b);
  }
  return b;
}
// One event at a time, in the order they were written: the page keeps only what it draws.
function foldEvents(model, events) {
  for (const e of events) {
    if (!e || typeof e !== 'object') continue;
    if (typeof e.t === 'number' && e.t > model.t) model.t = e.t;
    const t = typeof e.test === 'string' ? testOf(model, e.test) : null;
    const b = t && Number.isInteger(e.burst) && e.burst > 0 ? burstOf(t, e.burst) : null;
    if (e.type === 'run-started') {
      if (Number.isInteger(e.tests)) model.total = e.tests;
    } else if (e.type === 'test-started' && t) {
      t.screen = e.screen;
      t.recipe = e.recipe;
      t.planned = Number.isInteger(e.bursts) ? e.bursts : 0;
      t.state = 'running';
      model.screen = null;  // the last move of the test before is not this test's
    } else if (e.type === 'stressor' && b) {
      b.stressor = { label: e.label || e.name, effect: e.effect, detail: e.detail };
    } else if (e.type === 'burst' && b) {
      b.done = true;
      b.events = e.events;
      b.rssMb = typeof e.rssMb === 'number' ? e.rssMb : null;
      b.cut = e.cut || null;
    } else if (e.type === 'finding' && t) {
      model.findings.push({ id: e.finding, kind: e.kind, signature: e.signature, frame: e.frame, test: e.test, burst: e.burst });
      if (b) b.findings.push(e.finding);
      if (model.findings.length > MAX_ROWS) model.findings.shift();
    } else if (e.type === 'screen' && t) {
      model.screen = { from: e.from, to: e.to, level: e.level, outcome: e.outcome, by: e.by, via: Array.isArray(e.via) ? e.via : [] };
    } else if (e.type === 'recovery' && b) {
      b.recovery = true;
    } else if (e.type === 'test-ended' && t) {
      t.state = e.state;
      t.reason = e.reason || null;
    } else if (e.type === 'strata-error') {
      model.errors.push(e.detail == null || e.detail === '' ? 'no detail given' : String(e.detail));
      if (model.errors.length > MAX_ROWS) model.errors.shift();
    } else if (e.type === 'run-ended') {
      model.ended = { status: e.status, exitCode: e.exitCode, reason: e.reason || null };
    }
    model.last = { type: e.type, reason: e.reason || null };
  }
}
// The answer of `events?from=N`: its events, and where the next read goes on (never back).
function takeEvents(live, answer) {
  if (!answer || !Array.isArray(answer.events)) return 0;
  foldEvents(live.model, answer.events);
  if (Number.isInteger(answer.next) && answer.next > live.next) live.next = answer.next;
  return answer.events.length;
}

function stopStep(level) {
  if (level === 1) return { label: 'Stop now', disabled: false, note: 'Finishing the current step, then putting the device back. Press again to stop at once.' };
  if (level === 2) return { label: 'Stopping at once', disabled: true, note: 'Stopping at once. The device is put back as soon as the run lets go.' };
  return { label: 'Stop', disabled: false, note: 'Finish the current step and put the device back. Press again to stop at once.' };
}
async function stopRun() {
  if (LV.stopBusy || !LV.id) return;
  LV.stopBusy = true;
  keepFocus(drawLive);
  const r = await api(runPath(LV.id) + '/stop', {});
  LV.stopBusy = false;
  if (r.ok && r.data && Number.isInteger(r.data.level)) {
    LV.stopLevel = Math.max(LV.stopLevel, r.data.level);
    LV.stopNote = null;
  } else {
    LV.stopNote = errorText(r);
  }
  keepFocus(drawLive);
}

const hashParts = () => location.hash.replace('#', '').split('/').map(part => {
  try { return decodeURIComponent(part); } catch (error) { return ''; }
});
// The run Live shows: the one named in the address, else the one that goes on (also after the page was closed), else the last started.
function watched() {
  const named = hashParts()[1];
  if (named) return safeId(named) ? named : null;
  const going = S.running.find(run => run.runId === LV.id) || S.running.find(run => run.runId === S.lastRun) || S.running[0];
  if (going && safeId(going.runId)) return going.runId;
  return LV.id || S.lastRun;
}
function watch(id) {
  LV.seq += 1;
  Object.assign(LV, { id, next: 0, model: newModel(), detail: null, error: null, polling: false, done: false, stopBusy: false,
    stopLevel: 0, stopNote: null, sig: '' });
  if (id) pollLive(LV.seq);
}
const captureState = f => (f && f.evidence && f.evidence.capture && f.evidence.capture.state) || '';
const detailSignature = d => (!d ? '' : [d.status && d.status.status, d.status && d.status.stopRequested, d.results ? (d.results.tests || []).length : -1,
  d.results ? (d.results.findings || []).map(f => f.id + ':' + captureState(f)).join() : ''].join('|'));
const waitingForDevice = model => !!(model.last && model.last.type === 'test-ended' && /disconnected/i.test(model.last.reason || ''));

async function pollLive(seq) {
  if (seq !== LV.seq) return;
  LV.polling = true;
  const [detail, more] = await Promise.all([api(runPath(LV.id)), api(eventsPath(LV.id, LV.next))]);
  if (seq !== LV.seq) return;
  const got = more.ok ? takeEvents(LV, more.data) : 0;
  const known = detail.ok && detail.data && detail.data.status ? detail.data : null;
  const signature = detailSignature(known);
  const was = LV.error;
  LV.error = known || more.ok ? null : errorText(detail);
  if (known) LV.detail = known;
  const ended = !!known && known.status.status !== 'running';
  const changed = got > 0 || signature !== LV.sig || was !== LV.error;
  LV.sig = signature;
  if (place() !== 'live') { LV.polling = false; return; }
  if (ended) {
    const rest = await api(eventsPath(LV.id, LV.next));  // the run ended after the first read: take what was written since, once, then stop
    if (seq !== LV.seq) return;
    if (rest.ok) takeEvents(LV, rest.data);
    LV.polling = false;
    LV.done = true;
    if (place() === 'live') keepFocus(drawLive);
    return;
  }
  if (changed) keepFocus(drawLive);
  if (seq !== LV.seq) return;
  if (detail.status === 404) { LV.polling = false; return; }
  setTimeout(() => pollLive(seq), LIVE_POLL_MS);
}

function progressOf(model) {
  const total = model.total || 0;
  if (!total) return null;
  const finished = model.tests.filter(t => t.state !== 'running').length;
  const now = model.tests.find(t => t.state === 'running');
  const part = now && now.planned ? now.bursts.filter(b => b.done).length / now.planned : 0;
  return Math.min(1, (finished + part) / total);
}

// -- bursts, tests, the plan -----------------------------------------------------------------------

function escapedAny(b) { return Array.isArray(b.escaped) ? b.escaped.length > 0 : !!b.escaped; }
function burstCell(b) {
  if (!b) return h('i', { class: 'st-burst st-burst-future', title: 'Not run yet' });
  const classes = ['st-burst'];
  if (b.events === 0) classes.push('st-burst-empty');
  if (b.stressor) classes.push('st-burst-stress');
  if (b.recovery) classes.push('st-burst-recover');
  const found = (b.findings || []).length > 0;
  if (found) classes.push('st-burst-finding');
  else if (escapedAny(b)) classes.push('st-burst-escaped');
  const tip = ['Burst ' + b.n + ': ' + fmt(b.events) + ' events'];
  if (b.stressor) tip.push(b.stressor.label + ' (' + (b.stressor.effect === 'applied' ? 'applied' : 'no effect' + (b.stressor.detail ? ': ' + b.stressor.detail : '')) + ')');
  if (found) tip.push('Finding ' + b.findings.map(f => (f && typeof f === 'object' ? f.id : f)).join(', '));
  if (b.recovery) tip.push('Recovery: the app was restarted');
  if (escapedAny(b)) tip.push('Input escaped');
  if (b.cut) tip.push('Cut: ' + b.cut);
  return h('i', { class: classes.join(' '), title: tip.join(' · ') });
}
// One layer of the plan: the name, one cell for each burst, and the state in a word and a shape.
// A burst the events have not closed yet is the one that goes on while the test runs; the ones after it are not run yet.
function strataRow(name, bursts, planned, running, state, link) {
  const count = Math.min(Math.max(planned || 0, bursts.length), MAX_CELLS);
  const cells = [];
  let going = running;
  for (let n = 1; n <= count; n += 1) {
    const b = bursts.find(x => x.n === n);
    if (b && b.done !== false) {
      cells.push(burstCell(b));
    } else if (going) {
      cells.push(h('i', { class: 'st-burst st-burst-now', title: 'Burst ' + n + ' is running' }));
      going = false;
    } else {
      cells.push(burstCell(null));
    }
  }
  return [h('span', { class: 'st-strata-name', title: name }, link ? h('a', { href: link }, name) : name),
    h('div', { class: 'st-bursts' }, cells.length ? cells : burstCell(null)), stateBadge(state)];
}
const modelName = t => (t.screen || t.id) + ' · ' + (t.recipe || 'recipe not known yet');
const legend = () => h('div', { class: 'st-strata-legend' },
  h('span', null, h('i', { class: 'st-burst' }), 'Burst'), h('span', null, h('i', { class: 'st-burst st-burst-stress' }), 'Stressor before it'),
  h('span', null, h('i', { class: 'st-burst st-burst-finding' }), 'Finding'), h('span', null, h('i', { class: 'st-burst st-burst-recover' }), 'Recovery'),
  h('span', null, h('i', { class: 'st-burst st-burst-escaped' }), 'Input escaped'), h('span', null, h('i', { class: 'st-burst st-burst-future' }), 'Not run yet'));
function progressBar(parts) {
  const bar = h('div', { class: 'st-progress', role: 'img', 'aria-label': 'Progress of the run' });
  for (const [look, share] of parts) {
    const piece = h('i', { class: 'st-p-' + look });
    piece.style.width = share + '%';
    bar.append(piece);
  }
  return bar;
}
function tile(label, value, small, note) {
  return h('div', { class: 'st-tile' }, h('span', { class: 'st-label' }, label),
    h('span', { class: 'st-tile-value' }, value, small ? h('small', null, small) : null), note ? h('span', { class: 'st-tile-delta' }, note) : null);
}
const counted = (list, key) => { const out = Object.create(null); for (const x of list) out[x[key]] = (out[x[key]] || 0) + 1; return out; };

// -- findings: one card, with its screen -----------------------------------------------------------

const SEVERE_KINDS = ['crash', 'native-crash', 'anr', 'process-death'];
const KIND_ORDER = ['crash', 'native-crash', 'anr', 'process-death', 'leak', 'strictmode', 'http-error', 'http-loop', 'input-escaped'];
const HISTORY_ORDER = ['new', 'seen', 'quiet', 'uncovered'];
// The flag is written inside a whole command so that a test can check it against `strata replay`.
const REPLAY_UNTIL = 'strata replay --until-first';
const untilFlag = ' ' + REPLAY_UNTIL.slice('strata replay '.length);
const REPLAY_CLASS = {
  'same-input': ['Same input', 'The recorded event lists and stressors are sent again unchanged.'],
  'same-input-env': ['Same input and environment', 'Also the same build, device model, Android version, screen setup, backend and starting state.'],
  'best-effort': ['Best effort', 'Something differs from the first time, listed below. The input is resent as recorded.'],
  unknown: ['Not known', 'Strata could not tell how close a replay would be.'],
};
const kindTag = kind => h('span', { class: 'st-kind' + (SEVERE_KINDS.includes(kind) ? ' st-kind-severe' : '') }, said(kind, 'kind not known'));
function historyLine(history) {
  const hs = history || {};
  if (hs.state === 'new') return 'First seen in this run.';
  if (hs.state === 'seen') return 'Seen ' + plural(hs.seenCount || 0, 'time', 'times') + ', first in ' + (hs.firstRun || 'an earlier run') + '.';
  if (hs.state === 'quiet') {
    return 'Not seen in the last ' + plural(hs.quietRuns || 0, 'run', 'runs') + ' that covered this screen with the same recipe. ' +
      'Random testing can miss it: this is not proof that the problem is gone.';
  }
  if (hs.state === 'uncovered') return 'No run has covered this screen with the same recipe since ' + (hs.since || 'it was last seen') + '.';
  return 'No history yet.';
}
// The screen before the finding, only when Strata kept it; else the reason in words, never an empty picture.
function captureView(f, runId) {
  const c = (f.evidence && f.evidence.capture) || {};
  const test = f.first && f.first.test;
  if (c.state === 'kept' && safeId(runId) && safeId(f.id) && safeId(test)) {
    const path = runPath(runId) + '/files/tests/' + encodeURIComponent(test) + '/evidence/' + encodeURIComponent(f.id) + '.png';
    return h('figure', { class: 'st-finding-shot' }, h('img', { src: path, alt: 'The screen just before finding ' + f.id, loading: 'lazy' }),
      h('figcaption', null, typeof c.offsetS === 'number' ? 'Screen ' + c.offsetS + ' s before' : 'Screen before the finding'));
  }
  const words = c.state === 'withheld' ? 'Capture withheld' : c.state === 'blocked' ? 'Screenshot blocked by the app' : c.state === 'off' ? 'Captures were off' : 'No capture yet';
  return h('figure', { class: 'st-finding-shot' }, h('div', { class: 'st-withheld' }, words, c.reason ? h('br') : null, c.reason || null));
}
function replayBox(f, runId) {
  const rp = f.replay || {};
  const [name, meaning] = own(REPLAY_CLASS, rp.class, REPLAY_CLASS.unknown);
  const differs = Array.isArray(rp.differs) ? rp.differs : [];
  const until = S.untilBy[f.id] !== false;  // each finding keeps its own choice
  const base = typeof rp.command === 'string' && rp.command.startsWith('strata replay') ? rp.command.split(untilFlag).join('') : null;
  const going = S.running.length > 0 || S.starting;
  const tick = h('input', { type: 'checkbox', id: 'until-' + f.id, class: 'st-check-box', checked: until,
    on: { change: event => { S.untilBy[f.id] = event.target.checked; keepFocus(drawPlace); } } });
  return h('section', { class: 'section' },
    h('div', { class: 'sechead' }, h('h2', null, 'Replay'), rp.reproduced && Number.isInteger(rp.reproduced.times) && Number.isInteger(rp.reproduced.of) ? h('span', null, 'Came back ' + rp.reproduced.times + ' of ' + rp.reproduced.of + ' times') : null),
    h('div', { class: 'st-card st-card-body list' },
      h('div', { class: 'replayclass' }, h('b', null, name), h('span', { class: 'muted small' }, meaning + ' It repeats the input, not the data or the network timing of the app.'),
        differs.length ? h('span', { class: 'flag' }, glyph('aborted'), 'Differs: ' + differs.join(', ')) : null),
      h('label', { class: 'row small' }, tick, 'Stop at the first finding'),
      base ? cmd(base + (until ? untilFlag : '')) : null,
      rp.commandNote ? h('p', { class: 'note-line' }, String(rp.commandNote)) : null,
      h('div', { class: 'row' },
        h('button', { class: 'st-btn st-btn-primary', type: 'button', id: 'replay-' + f.id, disabled: going || !safeId(f.id) || !safeId(runId), on: { click: () => replayRun(runId, f.id, until) } }, 'Replay'),
        going ? h('span', { class: 'small muted' }, S.starting ? 'Starting the replay.' : 'A run is going on this device.') : null)));
}
function findingDetail(f, runId) {
  const stack = Array.isArray(f.stack) ? f.stack : [];
  const log = f.evidence && Array.isArray(f.evidence.log) ? f.evidence.log : [];
  const omitted = f.evidence && f.evidence.logOmitted ? ' ' + fmt(f.evidence.logOmitted) + ' more lines were left out.' : '';
  return h('details', { class: 'finding-detail', open: S.opened[f.id] === true, on: { toggle: event => { S.opened[f.id] = event.target.open; } } },
    h('summary', null, 'Stack, log lines and replay'),
    h('p', { class: 'small' }, historyLine(f.history)),
    stack.length ? h('section', { class: 'section' }, h('h2', null, 'Stack'), h('pre', { class: 'stack' }, stack.join('\n'))) : null,
    h('section', { class: 'section' }, h('div', { class: 'sechead' }, h('h2', null, 'Log lines'), h('span', null, 'The app lines nearest the finding, redacted on a best effort basis.' + omitted)),
      log.length ? h('pre', { class: 'log' }, log.join('\n')) : h('p', { class: 'muted small' }, 'No log lines were kept for this finding.')),
    replayBox(f, runId));
}
function findingCard(f, runId, full) {
  const first = f.first || {};
  const state = f.history ? f.history.state : null;
  const where = first.burst ? 'Test ' + String(first.test || '').replace(/^t/, '') + ' · burst ' + first.burst + (first.event != null ? ' · event about ' + first.event : '')
    : (first.approximate ? String(first.approximate) : 'Position not known');
  return h('article', { class: 'st-finding', id: 'finding-' + f.id },
    h('div', { class: 'st-finding-main' },
      h('div', { class: 'st-finding-top' }, kindTag(f.kind), stateBadge(state),
        f.count ? h('span', { class: 'small muted' }, plural(f.count, 'time', 'times') + ' in ' + plural((f.tests || []).length, 'test', 'tests')) : null),
      h('div', { class: 'st-finding-sig' }, said(f.signature, 'No signature')),
      f.frame ? h('div', { class: 'st-finding-frame' }, String(f.frame)) : null,
      h('div', { class: 'st-finding-meta' }, h('span', null, where), first.after ? h('span', null, 'After: ' + first.after) : null),
      full ? findingDetail(f, runId) : null),
    captureView(f, runId));
}

// -- Live: drawing ---------------------------------------------------------------------------------

const deviceLabel = d => (d ? [d.model, d.api == null ? null : 'API ' + d.api, d.emulator ? 'emulator' : 'phone'].filter(Boolean).join(' · ') : '');
const appLabel = a => (a ? [a.package, a.versionName, a.flavor ? a.flavor + ' ' + a.buildType : a.buildType].filter(Boolean).join(' · ') : '');
const calloutBox = (kind, shape, title, ...rest) => h('div', { class: 'st-callout' + (kind ? ' st-callout-' + kind : ''), role: kind === 'danger' ? 'alert' : 'status' },
  glyph(shape), h('span', { class: 'st-callout-title' }, title), ...rest);
const FINISHED = { completed: 'Run completed', stopped: 'Run stopped', interrupted: 'Run interrupted', refused: 'Run refused' };
const finishedWord = word => own(FINISHED, word, 'Run ended');

function liveHead(id, word, going) {
  const model = LV.model;
  const status = LV.detail && LV.detail.status;
  const results = LV.detail && LV.detail.results;
  const total = model.total || (results && results.plan && results.plan.tests) || null;
  const p = progressOf(model);
  const estimate = going && p !== null && p >= 0.05 ? model.t / p : null;
  const device = (results && results.device) || deviceFacts();
  const app = (results && results.app) || appFacts();
  const backend = results && results.backend ? results.backend.class : null;
  const step = stopStep(Math.max(LV.stopLevel, (status && status.stopRequested) || 0));
  const share = 100 / Math.max(total || 0, model.tests.length, 1);
  const parts = [];
  for (const t of model.tests) {
    if (['passed', 'found', 'aborted', 'error'].includes(t.state)) parts.push([t.state, share]);
    else if (t.state === 'running' && t.planned) parts.push(['now', share * t.bursts.filter(b => b.done).length / t.planned]);
  }
  return h('div', { class: 'st-runhead' },
    h('div', null,
      h('div', { class: 'st-runhead-title' }, (results && results.folder) || (status && status.folder) || id, stateBadge(word)),
      h('div', { class: 'st-runhead-meta' },
        h('span', null, model.tests.length ? 'Test ' + model.tests.length + (total ? ' of ' + total : '') : 'Starting'),
        h('span', null, secs(model.t) + (estimate ? ' of about ' + secs(estimate) + ' (from the progress so far)' : '')),
        device ? h('span', null, deviceLabel(device)) : null, app ? h('span', { class: 'mono' }, app.package) : null,
        backend ? backendBadge(backend) : null)),
    h('div', { class: 'runhead-actions' }, going && status ? h('button', { class: 'st-btn st-btn-stop', type: 'button', id: 'live-stop', disabled: LV.stopBusy || step.disabled, on: { click: stopRun } }, step.label) : null),
    progressBar(parts));
}
// What the events say happened after a test ended because the app was logged out; nothing more than that is claimed.
function loggedOutLine(model, t) {
  const line = modelName(t) + ': that test ended because the app was logged out.';
  if (model.tests.indexOf(t) < model.tests.length - 1) return line + ' The run went on with the next test.';
  if (model.ended) return line + ' The run then ended as ' + labelOf(model.ended.status)[2].toLowerCase() + (model.ended.reason ? ': ' + said(model.ended.reason, '') : '') + '.';
  return line;
}
function liveNotices(going) {
  const model = LV.model;
  const out = [];
  if (LV.error) out.push(calloutBox('danger', 'found', 'Strata could not read the run', h('span', null, LV.error)));
  // No event says that the device is back, so there is no countdown and no claim about what happens next: the notice
  // shows while the last event is the test that ended because the device went away, and goes with the next event.
  if (going && waitingForDevice(model)) {
    out.push(calloutBox('warn', 'aborted', 'The device went away', h('span', null, 'Strata waits up to ' + WAIT_DEVICE_S + ' s for the device.')));
  }
  for (const t of model.tests.filter(x => /logged out/i.test(x.reason || ''))) {
    out.push(calloutBox('warn', 'aborted', 'Logged out', h('span', null, loggedOutLine(model, t))));
  }
  if (model.errors.length) {
    out.push(calloutBox('warn', 'aborted', 'Strata reported ' + plural(model.errors.length, 'problem of its own', 'problems of its own'),
      h('ul', { class: 'small' }, model.errors.slice(-5).map(text => h('li', null, said(text, 'no detail given'))))));
  }
  return out;
}
function nowSection(results) {
  const t = LV.model.tests.find(x => x.state === 'running');
  if (!t) return null;
  const done = t.bursts.filter(b => b.done);
  const rss = done.map(b => b.rssMb).filter(v => v !== null);
  const sent = done.reduce((sum, b) => sum + (b.events || 0), 0);
  const applied = t.bursts.filter(b => b.stressor && b.stressor.effect === 'applied').length;
  const noEffect = t.bursts.filter(b => b.stressor && b.stressor.effect !== 'applied').length;
  const measured = results ? (results.tests || []).filter(x => x.metrics && x.metrics.frames && typeof x.metrics.frames.jankyPct === 'number') : [];
  const frames = measured.length ? measured[measured.length - 1].metrics.frames.jankyPct : null;
  return h('section', { class: 'section' },
    h('div', { class: 'sechead' }, h('h2', null, 'Now: ' + modelName(t)), h('span', null, plural(done.length, 'burst', 'bursts') + ' of ' + (t.planned || 'an unknown number'))),
    h('div', { class: 'st-card st-card-body' }, h('div', { class: 'st-strata' }, strataRow(modelName(t), t.bursts, t.planned, true, 'running'))),
    h('div', { class: 'st-tiles' },
      tile('Events sent', fmt(sent)),
      tile('Memory now', rss.length ? fmt(rss[rss.length - 1]) : '-', 'MB RSS', rss.length ? 'peak ' + fmt(Math.max(...rss)) + ' MB' : 'read at each burst end'),
      tile('Stressors applied', applied, '· ' + noEffect + ' no effect'),
      tile('Frames', frames === null ? '-' : frames + '%', frames === null ? '' : 'janky', frames === null ? 'read when a test ends' : 'last finished test')));
}
function planSection(going) {
  const model = LV.model;
  const left = model.total ? model.total - model.tests.length : 0;
  const rows = [];
  for (const t of model.tests) rows.push(strataRow(modelName(t), t.bursts, t.planned, t.state === 'running' && going, t.state));
  return h('section', { class: 'section' },
    h('div', { class: 'sechead' }, h('h2', null, 'Plan'), h('span', null, model.tests.filter(t => t.state !== 'running').length + ' of ' + (model.total || model.tests.length) + ' done')),
    h('div', { class: 'st-card st-card-body' }, h('div', { class: 'st-strata' }, rows),
      left > 0 ? h('p', { class: 'small muted' }, plural(left, 'more test has', 'more tests have') + ' not started.') : null,
      h('div', null, legend())));
}
function feedSection(results) {
  const known = results && Array.isArray(results.findings) ? results.findings : [];
  const items = LV.model.findings.slice().reverse().map(f => {
    const full = known.find(k => k.id === f.id);
    return findingCard(full || { id: f.id, kind: f.kind, signature: f.signature, frame: f.frame, first: { test: f.test, burst: f.burst }, history: null, evidence: {} }, LV.id, false);
  });
  return h('section', { class: 'section' }, h('div', { class: 'sechead' }, h('h2', null, 'Findings'), h('span', null, String(items.length))),
    h('div', { class: 'feed' }, items.length ? items : h('p', { class: 'muted small' }, 'Nothing has broken yet.')));
}
function drawLive() {
  const root = $('#live');
  const id = watched();
  if (id !== LV.id) watch(id);
  else if (id && !LV.polling && !LV.done) pollLive(LV.seq);
  if (!id) {
    fill(root, pagehead('Live'), h('div', { class: 'st-card' }, h('div', { class: 'st-empty' }, emptyArt(), h('div', { class: 'st-empty-title' }, 'No run is going'),
      h('div', { class: 'st-empty-text' }, 'Start one from New run. Closing this page never stops a run: open it again and the run is here.'),
      h('a', { class: 'st-btn st-btn-primary', href: '#new-run' }, 'New run'))));
    return;
  }
  const status = LV.detail && LV.detail.status;
  const results = LV.detail && LV.detail.results;
  const word = status ? status.status : 'running';
  const going = word === 'running';
  const parts = [liveHead(id, word, going)];
  if (going && status) parts.push(h('p', { class: 'note-line' }, stopStep(Math.max(LV.stopLevel, (status && status.stopRequested) || 0)).note + (LV.stopNote ? ' ' + LV.stopNote : '')));
  if (!going) {
    const kept = results && Array.isArray(results.findings) ? results.findings.length : LV.model.findings.length;
    const restored = results ? results.restored : null;
    parts.push(calloutBox(word === 'completed' ? '' : 'warn', word === 'completed' ? 'passed' : 'aborted', finishedWord(word) + ': ' + plural(kept, 'finding', 'findings'),
      h('span', null, (status && status.reason ? status.reason + '. ' : '') + (restored === true ? 'The device was put back as it was.' : restored === false ? 'The device was not put back: the Device place shows what waits.' : 'Whether the device was put back is not known yet.')),
      h('div', { class: 'row' }, safeId(id) ? h('a', { class: 'st-btn st-btn-primary', href: '#runs/' + encodeURIComponent(id) }, 'Open the report here') : null,
        h('a', { class: 'st-btn', href: '#new-run' }, 'New run'))));
  }
  parts.push(...liveNotices(going));
  const left = h('div', { class: 'list' }, nowSection(results), screenNow(LV.model), planSection(going));
  const side = h('aside', { class: 'list' }, feedSection(results));
  parts.push(h('div', { class: 'live-grid' }, left, side));
  fill(root, parts);
}

// -- Runs: the list, and one run as the report ---------------------------------------------------

const EXIT_WORD = { 0: 'complete, all passed', 1: 'complete, with findings', 2: 'refused, nothing ran', 3: 'not complete', 4: 'device not put back' };
const STRESSOR_NAME = Object.fromEntries(STRESSORS);
const RV = { id: null, data: null, error: null, loading: false, open: {}, key: null };
const runsKey = () => S.pastKey + '|' + S.running.map(x => x.runId).join();
const reportLink = id => h('a', { class: 'st-btn st-btn-sm', href: reportPath(id, false), target: '_blank', rel: 'noopener noreferrer' }, 'Open the report in a new tab');
const shareableLink = id => h('a', { class: 'st-btn st-btn-sm', href: reportPath(id, true), download: 'report-shareable.html', rel: 'noopener noreferrer' }, 'Download the shareable report');
const runLink = id => (safeId(id) ? h('a', { class: 'mono', href: '#runs/' + encodeURIComponent(id) }, id) : mono(said(id, 'a run not known')));
const plainText = x => (typeof x === 'string' ? x : (x && (x.detail || x.message || x.reason)) ? String(x.detail || x.message || x.reason) : JSON.stringify(x));

function testSummary(tests) {
  const counts = counted(tests, 'state');
  const out = [];
  for (const state of ['passed', 'found', 'aborted', 'error', 'notrun']) if (counts[state]) out.push(labelOf(state)[2].toLowerCase() + ' ' + counts[state]);
  return out.length ? out.join(' · ') : 'none ran';
}
function runRow(r) {
  const going = r.status === 'running';
  const link = safeId(r.runId) ? (going ? '#live/' : '#runs/') + encodeURIComponent(r.runId) : null;
  const tests = r.tests && typeof r.tests === 'object' ? Object.entries(r.tests).map(([state, n]) => ({ state, n })) : [];
  const summary = tests.length ? tests.map(x => labelOf(x.state)[2].toLowerCase() + ' ' + x.n).join(' · ') : (going ? 'in progress' : 'none ran');
  return h('tr', null,
    h('td', { 'data-l': 'Run' }, link ? h('a', { class: 'mono', href: link }, said(r.folder || r.runId, 'run not known')) : mono(said(r.folder || r.runId, 'run not known'))),
    h('td', { 'data-l': 'Status' }, stateBadge(r.status)),
    h('td', { class: 'small', 'data-l': 'Device' }, r.device == null ? '' : String(r.device)),
    h('td', { class: 'mono small', 'data-l': 'App' }, r.app == null ? '' : String(r.app)),
    h('td', { 'data-l': 'Backend' }, r.backend ? backendBadge(r.backend) : null),
    h('td', { class: 'small', 'data-l': 'Tests' }, summary),
    h('td', { class: 'st-n', 'data-l': 'Findings' }, r.findings == null ? '-' : fmt(r.findings)),
    h('td', { 'data-l': 'Device after' }, r.restored === false ? h('span', { class: 'flag' }, glyph('aborted'), 'Not restored') : h('span', { class: 'small muted' }, r.restored === true ? 'Restored' : (going ? 'In use' : 'Not known'))));
}
function drawRunList() {
  const going = S.running.map(r => ({ runId: r.runId, folder: r.folder, status: 'running', tests: r.tests, findings: Object.values(r.findings || {}).reduce((a, b) => a + b, 0), restored: null }));
  const rows = going.concat(S.past);
  const body = !S.pastLoaded ? h('p', { class: 'loading' }, 'Reading the runs folder')
    : !rows.length ? h('div', { class: 'st-card' }, h('div', { class: 'st-empty' }, emptyArt(), h('div', { class: 'st-empty-title' }, 'No runs yet'),
      h('div', { class: 'st-empty-text' }, 'A run you start appears here, with its report.'), h('a', { class: 'st-btn st-btn-primary', href: '#new-run' }, 'New run')))
      : h('div', { class: 'st-card scroll' }, h('table', { class: 'st-table runs stack' },
        h('thead', null, h('tr', null, ['Run', 'Status', 'Device', 'App', 'Backend', 'Tests'].map(t => h('th', null, t)), h('th', { class: 'st-n' }, 'Findings'), h('th', null, 'Device after'))),
        h('tbody', null, rows.map(runRow))));
  fill($('#runs'), h('div', { class: 'pagehead' }, h('h1', null, 'Runs'), h('p', null, plural(rows.length, 'run', 'runs') + ' in the runs folder')), S.runsNote ? h('p', { class: 'note-line' }, S.runsNote) : null, body);
}

async function loadRun(id) {
  if (RV.id !== id) { RV.data = null; RV.open = {}; }
  RV.id = id;
  RV.key = runsKey();  // one read for each change of the runs list: a run that stays `running` is not read again and again
  RV.loading = true;
  RV.error = null;
  const r = await api(runPath(id));
  if (RV.id !== id) return;
  RV.loading = false;
  if (r.ok && r.data && r.data.status) RV.data = r.data; else RV.error = errorText(r);
  if (place() === 'runs' && hashParts()[1] === id) drawPlace();
}
// 'sent': the run was told to tap on a non-test backend; 'maybe': the backend changed during the run (a test may have
// tapped until its burst ended); 'none': neither, so only recipes without taps ran.
function tapsState(r) {
  if (String(r.acknowledged || '').includes('--allow-production-taps')) return 'sent';
  const noted = (Array.isArray(r.notes) ? r.notes : []).some(n => String(n).startsWith('backend changed'));
  const tests = (Array.isArray(r.tests) ? r.tests : []).some(t => t && (t.signal === 'backend' || String(t.reason || '').startsWith('backend changed')));
  return noted || tests ? 'maybe' : 'none';
}
function runCallouts(id, status, results) {
  const r = results || {};
  const out = [];
  if (status.status === 'running') out.push(calloutBox('', 'running', 'This run is still going', h('span', null, 'The page below shows what is saved so far.'), h('a', { class: 'st-btn st-btn-sm', href: '#live/' + encodeURIComponent(id) }, 'Watch it live')));
  if (status.status === 'refused') out.push(calloutBox('danger', 'found', 'Run refused: nothing ran', h('span', null, status.reason || r.reason || 'Strata gave no reason.')));
  if (status.status === 'interrupted') out.push(calloutBox('danger', 'found', 'Run interrupted', h('span', null, (status.reason || r.reason || 'The run stopped before it ended') + '. The results of the tests that ran are saved.')));
  if (r.restored === false) out.push(calloutBox('warn', 'aborted', 'Device not restored', h('span', null, 'Strata could not put the device back. The changes wait in the journal; the Device place shows them.'), cmd('strata restore')));
  const taps = tapsState(r);
  // the engine keeps the cold-start class, so a run that switched backend still says 'test' here
  if (r.backend && r.backend.class && (r.backend.class !== 'test' || taps !== 'none') && status.status !== 'refused') {
    const word = r.backend.class === 'test' ? 'Backend' : own(BACKEND_WORD, r.backend.class, BACKEND_WORD.unknown);
    const seen = r.backend.class === 'production' ? 'a production backend' : r.backend.class === 'unknown' ? 'an unknown backend' : 'a production or unknown backend';
    if (taps === 'sent') out.push(calloutBox('warn', 'aborted', 'Taps were sent to ' + seen, h('span', null, 'You ran this with --allow-production-taps, at your own risk. Taps can change data on that backend.')));
    else if (taps === 'maybe') out.push(calloutBox('warn', 'aborted', (r.backend.class === 'test' ? 'The backend changed during the run' : word + ': the backend changed during the run'), h('span', null, 'The test that first saw it may have tapped until the end of its burst, so this page cannot rule taps out.')));
    else out.push(calloutBox('', 'aborted', word + ': no taps were sent', h('span', null, 'Only recipes without taps ran on this backend.')));
  }
  return out;
}
function runHead(id, status, results) {
  const r = results || {};
  const start = Date.parse(r.startedAt);
  const end = Date.parse(r.endedAt);
  const code = r.exitCode == null ? status.exitCode : r.exitCode;
  const exit = code == null ? null : 'Exit ' + code + ': ' + own(EXIT_WORD, String(code), 'see the report');
  return h('div', { class: 'st-runhead' },
    h('div', null, h('div', { class: 'st-runhead-title' }, r.folder || status.folder || id, stateBadge(status.status)),
      h('div', { class: 'st-runhead-meta' }, Number.isFinite(start) && Number.isFinite(end) ? h('span', null, secs((end - start) / 1000)) : null,
        r.device ? h('span', null, deviceLabel(r.device)) : null, r.app ? h('span', { class: 'mono' }, appLabel(r.app)) : null,
        r.backend && r.backend.class ? backendBadge(r.backend.class) : null, exit ? h('span', null, exit) : null)),
    h('div', { class: 'runhead-actions' }, results ? [reportLink(id), shareableLink(id)] : null));
}
function summaryTiles(r) {
  const tests = r.tests || [];
  const counts = counted(tests, 'state');
  const unconfirmed = tests.filter(t => t.screen && t.screen.confirmed === 'unconfirmed').length;
  const kinds = counted(r.findings || [], 'kind');
  const kindText = Object.keys(kinds).sort((a, b) => KIND_ORDER.indexOf(a) - KIND_ORDER.indexOf(b)).map(k => k + ' ' + kinds[k]).join(' · ');
  const all = [tile('Findings', (r.findings || []).length, '', kindText || 'none')];
  for (const state of ['passed', 'found', 'aborted', 'error', 'notrun']) all.push(tile(labelOf(state)[2], counts[state] || 0));
  all.push(tile('Not confirmed', unconfirmed, '', 'screens opened, not proven'));
  return h('div', { class: 'counts' }, all);
}
function findingGroups(id, r) {
  const list = Array.isArray(r.findings) ? r.findings : [];
  if (!list.length) return h('section', { class: 'section' }, h('h2', null, 'Findings'), h('p', { class: 'muted' }, 'Nothing broke in this run.'));
  const order = f => { const at = HISTORY_ORDER.indexOf(f.history && f.history.state); return at < 0 ? HISTORY_ORDER.length : at; };
  const kinds = [...new Set(list.map(f => f.kind))].sort((a, b) => (KIND_ORDER.indexOf(a) + 1 || 99) - (KIND_ORDER.indexOf(b) + 1 || 99));
  const groups = kinds.map(kind => h('div', { class: 'list' }, h('h3', { class: 'small' }, said(kind, 'kind not known') + ' · ' + list.filter(f => f.kind === kind).length),
    list.filter(f => f.kind === kind).sort((a, b) => order(a) - order(b)).map(f => findingCard(f, id, true))));
  return h('section', { class: 'section' }, h('div', { class: 'sechead' }, h('h2', null, 'Findings'), h('span', null, 'New first')), h('div', { class: 'list' }, groups));
}
function burstLine(b) {
  const bits = ['#' + b.n + ' ' + fmt(b.events) + ' events'];
  if (b.stressor) bits.push(b.stressor.label + (b.stressor.effect === 'applied' ? '' : ' (' + b.stressor.effect + ')'));
  if (b.findings && b.findings.length) bits.push('finding ' + b.findings.join(', '));
  if (b.recovery) bits.push('recovery');
  if (b.escaped && b.escaped.length) bits.push('input escaped');
  if (b.rssMb) bits.push(b.rssMb + ' MB');
  return h('span', null, bits.join(' · '));
}
// The screens a test reached and the moves between them; every name and label is text of the device, put in with h().
function flowView(flow) {
  if (!flow || typeof flow !== 'object') return null;
  const screens = Array.isArray(flow.screens) ? flow.screens : [];
  const moves = Array.isArray(flow.moves) ? flow.moves : [];
  if (!screens.length && !moves.length) return null;
  const left = x => Object.entries(x.left || {}).map(([why, n]) => why + ' ' + n).join(', ');
  return h('div', { class: 'flow' },
    h('h4', { class: 'small' }, 'Screens reached'),
    h('ul', { class: 'small' }, screens.map(s => h('li', null, mono(said(s.activity, 'screen not named')), ' · level ' + fmt(s.level) + ' · ' + plural(s.visits || 0, 'visit', 'visits') + ' · ' + fmt(s.steps) + ' steps · ' + fmt(s.events) + ' events' + (left(s) ? ' · left: ' + left(s) : '')))),
    moves.length ? h('h4', { class: 'small' }, 'Moves') : null,
    moves.length ? h('ul', { class: 'small' }, moves.map(m => h('li', null, mono(said(m.from, '?') + ' → ' + said(m.to, '?')), ' · ' + said(m.outcome, '') + ' · by ' + said(m.by, 'none') + ' · x' + fmt(m.count) + ' · level ' + fmt(m.level),
      Array.isArray(m.via) && m.via.length ? h('span', { class: 'muted' }, ' · tapped: ' + m.via.map(String).join(', ')) : null))) : null);
}
// The last move the run made, for the Live place.
function screenNow(model) {
  const s = model.screen;
  if (!s) return null;
  return h('p', { class: 'small' }, 'Screen now: ', mono(said(s.to, '?')), ' · from ' + said(s.from, '?') + ' · ' + said(s.outcome, '') + ' · by ' + said(s.by, 'none') + ' · level ' + fmt(s.level), Array.isArray(s.via) && s.via.length ? h('span', { class: 'muted' }, ' · tapped: ' + s.via.map(String).join(', ')) : null);
}
function testDetail(t) {
  const m = t.metrics;
  const bursts = Array.isArray(t.bursts) ? t.bursts : [];
  const name = (t.screen ? t.screen.id : t.id) + ' · ' + (t.recipe ? t.recipe.name : '');
  return h('tr', { class: 'detailrow' }, h('td', { colspan: 10 },
    t.reason ? h('p', null, h('b', null, String(t.reason))) : null,
    bursts.length ? [h('div', { class: 'st-strata' }, strataRow(name, bursts, bursts.length, false, t.state)), h('div', { class: 'bursts-detail' }, bursts.map(burstLine))]
      : h('p', { class: 'muted small' }, 'No bursts ran.'),
    flowView(t.flow),
    (t.recoveries || []).map(x => h('p', { class: 'small' }, 'Recovery after burst ' + x.burst + ': ' + plainText(x.detail))),
    m && m.frames ? h('p', { class: 'small muted' }, 'Frames p50/p90/p95/p99: ' + [m.frames.p50Ms, m.frames.p90Ms, m.frames.p95Ms, m.frames.p99Ms].map(fmt).join(' / ') + ' ms · Launches: ' + ((m.launchMs || []).join(', ') || '-') + ' ms') : null,
    t.notes ? h('p', { class: 'small muted' }, (Array.isArray(t.notes) ? t.notes : [t.notes]).map(plainText).join(' ')) : null));
}
function testsTable(tests) {
  const rows = [];
  for (const t of tests) {
    const m = t.metrics;
    const open = RV.open[t.id] === true;
    const toggle = h('button', { class: 'st-btn st-btn-quiet st-btn-sm', type: 'button', id: 'row-' + t.id, 'aria-expanded': open ? 'true' : 'false',
      on: { click: () => { RV.open[t.id] = !open; keepFocus(drawPlace); } } }, open ? 'Close' : 'Open');
    rows.push(h('tr', null,
      h('td', { 'data-l': 'Screen' }, mono(t.screen ? t.screen.id : t.id), t.screen && t.screen.confirmed === 'unconfirmed' ? h('span', { class: 'st-unconfirmed' }, 'not confirmed') : null),
      h('td', { class: 'mono', 'data-l': 'Recipe' }, t.recipe ? t.recipe.name : ''), h('td', { class: 'mono', 'data-l': 'Seed' }, t.seed == null ? '' : String(t.seed)),
      h('td', { 'data-l': 'Status' }, stateBadge(t.state)), h('td', { class: 'st-n', 'data-l': 'Events' }, fmt(t.events && t.events.sent)),
      h('td', { class: 'st-n', 'data-l': 'Janky' }, m && m.frames && m.frames.jankyPct != null ? m.frames.jankyPct + '%' : '-', m && (m.noise || []).length ? h('span', { class: 'flag', title: 'Noise during the test: ' + m.noise.join(', ') }, ' ≈') : null),
      h('td', { class: 'st-n', 'data-l': 'CPU s' }, m && m.cpu && m.cpu.seconds != null ? (m.cpu.atLeast ? 'at least ' : '') + m.cpu.seconds : '-'),
      h('td', { class: 'st-n', 'data-l': 'Mem peak' }, m && m.memory && m.memory.rssPeakMb != null ? m.memory.rssPeakMb + ' MB' : '-'),
      h('td', { class: 'st-n', 'data-l': 'HTTP req / err' }, m && m.http && m.http.requests != null ? m.http.requests + ' / ' + fmt(m.http.errors) : '-'),
      h('td', { 'data-l': 'Details' }, toggle)));
    if (open) rows.push(testDetail(t));
  }
  const heads = ['Screen', 'Recipe', 'Seed', 'Status'].map(x => h('th', null, x)).concat(['Events', 'Janky', 'CPU s', 'Mem peak', 'HTTP req / err'].map(x => h('th', { class: 'st-n' }, x)), [h('th', null, 'Details')]);
  return h('section', { class: 'section' }, h('div', { class: 'sechead' }, h('h2', null, 'Tests'), h('span', null, 'Open a row for its bursts')),
    h('div', { class: 'st-card scroll' }, h('table', { class: 'st-table stack' }, h('thead', null, h('tr', null, heads)), h('tbody', null, rows))));
}
function runNotes(r) {
  const notes = [];
  for (const s of r.skipped || []) notes.push('Skipped ' + own(STRESSOR_NAME, s.stressor, String(s.stressor)) + ': ' + plainText(s.reason));
  for (const n of r.notes || []) notes.push(plainText(n));
  for (const e of r.stratErrors || []) notes.push('Strata problem: ' + plainText(e));
  if (!notes.length) return null;
  return h('section', { class: 'section' }, h('h2', null, 'Notes'), h('ul', { class: 'notes' }, notes.map(text => h('li', null, text))));
}
function drawRunView(id) {
  const root = $('#runs');
  const crumb = h('p', { class: 'small' }, h('a', { href: '#runs' }, 'Runs'), ' / ', mono(id));
  if (!safeId(id)) { fill(root, crumb, pagehead('Run not found')); return; }
  const moved = RV.key !== runsKey();
  const stale = moved && ((RV.data && RV.data.status.status === 'running' && !S.running.some(x => x.runId === RV.data.status.runId)) || !!RV.error);
  if (!RV.loading && (RV.id !== id || stale)) loadRun(id);
  if (RV.id !== id || (!RV.data && !RV.error)) { fill(root, crumb, h('p', { class: 'loading' }, 'Reading the run')); return; }
  if (RV.error) { fill(root, crumb, calloutBox('danger', 'found', 'The run could not be read', h('span', null, RV.error))); return; }
  const { status, results } = RV.data;
  const parts = [crumb, runHead(id, status, results)];
  const callouts = runCallouts(id, status, results);
  if (callouts.length) parts.push(h('div', { class: 'list' }, callouts));
  if (!results) {
    parts.push(h('p', { class: 'muted' }, 'This run has no results file yet.'));
  } else {
    if ((results.tests || []).length) parts.push(summaryTiles(results));
    parts.push(findingGroups(id, results));
    if ((results.tests || []).length) {
      parts.push(h('section', { class: 'section' }, h('div', { class: 'sechead' }, h('h2', null, 'Layers'), h('span', null, 'One layer for each test, one band for each burst')),
        h('div', { class: 'st-card st-card-body' }, h('div', { class: 'st-strata' }, results.tests.map(t => strataRow((t.screen ? t.screen.id : t.id) + ' · ' + (t.recipe ? t.recipe.name : ''),
          t.bursts || [], (t.bursts || []).length, false, t.state))), h('div', null, legend()))));
      parts.push(testsTable(results.tests));
    }
    parts.push(runNotes(results));
    parts.push(h('section', { class: 'section' }, h('h2', null, 'Share and ask'),
      h('p', { class: 'small muted' }, 'The shareable report leaves out captures and raw log lines. Text is redacted on a best effort basis: read it before you pass it on.'),
      h('div', { class: 'row' }, reportLink(id), shareableLink(id)),
      h('p', { class: 'small' }, 'The same findings for an agent or a script:'), cmd('strata findings ' + quote(id) + ' --json')));
  }
  fill(root, parts);
}
function drawRuns() {
  const named = hashParts()[1];
  if (named !== undefined && named !== '') drawRunView(named); else drawRunList();
}

// -- Replay: the same dialog as a first run on a phone ---------------------------------------------

async function replayRun(run, target, untilFirst) {
  if (S.starting) return;
  const body = { run, target, untilFirst: untilFirst === true };
  S.starting = true;
  keepFocus(drawPlace);  // Replay is off while the request is on its way
  const r = await api('api/replay', body);
  S.starting = false;
  keepFocus(drawPlace);
  if (r.status === 409 && r.data && Array.isArray(r.data.consentNeeded)) {
    S.asked = Object.assign({}, body);
    openConsent(r.data.consentNeeded);
    return;
  }
  if (!r.ok) {
    toast(errorText(r));
    return;
  }
  S.asked = null;
  S.lastRun = r.data.runId;
  toast('Replay ' + r.data.runId + ' started');
  await refreshRuns();
  location.hash = '#live';
  drawPlace();
}

// -- Findings: every problem across runs, and the trends -------------------------------------------

// The order and the grouping of `history._update_trends`: runs by run key, only tests that covered the screen, one series for each
// screen, device, build type and recipe digest (never the recipe name), and the same run keeps one point.
const COVERING_STATES = ['passed', 'found'];
const RUN_KEY = /^run-([0-9]{8})-([0-9]{6})(?:-([0-9]+))?$/;
function runKey(id) {
  const found = typeof id === 'string' ? RUN_KEY.exec(id) : null;
  return found ? [found[1], found[2], Number(found[3] || 1)] : ['', '', 0];
}
function compareRuns(a, b) {
  const x = runKey(a), y = runKey(b);
  for (let i = 0; i < 3; i += 1) {
    if (x[i] < y[i]) return -1;
    if (x[i] > y[i]) return 1;
  }
  return String(a).localeCompare(String(b));
}
const finite = value => (typeof value === 'number' && Number.isFinite(value) ? value : null);
function trendsOf(list) {
  const groups = new Map();
  for (const r of list.filter(x => x && Array.isArray(x.tests)).sort((a, b) => compareRuns(a.runId, b.runId))) {
    const device = said(r.device && r.device.model, 'unknown model');
    const build = r.app && r.app.buildType ? r.app.buildType : null;
    for (const t of r.tests) {
      if (!t || !COVERING_STATES.includes(t.state) || !t.screen || t.screen.id == null) continue;
      const m = t.metrics || {};
      const point = { runId: r.runId, jankyPct: finite(m.frames && m.frames.jankyPct), cpuPer1k: finite(m.cpu && m.cpu.per1kEvents), rssPeakMb: finite(m.memory && m.memory.rssPeakMb) };
      if (point.jankyPct === null && point.cpuPer1k === null && point.rssPeakMb === null) continue;
      const digest = t.recipe && t.recipe.digest != null ? t.recipe.digest : null;
      const key = JSON.stringify([t.screen.id, device, build, digest]);
      if (!groups.has(key)) groups.set(key, { screen: t.screen.id, recipe: t.recipe ? t.recipe.name : null, digest, device, build, points: [] });
      const group = groups.get(key);
      group.points = group.points.filter(p => p.runId !== r.runId).concat([point]);
    }
  }
  return [...groups.values()].filter(g => g.points.length >= 2);
}
async function loadFindings() {
  const key = S.pastKey;
  S.findingsKey = key;
  S.findingsBusy = true;
  const r = await api('api/findings');
  S.findingsBusy = false;
  if (r.ok && r.data && Array.isArray(r.data.findings)) { S.findings = r.data.findings; S.findingsError = null; } else S.findingsError = errorText(r);
  const ids = S.past.filter(x => ['completed', 'stopped'].includes(x.status) && safeId(x.runId)).map(x => x.runId).sort(compareRuns).slice(-8);
  const read = await Promise.all(ids.map(id => api(runPath(id))));
  S.trends = trendsOf(read.filter(x => x.ok && x.data && x.data.results).map(x => x.data.results));
  if (place() === 'findings') drawPlace();
}
function trendLine(label, unit, values) {
  const shown = values.filter(v => v !== null).map(v => Math.round(v * 10) / 10);
  if (!shown.length) return null;
  const before = shown.slice(0, -1);
  return label + ' ' + shown[shown.length - 1] + unit + (before.length ? ' · before ' + Math.min(...before) + ' to ' + Math.max(...before) + unit : '');
}
function trendCard(g) {
  const jank = g.points.map(p => p.jankyPct).filter(v => v !== null);
  const top = Math.max(...jank, 1);
  const bars = jank.length >= 2 ? h('span', { class: 'trend-bars', 'aria-hidden': 'true' }, jank.map(v => { const bar = h('i'); bar.style.height = Math.max(2, Math.round(v / top * 28)) + 'px'; return bar; })) : null;
  const lines = [trendLine('janky', '%', g.points.map(p => p.jankyPct)), trendLine('CPU per 1000 events', ' s', g.points.map(p => p.cpuPer1k)),
    trendLine('memory peak', ' MB', g.points.map(p => p.rssPeakMb))].filter(Boolean);
  return h('div', { class: 'st-card st-card-body' }, h('h3', { class: 'mono' }, said(g.screen, 'screen not known') + ' · ' + said(g.recipe, 'recipe not known')),
    h('p', { class: 'small muted' }, [g.device, g.build].filter(Boolean).join(' · ')),
    h('span', { class: 'st-spark' }, bars), lines.map(text => h('p', { class: 'small' }, text)));
}
function quietRuns(row) {
  const shown = (row.quiet || []).slice(0, 5);
  if (!shown.length) return null;
  return h('p', { class: 'small muted' }, 'Covered since by: ', shown.map((q, i) => [i ? ', ' : '', runLink(q.runId), [q.device, q.build].filter(Boolean).length ? ' (' + [q.device, q.build].filter(Boolean).join(', ') + ')' : '']));
}
function findingRow(row) {
  return h('article', { class: 'st-finding' }, h('div', { class: 'st-finding-main' },
    h('div', { class: 'st-finding-top' }, kindTag(row.kind), stateBadge(row.state), h('span', { class: 'small muted' }, 'Seen in ' + plural(row.seenCount || 0, 'run', 'runs'))),
    h('div', { class: 'st-finding-sig' }, said(row.signature, 'No signature')),
    h('div', { class: 'st-finding-meta' }, row.screen ? h('span', null, 'Screen: ' + row.screen) : null, h('span', null, 'First in ', runLink(row.firstRun)), h('span', null, 'Last in ', runLink(row.lastRun))),
    h('p', { class: 'small muted' }, historyLine({ state: row.state, seenCount: row.seenCount, firstRun: row.firstRun, quietRuns: row.quietRuns, since: row.since })),
    quietRuns(row)));
}
function drawFindings() {
  if (!S.findingsBusy && S.findingsKey !== S.pastKey && S.pastLoaded) loadFindings();
  const list = S.findings || [];
  const filter = S.findingFilter;
  const shown = list.filter(x => filter === 'all' || x.state === filter);
  const chip = (key, label) => h('button', { class: 'chipbtn', type: 'button', id: 'chip-' + key, 'aria-pressed': filter === key ? 'true' : 'false',
    on: { click: () => { S.findingFilter = key; keepFocus(drawFindings); } } }, label + ' (' + (key === 'all' ? list.length : list.filter(x => x.state === key).length) + ')');
  const parts = [h('div', { class: 'pagehead' }, h('h1', null, 'Findings'), h('p', null, 'Every different problem across runs, with how it stands now'))];
  if (S.findingsError) parts.push(calloutBox('danger', 'found', 'The findings could not be read', h('span', null, S.findingsError)));
  if (!S.findings && !S.findingsError) {
    parts.push(h('p', { class: 'loading' }, 'Reading the findings'));
  } else {
    parts.push(h('div', { class: 'chips' }, [['all', 'All']].concat(HISTORY_ORDER.map(k => [k, labelOf(k)[2]])).map(([k, label]) => chip(k, label))));
    parts.push(shown.length ? h('div', { class: 'list' }, shown.map(findingRow))
      : h('div', { class: 'st-card' }, h('div', { class: 'st-empty' }, h('div', { class: 'st-empty-title' }, 'No findings here'),
        h('div', { class: 'st-empty-text' }, 'A finding appears after a run saw a crash, a freeze or another problem.'))));
    const trends = S.trends || [];
    parts.push(h('section', { class: 'section' }, h('div', { class: 'sechead' }, h('h2', null, 'Trends'), h('span', null, 'Same device and build type only')),
      trends.length ? h('div', { class: 'grid2' }, trends.map(trendCard)) : h('p', { class: 'muted small' }, 'A trend needs two finished runs of the same screen and recipe on the same device and build type.')));
  }
  fill($('#findings'), parts);
}

const VIEWS = {
  'device': drawDevice,
  'new-run': drawNewRun,
  'live': drawLive,
  'runs': drawRuns,
  'findings': drawFindings,
};
const place = () => {
  const name = hashParts()[0];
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

{
const $ = (s, r = document) => r.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = n => n == null ? '—' : Number(n).toLocaleString('en-US');
const store = { get(k, d) { try { const v = localStorage.getItem('strata-proto-' + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('strata-proto-' + k, JSON.stringify(v)); } catch {} } };

const D = { catalogue: [], recipes: [], stressors: {}, scenarios: [], history: null, runs: {}, events: [] };
const S = {
  scenario: store.get('scenario', 'emulator-staging'), chosen: null, pending: {}, backendOverride: {}, firstRunOk: {},
  sel: { screens: ['MyUsage', 'AccountHistory'], recipes: null, custom: null, events: '', seed: String(10000 + Math.floor(Math.random() * 89999)), limit: '60', captures: 'normal', ack: false, query: '' },
  live: null, finished: null, protoOpen: false, findingFilter: 'all',
};

const scenario = () => D.scenarios.find(s => s.id === S.scenario) || D.scenarios[0];
const device = () => { const sc = scenario(); if (!sc.devices.length) return null; if (sc.devices.length === 1) return sc.devices[0]; return sc.devices.find(d => d.serial === S.chosen) || null; };
const backend = () => S.backendOverride[S.scenario] || scenario().backend;
const pending = () => S.pending[S.scenario] ?? scenario().pending;
const restricted = () => { const b = backend(); return !b || b.class !== 'test'; };
const recipeBy = n => D.recipes.find(r => r.name === n);
const screenBy = id => D.catalogue.find(s => s.id === id) || { id, name: id, confirm: 'activity' };

const STATE = { passed: ['passed', 'Passed'], found: ['found', 'Found'], aborted: ['aborted', 'Aborted'], error: ['error', 'Strata error'], notrun: ['notrun', 'Not run'], running: ['running', 'Running'] };
const RUNSTATE = { completed: ['passed', 'Completed'], stopped: ['notrun', 'Stopped'], interrupted: ['aborted', 'Interrupted'], refused: ['notrun', 'Refused'], running: ['running', 'Running'], stopping: ['running', 'Stopping'] };
const badge = (key, label) => `<span class="st-status st-status-${key}"><i class="st-glyph st-glyph-${key}"></i>${esc(label)}</span>`;
const stateBadge = (st, n) => { const [k, l] = STATE[st] || STATE.notrun; return badge(k, st === 'found' && n ? `Found ${n}` : l); };
const runBadge = st => { const [k, l] = RUNSTATE[st] || RUNSTATE.completed; return badge(k, l); };
const backendBadge = (cls, small) => {
  if (!cls) return '';
  const label = { test: 'Test backend', production: 'Production', unknown: 'Unknown backend' }[cls];
  return `<span class="st-backend st-backend-${cls}"${small ? ' style="height:18px"' : ''} title="${cls === 'test' ? 'Every recipe allowed' : 'No-tap recipes only'}"><span>${label}</span></span>`;
};
const SEVERE = ['crash', 'native-crash', 'anr', 'process-death'];
const kindTag = k => `<span class="st-kind${SEVERE.includes(k) ? ' st-kind-severe' : ''}">${esc(k)}</span>`;
const HISTORY = f => { const h = f.history || { state: 'new' };
  if (h.state === 'new') return '<span class="st-history st-history-new">New</span>';
  if (h.state === 'seen') return `<span class="st-history st-history-seen">Seen ${h.seenCount}×</span>`;
  if (h.state === 'quiet') return `<span class="st-history st-history-quiet">Not seen in ${h.quietRuns} covering runs</span>`;
  return `<span class="st-history st-history-quiet">Not covered since ${esc(h.since)}</span>`; };
const cmd = c => `<div class="st-cmd"><code>${esc(c)}</code><button class="st-copy" data-copy="${esc(c)}">Copy</button></div>`;
const appLabel = a => a ? `${a.package} · ${a.versionName} · ${a.flavor}${a.buildType[0].toUpperCase()}${a.buildType.slice(1)}` : '';
const devLabel = d => d ? `${d.model} · API ${d.api} · ${d.emulator ? 'emulator' : 'phone'}` : '';
const toast = msg => { const t = document.createElement('div'); t.className = 'toast'; t.setAttribute('role', 'status'); t.textContent = msg; document.body.append(t); setTimeout(() => t.remove(), 2600); };

function burstCell(b) {
  if (!b || b.state === 'future') return '<i class="st-burst st-burst-future"></i>';
  if (b.state === 'now') return '<i class="st-burst st-burst-now"></i>';
  const cls = ['st-burst'];
  if (b.events === 0) cls.push('st-burst-empty');
  if (b.stressor) cls.push('st-burst-stress');
  if (b.recovery) cls.push('st-burst-recover');
  if (b.findings?.length) cls.push('st-burst-finding');
  else if (b.escaped) cls.push('st-burst-escaped');
  const tip = [`Burst ${b.n}: ${b.events} events`, b.stressor && `${b.stressor.label} (${b.stressor.effect === 'applied' ? 'applied' : 'no effect' + (b.stressor.detail ? ': ' + b.stressor.detail : '')})`,
    b.findings?.length && `Finding ${b.findings.join(', ')}`, b.recovery && 'Recovery: app restarted', b.escaped && b.escaped].filter(Boolean).join(' · ');
  return `<i class="${cls.join(' ')}" title="${esc(tip)}"></i>`;
}
const strataRow = (t, href) => {
  const name = `${t.screen.id} · ${t.recipe.name}`;
  const cells = t.bursts.length ? t.bursts.map(burstCell).join('') : '<i class="st-burst st-burst-future" title="No bursts ran"></i>';
  return `<span class="st-strata-name" title="${esc(name)}">${href ? `<a href="${href}">${esc(name)}</a>` : esc(name)}</span><div class="st-bursts">${cells}</div>${stateBadge(t.state, t.findingIds?.length)}`;
};
const legend = `<div class="st-strata-legend"><span><i class="st-burst"></i>Burst</span><span><i class="st-burst st-burst-stress"></i>Stressor before it</span><span><i class="st-burst st-burst-finding"></i>Finding</span><span><i class="st-burst st-burst-recover"></i>Recovery</span><span><i class="st-burst st-burst-escaped"></i>Input escaped</span><span><i class="st-burst st-burst-future"></i>Not run yet</span></div>`;

function topbar(place) {
  const sc = scenario(), d = device(), b = backend();
  const nav = [['device', 'Device'], ['new', 'New run'], ['live', 'Live'], ['runs', 'Runs'], ['findings', 'Findings']]
    .map(([id, l]) => `<a href="#${id}"${place === id ? ' aria-current="page"' : ''}>${l}</a>`).join('');
  let ctx = '';
  if (S.live && !['completed', 'stopped', 'interrupted'].includes(S.live.status)) ctx += `<a class="st-chip st-chip-live" href="#live"><i class="st-glyph st-glyph-running"></i>Test ${S.live.cur + 1} of ${S.live.tests.length}</a>`;
  if (!sc.devices.length) ctx += '<span class="st-chip"><b>No device</b></span>';
  else if (!d) ctx += `<select class="devselect" id="devpick" aria-label="Choose a device"><option value="">Choose a device (${sc.devices.length} connected)</option>${sc.devices.map(x => `<option value="${esc(x.serial)}">${esc(devLabel(x))}</option>`).join('')}</select>`;
  else ctx += `<span class="st-chip" title="${esc(d.serial)}"><b>${esc(d.model)}</b><span class="st-chip-meta">API ${d.api} · ${d.emulator ? 'emulator' : 'phone'}</span></span>`;
  if (d && sc.app) ctx += `<span class="st-chip"><b class="st-mono">${esc(sc.app.package)}</b><span class="st-chip-meta">${esc(sc.app.versionName)} · ${esc(sc.app.flavor)}Debug</span></span>`;
  if (d && b) ctx += backendBadge(b.class);
  $('#top').innerHTML = `<header class="st-topbar"><a class="st-topbar-name" href="#device"><span class="st-topbar-mark" aria-hidden="true"><i></i><i></i><i></i><i></i></span>strata</a><nav class="st-nav" aria-label="Places">${nav}</nav><div class="st-topbar-context">${ctx}</div></header>`;
  const p = pending();
  $('#banner').innerHTML = d && p.length ? `<div class="st-banner" role="status"><i class="st-glyph st-glyph-aborted"></i><span><b>Device not restored.</b> ${p.length} changes from the last run are waiting: ${esc(p.map(x => x.key).join(', '))}.</span><a class="st-btn st-btn-sm" href="#device">Show changes</a><button class="st-btn st-btn-sm st-btn-primary" data-act="restore" style="margin-left:0">Restore now</button></div>` : '';
}

function viewDevice() {
  const sc = scenario(), d = device(), b = backend();
  if (!sc.devices.length) return `<div class="pagehead"><h1>Device</h1></div><div class="st-card"><div class="st-empty"><div class="st-empty-art" aria-hidden="true"><i></i><i></i><i></i><i></i></div><div class="st-empty-title">No device connected</div><div class="st-empty-text">Plug in a phone with USB debugging on, or start an emulator. Strata uses the one adb sees.</div>${cmd('adb devices')}</div></div>`;
  if (!d) return `<div class="pagehead"><h1>Device</h1><p>Nothing runs until you pick one.</p></div><div class="st-callout st-callout-warn"><i class="st-glyph st-glyph-aborted"></i><span class="st-callout-title">${sc.devices.length} devices connected</span><span>Strata never guesses. Pick the device to use, or pass <span class="mono">--device &lt;serial&gt;</span> on the command line.</span></div>
    <div class="grid2" style="margin-top:var(--space-4)">${sc.devices.map(x => `<div class="st-card"><div class="st-card-head"><h3>${esc(x.model)}</h3><span class="spacer"></span><span class="muted small mono">${esc(x.serial)}</span></div><div class="st-card-body"><dl class="facts"><dt>Android</dt><dd>${esc(x.android)} (API ${x.api})</dd><dt>Kind</dt><dd>${x.emulator ? 'Emulator' : 'Phone'} · ${esc(x.connection.toUpperCase())}</dd></dl><div style="margin-top:var(--space-3)"><button class="st-btn st-btn-primary" data-act="choose" data-serial="${esc(x.serial)}">Use this device</button></div></div></div>`).join('')}</div>`;
  const checks = sc.doctor.slice().sort((x, y) => ['fail', 'warn', 'ok'].indexOf(x.status) - ['fail', 'warn', 'ok'].indexOf(y.status));
  const glyph = { ok: ['passed', 'ok'], warn: ['aborted', 'warn'], fail: ['found', 'fail'] };
  const checkRows = checks.map(c => `<div class="st-check st-check-${glyph[c.status][1]}"><i class="st-glyph st-glyph-${glyph[c.status][0]}"></i><span class="st-check-title">${esc(c.title)}</span><span></span><span class="st-check-detail">${esc(c.detail)}</span>${c.fix ? `<div class="st-check-fix">${cmd(c.fix)}</div>` : ''}</div>`).join('');
  const ev = b.evidence.length ? `<div class="scroll"><table class="st-table"><thead><tr><th>Host called</th><th>Kind</th><th class="st-n">Calls</th></tr></thead><tbody>${b.evidence.map(e => `<tr><td class="mono">${esc(e.host)}</td><td>${esc(e.kind)}</td><td class="st-n">${e.calls}</td></tr>`).join('')}</tbody></table></div>` : `<p class="muted">${esc(b.reason)}</p><div><button class="st-btn" data-act="openapp">Open the app and watch its calls</button></div>`;
  const rule = b.class === 'test' ? 'Every recipe can run.' : b.class === 'production' ? 'Only no-tap recipes can run: Strata never taps on production.' : 'Treated like production until the calls are seen: no-tap recipes only.';
  const p = pending();
  return `<div class="pagehead"><h1>Device</h1><p>Checked ${esc(b.decidedAt ? 'at ' + b.decidedAt : 'just now')}.</p></div>
  <div class="grid2">
    <div class="st-card"><div class="st-card-head"><h3>${esc(d.model)}</h3><span class="spacer"></span><span class="muted small mono">${esc(d.serial)}</span></div><div class="st-card-body"><dl class="facts"><dt>Android</dt><dd>${esc(d.android)} (API ${d.api})</dd><dt>Kind</dt><dd>${d.emulator ? 'Emulator' : 'Phone'} · ${esc(d.connection.toUpperCase())}</dd><dt>Screen</dt><dd>${d.screen.widthPx} × ${d.screen.heightPx} px · ${d.screen.density} dpi</dd><dt>ABI</dt><dd class="mono">${esc(d.abi)}</dd><dt>Battery</dt><dd>${d.battery.level}% · ${d.battery.tempC} °C</dd></dl></div></div>
    <div class="st-card"><div class="st-card-head"><h3>App</h3><span class="spacer"></span>${badge('passed', 'Debuggable')}</div><div class="st-card-body"><dl class="facts"><dt>Package</dt><dd class="mono">${esc(sc.app.package)}</dd><dt>Version</dt><dd>${esc(sc.app.versionName)} (${sc.app.versionCode})</dd><dt>Build</dt><dd class="mono">${esc(sc.app.flavor)}Debug</dd><dt>Screens</dt><dd>${D.catalogue.length - 1} from the deeplink registry</dd></dl></div></div>
  </div>
  <section class="section"><div class="sechead"><h2>Backend</h2>${backendBadge(b.class)}</div><div class="st-card"><div class="st-card-body list"><p><b>${esc(rule)}</b> ${b.class !== 'unknown' ? 'Decided from the hosts the app called after launch.' : ''}</p>${ev}<p class="small muted">${esc(b.notSeen)}</p></div></div></section>
  <section class="section"><div class="sechead"><h2>Checks</h2><span>${checks.filter(c => c.status === 'ok').length} of ${checks.length} ok</span></div><div class="st-card">${checkRows}</div>${cmd('strata doctor')}</section>
  ${p.length ? `<section class="section"><div class="sechead"><h2>Waiting to be put back</h2><span>From the run that ended without restoring</span></div><div class="st-card scroll"><table class="st-table stack"><thead><tr><th>Change</th><th>Was</th><th>Now</th><th>Since</th></tr></thead><tbody>${p.map(x => `<tr><td>${esc(x.key)}</td><td class="mono">${esc(x.original)}</td><td class="mono">${esc(x.current)}</td><td class="small muted">${esc(x.since.replace('T', ' '))}</td></tr>`).join('')}</tbody></table></div><div class="row"><button class="st-btn st-btn-primary" data-act="restore">Restore now</button><span class="small muted">Same as</span>${cmd('strata restore')}</div></section>` : ''}`;
}

function selection() {
  const sel = S.sel;
  const recipes = (sel.recipes || defaultRecipes()).map(recipeBy).filter(Boolean);
  const screens = sel.screens.length ? sel.screens : [];
  const tests = [];
  screens.forEach(s => recipes.forEach(r => tests.push({ screen: s, recipe: r })));
  return { recipes, screens, tests };
}
const defaultRecipes = () => restricted() ? ['sweep'] : ['taps', 'restore'];
const eventsFor = r => Number(S.sel.events) || r.events;
function estimate(tests) {
  let input = 0, bounds = 0;
  tests.forEach(t => { const ev = eventsFor(t.recipe); input += ev * (t.recipe.throttleMs || 50) / 1000; bounds += Math.ceil(ev / t.recipe.burst) * 1.5; });
  const open = tests.length * 6;
  return { input, bounds, open, total: input + bounds + open };
}
const mins = s => s < 90 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`;

function viewNew() {
  const sc = scenario(), d = device(), b = backend();
  const { recipes, tests } = selection();
  const q = S.sel.query.trim().toLowerCase();
  const pool = D.catalogue.filter(s => s.id !== 'app');
  const matches = (q ? pool.filter(s => s.id.toLowerCase().includes(q) || s.name.toLowerCase().includes(q) || s.keywords.some(k => k.toLowerCase().includes(q))) : pool.filter(s => S.sel.screens.includes(s.id)).concat(pool.filter(s => !S.sel.screens.includes(s.id)))).slice(0, 60);
  const whole = S.sel.screens.includes('app');
  const items = matches.map(s => `<label class="st-picker-item"><input type="checkbox" class="st-check-box" data-screen="${esc(s.id)}"${S.sel.screens.includes(s.id) ? ' checked' : ''}${whole ? ' disabled' : ''}><span>${esc(s.name)}<small>${esc(s.id)}</small></span>${s.confirm === 'unconfirmed' ? '<span class="st-unconfirmed" title="Strata can open it but not prove it showed (a tab inside MainActivity)">not confirmed</span>' : '<span></span>'}</label>`).join('');
  const cards = D.recipes.map(r => {
    const refused = restricted() && !r.noTap;
    const on = (S.sel.recipes || defaultRecipes()).includes(r.name);
    const layers = Object.keys(D.stressors).map(k => `<i${r.stressors[k] ? ' class="on"' : ''}></i>`).join('');
    return `<button class="st-recipe" role="checkbox" aria-checked="${on && !refused}" ${refused ? 'aria-disabled="true"' : ''} data-recipe="${esc(r.name)}"><span class="st-recipe-name">${esc(r.name)}</span>${r.noTap ? '<span class="st-notap">No taps</span>' : ''}<span class="st-recipe-desc">${esc(r.description)}</span>${refused ? `<span class="st-recipe-why">Taps are not allowed on a ${b.class} backend</span>` : `<span class="st-recipe-layers" title="Stressors it uses">${layers}</span>`}<span class="small muted">${fmt(r.events)} events</span></button>`;
  }).join('');
  const caps = (S.sel.custom || {});
  const custom = Object.entries(D.stressors).map(([k, l]) => {
    const skip = k === 'language' ? 'needs a language the app follows' : k === 'largescreen' && d && !d.emulator ? 'no effect expected on this phone' : null;
    return `<div class="st-toggle-row"><input type="checkbox" class="st-toggle" data-stressor="${k}" aria-label="${esc(l)}"${caps[k] ? ' checked' : ''}${skip ? ' disabled' : ''}><span>${esc(l)}${skip ? ` <span class="st-toggle-why">· ${esc(skip)}</span>` : ''}</span><input class="st-input st-input-mono st-rate" aria-label="${esc(l)} rate" data-rate="${k}" value="${caps[k] ? Math.round(caps[k] * 100) + '%' : '0%'}"${skip ? ' disabled' : ''}></div>`;
  }).join('');
  const est = estimate(tests);
  const reasons = [];
  if (!d) reasons.push(sc.devices.length ? 'Choose a device first.' : 'Connect a device first.');
  if (S.live && ['running', 'stopping'].includes(S.live.status)) reasons.push('A run is going on this device.');
  if (!tests.length) reasons.push(S.sel.screens.length ? 'Pick at least one recipe.' : 'Pick at least one screen.');
  if (restricted() && !S.sel.ack) reasons.push(`Tick the ${b?.class || ''} backend acknowledgement.`);
  if (sc.firstRun && d && !d.emulator && !S.firstRunOk[d.serial]) reasons.push('Accept the first-run notice for this phone.');
  const command = `strata run ${S.sel.screens.map(s => '--screen ' + s).join(' ')} ${recipes.map(r => '--recipe ' + r.name).join(' ')}${S.sel.events ? ' --events ' + S.sel.events : ''} --seed ${S.sel.seed}${S.sel.limit ? ' --max-minutes ' + S.sel.limit : ''}${S.sel.captures === 'none' ? ' --no-captures' : ''}${restricted() ? ' --allow-production-backend' : ''}`.replace(/\s+/g, ' ').trim();
  const skipped = [d && d.api < 33 ? 'App language: needs Android 13' : 'App language: the app keeps its own language setting', d && !d.emulator ? 'Logout recovery: no emulator snapshot on a phone, so a logout ends the run' : null, 'Slow network: next release'].filter(Boolean);
  const hazard = restricted() && d ? `<div class="st-callout st-callout-hazard"><i class="st-glyph st-glyph-aborted"></i><span class="st-callout-title">${b.class === 'production' ? 'This build talks to the production backend' : 'The backend is not known yet'}</span><span>${b.class === 'production' ? `Calls to ${esc(b.evidence.find(e => e.kind === 'production')?.host || 'a production host')} were seen.` : 'No calls were seen, so Strata treats it like production.'} Strata will open, scroll and stress screens but never tap. Opening screens still makes the app's normal calls.</span><label><input type="checkbox" class="st-check-box" data-act="ack"${S.sel.ack ? ' checked' : ''}> I understand, run no-tap recipes only</label></div>` : '';
  const first = sc.firstRun && d && !d.emulator && !S.firstRunOk[d.serial] ? `<div class="st-callout st-callout-warn"><i class="st-glyph st-glyph-aborted"></i><span class="st-callout-title">First run on this phone</span><span>Strata changes these settings during a run and puts each one back afterwards:</span><ul class="small"><li>rotation lock and screen rotation</li><li>font size and dark mode</li><li>Wi-Fi and mobile data</li><li>app permissions (only ones it can restore exactly)</li></ul><label><input type="checkbox" class="st-check-box" data-act="firstrun"> Continue on this phone</label></div>` : '';
  const busy = S.live && ['running', 'stopping'].includes(S.live.status) ? `<div class="st-callout st-callout-warn"><i class="st-glyph st-glyph-running"></i><span class="st-callout-title">A run is going on this device</span><span>One run per device at a time. <a href="#live">Watch it</a> or stop it first.</span></div>` : '';
  return `<div class="pagehead"><h1>New run</h1><p>${d ? esc(devLabel(d)) + ' · ' + esc(appLabel(sc.app)) : 'No device'}</p></div>
  <div class="cols"><div>
    <section class="section"><div class="sechead"><h2>Screens</h2><span>${D.catalogue.length - 1} in the catalogue</span></div>
      <div class="st-picker"><div class="st-picker-search picker-tools"><input class="st-input" id="screenq" type="search" placeholder="Search by name, id or keyword (English or Arabic)" value="${esc(S.sel.query)}" aria-label="Search screens"></div>
      <label class="st-picker-item whole"><input type="checkbox" class="st-check-box" data-screen="app"${whole ? ' checked' : ''}><span>Whole app<small>roam: input can go anywhere in the app</small></span><span></span></label>
      <div class="picker-list">${items || '<p class="st-withheld">No screen matches.</p>'}</div>
      <div class="st-picker-foot"><span>${whole ? 'Whole app' : S.sel.screens.length + ' selected'}</span>${S.sel.screens.length ? '<a href="#new" data-act="clear">Clear</a>' : ''}</div></div></section>
    <section class="section"><div class="sechead"><h2>Recipes</h2><span>${restricted() ? 'No-tap only on this backend' : 'Pick one or more'}</span></div><div class="st-recipes">${cards}</div>
      <details class="custom"><summary>Custom: switch single stressors on and off</summary>${custom}</details></section>
    <section class="section"><h2>Limits</h2><div class="fields">
      <label class="st-field"><span class="st-label">Events per test</span><input class="st-input st-input-mono" id="f-events" inputmode="numeric" placeholder="recipe default" value="${esc(S.sel.events)}"><span class="st-field-hint">Blank: each recipe's own</span></label>
      <label class="st-field"><span class="st-label">Seed</span><input class="st-input st-input-mono" id="f-seed" inputmode="numeric" value="${esc(S.sel.seed)}"><span class="st-field-hint">Same seed, same input</span></label>
      <label class="st-field"><span class="st-label">Time limit, min</span><input class="st-input st-input-mono" id="f-limit" inputmode="numeric" value="${esc(S.sel.limit)}"><span class="st-field-hint">Whole plan</span></label>
      <label class="st-field"><span class="st-label">Captures</span><select class="st-input" id="f-caps"><option value="normal"${S.sel.captures === 'normal' ? ' selected' : ''}>For findings only</option><option value="none"${S.sel.captures === 'none' ? ' selected' : ''}>None</option></select><span class="st-field-hint">Screenshots can show account data</span></label>
    </div></section>
  </div>
  <aside class="sticky">${busy}${first}${hazard}
    <div class="st-card summary"><div class="st-card-head"><h3>${tests.length} test${tests.length === 1 ? '' : 's'}</h3><span class="spacer"></span>${backendBadge(b?.class, true)}</div><div class="st-card-body">
      ${tests.length ? `<div class="plan">${tests.map((t, i) => `<div><span class="muted mono">${i + 1}</span><b>${esc(t.screen)} · ${esc(t.recipe.name)}</b><span class="muted">${fmt(eventsFor(t.recipe))}</span></div>`).join('')}</div>` : '<p class="muted small">Tick screens and recipes to build the plan.</p>'}
      <div class="estimate"><span>Input (events × pace)</span><span>${mins(est.input)}</span><span>Burst boundaries</span><span>${mins(est.bounds)}</span><span>Opening screens</span><span>${mins(est.open)}</span><span class="total">Estimate</span><span class="total">≈ ${mins(est.total)}</span></div>
      <div><span class="st-label">Skipped on this device</span><ul class="notes small">${skipped.map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>
      <button class="st-btn st-btn-primary" data-act="start"${reasons.length ? ' disabled' : ''}>Start run</button>
      ${reasons.length ? `<p class="why">${reasons.map(esc).join(' ')}</p>` : ''}
      <details><summary class="small">Show command</summary><div style="margin-top:var(--space-2)">${cmd(command)}</div></details>
    </div></div>
  </aside></div>`;
}

function buildLiveFromSelection(tests, seed, crashTest = 1) {
  let rnd = Number(seed) || 1;
  const rand = () => (rnd = (rnd * 1103515245 + 12345) % 2147483648) / 2147483648;
  const events = [{ t: 0, type: 'run-started', tests: tests.length }];
  let t = 0;
  const built = tests.map((x, i) => {
    const r = x.recipe, n = Math.min(10, Math.ceil(eventsFor(r) / r.burst));
    const id = `t${i + 1}`, st = Object.entries(r.stressors);
    events.push({ t, type: 'test-started', test: id });
    for (let k = 1; k <= n; k++) {
      t += 1;
      if (st.length && k > 1 && (r.noTap || rand() < 0.45)) { const [name] = r.noTap ? st[(k - 2) % st.length] : st[Math.floor(rand() * st.length)]; events.push({ t, type: 'stressor', test: id, burst: k, name, label: D.stressors[name], effect: name === 'largescreen' && !device()?.emulator ? 'no-effect' : 'applied' }); }
      events.push({ t: t + 0.5, type: 'burst', test: id, burst: k, events: Math.min(r.burst, eventsFor(r)), rssMb: 220 + Math.floor(rand() * 90) });
      if (i === crashTest && k === Math.min(4, n) && !r.noTap) { events.push({ t: t + 0.6, type: 'finding', test: id, burst: k, finding: 'F-0011', kind: 'crash', signature: 'IllegalStateException: Fragment not attached to a context', frame: 'at com.etisalat.view.history.AccountHistoryFragment.onDataLoaded(AccountHistoryFragment.kt:96)' }); events.push({ t: t + 0.8, type: 'recovery', test: id, burst: k }); }
    }
    events.push({ t: t + 0.9, type: 'test-ended', test: id });
    return { id, n: i + 1, screen: { id: x.screen, confirmed: screenBy(x.screen).confirm === 'unconfirmed' ? 'unconfirmed' : 'confirmed' }, recipe: { name: r.name, noTap: r.noTap }, seed: Number(seed) + i, events: { planned: eventsFor(r), sent: 0 }, state: 'notrun', bursts: Array.from({ length: n }, (_, j) => ({ n: j + 1, state: 'future' })), metrics: null, findingIds: [] };
  });
  events.push({ t: t + 1.5, type: 'run-ended' });
  return { tests: built, events };
}

function startLive(spec) {
  stopTimer();
  const sc = scenario();
  S.live = { runId: spec.runId, folder: spec.folder, status: 'running', started: Date.now() - (spec.clock || 0) * 20000, clock: spec.clock || 0, speed: S.live?.speed || 1, cur: 0, ei: 0,
    tests: spec.tests, events: spec.events, feed: [], ticker: [], findings: [], estimateMin: spec.estimateMin || 20,
    device: device(), app: sc.app, backend: backend(), replayOf: spec.replayOf || null };
  S.live.tests.forEach(t => { t.state = 'notrun'; t.events.sent = 0; t.findingIds = []; t.bursts = t.bursts.map(b => ({ n: b.n, state: 'future', _plan: b })); });
  advance(true);
  S.timer = setInterval(() => advance(false), 120);
}
function stopTimer() { if (S.timer) clearInterval(S.timer); S.timer = null; }

function apply(e) {
  const L = S.live, ti = e.test ? Number(e.test.slice(1)) - 1 : -1, t = L.tests[ti];
  const log = text => L.ticker.unshift({ at: e.t, text });
  if (e.type === 'test-started') { L.cur = ti; t.state = 'running'; t.bursts[0] && (t.bursts[0].state = 'now'); log(`Test ${ti + 1} started: ${t.screen.id} · ${t.recipe.name}`); }
  if (e.type === 'stressor') { const b = t.bursts[e.burst - 1]; b.stressor = { name: e.name, label: e.label, effect: e.effect }; log(`${e.label}: ${e.effect === 'applied' ? 'applied' : 'no effect'}`); }
  if (e.type === 'burst') { const b = t.bursts[e.burst - 1]; Object.assign(b, { state: 'done', events: e.events, rssMb: e.rssMb }); t.events.sent += e.events; const nx = t.bursts[e.burst]; if (nx) nx.state = 'now'; L.rss = e.rssMb; }
  if (e.type === 'finding') { const b = t.bursts[e.burst - 1]; b.findings = [e.finding]; t.findingIds.push(e.finding); t.state = 'running';
    const f = { id: e.finding, kind: e.kind, signature: e.signature, frame: e.frame, count: 1, tests: [e.test], first: { test: e.test, burst: e.burst, event: (e.burst - 1) * 80 + 37, after: b.stressor?.label || null }, history: { state: 'new' },
      evidence: { capture: { state: S.sel.captures === 'none' ? 'off' : 'kept', reason: S.sel.captures === 'none' ? 'Captures off for this run' : null, offsetS: 0.9, screen: screenBy(t.screen.id).name }, log: [`E AndroidRuntime: FATAL EXCEPTION: main`, `E AndroidRuntime: java.lang.${e.signature}`] },
      replay: { command: `strata replay ${e.finding} --until-first`, class: 'same-input', differs: [], reproduced: { times: 1, of: 1 } }, stack: [`java.lang.${e.signature}`, e.frame] };
    L.findings.push(f); L.feed.unshift(f); log(`Finding ${e.finding}: ${e.kind}`); }
  if (e.type === 'recovery') { t.bursts[e.burst - 1].recovery = true; log('Recovered: force-stopped, settings restored, screen reopened'); }
  if (e.type === 'test-ended') { t.state = t.findingIds.length ? 'found' : 'passed'; t.metrics = fakeMetrics(t); }
  if (e.type === 'run-ended') finish('completed');
}
function fakeMetrics(t) {
  const sent = t.events.sent || 1, rss = t.bursts.map(b => b.rssMb).filter(Boolean);
  return { frames: { jankyPct: Math.round((5 + (t.n * 37 % 90) / 10) * 10) / 10, p90Ms: 14 + t.n % 9, total: sent * 9 }, cpu: { seconds: Math.round(sent * 0.042 * 10) / 10, atLeast: true },
    memory: { pssStartMb: 214, rssPeakMb: Math.max(...rss, 230), pssEndMb: 241 }, http: { requests: 40 + t.n * 7, errors: t.n % 3, latencyP90Ms: 600 + t.n * 40 }, launchMs: [700 + t.n * 13], noise: [] };
}
function advance(first) {
  const L = S.live;
  if (!L || !['running', 'stopping'].includes(L.status)) return;
  if (!first) L.clock += 0.12 * L.speed * 0.6;
  let changed = first;
  while (L.ei < L.events.length && L.events[L.ei].t <= L.clock) {
    const e = L.events[L.ei++];
    apply(e); changed = true;
    if (L.status === 'stopping' && e.type === 'burst') { finish('stopped'); break; }
  }
  if (changed && place() === 'live') render();
  else if (changed) topbar(place());
}
function finish(status) {
  const L = S.live; stopTimer();
  L.status = status;
  L.tests.forEach(t => { if (t.state === 'running') { t.state = status === 'stopped' ? (t.findingIds.length ? 'found' : 'aborted') : 'passed'; t.reason = status === 'stopped' ? 'Stopped by you during this test' : null; t.metrics = fakeMetrics(t); }
    if (t.state === 'notrun') { t.reason = status === 'stopped' ? 'Run stopped before this test' : null; } t.bursts.forEach(b => { if (b.state === 'now') b.state = 'future'; }); });
  L.ended = Date.now();
  S.finished = liveResults();
  D.runs[S.finished.runId] = S.finished;
  D.history.runs = [historyRow(S.finished)].concat(D.history.runs.filter(r => r.runId !== S.finished.runId));
  toast(status === 'stopped' ? 'Run stopped. Device put back: 3 changes restored.' : 'Run completed. Device put back.');
  render();
}
function liveResults() {
  const L = S.live;
  return { schema: 'strata/1', runId: L.runId, folder: L.folder, status: L.status, exitCode: L.status === 'stopped' ? 3 : (L.findings.length ? 1 : 0), restored: true,
    startedAt: new Date(L.started).toISOString().slice(0, 19), endedAt: new Date(L.ended).toISOString().slice(0, 19), device: L.device, app: L.app, backend: L.backend,
    plan: { name: null, tests: L.tests.length }, tests: L.tests.map(t => ({ ...t, bursts: t.bursts.map(({ _plan, ...b }) => b) })), findings: L.findings, skipped: [], notes: ['Text evidence is redacted on a best-effort basis.'], stratErrors: [] };
}
function historyRow(r) {
  const states = {}; r.tests.forEach(t => { states[t.state] = (states[t.state] || 0) + 1; });
  return { runId: r.runId, folder: r.folder, status: r.status, exitCode: r.exitCode, startedAt: r.startedAt, endedAt: r.endedAt, device: r.device?.model, app: `${r.app.package} ${r.app.versionName} ${r.app.flavor}Debug`, backend: r.backend.class, tests: states, findings: r.findings.length, restored: r.restored, reason: r.reason };
}

function viewLive() {
  const L = S.live;
  if (!L) return `<div class="pagehead"><h1>Live</h1></div><div class="st-card"><div class="st-empty"><div class="st-empty-art" aria-hidden="true"><i></i><i></i><i></i><i></i></div><div class="st-empty-title">No run is going</div><div class="st-empty-text">Start one from New run. Closing this page never stops a run.</div><a class="st-btn st-btn-primary" href="#new">New run</a></div></div>`;
  const done = !['running', 'stopping'].includes(L.status);
  const t = L.tests[L.cur];
  const elapsed = ((L.ended || Date.now()) - L.started) / 1000;
  const segs = L.tests.map(x => { const k = { passed: 'passed', found: 'found', aborted: 'aborted', error: 'error' }[x.state]; return k ? `<i class="st-p-${k}" style="width:${100 / L.tests.length}%"></i>` : x.state === 'running' ? `<i class="st-p-now" style="width:${100 / L.tests.length * (x.bursts.filter(b => b.state === 'done').length / x.bursts.length)}%"></i>` : ''; }).join('');
  const feed = L.feed.map(f => `<article class="st-finding"><div class="st-finding-main"><div class="st-finding-top">${kindTag(f.kind)}${HISTORY(f)}<span class="small muted">Test ${f.first.test.slice(1)} · burst ${f.first.burst}</span></div><div class="st-finding-sig">${esc(f.signature)}</div><div class="st-finding-frame">${esc(f.frame)}</div></div></article>`).join('');
  const doneCall = done ? `<div class="st-callout ${L.status === 'stopped' ? 'st-callout-warn' : ''}"><i class="st-glyph st-glyph-${L.status === 'stopped' ? 'aborted' : 'passed'}"></i><span class="st-callout-title">${L.status === 'stopped' ? 'Run stopped' : 'Run completed'}: ${L.findings.length} finding${L.findings.length === 1 ? '' : 's'}</span><span>The device was put back as it was. ${L.status === 'stopped' ? 'Tests after the current one did not run.' : ''}</span><div class="row" style="margin-top:var(--space-2)"><a class="st-btn st-btn-primary" href="#run-${esc(L.runId)}">Open report</a><a class="st-btn" href="#new">New run</a></div></div>` : '';
  return `<div class="st-runhead"><div><div class="st-runhead-title">${esc(L.folder)} ${runBadge(L.status)}</div><div class="st-runhead-meta"><span>Test ${L.cur + 1} of ${L.tests.length}</span><span>${mins(elapsed)}${done ? '' : ` of ≈ ${L.estimateMin} min`}</span><span>${esc(devLabel(L.device))}</span><span class="mono">${esc(L.app.package)}</span>${backendBadge(L.backend.class, true)}${L.replayOf ? `<span>Replay of ${esc(L.replayOf)}</span>` : ''}</div></div>
    <div class="runhead-actions">${done ? '' : `<span class="speed" role="group" aria-label="Prototype speed">${[1, 2, 6].map(s => `<button data-speed="${s}" aria-pressed="${L.speed === s}">${s}×</button>`).join('')}</span><button class="st-btn st-btn-stop" data-act="stop">${L.status === 'stopping' ? 'Stop now' : 'Stop'}</button>`}</div>
    <div class="st-progress">${segs}</div></div>
  ${L.status === 'stopping' ? '<p class="why" style="margin-top:var(--space-2)">Finishing the current burst, then putting the device back. Press again to stop at once.</p>' : ''}
  <div class="live-grid" style="margin-top:var(--space-5)"><div class="list">
    ${doneCall}
    ${done ? '' : `<section class="section"><div class="sechead"><h2>Now: ${esc(screenBy(t.screen.id).name)} · <span class="mono">${esc(t.recipe.name)}</span></h2><span>${t.screen.confirmed === 'unconfirmed' ? '<span class="st-unconfirmed">not confirmed</span>' : 'screen confirmed'}</span></div>
      <div class="st-card st-card-body"><div class="st-strata">${strataRow(t)}</div></div>
      <div class="st-tiles"><div class="st-tile"><span class="st-label">Events sent</span><span class="st-tile-value">${fmt(t.events.sent)}<small>of ${fmt(t.events.planned)}</small></span></div><div class="st-tile"><span class="st-label">Memory now</span><span class="st-tile-value">${L.rss || '—'}<small>MB RSS</small></span></div><div class="st-tile"><span class="st-label">Stressors applied</span><span class="st-tile-value">${t.bursts.filter(b => b.stressor?.effect === 'applied').length}<small>· ${t.bursts.filter(b => b.stressor?.effect === 'no-effect').length} no effect</small></span></div></div></section>`}
    <section class="section"><div class="sechead"><h2>Plan</h2><span>${L.tests.filter(x => !['notrun', 'running'].includes(x.state)).length} of ${L.tests.length} done</span></div><div class="st-card st-card-body"><div class="st-strata">${L.tests.map(x => strataRow(x)).join('')}</div><div style="margin-top:var(--space-3)">${legend}</div></div></section>
  </div><aside class="list">
    <section class="section"><div class="sechead"><h2>Findings</h2><span>${L.findings.length}</span></div><div class="feed">${feed || '<p class="muted small">Nothing has broken yet.</p>'}</div></section>
    <section class="section"><h2>Activity</h2><div class="st-card st-card-body ticker">${L.ticker.slice(0, 40).map(x => `<div><time>${x.at.toFixed(1)}s</time><span>${esc(x.text)}</span></div>`).join('')}</div></section>
  </aside></div>`;
}

function viewRuns() {
  const rows = D.history.runs.map(r => {
    const mini = ['passed', 'found', 'aborted', 'error', 'notrun'].map(k => Array.from({ length: r.tests[k] || 0 }, () => `<i class="${k}" title="${k}"></i>`).join('')).join('');
    return `<tr><td><a class="mono" href="#run-${esc(r.runId)}">${esc(r.folder)}</a></td><td>${runBadge(r.status)}</td><td class="small">${esc(r.device)}</td><td class="mono small">${esc(r.app)}</td><td>${backendBadge(r.backend, true)}</td><td><span class="mini">${mini || '<span class="muted small">none ran</span>'}</span></td><td class="st-n">${r.findings}</td><td>${r.restored === false ? '<span class="flag"><i class="st-glyph st-glyph-aborted"></i>Not restored</span>' : '<span class="small muted">Restored</span>'}</td></tr>`;
  }).join('');
  return `<div class="pagehead"><h1>Runs</h1><p>${D.history.runs.length} runs in strata-runs/</p></div><div class="st-card scroll"><table class="st-table runs stack"><thead><tr><th>Run</th><th>Status</th><th>Device</th><th>App</th><th>Backend</th><th>Tests</th><th class="st-n">Findings</th><th>Device after</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

function findingCard(f, runId) {
  const c = f.evidence.capture;
  const shot = c.state === 'kept' ? `<div class="phone" aria-hidden="true" style="max-width:110px;border-width:4px;padding:6px;gap:5px;border-radius:12px"><i class="bar"></i><i class="hero" style="height:44px"></i><i class="line"></i><i class="line short"></i><i class="card" style="height:30px"></i></div><figcaption>Sample capture, ${c.offsetS} s before</figcaption>` : `<div class="st-withheld">${esc(c.state === 'withheld' ? 'Capture withheld' : c.state === 'blocked' ? 'Screenshot blocked by the app' : 'No capture')}<br>${esc(c.reason || '')}</div>`;
  const where = f.first.burst ? `Test ${f.first.test.slice(1)} · burst ${f.first.burst} · event ≈ ${f.first.event}` : f.first.approximate;
  return `<article class="st-finding"><div class="st-finding-main"><div class="st-finding-top">${kindTag(f.kind)}${HISTORY(f)}<span class="small muted">${f.count} time${f.count === 1 ? '' : 's'} in ${f.tests.length} test${f.tests.length === 1 ? '' : 's'}</span></div><div class="st-finding-sig"><a href="#finding-${esc(f.id)}">${esc(f.signature)}</a></div><div class="st-finding-frame">${esc(f.frame)}</div><div class="st-finding-meta"><span>${esc(where)}</span>${f.first.after ? `<span>After: ${esc(f.first.after)}</span>` : ''}<span>Replay: ${esc({ 'same-input': 'same input', 'same-input-env': 'same input and environment', 'best-effort': 'best effort' }[f.replay.class])}</span></div>${cmd(f.replay.command)}</div><figure class="st-finding-shot" style="margin:0">${shot}</figure></article>`;
}

function viewRun(id) {
  const r = D.runs[id];
  if (!r) return `<div class="pagehead"><h1>Run not found</h1></div><a class="st-btn" href="#runs">All runs</a>`;
  const dur = r.endedAt ? (new Date(r.endedAt) - new Date(r.startedAt)) / 1000 : 0;
  const counts = { passed: 0, found: 0, aborted: 0, error: 0, notrun: 0 }; r.tests.forEach(t => counts[t.state]++);
  const unconf = r.tests.filter(t => t.screen.confirmed === 'unconfirmed').length;
  const segs = r.tests.map(x => { const k = { passed: 'passed', found: 'found', aborted: 'aborted', error: 'error' }[x.state]; return k ? `<i class="st-p-${k}" style="width:${100 / r.tests.length}%"></i>` : ''; }).join('');
  const order = { new: 0, seen: 1, quiet: 2, uncovered: 3 };
  const findings = r.findings.slice().sort((a, b) => order[a.history.state] - order[b.history.state]).map(f => findingCard(f, id)).join('');
  const rows = r.tests.map(t => {
    const m = t.metrics, open = S.open === `${id}:${t.id}`;
    const detail = open ? `<tr class="detailrow"><td colspan="9">${t.reason ? `<p style="margin-bottom:var(--space-2)"><b>${esc(t.reason)}</b></p>` : ''}${t.bursts.length ? `<div class="st-strata" style="margin-bottom:var(--space-3)">${strataRow(t)}</div><div class="bursts-detail">${t.bursts.filter(b => b.state !== 'future').map(b => `<span><b>#${b.n}</b> ${b.events} events${b.stressor ? ` · ${esc(b.stressor.label)} ${b.stressor.effect === 'applied' ? '' : '(no effect)'}` : ''}${b.findings ? ` · <b>${esc(b.findings.join(', '))}</b>` : ''}${b.recovery ? ' · recovery' : ''}${b.escaped ? ' · input escaped' : ''}${b.rssMb ? ` · ${b.rssMb} MB` : ''}</span>`).join('')}</div>` : '<p class="muted small">No bursts ran.</p>'}${m ? `<p class="small muted" style="margin-top:var(--space-2)">Frames p50/p90/p95/p99: ${m.frames.p50Ms ?? '—'} / ${m.frames.p90Ms} / ${m.frames.p95Ms ?? '—'} / ${m.frames.p99Ms ?? '—'} ms · Launches: ${(m.launchMs || []).join(', ')} ms${m.http?.latencyP90Ms ? ` · HTTP p90 ${m.http.latencyP90Ms} ms` : ` · ${esc(m.http?.latencyNote || '')}`}</p>` : ''}</td></tr>` : '';
    return `<tr class="expand" data-test="${esc(id)}:${esc(t.id)}" aria-expanded="${open}" tabindex="0"><td><span class="mono">${esc(t.screen.id)}</span>${t.screen.confirmed === 'unconfirmed' ? '<span class="st-unconfirmed">not confirmed</span>' : ''}</td><td class="mono">${esc(t.recipe.name)}</td><td class="mono">${t.seed}</td><td>${stateBadge(t.state, t.findingIds.length)}</td><td class="st-n">${fmt(t.events.sent)}</td><td class="st-n">${m ? m.frames.jankyPct + '%' : '—'}${m?.noise?.length ? ' <span class="flag" title="Heap dump during test: frames and CPU skewed">≈</span>' : ''}</td><td class="st-n">${m ? (m.cpu.atLeast ? '≥ ' : '') + m.cpu.seconds : '—'}</td><td class="st-n">${m ? m.memory.rssPeakMb + ' MB' : '—'}</td><td class="st-n">${m?.http?.requests != null ? `${m.http.requests} / ${m.http.errors}` : '—'}</td></tr>${detail}`;
  }).join('');
  const callouts = [];
  if (r.status === 'refused') callouts.push(`<div class="st-callout st-callout-danger"><i class="st-glyph st-glyph-found"></i><span class="st-callout-title">Run refused: nothing ran</span><span>${esc(r.reason)}</span>${cmd('strata run --screen MyUsage --recipe sweep --allow-production-backend')}</div>`);
  if (r.status === 'interrupted') callouts.push(`<div class="st-callout st-callout-danger"><i class="st-glyph st-glyph-found"></i><span class="st-callout-title">Run interrupted</span><span>${esc(r.reason)}. Results of the tests that ran are saved.</span></div>`);
  if (r.restored === false) callouts.push(`<div class="st-callout st-callout-warn"><i class="st-glyph st-glyph-aborted"></i><span class="st-callout-title">Device not restored</span><span>The device left before Strata could put it back. The changes wait in the journal and are restored the next time this device is connected.</span>${cmd('strata restore --device ' + r.device.serial)}</div>`);
  if (r.backend.class !== 'test' && r.status !== 'refused') callouts.push(`<div class="st-callout"><i class="st-glyph st-glyph-aborted"></i><span class="st-callout-title">Production backend: no taps were sent</span><span>Acknowledged before the run. Only no-tap recipes ran.</span></div>`);
  const exitWord = { 0: 'complete, all passed', 1: 'complete, with findings', 2: 'refused, nothing ran', 3: 'not complete', 4: 'device not put back' }[r.exitCode];
  return `<p class="small" style="margin-bottom:var(--space-3)"><a href="#runs">Runs</a> / <span class="mono">${esc(r.folder)}</span></p>
  <div class="st-runhead"><div><div class="st-runhead-title">${esc(r.folder)} ${runBadge(r.status)}</div><div class="st-runhead-meta"><span>${mins(dur)}</span><span>${esc(devLabel(r.device))}</span><span class="mono">${esc(appLabel(r.app))}</span>${backendBadge(r.backend.class, true)}<span>Exit ${r.exitCode}: ${esc(exitWord)}</span></div></div>
    <div class="runhead-actions"><button class="st-btn st-btn-sm" data-act="share">Shareable report</button><button class="st-btn st-btn-sm" data-copy="strata findings ${esc(r.folder)} --json">Copy findings command</button></div>${r.tests.length ? `<div class="st-progress">${segs}</div>` : ''}</div>
  ${callouts.length ? `<div class="list" style="margin-top:var(--space-4)">${callouts.join('')}</div>` : ''}
  ${r.tests.length ? `<div class="counts" style="margin-top:var(--space-4)">${[['Findings', r.findings.length, ''], ['Passed', counts.passed, ''], ['Found problems', counts.found, ''], ['Aborted', counts.aborted, ''], ['Not run', counts.notrun, ''], ['Not confirmed', unconf, 'screens opened, not proven']].map(([l, v, s]) => `<div class="st-tile"><span class="st-label">${l}</span><span class="st-tile-value">${v}</span>${s ? `<span class="st-tile-delta">${s}</span>` : ''}</div>`).join('')}</div>` : ''}
  ${r.findings.length ? `<section class="section"><div class="sechead"><h2>Findings</h2><span>New first</span></div><div class="list">${findings}</div></section>` : r.tests.length ? '<section class="section"><h2>Findings</h2><p class="muted">Nothing broke in this run.</p></section>' : ''}
  ${r.tests.length ? `<section class="section"><div class="sechead"><h2>Layers</h2><span>One layer per test, one band per burst</span></div><div class="st-card st-card-body"><div class="st-strata">${r.tests.map(t => strataRow(t)).join('')}</div><div style="margin-top:var(--space-3)">${legend}</div></div></section>
  <section class="section"><div class="sechead"><h2>Tests</h2><span>Open a row for its bursts</span></div><div class="st-card scroll"><table class="st-table stack"><thead><tr><th>Screen</th><th>Recipe</th><th>Seed</th><th>Status</th><th class="st-n">Events</th><th class="st-n">Janky</th><th class="st-n">CPU s</th><th class="st-n">Mem peak</th><th class="st-n">HTTP req / err</th></tr></thead><tbody>${rows}</tbody></table></div></section>` : ''}
  ${(r.skipped.length || r.notes.length) ? `<section class="section"><h2>Notes</h2><ul class="notes">${r.skipped.map(s => `<li>Skipped ${esc(D.stressors[s.stressor] || s.stressor)}: ${esc(s.reason)}</li>`).join('')}${r.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul></section>` : ''}`;
}

function allFindings() {
  const out = [];
  Object.values(D.runs).forEach(r => r.findings.forEach(f => { if (!out.find(x => x.f.id === f.id)) out.push({ f, r }); }));
  return out;
}
function viewFinding(fid) {
  const hit = allFindings().find(x => x.f.id === fid);
  if (!hit) return `<div class="pagehead"><h1>Finding not found</h1></div><a class="st-btn" href="#findings">All findings</a>`;
  const { f, r } = hit, c = f.evidence.capture, rp = f.replay;
  const cls = { 'same-input': ['Same input', 'The recorded event lists and stressors are sent again unchanged.'], 'same-input-env': ['Same input and environment', 'Also the same build, device model, Android version, screen setup, backend and starting state.'], 'best-effort': ['Best effort', 'Something differs from the first time, listed below. The input is resent as recorded.'] }[rp.class];
  const capture = c.state === 'kept' ? `<div class="phone" aria-label="Sample capture of ${esc(c.screen)}" role="img"><i class="bar"></i><i class="hero"></i><i class="line"></i><i class="line short"></i><i class="card"></i><i class="card"></i><i class="line short"></i></div><p class="capture-note">Sample capture: ${esc(c.screen)}, ${c.offsetS} s before the finding.</p>` : `<div class="withheld-box">${esc(c.state === 'withheld' ? 'Capture withheld' : c.state === 'blocked' ? 'Screenshot blocked by the app' : 'No capture')}<br>${esc(c.reason || '')}</div>`;
  const where = f.first.burst ? `Test ${f.first.test.slice(1)}, burst ${f.first.burst}, event ≈ ${f.first.event}` : f.first.approximate;
  const hist = { new: 'First seen in this run.', seen: `Seen ${f.history.seenCount} times, first in ${f.history.firstRun}.`, quiet: `Not seen in the last ${f.history.quietRuns} runs that covered this screen with the same recipe. Random testing can miss it: this does not mean it is fixed.`, uncovered: `No run has covered this screen with the same recipe since ${f.history.since}.` }[f.history.state];
  const until = S.untilFirst !== false;
  const command = rp.command.replace(' --until-first', '') + (until ? ' --until-first' : '');
  return `<p class="small" style="margin-bottom:var(--space-3)"><a href="#runs">Runs</a> / <a class="mono" href="#run-${esc(r.runId)}">${esc(r.folder)}</a> / <span class="mono">${esc(f.id)}</span></p>
  <div class="row" style="margin-bottom:var(--space-2)">${kindTag(f.kind)}${HISTORY(f)}<span class="muted small mono">${esc(f.id)}</span></div>
  <h1 style="font:600 20px/28px var(--font-sans);margin-bottom:var(--space-2)">${esc(f.signature)}</h1><p class="mono muted" style="margin-bottom:var(--space-5);overflow-wrap:anywhere">${esc(f.frame)}</p>
  <div class="fd-grid"><div class="list">
    <div class="st-card st-card-body"><dl class="facts"><dt>Where</dt><dd>${esc(where)}${f.first.after ? ` · after ${esc(f.first.after)}` : ''}</dd><dt>How often</dt><dd>${f.count} time${f.count === 1 ? '' : 's'} in ${f.tests.length} test${f.tests.length === 1 ? '' : 's'}</dd><dt>History</dt><dd>${esc(hist)}</dd><dt>Run</dt><dd><a class="mono" href="#run-${esc(r.runId)}">${esc(r.folder)}</a> · ${esc(devLabel(r.device))}</dd></dl></div>
    ${f.stack?.length ? `<section class="section"><h2>Stack</h2><pre class="stack">${esc(f.stack.join('\n'))}</pre></section>` : ''}
    <section class="section"><div class="sechead"><h2>Log lines</h2><span>App's own lines, redacted (best effort)</span></div><pre class="log">${esc(f.evidence.log.join('\n'))}</pre></section>
    <section class="section"><div class="sechead"><h2>Replay</h2><span>Came back ${rp.reproduced.times} of ${rp.reproduced.of} times</span></div><div class="st-card st-card-body list">
      <div class="replayclass"><b>${esc(cls[0])}</b><span class="muted small">${esc(cls[1])} It repeats the input, not the app's data or network timing.</span>${rp.differs.length ? `<span class="flag"><i class="st-glyph st-glyph-aborted"></i>Differs: ${esc(rp.differs.join(', '))}</span>` : ''}</div>
      <div class="row"><label class="row small"><input type="checkbox" class="st-check-box" data-act="until"${until ? ' checked' : ''}> Stop at the first finding</label><label class="row small muted"><input type="checkbox" class="st-check-box" disabled> Record the screen (next release)</label><label class="row small muted"><input type="checkbox" class="st-check-box" disabled> Perfetto trace (next release)</label></div>
      ${cmd(command)}<div class="row"><button class="st-btn st-btn-primary" data-act="replay" data-finding="${esc(f.id)}">Replay</button><button class="st-btn" data-copy="strata findings ${esc(r.folder)} --kind ${esc(f.kind)} --json">Copy for an agent</button></div></div></section>
  </div><aside>${capture}</aside></div>`;
}
function viewFindings() {
  const list = allFindings();
  const filt = S.findingFilter;
  const shown = list.filter(x => filt === 'all' || x.f.history.state === filt);
  const chip = (k, l) => `<button class="chipbtn" data-filter="${k}" aria-pressed="${filt === k}">${l} (${k === 'all' ? list.length : list.filter(x => x.f.history.state === k).length})</button>`;
  return `<div class="pagehead"><h1>Findings</h1><p>Every unique problem across runs, grouped by signature</p></div><div class="chips" style="margin-bottom:var(--space-4)">${chip('all', 'All')}${chip('new', 'New')}${chip('seen', 'Seen before')}${chip('quiet', 'Not seen lately')}${chip('uncovered', 'Not covered')}</div>
  <div class="list">${shown.map(x => findingCard(x.f, x.r.runId)).join('') || '<div class="st-card"><div class="st-empty"><div class="st-empty-title">No findings here</div></div></div>'}</div>
  <section class="section"><div class="sechead"><h2>Trends</h2><span>Same device and build type only</span></div><div class="grid2">${Object.entries(D.history.trends).map(([s, t]) => { const v = t.jankyPct, max = Math.max(...v) * 1.1, min = Math.min(...v) * 0.9, pts = v.map((y, i) => `${i * 25},${28 - (y - min) / (max - min) * 24}`).join(' '); const last = pts.split(' ').pop().split(','); return `<div class="st-card st-card-body"><h3 class="mono">${esc(s)} · ${esc(t.recipe)}</h3><span class="st-spark"><svg width="110" height="30" viewBox="0 0 110 30" aria-hidden="true"><polyline class="line" points="${pts}"/><circle class="now" cx="${last[0]}" cy="${last[1]}" r="3"/></svg>janky ${v[v.length - 1]}% · before ${Math.min(...v.slice(0, -1))}–${Math.max(...v.slice(0, -1))}%</span></div>`; }).join('')}</div></section>`;
}

function protoPanel() {
  $('#proto').innerHTML = `${S.protoOpen ? `<div class="panel"><b>Prototype</b><span class="small muted">Sample data, not a real device. Switch the situation:</span>${D.scenarios.map(s => `<label><input type="radio" name="sc" value="${esc(s.id)}"${s.id === S.scenario ? ' checked' : ''}> ${esc(s.label)}</label>`).join('')}<button class="st-btn st-btn-sm" data-act="reset">Reset prototype</button></div>` : ''}<button class="st-btn st-btn-sm" data-act="proto" aria-expanded="${S.protoOpen}">${S.protoOpen ? 'Close' : 'Prototype'}</button>`;
}

const place = () => (location.hash.replace('#', '') || (S.live ? 'live' : 'new'));
function render() {
  const p = place();
  const key = p.startsWith('run-') ? 'runs' : p.startsWith('finding-') ? 'findings' : p;
  topbar(key);
  const v = p === 'device' ? viewDevice() : p === 'new' ? viewNew() : p === 'live' ? viewLive() : p === 'runs' ? viewRuns() : p === 'findings' ? viewFindings() : p.startsWith('run-') ? viewRun(p.slice(4)) : p.startsWith('finding-') ? viewFinding(p.slice(8)) : viewNew();
  const focusId = document.activeElement?.id, caret = document.activeElement?.selectionStart;
  $('#main').innerHTML = v;
  if (focusId) { const el = document.getElementById(focusId); if (el) { el.focus(); try { el.setSelectionRange(caret, caret); } catch {} } }
  protoPanel();
}

function enterScenario(id, autoLive) {
  stopTimer();
  S.scenario = id; store.set('scenario', id); S.chosen = null; S.live = null; S.sel.ack = false; S.sel.recipes = null;
  const sc = scenario();
  if (autoLive && sc.runningRun) {
    const r = D.runs[sc.runningRun];
    startLive({ runId: r.runId, folder: r.folder, tests: JSON.parse(JSON.stringify(r.tests)), events: D.events, clock: 34, estimateMin: r.estimateMin });
  }
}

document.addEventListener('click', e => {
  const el = e.target.closest('[data-act],[data-copy],[data-recipe],[data-speed],[data-filter],tr.expand');
  if (!el) return;
  if (el.dataset.copy != null) { navigator.clipboard?.writeText(el.dataset.copy).then(() => toast('Copied'), () => toast('Copy not allowed here: select the text instead')); return; }
  if (el.dataset.recipe) { if (el.getAttribute('aria-disabled') === 'true') { toast('Not allowed on this backend: taps are never sent to production'); return; }
    const cur = new Set(S.sel.recipes || defaultRecipes()); cur.has(el.dataset.recipe) ? cur.delete(el.dataset.recipe) : cur.add(el.dataset.recipe); S.sel.recipes = [...cur]; render(); return; }
  if (el.dataset.speed) { S.live.speed = Number(el.dataset.speed); render(); return; }
  if (el.dataset.filter) { S.findingFilter = el.dataset.filter; render(); return; }
  if (el.matches('tr.expand')) { S.open = S.open === el.dataset.test ? null : el.dataset.test; render(); return; }
  const a = el.dataset.act;
  if (a === 'proto') { S.protoOpen = !S.protoOpen; protoPanel(); }
  if (a === 'reset') { try { localStorage.removeItem('strata-proto-scenario'); } catch {} location.hash = ''; location.reload(); }
  if (a === 'restore') { S.pending[S.scenario] = []; toast('Device put back: 3 changes restored and confirmed'); render(); }
  if (a === 'choose') { S.chosen = el.dataset.serial; render(); }
  if (a === 'openapp') { el.disabled = true; el.textContent = 'Watching the first calls…'; setTimeout(() => { const prod = D.scenarios.find(s => s.id === 'phone-prod').backend; S.backendOverride[S.scenario] = { ...prod, decidedAt: new Date().toTimeString().slice(0, 8) }; toast('Backend decided: production'); render(); }, 1600); }
  if (a === 'clear') { e.preventDefault(); S.sel.screens = []; render(); }
  if (a === 'start') {
    const { tests } = selection();
    const now = new Date(), pad = n => String(n).padStart(2, '0');
    const folder = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}_${pad(now.getHours())}-${pad(now.getMinutes())}`;
    const built = buildLiveFromSelection(tests, S.sel.seed);
    startLive({ runId: 'run-' + folder.replace(/[_-]/g, '').replace(/^(\d{8})(\d{4})$/, '$1-$2'), folder, tests: built.tests, events: built.events, estimateMin: Math.max(1, Math.round(estimate(tests).total / 60)) });
    location.hash = 'live'; render();
  }
  if (a === 'stop') { const L = S.live; if (L.status === 'stopping') finish('stopped'); else { L.status = 'stopping'; render(); } }
  if (a === 'share') toast('Wrote report-shareable.html: no captures, no raw log lines');
  if (a === 'replay') { const f = allFindings().find(x => x.f.id === el.dataset.finding); const t = f.r.tests.find(x => x.id === f.f.first.test) || f.r.tests[0]; const built = buildLiveFromSelection([{ screen: t.screen.id, recipe: recipeBy(t.recipe.name) }], t.seed, 0);
    startLive({ runId: 'run-replay-' + f.f.id, folder: 'replay-' + f.f.id, tests: built.tests, events: built.events, estimateMin: 4, replayOf: f.f.id }); location.hash = 'live'; render(); }
});
document.addEventListener('change', e => {
  const el = e.target;
  if (el.dataset.screen) { const id = el.dataset.screen; if (id === 'app') S.sel.screens = el.checked ? ['app'] : []; else { const s = new Set(S.sel.screens.filter(x => x !== 'app')); el.checked ? s.add(id) : s.delete(id); S.sel.screens = [...s]; } render(); }
  if (el.dataset.act === 'ack') { S.sel.ack = el.checked; render(); }
  if (el.dataset.act === 'firstrun') { S.firstRunOk[device().serial] = true; render(); }
  if (el.dataset.act === 'until') { S.untilFirst = el.checked; render(); }
  if (el.dataset.stressor) { const c = { ...(S.sel.custom || {}) }; el.checked ? c[el.dataset.stressor] = 0.3 : delete c[el.dataset.stressor]; S.sel.custom = c; render(); }
  if (el.id === 'devpick') { S.chosen = el.value || null; render(); }
  if (el.id === 'f-caps') { S.sel.captures = el.value; render(); }
  if (el.name === 'sc') { enterScenario(el.value, true); location.hash = scenario().runningRun ? 'live' : 'device'; render(); }
});
document.addEventListener('input', e => {
  const el = e.target, map = { 'screenq': 'query', 'f-events': 'events', 'f-seed': 'seed', 'f-limit': 'limit' };
  if (map[el.id]) { S.sel[map[el.id]] = map[el.id] === 'query' ? el.value : el.value.replace(/\D/g, ''); render(); }
});
document.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('tr.expand')) e.target.click(); });
window.addEventListener('hashchange', () => { render(); $('#main').focus({ preventScroll: true }); window.scrollTo(0, 0); });

const theme = matchMedia('(prefers-color-scheme: dark)');
if (!document.documentElement.dataset.theme) { document.documentElement.dataset.theme = theme.matches ? 'dark' : 'light'; document.documentElement.dataset.auto = '1'; }
theme.addEventListener('change', () => { if (document.documentElement.dataset.auto) { document.documentElement.dataset.theme = theme.matches ? 'dark' : 'light'; } });

const get = p => fetch(p).then(r => { if (!r.ok) throw new Error(p + ' ' + r.status); return r; });
Promise.all([get('fixtures/catalogue.json').then(r => r.json()), get('fixtures/recipes.json').then(r => r.json()), get('fixtures/scenarios.json').then(r => r.json()), get('fixtures/history.json').then(r => r.json()),
  ...['run-20261216-1403', 'run-20261216-0942', 'run-20261216-0939', 'run-20261216-1555'].map(id => get(`fixtures/runs/${id}.json`).then(r => r.json())), get('fixtures/runs/run-20261216-1555.events.ndjson').then(r => r.text())])
  .then(([cat, rec, scen, hist, ...rest]) => {
    const ev = rest.pop();
    D.catalogue = cat.screens; D.recipes = rec.recipes; D.stressors = rec.stressors; D.scenarios = scen.scenarios; D.history = hist;
    rest.forEach(r => { if (r.status !== 'running') D.runs[r.runId] = r; else D.runs[r.runId] = r; });
    D.events = ev.trim().split('\n').map(l => JSON.parse(l));
    if (!D.scenarios.find(s => s.id === S.scenario)) S.scenario = D.scenarios[0].id;
    enterScenario(S.scenario, true);
    render();
  })
  .catch(err => { $('#main').innerHTML = `<div class="st-callout st-callout-danger"><i class="st-glyph st-glyph-found"></i><span class="st-callout-title">The prototype's sample data did not load</span><span>${esc(err.message)}</span></div>`; });
}

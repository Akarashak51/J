"""
build_dashboard.py  -  STEP 4
Turns results.json (from run_batch.py) into one self-contained dashboard.html.
No server, no installs: just open the HTML file in your browser.

Usage:
  python build_dashboard.py
  python build_dashboard.py --results results.json --out dashboard.html --open
"""

import argparse
import json
import sys
import webbrowser
from pathlib import Path

TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fresher Job Dashboard</title>
<style>
  :root { --bg:#f6f7f9; --card:#fff; --text:#1c2230; --muted:#667085; --line:#e3e6ec;
          --accent:#2457d6; --ok:#12805c; --okbg:#e3f5ee; --warn:#b25e09; --warnbg:#fdf0dc;
          --bad:#b42318; --badbg:#fde7e4; --chip:#eef1f6; --on-accent:#ffffff; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#12151c; --card:#1b2029; --text:#e8ebf1; --muted:#9aa4b5; --line:#2a313d;
            --accent:#7aa2ff; --ok:#5fd0a5; --okbg:#143327; --warn:#f0b35a; --warnbg:#3a2a12;
            --bad:#ff8e84; --badbg:#3d1a17; --chip:#242b37; --on-accent:#0b1020; }
  }
  * { box-sizing: border-box; }
  [hidden] { display:none !important; }     /* a hidden element stays hidden even if a rule gives it a layout */
  body { margin:0; background:var(--bg); color:var(--text);
         font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }
  .wrap { max-width:1000px; margin:0 auto; padding:20px 16px 60px; }
  h1 { font-size:22px; margin:0 0 4px; }
  .sub { color:var(--muted); font-size:13px; margin-bottom:14px; }
  .banner { background:var(--warnbg); color:var(--warn); border-radius:8px; padding:10px 12px; margin-bottom:14px; font-size:14px; }
  .tabs { display:flex; flex-wrap:wrap; gap:6px; margin-bottom:12px; }
  .tab { padding:7px 12px; border:1px solid var(--line); border-radius:8px; background:var(--card); color:var(--text); cursor:pointer; font-size:14px; }
  .tab.active { background:var(--accent); border-color:var(--accent); color:var(--on-accent); }
  .filters { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:14px; }
  .filters input, .filters select { padding:8px 10px; border:1px solid var(--line); border-radius:8px;
         background:var(--card); color:var(--text); font-size:14px; }
  .filters input { flex:1 1 220px; }
  .count { color:var(--muted); font-size:13px; margin:0 0 10px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 14px; margin-bottom:10px; }
  .title { font-weight:600; font-size:16px; color:var(--accent); text-decoration:none; }
  .title:hover { text-decoration:underline; }
  .meta { color:var(--muted); font-size:13px; margin:2px 0 8px; }
  .badges { display:flex; flex-wrap:wrap; gap:6px; }
  .b { font-size:12px; padding:2px 8px; border-radius:999px; background:var(--chip); color:var(--text); }
  .b.ok { background:var(--okbg); color:var(--ok); }
  .b.warn { background:var(--warnbg); color:var(--warn); }
  .note { font-size:12px; color:var(--warn); margin-top:6px; }
  .actions { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
  .act { padding:5px 11px; border:1px solid var(--line); border-radius:7px; background:var(--card); color:var(--text); cursor:pointer; font-size:13px; }
  .act:hover { border-color:var(--accent); }
  .act.applied { color:var(--ok); border-color:var(--ok); }
  .empty { color:var(--muted); padding:24px; text-align:center; border:1px dashed var(--line); border-radius:10px; }
  h2 { font-size:15px; margin:26px 0 8px; }
  .panel { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px 14px; font-size:13px; }
  .panel .row { padding:4px 0; border-bottom:1px solid var(--line); }
  .panel .row:last-child { border-bottom:none; }
  .bad { color:var(--bad); }
  .live { display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin-bottom:14px; font-size:13px; color:var(--muted); }
  .live button { padding:8px 14px; border:none; border-radius:8px; background:var(--accent); color:#fff; font-size:14px; cursor:pointer; }
  .live button:disabled { opacity:.55; cursor:default; }
  .live a { color:var(--accent); }
  .banner.ok { background:var(--okbg); color:var(--ok); }
  .livebox { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px; margin-bottom:16px; }
  .runrow { display:flex; flex-wrap:wrap; align-items:center; gap:10px; }
  .livebox button { padding:9px 16px; border-radius:8px; font-size:14px; cursor:pointer; border:1px solid var(--line); background:var(--card); color:var(--text); }
  .livebox button.primary { background:var(--accent); border-color:var(--accent); color:var(--on-accent); font-weight:600; }
  .livebox button:disabled, .livebox select:disabled, .livebox input:disabled { opacity:.55; cursor:default; }
  #rstatus { font-size:13px; color:var(--muted); }
  #rstatus.bad { color:var(--bad); }
  .runrow a { color:var(--accent); font-size:13px; margin-left:auto; }
  .progress { height:8px; background:var(--chip); border-radius:999px; overflow:hidden; margin-top:12px; }
  .progress .bar { height:100%; width:0; background:var(--accent); transition:width .4s; }
  details#settingsBox { margin-top:12px; }
  details#settingsBox summary { cursor:pointer; font-size:14px; font-weight:600; }
  details#settingsBox summary span { font-weight:400; color:var(--muted); }
  .grid { display:flex; flex-wrap:wrap; gap:14px; align-items:flex-end; margin:12px 0; }
  .grid label { display:flex; flex-direction:column; gap:4px; font-size:12px; color:var(--muted); }
  .grid select { padding:8px 10px; border:1px solid var(--line); border-radius:8px; background:var(--card); color:var(--text); font-size:14px; }
  .grid label.check { flex-direction:row; align-items:center; gap:6px; font-size:14px; color:var(--text); padding-bottom:8px; }
  .fieldname { font-size:12px; color:var(--muted); margin:6px 0; }
  .chips { display:flex; flex-wrap:wrap; gap:8px; }
  .chip { padding:6px 12px !important; border-radius:999px !important; font-size:13px !important; }
  .chip.on { background:var(--accent) !important; border-color:var(--accent) !important; color:var(--on-accent) !important; }
  .addrole { display:flex; gap:8px; margin-top:10px; }
  .addrole input { flex:1 1 240px; padding:8px 10px; border:1px solid var(--line); border-radius:8px; background:var(--card); color:var(--text); font-size:14px; }
  .hint { color:var(--muted); font-size:12px; margin:10px 0 0; }
  .applybtn { display:inline-block; padding:6px 14px; border-radius:7px; background:var(--ok); color:var(--on-accent); font-size:13px; font-weight:600; text-decoration:none; }
  .applybtn:hover { filter:brightness(1.08); }
  .batchnote { font-size:12px; color:var(--muted); margin-top:6px; font-style:italic; }
  .rolegroup { margin-bottom:10px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>Fresher Job Dashboard</h1>
  <div class="sub" id="sub"></div>
  <!--LIVE-->
  <div class="banner ok" id="done" hidden></div>
  <div class="banner" id="stale" hidden></div>
  <div class="banner" id="msg" hidden></div>
  <div class="tabs" id="tabs"></div>
  <div class="filters">
    <input id="q" type="search" placeholder="Search title, company, location">
    <select id="role"></select>
    <select id="company"></select>
    <select id="type"><option value="">Job + internship</option><option value="full-time">Full-time only</option><option value="internship">Internship only</option></select>
    <select id="exp"><option value="">Any experience tag</option><option value="fit">Experience fits</option><option value="unspecified">Experience unspecified</option></select>
    <select id="match"><option value="">Exact + related titles</option><option value="exact">Exact title only</option></select>
    <select id="batch"><option value="">Any graduation-year status</option><option value="yes">Names my graduation year</option><option value="internship">Internships (open to students)</option><option value="other">Year not stated / unverified</option></select>
    <select id="sort"><option value="best">Best match first</option><option value="new">Newest first</option></select>
  </div>
  <p class="count" id="count"></p>
  <div id="list"></div>
  <h2 class="bad">Could not check (these are NOT empty results)</h2>
  <div class="panel" id="broken"></div>
  <h2>Reached, nothing matching in the window</h2>
  <div class="panel" id="quiet"></div>
</div>

<script id="data" type="application/json">__DATA__</script>
<script>
const data = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const TRACKING = Array.isArray(data.jobs);      // the server supplies the remembered job history
const LIVE = !!data.live;                       // the server can also save your Applied / Save / Skip clicks
const TABS = [['new', 'New'], ['saved', 'Saved for later'], ['applied', 'Applied'],
              ['skipped', 'Skipped'], ['seen', 'Seen earlier'], ['all', 'All history']];
const EMPTY = {
  new: 'No new jobs right now. Everything found so far is in the other tabs - press Run search later.',
  saved: 'Nothing saved for later yet.', applied: 'Nothing marked as applied yet.',
  skipped: 'Nothing skipped yet.', seen: 'No earlier jobs yet.', all: 'No jobs stored yet.' };
let tab = TRACKING ? 'new' : 'all';

// Build the job list: from the remembered history, or (plain static page) straight from the last run.
const jobs = [];
if (TRACKING) {
  data.jobs.forEach(j => jobs.push(Object.assign({}, j, { roles: new Set(j.roles || []) })));
} else {
  const seen = new Map();
  for (const r of data.results) for (const j of r.jobs) {
    if (seen.has(j.url)) { seen.get(j.url).roles.add(r.role); continue; }
    const o = Object.assign({}, j, { company: r.company, roles: new Set([r.role]), status: 'new', job_key: j.url,
                                     desc_read: !!j.description, still_listed: true, times_seen: 1, first_seen: null });
    seen.set(j.url, o); jobs.push(o);
  }
}

function fill(sel, first, values) {
  sel.appendChild(new Option(first, ''));
  [...new Set(values)].sort().forEach(v => sel.appendChild(new Option(v, v)));
}
fill($('role'), 'All roles', (data.profile.roles || []).concat(...jobs.map(j => [...j.roles])));
fill($('company'), 'All companies', jobs.map(j => j.company));

// Header + staleness warning
const gen = new Date(data.generated_at);
const hours = (Date.now() - gen.getTime()) / 3600000;
let sub = 'Updated ' + gen.toLocaleString() + ' | that search used: last ' + data.profile.days + ' days, up to ' +
  data.profile.max_exp + ' yrs experience, ' + (data.profile.grad_year ? data.profile.grad_year + ' graduates' : 'any graduation year') +
  ', internships ' + (data.profile.include_internships ? 'included' : 'excluded');
if (data.last_run) sub += ' | last run found ' + data.last_run.new_jobs + ' new job(s)';
$('sub').textContent = sub;
if (data.never_run) $('sub').textContent = 'No search has been run yet. Choose your roles below and press Run search.';
if (sessionStorage.getItem('justRan') && data.last_run) {
  sessionStorage.removeItem('justRan');
  const l = data.last_run;
  $('done').hidden = false;
  $('done').textContent = 'Run finished: ' + l.new_jobs + ' new job(s) found, ' + Math.max(0, l.found - l.new_jobs) +
    ' you have seen before. New jobs are in the New tab; everything older stays saved in the other tabs.';
}
if (hours > 24 && !data.never_run) {
  $('stale').hidden = false;
  $('stale').textContent = 'These results are ' + Math.round(hours) +
    ' hours old. Jobs go stale in about 3 days - press Run search.';
}

function badge(text, cls) { const s = document.createElement('span'); s.className = 'b ' + (cls || ''); s.textContent = text; return s; }
const STATUS_LABEL = { new: 'New', seen: 'Seen earlier', saved: 'Saved for later', applied: 'Applied', skipped: 'Skipped' };

async function setStatus(j, status) {
  try {
    const res = await fetch('/job/status', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                             body: JSON.stringify({ job_key: j.job_key, status: status }) });
    const out = await res.json();
    if (!res.ok) throw new Error(out.error || 'the server refused');
    j.status = out.status; $('msg').hidden = true; render();
  } catch (e) { $('msg').hidden = false; $('msg').textContent = 'Could not save that: ' + e.message; }
}

function applyLink(j) {
  const target = j.apply_url || j.url;
  if (!/^https?:\/\//i.test(target || '')) return null;
  const a = document.createElement('a'); a.className = 'applybtn'; a.textContent = 'Apply';
  a.href = target; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.title = 'Opens the company\'s application page';
  return a;
}

function actions(j) {
  const defs = (j.status === 'new' || j.status === 'seen') ? [['applied', 'Applied'], ['saved', 'Save for later'], ['skipped', 'Skip']]
             : j.status === 'saved' ? [['applied', 'Applied'], ['skipped', 'Skip'], ['new', 'Back to New']]
             : [['new', 'Back to New']];
  const row = document.createElement('div'); row.className = 'actions';
  const apply = applyLink(j); if (apply) row.appendChild(apply);
  if (!(LIVE && TRACKING)) return row;
  defs.forEach(([status, label]) => {
    const b = document.createElement('button'); b.className = 'act' + (status === 'applied' ? ' applied' : '');
    b.textContent = label; b.dataset.status = status; b.onclick = () => setStatus(j, status); row.appendChild(b);
  });
  return row;
}

function card(j) {
  const d = document.createElement('div'); d.className = 'card';
  const a = document.createElement('a'); a.className = 'title'; a.textContent = j.title;
  if (/^https?:\/\//i.test(j.url)) { a.href = j.url; a.target = '_blank'; a.rel = 'noopener noreferrer'; }
  d.appendChild(a);
  const m = document.createElement('div'); m.className = 'meta';
  m.textContent = j.company + ' | ' + (j.location || 'location n/a') + ' | ' + j.age_text + ' | via ' + j.source;
  d.appendChild(m);
  const b = document.createElement('div'); b.className = 'badges';
  b.appendChild(badge(j.match === 'exact' ? 'Exact title' : 'Related title', j.match === 'exact' ? 'ok' : ''));
  b.appendChild(badge(j.job_type === 'internship' ? 'Internship' : 'Full-time'));
  if (j.min_years != null && j.min_years > 0) b.appendChild(badge('Asks for ' + j.min_years + '+ yrs', 'warn'));
  else if (j.experience === 'fit') b.appendChild(badge('Experience fits', 'ok'));
  else b.appendChild(badge(j.desc_read ? 'Experience not stated' : 'Experience unverified', 'warn'));
  if (j.date_kind !== 'published') b.appendChild(badge('Date approximate', 'warn'));
  const gy = (data.profile && data.profile.grad_year) || '';
  if (j.batch === 'yes') b.appendChild(badge('Open to ' + gy + ' graduates', 'ok'));
  else if (j.batch === 'internship') b.appendChild(badge('Internship - open to students', 'ok'));
  else if (j.batch === 'unspecified') b.appendChild(badge('Graduation year not mentioned', 'warn'));
  else if (j.batch === 'unverified') b.appendChild(badge('Graduation year unverified', 'warn'));
  if (TRACKING && tab === 'all' && j.status !== 'new') b.appendChild(badge(STATUS_LABEL[j.status] || j.status, j.status === 'applied' ? 'ok' : ''));
  if (TRACKING && j.first_seen) b.appendChild(badge('First seen ' + new Date(j.first_seen).toLocaleDateString()));
  if (TRACKING && j.times_seen > 1) b.appendChild(badge('Seen in ' + j.times_seen + ' runs'));
  if (TRACKING && !j.still_listed) b.appendChild(badge('Not in the latest run - may be closed', 'warn'));
  [...j.roles].forEach(r => b.appendChild(badge('for: ' + r)));
  d.appendChild(b);
  if (j.note) { const n = document.createElement('div'); n.className = 'note'; n.textContent = j.note; d.appendChild(n); }
  if (j.batch_note) { const n = document.createElement('div'); n.className = 'batchnote'; n.textContent = 'The posting says: "' + j.batch_note + '"'; d.appendChild(n); }
  d.appendChild(actions(j));
  return d;
}

function renderTabs() {
  const box = $('tabs'); box.replaceChildren();
  if (!TRACKING) return;
  TABS.forEach(([key, label]) => {
    const n = key === 'all' ? jobs.length : jobs.filter(j => j.status === key).length;
    const t = document.createElement('button'); t.className = 'tab' + (tab === key ? ' active' : '');
    t.textContent = label + ' (' + n + ')'; t.dataset.tab = key;
    t.onclick = () => { tab = key; render(); }; box.appendChild(t);
  });
}

function render() {
  renderTabs();
  const q = $('q').value.trim().toLowerCase(), role = $('role').value, co = $('company').value;
  const type = $('type').value, exp = $('exp').value, match = $('match').value, batch = $('batch').value;
  const inTab = jobs.filter(j => !TRACKING || tab === 'all' || j.status === tab);
  let rows = inTab.filter(j =>
    (!q || (j.title + ' ' + j.company + ' ' + j.location).toLowerCase().includes(q)) &&
    (!role || j.roles.has(role)) && (!co || j.company === co) &&
    (!type || j.job_type === type) && (!exp || j.experience === exp) && (!match || j.match === match) &&
    (!batch || (batch === 'other' ? (!j.batch || j.batch === 'unspecified' || j.batch === 'unverified') : j.batch === batch)));
  if ($('sort').value === 'new')
    rows.sort((a, b) => (b.posted ? Date.parse(b.posted) : 0) - (a.posted ? Date.parse(a.posted) : 0));
  $('count').textContent = rows.length + ' of ' + inTab.length + ' job(s)' + (TRACKING ? ' in this tab' : '');
  const list = $('list'); list.replaceChildren();
  if (!rows.length) {
    const e = document.createElement('div'); e.className = 'empty';
    e.textContent = data.never_run ? 'Nothing to show yet - press Run search.'
      : inTab.length ? 'No jobs match these filters.' : (TRACKING ? EMPTY[tab] : 'No matching jobs in this window. That is normal - check back after the next run.');
    list.appendChild(e);
  }
  rows.forEach(j => list.appendChild(card(j)));
}

function panel(el, items, emptyText) {
  el.replaceChildren();
  if (!items.length) { el.textContent = emptyText; return; }
  items.forEach(t => { const r = document.createElement('div'); r.className = 'row'; r.textContent = t; el.appendChild(r); });
}
const none = data.never_run ? 'Run a search first.' : null;
panel($('broken'),
  data.results.filter(r => r.status === 'unreachable').map(r => r.company + ' (' + r.role + '): ' + (r.reason || 'unknown reason')),
  none || 'Every company was reachable.');
panel($('quiet'),
  data.results.filter(r => r.status === 'no_role').map(r => r.company + ' (' + r.role + ')'),
  none || 'None.');

['q','role','company','type','exp','match','batch','sort'].forEach(id => $(id).addEventListener('input', render));
render();
</script>
<!--LIVE_SCRIPT-->
</body>
</html>
"""


LIVE_PANEL = r"""<section class="livebox" id="livebox">
  <div class="runrow">
    <button id="run" class="primary">Run search</button>
    <button id="save">Save settings only</button>
    <span id="rstatus"></span>
    <a href="/export.csv" id="export">Download all stored jobs (CSV)</a>
  </div>
  <div class="progress" id="progress" hidden><div class="bar" id="bar"></div></div>
  <details id="settingsBox" open>
    <summary>Search settings <span id="settingsSummary"></span></summary>
    <div class="grid">
      <label>Graduation year<select id="s_year"></select></label>
      <label>Experience<select id="s_exp"></select></label>
      <label>Posted within<select id="s_days"></select></label>
      <label class="check"><input type="checkbox" id="s_intern"> Include internships</label>
      <label class="check" id="s_unspec_label"><input type="checkbox" id="s_unspec"> Also show jobs that do not mention a graduation year</label>
    </div>
    <div class="fieldname">Roles: click to select or remove</div>
    <div id="s_roles"></div>
    <div class="addrole"><input id="s_custom" placeholder="Add another role, e.g. Test Engineer (press Enter)"><button id="s_add">Add</button></div>
    <p class="hint" id="s_hint"></p>
  </details>
</section>"""

LIVE_SCRIPT = r"""<script>
(function () {
  // Runs after the main script, so `data` and `$` are available.
  const S = data.settings || { roles: [], max_exp: 2, days: 3, include_internships: true, grad_year: null, include_unspecified_batch: false };
  const presets = data.presets || [];
  const groups = data.role_groups || [{ group: 'Roles', roles: presets }];
  const EXP = [[0, 'Fresher (0 years)'], [1, 'Up to 1 year'], [2, 'Up to 2 years'], [3, 'Up to 3 years'], [4, 'Up to 4 years'], [5, 'Up to 5 years']];
  const DAYS = [[1, '1 day'], [2, '2 days'], [3, '3 days'], [4, '4 days'], [5, '5 days']];
  const YEARS = [['', 'Any year (no filtering)'], ['2026', '2026 graduates'], ['2027', '2027 graduates'], ['2028', '2028 graduates'], ['2029', '2029 graduates']];
  const run = $('run'), save = $('save'), st = $('rstatus'), bar = $('bar'), prog = $('progress');
  let selected = S.roles.slice();
  let extra = S.roles.filter(r => !presets.some(p => p.toLowerCase() === r.toLowerCase()));
  const has = (list, r) => list.some(x => x.toLowerCase() === r.toLowerCase());

  function fillSelect(sel, options, value, label) {
    if (!options.some(o => o[0] === value)) options = options.concat([[value, label(value)]]).sort((a, b) => a[0] - b[0]);
    options.forEach(([v, text]) => sel.appendChild(new Option(text, String(v))));
    sel.value = String(value);
  }
  fillSelect($('s_exp'), EXP, S.max_exp, v => 'Up to ' + v + ' years');
  fillSelect($('s_days'), DAYS, Math.min(S.days, 5), v => v + ' days');
  YEARS.forEach(([v, text]) => $('s_year').appendChild(new Option(text, v)));
  if (S.grad_year && !YEARS.some(y => y[0] === String(S.grad_year))) $('s_year').appendChild(new Option(S.grad_year + ' graduates', String(S.grad_year)));
  $('s_year').value = S.grad_year ? String(S.grad_year) : '';
  $('s_intern').checked = !!S.include_internships;
  $('s_unspec').checked = !!S.include_unspecified_batch;

  function readSettings() {
    return { roles: selected.slice(), max_exp: Number($('s_exp').value), days: Number($('s_days').value),
             include_internships: $('s_intern').checked,
             grad_year: $('s_year').value === '' ? null : Number($('s_year').value),
             include_unspecified_batch: $('s_unspec').checked };
  }
  function describe() {
    const s = readSettings();
    const expLabel = $('s_exp').selectedOptions[0].textContent, dayLabel = $('s_days').selectedOptions[0].textContent;
    $('s_unspec_label').hidden = s.grad_year === null;
    $('settingsSummary').textContent = '- ' + (s.roles.join(', ') || 'no roles chosen') + ' | ' +
      (s.grad_year ? s.grad_year + ' graduates' : 'any graduation year') + ' | ' + expLabel +
      ' | posted within ' + dayLabel + ' | internships ' + (s.include_internships ? 'on' : 'off');
    const n = data.companies_count || 0;
    $('s_hint').textContent = 'Searches ' + n + ' compan' + (n === 1 ? 'y' : 'ies') + ' x ' + s.roles.length + ' role(s) = ' +
      (n * s.roles.length) + ' searches. More roles take longer.' + (s.grad_year
        ? ' Only jobs and internships open to ' + s.grad_year + ' graduates are kept' + (s.include_unspecified_batch ? ', plus jobs that do not mention a graduation year.' : '.')
        : '');
  }
  function chip(role) {
    const b = document.createElement('button'); b.type = 'button';
    b.className = 'chip' + (has(selected, role) ? ' on' : ''); b.textContent = role; b.dataset.role = role;
    b.onclick = () => {
      if (has(selected, role)) {
        selected = selected.filter(x => x.toLowerCase() !== role.toLowerCase());
        extra = extra.filter(x => x.toLowerCase() !== role.toLowerCase());     // typed-in roles disappear when removed
      } else { selected.push(role); }
      renderChips();
    };
    return b;
  }
  function renderChips() {
    const box = $('s_roles'); box.replaceChildren();
    const all = groups.concat(extra.length ? [{ group: 'Your own roles', roles: extra }] : []);
    all.forEach(g => {
      const block = document.createElement('div'); block.className = 'rolegroup';
      const title = document.createElement('div'); title.className = 'fieldname'; title.textContent = g.group; block.appendChild(title);
      const chips = document.createElement('div'); chips.className = 'chips';
      g.roles.forEach(r => chips.appendChild(chip(r)));
      block.appendChild(chips); box.appendChild(block);
    });
    describe();
  }
  function addCustom() {
    $('s_custom').value.split(',').map(x => x.trim().replace(/\s+/g, ' ')).filter(Boolean).forEach(role => {
      const known = presets.concat(extra).find(x => x.toLowerCase() === role.toLowerCase());
      const name = known || role;
      if (!known) extra.push(name);
      if (!has(selected, name)) selected.push(name);
    });
    $('s_custom').value = ''; renderChips();
  }
  $('s_add').onclick = addCustom;
  $('s_custom').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); addCustom(); } });
  ['s_year', 's_exp', 's_days', 's_intern', 's_unspec'].forEach(id => $(id).addEventListener('input', describe));

  function say(text, bad) { st.textContent = text; st.className = bad ? 'bad' : ''; }
  function setBusy(busy) {
    document.querySelectorAll('#livebox button, #livebox select, #livebox input').forEach(el => { el.disabled = busy; });
  }
  async function post(url, body) {
    const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    let out = {}; try { out = await res.json(); } catch (e) {}
    return { ok: res.ok, out: out };
  }

  async function poll() {
    let s;
    try { s = await (await fetch('/status')).json(); } catch (e) { setBusy(false); say('Server not reachable.', true); return; }
    if (s.running) {
      sessionStorage.setItem('refreshing', '1');       // also covers a search started before this page was opened
      setBusy(true); prog.hidden = false;
      const pct = s.total ? Math.round(100 * s.done / s.total) : 0;
      bar.style.width = pct + '%';
      say(s.total ? 'Searching... ' + s.done + ' of ' + s.total + ' (' + pct + '%)' : 'Starting the search...');
      setTimeout(poll, 1500); return;
    }
    setBusy(false); prog.hidden = true;
    if (sessionStorage.getItem('refreshing')) {
      sessionStorage.removeItem('refreshing');
      if (!s.error) { sessionStorage.setItem('justRan', '1'); location.reload(); return; }
    }
    say(s.error ? 'Last run failed: ' + s.error : '', !!s.error);
  }

  save.onclick = async () => {
    const s = readSettings();
    if (!s.roles.length) { say('Choose at least one role first.', true); return; }
    const r = await post('/settings', { settings: s });
    say(r.ok ? 'Settings saved. They will be used for the next run.' : (r.out.error || 'Could not save the settings.'), !r.ok);
  };

  run.onclick = async () => {
    const s = readSettings();
    if (!s.roles.length) { say('Choose at least one role first.', true); return; }
    setBusy(true); say('Starting...');
    let r;
    try { r = await post('/refresh', { settings: s }); } catch (e) { setBusy(false); say('Server not reachable.', true); return; }
    if (!r.ok) { setBusy(false); say(r.out.error || 'The server refused to start the search.', true); return; }
    if (!r.out.started && r.out.reason !== 'already running') {
      setBusy(false); say('A search finished a moment ago. Change a setting, or wait a minute, then press Run search again.'); return;
    }
    sessionStorage.setItem('refreshing', '1');
    poll();
  };

  renderChips();
  poll();                                        // also picks up a search that is already running
})();
</script>"""


def build_html(data: dict, live: bool = False) -> str:
    # "</" is escaped so no job title can ever close the <script> tag early.
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("__DATA__", payload)
    html = html.replace("<!--LIVE_SCRIPT-->", LIVE_SCRIPT if live else "")
    return html.replace("<!--LIVE-->", LIVE_PANEL if live else "")


def main() -> int:
    p = argparse.ArgumentParser(description="Build dashboard.html from results.json")
    p.add_argument("--results", default="results.json")
    p.add_argument("--out", default="dashboard.html")
    p.add_argument("--db", default="jobs.db", help="job database to read the job history from (if it exists)")
    p.add_argument("--open", action="store_true", help="open the dashboard in your browser")
    args = p.parse_args()
    try:
        with open(args.results, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"Cannot read {args.results}: {e}\nRun run_batch.py first.")
        return 1
    if Path(args.db).exists():
        import job_store as store
        data["jobs"] = store.load_jobs(args.db)
        data["last_run"] = store.last_run(args.db)
    Path(args.out).write_text(build_html(data), encoding="utf-8")
    jobs = sum(len(r["jobs"]) for r in data["results"])
    print(f"Wrote {args.out} ({jobs} job entries from {len(data['results'])} searches)")
    if args.open:
        webbrowser.open(Path(args.out).resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())

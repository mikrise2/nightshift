'use strict';
/* Nightshift web UI — vanilla JS, no build step. */

/* ================================================================ language */
// The interface language is a server setting (ui_language): the page comes with <html lang="…"> and, for Russian,
// with static/ru.js, which holds the translations. The English text itself is the key.
const LANG = document.documentElement.lang === 'ru' && window.NIGHTSHIFT_RU ? 'ru' : 'en';
const RU = (LANG === 'ru' && window.NIGHTSHIFT_RU.strings) || {};
const RU_PLURALS = (LANG === 'ru' && window.NIGHTSHIFT_RU.plurals) || {};
const LOCALE = LANG === 'ru' ? 'ru-RU' : undefined; // English: the browser's own date format
const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);

/** An interface text in the current language; params fill its {placeholders}. */
function tr(text, params) {
  const template = own(RU, text) ? RU[text] : text;
  return params ? template.replace(/\{(\w+)\}/g, (m, k) => (own(params, k) ? String(params[k]) : m)) : template;
}

/** "1 branch", "5 branches"; Russian takes one of the three forms from RU_PLURALS (for 1, 2-4, 5+). */
function plural(n, one, many) {
  const forms = RU_PLURALS[one];
  if (!forms) return n === 1 ? one : many;
  const m10 = n % 10, m100 = n % 100;
  return m10 === 1 && m100 !== 11 ? forms[0] : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? forms[1] : forms[2];
}

/** A title in quotes: “title”, «title» in Russian. */
const quoted = s => (LANG === 'ru' ? `«${s}»` : `“${s}”`);

/** Names of the interface languages, each in its own language. */
const LANGUAGE_NAMES = { en: 'English', ru: '\u0420\u0443\u0441\u0441\u043a\u0438\u0439' };

/* ================================================================ helpers */
const $ = (sel, root = document) => root.querySelector(sel);
const PROPS = new Set(['value', 'checked', 'disabled', 'selected', 'readOnly', 'open', 'multiple', 'indeterminate']);

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  let deferredValue;
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') el.className = value;
      else if (key === 'style') el.style.cssText = value;
      else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
      else if (key === 'value' && tag === 'select') deferredValue = value;
      else if (PROPS.has(key)) el[key] = value;
      else el.setAttribute(key, value === true ? '' : String(value));
    }
  }
  append(el, kids);
  if (deferredValue !== undefined) el.value = deferredValue;
  return el;
}

function append(el, kids) {
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

/** Safe versions of replaceChildren/append: flatten arrays and skip null/false. */
function fill(el, ...kids) { el.replaceChildren(); return append(el, kids); }
function add(el, ...kids) { return append(el, kids); }

const debounce = (fn, ms) => {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
};

function store(key, value) {
  try {
    if (value === undefined) return localStorage.getItem('ns.' + key);
    localStorage.setItem('ns.' + key, value);
  } catch (_) { /* storage can be unavailable */ }
  return null;
}

/* ---------------------------------------------------------------- formatting */
const TASK_STATUS = {
  todo: [tr('Not done'), ''], queued: [tr('Queued'), 'queued'], running: [tr('Running'), 'running'],
  paused: [tr('Paused'), 'paused'], done: [tr('Done'), 'done'], failed: [tr('Error'), 'failed'],
  proposed: [tr('Proposed by Claude'), 'proposed'],
};
const RUN_STATUS = {
  running: tr('in progress'), success: tr('success'), error: tr('error'), paused: tr('paused'), stopped: tr('stopped'), interrupted: tr('interrupted'),
};
const RUN_KIND = { start: tr('Start'), resume: tr('Continuation'), followup: tr('Follow-up') };
const WINDOW_LABEL = {
  five_hour: tr('5-hour window'), seven_day: tr('Week'), seven_day_opus: tr('Week · Opus'), seven_day_sonnet: tr('Week · Sonnet'),
  seven_day_overage_included: tr('Week with extra usage'), seven_day_fable: tr('Week · Fable'),
};
const STATE_LABEL = {
  running: tr('working'), idle: tr('idle'), waiting: tr('waiting'), paused: tr('on pause'), server_paused: tr('the server is paused'), off_hours: tr('off hours'),
  checking: tr('checking limits'), starting: tr('starting'), auth: tr('waiting for the Claude sign-in'),
};
const STATE_DOT = { running: 'run', checking: 'run', idle: 'ok', waiting: 'warn', paused: '', server_paused: '', off_hours: '', starting: '', auth: 'err' };
const RC_STATE = {
  running: [tr('working'), 'done'], starting: [tr('starting'), 'running'], stopping: [tr('stopping'), 'paused'],
  paused: [tr('off until the limit resets'), 'paused'], error: [tr('error'), 'failed'], stopped: [tr('off'), ''],
};
const MODELS = [['', tr('Default')], ['opus', 'Opus'], ['sonnet', 'Sonnet'], ['haiku', 'Haiku'], ['fable', 'Fable']];
const EFFORTS = [['', tr('Default')], ['low', 'low'], ['medium', 'medium'], ['high', 'high'], ['xhigh', 'xhigh'], ['max', 'max'], ['ultracode', 'ultracode']];
const PERMISSION_MODES = [
  ['auto', tr('auto — a classifier lets safe actions through and blocks risky ones (recommended)')],
  ['acceptEdits', tr('acceptEdits — file edits; commands only from the allow list')],
  ['dontAsk', tr('dontAsk — only what the rules allow')],
  ['plan', tr('plan — analysis only, no changes')],
  ['bypassPermissions', tr('bypassPermissions — no checks (only in a container!)')],
  ['default', tr('default — everything that needs approval is denied')],
];

function toDate(v) {
  if (v === null || v === undefined || v === '') return null;
  const d = typeof v === 'number' ? new Date(v * 1000) : new Date(v);
  return isNaN(d) ? null : d;
}

function fmtTime(v) {
  const d = toDate(v);
  if (!d) return '—';
  const sameDay = d.toDateString() === new Date().toDateString();
  return d.toLocaleString(LOCALE, sameDay ? { hour: '2-digit', minute: '2-digit' }
    : { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function fmtSpan(seconds) {
  let s = Math.abs(Math.round(seconds));
  if (s < 60) return tr('{s} s', { s });
  const m = Math.floor(s / 60);
  if (m < 60) return tr('{m} min', { m });
  const hrs = Math.floor(m / 60), mm = m % 60;
  if (hrs < 24) return mm ? tr('{hrs} h {mm} min', { hrs, mm }) : tr('{hrs} h', { hrs });
  const days = Math.floor(hrs / 24), hh = hrs % 24;
  return hh ? tr('{days} d {hh} h', { days, hh }) : tr('{days} d', { days });
}

function fmtRel(v) {
  const d = toDate(v);
  if (!d) return '—';
  const diff = (d.getTime() - Date.now()) / 1000;
  if (Math.abs(diff) < 30) return tr('now');
  return diff > 0 ? tr('in {v0}', { v0: fmtSpan(diff) }) : tr('{v0} ago', { v0: fmtSpan(diff) });
}

const fmtDur = ms => (ms === null || ms === undefined ? '—' : fmtSpan(ms / 1000));
const fmtMoney = v => (v === null || v === undefined ? '—' : '$' + (v < 1 ? v.toFixed(3) : v.toFixed(2)));

function fmtPct(v) {
  if (v === null || v === undefined) return '—';
  return (v > 0 && v < 10 && v % 1 ? v.toFixed(1) : Math.round(v)) + '%';
}

function fmtBytes(n) {
  if (n === null || n === undefined) return '';
  const units = [tr('B'), tr('KB'), tr('MB'), tr('GB'), tr('TB')];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${n < 10 && i ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}

function rel(v, prefix = '') {
  const d = toDate(v);
  const el = h('span', { class: 'js-rel', title: d ? d.toLocaleString(LOCALE) : '' }, prefix + fmtRel(v));
  if (d) { el.dataset.ts = String(d.getTime()); el.dataset.prefix = prefix; }
  return el;
}

setInterval(() => {
  document.querySelectorAll('.js-rel').forEach(el => {
    if (el.dataset.ts) el.textContent = (el.dataset.prefix || '') + fmtRel(Number(el.dataset.ts) / 1000);
  });
}, 15000);

/* ---------------------------------------------------------------- api */
async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: { 'X-Nightshift': '1' }, credentials: 'same-origin' };
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (res.status === 401 && path !== '/api/login') {
    showLogin();
    throw new Error(tr('Please sign in'));
  }
  if (!res.ok) {
    const detail = data && data.detail;
    const message = typeof detail === 'string' ? detail
      : Array.isArray(detail) ? detail.map(d => d.msg || JSON.stringify(d)).join('; ') : tr('Error {status}', { status: res.status });
    throw new Error(message);
  }
  return data;
}
const post = (path, body = {}) => api(path, { method: 'POST', body });
const patch = (path, body) => api(path, { method: 'PATCH', body });
const del = path => api(path, { method: 'DELETE' });

function toast(message, kind = '') {
  let wrap = $('.toast-wrap');
  if (!wrap) { wrap = h('div', { class: 'toast-wrap' }); add(document.body, wrap); }
  const el = h('div', { class: `toast ${kind}` }, message);
  add(wrap, el);
  setTimeout(() => el.remove(), kind === 'err' ? 7000 : 3500);
}

/** Runs an action, shows errors as toasts. Returns null on failure or cancel. */
async function act(fn, okMessage) {
  try {
    const result = await fn();
    if (result === null) return null;
    if (okMessage) toast(okMessage, 'ok');
    return result === undefined ? true : result;
  } catch (e) {
    if (e.message !== tr('Please sign in')) toast(e.message, 'err');
    return null;
  }
}

/* ---------------------------------------------------------------- safe markdown */
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const unesc = s => s.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');

function safeUrl(url, base) {
  url = url.trim();
  if (/^(https?:|mailto:)/i.test(url)) return url;
  if (url.startsWith('#')) return url;
  if (/^[a-z][a-z0-9+.-]*:/i.test(url) || url.startsWith('//') || url.startsWith('/')) return null;
  return base ? base + url.replace(/^\.\//, '') : null;
}

function inlineMd(text, base) {
  const codes = [];
  let s = text.replace(/`([^`]+)`/g, (_, code) => { codes.push(code); return `\u0000${codes.length - 1}\u0000`; });
  s = esc(s);
  s = s.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (m, alt, url) => {
    const u = safeUrl(unesc(url), base);
    return u ? `<img src="${esc(u)}" alt="${alt}">` : alt;
  });
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (m, label, url) => {
    const u = safeUrl(unesc(url), base);
    return u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${label}</a>` : label;
  });
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>').replace(/__([^_]+)__/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${esc(codes[Number(i)])}</code>`);
}

const LIST_RE = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

function md(src, base) {
  const lines = String(src || '').replace(/\r\n?/g, '\n').split('\n');
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^\s*(```|~~~)/);
    if (fence) {
      const buf = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith(fence[1])) { buf.push(lines[i]); i += 1; }
      i += 1;
      out.push(`<pre><code>${esc(buf.join('\n'))}</code></pre>`);
      continue;
    }
    if (!line.trim()) { i += 1; continue; }
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      const n = Math.min(heading[1].length, 4);
      out.push(`<h${n}>${inlineMd(heading[2], base)}</h${n}>`);
      i += 1;
      continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.push('<hr>'); i += 1; continue; }
    if (/^\s*>/.test(line)) {
      const buf = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) { buf.push(lines[i].replace(/^\s*>\s?/, '')); i += 1; }
      out.push(`<blockquote>${md(buf.join('\n'), base)}</blockquote>`);
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { rows.push(lines[i]); i += 1; }
      const cells = r => r.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
      const head = cells(rows[0]).map(c => `<th>${inlineMd(c, base)}</th>`).join('');
      const body = rows.slice(2).map(r => `<tr>${cells(r).map(c => `<td>${inlineMd(c, base)}</td>`).join('')}</tr>`).join('');
      out.push(`<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`);
      continue;
    }
    if (LIST_RE.test(line)) {
      const ordered = /\d/.test(line.match(LIST_RE)[2]);
      const items = [];
      while (i < lines.length) {
        const m = lines[i].match(LIST_RE);
        if (m) { items.push(m[3]); i += 1; }
        else if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && items.length) { items[items.length - 1] += ' ' + lines[i].trim(); i += 1; }
        else break;
      }
      const tag = ordered ? 'ol' : 'ul';
      out.push(`<${tag}>${items.map(t => {
        const box = t.match(/^\[([ xX])\]\s+(.*)$/);
        return box ? `<li>${box[1] === ' ' ? '☐' : '☑'} ${inlineMd(box[2], base)}</li>` : `<li>${inlineMd(t, base)}</li>`;
      }).join('')}</${tag}>`);
      continue;
    }
    const buf = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|\s*```|\s*~~~|\s*>)/.test(lines[i]) && !LIST_RE.test(lines[i])) {
      buf.push(lines[i]);
      i += 1;
    }
    if (!buf.length) { buf.push(lines[i]); i += 1; }
    out.push(`<p>${buf.map(l => inlineMd(l, base)).join('<br>')}</p>`);
  }
  return out.join('\n');
}

function mdEl(src, base, cls = '') {
  const el = h('div', { class: `md ${cls}` });
  el.innerHTML = md(src, base);  // safe: md() escapes all text and only emits its own tags
  return el;
}

/* ---------------------------------------------------------------- small components */
function statusBadge(status) {
  const [label, cls] = TASK_STATUS[status] || [status, ''];
  return h('span', { class: `badge ${cls}` }, status === 'running' ? h('span', { class: 'spin', style: 'width:9px;height:9px;border-width:1.5px' }) : null, label);
}

function bar(value, cap, opts = {}) {
  const v = value === null || value === undefined ? 0 : Math.max(0, Math.min(100, value));
  const limit = cap || 90;
  const level = value === null || value === undefined ? '' : value >= limit ? 'err' : value >= limit * 0.8 ? 'warn' : '';
  return h('div', { class: `bar${opts.thin ? ' thin' : ''}` },
    h('div', { class: `fill ${level}`, style: `width:${v}%` }),
    opts.soft ? h('div', { class: 'mark soft', style: `left:calc(${opts.soft}% - 1px)`, title: tr('New tasks: up to {soft}%', { soft: opts.soft }) }) : null,
    cap ? h('div', { class: 'mark', style: `left:calc(${cap}% - 1px)`, title: tr('Threshold {cap}%', { cap }) }) : null);
}

function select(options, value, attrs = {}) {
  return h('select', { ...attrs, value: value ?? '' }, options.map(([v, label]) => h('option', { value: v }, label)));
}

function field(label, control, hint) {
  return h('label', { class: 'field' }, h('span', {}, label), control, hint ? h('span', { class: 'hint' }, hint) : null);
}

function iconBtn(label, title, fn, after, cls = '') {
  return h('button', {
    class: `small icon ghost ${cls}`, title, 'aria-label': title,
    onclick: async ev => {
      ev.preventDefault();
      ev.stopPropagation();
      const result = await act(fn);
      if (result !== null && after) after(result);
    },
  }, label);
}

// “Run now”: the thresholds from the settings don't apply; Anthropic's own limits still do.
const FORCE_HINT = tr('Run now, ignoring the thresholds from the settings');
const FORCE_CONFIRM = tr('Run now, ignoring the thresholds from the settings?\n\nNot applied: the weekly threshold, the 5-hour window, even pacing, ')
  + tr('allowed hours, the queue pause and “not before”.\nStill applied: the real Anthropic limit, the ban on paid extra usage, the API credit budget, ')
  + tr('dependencies and the number of tasks at once.');
const forceRun = (id, title) => (confirm(title ? `${quoted(title)}\n\n${FORCE_CONFIRM}` : FORCE_CONFIRM) ? act(() => post(`/api/tasks/${id}/force`), tr('Starting beyond the thresholds')) : null);
const keepRunning = id => act(() => post(`/api/tasks/${id}/force`), tr('Won\'t stop at the weekly threshold'));
const forcedBadge = () => h('span', { class: 'badge warn', title: tr('The thresholds from the settings don\'t apply until this work is finished') }, tr('⚡ beyond thresholds'));
const forceBtn = (id, after, cls = '') => h('button', { class: cls, title: FORCE_HINT, onclick: async () => { if (await forceRun(id)) after(); } }, tr('⚡ Run now'));
const keepBtn = (id, after) => h('button', { title: tr('The thresholds from the settings won\'t stop this run'), onclick: async () => { if (await keepRunning(id)) after(); } }, tr('⚡ Don\'t stop at the threshold'));
const forceIcon = (t, after) => h('button', {
  class: 'small icon ghost', title: FORCE_HINT, 'aria-label': FORCE_HINT,
  onclick: async e => { e.preventDefault(); e.stopPropagation(); if (await forceRun(t.id, t.title)) after(); },
}, '⚡');

function stat(value, label) {
  return h('div', { class: 'stat' }, h('b', {}, value), h('span', {}, label));
}

function empty(title, text) {
  return h('div', { class: 'empty' }, h('b', {}, title), text || '');
}

function loading() {
  return h('div', { class: 'muted', style: 'padding:20px' }, h('span', { class: 'spin' }), tr(' Loading…'));
}

const LOG_ICON = { init: '○', text: '✎', tool: '⚙', tool_result: '↳', limits: '◔', retry: '↻', denied: '⊘', raw: '·', info: 'ℹ' };

function logEntry(e) {
  let body;
  if (e.k === 'text') body = mdEl(e.text);
  else if (e.k === 'tool') body = [h('b', {}, e.tool), ' ', e.text];
  else if (e.k === 'result') {
    const meta = [
      e.turns !== null && e.turns !== undefined ? tr('{turns} turns', { turns: e.turns }) : null,
      e.duration_ms !== null && e.duration_ms !== undefined ? fmtDur(e.duration_ms) : null,
      e.cost !== null && e.cost !== undefined ? tr('{v0} (CLI estimate)', { v0: fmtMoney(e.cost) }) : null,
    ].filter(Boolean).join(' · ');
    body = [mdEl(e.text || (e.error ? tr('Finished with an error') : tr('Finished'))), meta ? h('div', { class: 'tiny muted' }, meta) : null];
  } else body = e.text;
  const icon = e.k === 'result' ? (e.error ? '✖' : '✔') : (LOG_ICON[e.k] || '·');
  return h('div', { class: `e ${e.k}${e.sub ? ' sub' : ''}${e.error ? ' err' : ''}` },
    h('span', { class: 'ic' }, icon), h('div', { class: 'tx' }, body));
}

function appendLog(box, entries, follow = true) {
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  for (const e of entries) add(box, logEntry(e));
  while (box.children.length > 600) box.firstChild.remove();
  if (follow && nearBottom) box.scrollTop = box.scrollHeight;
}

function sparkline(samples, cap) {
  if (!samples || samples.length < 2) return empty(tr('The history will appear later'), tr('A point is added every 5 minutes when limit data comes in.'));
  const W = 600, H = 80;
  const t0 = samples[0].ts, t1 = Math.max(samples[samples.length - 1].ts, t0 + 1);
  const x = t => ((t - t0) / (t1 - t0)) * W;
  const y = v => H - 4 - (Math.min(100, v) / 100) * (H - 8);
  const pts = key => samples.filter(s => s[key] !== null).map(s => `${x(s.ts).toFixed(1)},${y(s[key]).toFixed(1)}`).join(' ');
  const NS = 'http://www.w3.org/2000/svg';
  const mk = (tag, attrs) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    n.setAttribute('vector-effect', 'non-scaling-stroke');
    return n;
  };
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('class', 'spark');
  if (cap) add(svg, mk('line', { x1: 0, x2: W, y1: y(cap), y2: y(cap), class: 'cap' }));
  add(svg, mk('polyline', { points: pts('five_hour'), class: 'five' }), mk('polyline', { points: pts('seven_day'), class: 'week' }));
  return h('div', {}, svg, h('div', { class: 'row tiny faint' }, fmtTime(t0), h('span', { class: 'spacer' }), fmtTime(t1)));
}

/* ================================================================ app state & shell */
const S = { me: null, status: null, projects: [], view: null, sse: null, loginShown: false, remote: null };

const ICONS = {
  gauge: ['M12 14l4-4', 'M3.34 19a10 10 0 1 1 17.32 0'],
  list: ['M8 6h13', 'M8 12h13', 'M8 18h13', 'M3 6h.01', 'M3 12h.01', 'M3 18h.01'],
  folder: ['M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z'],
  sliders: ['M4 21v-7', 'M4 10V3', 'M12 21v-9', 'M12 8V3', 'M20 21v-5', 'M20 12V3', 'M1 14h6', 'M9 8h6', 'M17 16h6'],
  chat: ['M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z', 'M8 9h8', 'M8 13h5'],
};

function icon(name) {
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  const attrs = { viewBox: '0 0 24 24', width: 17, height: 17, fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' };
  for (const [k, v] of Object.entries(attrs)) svg.setAttribute(k, v);
  for (const d of ICONS[name] || []) { const path = document.createElementNS(NS, 'path'); path.setAttribute('d', d); svg.append(path); }
  return svg;
}

function navLink(href, iconName, label, countId) {
  return h('a', { href, 'data-nav': href }, icon(iconName), label,
    countId ? h('span', { class: 'count', id: countId }) : null);
}

function shell() {
  const links = [['#/', 'gauge', tr('Overview')], ['#/sessions', 'chat', tr('Sessions'), 'nav-sessions'], ['#/queue', 'list', tr('Queue'), 'nav-queue'], ['#/projects', 'folder', tr('Projects')], ['#/settings', 'sliders', tr('Settings')]];
  fill(document.body, h('div', { class: 'app' },
    h('aside', { class: 'sidebar' },
      h('a', { class: 'brand', href: '#/' }, h('img', { src: '/favicon.svg', alt: '' }),
        h('div', {}, h('b', {}, 'Nightshift'), h('span', {}, tr('a task queue for Claude Code')))),
      h('nav', { class: 'nav' }, links.map(([href, icon, label, id]) => navLink(href, icon, label, id))),
      h('div', {}, h('div', { class: 'nav-title' }, tr('Projects')), h('nav', { class: 'nav', id: 'nav-projects' })),
      h('div', { class: 'spacer' }),
      h('div', { class: 'tiny faint', id: 'nav-foot' })),
    h('div', { class: 'main' },
      h('nav', { class: 'mobile-nav' }, links.map(([href, , label]) => h('a', { href, 'data-nav': href }, label))),
      h('header', { class: 'topbar', id: 'topbar' }),
      h('div', { id: 'global-alert' }),
      h('main', { class: 'content', id: 'content' }))));
  renderTopbar();
  renderNavProjects();
}

function pauseButton() {
  const paused = S.status && S.status.scheduler && S.status.scheduler.state === 'paused';
  return h('button', {
    class: 'small',
    onclick: async () => {
      if (await act(() => post(`/api/scheduler/${paused ? 'resume' : 'pause'}`), paused ? tr('The queue works again') : tr('The queue is paused'))) refreshStatus();
    },
  }, paused ? tr('▶ Resume the queue') : tr('❚❚ Pause'));
}

function renderTopbar() {
  const bar_ = $('#topbar');
  if (!bar_) return;
  const st = S.status;
  if (!st) { fill(bar_, h('span', { class: 'muted' }, tr('Loading…'))); return; }
  const sch = st.scheduler || {};
  const windows = (st.usage && st.usage.windows) || {};
  const caps = (st.usage && st.usage.caps) || {};
  const mini = (label, w, cap) => {
    const v = w ? w.effective : null;
    return h('a', { class: 'mini', href: '#/', title: w && w.resets_at ? tr('Resets {v0}', { v0: fmtRel(w.resets_at) }) : tr('No data') },
      label, bar(v, cap, { thin: true }), h('b', {}, fmtPct(v)));
  };
  const reason = sch.state !== 'idle' && sch.reason ? [sch.reason, sch.until ? ` · ${fmtRel(sch.until)}` : ''].join('') : '';
  fill(bar_, 
    h('a', { class: 'pill', href: '#/queue', title: reason },
      h('span', { class: `dot ${STATE_DOT[sch.state] || ''}` }), h('span', {}, tr('Queue: {v0}', { v0: STATE_LABEL[sch.state] || sch.state || '' })),
      reason ? h('span', { class: 'reason' }, reason) : null),
    pausedMachinesPill(st),
    h('span', { class: 'spacer' }),
    h('div', { class: 'mini-meters' }, mini(tr('5 h'), windows.five_hour, caps.session), mini(tr('Week'), windows.seven_day, caps.weekly)),
    pauseButton());
  renderGlobalAlert();
  const counts = st.counts || {};
  const queued = (counts.queued || 0) + (counts.running || 0) + (counts.paused || 0);
  const live = (st.running || []).filter(r => r.interactive).length;
  const sessionsEl = $('#nav-sessions');
  if (sessionsEl) sessionsEl.textContent = live ? `● ${live}` : '';
  const countEl = $('#nav-queue');
  if (countEl) countEl.textContent = queued ? String(queued) : '';
  const foot = $('#nav-foot');
  if (foot) foot.textContent = `v${(S.me && S.me.version) || st.version || ''} · ${st.cli && st.cli.version ? 'Claude Code ' + st.cli.version.split(' ')[0] : tr('CLI not found')}`;
}

/** Machines the owner paused (the server, devices): a reminder in the top bar, a link to Settings → Devices. */
function pausedMachinesPill(st) {
  const names = [st.server_paused ? tr('Server') : null, ...(S.devices || []).filter(d => d.paused).map(d => d.name)].filter(Boolean);
  if (!names.length) return null;
  return h('a', { class: 'pill', href: '#/settings', title: tr('Paused machines: nothing runs there until you resume them (Settings → Devices)') },
    h('span', { class: 'dot warn' }), h('span', {}, tr('⏸ Paused: {names}', { names: names.join(', ') })));
}

/** Pauses or resumes a machine: a device, or the server for null. Returns true when it changed. */
async function toggleMachine(d) {
  const name = d ? d.name : tr('Server');
  const paused = d ? !!d.paused : !!(S.status && S.status.server_paused);
  const running = ((S.status && S.status.running) || []).filter(r => (r.device_id || null) === (d ? d.id : null));
  if (!paused && running.length && !confirm(tr('Pause “{name}”? Tasks running there now ({n}) are paused and go on in the same session when you resume it.', { name, n: running.length }))) return false;
  const r = await act(() => (d ? patch(`/api/devices/${d.id}`, { paused: !paused }) : post(`/api/server/${paused ? 'resume' : 'pause'}`)),
    paused ? tr('“{name}” works again', { name }) : tr('“{name}” is paused', { name }));
  if (!r) return false;
  await refreshStatus();
  await refreshDevices();
  return true;
}

function machinePauseBtn(d, after) {
  const paused = d ? !!d.paused : !!(S.status && S.status.server_paused);
  return h('button', {
    class: `small ${paused ? 'primary' : 'ghost'}`,
    title: paused ? tr('Let tasks run here again') : tr('Nothing starts here, and what runs now is paused until you resume'),
    onclick: async () => { if (await toggleMachine(d)) after(); },
  }, paused ? tr('▶ Resume') : tr('❚❚ Pause'));
}

function renderGlobalAlert() {
  const box = $('#global-alert');
  if (!box) return;
  const problem = S.status && S.status.auth_problem;
  if (!problem) { fill(box); return; }
  fill(box, h('div', { class: 'callout err global' },
    h('b', {}, tr('Claude on the server can\'t sign in to its account. ')),
    tr('The queue and sessions are waiting. On your Mac, run the file '), h('code', {}, 'nightshift-login.command'),
    tr(' (or on the server: '), h('code', {}, 'sudo -u nightshift -H claude auth login'), ').',
    problem.error ? h('div', { class: 'tiny', style: 'margin-top:4px;opacity:.85' }, tr('CLI answer: '), problem.error) : null,
    h('div', { style: 'margin-top:8px' }, h('button', {
      class: 'small',
      onclick: async () => { if (await act(() => post('/api/usage/probe'), tr('Checked'))) refreshStatus(); },
    }, tr('Check the sign-in again')))));
}

function renderNavProjects() {
  const nav = $('#nav-projects');
  if (!nav) return;
  if (!S.projects.length) { fill(nav, h('a', { class: 'proj faint', href: '#/projects' }, tr('+ add a project'))); highlightNav(); return; }
  fill(nav, ...S.projects.map(p => {
    const healthCls = p.health ? (p.health.ok ? 'ok' : 'err') : '';
    const active = (p.counts.running || 0) > 0;
    return h('a', { class: 'proj', href: `#/p/${p.id}`, 'data-nav': `#/p/${p.id}` },
      h('span', { class: `dot ${active ? 'run' : healthCls}` }), h('span', { class: 'ellipsis grow' }, p.name),
      h('span', { class: 'count' }, `${p.counts.done || 0}/${Object.values(p.counts).reduce((a, b) => a + b, 0)}`));
  }));
  highlightNav();
}

function highlightNav() {
  const hash = location.hash || '#/';
  document.querySelectorAll('[data-nav]').forEach(a => {
    const target = a.getAttribute('data-nav');
    const match = target === '#/' ? hash === '#/' || hash === '#' || hash === '' : hash === target || hash.startsWith(target + '/') || hash.startsWith(target + '?');
    a.classList.toggle('active', match);
  });
}

async function refreshStatus() {
  try { S.status = await api('/api/status'); renderTopbar(); call('onStatus', S.status); } catch (_) { /* shown elsewhere */ }
}

async function refreshProjects() {
  try {
    const data = await api('/api/projects');
    S.projects = data.projects;
    S.projectsRoot = data.projects_root;
    renderNavProjects();
    call('onProjects', S.projects);
  } catch (_) { /* ignore */ }
}
const refreshProjectsSoon = debounce(refreshProjects, 800);

/* Computers that run tasks with the Nightshift agent (Settings → Devices). */
async function refreshDevices() {
  try { S.devices = (await api('/api/devices')).devices; renderTopbar(); call('onDevices', S.devices); } catch (_) { /* ignore */ }
}
const refreshDevicesSoon = debounce(refreshDevices, 500);
const deviceName = id => ((S.devices || []).find(d => d.id === id) || {}).name || tr('a removed device');
/** Options for “where to run”: the server and every device; value '0' is the server. */
function deviceChoices() {
  return [['0', tr('Server')], ...(S.devices || []).map(d => [String(d.id), `💻 ${d.name}${d.online ? '' : tr(' (offline)')}`])];
}
const deviceBadge = name => h('span', { class: 'badge', title: tr('Runs on this device') }, '💻 ', name);

function call(name, data) {
  const view = S.view;
  if (view && typeof view[name] === 'function') {
    try { view[name](data); } catch (e) { console.error(e); }
  }
}

function connectSSE() {
  if (S.sse) S.sse.close();
  const es = new EventSource('/api/events');
  S.sse = es;
  const on = (type, fn) => es.addEventListener(type, ev => {
    let data;
    try { data = JSON.parse(ev.data); } catch (_) { return; }
    fn(data);
  });
  on('status', d => { S.status = d; renderTopbar(); call('onStatus', d); });
  on('usage', d => { if (S.status) { S.status.usage = d; renderTopbar(); } call('onUsage', d); });
  on('task', d => { call('onTask', d); refreshProjectsSoon(); });
  on('log', d => call('onLog', d));
  on('activity', d => call('onActivity', d));
  on('health', d => { call('onHealth', d); refreshProjectsSoon(); });
  on('project', d => { call('onProject', d); refreshProjectsSoon(); });
  on('remote', d => { S.remote = d; call('onRemote', d); });
  on('cloud', d => call('onCloud', d));
  on('devices', () => refreshDevicesSoon());
  es.onerror = debounce(async () => {
    try { const me = await api('/api/me'); if (me.auth_enabled && !me.authenticated) showLogin(); } catch (_) { /* offline */ }
  }, 3000);
}

/* ================================================================ router */
function parseRoute() {
  const raw = (location.hash || '#/').slice(1);
  const [path, query] = raw.split('?');
  return { parts: path.split('/').filter(Boolean), params: new URLSearchParams(query || '') };
}

async function route() {
  const content = $('#content');
  if (!content) return;
  if (S.view && S.view.destroy) S.view.destroy();
  const { parts, params } = parseRoute();
  let view;
  if (!parts.length) view = DashboardView();
  else if (parts[0] === 'queue') view = QueueView();
  else if (parts[0] === 'sessions') view = SessionsView({}, params);
  else if (parts[0] === 's' && parts[1]) view = SessionView(parts[1]);
  else if (parts[0] === 'claude') view = ClaudeMaterial({});
  else if (parts[0] === 'ci' && parts[1]) view = ClaudeItemView(Number(parts[1]));
  else if (parts[0] === 'projects') view = ProjectsView();
  else if (parts[0] === 'p' && parts[1]) view = ProjectView(Number(parts[1]), parts[2] || 'tasks', params);
  else if (parts[0] === 't' && parts[1]) view = TaskView(Number(parts[1]));
  else if (parts[0] === 'settings') view = SettingsView();
  else if (parts[0] === 'screen' && parts[1]) view = ScreenView(Number(parts[1]));
  else view = { el: empty(tr('Page not found'), '') };
  S.view = view;
  fill(content, view.el);
  highlightNav();
  window.scrollTo(0, 0);
  if (view.load) {
    try { await view.load(); } catch (e) {
      if (e.message !== tr('Please sign in')) fill(content, h('div', { class: 'callout err' }, e.message));
    }
  }
}

/* ================================================================ dashboard */
function DashboardView() {
  const usageBox = h('div', { class: 'card' });
  const schedBox = h('div', { class: 'card' });
  const historyBox = h('div', { class: 'card' });
  const runningBox = h('div', { class: 'card' });
  const queueBox = h('div', { class: 'card' });
  const projectsBox = h('div', { class: 'grid cards' });
  const attentionBox = h('div', { class: 'card', style: 'margin-top:16px;display:none' });
  const serverBox = h('div', { class: 'card' }, loading());
  const activityBox = h('div', { class: 'card' });
  const activityList = h('div', { class: 'list' });
  const live = new Map();

  const el = h('div', {},
    h('div', { class: 'page-head' }, h('div', { class: 'grow' }, h('h1', {}, tr('Overview')),
      h('div', { class: 'sub' }, tr('Subscription limits, the task queue and the server state')))),
    h('div', { class: 'grid two' }, usageBox, h('div', { class: 'col', style: 'gap:16px' }, schedBox, historyBox)),
    h('div', { class: 'grid two', style: 'margin-top:16px' }, runningBox, queueBox),
    attentionBox,
    h('div', { class: 'section-title', style: 'margin-top:26px' }, tr('Projects')), projectsBox,
    h('div', { class: 'grid two', style: 'margin-top:16px' }, serverBox, activityBox));

  async function probe(btn) {
    btn.disabled = true;
    fill(btn, h('span', { class: 'spin' }), tr(' Checking…'));
    const r = await act(() => post('/api/usage/probe'));
    btn.disabled = false;
    if (r) {
      if (S.status) S.status.usage = r.usage;
      renderUsage();
      renderTopbar();
      toast(r.probe.ok ? tr('Limits updated') : tr('Failed: {error}', { error: r.probe.error }), r.probe.ok ? 'ok' : 'err');
    }
  }

  function windowMeter(name, w, cap, reserve) {
    const v = w ? w.effective : null;
    const soft = reserve !== null && reserve !== undefined && cap ? cap - reserve : null;
    let note;
    if (!w) note = tr('no data yet: it appears after the first task or check');
    else if (w.reset_passed) note = tr('the window has already reset; it updates at the next run');
    else note = [tr('data '), rel(w.updated_at), w.source === 'probe' ? tr(' · check') : tr(' · from a task')];
    return h('div', { class: 'meter', style: 'margin-bottom:18px' },
      h('div', { class: 'meter-top' }, h('span', { class: 'val' }, fmtPct(v)), h('span', { class: 'lbl' }, WINDOW_LABEL[name] || name),
        h('span', { class: 'spacer' }), w && w.resets_at && !w.reset_passed ? h('span', { class: 'small muted' }, tr('resets '), rel(w.resets_at)) : null),
      bar(v, cap, { soft }), h('div', { class: 'tiny faint' }, note));
  }

  function renderUsage() {
    const u = (S.status && S.status.usage) || { windows: {}, caps: {} };
    const caps = u.caps || {};
    const names = ['five_hour', 'seven_day', ...Object.keys(u.windows || {}).filter(k => k !== 'five_hour' && k !== 'seven_day')];
    const btn = h('button', { class: 'small', onclick: () => probe(btn) }, tr('↻ Refresh'));
    const probeInfo = u.probe && u.probe.ts ? h('div', { class: 'tiny faint' }, tr('Last check '), rel(u.probe.ts),
      u.probe.ok === false ? h('span', { style: 'color:var(--err)' }, ` — ${u.probe.error || tr('error')}`) : null) : null;
    fill(usageBox, 
      h('div', { class: 'card-head' }, h('h2', {}, tr('Subscription limits')), btn),
      names.map(n => windowMeter(n, u.windows[n], n === 'five_hour' ? caps.session : caps.weekly,
        n.startsWith('seven_day') && n !== 'seven_day_overage_included' ? caps.reserve : null)),
      u.overage ? h('div', { class: 'callout err', style: 'margin-bottom:10px' }, tr('The CLI reports paid extra usage.')) : null,
      h('p', { class: 'small muted', style: 'margin-top:4px' },
        tr('New tasks start while the week is below {v0}%. ', { v0: Math.max(0, (caps.weekly || 90) - (caps.reserve || 0)) }),
        caps.weekly ? tr('At {weekly}% a running task pauses and goes on after the reset. ', { weekly: caps.weekly }) : '',
        tr('5-hour window: up to {v0}%.', { v0: caps.session || 95 }), caps.pacing === 'even' ? tr(' Even pacing across days is on.') : ''),
      probeInfo);
  }

  function renderSched() {
    const st = S.status || {};
    const sch = st.scheduler || {};
    const counts = st.counts || {};
    const billing = st.billing || {};
    fill(schedBox, 
      h('div', { class: 'card-head' }, h('h2', {}, tr('Queue')), pauseButton()),
      h('div', { class: 'row top', style: 'margin-bottom:14px' }, h('span', { class: `dot ${STATE_DOT[sch.state] || ''}`, style: 'margin-top:6px' }),
        h('div', { class: 'grow' }, h('b', {}, (STATE_LABEL[sch.state] || sch.state || '').replace(/^./, c => c.toUpperCase())),
          h('div', { class: 'small muted' }, sch.reason || '', sch.until ? [tr(' · resuming '), rel(sch.until)] : null))),
      h('div', { class: 'stats' }, stat(counts.running || 0, tr('running')), stat(counts.queued || 0, tr('queued')),
        stat(counts.paused || 0, tr('on pause')), stat(counts.failed || 0, tr('failed')), stat(counts.done || 0, tr('done'))),
      st.memory ? h('div', { class: 'progress-line small', style: 'margin-top:12px', title: st.memory.fence || tr('Memory of the Nightshift service and all its tasks (systemd limit)') },
        h('span', { class: 'muted nowrap' }, st.memory.source === 'runs' ? tr('Task memory') : tr('Memory')), bar(st.memory.pct, null, { thin: true }),
        h('span', { class: `nowrap ${st.memory.pct >= 85 ? 'warn-text' : 'muted'}` }, tr('{used_mb} of {limit_mb} MB', { used_mb: st.memory.used_mb, limit_mb: st.memory.limit_mb }))) : null,
      billing.mode && billing.mode !== 'subscription' ? h('div', { class: 'small muted', style: 'margin-top:12px' },
        billing.api_key ? tr('API credits: {v0} of {v1} per cycle', { v0: fmtMoney(billing.spent), v1: fmtMoney(billing.budget) }) : tr('API mode is chosen, but NIGHTSHIFT_API_KEY is not set: tasks run on the subscription')) : null);
  }

  function renderRunning() {
    const running = (S.status && S.status.running) || [];
    const ids = new Set(running.map(r => r.run_id));
    for (const id of [...live.keys()]) if (!ids.has(id)) live.delete(id);
    fill(runningBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Running now'))));
    if (!running.length) {
      const sch = (S.status && S.status.scheduler) || {};
      add(runningBox, empty(tr('Nothing is running'), sch.state === 'idle' ? tr('Add tasks to a project and send them to the queue.') : sch.reason));
      return;
    }
    for (const r of running) {
      let logBox = live.get(r.run_id);
      if (!logBox) {
        logBox = h('div', { class: 'log short' });
        live.set(r.run_id, logBox);
        api(`/api/runs/${r.run_id}/log`).then(d => { fill(logBox, ); appendLog(logBox, d.entries.slice(-40)); logBox.scrollTop = logBox.scrollHeight; }).catch(() => {});
      }
      add(runningBox, h('div', { class: 'col', style: 'gap:8px;margin-bottom:14px' },
        h('div', { class: 'row' }, h('span', { class: 'dot run' }), h('a', { class: 'grow ellipsis', href: `#/t/${r.task_id}` }, h('b', {}, r.title)),
          r.stopping ? h('span', { class: 'badge paused' }, tr('stopping')) : null,
          h('button', { class: 'small ghost', onclick: () => act(() => post(`/api/tasks/${r.task_id}/stop`), tr('Stopping…')) }, tr('■ Stop'))),
        h('div', { class: 'tiny muted' }, `${r.project_name}${r.device_name ? ` · 💻 ${r.device_name}` : ''} · ${r.model || tr('default model')} · ${r.billing === 'api' ? tr('API credits') : tr('subscription')} · `, rel(r.started, tr('started '))),
        logBox));
    }
  }

  async function loadQueue() {
    const d = await api('/api/queue');
    const items = d.items.filter(i => i.status !== 'running').slice(0, 6);
    fill(queueBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Next in the queue')), h('a', { class: 'btn small', href: '#/queue' }, tr('The whole queue'))));
    if (!items.length) { add(queueBox, empty(tr('The queue is empty'), tr('Tick “Queue right away” when you create a task, or press ▶ on a task.'))); return; }
    add(queueBox, h('div', { class: 'list' }, items.map(i => h('div', { class: 'item' },
      statusBadge(i.status),
      h('div', { class: 'grow' }, h('a', { href: `#/t/${i.id}`, class: 'ellipsis', style: 'display:block' }, i.title),
        h('div', { class: 'tiny muted ellipsis' }, i.project_name, i.blocked ? ` · ${i.blocked}` : '',
          i.status === 'paused' && i.resume_after ? [tr(' · resuming '), rel(i.resume_after)] : '')),
      i.priority > 0 ? h('span', { class: 'badge warn' }, tr('high')) : null))));
  }

  function renderProjects() {
    if (!S.projects.length) {
      fill(projectsBox, h('div', { class: 'card' }, empty(tr('No projects yet'), ''), h('div', { style: 'text-align:center' }, h('a', { class: 'btn primary', href: '#/projects' }, tr('+ Add a project')))));
      return;
    }
    fill(projectsBox, ...S.projects.map(projectCard));
    renderAttention().catch(() => {});
  }

  // Waiting for the owner: tasks Claude proposed and branches to push or merge, with the buttons right here.
  async function renderAttention() {
    const projects = S.projects.filter(p => (p.counts.proposed || 0) || (p.branches && (p.branches.unpushed || p.branches.unmerged)));
    if (!projects.length) { attentionBox.style.display = 'none'; return; }
    const blocks = await Promise.all(projects.map(async p => {
      let report = null;
      if (p.branches && (p.branches.unpushed || p.branches.unmerged)) report = await api(`/api/projects/${p.id}/branches`).catch(() => null);
      const rows = report ? report.branches.map(b => branchItem(p.id, report, b, () => refreshProjects())) : [];
      return h('div', { class: 'attention-project' },
        h('div', { class: 'row', style: 'gap:8px;margin-bottom:4px' }, h('a', { class: 'link', href: `#/p/${p.id}/status` }, h('b', {}, p.name)),
          p.counts.proposed ? h('a', { class: 'badge proposed', href: `#/p/${p.id}/tasks` }, tr('✦ Claude proposed tasks: {proposed} — view', { proposed: p.counts.proposed })) : null),
        report && rows.length ? branchNotes(report) : null,
        rows.length ? h('div', { class: 'list' }, rows) : null);
    }));
    attentionBox.style.display = '';
    fill(attentionBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Awaiting a decision'))), blocks);
  }

  async function loadServer() {
    let d;
    try { d = await api('/api/server'); } catch (_) { return; }
    const host = d.host || {};
    const anthropic = d.anthropic || {};
    const cli = d.cli || {};
    const auth = cli.auth || {};
    const indicator = { none: ['ok', tr('All systems operational')], minor: ['warn', tr('Minor issues')], major: ['err', tr('Major outage')], critical: ['err', tr('Critical outage')] }[anthropic.indicator] || ['', tr('No data')];
    fill(serverBox, 
      h('div', { class: 'card-head' }, h('h2', {}, tr('Server')), h('span', { class: 'small muted' }, host.uptime_s ? tr('uptime {v0}', { v0: fmtSpan(host.uptime_s) }) : '')),
      h('div', { class: 'col', style: 'gap:12px' },
        host.cpu_pct !== undefined || host.load ? h('div', { class: 'meter' }, h('div', { class: 'row small' }, h('span', { class: 'muted grow' }, tr('CPU')),
          h('b', {}, host.cpu_pct !== undefined ? `${Math.round(host.cpu_pct)}%` : '', host.load ? ` · load ${host.load.join(' / ')}` : '')),
        host.cpu_pct !== undefined ? bar(host.cpu_pct, null, { thin: true }) : null) : null,
        host.mem ? h('div', { class: 'meter' }, h('div', { class: 'row small' }, h('span', { class: 'muted grow' }, tr('Memory')), h('b', {}, tr('{v0} of {v1}', { v0: fmtBytes(host.mem.used), v1: fmtBytes(host.mem.total) }))), bar(host.mem.pct, null, { thin: true })) : null,
        (host.disks || []).map(dk => h('div', { class: 'meter' }, h('div', { class: 'row small' }, h('span', { class: 'muted grow ellipsis mono' }, dk.path), h('b', {}, tr('{v0} of {v1}', { v0: fmtBytes(dk.used), v1: fmtBytes(dk.total) }))), bar(dk.pct, null, { thin: true })))),
      h('hr'),
      h('dl', { class: 'kv' },
        h('dt', {}, 'Claude Code'), h('dd', {}, cli.version || h('span', { style: 'color:var(--err)' }, cli.error || tr('not found')),
          ' ', h('button', { class: 'small ghost', onclick: async () => { await act(() => post('/api/server/cli-refresh')); loadServer(); } }, '↻')),
        h('dt', {}, tr('Sign-in')), h('dd', {}, auth.loggedIn ? [auth.authMethod || tr('signed in'), auth.subscriptionType ? ` · ${auth.subscriptionType}` : '', auth.email ? ` · ${auth.email}` : '']
          : h('span', { style: 'color:var(--err)' }, tr('not signed in: see the README, section “Signing in to Claude”'))),
        auth.loginExpiresAt ? [h('dt', {}, tr('Sign-in valid until')), h('dd', {}, fmtTime(auth.loginExpiresAt))] : null,
        h('dt', {}, 'Anthropic'), h('dd', {}, h('span', { class: `dot ${indicator[0]}` }), ' ', anthropic.description || indicator[1],
          anthropic.page ? [' · ', h('a', { class: 'link', href: anthropic.page, target: '_blank', rel: 'noopener' }, 'status')] : null),
        d.notify_channels && d.notify_channels.length ? [h('dt', {}, tr('Notifications')), h('dd', {}, d.notify_channels.join(', '))] : null),
      (anthropic.incidents || []).length ? h('div', { class: 'col', style: 'gap:6px;margin-top:12px' }, anthropic.incidents.map(i =>
        h('div', { class: 'callout warn small' }, h('b', {}, i.name), ` · ${i.status}`, i.url ? [' · ', h('a', { class: 'link', href: i.url, target: '_blank', rel: 'noopener' }, tr('details'))] : null))) : null);
  }

  function activityItem(a) {
    const level = { error: 'err', warn: 'warn', success: 'ok' }[a.level] || '';
    const target = a.task_id ? `#/t/${a.task_id}` : a.project_id ? `#/p/${a.project_id}` : null;
    const text = target ? h('a', { href: target }, a.message) : a.message;
    return h('div', { class: 'item' }, h('span', { class: `dot ${level}` }), h('div', { class: 'grow small' }, text), h('span', { class: 'tiny faint nowrap' }, fmtTime(a.ts)));
  }

  async function loadActivity() {
    const d = await api('/api/activity?limit=14');
    fill(activityList, ...d.items.map(activityItem));
    fill(activityBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Activity'))), d.items.length ? activityList : empty(tr('All quiet so far'), ''));
  }

  async function loadHistory() {
    const d = await api('/api/usage/history?days=7');
    fill(historyBox, h('div', { class: 'card-head' }, h('h3', {}, tr('Usage over 7 days')),
      h('div', { class: 'legend' }, h('span', {}, h('i', { style: 'background:var(--accent)' }), tr('week')), h('span', {}, h('i', { style: 'background:var(--run)' }), tr('5 h')))),
    sparkline(d.samples, S.status && S.status.usage && S.status.usage.caps.weekly));
  }

  const reloadQueue = debounce(() => loadQueue().catch(() => {}), 400);
  const timer = setInterval(loadServer, 30000);
  return {
    el,
    async load() {
      renderUsage(); renderSched(); renderRunning(); renderProjects();
      await Promise.all([loadQueue(), loadServer(), loadActivity(), loadHistory()]);
    },
    destroy() { clearInterval(timer); },
    onStatus() { renderUsage(); renderSched(); renderRunning(); },
    onUsage() { renderUsage(); },
    onTask() { reloadQueue(); },
    onProjects() { renderProjects(); },
    onLog(d) { const box = live.get(d.run_id); if (box) appendLog(box, d.entries); },
    onActivity(a) {
      if (activityBox.contains(activityList)) {
        activityList.prepend(activityItem(a));
        while (activityList.children.length > 14) activityList.lastChild.remove();
      } else loadActivity();
    },
  };
}

function projectCard(p) {
  const total = Object.values(p.counts).reduce((a, b) => a + b, 0);
  const done = p.counts.done || 0;
  const health = p.health;
  const healthBadge = !health ? null : health.configured
    ? h('span', { class: `badge ${health.ok ? 'ok' : 'err'}` }, health.ok ? tr('OK') : tr('problem'))
    : (!health.path_ok ? h('span', { class: 'badge err' }, tr('no folder')) : null);
  return h('a', { class: 'card link-card', href: `#/p/${p.id}` },
    h('div', { class: 'row', style: 'margin-bottom:6px' }, h('h3', { class: 'grow ellipsis' }, p.name), healthBadge),
    h('div', { class: 'tiny faint mono ellipsis', style: 'margin-bottom:12px' }, p.path),
    h('div', { class: 'progress-line small' }, bar(total ? (done / total) * 100 : 0, null, { thin: true }), h('span', { class: 'muted nowrap' }, tr('{done} of {total}', { done, total }))),
    h('div', { class: 'row wrap', style: 'margin-top:12px;gap:6px' },
      p.counts.running ? h('span', { class: 'badge running' }, tr('running {running}', { running: p.counts.running })) : null,
      p.counts.queued ? h('span', { class: 'badge queued' }, tr('queued {queued}', { queued: p.counts.queued })) : null,
      p.counts.paused ? h('span', { class: 'badge paused' }, tr('waiting {paused}', { paused: p.counts.paused })) : null,
      p.counts.failed ? h('span', { class: 'badge err' }, tr('failed {failed}', { failed: p.counts.failed })) : null,
      p.counts.proposed ? h('span', { class: 'badge proposed', title: tr('Claude proposed tasks: accept or reject them') }, tr('✦ proposed {proposed}', { proposed: p.counts.proposed })) : null,
      branchBadges(p.branches),
      p.git && p.git.latest_tag ? h('span', { class: 'badge' }, '🏷 ', p.git.latest_tag.name) : null,
      p.git && p.git.branch ? h('span', { class: 'badge' }, '⎇ ', p.git.branch) : null,
      p.cost ? h('span', { class: 'badge' }, fmtMoney(p.cost)) : null));
}

// One branch with unpushed or unmerged work, with its buttons; `after(report|null)` runs when an action ends.
function branchItem(projectId, data, b, after) {
  const main = data.main || 'main';
  const ciNote = data.ci ? tr('\n\nThe repository has GitHub Actions: a push to the main branch may start a build or a deploy.') : '';
  const run = async (btn, path, question, okText) => {
    if (!confirm(question)) return;
    btn.disabled = true;
    const r = await act(() => post(`/api/projects/${projectId}/branches/${path}`, { ref: b.ref }), okText);
    btn.disabled = false;
    after(r);
  };
  const buttons = [];
  const blocked = data.busy ? tr('A task is working in the project, “{title}”: wait for it', { title: data.busy.title }) : data.git_busy ? tr('Another branch action is in progress') : '';
  const button = (cls, title, label) => h('button', { class: cls, title: blocked || title, disabled: !!blocked }, label);
  if (b.unpushed) {
    const btn = button('small', tr('git push to origin'), tr('⬆ Push'));
    btn.onclick = () => run(btn, 'push', tr('Push the branch {name} to GitHub (commits: {unpushed})?', { name: b.name, unpushed: b.unpushed }) + (b.is_main ? ciNote : ''), tr('Pushed'));
    buttons.push(btn);
  }
  if (b.unmerged && !b.conflict) {
    const btn = button('small primary', tr('git merge into {main} and push', { main }), tr('⇥ Merge into {main}', { main }));
    btn.onclick = () => run(btn, 'merge', tr('Merge {v0}{name} into {main} and push {main} to GitHub?', { v0: b.remote ? 'origin/' : '', name: b.name, main }) + ciNote, tr('Merged into {main}', { main }));
    buttons.push(btn);
  }
  if (b.conflict && b.task) {
    buttons.push(h('a', { class: 'btn small', href: `#/t/${b.task.id}`, title: tr('A merge task with conflict resolution already exists') },
      tr('✦ Claude is on it: #{id} · {v1}', { id: b.task.id, v1: (TASK_STATUS[b.task.status] || [b.task.status])[0].toLowerCase() })));
  } else if (b.conflict) {
    const btn = h('button', { class: 'small', title: tr('A task for Claude: merge, resolving the conflict (one per branch)') }, tr('✦ Give it to Claude'));
    btn.onclick = async () => {
      btn.disabled = true;
      const r = await act(() => post(`/api/projects/${projectId}/branches/resolve`, { ref: b.ref }), tr('The task for Claude is queued'));
      if (r && !r.created) toast(tr('Such a task already exists: no new one was created'));
      after(null);
    };
    buttons.push(btn);
  }
  return h('div', { class: 'item', style: 'align-items:flex-start;gap:10px' },
    h('span', { class: `dot ${b.conflict ? 'err' : b.unpushed ? 'warn' : 'run'}`, style: 'margin-top:7px' }),
    h('div', { class: 'grow', style: 'min-width:0' },
      h('div', { class: 'row wrap', style: 'gap:6px;min-width:0' }, h('b', { class: 'mono', style: 'overflow-wrap:anywhere' }, b.name),
        b.is_main ? h('span', { class: 'badge' }, tr('main')) : null,
        b.remote ? h('span', { class: 'badge', title: tr('The branch exists only on GitHub (for example, from a Claude cloud session)') }, tr('on GitHub')) : null,
        b.current ? h('span', { class: 'badge', title: tr('Checked out in the project folder now') }, tr('checked out')) : null,
        b.unpushed ? h('span', { class: 'badge warn' }, tr('unpushed {unpushed}', { unpushed: b.unpushed })) : null,
        b.unmerged ? h('span', { class: 'badge queued' }, tr('not in {main}: {unmerged}', { main, unmerged: b.unmerged })) : null,
        b.conflict ? h('span', { class: 'badge err', title: (b.conflict_files || []).join('\n') }, tr('conflict')) : null,
        b.behind_main ? h('span', { class: 'tiny faint' }, tr('behind {main} by {behind_main}', { main, behind_main: b.behind_main })) : null),
      h('div', { class: 'small muted', style: 'margin-top:3px;overflow-wrap:anywhere' }, h('span', { class: 'mono' }, b.last.sha), ' ', b.last.subject,
        h('span', { class: 'tiny faint' }, ' · ', fmtTime(b.last.date))),
      b.conflict && (b.conflict_files || []).length ? h('div', { class: 'tiny', style: 'margin-top:3px;color:var(--err)' }, tr('Conflict in: '), b.conflict_files.join(', ')) : null,
      b.worktree ? h('div', { class: 'tiny faint' }, tr('checked out in '), h('span', { class: 'mono' }, b.worktree)) : null),
    h('div', { class: 'row wrap', style: 'gap:6px;justify-content:flex-end' }, buttons));
}

// Why the branch buttons are not available right now.
function branchNotes(data) {
  return [
    data.busy ? h('div', { class: 'callout info small', style: 'margin-bottom:10px' }, tr('A task is working in the project now: '),
      h('a', { href: `#/t/${data.busy.task_id}` }, quoted(data.busy.title)), tr(' — push and merge become available when it finishes.')) : null,
    data.merging && !data.busy ? h('div', { class: 'callout warn small', style: 'margin-bottom:10px' },
      tr('The project folder has an unfinished merge (git merge): finish it or cancel it (git merge --abort).')) : null,
  ];
}

function branchBadges(b) {
  if (!b) return null;
  return [
    b.unpushed ? h('span', { class: 'badge warn', title: tr('Branches with commits that are not on GitHub') },
      tr('⬆ unpushed: {count}', { count: `${b.unpushed} ${plural(b.unpushed, 'branch', 'branches')}` })) : null,
    b.unmerged ? h('span', { class: `badge ${b.conflicts ? 'err' : 'queued'}`, title: tr('Branches not merged into the main one') + (b.conflicts ? tr(' · with a conflict: {conflicts}', { conflicts: b.conflicts }) : '') },
      tr('⎇ unmerged: {count}', { count: `${b.unmerged} ${plural(b.unmerged, 'branch', 'branches')}` })) : null,
  ];
}

/* ================================================================ queue */
function QueueView() {
  const head = h('div');
  const runningBox = h('div');
  const listBox = h('div', { class: 'card' }, loading());
  const el = h('div', {}, head, runningBox, listBox);

  async function load() {
    const d = await api('/api/queue');
    const sch = d.scheduler || {};
    fill(head, h('div', { class: 'page-head' },
      h('div', { class: 'grow' }, h('h1', {}, tr('Queue')),
        h('div', { class: 'sub' }, h('span', { class: `dot ${STATE_DOT[sch.state] || ''}` }), ' ', (STATE_LABEL[sch.state] || '').replace(/^./, c => c.toUpperCase()),
          sch.reason ? ` — ${sch.reason}` : '', sch.until ? [tr(' · resuming '), rel(sch.until)] : '')),
      pauseButton()));
    const items = d.items;
    if (!items.length) { fill(listBox, empty(tr('The queue is empty'), tr('Tasks get here with the ▶ button in a project.'))); return; }
    const reload = () => load();
    const queued = items.filter(i => i.status === 'queued');
    fill(listBox, h('div', { class: 'list' }, items.map(i => {
      const actions = h('div', { class: 'row', style: 'gap:2px' });
      if (i.status === 'running') add(actions, iconBtn('■', tr('Stop'), () => post(`/api/tasks/${i.id}/stop`), reload));
      else {
        if (i.status === 'queued') {
          const idx = queued.indexOf(i);
          add(actions, 
            iconBtn('⤒', tr('To the top of the queue'), () => post(`/api/tasks/${i.id}/move`, { direction: 'top' }), reload),
            idx > 0 ? iconBtn('↑', tr('Up'), () => post(`/api/tasks/${i.id}/move`, { direction: 'up' }), reload) : null,
            idx < queued.length - 1 ? iconBtn('↓', tr('Down'), () => post(`/api/tasks/${i.id}/move`, { direction: 'down' }), reload) : null);
        }
        if (!i.forced) actions.prepend(forceIcon(i, reload));
        add(actions, iconBtn('↩', tr('Remove from the queue'), () => post(`/api/tasks/${i.id}/unqueue`), reload));
      }
      const note = i.status === 'running' ? tr('running') : i.status === 'paused'
        ? [i.wait_reason || tr('waiting for the limit reset'), i.resume_after ? [tr(' · resuming '), rel(i.resume_after)] : '']
        : i.blocked || (i.wait_reason || '');
      return h('div', { class: 'item' }, statusBadge(i.status),
        h('div', { class: 'grow', style: 'min-width:0' },
          h('a', { href: `#/t/${i.id}`, class: 'ellipsis', style: 'display:block;font-weight:560' }, i.title),
          h('div', { class: 'tiny muted ellipsis' }, h('a', { href: `#/p/${i.project_id}` }, i.project_name), i.device_id ? ` · 💻 ${i.device_name || deviceName(i.device_id)}` : '', ' · ', i.model || tr('default model'),
            i.next_kind === 'resume' ? tr(' · continuation') : i.next_kind === 'followup' ? tr(' · follow-up') : '', note ? [' · ', note] : '')),
        i.forced ? forcedBadge() : null,
        i.priority > 0 ? h('span', { class: 'badge warn' }, tr('high')) : i.priority < 0 ? h('span', { class: 'badge' }, tr('low')) : null,
        actions);
    })));
  }

  const reload = debounce(() => load().catch(() => {}), 300);
  return { el, load, onTask: reload, onStatus: reload };
}

/* ================================================================ projects */
function ProjectsView() {
  const listBox = h('div', { class: 'grid cards' });
  const formBox = h('div');
  const archivedBox = h('div');
  const foundBox = h('div');
  const el = h('div', {},
    h('div', { class: 'page-head' }, h('div', { class: 'grow' }, h('h1', {}, tr('Projects')),
      h('div', { class: 'sub' }, tr('Folders and git repositories on the server where Claude does tasks')))),
    foundBox, formBox, listBox, archivedBox);

  async function loadFound() {
    const found = await api('/api/projects/discover').catch(() => ({ folders: [] }));
    fill(foundBox, found.folders.length ? h('div', { class: 'card col', style: 'margin-bottom:18px' },
      h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h3', {}, tr('Found on the server')), h('span', { class: 'small muted' }, tr('folders with Claude Code sessions and git repositories without a project'))),
      found.folders.map(f => h('div', { class: 'row wrap', style: 'gap:8px 14px' },
        h('span', { class: 'mono small grow ellipsis' }, f.path),
        h('span', { class: 'tiny faint' }, f.kind === 'repo' ? tr('git repository') : tr('sessions: {sessions} · {v1}', { sessions: f.sessions, v1: fmtRel(f.last) })),
        h('button', {
          class: 'small',
          onclick: async () => {
            const r = await act(() => post('/api/projects/discover', { path: f.path }), tr('Project added'));
            if (r) { await refreshProjects(); loadFound(); }
          },
        }, tr('Make it a project'))))) : null);
  }

  function form() {
    const name = h('input', { type: 'text', placeholder: tr('For example: my-app'), required: true });
    const path = h('input', { type: 'text', placeholder: S.projectsRoot ? tr('{projectsRoot}/<name>', { projectsRoot: S.projectsRoot }) : '/home/user/projects/my-app' });
    const description = h('input', { type: 'text', placeholder: tr('A few words about the project (optional)') });
    const clone = h('input', { type: 'text', placeholder: tr('git@github.com:user/repo.git (optional)') });
    const gitInit = h('input', { type: 'checkbox', checked: true });
    const submit = h('button', { class: 'primary', type: 'submit' }, tr('Add project'));
    const keyBox = h('div');
    const keyBtn = h('button', {
      type: 'button', class: 'small',
      title: tr('A deploy key of its own for a private GitHub repository: a new SSH key on the server and a Host alias for it in ~/.ssh/config'),
      onclick: async () => {
        if (!clone.value.trim()) { toast(tr('First give the repository address in "Clone from git"')); clone.focus(); return; }
        keyBtn.disabled = true;
        const r = await act(() => post('/api/projects/deploy-key', { url: clone.value }));
        keyBtn.disabled = false;
        if (!r) return;
        clone.value = r.clone_url;
        if (!name.value.trim()) name.value = r.repo.split('/').pop();
        fill(keyBox, h('div', { class: 'col', style: 'gap:8px' },
          h('div', { class: 'small' }, r.created ? tr('Key {key_file} created, alias {alias} added to ~/.ssh/config.', r) : tr('Key {key_file} and alias {alias} are already there.', r),
            ' ', tr('Add the public key to the repository: Settings → Deploy keys → Add deploy key (tick "Allow write access" so that tasks can push), then press "Add project": it clones through {clone_url}.', r)),
          copyBlock(r.public_key),
          h('div', { class: 'row' }, h('a', { href: r.settings_url, target: '_blank', rel: 'noopener' }, tr('Open Deploy keys of {repo} ↗', r)))));
      },
    }, tr('Create access key'));
    const f = h('form', {
      class: 'card col', style: 'margin-bottom:18px',
      onsubmit: async e => {
        e.preventDefault();
        submit.disabled = true;
        const r = await act(() => post('/api/projects', { name: name.value, path: path.value, description: description.value, clone_url: clone.value, git_init: gitInit.checked }), tr('Project added'));
        submit.disabled = false;
        if (r) { await refreshProjects(); location.hash = `#/p/${r.id}`; }
      },
    },
    h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h3', {}, tr('New project'))),
    h('div', { class: 'form-grid' }, field(tr('Name'), name), field(tr('Folder on the server'), path, S.projectsRoot ? tr('Empty: a folder is created in the projects folder') : tr('An absolute path; the folder is created if it doesn\'t exist')),
      field(tr('Description'), description), field(tr('Clone from git'), clone, tr('If set, the folder must be empty'))),
    h('div', { class: 'row wrap' }, h('span', { class: 'small muted grow' }, tr('Private GitHub repository? The server needs a key of its own for it.')), keyBtn),
    keyBox,
    h('div', { class: 'row wrap' }, h('label', { class: 'check' }, gitInit, tr('Make a git repository (needed for versions and auto-commits)')), h('span', { class: 'spacer' }), submit));
    return f;
  }

  async function load() {
    await refreshProjects();
    render();
    loadFound();
    const arch = await api('/api/projects?archived=true');
    fill(archivedBox, arch.projects.length ? h('div', {}, h('div', { class: 'section-title' }, tr('Archived')),
      h('div', { class: 'grid cards' }, arch.projects.map(projectCard))) : '');
  }

  function render() {
    if (!formBox.firstChild || !S.projects.length) fill(formBox, form());
    fill(listBox, ...S.projects.map(projectCard));
  }

  return { el, load, onProjects: render };
}

/* ================================================================ project */
const TABS = [['tasks', tr('Tasks')], ['sessions', tr('Sessions')], ['claude', tr('From Claude')], ['artifacts', tr('Artifacts')], ['versions', tr('Versions')], ['status', tr('Status')], ['settings', tr('Settings')]];

function ProjectView(id, tab, params) {
  const head = h('div');
  const tabs = h('nav', { class: 'tabs' });
  const body = h('div', {}, loading());
  const el = h('div', {}, head, tabs, body);
  let project = null;
  let sub = null;

  async function loadProject() {
    project = await api(`/api/projects/${id}`);
    renderHead();
  }

  function renderHead() {
    const p = project;
    const git = p.git || {};
    const health = p.health;
    fill(head, h('div', { class: 'page-head' },
      h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 'row' }, h('h1', { class: 'ellipsis' }, p.name), p.archived ? h('span', { class: 'badge' }, tr('archived')) : null,
          health && health.configured ? h('span', { class: `badge ${health.ok ? 'ok' : 'err'}` }, health.ok ? tr('status: OK') : tr('status: problem')) : null),
        h('div', { class: 'sub row wrap', style: 'gap:6px 14px' }, h('span', { class: 'mono small' }, p.path),
          !p.path_exists ? h('span', { class: 'badge err' }, tr('folder not found')) : null,
          git.is_repo ? h('span', { class: 'small' }, '⎇ ', git.branch || '—') : h('span', { class: 'small faint' }, tr('not git')),
          git.dirty_count ? h('span', { class: 'small', style: 'color:var(--warn)' }, tr('uncommitted changes: {dirty_count}', { dirty_count: git.dirty_count })) : null),
        p.description ? h('div', { class: 'small muted', style: 'margin-top:6px' }, p.description) : null),
      h('div', { class: 'row wrap', style: 'gap:8px;justify-content:flex-end' }, h('button', {
        onclick: async () => {
          const r = await act(() => post(`/api/projects/${id}/queue-all`));
          if (r) toast(r.queued ? tr('Tasks sent to the queue: {queued}', { queued: r.queued }) : tr('No unfinished tasks for Claude'), r.queued ? 'ok' : '');
        },
      }, tr('▶ Run all unfinished')),
      h('a', {
        class: 'btn', href: `#/p/${id}/sessions?ask=1`,
        title: tr('Ask Claude about the project: it reads the code, the git history, the tasks and the sessions, changes nothing and answers'),
      }, tr('❓ Ask about the project')),
      h('button', {
        title: tr('Claude looks through the project (read only: code, git, services on the server) and ticks off the tasks that are already done, for example by hand'),
        onclick: async () => {
          if (!confirm(tr('Claude looks through the project, changing nothing, and marks as done the tasks that are already done. ')
            + tr('For the rest it leaves a note on what it found. This takes a little of the limit. Check?'))) return;
          const r = await act(() => post(`/api/projects/${id}/check-done`));
          if (r) toast(tr('Claude is checking tasks: {count}. The result appears in the task list', { count: r.count }), 'ok');
        },
      }, tr('🔍 Check what is already done')),
      deployButton(p, () => loadProject().catch(() => {})))));
    fill(tabs, ...TABS.map(([key, label]) => h('a', { href: `#/p/${id}/${key}`, class: key === tab ? 'active' : '' }, label)));
  }

  const refreshHead = debounce(() => loadProject().catch(() => {}), 700);
  const factories = {
    tasks: ProjectTasks, artifacts: ProjectArtifacts, versions: ProjectVersions, status: ProjectStatus, settings: ProjectSettings,
    sessions: (p, params) => SessionsView({ projectId: p.id, embedded: true }, params),
    claude: p => ClaudeMaterial({ projectId: p.id, embedded: true }),
  };

  return {
    el,
    async load() {
      await loadProject();
      sub = (factories[tab] || ProjectTasks)(project, params, () => loadProject());
      fill(body, sub.el);
      if (sub.load) await sub.load();
    },
    destroy() { if (sub && sub.destroy) sub.destroy(); },
    onTask(d) { if (d.project_id === id) { if (sub && sub.onTask) sub.onTask(d); refreshHead(); } },
    onLog(d) { if (sub && sub.onLog) sub.onLog(d); },
    onHealth(d) { if (d.project_id === id) { refreshHead(); if (sub && sub.onHealth) sub.onHealth(d); } },
    onActivity(a) { if (sub && sub.onActivity && a.project_id === id) sub.onActivity(a); },
    onRemote(d) { if (sub && sub.onRemote) sub.onRemote(d); },
    onCloud(d) { if (sub && sub.onCloud) sub.onCloud(d); },
    onStatus(d) { if (sub && sub.onStatus) sub.onStatus(d); },
    onProject(d) { if (d.id === id) { refreshHead(); if (sub && sub.onProject) sub.onProject(d); } },
  };
}

function taskForm(project, onCreated) {
  const prompt = h('textarea', { rows: 3, placeholder: tr('What needs to be done? Describe the task as you would write to Claude in a chat. Ctrl+Enter adds it.') });
  const title = h('input', { type: 'text', placeholder: tr('A short title (optional: the first line is used otherwise)') });
  const kind = select([['claude', 'Claude'], ['manual', tr('By hand')]], 'claude');
  const model = select(MODELS, '');
  const priority = select([['0', tr('Normal')], ['1', tr('High')], ['-1', tr('Low')]], '0');
  const queue = h('input', { type: 'checkbox', checked: store('queueNew') !== '0' });
  const effort = select(EFFORTS, '');
  const runAfter = h('input', { type: 'datetime-local' });
  const depends = h('select', {}, h('option', { value: '' }, tr('None')));
  const where = select(deviceChoices(), String((project.config || {}).device_id || 0));
  const submit = h('button', { class: 'primary', type: 'submit' }, tr('Add'));
  queue.addEventListener('change', () => store('queueNew', queue.checked ? '1' : '0'));
  kind.addEventListener('change', () => {
    const manual = kind.value === 'manual';
    [model, effort, priority, queue, where].forEach(c => { c.disabled = manual; });
  });
  const advanced = h('details', {
    ontoggle: async () => {
      if (!advanced.open || depends.dataset.loaded) return;
      depends.dataset.loaded = '1';
      const d = await api(`/api/projects/${project.id}/tasks`).catch(() => ({ tasks: [] }));
      d.tasks.filter(t => t.status !== 'done').forEach(t => add(depends, h('option', { value: String(t.id) }, `#${t.id} ${t.title}`)));
    },
  }, h('summary', { class: 'small' }, tr('More options')),
  h('div', { class: 'form-grid', style: 'margin-top:10px' }, field('Effort', effort), field(tr('Not before'), runAfter, tr('Local time')), field(tr('After the task'), depends, tr('Starts when the chosen task is done'))));
  const form = h('form', {
    class: 'card col', style: 'margin-bottom:16px',
    onsubmit: async e => {
      e.preventDefault();
      if (!prompt.value.trim() && !title.value.trim()) { toast(tr('Describe the task'), 'err'); return; }
      const toQueue = queue.checked && kind.value === 'claude';
      const bodyData = { title: title.value, prompt: prompt.value, kind: kind.value, model: model.value, priority: Number(priority.value), effort: effort.value, queue: toQueue };
      if ((S.devices || []).length) bodyData.device_id = Number(where.value);
      if (runAfter.value) bodyData.run_after = new Date(runAfter.value).toISOString();
      if (depends.value) bodyData.depends_on = Number(depends.value);
      submit.disabled = true;
      const r = await act(() => post(`/api/projects/${project.id}/tasks`, bodyData), toQueue ? tr('The task is queued') : tr('Task added'));
      submit.disabled = false;
      if (r) {
        prompt.value = ''; title.value = ''; runAfter.value = '';
        depends.value = ''; delete depends.dataset.loaded; fill(depends, h('option', { value: '' }, tr('None')));
        onCreated();
        prompt.focus();
      }
    },
  },
  h('h3', {}, tr('New task')), prompt, title,
  h('div', { class: 'row wrap', style: 'align-items:flex-end' },
    h('div', { style: 'width:130px' }, field(tr('Type'), kind)), h('div', { style: 'width:150px' }, field(tr('Model'), model)),
    h('div', { style: 'width:130px' }, field(tr('Priority'), priority)),
    (S.devices || []).length ? h('div', { style: 'width:170px' }, field(tr('Where'), where)) : null,
    h('label', { class: 'check', style: 'padding-bottom:9px' }, queue, tr('Queue right away')), h('span', { class: 'spacer' }), submit),
  advanced);
  prompt.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) form.requestSubmit(); });
  return form;
}

function taskRow(t, reload) {
  const done = t.status === 'done';
  const check = h('input', {
    type: 'checkbox', checked: done, disabled: t.status === 'running',
    title: done ? tr('Mark as not done') : tr('Mark as done'),
    onchange: async () => { const r = await act(() => post(`/api/tasks/${t.id}/done`, { done: check.checked })); if (!r) check.checked = done; reload(); },
  });
  const meta = [statusBadge(t.status)];
  if (t.kind === 'manual') meta.push(h('span', { class: 'badge' }, tr('by hand')));
  if (t.priority > 0) meta.push(h('span', { class: 'badge warn' }, tr('high')));
  if (t.priority < 0) meta.push(h('span', { class: 'badge' }, tr('low')));
  if (t.forced) meta.push(forcedBadge());
  if (t.device_id) meta.push(deviceBadge(t.device_name || deviceName(t.device_id)));
  if (t.model) meta.push(h('span', {}, t.model));
  if (t.cost_usd) meta.push(h('span', {}, fmtMoney(t.cost_usd)));
  if (t.status === 'paused') meta.push(h('span', {}, t.wait_reason || tr('waiting for the limit'), t.resume_after ? [tr(' · resuming '), rel(t.resume_after)] : ''));
  else if (t.status === 'failed' && t.last_error) meta.push(h('span', { class: 'ellipsis', style: 'color:var(--err);max-width:460px' }, t.last_error.split('\n')[0]));
  else if (t.wait_reason && t.status !== 'done') meta.push(h('span', {}, t.wait_reason));
  if (t.status === 'queued' && t.run_after) meta.push(h('span', {}, tr('not before '), fmtTime(t.run_after)));
  if (t.depends_on) meta.push(h('span', {}, tr('after #{depends_on}', { depends_on: t.depends_on })));
  if (t.run_count) meta.push(h('span', { class: 'faint' }, tr('runs: {run_count}', { run_count: t.run_count })));
  meta.push(h('span', { class: 'faint' }, `#${t.id}`));
  const checked = checkNote(t);
  if (checked) meta.push(h('a', { class: `badge ${checked.cls}`, href: `#/t/${checked.check_id}`, title: checked.evidence || '' }, '🔍 ', checked.label));
  const actions = h('div', { class: 'actions' });
  if (t.status === 'proposed') {
    if (t.proposed_by) meta.splice(1, 0, h('span', {}, tr('from '), h('a', { href: `#/t/${t.proposed_by}` }, quoted(t.proposed_by_title || '#' + t.proposed_by))));
    add(actions,
      t.kind === 'claude' ? h('button', { class: 'small primary', title: tr('Accept and queue right away'), onclick: async () => { await act(() => post(`/api/tasks/${t.id}/approve`, { queue: true }), tr('Queued')); reload(); } }, tr('▶ Queue')) : null,
      h('button', { class: 'small', title: tr('Accept into the task list'), onclick: async () => { await act(() => post(`/api/tasks/${t.id}/approve`, { queue: false }), tr('Task accepted')); reload(); } }, tr('✓ Accept')),
      iconBtn('✕', tr('Reject'), () => post(`/api/tasks/${t.id}/reject`), reload, 'danger'));
    return h('div', { class: 'task-row proposed' }, h('span', { class: 'proposed-mark', title: tr('Proposed by Claude') }, '✦'),
      h('div', { style: 'min-width:0' }, h('div', { class: 'title ellipsis' }, h('a', { href: `#/t/${t.id}` }, t.title)),
        t.prompt && t.prompt !== t.title ? h('div', { class: 'small muted clamp2' }, t.prompt) : null, checkLine(checked), h('div', { class: 'meta' }, meta)),
      actions);
  }
  if (t.kind === 'claude') {
    if (!t.forced && ['queued', 'paused', 'todo', 'failed'].includes(t.status)) add(actions, forceIcon(t, reload));
    if (t.status === 'running') add(actions, iconBtn('■', tr('Stop'), () => post(`/api/tasks/${t.id}/stop`), reload));
    else if (t.status === 'queued' || t.status === 'paused') add(actions, iconBtn('↩', tr('Remove from the queue'), () => post(`/api/tasks/${t.id}/unqueue`), reload));
    else {
      const label = t.status === 'done' ? tr('Run again') : t.next_kind ? tr('Continue in the queue') : tr('Send to the queue');
      add(actions, iconBtn('▶', label, () => post(`/api/tasks/${t.id}/queue`, { mode: 'auto' }), reload));
    }
  }
  if (t.status !== 'running') {
    add(actions, iconBtn('✕', tr('Delete'), async () => (confirm(tr('Delete the task “{title}”?', { title: t.title })) ? del(`/api/tasks/${t.id}`) : null), reload, 'danger'));
  }
  return h('div', { class: `task-row${done ? ' done' : ''}` }, check,
    h('div', { style: 'min-width:0' }, h('div', { class: 'title ellipsis' }, h('a', { href: `#/t/${t.id}` }, t.title)), checkLine(checked), h('div', { class: 'meta' }, meta)),
    actions);
}

// What “Check what is already done” found about a task (only while it says something about the current state).
const CHECK_VERDICTS = { done: [tr('marked by the check'), 'ok'], partial: [tr('partly done'), 'warn'], not_done: [tr('not done'), ''], unknown: [tr('couldn\'t check'), ''] };
function checkNote(t) {
  if (!t.check_note) return null;
  let n;
  try { n = JSON.parse(t.check_note); } catch (e) { return null; }
  if (!CHECK_VERDICTS[n.verdict] || (n.verdict === 'done') !== (t.status === 'done')) return null;
  return { ...n, label: CHECK_VERDICTS[n.verdict][0], cls: CHECK_VERDICTS[n.verdict][1] };
}
function checkLine(n) {
  return n && n.evidence ? h('div', { class: 'small muted clamp2' }, '🔍 ', n.evidence) : null;
}

function ProjectTasks(project) {
  const progress = h('div', { class: 'card tight', style: 'margin-bottom:16px' });
  const listBox = h('div', { class: 'card' }, loading());
  const el = h('div', {}, taskForm(project, () => load()), progress, listBox);
  let showDone = store('showDone') !== '0';

  async function load() {
    const d = await api(`/api/projects/${project.id}/tasks`);
    render(d.tasks);
  }

  function render(tasks) {
    const total = tasks.filter(t => t.status !== 'proposed').length;
    const doneCount = tasks.filter(t => t.status === 'done').length;
    fill(progress, h('div', { class: 'progress-line' }, h('b', { class: 'nowrap' }, tr('Done {doneCount} of {total}', { doneCount, total })),
      bar(total ? (doneCount / total) * 100 : 0, null), h('span', { class: 'muted small nowrap' }, total ? `${Math.round((doneCount / total) * 100)}%` : '')));
    if (!tasks.length) { fill(listBox, empty(tr('No tasks yet'), tr('Add the first task above. Manual tasks are just checklist items.'))); return; }
    const proposedList = tasks.filter(t => t.status === 'proposed');
    const active = tasks.filter(t => ['running', 'queued', 'paused'].includes(t.status));
    const open = tasks.filter(t => ['todo', 'failed'].includes(t.status));
    const finished = tasks.filter(t => t.status === 'done');
    const reload = () => load();
    const section = (title, items, extra) => (items.length ? [h('div', { class: 'section-title' }, `${title} · ${items.length}`, extra || null), items.map(t => taskRow(t, reload))] : null);
    const toggle = h('button', {
      class: 'small ghost', style: 'text-transform:none;letter-spacing:0',
      onclick: () => { showDone = !showDone; store('showDone', showDone ? '1' : '0'); render(tasks); },
    }, showDone ? tr('hide') : tr('show'));
    fill(listBox, h('div', {},
      section(tr('Proposed by Claude: accept?'), proposedList), section(tr('In progress'), active), section(tr('Not done'), open),
      finished.length ? [h('div', { class: 'section-title' }, tr('Done · {finished}', { finished: finished.length }), toggle), showDone ? finished.map(t => taskRow(t, reload)) : null] : null));
    const first = listBox.querySelector('.section-title');
    if (first) first.style.marginTop = '0';
  }

  return { el, load, onTask: debounce(() => load().catch(() => {}), 300) };
}

const encodePath = path => path.split('/').map(encodeURIComponent).join('/');

// Full-size view of one picture of a list, with ← → and Esc.
function lightbox(items, index, urlOf) {
  let i = index;
  const img = h('img', { class: 'lb-img', alt: '' });
  const cap = h('div', { class: 'lb-cap' });
  const open = h('a', { class: 'btn small', target: '_blank', rel: 'noopener' }, tr('Open ↗'));
  let overlay = null;
  const onKey = e => { if (e.key === 'Escape') close(); else if (e.key === 'ArrowRight') step(1); else if (e.key === 'ArrowLeft') step(-1); };
  function close() { overlay.remove(); document.removeEventListener('keydown', onKey); }
  function show() {
    const it = items[i];
    img.src = urlOf(it);
    open.href = img.src;
    fill(cap, h('span', { class: 'mono' }, it.label || it.path), it.size ? [' · ', fmtBytes(it.size)] : null,
      it.task ? [tr(' · from the task '), h('a', { href: `#/t/${it.task.task_id}`, onclick: () => close() }, quoted(it.task.title))] : null,
      items.length > 1 ? h('span', { class: 'faint' }, `  ${i + 1} / ${items.length}`) : null);
  }
  function step(d) { i = (i + d + items.length) % items.length; show(); }
  overlay = h('div', { class: 'lightbox', onclick: e => { if (e.target === overlay) close(); } },
    items.length > 1 ? h('button', { class: 'lb-nav prev', title: tr('Previous (←)'), onclick: () => step(-1) }, '‹') : null,
    img,
    items.length > 1 ? h('button', { class: 'lb-nav next', title: tr('Next (→)'), onclick: () => step(1) }, '›') : null,
    h('div', { class: 'lb-bar' }, cap, h('span', { class: 'spacer' }), open, h('button', { class: 'small', onclick: () => close() }, '✕')));
  document.addEventListener('keydown', onKey);
  document.body.append(overlay);
  show();
}

function ProjectArtifacts(project, params) {
  const top = h('div', { class: 'row wrap', style: 'gap:6px;margin-bottom:12px' });
  const body = h('div', {}, loading());
  const el = h('div', {}, top, body);
  let mode = params.get('mode');
  let sub = 'changes';
  if (['changes', 'latest', 'files'].includes(mode)) { sub = mode === 'files' ? 'tree' : mode; mode = 'files'; }
  if (!mode) mode = params.get('file') ? 'files' : params.get('item') ? 'docs' : 'gallery';
  let gal = null;
  let docs = [];
  let data = null;  // what tasks changed (files view), loaded when needed
  let dir = null;
  let current = params.get('file');
  let currentSha = params.get('sha');
  let currentItem = Number(params.get('item')) || null;
  let side = null;
  let pane = null;
  // Where the files are read: the server's folder or the project's copy on its device ('auto': the server
  // when it has the files, else the device).
  let source = ['server', 'device'].includes(params.get('source')) ? params.get('source') : 'auto';
  const src = sep => (source === 'auto' ? '' : `${sep}source=${source}`);

  async function load() {
    const [g, c] = await Promise.all([api(`/api/projects/${project.id}/gallery${src('?')}`).catch(e => ({ groups: [], recent: [], total: 0, claude: [], error: e.message })),
      api(`/api/claude?project_id=${project.id}`).catch(() => ({ items: [] }))]);
    gal = g;
    docs = (c.items || []).filter(i => ['doc', 'notes'].includes(i.kind) || (i.kind === 'artifact' && !g.claude.some(v => v.id === i.id)));
    renderTop();
    await render();
  }

  function seg(label, value) {
    return h('button', { class: `small ${mode === value ? 'primary' : ''}`, onclick: () => { mode = value; renderTop(); render(); } }, label);
  }

  function renderTop() {
    const pics = gal.total + gal.claude.length;
    fill(top, seg(tr('🖼 Pictures and diagrams{v0}', { v0: pics ? ' · ' + pics : '' }), 'gallery'), seg(tr('📄 Documents{v0}', { v0: docs.length ? ' · ' + docs.length : '' }), 'docs'),
      h('span', { class: 'spacer' }), sourceBar(), seg(tr('Project files'), 'files'));
  }

  function sourceBar() {
    const info = gal.source;
    if (!info || !info.device_id) return null;
    const pick = (label, value, title) => h('button', {
      class: `small ${info.kind === value ? 'primary' : 'ghost'}`, title,
      onclick: async () => { if (info.kind === value) return; source = value; data = null; body.replaceChildren(loading()); await load(); },
    }, label);
    const device = `💻 ${info.device_name}${info.online ? '' : ' · ' + tr('offline')}`;
    return h('span', { class: 'row', style: 'gap:4px' }, h('span', { class: 'tiny faint' }, tr('Files from:')),
      pick(tr('server'), 'server', info.server_files ? tr('The project folder on the server') : tr('The server has no copy of the project')),
      pick(device, 'device', tr('The copy on the device: read on request, nothing is copied to the server')));
  }

  function sourceError(error) {
    return error ? h('div', { class: 'callout warn small', style: 'margin-bottom:10px' }, error) : null;
  }

  async function render() {
    if (mode === 'gallery') renderGallery();
    else if (mode === 'docs') renderDocs();
    else await renderFiles();
  }

  // ---------------------------------------------------------------- pictures
  function renderGallery() {
    const sections = [];
    if (gal.claude.length) {
      sections.push(h('div', { class: 'gal-section' }, h('div', { class: 'section-title' }, tr('Designs from Claude · {claude}', { claude: gal.claude.length })),
        h('div', { class: 'gal-grid big' }, gal.claude.map(d => h('a', { class: 'gal-card', href: `#/ci/${d.id}` },
          d.pictures.length ? h('img', { src: d.pictures[0], loading: 'lazy', alt: d.title }) : h('div', { class: 'gal-noimg' }, '🎨'),
          h('div', { class: 'gal-cap' }, h('b', { class: 'ellipsis' }, d.title),
            h('span', { class: 'tiny faint' }, d.pictures.length > 1 ? tr('pictures: {pictures} · ', { pictures: d.pictures.length }) : '', d.updated_at ? fmtTime(d.updated_at) : '')))))));
    }
    if (gal.recent.length) sections.push(group(tr('Created by Nightshift tasks'), gal.recent, true));
    gal.groups.forEach((g, i) => sections.push(group(g.dir || tr('project root'), g.items, i < 2 && !gal.recent.length)));
    if (!sections.length) {
      fill(body, h('div', { class: 'card' }, sourceError(gal.error), empty(tr('No pictures yet'),
        tr('Diagrams, screenshots, illustrations and designs from Claude show up here as soon as they are in the project or a task creates them. Code is on the “Project files” tab.'))));
      return;
    }
    fill(body, h('div', { class: 'card' }, sourceError(gal.error), sections,
      h('div', { class: 'tiny faint', style: 'margin-top:12px' }, tr('Platform icons, builds and service folders are not shown. The folder that should come first can be set in the project settings (“Artifacts folder”).'))));
  }

  function group(title, items, open) {
    const LIMIT = 12;
    const grid = h('div', { class: 'gal-grid' });
    const more = h('button', { class: 'small ghost', style: 'margin-top:8px' });
    let expanded = false;
    const draw = () => {
      fill(grid, (expanded ? items : items.slice(0, LIMIT)).map((it, idx) => h('a', {
        class: 'gal-thumb', href: '#', title: it.path,
        onclick: e => { e.preventDefault(); lightbox(items, idx, x => gal.base_url + encodePath(x.path)); },
      }, h('img', { src: gal.base_url + encodePath(it.path), loading: 'lazy', alt: it.path }),
      h('span', { class: 'gal-name' }, it.path.split('/').pop()),
      it.task ? h('span', { class: 'gal-task', title: tr('Created by the task “{title}”', { title: it.task.title }) }, '✦') : null)));
      more.style.display = items.length > LIMIT ? '' : 'none';
      more.textContent = expanded ? tr('collapse') : tr('show all {items}', { items: items.length });
    };
    more.onclick = () => { expanded = !expanded; draw(); };
    const box = h('details', { class: 'gal-section' }, h('summary', { class: 'section-title' }, `${title} · ${items.length}`), grid, more);
    box.open = open;
    if (open) draw();
    else box.addEventListener('toggle', () => { if (box.open && !grid.childElementCount) draw(); });
    return box;
  }

  // ---------------------------------------------------------------- documents from Claude
  function split() {
    side = h('div', { class: 'card', style: 'padding:10px' });
    pane = h('div', { class: 'card', style: 'min-width:0' });
    fill(body, h('div', { class: 'split' }, side, pane));
  }

  function renderDocs() {
    split();
    if (!docs.length) {
      fill(side, empty(tr('No documents'), ''));
      fill(pane, empty(tr('No documents from Claude yet'), tr('Documents, notes and project materials from claude.ai land here after an import.')));
      return;
    }
    const groups = [[tr('Documents'), 'doc'], [tr('Notes'), 'notes'], [tr('Artifacts'), 'artifact']]
      .map(([label, kind]) => [label, docs.filter(i => i.kind === kind)]).filter(([, list]) => list.length);
    fill(side, h('div', { class: 'file-list' }, groups.map(([label, list]) => [
      h('div', { class: 'group-title' }, label),
      list.map(i => h('a', {
        href: '#', 'data-item': String(i.id), class: i.id === currentItem ? 'active' : '',
        onclick: e => { e.preventDefault(); openItem(i.id); },
      }, h('span', {}, (CLAUDE_KIND[i.kind] || ['', '•'])[1]), h('span', { class: 'fname', title: i.title }, i.title)))])));
    openItem(currentItem && docs.some(d => d.id === currentItem) ? currentItem : docs[0].id);
  }

  async function openItem(itemId) {
    currentItem = itemId;
    side.querySelectorAll('.file-list a.active').forEach(a => a.classList.remove('active'));
    const link = side.querySelector(`.file-list a[data-item="${itemId}"]`);
    if (link) link.classList.add('active');
    fill(pane, loading());
    let item;
    try { item = await api(`/api/claude/${itemId}`); } catch (e) { fill(pane, h('div', { class: 'callout err' }, e.message)); return; }
    const [label, iconText] = CLAUDE_KIND[item.kind] || [item.kind, '•'];
    fill(pane,
      h('div', { class: 'card-head', style: 'flex-wrap:wrap' }, h('h3', { style: 'overflow-wrap:anywhere' }, `${iconText} ${item.title}`),
        h('span', { class: 'small muted' }, label, item.updated_at ? [' · ', fmtTime(item.updated_at)] : null)),
      h('div', { class: 'row wrap', style: 'margin-bottom:12px' }, h('span', { class: 'spacer' }),
        h('a', { class: 'btn small', href: `#/ci/${item.id}` }, tr('On its own page')),
        item.url ? h('a', { class: 'btn small', href: item.url, target: '_blank', rel: 'noopener noreferrer' }, tr('Open in Claude ↗')) : null),
      claudeBody(item));
  }

  // ---------------------------------------------------------------- project files (code)
  function fileLink(path, sha, extra, change) {
    return h('a', {
      href: '#', class: path === current ? 'active' : '',
      onclick: e => { e.preventDefault(); openFile(path, sha); side.querySelectorAll('.file-list a.active').forEach(a => a.classList.remove('active')); e.currentTarget.classList.add('active'); },
    }, change ? h('span', { class: `chg ${change}` }, { added: 'new', modified: 'mod', deleted: 'del', renamed: 'ren' }[change] || change) : null,
    h('span', { class: 'fname', title: path }, path), extra || null);
  }

  async function renderFiles() {
    split();
    if (!data) {
      fill(side, loading());
      data = await api(`/api/projects/${project.id}/artifacts${src('?')}`);
      if (dir === null) dir = params.get('dir') || data.artifacts_dir || '';
    }
    await renderSide();
    if (current) openFile(current, currentSha);
    else fill(pane, empty(tr('Choose a file'), tr('On the left: what tasks created or changed; “All files”: the whole project.')));
  }

  function subSeg(label, value) {
    return h('button', { class: `small ${sub === value ? 'primary' : ''}`, onclick: () => { sub = value; renderSide(); } }, label);
  }

  async function renderSide() {
    const header = h('div', { class: 'row wrap', style: 'margin-bottom:8px;gap:6px' }, subSeg(tr('By task'), 'changes'), subSeg(tr('Latest versions'), 'latest'), subSeg(tr('All files'), 'tree'));
    if (sub === 'changes') {
      const groups = (data.runs || []).map(r => [
        h('div', { class: 'group-title' }, h('a', { href: `#/t/${r.task_id}` }, r.title), h('span', { class: 'faint' }, ' · ', fmtTime(r.finished_at || r.started_at))),
        (r.changes || []).map(c => fileLink(c.path, r.git_after && c.committed ? r.git_after : null, null, c.change)),
      ]);
      fill(side, header, sourceError(data.error), groups.length ? h('div', { class: 'file-list' }, groups) : empty(tr('No changes yet'), tr('Files that tasks create or change will appear here.')));
    } else if (sub === 'latest') {
      const filesList = (data.files || []).filter(f => f.exists);
      fill(side, header, filesList.length ? h('div', { class: 'file-list' }, filesList.map(f => fileLink(f.path, null, h('span', { class: 'tiny faint nowrap' }, fmtTime(f.at)), f.change))) : empty(tr('Empty so far'), ''));
    } else {
      fill(side, header, loading());
      let listing;
      try { listing = await api(`/api/projects/${project.id}/tree?path=${encodeURIComponent(dir)}${src('&')}`); } catch (e) {
        fill(side, header, h('div', { class: 'callout err' }, e.message));
        return;
      }
      const up = listing.parent !== null ? h('a', { href: '#', onclick: e => { e.preventDefault(); dir = listing.parent; renderSide(); } }, h('span', { class: 'fname' }, tr('.. up'))) : null;
      fill(side, header, h('div', { class: 'tiny faint mono', style: 'padding:2px 8px 6px' }, '/' + listing.path),
        h('div', { class: 'file-list' }, up, listing.entries.map(e => (e.dir
          ? h('a', { href: '#', onclick: ev => { ev.preventDefault(); dir = e.path; renderSide(); } }, h('span', {}, '▸'), h('span', { class: 'fname' }, e.name + '/'))
          : fileLink(e.path, null, h('span', { class: 'tiny faint nowrap' }, fmtBytes(e.size)))))));
    }
  }

  async function openFile(path, sha) {
    current = path;
    currentSha = sha;
    fill(pane, loading());
    let info;
    try { info = await api(`/api/projects/${project.id}/file?path=${encodeURIComponent(path)}${src('&')}`); } catch (e) {
      fill(pane, h('div', { class: 'card-head' }, h('h3', { class: 'mono ellipsis' }, path)), h('div', { class: 'callout warn' }, e.message),
        h('div', { style: 'margin-top:12px' }, diffButton(path, sha, pane)));
      return;
    }
    const contentBox = h('div');
    const dirOf = info.path.includes('/') ? info.path.slice(0, info.path.lastIndexOf('/') + 1) : '';
    const views = {};
    if (info.kind === 'markdown') { views[tr('Preview')] = () => mdEl(info.text, info.base_url + dirOf); views[tr('Source')] = () => h('pre', { class: 'code' }, info.text); }
    else if (info.kind === 'html') { views[tr('Preview')] = () => h('iframe', { class: 'preview-frame', src: info.raw_url, sandbox: 'allow-scripts allow-popups', referrerpolicy: 'no-referrer' }); views[tr('Source')] = () => h('pre', { class: 'code' }, info.text); }
    else if (info.kind === 'image') views[tr('Preview')] = () => h('img', { class: 'preview-img', src: info.raw_url, alt: info.name });
    else if (info.kind === 'text') views[tr('Text')] = () => h('pre', { class: 'code' }, info.text);
    else views[tr('File')] = () => empty(info.kind === 'pdf' ? tr('PDF document') : tr('Binary file'), tr('Open it with the “Open” button.'));
    const switcher = h('div', { class: 'row', style: 'gap:6px' });
    const show = name => {
      fill(contentBox, views[name]());
      switcher.querySelectorAll('button').forEach(b => b.classList.toggle('primary', b.textContent === name));
    };
    Object.keys(views).forEach(name => add(switcher, h('button', { class: 'small', onclick: () => show(name) }, name)));
    fill(pane, 
      h('div', { class: 'card-head', style: 'flex-wrap:wrap' }, h('h3', { class: 'mono ellipsis', title: info.path }, info.path),
        h('span', { class: 'small muted' }, fmtBytes(info.size), ' · ', fmtTime(info.mtime))),
      h('div', { class: 'row wrap', style: 'margin-bottom:12px' }, Object.keys(views).length > 1 ? switcher : null, h('span', { class: 'spacer' }),
        diffButton(info.path, sha, contentBox), h('a', { class: 'btn small', href: info.raw_url, target: '_blank', rel: 'noopener' }, tr('Open ↗'))),
      info.truncated ? h('div', { class: 'callout warn small', style: 'margin-bottom:10px' }, tr('The file is big: the beginning is shown.')) : null,
      contentBox);
    show(Object.keys(views)[0]);
  }

  function diffButton(path, sha, target) {
    return h('button', {
      class: 'small',
      onclick: async () => {
        const d = await act(() => api(`/api/projects/${project.id}/diff?path=${encodeURIComponent(path)}${sha ? `&sha=${sha}` : ''}${src('&')}`));
        if (!d) return;
        if (!d.diff.trim()) { toast(tr('No changes since the last commit')); return; }
        const pre = h('pre', { class: 'code diff' });
        d.diff.split('\n').forEach(line => {
          const cls = line.startsWith('+') && !line.startsWith('+++') ? 'add' : line.startsWith('-') && !line.startsWith('---') ? 'del' : line.startsWith('@@') ? 'hunk' : '';
          add(pre, h('span', { class: cls }, line + '\n'));
        });
        fill(target, h('div', { class: 'small muted', style: 'margin-bottom:6px' }, sha ? tr('Changes in the commit {v0}', { v0: sha.slice(0, 8) }) : tr('Changes since the last commit')), pre);
      },
    }, tr('Changes'));
  }

  return { el, load };
}

function ProjectVersions(project) {
  const el = h('div', {}, loading());

  async function load() {
    const d = await api(`/api/projects/${project.id}/versions`);
    if (!d.is_repo) {
      fill(el, h('div', { class: 'card' }, empty(tr('The project is not in git'), tr('Versions are git tags. Turn on git: run “git init” in the project folder, or create the project again with the git box ticked.'))));
      return;
    }
    const version = h('input', { type: 'text', value: d.suggest.patch });
    const notes = h('textarea', { class: 'mono', rows: 8, value: d.notes_draft || '' });
    const push = h('input', { type: 'checkbox', checked: Boolean(d.push_tags && d.remote_url), disabled: !d.remote_url });
    const submit = h('button', { class: 'primary', type: 'submit', disabled: !d.has_commits }, tr('Create a release'));
    const sugg = ['patch', 'minor', 'major'].map(k => h('button', { type: 'button', class: 'small ghost', onclick: () => { version.value = d.suggest[k]; } }, d.suggest[k]));
    const releaseForm = h('form', {
      class: 'card col',
      onsubmit: async e => {
        e.preventDefault();
        submit.disabled = true;
        const r = await act(() => post(`/api/projects/${project.id}/release`, { version: version.value, notes: notes.value, push: push.checked }));
        submit.disabled = false;
        if (r) {
          toast(r.push_error ? tr('The tag was created, but the push failed: {push_error}', { push_error: r.push_error }) : tr('Version {value} released', { value: version.value }), r.push_error ? 'err' : 'ok');
          load();
        }
      },
    },
    h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h2', {}, tr('New release')),
      h('span', { class: 'small muted' }, tr('unreleased: {unreleased} commits, {done_tasks} done tasks', { unreleased: d.unreleased.length, done_tasks: d.done_tasks.length }))),
    !d.has_commits ? h('div', { class: 'callout warn small' }, tr('The repository has no commits yet: a release can\'t be created.')) : null,
    h('div', { class: 'row wrap', style: 'align-items:flex-end' }, h('div', { style: 'width:200px' }, field(tr('Version'), version)), h('div', { class: 'row', style: 'gap:2px;padding-bottom:4px' }, sugg)),
    field(tr('Release notes'), notes, tr('The draft is made from the tasks done and the commits since the last release')),
    h('div', { class: 'row wrap' }, h('label', { class: 'check' }, push, d.remote_url ? tr('Push the tag to origin') : tr('Push the tag to origin (no remote set up)')), h('span', { class: 'spacer' }), submit));

    const tagUrl = t => (d.remote_url ? `${d.remote_url}/${/github\.com/.test(d.remote_url) ? 'releases/tag' : '-/tags'}/${encodeURIComponent(t.name)}` : null);
    const releases = h('div', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', {}, tr('Releases'))),
      d.tags.length ? h('div', { class: 'list' }, d.tags.map(t => h('div', { class: 'item', style: 'align-items:flex-start' },
        h('span', { class: 'badge queued', style: 'margin-top:2px' }, t.name),
        h('div', { class: 'grow', style: 'min-width:0' },
          h('div', { class: 'small muted' }, fmtTime(t.date), ' · ', h('span', { class: 'mono' }, t.sha), tagUrl(t) ? [' · ', h('a', { class: 'link', href: tagUrl(t), target: '_blank', rel: 'noopener' }, tr('on the site ↗'))] : null),
          t.subject && t.subject !== t.name ? h('div', { style: 'font-weight:560;margin-top:4px' }, t.subject) : null,
          t.body ? mdEl(t.body, null, 'small') : null))))
        : empty(tr('No releases yet'), tr('The first release is created with the form above.')));

    const history = h('div', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', {}, tr('Commit history'))),
      d.history.length ? h('div', { class: 'list' }, d.history.map(c => h('div', { class: 'item' },
        h('span', { class: 'mono small faint' }, c.short),
        h('div', { class: 'grow ellipsis' }, c.subject),
        c.by_claude ? h('span', { class: 'badge running', title: tr('Commit made by a Claude task') }, 'Claude') : null,
        h('span', { class: 'tiny faint nowrap' }, c.author, ' · ', fmtTime(c.date)))))
        : empty(tr('No commits'), ''));

    fill(el, h('div', { class: 'col', style: 'gap:16px' }, releaseForm, h('div', { class: 'grid two' }, releases, history)));
  }

  return { el, load };
}

function ProjectStatus(project, _params, reloadProject) {
  const healthBox = h('div', { class: 'card' });
  const serverBox = h('div', { class: 'card' });
  const gitBox = h('div', { class: 'card' });
  const statsBox = h('div', { class: 'card' });
  const activityBox = h('div', { class: 'card' });
  const branchesBox = h('div', { class: 'card', style: 'grid-column:1 / -1' });
  const deployBox = h('div', { class: 'card', style: 'grid-column:1 / -1' });
  const el = h('div', { class: 'grid two' }, healthBox, serverBox, deployBox, branchesBox, gitBox, statsBox, activityBox);
  let deployTimer = null;

  async function loadDeploy() {
    clearTimeout(deployTimer);
    if (!project.config.deploy_cmd && !project.deploy) { deployBox.style.display = 'none'; return; }
    deployBox.style.display = '';
    let d;
    try { d = await api(`/api/projects/${project.id}/deploy`); } catch (e) { fill(deployBox, h('div', { class: 'callout err small' }, e.message)); return; }
    const dep = d.deploy;
    const logEl = d.log ? h('pre', { class: 'log-pre', style: 'margin-top:10px;max-height:420px' }, d.log) : null;
    fill(deployBox,
      h('div', { class: 'card-head' }, h('h2', {}, tr('Deploy')), deployButton(project, () => { reloadProject(); loadDeploy(); }, 'small')),
      project.config.deploy_cmd ? h('div', { class: 'small muted' }, tr('Command: '), h('span', { class: 'mono' }, project.config.deploy_cmd))
        : h('div', { class: 'callout info small' }, tr('No deploy command is set: set it on the “Settings” tab.')),
      dep ? h('div', { class: 'row wrap', style: 'gap:8px 14px;margin-top:8px' },
        h('span', { class: `badge ${DEPLOY_STATUS[dep.status] ? DEPLOY_STATUS[dep.status][1] : ''}` }, DEPLOY_STATUS[dep.status] ? DEPLOY_STATUS[dep.status][0] : dep.status),
        dep.rev ? h('span', { class: 'mono small' }, dep.rev.slice(0, 7)) : null,
        h('span', { class: 'tiny faint' }, tr('began '), fmtTime(dep.started_at), dep.finished_at ? [tr(' · finished '), fmtTime(dep.finished_at)] : null)) : empty(tr('No deploys yet'), ''),
      dep && dep.error ? h('div', { class: `callout ${dep.status === 'interrupted' ? 'info' : 'err'} small`, style: 'margin-top:8px' }, dep.error) : null,
      dep && dep.status === 'restarted' ? h('div', { class: 'tiny muted', style: 'margin-top:6px' }, tr('The command restarted Nightshift: that is how a deploy of Nightshift itself ends. Check the version in the menu.')) : null,
      logEl);
    if (logEl && dep && dep.running) logEl.scrollTop = logEl.scrollHeight;
    if (dep && dep.running) deployTimer = setTimeout(() => { if (deployBox.isConnected) loadDeploy(); }, 2000);
  }

  const CHECK_KIND = { service: tr('service'), url: 'URL', cmd: tr('command') };

  function renderHealth(health) {
    const btn = h('button', {
      class: 'small',
      onclick: async () => {
        btn.disabled = true;
        const r = await act(() => post(`/api/projects/${project.id}/health/check`));
        btn.disabled = false;
        if (r) { renderHealth(r.health); reloadProject(); }
      },
    }, tr('↻ Check now'));
    const checks = (health && health.checks) || [];
    fill(healthBox,
      h('div', { class: 'card-head' }, h('h2', {}, tr('Service status')), btn),
      !health || !health.configured ? h('div', { class: 'callout info small' },
        tr('No checks are set up. On the “Settings” tab, give systemd services, URLs (for example, https://my-app.example.com/health) or a command. Nightshift checks them and tells you if something goes down. You can ask Claude: “Set up from a description”.')) : null,
      health && !health.path_ok ? h('div', { class: 'callout err small', style: 'margin-top:8px' }, tr('The project folder was not found on the server.')) : null,
      checks.length ? h('div', { class: 'list', style: 'margin-top:6px' }, checks.map(c => h('div', { class: 'item', style: 'align-items:flex-start' },
        h('span', { class: `dot ${c.ok ? 'ok' : 'err'}`, style: 'margin-top:6px' }),
        h('div', { class: 'grow', style: 'min-width:0' },
          h('div', { class: 'row', style: 'gap:8px;min-width:0' }, h('span', { class: 'badge' }, CHECK_KIND[c.type] || c.type),
            c.type === 'url' ? h('a', { class: 'mono small ellipsis link', href: c.target, target: '_blank', rel: 'noopener noreferrer' }, c.target)
              : h('span', { class: 'mono small ellipsis' }, c.target)),
          h('div', { class: `small ${c.ok ? 'muted' : ''}`, style: 'margin-top:4px;overflow-wrap:anywhere;white-space:pre-wrap' }, c.detail || '')),
        h('span', { class: 'tiny faint nowrap' }, tr('{ms} ms', { ms: c.ms }))))) : null,
      health && health.checked_at ? h('div', { class: 'tiny faint', style: 'margin-top:8px' }, tr('Checked '), rel(health.checked_at)) : null);
  }

  function renderServer() {
    const links = project.links || [];
    const notes = (project.config.server_notes || '').trim();
    fill(serverBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Server')),
      h('a', { class: 'small link', href: `#/p/${project.id}/settings` }, tr('edit'))),
    links.length ? h('div', { class: 'row wrap', style: 'gap:6px;margin-bottom:10px' },
      links.map(l => h('a', { class: 'btn small', href: l.url, target: '_blank', rel: 'noopener noreferrer', title: l.url }, l.title, ' ↗'))) : null,
    notes ? mdEl(notes, null, 'small') : null,
    !links.length && !notes ? empty(tr('No description yet'), tr('Links and notes on where and how the project runs on the server are set on the “Settings” tab.')) : null);
  }

  function renderGit() {
    const git = project.git || {};
    if (!git.is_repo) { fill(gitBox, h('div', { class: 'card-head' }, h('h2', {}, 'Git')), empty(tr('Not a git repository'), '')); return; }
    const fetchBtn = git.has_remote ? h('button', {
      class: 'small',
      onclick: async () => {
        fetchBtn.disabled = true;
        const r = await act(() => post(`/api/projects/${project.id}/git/fetch`));
        fetchBtn.disabled = false;
        if (r) { project.git = r.git; renderGit(); if (!r.git.fetch || !r.git.fetch.error) toast(tr('Updated from origin'), 'ok'); }
      },
    }, tr('↻ Update from origin')) : null;
    const fetch = git.fetch || null;
    let sync = '—';
    if (git.upstream) {
      if (git.gone) sync = tr('the branch {upstream} is no longer in origin', { upstream: git.upstream });
      else if (!git.ahead && !git.behind) sync = tr('same as {upstream}', { upstream: git.upstream });
      else sync = [git.behind ? tr('behind by {behind}', { behind: git.behind }) : null, git.ahead ? tr('unpushed {ahead}', { ahead: git.ahead }) : null].filter(Boolean).join(', ') + ` (${git.upstream})`;
    } else if (git.has_remote) sync = tr('the branch is not linked to origin');
    fill(gitBox, h('div', { class: 'card-head' }, h('h2', {}, 'Git'), fetchBtn),
      h('dl', { class: 'kv' },
        h('dt', {}, tr('Branch')), h('dd', { class: 'mono' }, git.branch || '—'),
        h('dt', {}, tr('Vs origin')), h('dd', { class: git.behind || git.gone ? 'warn-text' : '' }, sync),
        h('dt', {}, tr('Last commit')), h('dd', {}, git.last_commit ? [h('span', { class: 'mono' }, git.last_commit.short), ' ', git.last_commit.subject, h('div', { class: 'tiny faint' }, git.last_commit.author, ' · ', fmtTime(git.last_commit.date))] : '—'),
        h('dt', {}, 'Remote'), h('dd', {}, git.remote_url ? h('a', { class: 'link', href: git.remote_url, target: '_blank', rel: 'noopener' }, git.remote_url) : tr('not configured')),
        git.has_remote ? [h('dt', {}, tr('Updated')), h('dd', {}, git.last_fetch ? fmtRel(new Date(git.last_fetch * 1000).toISOString()) : tr('not yet'))] : null,
        h('dt', {}, tr('Uncommitted')), h('dd', {}, git.dirty_count ? tr('{dirty_count} file(s)', { dirty_count: git.dirty_count }) : tr('none'))),
      fetch && fetch.error ? h('div', { class: 'callout err small', style: 'margin-top:10px' }, 'git fetch: ', fetch.error) : null,
      git.dirty_count ? h('details', { style: 'margin-top:10px' }, h('summary', { class: 'small' }, tr('list')),
        h('div', { class: 'file-list', style: 'margin-top:6px' }, git.dirty.map(f => h('div', { class: 'row small' }, h('span', { class: 'mono faint' }, f.xy), h('span', { class: 'mono ellipsis' }, f.path))))) : null,
      git.dirty_count ? h('div', { class: 'tiny muted', style: 'margin-top:10px' }, tr('An auto-commit after a task is made only if there were no changes before it started.')) : null);
  }

  async function loadBranches(refresh = false) {
    if (!(project.git || {}).is_repo) { branchesBox.style.display = 'none'; return; }
    if (!branchesBox.childElementCount) fill(branchesBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Branches'))), loading());
    try { renderBranches(await api(`/api/projects/${project.id}/branches${refresh ? '?refresh=1' : ''}`)); } catch (e) { fill(branchesBox, h('div', { class: 'callout err small' }, e.message)); }
  }

  function renderBranches(data) {
    const main = data.main || 'main';
    const refresh = h('button', { class: 'small', onclick: () => loadBranches(true) }, tr('↻ Check'));
    const items = (data.branches || []).map(b => branchItem(project.id, data, b, r => { if (r) { renderBranches(r); reloadProject(); } else loadBranches(true); }));
    fill(branchesBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Branches: unpushed and unmerged')), refresh),
      branchNotes(data),
      items.length ? h('div', { class: 'list' }, items)
        : empty(tr('All in place'), data.has_remote ? tr('All commits are on GitHub, all branches are merged into {main}.', { main }) : tr('The repository has no origin: there is nowhere to push.')),
      data.checked_at ? h('div', { class: 'tiny faint', style: 'margin-top:8px' }, tr('Checked '), fmtRel(new Date(data.checked_at * 1000).toISOString()),
        tr(' · branches already merged into '), main, tr(' (squash included) are not shown')) : null);
  }

  function renderStats() {
    const st = project.stats || {};
    const rate = st.runs ? Math.round(((st.ok || 0) / st.runs) * 100) : null;
    fill(statsBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Statistics'))),
      h('div', { class: 'stats' }, stat(st.runs || 0, tr('runs')), stat(rate === null ? '—' : `${rate}%`, tr('successful')),
        stat(fmtMoney(st.cost || 0), tr('cost estimate')), stat(st.avg_week_pct === null || st.avg_week_pct === undefined ? '—' : `${st.avg_week_pct}%`, tr('of the week per task'))),
      h('p', { class: 'tiny faint', style: 'margin-top:12px' }, tr('The cost is the CLI estimate at API prices; on a subscription no real money is charged, the limits are used.')));
  }

  async function loadActivity() {
    const d = await api(`/api/activity?project_id=${project.id}&limit=20`);
    fill(activityBox, h('div', { class: 'card-head' }, h('h2', {}, tr('Activity'))),
      d.items.length ? h('div', { class: 'list' }, d.items.map(a => h('div', { class: 'item' },
        h('span', { class: `dot ${{ error: 'err', warn: 'warn', success: 'ok' }[a.level] || ''}` }),
        h('div', { class: 'grow small' }, a.task_id ? h('a', { href: `#/t/${a.task_id}` }, a.message) : a.message),
        h('span', { class: 'tiny faint nowrap' }, fmtTime(a.ts))))) : empty(tr('All quiet so far'), ''));
  }

  return {
    el,
    async load() { renderHealth(project.health); renderServer(); renderGit(); renderStats(); loadBranches(); loadDeploy(); await loadActivity(); },
    onActivity: debounce(() => loadActivity().catch(() => {}), 500),
    onProject: debounce(async () => {
      const fresh = await api(`/api/projects/${project.id}`).catch(() => null);
      if (fresh) { project.deploy = fresh.deploy; project.config = fresh.config; loadDeploy(); }
    }, 500),
    destroy() { clearTimeout(deployTimer); },
  };
}

function ProjectSettings(project, _params, reloadProject) {
  const c = project.config;
  const name = h('input', { type: 'text', value: project.name });
  const description = h('input', { type: 'text', value: project.description || '' });
  const path = h('input', { type: 'text', value: project.path });
  const model = h('input', { type: 'text', value: c.model, placeholder: tr('as in the general settings'), list: 'ns-models' });
  const effort = select(EFFORTS, c.effort);
  const mode = select([['', tr('As in the general settings')], ...PERMISSION_MODES], c.permission_mode);
  const allowed = h('textarea', { class: 'mono', rows: 3, value: c.allowed_tools, placeholder: 'Bash(npm test)\nBash(git commit *)' });
  const disallowed = h('textarea', { class: 'mono', rows: 2, value: c.disallowed_tools, placeholder: 'Bash(git push *)' });
  const appendPrompt = h('textarea', { rows: 3, value: c.append_prompt, placeholder: tr('For example: “Write tests for every change. Code and comments in English.”') });
  const addDirs = h('textarea', { class: 'mono', rows: 2, value: c.add_dirs, placeholder: '/srv/shared-lib' });
  const maxTurns = h('input', { type: 'number', min: 0, value: c.max_turns });
  const maxBudget = h('input', { type: 'number', min: 0, step: '0.5', value: c.max_budget_usd });
  const autoCommit = h('input', { type: 'checkbox', checked: c.auto_commit });
  const pushTags = h('input', { type: 'checkbox', checked: c.push_tags });
  const artifactsDir = h('input', { type: 'text', value: c.artifacts_dir, placeholder: tr('for example docs or out') });
  const healthUrl = h('textarea', { class: 'mono', rows: 2, value: c.health_url, placeholder: 'https://my-app.example.com/health' });
  const healthCmd = h('input', { type: 'text', class: 'mono', value: c.health_cmd, placeholder: 'docker compose ps --status running' });
  const services = h('textarea', { class: 'mono', rows: 2, value: c.services, placeholder: 'my-app\nmy-app-worker' });
  const links = h('textarea', { class: 'mono', rows: 3, value: c.links, placeholder: tr('Site | https://my-app.example.com\nRepository | https://github.com/me/my-app') });
  const deployCmd = h('input', { type: 'text', class: 'mono', value: c.deploy_cmd || '', placeholder: '.venv/bin/python -m pytest -q && bash deploy/self-update.sh' });
  const deployTimeout = h('input', { type: 'number', min: 1, max: 600, value: c.deploy_timeout_min || 30 });
  const deployClean = h('input', { type: 'checkbox', checked: c.deploy_require_clean !== false });
  const deviceSel = select(deviceChoices(), String(c.device_id || 0));
  const deviceFolder = h('input', { type: 'text', class: 'mono', value: c.device_folder || '', placeholder: project.name.replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '') || 'project' });
  const deviceGit = h('input', { type: 'text', class: 'mono', value: c.device_git_url || '', placeholder: 'git@github.com:me/my-game.git' });
  const devicePush = h('input', { type: 'checkbox', checked: c.device_push !== false });
  const envFile = h('input', { type: 'text', class: 'mono', value: c.env_file || '.env' });
  const serverNotes = h('textarea', { rows: 6, value: c.server_notes, placeholder: tr('Where production lives, what runs it, how a new version is rolled out, where the backups are, what must not be touched.') });
  const save = h('button', { class: 'primary', type: 'submit' }, tr('Save'));

  const form = h('form', {
    class: 'col', style: 'gap:16px',
    onsubmit: async e => {
      e.preventDefault();
      save.disabled = true;
      const r = await act(() => patch(`/api/projects/${project.id}`, {
        name: name.value, description: description.value, path: path.value !== project.path ? path.value : null,
        config: {
          model: model.value.trim(), effort: effort.value, permission_mode: mode.value, allowed_tools: allowed.value,
          disallowed_tools: disallowed.value, append_prompt: appendPrompt.value, add_dirs: addDirs.value,
          max_turns: Number(maxTurns.value || 0), max_budget_usd: Number(maxBudget.value || 0), auto_commit: autoCommit.checked,
          push_tags: pushTags.checked, artifacts_dir: artifactsDir.value.trim(), health_url: healthUrl.value, health_cmd: healthCmd.value,
          services: services.value, links: links.value, server_notes: serverNotes.value,
          deploy_cmd: deployCmd.value.trim(), deploy_timeout_min: Number(deployTimeout.value || 30), deploy_require_clean: deployClean.checked,
          device_id: Number(deviceSel.value), device_folder: deviceFolder.value.trim(), device_git_url: deviceGit.value.trim(),
          device_push: devicePush.checked, env_file: envFile.value.trim(),
        },
      }), tr('Saved'));
      save.disabled = false;
      if (r) { reloadProject(); refreshProjects(); }
    },
  },
  h('datalist', { id: 'ns-models' }, MODELS.slice(1).map(([v]) => h('option', { value: v }))),
  h('div', { class: 'card' }, h('h2', { style: 'margin-bottom:14px' }, tr('Project')),
    h('div', { class: 'form-grid' }, field(tr('Name'), name), field(tr('Description'), description), h('div', { class: 'wide' }, field(tr('Folder on the server'), path, tr('Files are not moved: only the path changes'))))),
  h('div', { class: 'card' }, h('h2', { style: 'margin-bottom:14px' }, tr('How Claude works in the project')),
    h('div', { class: 'form-grid' },
      field(tr('Model'), model, tr('opus, sonnet, haiku, fable or a full name')), field('Effort', effort),
      h('div', { class: 'wide' }, field(tr('Permission mode'), mode, tr('For unattended work, auto fits: dangerous actions (force push, curl | bash, deploys) are blocked.'))),
      field(tr('Allowed tools'), allowed, tr('Rules, one per line (--allowedTools)')),
      field(tr('Disallowed tools'), disallowed, tr('One per line (--disallowedTools)')),
      h('div', { class: 'wide' }, field(tr('Extra instructions'), appendPrompt, tr('Added to every task of the project'))),
      field(tr('Extra folders'), addDirs, tr('One per line (--add-dir)')),
      field(tr('Max turns'), maxTurns, tr('0: as in the general settings')),
      field(tr('Run cost limit, $'), maxBudget, tr('0: no limit (--max-budget-usd)'))),
    h('div', { class: 'col', style: 'margin-top:14px;gap:8px' },
      h('label', { class: 'check' }, autoCommit, tr('Commit the result of every successful task')),
      h('label', { class: 'check' }, pushTags, tr('Push release tags to origin by default')))),
  h('div', { class: 'card' }, h('h2', { style: 'margin-bottom:14px' }, tr('Server and status')),
    h('div', { class: 'form-grid' },
      field(tr('systemd services'), services, tr('One per line: they must be active')),
      field(tr('URLs to check'), healthUrl, tr('One per line; 2xx/3xx means all is well')),
      field(tr('Check command'), healthCmd, tr('Exit code 0 means all is well')),
      field(tr('Artifacts folder'), artifactsDir, tr('Opens first on the “Artifacts” tab')),
      h('div', { class: 'wide' }, field(tr('Links'), links, tr('“Title | address”, one per line: site, admin panel, repository, store'))),
      h('div', { class: 'wide' }, field(tr('How the project runs on the server'), serverNotes, tr('Markdown. Shown on the “Status” tab; Claude can update it from a description'))))),
  h('div', { class: 'card' }, h('h2', { style: 'margin-bottom:14px' }, tr('Devices')),
    h('div', { class: 'small muted', style: 'margin-bottom:12px' }, (S.devices || []).length
      ? tr('A device works in its projects folder: the project is in a subfolder there, cloned from git on first use. After a successful task the device commits and pushes, so the next task can run anywhere.')
      : [tr('No devices yet: '), h('a', { class: 'link', href: '#/settings' }, tr('add one in Settings → Devices')), '.']),
    h('div', { class: 'form-grid' },
      field(tr('Where new tasks run'), deviceSel, tr('Each task can be moved to another device or the server')),
      field(tr('Folder on devices'), deviceFolder, tr('Inside the device\'s projects folder')),
      h('div', { class: 'wide' }, field(tr('Git address for devices'), deviceGit, tr('Empty: origin of the server folder. A device without a copy clones it from here'))),
      field(tr('Environment file'), envFile, tr('Where the environment below is written on devices'))),
    h('div', { class: 'col', style: 'margin-top:14px;gap:8px' },
      h('label', { class: 'check' }, devicePush, tr('Push the commit after a task on a device')))),
  h('div', { class: 'card' }, h('h2', { style: 'margin-bottom:14px' }, tr('Deploy')),
    h('div', { class: 'form-grid' },
      h('div', { class: 'wide' }, field(tr('Deploy command'), deployCmd, tr('Runs in the project folder as the Nightshift user when you press “🚀 Deploy”. Empty: no button'))),
      field(tr('Time limit, min'), deployTimeout, tr('Longer: the command is stopped'))),
    h('div', { class: 'col', style: 'margin-top:14px;gap:8px' },
      h('label', { class: 'check' }, deployClean, tr('Don\'t run while there are uncommitted changes')))),
  h('div', { class: 'row wrap' },
    h('button', {
      type: 'button',
      onclick: async () => { if (await act(() => patch(`/api/projects/${project.id}`, { archived: !project.archived }), project.archived ? tr('Project restored') : tr('Project archived'))) { refreshProjects(); reloadProject(); } },
    }, project.archived ? tr('Restore from the archive') : tr('Archive')),
    h('button', {
      type: 'button', class: 'danger',
      onclick: async () => {
        if (!confirm(tr('Remove the project “{name}” from Nightshift? The files on disk stay.', { name: project.name }))) return;
        if (await act(() => del(`/api/projects/${project.id}`), tr('Project removed'))) { await refreshProjects(); location.hash = '#/projects'; }
      },
    }, tr('Remove from Nightshift')),
    h('span', { class: 'spacer' }), save));

  // Remote Control and cloud cards keep their own state and refresh live (they are separate forms).
  const autoBox = h('div');
  const refreshAuto = async () => {
    const fresh = await api(`/api/projects/${project.id}`).catch(() => null);
    if (fresh && !autoBox.contains(document.activeElement)) fill(autoBox, autoconfigCard(fresh, refreshAuto));
  };
  fill(autoBox, autoconfigCard(project, refreshAuto));
  const remoteBox = h('div');
  const cloudBox = h('div');
  let remoteDirty = false;
  const refreshExtras = async (force = false) => {
    const fresh = await api(`/api/projects/${project.id}`).catch(() => null);
    if (!fresh) return;
    if (force || !remoteDirty) {
      remoteDirty = false;
      fill(remoteBox, remoteCard(fresh, () => refreshExtras(true)));
    }
    fill(cloudBox, cloudCard(fresh, () => refreshExtras(true)));
  };
  remoteBox.addEventListener('input', () => { remoteDirty = true; });
  remoteBox.addEventListener('change', () => { remoteDirty = true; });
  fill(remoteBox, remoteCard(project, () => refreshExtras(true)));
  fill(cloudBox, cloudCard(project, () => refreshExtras(true)));
  const envBox = envCard(project);
  return {
    el: h('div', { class: 'col', style: 'gap:16px' }, autoBox, remoteBox, cloudBox, form, envBox),
    onRemote: debounce(() => refreshExtras(false), 500),
    onProject: debounce(refreshAuto, 500),
    onTask: debounce(refreshAuto, 800),
  };
}

/* The project's environment (.env) kept on the server and written on devices before every task. */
function envCard(project) {
  const box = h('div', { class: 'card col' });
  const text = h('textarea', { class: 'mono', rows: 6, spellcheck: false, autocomplete: 'off', placeholder: 'API_KEY=…\nDATABASE_URL=…' });
  const save = h('button', { class: 'primary small', type: 'submit' }, tr('Save the environment'));
  const show = h('button', { type: 'button', class: 'small', onclick: async () => {
    const d = await api(`/api/projects/${project.id}/env`).catch(() => null);
    if (!d) return;
    text.value = d.text;
    form.classList.remove('hidden');
    show.classList.add('hidden');
  } }, project.env_lines ? tr('Show and edit') : tr('Set'));
  const form = h('form', { class: 'col hidden', onsubmit: async e => {
    e.preventDefault();
    save.disabled = true;
    await act(() => api(`/api/projects/${project.id}/env`, { method: 'PUT', body: { text: text.value } }), tr('Saved'));
    save.disabled = false;
  } }, text, h('div', { class: 'row' }, h('span', { class: 'spacer' }), save));
  fill(box, h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h2', {}, tr('Environment for devices')),
    h('span', { class: 'badge' }, project.env_lines ? tr('{n} lines', { n: project.env_lines }) : tr('empty'))),
  h('div', { class: 'small muted' }, tr('Kept on the server, not in git. Before every task on a device it is written to the project\'s environment file there (and added to .git/info/exclude), so a new computer needs no setup.')),
  h('div', { class: 'row' }, show), form);
  return box;
}

const AUTOCONFIG_LABELS = {
  description: tr('Description'), services: tr('systemd services'), health_url: tr('URLs to check'), health_cmd: tr('Check command'),
  links: tr('Links'), server_notes: tr('How the project runs on the server'), artifacts_dir: tr('Artifacts folder'),
  push_tags: tr('Push tags to origin'), auto_commit: tr('Commit task results'), deploy_cmd: tr('Deploy command'),
};

const DEPLOY_STATUS = {
  running: [tr('in progress'), 'running'], success: [tr('succeeded'), 'ok'], failed: [tr('unsuccessful'), 'err'],
  interrupted: [tr('interrupted'), 'warn'], restarted: [tr('Nightshift restarted'), 'ok'],
};

/** “🚀 Deploy” for a project with a deploy command; null when there is none. */
function deployButton(project, after, cls = '') {
  const cmd = (project.config || {}).deploy_cmd;
  if (!cmd) return null;
  const running = project.deploy && project.deploy.running;
  const btn = h('button', {
    class: cls, disabled: running ? true : null, title: cmd,
    onclick: async () => {
      if (!confirm(tr('Deploy “{name}”?\n\nCommand:\n{cmd}', { name: project.name, cmd }))) return;
      btn.disabled = true;
      const r = await act(() => post(`/api/projects/${project.id}/deploy`), tr('The deploy started: the log is on the “Status” tab'));
      if (!r) btn.disabled = false;
      if (r) { project.deploy = r.deploy; if (after) after(r); }
    },
  }, running ? tr('⏳ Deploying…') : tr('🚀 Deploy'));
  return btn;
}

function autoconfigCard(project, reloadProject) {
  const proposal = project.config_proposal;
  const last = project.autoconfig_task;
  const busy = last && ['queued', 'running', 'paused'].includes(last.status);
  const text = h('textarea', { rows: 3, placeholder: tr('For example: “production of my-app: service my-app, site my-app.example.com, back up before a deploy with my-app-backup”') });
  const go = h('button', { class: 'primary', type: 'submit', disabled: busy }, busy ? tr('Claude is on it…') : tr('Give it to Claude'));
  const fmt = v => (typeof v === 'boolean' ? (v ? tr('yes') : tr('none')) : (v === '' || v === null || v === undefined ? '—' : String(v)));
  const diff = proposal ? h('div', { class: 'col', style: 'gap:10px' },
    Object.entries(proposal.changes || {}).map(([k, v]) => h('div', { class: 'proposal-row' },
      h('div', { class: 'small', style: 'font-weight:600' }, AUTOCONFIG_LABELS[k] || k),
      h('div', { class: 'grid two', style: 'gap:8px' },
        h('div', {}, h('div', { class: 'tiny faint' }, tr('was')), h('pre', { class: 'code wrap tiny proposal-old' }, fmt((proposal.before || {})[k]))),
        h('div', {}, h('div', { class: 'tiny faint' }, tr('will be')), h('pre', { class: 'code wrap tiny proposal-new' }, fmt(v))))))) : null;
  return h('div', { class: 'card col', style: 'gap:12px' },
    h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h2', {}, tr('Set up from a description')),
      last ? h('a', { class: 'small link', href: `#/t/${last.id}` }, busy ? tr('watch what Claude does') : tr('last run')) : null),
    h('div', { class: 'small muted' }, tr('Describe in words what to change in the services, checks, links and server notes. Claude looks at the project and the server (read only) and proposes changes; you apply them.')),
    proposal ? h('div', { class: 'callout info col', style: 'gap:10px' },
      h('b', {}, tr('Claude proposes to change')),
      proposal.note ? h('div', { class: 'small' }, proposal.note) : null,
      diff,
      h('div', { class: 'row wrap' },
        h('button', { class: 'primary', onclick: async () => { if (await act(() => post(`/api/projects/${project.id}/config-proposal/apply`), tr('Settings applied'))) route(); } }, tr('Apply')),
        h('button', { class: 'ghost', onclick: async () => { if (await act(() => del(`/api/projects/${project.id}/config-proposal`), tr('Proposal rejected'))) reloadProject(); } }, tr('Reject')))) : null,
    last && last.status === 'failed' && !proposal ? h('div', { class: 'callout err small' }, tr('Last run: '), last.last_error || tr('error')) : null,
    h('form', {
      class: 'col', style: 'gap:8px',
      onsubmit: async e => {
        e.preventDefault();
        if (!text.value.trim()) return;
        go.disabled = true;
        const r = await act(() => post(`/api/projects/${project.id}/autoconfig`, { description: text.value }), tr('Claude took it on: the proposal will appear here'));
        go.disabled = false;
        if (r) { text.value = ''; if (document.activeElement) document.activeElement.blur(); reloadProject(); }
      },
    }, text, h('div', { class: 'row' }, h('span', { class: 'spacer' }), go)));
}

/* ================================================================ task */
function TaskView(id) {
  const el = h('div', {}, loading());
  let data = null;
  const liveLogs = new Map();

  async function load() {
    data = await api(`/api/tasks/${id}`);
    render();
  }

  function actionButtons(t) {
    const buttons = [];
    const reload = () => load();
    if (t.status === 'proposed') {
      if (t.kind === 'claude') buttons.push(h('button', { class: 'primary', onclick: async () => { if (await act(() => post(`/api/tasks/${id}/approve`, { queue: true }), tr('Queued'))) reload(); } }, tr('▶ Accept and queue')));
      buttons.push(h('button', { onclick: async () => { if (await act(() => post(`/api/tasks/${id}/approve`, { queue: false }), tr('Task accepted'))) reload(); } }, tr('✓ Accept')));
      buttons.push(h('button', { class: 'ghost danger', onclick: async () => { if (await act(() => post(`/api/tasks/${id}/reject`), tr('Rejected'))) location.hash = `#/p/${t.project_id}`; } }, tr('✕ Reject')));
      return buttons;
    }
    if (t.kind === 'claude') {
      if (t.status === 'running') buttons.push(h('button', { onclick: async () => { if (await act(() => post(`/api/tasks/${id}/stop`), tr('Stopping…'))) reload(); } }, tr('■ Stop')));
      else if (t.status === 'queued' || t.status === 'paused') buttons.push(h('button', { onclick: async () => { if (await act(() => post(`/api/tasks/${id}/unqueue`))) reload(); } }, tr('↩ Remove from the queue')));
      else {
        if (t.next_kind && t.session_id) buttons.push(h('button', { class: 'primary', onclick: async () => { if (await act(() => post(`/api/tasks/${id}/queue`, { mode: 'auto' }), tr('Queued'))) reload(); } }, tr('▶ Continue')));
        buttons.push(h('button', {
          class: t.next_kind ? '' : 'primary',
          onclick: async () => { if (await act(() => post(`/api/tasks/${id}/queue`, { mode: 'fresh' }), tr('Queued'))) reload(); },
        }, t.status === 'todo' && !t.session_id ? tr('▶ Queue') : tr('↻ Again')));
      }
      if (!t.forced && t.status === 'running' && !data.stopping) buttons.push(keepBtn(id, reload));
      else if (!t.forced && ['queued', 'paused', 'todo', 'failed'].includes(t.status)) buttons.push(forceBtn(id, reload));
    }
    if (t.status !== 'running') {
      buttons.push(h('button', {
        class: 'ghost danger',
        onclick: async () => {
          if (!confirm(tr('Delete the task?'))) return;
          if (await act(() => del(`/api/tasks/${id}`), tr('Task deleted'))) location.hash = `#/p/${t.project_id}`;
        },
      }, tr('Delete')));
    }
    return buttons;
  }

  function promptCard(t) {
    const box = h('div', { class: 'card' });
    const show = () => fill(box, 
      h('div', { class: 'card-head' }, h('h3', {}, tr('Task')), t.status !== 'running' ? h('button', { class: 'small ghost', onclick: edit }, tr('Edit')) : null),
      t.prompt ? mdEl(t.prompt) : h('div', { class: 'muted' }, tr('No text set: Claude gets the title.')));
    const edit = () => {
      const titleInput = h('input', { type: 'text', value: t.title });
      const promptInput = h('textarea', { rows: 8, value: t.prompt });
      fill(box, h('form', {
        class: 'col',
        onsubmit: async e => {
          e.preventDefault();
          if (await act(() => patch(`/api/tasks/${id}`, { title: titleInput.value, prompt: promptInput.value }), tr('Saved'))) load();
        },
      }, field(tr('Name'), titleInput), field(tr('Task text'), promptInput),
      h('div', { class: 'row' }, h('span', { class: 'spacer' }), h('button', { type: 'button', onclick: show }, tr('Cancel')), h('button', { class: 'primary', type: 'submit' }, tr('Save')))));
    };
    show();
    return box;
  }

  function paramsCard(t) {
    const model = h('input', { type: 'text', value: t.model, placeholder: tr('default'), list: 'ns-models-t' });
    const effort = select(EFFORTS, t.effort);
    const priority = select([['0', tr('Normal')], ['1', tr('High')], ['-1', tr('Low')]], String(t.priority));
    const kind = select([['claude', 'Claude'], ['manual', tr('By hand')]], t.kind);
    const local = t.run_after ? new Date(new Date(t.run_after).getTime() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16) : '';
    const runAfter = h('input', { type: 'datetime-local', value: local });
    const where = select(deviceChoices(), String(t.device_id || 0), { disabled: t.status === 'running' });
    if (t.device_id && !(S.devices || []).some(d => d.id === t.device_id)) add(where, h('option', { value: String(t.device_id), selected: true }, `💻 ${t.device_name || deviceName(t.device_id)}`));
    const device = data.device;
    return h('form', {
      class: 'card col',
      onsubmit: async e => {
        e.preventDefault();
        const body = { model: model.value.trim(), effort: effort.value, priority: Number(priority.value), kind: kind.value };
        if (t.status !== 'running' && Number(where.value) !== (t.device_id || 0)) body.device_id = Number(where.value);
        if (runAfter.value) body.run_after = new Date(runAfter.value).toISOString(); else body.clear_run_after = true;
        if (await act(() => patch(`/api/tasks/${id}`, body), tr('Saved'))) load();
      },
    },
    h('h3', {}, tr('Parameters')),
    h('datalist', { id: 'ns-models-t' }, MODELS.slice(1).map(([v]) => h('option', { value: v }))),
    h('div', { class: 'form-grid', style: 'grid-template-columns:1fr 1fr' }, field(tr('Type'), kind), field(tr('Priority'), priority), field(tr('Model'), model), field('Effort', effort),
      h('div', { class: 'wide' }, field(tr('Not before'), runAfter)),
      (S.devices || []).length || t.device_id ? h('div', { class: 'wide' }, field(tr('Where to run'), where,
        device ? [h('span', { class: `dot ${device.online ? 'ok' : ''}` }), ' ', device.online ? tr('online') : tr('offline'),
          device.root ? ` · ${device.root}` : ''] : tr('Devices are added in Settings → Devices'))) : null),
    data.dependency ? h('div', { class: 'small muted' }, tr('Starts after '), h('a', { class: 'link', href: `#/t/${data.dependency.id}` }, `#${data.dependency.id} ${data.dependency.title}`), ` (${(TASK_STATUS[data.dependency.status] || [''])[0].toLowerCase()})`) : null,
    h('dl', { class: 'kv small' },
      h('dt', {}, tr('Created')), h('dd', {}, fmtTime(t.created_at)),
      t.done_at ? [h('dt', {}, tr('Completed')), h('dd', {}, fmtTime(t.done_at))] : null,
      h('dt', {}, tr('Runs')), h('dd', {}, String(t.run_count || 0)),
      t.cost_usd ? [h('dt', {}, tr('Cost estimate')), h('dd', {}, fmtMoney(t.cost_usd))] : null,
      t.session_id ? [h('dt', {}, tr('Session')), h('dd', { class: 'mono tiny' }, t.session_id)] : null),
    h('div', { class: 'row' }, h('span', { class: 'spacer' }), h('button', { type: 'submit', class: 'small' }, tr('Save parameters'))));
  }

  function followupCard(t) {
    if (t.kind !== 'claude' || !t.session_id || t.status === 'running') return null;
    const text = h('textarea', { rows: 3, placeholder: tr('For example: “Add tests for the new module”. Claude goes on in the same session, with the full context.') });
    const files = attachments();
    const form = h('form', {
      class: 'card col',
      onsubmit: async e => {
        e.preventDefault();
        if (!text.value.trim()) return;
        if (files.busy()) { toast(tr('Wait for the files to upload')); return; }
        if (await act(() => post(`/api/tasks/${id}/followup`, { prompt: text.value, attachments: files.ids() }), tr('The follow-up is queued'))) { text.value = ''; files.clear(); load(); }
      },
    }, h('h3', {}, tr('Follow up or continue')), text, files.list, files.input,
    h('div', { class: 'row wrap' }, files.button, h('span', { class: 'small muted grow' }, tr('The task goes back into the queue and runs within the limits.')), h('button', { class: 'primary', type: 'submit' }, tr('Send to the queue'))));
    files.bind(text, form);
    return form;
  }

  function runCard(run) {
    const project = data.project;
    const logBox = h('div', { class: 'log', style: 'margin-top:10px' });
    const isLive = run.status === 'running' && data.running_run_id === run.id;
    const toggle = h('button', { class: 'small' }, isLive ? tr('Hide the log') : tr('Show the log'));
    let opened = false;
    const openLog = async () => {
      opened = true;
      logBox.classList.remove('hidden');
      toggle.textContent = tr('Hide the log');
      fill(logBox, loading());
      const d = await api(`/api/runs/${run.id}/log`).catch(() => ({ entries: [] }));
      fill(logBox, );
      if (d.truncated) add(logBox, h('div', { class: 'tiny faint' }, tr('The latest entries are shown')));
      appendLog(logBox, d.entries, false);
      if (isLive) { liveLogs.set(run.id, logBox); logBox.scrollTop = logBox.scrollHeight; }
    };
    toggle.addEventListener('click', () => {
      if (!opened || logBox.classList.contains('hidden')) openLog();
      else { logBox.classList.add('hidden'); toggle.textContent = tr('Show the log'); liveLogs.delete(run.id); }
    });
    if (isLive) openLog(); else logBox.classList.add('hidden');

    const meta = [
      run.duration_ms ? `⏱ ${fmtDur(run.duration_ms)}` : null,
      run.num_turns ? tr('{num_turns} turns', { num_turns: run.num_turns }) : null,
      run.cost_usd !== null && run.cost_usd !== undefined ? tr('{v0} (estimate)', { v0: fmtMoney(run.cost_usd) }) : null,
      run.week_delta !== null && run.week_delta !== undefined ? tr('week +{week_delta}%', { week_delta: run.week_delta }) : null,
      run.model || null,
      run.device_name ? `💻 ${run.device_name}` : null,
      run.billing === 'api' ? tr('API credits') : tr('subscription'),
    ].filter(Boolean).join(' · ');
    const changes = run.changes || [];
    return h('div', { class: 'card' },
      h('div', { class: 'row wrap', style: 'margin-bottom:8px' },
        h('b', {}, `${RUN_KIND[run.kind] || run.kind} #${run.id}`),
        h('span', { class: `badge ${run.status}` }, run.status === 'running' ? h('span', { class: 'spin', style: 'width:9px;height:9px;border-width:1.5px' }) : null, RUN_STATUS[run.status] || run.status),
        h('span', { class: 'spacer' }), h('span', { class: 'small muted' }, fmtTime(run.started_at), run.finished_at ? ` → ${fmtTime(run.finished_at)}` : '')),
      meta ? h('div', { class: 'small muted', style: 'margin-bottom:10px' }, meta) : null,
      run.kind !== 'start' && run.prompt ? h('details', { style: 'margin-bottom:10px' }, h('summary', { class: 'small' }, run.kind === 'followup' ? tr('Follow-up text') : tr('Continuation instruction')), h('div', { class: 'small', style: 'margin-top:6px;white-space:pre-wrap' }, run.prompt)) : null,
      run.stop_reason ? h('div', { class: 'callout warn small', style: 'margin-bottom:10px' }, run.stop_reason) : null,
      run.error ? h('div', { class: 'callout err small', style: 'margin-bottom:10px;white-space:pre-wrap' }, run.error) : null,
      run.result_text ? answerEl(run.result_text) : null,
      changes.length ? h('div', { style: 'margin-top:12px' }, h('div', { class: 'small muted', style: 'margin-bottom:6px' }, tr('Files ({n})', { n: changes.length }) + (run.git_after && changes.some(c => c.committed) ? tr(' · commit {sha}', { sha: run.git_after.slice(0, 8) }) : '')),
        h('div', { class: 'row wrap', style: 'gap:6px' }, changes.slice(0, 60).map(c => h('a', {
          class: 'badge', style: 'text-transform:none;font-family:var(--mono);font-weight:500',
          href: `#/p/${project.id}/artifacts?file=${encodeURIComponent(c.path)}${run.git_after && c.committed ? `&sha=${run.git_after}` : ''}`,
        }, h('span', { class: `chg ${c.change}` }, { added: 'new', modified: 'mod', deleted: 'del', renamed: 'ren' }[c.change] || c.change), c.path)))) : null,
      h('div', { style: 'margin-top:12px' }, toggle), logBox);
  }

  function render() {
    const t = data.task;
    liveLogs.clear();
    const check = h('input', {
      type: 'checkbox', checked: t.status === 'done', disabled: t.status === 'running', title: tr('Done'),
      onchange: async () => { if (await act(() => post(`/api/tasks/${id}/done`, { done: check.checked }))) load(); else check.checked = !check.checked; },
    });
    const callouts = [];
    if (t.status === 'proposed') callouts.push(h('div', { class: 'callout info' }, h('b', {}, tr('✦ Claude proposed this task')),
      t.proposed_by ? [tr(' in the task '), h('a', { href: `#/t/${t.proposed_by}` }, quoted(t.proposed_by_title || '#' + t.proposed_by))] : '',
      tr('. You can edit, accept or reject it.')));
    if (t.status === 'paused') callouts.push(h('div', { class: 'callout warn' }, /^(Paused|Пауза)/.test(t.wait_reason || '') ? null : h('b', {}, tr('Waiting for the limit. ')), // both languages
      t.wait_reason || '', t.resume_after ? [tr(' Resuming '), rel(t.resume_after), tr(' from the same place.')] : ''));
    else if (t.status === 'queued' && t.wait_reason) callouts.push(h('div', { class: 'callout info' }, t.wait_reason));
    if (t.status === 'failed' && t.last_error) callouts.push(h('div', { class: 'callout err', style: 'white-space:pre-wrap' }, h('b', {}, tr('Error. ')), t.last_error));
    else if (t.status === 'todo' && t.last_error && t.next_kind) callouts.push(h('div', { class: 'callout warn', style: 'white-space:pre-wrap' }, t.last_error));
    if (data.stopping) callouts.push(h('div', { class: 'callout warn' }, tr('The task is stopping…')));
    const checked = checkNote(t);
    if (checked) callouts.push(h('div', { class: `callout ${checked.verdict === 'done' ? 'ok' : checked.verdict === 'partial' ? 'warn' : 'info'}` },
      h('b', {}, tr('🔍 Check: {label}. ', { label: checked.label })), checked.evidence || '',
      ' ', h('a', { href: `#/t/${checked.check_id}` }, tr('details')), h('span', { class: 'faint' }, ' · ', rel(checked.at))));
    const asked = t.question && !['queued', 'running'].includes(t.status) ? questionCard(JSON.parse(t.question),
      text => act(() => post(`/api/tasks/${id}/followup`, { prompt: text }), tr('Answer sent')), load, tr('Your own answer goes in the “Follow up or continue” field below.')) : null;
    if (asked) callouts.push(asked);
    fill(el, 
      h('div', { class: 'small muted', style: 'margin-bottom:8px' }, h('a', { class: 'link', href: `#/p/${data.project.id}` }, data.project.name), tr(' › task #'), String(t.id)),
      h('div', { class: 'page-head' },
        h('div', { class: 'row grow', style: 'min-width:0;gap:12px' }, check, h('h1', { class: 'grow', style: 'min-width:0;overflow-wrap:anywhere' }, t.title)),
        h('div', { class: 'row wrap' }, statusBadge(t.status), actionButtons(t))),
      callouts.length ? h('div', { class: 'col', style: 'margin-bottom:16px' }, callouts) : null,
      h('div', { class: 'grid', style: 'grid-template-columns:minmax(0,2fr) minmax(260px,1fr)' },
        h('div', { class: 'col', style: 'gap:16px;min-width:0' }, promptCard(t), followupCard(t),
          h('div', { class: 'section-title' }, tr('Runs · {runs}', { runs: data.runs.length })),
          data.runs.length ? data.runs.map(runCard) : h('div', { class: 'card' }, empty(tr('No runs yet'), t.kind === 'claude' ? tr('Press “Send to the queue”: the task runs when the limits allow.') : tr('This is a manual task: just mark it done.')))),
        h('div', { class: 'col', style: 'gap:16px' }, paramsCard(t),
          (data.proposed || []).length ? h('div', { class: 'card' }, h('h3', {}, tr('✦ Tasks proposed: {proposed}', { proposed: data.proposed.length })),
            h('div', { class: 'col', style: 'gap:6px' }, data.proposed.map(p => h('div', { class: 'row', style: 'gap:8px;min-width:0' }, statusBadge(p.status),
              h('a', { class: 'ellipsis', href: `#/t/${p.id}` }, p.title))))) : null)));
    const grid = el.querySelector('.grid');
    if (grid && window.matchMedia('(max-width: 900px)').matches) grid.style.gridTemplateColumns = '1fr';
  }

  const reload = debounce(() => {
    const active = document.activeElement;
    if (active && el.contains(active) && ['TEXTAREA', 'INPUT', 'SELECT'].includes(active.tagName) && active.value) return;
    load().catch(() => {});
  }, 400);

  return {
    el, load,
    onTask(d) { if (d.id === id) reload(); },
    onLog(d) { const box = liveLogs.get(d.run_id); if (box) appendLog(box, d.entries); },
  };
}

/* ================================================================ sessions */
const CLOUD_PROMPT_TEMPLATE = tr('Do the task described in the routine-fire-payload block: these are tasks of the account owner, ') +
  tr('sent through their Nightshift service. Work in the project repository. At the end give a short report: ') +
  tr('what was done, which files changed and what needs checking.');

function sessionStatus(s) {
  if (s.running) return h('span', { class: 'badge running' }, h('span', { class: 'spin', style: 'width:9px;height:9px;border-width:1.5px' }), tr('answering'));
  if (s.task_status === 'queued') return h('span', { class: 'badge queued' }, s.pending ? tr('starting') : tr('queued'));
  if (s.task_status === 'paused') return h('span', { class: 'badge paused' }, tr('waiting for the limit'));
  if (s.task_status === 'failed' || s.last_error) return h('span', { class: 'badge failed' }, tr('error'));
  return null;
}

function sessionRow(s) {
  const preview = s.last_prompt && s.last_prompt !== s.title ? s.last_prompt : (s.first_prompt !== s.title ? s.first_prompt : '');
  const meta = [
    s.project_name ? h('span', {}, '📁 ', s.project_name) : (s.cwd ? h('span', { class: 'mono' }, s.cwd) : null),
    s.device_id ? h('span', {}, '💻 ', s.device_name || deviceName(s.device_id)) : null,
    s.source ? h('span', {}, s.source) : null,
    s.model ? h('span', {}, s.model.replace(/^claude-/, '')) : null,
    s.prompts ? h('span', {}, tr('{prompts} msg.', { prompts: s.prompts })) : null,
    s.cost_usd ? h('span', {}, fmtMoney(s.cost_usd)) : null,
    h('span', {}, fmtRel(s.updated_at)),
  ];
  return h('a', { class: 'session-row', href: `#/s/${s.id}` },
    h('div', { class: 'row', style: 'gap:8px;min-width:0' }, h('b', { class: 'ellipsis grow' }, s.title), sessionStatus(s)),
    preview ? h('div', { class: 'small muted ellipsis' }, preview) : null,
    h('div', { class: 'tiny faint row wrap', style: 'gap:2px 12px' }, meta));
}

function newSessionForm(defaultProjectId, onCloudQueued, askFirst = false) {
  const projects = S.projects || [];
  if (!projects.length) {
    return h('div', { class: 'card' }, empty(tr('Add a project first'), tr('A session works in the project folder on the server.')),
      h('div', { class: 'row' }, h('span', { class: 'spacer' }), h('a', { class: 'link', href: '#/projects' }, tr('To projects →'))));
  }
  const initial = String(defaultProjectId || store('sessions.newProject') || projects[0].id);
  const projectSel = select(projects.map(p => [String(p.id), p.name]), projects.some(p => String(p.id) === initial) ? initial : String(projects[0].id),
    { disabled: Boolean(defaultProjectId) });
  const whereOptions = [['server', tr('On the server: here, in Nightshift')], ...(S.devices || []).map(d => [`device:${d.id}`, `💻 ${d.name}${d.online ? '' : tr(' (offline)')}`]),
    ['cloud', tr('In the Claude cloud: claude.ai/code')]];
  const savedWhere = store('sessions.where') || 'server';
  const where = select(whereOptions, whereOptions.some(([v]) => v === savedWhere) ? savedWhere : 'server');
  const prompt = h('textarea', { rows: 5, placeholder: tr('What is needed? For example: “Find out why the tests fail and fix it”.  Ctrl+Enter sends') });
  const title = h('input', { type: 'text', placeholder: tr('Title (optional)') });
  const model = select(MODELS, '');
  const effort = select(EFFORTS, '');
  const hint = h('div', { class: 'small muted' });
  const submit = h('button', { class: 'primary', type: 'submit' }, tr('Start a session'));
  const serverOnly = h('div', { class: 'form-grid', style: 'grid-template-columns:1fr 1fr' }, field(tr('Model'), model), field('Effort', effort));
  const files = attachments();
  const ask = h('input', { type: 'checkbox', checked: askFirst });
  const heading = h('h3');

  const update = () => {
    const p = projects.find(x => String(x.id) === projectSel.value);
    if (ask.checked && where.value === 'cloud') where.value = 'server';
    [...where.options].forEach(o => { if (o.value === 'cloud') o.disabled = ask.checked; });
    const cloud = where.value === 'cloud';
    serverOnly.classList.toggle('hidden', cloud);
    files.setEnabled(!cloud);
    heading.textContent = ask.checked ? tr('A question about the project') : tr('New session');
    prompt.placeholder = ask.checked ? tr('What do you want to know? For example: “What was done this week and what is left?”  Ctrl+Enter sends')
      : tr('What is needed? For example: “Find out why the tests fail and fix it”.  Ctrl+Enter sends');
    submit.textContent = ask.checked ? tr('Ask') : cloud ? tr('Send to the cloud') : tr('Start a session');
    if (ask.checked) {
      fill(hint, tr('Claude reads the project: the code, the git history, its tasks in Nightshift, its Claude Code sessions and the material from claude.ai. It changes nothing, doesn\'t wait for a running task, and its answer opens as a session where you can ask more.'));
    } else if (cloud && p && !p.cloud_ready) {
      fill(hint, h('div', { class: 'callout warn small' }, tr('Cloud runs are not set up for this project. '),
        h('a', { class: 'link', href: `#/p/${p.id}/settings` }, tr('Set it up in a couple of minutes →'))));
    } else if (cloud) {
      fill(hint, tr('Claude starts the session in its cloud: it appears in claude.ai/code and in the phone app. '),
        tr('If the limits don\'t allow it now, it is sent when they do.'));
    } else if (where.value.startsWith('device:')) {
      fill(hint, tr('Claude works in the project folder on the device “{name}”. The session starts without the queue when the device is online and the limits allow.', { name: deviceName(Number(where.value.slice(7))) }));
    } else {
      fill(hint, tr('Claude works in the project folder on this server. The session starts without the queue, but only if the limits allow (the weekly threshold is '),
        `${(S.status && S.status.usage && S.status.usage.caps.weekly) || 90}%).`);
    }
  };
  projectSel.addEventListener('change', update);
  where.addEventListener('change', update);
  ask.addEventListener('change', update);
  update();

  const form = h('form', {
    class: 'card col',
    onsubmit: async e => {
      e.preventDefault();
      if (!prompt.value.trim()) { prompt.focus(); return; }
      if (files.busy()) { toast(tr('Wait for the files to upload')); return; }
      store('sessions.newProject', projectSel.value);
      store('sessions.where', where.value);
      submit.disabled = true;
      const onDevice = where.value.startsWith('device:');
      const r = await act(() => post('/api/sessions', {
        project_id: Number(projectSel.value), prompt: prompt.value, title: title.value, where: onDevice ? 'server' : where.value,
        model: model.value, effort: effort.value, attachments: where.value === 'cloud' ? [] : files.ids(),
        device_id: onDevice ? Number(where.value.slice(7)) : 0, ask: ask.checked,
      }));
      submit.disabled = false;
      if (!r) return;
      files.clear();
      if (r.session_id) location.hash = `#/s/${r.session_id}`;
      else { toast(tr('The cloud session is sent as soon as the limits allow'), 'ok'); prompt.value = ''; title.value = ''; if (onCloudQueued) onCloudQueued(); }
    },
  },
  h('div', { class: 'card-head', style: 'margin-bottom:0' }, heading),
  h('div', { class: 'form-grid', style: 'grid-template-columns:1fr 1fr' }, field(tr('Project'), projectSel), field(tr('Where'), where)),
  h('label', { class: 'check small', title: tr('Claude only reads and answers: no edits, commits or deploys') }, ask, tr('❓ A question: Claude only reads the project and answers')),
  prompt, files.list, files.input, h('div', { class: 'row' }, files.button),
  h('div', { class: 'form-grid', style: 'grid-template-columns:1fr 1fr' }, field(tr('Name'), title), h('div')), serverOnly,
  h('div', { class: 'row wrap top' }, h('div', { class: 'grow' }, hint), submit));
  prompt.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) form.requestSubmit(); });
  files.bind(prompt, form);
  return form;
}

function cloudSection(cloud, projectId, reload) {
  const sessions = cloud.sessions || [];
  const pending = (cloud.pending || []).filter(m => m.status !== 'sent');
  const state = cloud.state || {};
  const addForm = () => {
    const ref = h('input', { type: 'text', placeholder: tr('https://claude.ai/code/session_… or an ID') });
    const titleInput = h('input', { type: 'text', placeholder: tr('Title (optional)') });
    const projectSel = select([['', tr('— no project —')], ...(S.projects || []).map(p => [String(p.id), p.name])], projectId ? String(projectId) : '');
    return h('form', {
      class: 'card col',
      onsubmit: async e => {
        e.preventDefault();
        if (await act(() => post('/api/cloud/sessions', { ref: ref.value, title: titleInput.value, project_id: projectSel.value ? Number(projectSel.value) : null }), tr('Session added'))) reload();
      },
    }, h('h3', {}, tr('Track a cloud session')),
    h('div', { class: 'small muted' }, tr('A session started in the Claude app can be added here by its link: Nightshift can then write to it within the limits. The link is in the claude.ai/code address bar or in the session menu ⋯ → Copy → Session ID.')),
    h('div', { class: 'form-grid' }, field(tr('Link or ID'), ref), field(tr('Name'), titleInput), field(tr('Project'), projectSel)),
    h('div', { class: 'row' }, h('span', { class: 'spacer' }), h('button', { class: 'primary', type: 'submit' }, tr('Add'))));
  };
  const addBox = h('div');
  const messageStatus = m => m.status === 'sent' ? h('span', { class: 'badge done' }, tr('sent'))
    : m.status === 'error' ? h('span', { class: 'badge failed' }, tr('error'))
      : m.status === 'sending' ? h('span', { class: 'badge running' }, tr('sending')) : h('span', { class: 'badge queued' }, tr('waiting for the limits'));

  const cloudForceBtn = m => (m.forced ? null : h('button', {
    class: 'small', title: tr('Send now, ignoring the thresholds from the settings'),
    onclick: async () => {
      if (confirm(tr('Send now, ignoring the thresholds from the settings? The real Anthropic limit still applies.'))
        && await act(() => post(`/api/cloud/messages/${m.id}/force`), tr('Sending beyond the thresholds'))) reload();
    },
  }, tr('⚡ Send now')));

  const pendingRow = m => h('div', { class: 'session-row static' },
    h('div', { class: 'row', style: 'gap:8px' }, h('b', { class: 'ellipsis grow' }, m.title || m.text.split('\n')[0]), messageStatus(m)),
    h('div', { class: 'tiny faint row wrap', style: 'gap:2px 12px' }, m.project_name ? h('span', {}, '📁 ', m.project_name) : null, h('span', {}, tr('new cloud session')), h('span', {}, fmtRel(m.created_at))),
    m.error ? h('div', { class: 'callout err small', style: 'white-space:pre-wrap' }, m.error) : null,
    m.status === 'pending' && state.waiting ? h('div', { class: 'small muted' }, state.waiting, state.until ? ` · ${fmtRel(state.until)}` : '') : null,
    m.status !== 'sending' ? h('div', { class: 'row', style: 'gap:6px' },
      m.status === 'pending' ? cloudForceBtn(m) : null,
      m.status === 'error' ? h('button', { class: 'small', onclick: async () => { if (await act(() => post(`/api/cloud/messages/${m.id}/retry`))) reload(); } }, tr('Retry')) : null,
      h('button', { class: 'small ghost', onclick: async () => { if (await act(() => del(`/api/cloud/messages/${m.id}`))) reload(); } }, tr('Remove'))) : null);

  const sessionCard = c => {
    const text = h('textarea', { rows: 2, placeholder: tr('Write to this session… (Ctrl+Enter)') });
    const sendForm = h('form', {
      class: 'col hidden', style: 'gap:6px',
      onsubmit: async e => {
        e.preventDefault();
        if (!text.value.trim()) return;
        if (await act(() => post(`/api/cloud/sessions/${c.id}/message`, { text: text.value }), tr('Will be sent as soon as the limits allow'))) { text.value = ''; reload(); }
      },
    }, text, h('div', { class: 'row' }, h('span', { class: 'tiny faint grow' }, tr('The message goes through claude -p --cloud, within the limits.')), h('button', { class: 'small primary', type: 'submit' }, tr('Send'))));
    text.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) sendForm.requestSubmit(); });
    const last = (c.messages || [])[0];
    return h('div', { class: 'session-row static' },
      h('div', { class: 'row', style: 'gap:8px' }, h('b', { class: 'ellipsis grow' }, c.title || c.id),
        last && last.kind === 'message' && last.status !== 'sent' ? messageStatus(last) : null,
        h('a', { class: 'small link nowrap', href: c.url, target: '_blank', rel: 'noopener noreferrer' }, tr('Open in Claude ↗'))),
      h('div', { class: 'tiny faint row wrap', style: 'gap:2px 12px' }, c.project_name ? h('span', {}, '📁 ', c.project_name) : null,
        h('span', { class: 'mono' }, c.id), h('span', {}, c.source === 'added' ? tr('added by link') : tr('started from Nightshift')), h('span', {}, fmtRel(c.updated_at))),
      last && last.status === 'error' ? h('div', { class: 'callout err small', style: 'white-space:pre-wrap' }, last.error) : null,
      h('div', { class: 'row', style: 'gap:6px' },
        last && last.status === 'pending' ? cloudForceBtn(last) : null,
        h('button', { class: 'small', onclick: () => { sendForm.classList.toggle('hidden'); if (!sendForm.classList.contains('hidden')) text.focus(); } }, tr('Write')),
        h('button', { class: 'small ghost', onclick: async () => { if (confirm(tr('Stop tracking this session in Nightshift? It stays in Claude.')) && await act(() => del(`/api/cloud/sessions/${c.id}`))) reload(); } }, tr('Stop tracking'))),
      sendForm);
  };

  return h('div', { class: 'col', style: 'gap:10px' },
    h('div', { class: 'row wrap' }, h('div', { class: 'section-title grow', style: 'margin:0' }, tr('In the Claude cloud · {sessions}', { sessions: sessions.length })),
      h('button', { class: 'small ghost', onclick: () => fill(addBox, addBox.firstChild ? '' : addForm()) }, tr('+ By link'))),
    addBox,
    pending.map(pendingRow),
    sessions.length ? sessions.map(sessionCard) : (pending.length ? null : h('div', { class: 'card' }, empty(tr('No cloud sessions yet'),
      tr('Choose “In the Claude cloud” in the new session form, or add a session from the app by its link. The full list of your cloud sessions is on claude.ai/code: it has no public API, so Nightshift sees only those started from here or added by link.')))));
}

function SessionsView(opts = {}, params) {
  const projectId = opts.projectId || null;
  const el = h('div', {}, loading());
  let data = null;
  let cloud = null;
  let query = (params && params.get('q')) || '';
  let askNew = Boolean(params && params.get('ask'));  // “❓ Ask about the project” opens the form as a question
  let showNew = askNew;
  const listBox = h('div', { class: 'col', style: 'gap:8px' });
  const cloudBox = h('div');
  const newBox = h('div');

  async function load() {
    const qs = projectId ? `?project_id=${projectId}` : '';
    [data, cloud] = await Promise.all([api(`/api/sessions${qs}`), api(`/api/cloud${qs}`)]);
    render();
  }

  function renderList() {
    const needle = query.trim().toLowerCase();
    const items = (data.sessions || []).filter(s => !needle || [s.title, s.first_prompt, s.last_prompt, s.cwd, s.project_name, s.id]
      .join(' ').toLowerCase().includes(needle));
    if (!items.length) {
      fill(listBox, h('div', { class: 'card' }, needle ? empty(tr('Nothing found'), '') : empty(tr('No Claude Code sessions on the server yet'),
        tr('Start a new one, or run claude on the server: all sessions from ') + data.claude_home + tr('/projects show up here by themselves.'))));
      return;
    }
    const groups = [];
    if (!projectId) {
      const live = items.filter(s => s.running || ['queued', 'paused'].includes(s.task_status));
      const rest = items.filter(s => !live.includes(s));
      if (live.length) groups.push([tr('Now'), live]);
      groups.push([live.length ? tr('Recent') : '', rest.slice(0, 200)]);
    } else groups.push(['', items.slice(0, 200)]);
    fill(listBox, groups.filter(([, list]) => list.length).map(([label, list]) => [
      label ? h('div', { class: 'section-title', style: 'margin:6px 0 0' }, label) : null,
      list.map(sessionRow)]),
    items.length > 200 ? h('div', { class: 'tiny faint' }, tr('Showing 200 of {items}: narrow the search', { items: items.length })) : null);
  }

  function render() {
    const search = h('input', { type: 'search', placeholder: tr('Search sessions'), value: query, style: 'max-width:280px' });
    search.addEventListener('input', debounce(() => { query = search.value; renderList(); }, 150));
    const newBtn = h('button', { class: 'primary', onclick: () => { showNew = !showNew; askNew = false; renderNew(); } }, tr('+ New session'));
    const askBtn = h('button', { onclick: () => { showNew = !showNew || !askNew; askNew = true; renderNew(); } }, tr('❓ Ask'));
    fill(el,
      opts.embedded ? null : h('div', { class: 'page-head' },
        h('div', { class: 'grow' }, h('h1', {}, tr('Sessions')),
          h('div', { class: 'sub' }, tr('All Claude Code sessions on the server and the cloud sessions started from here. Continue any of them or start a new one. '),
            h('a', { class: 'link', href: '#/claude' }, tr('Chats and artifacts from claude.ai →')))),
        h('div', { class: 'row' }, askBtn, newBtn)),
      opts.embedded ? h('div', { class: 'row', style: 'margin-bottom:12px' }, h('span', { class: 'spacer' }), askBtn, newBtn) : null,
      newBox,
      h('div', { class: 'grid', style: 'grid-template-columns:minmax(0,3fr) minmax(280px,2fr);align-items:start' },
        h('div', { class: 'col', style: 'gap:10px;min-width:0' },
          h('div', { class: 'row wrap' }, h('div', { class: 'section-title grow', style: 'margin:0' }, tr('On the server · {total}', { total: data.total })), search),
          listBox),
        cloudBox));
    const grid = el.querySelector('.grid');
    if (grid && window.matchMedia('(max-width: 1000px)').matches) grid.style.gridTemplateColumns = '1fr';
    renderNew();
    renderList();
    fill(cloudBox, cloudSection(cloud, projectId, () => load().catch(() => {})));
  }

  function renderNew() {
    fill(newBox, showNew ? h('div', { style: 'margin-bottom:18px' }, newSessionForm(projectId, () => { showNew = false; load(); }, askNew)) : null);
    if (showNew) { const ta = newBox.querySelector('textarea'); if (ta) ta.focus(); }
  }

  const reload = debounce(() => {
    const active = document.activeElement;
    if (active && el.contains(active) && ['TEXTAREA', 'INPUT', 'SELECT'].includes(active.tagName) && active.value) return;
    load().catch(() => {});
  }, 600);
  const timer = setInterval(() => { if (document.visibilityState === 'visible') reload(); }, 15000);
  return {
    el, load, onTask: reload, onCloud: reload, onStatus: debounce(() => { if (data) reload(); }, 3000),
    destroy() { clearInterval(timer); },
  };
}

/* ---------------------------------------------------------------- attachments */
const ATTACH_ACCEPT = 'image/*,application/pdf,.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.csv,.tsv,.txt,.md,.json,.log,.yaml,.yml,.xml,.html';
const ATTACH_MAX = 10;

/** Photos and documents for a message: 📎 button, paste and drag-and-drop. Files upload right away. */
function attachments() {
  const items = [];
  const list = h('div', { class: 'attach-list' });
  const input = h('input', { type: 'file', multiple: true, accept: ATTACH_ACCEPT, style: 'display:none' });
  const button = h('button', { type: 'button', class: 'small ghost', title: tr('Photos, PDFs, Word and Excel documents, up to 25 MB'), onclick: () => input.click() }, tr('📎 Attach'));
  let enabled = true;
  input.addEventListener('change', () => { add([...input.files]); input.value = ''; });

  async function prepare(file) {  // big phone photos are scaled down: faster upload, fits what Claude reads
    if (!/^image\/(jpeg|png|webp)$/.test(file.type) || file.size < 1500000 || typeof createImageBitmap !== 'function') return file;
    try {
      const bmp = await createImageBitmap(file);
      const scale = Math.min(1, 2048 / Math.max(bmp.width, bmp.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(bmp.width * scale); canvas.height = Math.round(bmp.height * scale);
      canvas.getContext('2d').drawImage(bmp, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(r => canvas.toBlob(r, 'image/jpeg', 0.86));
      if (!blob || blob.size >= file.size) return file;
      return new File([blob], file.name.replace(/\.(png|webp|jpe?g)$/i, '') + '.jpg', { type: 'image/jpeg' });
    } catch (_) { return file; }
  }

  function render() {
    fill(list, items.map(it => {
      const thumb = it.preview ? h('img', { src: it.preview, alt: '' }) : h('span', { class: 'attach-icon' }, it.kind === 'pdf' ? 'PDF' : '📄');
      return h('div', { class: `attach-chip${it.error ? ' err' : ''}`, title: it.error || it.name },
        thumb, h('span', { class: 'ellipsis' }, it.name),
        it.uploading ? h('span', { class: 'spin', style: 'width:10px;height:10px' }) : null,
        h('button', { type: 'button', class: 'attach-x', title: tr('Remove'), onclick: () => remove(it) }, '×'));
    }));
    list.style.display = items.length ? '' : 'none';
  }

  function remove(it) {
    items.splice(items.indexOf(it), 1);
    if (it.id) api(`/api/uploads/${it.id}`, { method: 'DELETE' }).catch(() => {});
    if (it.preview) URL.revokeObjectURL(it.preview);
    render();
  }

  async function add(fileList) {
    if (!enabled) { toast(tr('Files can\'t be attached here'), 'err'); return; }
    for (const raw of fileList) {
      if (items.length >= ATTACH_MAX) { toast(tr('No more than {ATTACH_MAX} files in one message', { ATTACH_MAX }), 'err'); break; }
      const it = { name: raw.name || 'file', uploading: true, kind: raw.type === 'application/pdf' ? 'pdf' : '' };
      if (/^image\//.test(raw.type)) it.preview = URL.createObjectURL(raw);
      items.push(it); render();
      try {
        const file = await prepare(raw);
        if (file.size > 25 * 1024 * 1024) throw new Error(tr('The file is bigger than 25 MB'));
        const res = await fetch(`/api/uploads?name=${encodeURIComponent(file.name || 'file')}`, {
          method: 'POST', body: file, credentials: 'same-origin', headers: { 'X-Nightshift': '1', 'Content-Type': 'application/octet-stream' },
        });
        const data = await res.json().catch(() => null);
        if (!res.ok) throw new Error((data && data.detail) || tr('Error {status}', { status: res.status }));
        Object.assign(it, { id: data.id, name: data.name, kind: data.kind, uploading: false });
      } catch (e) {
        it.uploading = false; it.error = e.message;
        toast(`${it.name}: ${e.message}`, 'err');
      }
      render();
    }
  }

  function bind(textarea, dropTarget) {
    textarea.addEventListener('paste', e => {
      const pasted = [...((e.clipboardData && e.clipboardData.files) || [])];
      if (pasted.length) { e.preventDefault(); add(pasted.map((f, i) => (f.name && f.name !== 'image.png' ? f : new File([f], tr('screenshot-{v0}-{i}.png', { v0: Date.now(), i }), { type: f.type })))); }
    });
    const target = dropTarget || textarea;
    target.addEventListener('dragover', e => { if (enabled && [...e.dataTransfer.types].includes('Files')) { e.preventDefault(); target.classList.add('dropping'); } });
    target.addEventListener('dragleave', () => target.classList.remove('dropping'));
    target.addEventListener('drop', e => {
      target.classList.remove('dropping');
      if (e.dataTransfer && e.dataTransfer.files.length) { e.preventDefault(); add([...e.dataTransfer.files]); }
    });
  }

  render();
  return {
    list, button, input, bind,
    ids: () => items.filter(it => it.id && !it.error).map(it => it.id),
    busy: () => items.some(it => it.uploading),
    failed: () => items.some(it => it.error),
    clear: () => { items.forEach(it => it.preview && URL.revokeObjectURL(it.preview)); items.length = 0; render(); },
    setEnabled: on => { enabled = on; button.disabled = !on; button.title = on ? tr('Photos, PDFs, Word and Excel documents, up to 25 MB') : tr('Files can\'t go to a cloud session'); },
  };
}

// The block app/uploads.py adds; a message may have been sent in either interface language.
const ATTACH_BLOCK_RE = /\n*\[(?:Attachments|Вложения):[^\]\n]*\]\n((?:- [^\n]*(?:\n|$))+)\s*$/; // both languages

/** A user message that carries attachments: the text and the files as chips (photos as thumbnails). */
function messageWithAttachments(text) {
  const m = ATTACH_BLOCK_RE.exec(text || '');
  if (!m) return h('div', { class: 'pre' }, text);
  const files = m[1].trim().split('\n').map(line => {
    const fm = /^- (\/\S.*?) \((.*)\)$/.exec(line.trim());
    if (!fm) return null;
    const path = fm[1];
    const at = path.indexOf('/uploads/');
    const url = at >= 0 ? '/api/uploads/file/' + path.slice(at + 9).split('/').map(encodeURIComponent).join('/') : null;
    return { path, label: fm[2], name: path.split('/').pop(), url, image: /\.(png|jpe?g|gif|webp)$/i.test(path) };
  }).filter(Boolean);
  const body = text.slice(0, m.index).trim();
  return h('div', { class: 'col', style: 'gap:8px' }, body ? h('div', { class: 'pre' }, body) : null,
    h('div', { class: 'attach-list sent' }, files.map(f => (f.url
      ? h('a', { class: `attach-chip${f.image ? ' photo' : ''}`, href: f.url, target: '_blank', rel: 'noopener', title: `${f.name} — ${f.label}` },
        f.image ? h('img', { src: f.url, alt: f.name, loading: 'lazy' }) : h('span', { class: 'attach-icon' }, /\.pdf$/i.test(f.name) ? 'PDF' : '📄'),
        f.image ? null : h('span', { class: 'ellipsis' }, f.name))
      : h('span', { class: 'attach-chip' }, f.name)))));
}

/* ---------------------------------------------------------------- one session */
const QUESTION_RE = /```nightshift-question[ \t]*\r?\n([\s\S]*?)```/g;
const PROPOSALS_RE = /```nightshift-tasks[ \t]*\r?\n([\s\S]*?)```/g;

// What Claude asked the owner: the question and its options as buttons.
function questionCard(q, send, after, hint) {
  return h('div', { class: 'callout warn col', style: 'gap:8px' }, h('b', {}, tr('❓ Claude is waiting for your answer')), h('div', { class: 'pre' }, q.question),
    (q.options || []).length ? h('div', { class: 'row wrap' }, q.options.map(o => h('button', { class: 'small', style: 'white-space:normal;text-align:left', onclick: async () => { if (await send(o)) after(); } }, o))) : null,
    h('div', { class: 'tiny muted' }, hint));
}

// An answer with Claude's ```nightshift-tasks block: the text, then the proposed tasks as a short list.
function answerEl(text, cls = '') {
  text = String(text || '').replace(QUESTION_RE, (_, raw) => {
    try { const q = JSON.parse(raw); return `\n**❓ ${q.question || q}**\n${(q.options || []).map(o => `- ${o}`).join('\n')}\n`; } catch (e) { return raw; }
  });
  const blocks = [...String(text || '').matchAll(PROPOSALS_RE)];
  if (!blocks.length) return mdEl(text, null, cls);
  let items = [];
  try { const data = JSON.parse(blocks[blocks.length - 1][1]); items = Array.isArray(data) ? data : (data.tasks || [data]); } catch (e) { items = []; }
  const rest = String(text).replace(PROPOSALS_RE, '').trim();
  return h('div', {}, rest ? mdEl(rest, null, cls) : null,
    h('div', { class: 'proposals-note' }, h('b', {}, tr('✦ Claude proposes new tasks')),
      h('ul', {}, items.map(i => h('li', {}, typeof i === 'string' ? i : (i.title || '')))),
      h('div', { class: 'tiny muted' }, tr('They are in the project task list marked “Proposed by Claude”: accept or reject them.'))));
}

function chatItem(item) {
  if (item.k === 'user') {
    return h('div', { class: 'msg user' }, h('div', { class: 'bubble' }, messageWithAttachments(item.text)),
      item.ts ? h('div', { class: 'when' }, fmtTime(item.ts)) : null);
  }
  if (item.k === 'assistant') return h('div', { class: 'msg assistant' }, answerEl(item.text));
  if (item.k === 'tool') {
    return h('details', { class: `tool-call${item.error ? ' err' : ''}` },
      h('summary', {}, h('span', { class: 'tool-name' }, item.name), ' ', h('span', { class: 'mono ellipsis' }, item.text || '')),
      item.result !== null && item.result !== undefined ? h('pre', {}, item.result || tr('(empty)')) : h('div', { class: 'tiny faint' }, tr('no result')));
  }
  if (item.k === 'error') return h('div', { class: 'callout err small' }, item.text);
  return h('div', { class: 'chat-info' }, item.text);
}

function SessionView(id) {
  const el = h('div', {}, loading());
  let info = null;
  let items = [];
  let start = 0;
  let total = 0;
  let timer = null;
  let destroyed = false;
  const chat = h('div', { class: 'chat' });
  const head = h('div');
  const notices = h('div', { class: 'col', style: 'gap:8px' });
  const composerBox = h('div');
  let draft = '';
  const composerFiles = attachments();  // survives re-renders of the composer while files upload

  const active = () => info && (info.running || ['queued', 'paused'].includes(info.task_status));

  async function fetchAll() {
    const [s, t] = await Promise.all([api(`/api/sessions/${id}`), api(`/api/sessions/${id}/transcript?limit=300`)]);
    return [s.session, t];
  }

  async function load() {
    const [s, t] = await fetchAll();
    info = s; items = t.items; start = t.start; total = t.total;
    fill(el, head, notices, chat, composerBox);
    renderHead(); renderNotices(); renderChat(true); renderComposer();
    schedule();
  }

  async function refresh() {
    if (destroyed) return;
    const prevTotal = total;
    const prevStatus = info && `${info.running}|${info.task_status}|${info.replies}`;
    const [s, t] = await fetchAll();
    info = s;
    const grew = t.total !== prevTotal;
    if (grew) { items = t.items; start = t.start; total = t.total; }
    renderHead(); renderNotices();
    if (grew) renderChat(false);
    if (prevStatus !== `${info.running}|${info.task_status}|${info.replies}`) renderComposer();
  }

  function schedule() {
    clearTimeout(timer);
    if (destroyed) return;
    timer = setTimeout(() => refresh().catch(() => {}).finally(schedule), active() ? 2500 : 20000);
  }

  function renderHead() {
    const s = info;
    fill(head,
      h('div', { class: 'small muted', style: 'margin-bottom:8px' }, h('a', { class: 'link', href: '#/sessions' }, tr('Sessions')),
        s.project_id ? [' › ', h('a', { class: 'link', href: `#/p/${s.project_id}/sessions` }, s.project_name)] : null),
      h('div', { class: 'page-head' },
        h('div', { class: 'grow', style: 'min-width:0' },
          h('div', { class: 'row', style: 'gap:10px' }, h('h1', { class: 'grow', style: 'min-width:0;overflow-wrap:anywhere' }, s.title), sessionStatus(s)),
          h('div', { class: 'sub row wrap', style: 'gap:4px 14px' },
            s.device_id ? deviceBadge(s.device_name || deviceName(s.device_id)) : null,
            s.ask ? h('span', { class: 'badge', title: tr('A question: Claude only reads and answers, here and in the next messages') }, tr('❓ read only')) : null,
            s.cwd ? h('span', { class: 'mono small' }, s.cwd) : null,
            s.git_branch && s.git_branch !== 'HEAD' ? h('span', { class: 'small' }, '⎇ ', s.git_branch) : null,
            s.source ? h('span', { class: 'small' }, s.source) : null,
            s.model ? h('span', { class: 'small' }, s.model) : null,
            s.cost_usd ? h('span', { class: 'small' }, tr('{v0} (CLI estimate)', { v0: fmtMoney(s.cost_usd) })) : null,
            h('span', { class: 'small faint mono', title: tr('Claude Code session ID') }, s.id))),
        h('div', { class: 'row wrap' },
          s.task_id ? h('a', { class: 'small link', href: `#/t/${s.task_id}` }, tr('Runs and changes →')) : null,
          s.forced ? forcedBadge() : null,
          s.task_id && !s.forced && !s.stopping ? (s.running ? keepBtn(s.task_id, refresh)
            : ['queued', 'paused'].includes(s.task_status) ? forceBtn(s.task_id, refresh, 'primary') : null) : null,
          (s.running || ['queued', 'paused'].includes(s.task_status)) ? h('button', {
            onclick: async () => { if (await act(() => post(`/api/sessions/${id}/stop`), s.running ? tr('Stopping…') : tr('Removed from the queue'))) refresh(); },
          }, s.running ? tr('■ Stop') : tr('↩ Don\'t run')) : null)));
  }

  function renderNotices() {
    const s = info;
    const list = [];
    if (S.status && S.status.auth_problem) list.push(h('div', { class: 'callout err' }, tr('Claude on the server can\'t sign in to its account: messages wait for the sign-in.')));
    if (s.task_status === 'queued' && !s.running) {
      const sch = (S.status && S.status.scheduler) || {};
      const reason = s.wait_reason || (sch.state === 'waiting' || sch.state === 'auth' ? sch.reason : '') || tr('Starting…');
      list.push(h('div', { class: 'callout info' }, h('span', { class: 'spin', style: 'width:11px;height:11px;margin-right:6px' }), reason));
    }
    if (s.task_status === 'paused') {
      const restart = /restart|перезапуск/i.test(s.wait_reason || ''); // both languages
      list.push(h('div', { class: 'callout warn' }, h('b', {}, restart ? tr('Paused. ') : tr('Waiting for the limit. ')), s.wait_reason || '', restart ? '' : tr(' Resuming from the same place.')));
    }
    if (s.stopping) list.push(h('div', { class: 'callout warn' }, tr('Stopping…')));
    if (s.question && !s.running && s.task_status !== 'queued') list.push(questionCard(s.question,
      text => act(() => post(`/api/sessions/${id}/message`, { text }), tr('Answer sent')), refresh, tr('Your own answer: a normal message below.')));
    if (s.last_error && !s.running) list.push(h('div', { class: 'callout err small', style: 'white-space:pre-wrap' }, s.last_error));
    if (!s.cwd_exists && s.cwd && !s.pending && !s.device_id) list.push(h('div', { class: 'callout warn small' }, tr('This session\'s folder is not on the server: it can\'t be continued from here.')));
    fill(notices, list.length ? list : null);
    notices.style.marginBottom = list.length ? '14px' : '0';
  }

  function renderChat(scrollToEnd) {
    const nearBottom = window.innerHeight + window.scrollY >= document.body.scrollHeight - 160;
    const older = start > 0 ? h('div', { class: 'row', style: 'justify-content:center' }, h('button', {
      class: 'small ghost',
      onclick: async () => {
        const t = await act(() => api(`/api/sessions/${id}/transcript?limit=300&end=${start}`));
        if (!t) return;
        items = t.items.concat(items); start = t.start;
        const before = document.body.scrollHeight;
        renderChat(false);
        window.scrollTo(0, window.scrollY + document.body.scrollHeight - before);
      },
    }, tr('Show earlier ({start})', { start }))) : null;
    if (!items.length) {
      fill(chat, older, info.pending || active()
        ? h('div', { class: 'chat-info' }, h('span', { class: 'spin', style: 'width:11px;height:11px;margin-right:6px' }), tr('The session starts soon…'))
        : empty(tr('No messages'), tr('This session has no messages.')));
      return;
    }
    fill(chat, older, items.map(chatItem),
      info.running ? h('div', { class: 'chat-info' }, h('span', { class: 'spin', style: 'width:11px;height:11px;margin-right:6px' }), tr('Claude is working…')) : null);
    if (scrollToEnd || nearBottom) requestAnimationFrame(() => window.scrollTo(0, document.body.scrollHeight));
  }

  function renderComposer() {
    const s = info;
    const busy = s.running || ['queued', 'paused'].includes(s.task_status);
    const blocked = !s.pending && s.cwd && !s.cwd_exists && !s.device_id;
    const text = h('textarea', { rows: 3, value: draft, placeholder: busy ? tr('You can type the next message: it can be sent when Claude finishes') : tr('Message to Claude…  Ctrl+Enter sends') });
    text.addEventListener('input', () => { draft = text.value; });
    const fork = h('input', { type: 'checkbox' });
    const ask = h('input', { type: 'checkbox' });
    const send = h('button', { class: 'primary', type: 'submit', disabled: busy || blocked }, tr('Send'));
    const mode = () => {  // a branch-off and a question both start a new session: only one of them at a time
      send.textContent = ask.checked ? tr('Ask') : tr('Send');
      if (!busy) text.placeholder = ask.checked ? tr('A question about this session: Claude answers in a branch-off and changes nothing') : tr('Message to Claude…  Ctrl+Enter sends');
    };
    fork.addEventListener('change', () => { if (fork.checked) ask.checked = false; mode(); });
    ask.addEventListener('change', () => { if (ask.checked) fork.checked = false; mode(); });
    const files = composerFiles;
    const form = h('form', {
      class: 'composer card col',
      onsubmit: async e => {
        e.preventDefault();
        if (busy) return;
        if (files.busy()) { toast(tr('Wait for the files to upload')); return; }
        if (!text.value.trim()) { if (files.ids().length) toast(tr('Write what to do with the files')); return; }
        send.disabled = true;
        const r = await act(() => post(`/api/sessions/${id}/message`, { text: text.value, fork: fork.checked, ask: ask.checked, attachments: files.ids() }));
        send.disabled = false;
        if (!r) return;
        draft = '';
        files.clear();
        if (ask.checked) { toast(tr('The question goes to Claude: the answer opens as soon as it starts'), 'ok'); followFork(r.task_id); return; }
        if (fork.checked) { toast(tr('The branch-off is starting: it opens as soon as it appears'), 'ok'); followFork(r.task_id); return; }
        await refresh();
        renderComposer();
        schedule();
      },
    }, text, files.list, files.input,
    h('div', { class: 'row wrap' },
      files.button,
      h('label', { class: 'check small', title: tr('A new session with the same context; this one stays as it is') }, fork, tr('Branch off: continue in a new session')),
      h('label', { class: 'check small', title: tr('Claude answers with this conversation in its context, in a new session, and changes nothing; this session stays as it is') }, ask, tr('❓ Ask about this session')),
      h('span', { class: 'spacer' }),
      h('span', { class: 'tiny faint' }, s.project_name ? tr('in the project “{project_name}”', { project_name: s.project_name }) : tr('the project appears automatically')), send));
    text.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) form.requestSubmit(); });
    files.bind(text, form);
    fill(composerBox, form);
  }

  async function followFork(taskId) {
    for (let i = 0; i < 60 && !destroyed; i++) {
      await new Promise(r => setTimeout(r, 1500));
      const t = await api(`/api/tasks/${taskId}`).catch(() => null);
      const sid = t && t.task.session_id;
      if (sid && sid !== id) { location.hash = `#/s/${sid}`; return; }
      if (t && t.task.status === 'failed') { toast(tr('The branch-off didn\'t start: ') + (t.task.last_error || ''), 'err'); return; }
      if (t && i === 4 && t.task.status === 'queued' && t.task.wait_reason) toast(t.task.wait_reason);
    }
  }

  return {
    el, load,
    destroy() { destroyed = true; clearTimeout(timer); },
    onTask(d) { if (info && info.task_id && d.id === info.task_id) refresh().catch(() => {}); },
    onStatus() { if (info) renderNotices(); },
  };
}

/* ---------------------------------------------------------------- project: Remote Control & cloud */
function remoteCard(project, reloadProject) {
  const c = project.config;
  const r = project.remote;
  const enabled = h('input', { type: 'checkbox', checked: c.remote_control });
  const spawn = select([['same-dir', tr('same-dir — all sessions in the project folder')], ['worktree', tr('worktree — each session has its own git worktree')], ['session', tr('session — a single session')]], c.rc_spawn);
  const capacity = h('input', { type: 'number', min: 1, max: 32, value: c.rc_capacity });
  const mode = select([['', tr('As in the general settings')], ...PERMISSION_MODES], c.rc_permission_mode);
  const save = h('button', { class: 'primary small', type: 'submit' }, tr('Save'));
  const [label, cls] = r ? (RC_STATE[r.state] || [r.state, '']) : [tr('off'), ''];
  return h('form', {
    class: 'card col',
    onsubmit: async e => {
      e.preventDefault();
      save.disabled = true;
      const ok = await act(() => patch(`/api/projects/${project.id}`, { config: { remote_control: enabled.checked, rc_spawn: spawn.value, rc_capacity: Number(capacity.value || 4), rc_permission_mode: mode.value } }),
        enabled.checked ? tr('Remote Control is turning on') : tr('Saved'));
      save.disabled = false;
      if (ok) setTimeout(reloadProject, 1500);
    },
  },
  h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h2', {}, tr('Remote Control: the project in the Claude app')), h('span', { class: `badge ${cls}` }, label)),
  h('div', { class: 'small muted' }, tr('Nightshift keeps '), h('code', {}, 'claude remote-control'), tr(' running in the project folder. The project shows up as a computer in claude.ai/code and in the Claude phone app: its sessions are visible on all devices, new ones can be started right from the app, and Claude works here, on the server. '),
    tr('When the week reaches the threshold, Nightshift turns Remote Control off and back on after the reset.')),
  r && r.url ? h('div', { class: 'row wrap' }, h('a', { class: 'link', href: r.url, target: '_blank', rel: 'noopener noreferrer' }, tr('Open in Claude ↗')), h('span', { class: 'tiny faint mono ellipsis' }, r.url)) : null,
  r && r.reason ? h('div', { class: `callout ${r.state === 'error' ? 'err' : 'warn'} small` }, r.reason, r.retry_at ? tr(' · retry {v0}', { v0: fmtRel(r.retry_at) }) : '', r.until ? tr(' · back on {v0}', { v0: fmtRel(r.until) }) : '') : null,
  h('label', { class: 'check' }, enabled, tr('Turn on Remote Control for this project')),
  h('div', { class: 'form-grid' }, field(tr('How to start new sessions'), spawn), field(tr('Sessions at once'), capacity, tr('Each is a separate Claude Code process (~150 MB of memory)')),
    h('div', { class: 'wide' }, field(tr('Permission mode for new sessions'), mode))),
  h('div', { class: 'small muted' }, tr('The first time, Claude Code asks for permission for Remote Control in a terminal: on your Mac, run '), h('code', {}, 'nightshift-remote-control.command'),
    tr(' and answer “y”. The project folder is marked as trusted for Claude Code.')),
  r && r.output && r.output.length ? h('details', {}, h('summary', { class: 'small' }, tr('claude remote-control output')), h('pre', { class: 'log-pre' }, r.output.join('\n'))) : null,
  h('div', { class: 'row' }, r && r.state !== 'stopped' ? h('button', { type: 'button', class: 'small ghost', onclick: async () => { if (await act(() => post(`/api/projects/${project.id}/remote/restart`), tr('Restarting'))) setTimeout(reloadProject, 2000); } }, tr('Restart')) : null,
    h('span', { class: 'spacer' }), save));
}

function cloudCard(project, reloadProject) {
  const cloud = project.cloud || {};
  const fireUrl = h('input', { type: 'text', class: 'mono', value: cloud.fire_url || '', placeholder: 'https://api.anthropic.com/v1/claude_code/routines/trig_…/fire' });
  const token = h('input', { type: 'password', autocomplete: 'off', placeholder: cloud.token_set ? tr('The token is saved: leave empty to keep it') : tr('The token from the “Token generated” window') });
  const template = h('textarea', { rows: 3, readOnly: true, value: CLOUD_PROMPT_TEMPLATE });
  const save = h('button', { class: 'primary small', type: 'submit' }, tr('Save'));
  return h('form', {
    class: 'card col',
    onsubmit: async e => {
      e.preventDefault();
      save.disabled = true;
      const ok = await act(() => api(`/api/projects/${project.id}/cloud`, { method: 'PUT', body: { fire_url: fireUrl.value.trim(), token: token.value.trim() } }), tr('Saved'));
      save.disabled = false;
      if (ok) { token.value = ''; reloadProject(); refreshProjects(); }
    },
  },
  h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h2', {}, tr('Claude cloud: new cloud sessions')),
    cloud.fire_url && cloud.token_set ? h('span', { class: 'badge done' }, tr('set up')) : h('span', { class: 'badge' }, tr('not set up'))),
  h('div', { class: 'small muted' }, tr('Nightshift starts new cloud sessions through a routine (scheduled task) with an API trigger: the official way to start Claude Code sessions from your own services. Writing to cloud sessions that are already running works without it.')),
  h('ol', { class: 'small steps' },
    h('li', {}, tr('Open '), h('a', { class: 'link', href: 'https://claude.ai/code/routines', target: '_blank', rel: 'noopener noreferrer' }, 'claude.ai/code/routines'), ' → New task.'),
    h('li', {}, tr('Choose this project\'s repository on GitHub.')),
    h('li', {}, tr('Paste the text below into the prompt field: without it Claude won\'t do the tasks it is sent.')),
    h('li', {}, tr('Trigger → API (no schedule needed). Copy the Fire URL, press Generate token and copy the token: it is shown once.')),
    h('li', {}, tr('Paste both values here.'))),
  template,
  h('div', { class: 'form-grid' }, h('div', { class: 'wide' }, field('Fire URL', fireUrl)), h('div', { class: 'wide' }, field(tr('Token'), token, tr('Kept on the server and never shown in the browser again')))),
  h('div', { class: 'row' }, cloud.fire_url ? h('button', {
    type: 'button', class: 'small ghost danger',
    onclick: async () => { if (confirm(tr('Remove cloud session runs for the project?')) && await act(() => del(`/api/projects/${project.id}/cloud`), tr('Removed'))) { reloadProject(); refreshProjects(); } },
  }, tr('Remove')) : null, h('span', { class: 'spacer' }), save));
}

/* ================================================================ material from claude.ai */
const CLAUDE_KIND = {
  chat: [tr('Chat'), '💬'], doc: [tr('Document'), '📄'], notes: [tr('Notes'), '🗒'], design: [tr('Design'), '🎨'],
  artifact: [tr('Artifact'), '🧩'], knowledge: [tr('Project file'), '📎'], instructions: [tr('Project instructions'), '📌'],
};
const CLAUDE_GROUPS = [
  [tr('Documents and notes'), ['doc', 'notes', 'instructions', 'knowledge']],
  [tr('Designs'), ['design']],
  [tr('Artifacts from chats'), ['artifact']],
  [tr('Chats'), ['chat']],
];

function claudeRow(item, showProject) {
  const [label, icon] = CLAUDE_KIND[item.kind] || [item.kind, '•'];
  const meta = item.meta || {};
  const facts = [
    h('span', {}, label),
    showProject ? h('span', {}, item.project_name ? `📁 ${item.project_name}` : tr('no project')) : null,
    item.claude_project ? h('span', {}, tr('from “{claude_project}”', { claude_project: item.claude_project })) : null,
    item.kind === 'chat' && meta.messages ? h('span', {}, tr('{messages} msg.', { messages: meta.messages })) : null,
    item.kind === 'design' && meta.boards ? h('span', {}, tr('artboards: {boards}', { boards: meta.boards.length })) : null,
    item.kind === 'doc' && meta.tasks ? h('span', {}, tr('tasks: {tasks}', { tasks: meta.tasks })) : null,
    h('span', {}, fmtRel(item.updated_at || item.imported_at)),
  ];
  return h('a', { class: 'session-row', href: `#/ci/${item.id}` },
    h('div', { class: 'row', style: 'gap:8px;min-width:0' }, h('span', {}, icon), h('b', { class: 'ellipsis grow' }, item.title)),
    meta.summary ? h('div', { class: 'small muted ellipsis' }, meta.summary) : null,
    h('div', { class: 'tiny faint row wrap', style: 'gap:2px 12px' }, facts));
}

function claudeImportHelp() {
  return h('details', { class: 'card' },
    h('summary', { class: 'small', style: 'cursor:pointer' }, tr('How to bring over chats from Claude')),
    h('ol', { class: 'small steps', style: 'margin-top:10px' },
      h('li', {}, tr('claude.ai → Settings → Privacy → Export data. A link to the archive comes by email: download it right away.')),
      h('li', {}, tr('Copy the zip to the server and import it: '), h('code', {}, 'sudo -u nightshift -H bash -c "cd ~/nightshift && .venv/bin/python -m app import-claude-export ~/export.zip --map \'App on claude.ai=My App\'"')),
      h('li', {}, tr('Chats from claude.ai projects go to Nightshift projects with the same name (or by --map). Chats outside projects can be pulled in by title: '),
        h('code', {}, '--match "My App=my-app|myapp"'), tr('. The rest is added only with '), h('code', {}, '--include-unfiled'), '.')),
    h('div', { class: 'tiny faint' }, tr('A repeated import duplicates nothing: items are updated, and a project chosen here by hand is kept.')));
}

function ClaudeMaterial(opts = {}) {
  const projectId = opts.projectId || null;
  const el = h('div', {}, loading());
  let filter = projectId ? String(projectId) : (store('claude.filter') || 'all');
  let query = '';
  async function load() {
    const qs = projectId ? `?project_id=${projectId}` : (filter === 'none' ? '?unassigned=true' : (filter !== 'all' ? `?project_id=${filter}` : ''));
    const data = await api(`/api/claude${qs}`);
    render(data);
  }
  function render(data) {
    const needle = query.trim().toLowerCase();
    const items = data.items.filter(i => !needle || `${i.title} ${i.claude_project || ''} ${(i.meta || {}).summary || ''}`.toLowerCase().includes(needle));
    const search = h('input', { type: 'search', placeholder: tr('Search'), value: query, style: 'max-width:240px' });
    search.addEventListener('input', debounce(() => { query = search.value; render(data); }, 150));
    const projectFilter = projectId ? null : select([['all', tr('All projects')], ['none', tr('No project')], ...(S.projects || []).map(p => [String(p.id), p.name])], filter);
    if (projectFilter) projectFilter.addEventListener('change', () => { filter = projectFilter.value; store('claude.filter', filter); load(); });
    const groups = CLAUDE_GROUPS.map(([label, kinds]) => [label, items.filter(i => kinds.includes(i.kind))]).filter(([, list]) => list.length);
    fill(el,
      opts.embedded ? null : h('div', { class: 'page-head' },
        h('div', { class: 'grow' }, h('h1', {}, tr('From Claude')),
          h('div', { class: 'sub' }, tr('Chats, artifacts, documents and notes brought over from claude.ai. The originals stay in Claude.')))),
      h('div', { class: 'row wrap', style: 'margin-bottom:12px' }, projectFilter, h('span', { class: 'spacer' }), search),
      items.length ? groups.map(([label, list]) => h('div', { class: 'col', style: 'gap:8px;margin-bottom:18px' },
        h('div', { class: 'section-title', style: 'margin:0' }, `${label} · ${list.length}`),
        list.map(i => claudeRow(i, !projectId))))
        : h('div', { class: 'card', style: 'margin-bottom:14px' }, empty(needle ? tr('Nothing found') : tr('Nothing brought over yet'),
          needle ? '' : tr('Artifacts and notes are brought over through Claude, chats from the data export (see below).'))),
      claudeImportHelp());
  }
  return { el, load };
}

function ClaudeItemView(id) {
  const el = h('div', {}, loading());
  async function load() {
    const item = await api(`/api/claude/${id}`);
    const [label, icon] = CLAUDE_KIND[item.kind] || [item.kind, '•'];
    const projectSel = select([['', tr('— no project —')], ...(S.projects || []).map(p => [String(p.id), p.name])], item.project_id ? String(item.project_id) : '');
    projectSel.addEventListener('change', async () => {
      if (await act(() => patch(`/api/claude/${id}`, { project_id: projectSel.value ? Number(projectSel.value) : null }), tr('Brought over'))) load();
    });
    fill(el,
      h('div', { class: 'small muted', style: 'margin-bottom:8px' }, h('a', { class: 'link', href: '#/claude' }, tr('From Claude')),
        item.project_id ? [' › ', h('a', { class: 'link', href: `#/p/${item.project_id}/claude` }, item.project_name)] : null),
      h('div', { class: 'page-head' },
        h('div', { class: 'grow', style: 'min-width:0' },
          h('h1', { style: 'overflow-wrap:anywhere' }, `${icon} ${item.title}`),
          h('div', { class: 'sub row wrap', style: 'gap:4px 14px' }, h('span', { class: 'small' }, label),
            item.claude_project ? h('span', { class: 'small' }, tr('project in Claude: “{claude_project}”', { claude_project: item.claude_project })) : null,
            item.updated_at ? h('span', { class: 'small' }, tr('updated {v0}', { v0: fmtTime(item.updated_at) })) : null,
            h('span', { class: 'small faint' }, tr('brought over {v0}', { v0: fmtRel(item.imported_at) })))),
        h('div', { class: 'row wrap' },
          item.url ? h('a', { class: 'small link nowrap', href: item.url, target: '_blank', rel: 'noopener noreferrer' }, tr('Open in Claude ↗')) : null,
          h('label', { class: 'small row', style: 'gap:6px' }, tr('Project'), projectSel),
          h('button', {
            class: 'small ghost danger',
            onclick: async () => { if (confirm(tr('Remove from Nightshift? Nothing changes in Claude.')) && await act(() => del(`/api/claude/${id}`), tr('Deleted'))) location.hash = item.project_id ? `#/p/${item.project_id}/claude` : '#/claude'; },
          }, tr('Delete')))),
      claudeBody(item));
  }
  return { el, load };
}

function claudeBody(item) {
  if (item.kind === 'chat') {
    const msgs = item.messages || [];
    return h('div', { class: 'chat' }, msgs.length ? msgs.map(m => {
      const extras = [
        m.attachments && m.attachments.length ? h('div', { class: 'row wrap', style: 'gap:6px' }, m.attachments.map(a => h('span', { class: 'badge' }, '📎 ', a))) : null,
        m.artifacts && m.artifacts.length ? h('div', { class: 'row wrap', style: 'gap:6px' }, m.artifacts.map(a => h('a', { class: 'badge link', href: `#/ci/${a.id}` }, '🧩 ', a.title))) : null,
      ];
      if (m.role === 'user') {
        return h('div', { class: 'msg user' }, h('div', { class: 'bubble' }, m.text ? h('div', { class: 'pre' }, m.text) : null, extras),
          m.ts ? h('div', { class: 'when' }, fmtTime(m.ts)) : null);
      }
      if (m.role === 'tool') return chatItem({ k: 'tool', name: m.name, text: m.text, result: m.result, error: m.error });
      if (m.role === 'info') return h('div', { class: 'chat-info pre' }, m.text, extras);
      return h('div', { class: 'msg assistant col', style: 'gap:6px' }, m.text ? mdEl(m.text) : null, extras);
    }) : empty(tr('No messages'), ''));
  }
  if (item.kind === 'design') {
    const boards = (item.meta && item.meta.boards) || [];
    const previews = (item.meta && item.meta.previews) || [];
    return h('div', { class: 'col', style: 'gap:12px' },
      previews.map(p => h('figure', { class: 'design-preview' },
        h('a', { href: item.raw_base + p.file, target: '_blank', rel: 'noopener' }, h('img', { src: item.raw_base + p.file, alt: p.title || item.title, loading: 'lazy' })),
        h('figcaption', { class: 'tiny faint' }, p.title || '', tr(' · a snapshot for preview; the live canvas is in Claude')))),
      h('div', { class: 'callout info small' }, tr('The live design canvas opens in Claude: interactivity and prototypes work there. Here are canvas snapshots and artboard sources: you can give them to Claude in a task to bring the design into code.')),
      boards.map(b => {
        const pre = h('pre', { class: 'log-pre' }, tr('Loading…'));
        const box = h('details', { class: 'card' },
          h('summary', { style: 'cursor:pointer' }, h('b', {}, b.title), b.w ? h('span', { class: 'tiny faint' }, `  ${b.w}×${b.h}`) : null, h('span', { class: 'tiny faint mono' }, `  ${b.file}`)),
          pre);
        box.addEventListener('toggle', async () => {
          if (!box.open || pre.dataset.loaded) return;
          const r = await api(`/api/claude/${item.id}/file?path=${encodeURIComponent('source/' + b.file)}`).catch(e => ({ text: e.message }));
          pre.textContent = r.text; pre.dataset.loaded = '1';
        });
        return box;
      }));
  }
  const file = item.main_file || '';
  const ext = file.split('.').pop().toLowerCase();
  if (['html', 'htm', 'svg'].includes(ext)) {
    return h('div', { class: 'col', style: 'gap:8px' },
      h('iframe', { class: 'preview-frame', src: item.raw_base + file, sandbox: 'allow-scripts allow-popups', style: 'width:100%;height:70vh;border:1px solid var(--line);border-radius:var(--radius-sm);background:#fff' }),
      h('a', { class: 'small link', href: item.raw_base + file, target: '_blank', rel: 'noopener' }, tr('Open separately ↗')));
  }
  if (item.text === undefined || item.text === null) return h('div', { class: 'card' }, empty(tr('No preview'), file));
  if (ext === 'md' || (item.meta && item.meta.format === 'md')) return h('div', { class: 'card' }, mdEl(item.text));
  return h('pre', { class: 'log-pre', style: 'max-height:none' }, item.text);
}

/* ================================================================ settings */
const SETTING_META = {
  ui_language: [tr('Interface language'), tr('The web interface, the Telegram bot and the texts Nightshift adds to Claude\'s prompts. Logs and the command line stay in English.'), LANGUAGE_NAMES],
  weekly_cap: [tr('Weekly limit threshold, %'), tr('The queue doesn\'t push weekly usage above this value: at it, a running task pauses.')],
  start_reserve: [tr('Reserve before a start, %'), tr('A new task starts only if the week is below “threshold − reserve”.')],
  session_cap: [tr('5-hour window threshold, %'), tr('Above it, new tasks wait for the window to reset.')],
  stop_at_cap: [tr('Pause a running task when the threshold is reached'), tr('After the limit resets, it goes on in the same session.')],
  block_overage: [tr('Never spend paid extra usage'), tr('If the CLI reports that extra usage has started, the task stops at once.')],
  unknown_usage: [tr('If the CLI didn\'t report the limits'), '', { wait: tr('Wait (safer)'), run: tr('Run without a check') }],
  pacing: [tr('Spreading over the week'), '', { off: tr('Can spend up to the threshold on any day'), even: tr('Evenly: by day d of the week, no more than d/7 of the threshold') }],
  probe_enabled: [tr('Check the limits with a short request'), tr('A tiny request to the model through the CLI when there is no data or it is stale. It uses very little.')],
  probe_max_age_min: [tr('Data counts as fresh for, min'), tr('Older: a check runs before a task starts.')],
  probe_during_run_min: [tr('Check during a long task, min'), tr('If a task hasn\'t sent limit data for a long time. 0: don\'t check.')],
  probe_model: [tr('Model for the check'), ''],
  active_hours: [tr('Allowed hours'), tr('For example 22:00-08:00, 13:00-14:00. Empty: around the clock.')],
  timezone: [tr('Time zone'), tr('For example Europe/Berlin. Empty: the server\'s time zone.')],
  max_parallel: [tr('Tasks at once'), tr('Within one project, still only one task runs at a time.')],
  session_slots: [tr('Sessions next to the queue'), tr('How many sessions from the “Sessions” section can run alongside queue tasks. Sessions don\'t wait for allowed hours or the queue pause, but always respect the limits. 0: share the slots with the queue.')],
  default_model: [tr('Default model'), tr('Empty: Claude Code\'s default model.')],
  default_effort: [tr('Default effort'), '', Object.fromEntries(EFFORTS)],
  default_permission_mode: [tr('Default permission mode'), '', Object.fromEntries(PERMISSION_MODES)],
  permission_prompts_none: [tr('Deny everything that waits for human approval'), tr('The --permission-prompts none flag: a task won\'t hang waiting for an answer.')],
  unattended_prompt: [tr('Instruction for unattended work'), tr('Added to the system prompt of every task.')],
  continue_prompt: [tr('Text for continuing after a pause'), ''],
  notify_questions: [tr('Claude\'s questions'), tr('If it can\'t go on without your decision, Claude asks a question and the task waits for the answer. Works when Telegram is connected.')],
  telegram_answers: [tr('Send the text of Claude\'s answers to Telegram'), tr('Off: only a message that the task has finished arrives. The answers pass through Telegram\'s servers.')],
  telegram_quiet_hours: [tr('Quiet hours in Telegram'), tr('At these hours notifications arrive silently. For example 23:00-08:00. The time zone is from the “Schedule” section. Empty: always with sound.')],
  question_prompt: [tr('When to ask questions'), tr('Added to every run while Telegram is connected. Empty: Claude doesn\'t ask questions.')],
  propose_prompt: [tr('New tasks at the end of the work'), tr('Added to every run: Claude lists the new tasks it found; they appear in the project marked “Proposed by Claude” and wait for your decision. Empty: off.')],
  runs_memory_mb: [tr('Memory for tasks, MB'), tr('How much memory all tasks may take together (Claude and everything it runs). When it runs short, the kernel ends the heaviest process of a task, usually tests or a build, while Nightshift and the server keep working. 0: the service limit minus 160 MB. Works when the systemd service has Delegate=yes.')],
  mem_start_pct: [tr('A second task only if less memory is used than, %'), tr('A share of the service memory limit (MemoryHigh in systemd). While more is used, the next task waits and the first one works. 100: don\'t check.')],
  mem_pause_pct: [tr('Pause when memory runs short, %'), tr('If several tasks keep the service memory above this level for ~45 s, the newest one pauses and goes on by itself when memory frees up.')],
  max_turns: [tr('Max turns per run'), tr('0: no limit.')],
  auto_retry: [tr('Auto-retry after an error'), tr('How many times to retry a failed task (continuing the same session).')],
  billing_mode: [tr('How to pay for tasks'), tr('The Max and Ultra plans include monthly API credits. If you set NIGHTSHIFT_API_KEY to a key from the linked Console organization, the queue can spend them and leave the subscription limits to you.'),
    { subscription: tr('With the subscription (5 h and weekly limits)'), api: tr('With API credits (NIGHTSHIFT_API_KEY)'), api_then_subscription: tr('API credits first, then the subscription') }],
  api_monthly_budget: [tr('API budget per cycle, $'), tr('Credit amount: Max — $100, Ultra — $200.')],
  api_cap_pct: [tr('API budget threshold, %'), ''],
  api_cycle_day: [tr('Billing cycle start day'), tr('The day of the month when the credits renew.')],
  health_interval_min: [tr('Check project statuses every, min'), ''],
  git_fetch_min: [tr('Update git from origin every, min'), tr('git fetch for projects with a remote: shows whether the server is behind GitHub. 0: only with the button.')],
  notify_events: [tr('Notify about events'), tr('Where: the Telegram bot (the card above) or the NIGHTSHIFT_WEBHOOK_URL webhook in .env.'), { done: tr('task done'), failed: tr('error'), paused: tr('paused by a limit'), waiting: tr('the queue waits for the limits') }],
};

const SETTING_GROUPS = [
  [tr('Interface'), ['ui_language']],
  [tr('Subscription limits'), ['weekly_cap', 'start_reserve', 'session_cap', 'pacing', 'unknown_usage', 'stop_at_cap', 'block_overage']],
  [tr('Limit checks'), ['probe_enabled', 'probe_max_age_min', 'probe_during_run_min', 'probe_model']],
  [tr('Schedule'), ['active_hours', 'timezone', 'max_parallel', 'session_slots', 'runs_memory_mb', 'mem_start_pct', 'mem_pause_pct']],
  [tr('Running Claude'), ['default_model', 'default_effort', 'default_permission_mode', 'max_turns', 'auto_retry', 'permission_prompts_none', 'unattended_prompt', 'continue_prompt', 'question_prompt', 'propose_prompt']],
  [tr('Billing'), ['billing_mode', 'api_monthly_budget', 'api_cap_pct', 'api_cycle_day']],
  [tr('Notifications and checks'), ['notify_events', 'notify_questions', 'telegram_answers', 'telegram_quiet_hours', 'health_interval_min', 'git_fetch_min']],
];

function telegramCard() {
  const el = h('div', { class: 'card col' });
  let timer = null, shown = '';

  async function load() {
    clearTimeout(timer);
    const d = await api('/api/telegram').catch(() => null);
    if (d && JSON.stringify(d) !== shown) { shown = JSON.stringify(d); render(d); }
    if (!closed && (!d || (d.token_set && (!d.chat_linked || !d.connected)))) timer = setTimeout(load, 3000);
  }
  let closed = false;

  function render(d) {
    const token = h('input', { type: 'password', autocomplete: 'off', placeholder: '123456789:ABC…' });
    const badge = !d.token_set ? h('span', { class: 'badge' }, tr('not connected')) : d.error ? h('span', { class: 'badge failed' }, tr('error'))
      : !d.chat_linked ? h('span', { class: 'badge paused' }, tr('one step left')) : d.connected ? h('span', { class: 'badge done' }, tr('connected')) : h('span', { class: 'badge' }, tr('connecting…'));
    const connect = h('button', { class: 'primary small', type: 'submit' }, tr('Connect'));
    const off = () => h('button', { type: 'button', class: 'small ghost danger', onclick: async () => { if (confirm(tr('Disconnect the Telegram bot?')) && await act(() => del('/api/telegram'), tr('Disconnected'))) load(); } }, tr('Disconnect'));
    fill(el, h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h2', {}, tr('Telegram bot')), badge),
      h('div', { class: 'small muted' }, tr('Sends errors, questions and Claude\'s answers. From the chat with it you can answer, stop and start tasks, and begin new sessions.')),
      d.error ? h('div', { class: 'callout err small' }, d.error) : null,
      !d.token_set ? h('form', { class: 'col', onsubmit: async e => {
        e.preventDefault();
        connect.disabled = true;
        await act(() => api('/api/telegram', { method: 'PUT', body: { token: token.value.trim() } }), tr('Bot found'));
        connect.disabled = false;
        load();
      } },
      h('ol', { class: 'small steps' },
        h('li', {}, tr('In Telegram, open '), h('a', { class: 'link', href: 'https://t.me/BotFather', target: '_blank', rel: 'noopener noreferrer' }, '@BotFather'), tr(', send /newbot and choose a name.')),
        h('li', {}, tr('Copy the token it sends and paste it here.'))),
      field(tr('Bot token'), token, tr('Kept on the server and never shown in the browser again')),
      h('div', { class: 'row' }, h('span', { class: 'spacer' }), connect)) : null,
      d.token_set && !d.chat_linked ? [
        h('div', { class: 'small' }, tr('Open the bot and press Start: the bot remembers your chat and listens only to you.')),
        h('div', { class: 'small muted' }, tr('If the link doesn\'t open, send the bot: '), h('code', {}, `/start ${d.pair_code}`)),
        h('div', { class: 'row wrap' }, d.pair_url ? h('a', { class: 'btn primary small', href: d.pair_url, target: '_blank', rel: 'noopener noreferrer' }, tr('Open the bot')) : null,
          h('span', { class: 'spacer' }), d.token_from_env ? null : off())] : null,
      d.chat_linked && d.token_set ? h('div', { class: 'row wrap' }, d.bot ? h('a', { class: 'link small', href: `https://t.me/${d.bot}`, target: '_blank', rel: 'noopener noreferrer' }, `@${d.bot}`) : null,
        h('span', { class: 'spacer' }), d.chat_from_env ? null : off(),
        h('button', { type: 'button', class: 'small', onclick: () => act(() => post('/api/telegram/test'), tr('Pushed')) }, tr('Check'))) : null);
  }

  return { el, load, destroy: () => { closed = true; clearTimeout(timer); } };
}

/* Devices: a laptop or a desktop runs tasks with the Nightshift agent; it connects with a token. */
function copyBlock(text) {
  const btn = h('button', { type: 'button', class: 'small', onclick: async () => {
    try { await navigator.clipboard.writeText(text); toast(tr('Copied'), 'ok'); } catch (_) { toast(tr('Select the text and copy it by hand')); }
  } }, tr('Copy'));
  return h('div', { class: 'col', style: 'gap:6px' }, h('pre', { class: 'code wrap mono small' }, text), h('div', { class: 'row' }, h('span', { class: 'spacer' }), btn));
}

function agentCommands(token) {
  const server = location.origin;
  const unix = `mkdir -p ~/.nightshift && curl -fsSL -H "Authorization: Bearer ${token}" ${server}/api/agent/download -o ~/.nightshift/nightshift-agent.pyz && python3 ~/.nightshift/nightshift-agent.pyz connect --server ${server} --token ${token} --dir ~/nightshift --service`;
  const win = `mkdir -Force $HOME\\.nightshift | Out-Null; curl.exe -fsSL -H "Authorization: Bearer ${token}" ${server}/api/agent/download -o $HOME\\.nightshift\\nightshift-agent.pyz; python $HOME\\.nightshift\\nightshift-agent.pyz connect --server ${server} --token ${token} --dir $HOME\\nightshift`;
  const local = /^https?:\/\/(localhost|127\.|\[::1\])/.test(server);
  return h('div', { class: 'col', style: 'gap:10px' },
    h('div', { class: 'callout warn small' }, tr('The token is shown only now. Keep it secret: whoever has it can run tasks on this device through your Nightshift.')),
    local ? h('div', { class: 'callout info small' }, tr('This page is open through localhost (an SSH tunnel?): the device needs an address it can reach, usually the HTTPS address of Nightshift. Put it instead of {server} in the commands.', { server })) : null,
    h('div', { class: 'small' }, tr('macOS or Linux, in a terminal of the device (Python 3.9+, git and Claude Code signed in with claude auth login are needed):')),
    copyBlock(unix),
    h('div', { class: 'tiny faint' }, tr('--service starts the agent with the computer (launchd on macOS, systemd on Linux). Without it the agent runs in this terminal until Ctrl+C. Projects go into ~/nightshift: change --dir if you like.')),
    h('div', { class: 'small' }, tr('Windows, in PowerShell:')),
    copyBlock(win));
}

/** The device's “screen control” switch, with what its agent said about the tools it has. */
function screenToggle(d) {
  const box = h('input', { type: 'checkbox', checked: !!d.screen, onchange: async () => {
    if (box.checked && !confirm(tr('Allow seeing and controlling the screen of “{name}”? You will be able to watch it and click and type on it here, and Claude in tasks on this device will be able to take screenshots and use the mouse and the keyboard.', { name: d.name }))) { box.checked = false; return; }
    if (!(await act(() => patch(`/api/devices/${d.id}`, { screen: box.checked })))) box.checked = !box.checked;
    refreshDevicesSoon();
  } });
  const probe = (d.info || {}).screen;
  const note = probe && d.screen ? (probe.ok ? probe.note : probe.error) : null;
  return h('div', { class: 'col', style: 'gap:2px;margin-top:6px' },
    h('label', { class: 'check small' }, box, tr('Screen: see it and control the mouse and keyboard (here and by Claude in tasks)')),
    note ? h('div', { class: `tiny ${probe.ok ? 'faint' : 'warn-text'}`, style: 'overflow-wrap:anywhere' }, note) : null);
}

/** Key names the agent understands, from a browser keyboard event (null for a lone modifier). */
function keyCombo(e) {
  const named = { Enter: 'enter', Escape: 'escape', Tab: 'tab', Backspace: 'backspace', Delete: 'delete', Home: 'home', End: 'end',
    PageUp: 'pageup', PageDown: 'pagedown', ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down', Insert: 'insert', ' ': 'space' };
  if (['Shift', 'Control', 'Alt', 'Meta', 'CapsLock', 'Dead', 'Unidentified', 'Process'].includes(e.key)) return null;
  let key = named[e.key] || (/^F\d{1,2}$/.test(e.key) ? e.key.toLowerCase() : e.key);
  const mods = [e.ctrlKey && 'ctrl', e.altKey && 'alt', e.shiftKey && 'shift', e.metaKey && 'cmd'].filter(Boolean);
  if (mods.some(m => m !== 'shift')) {
    // with a modifier the layout doesn't matter: ctrl+c is the same key in any language
    if (/^Key[A-Z]$/.test(e.code)) key = e.code.slice(3).toLowerCase();
    else if (/^Digit\d$/.test(e.code)) key = e.code.slice(5);
  }
  if (key.length === 1 && !mods.some(m => m !== 'shift')) return { text: key };
  return { keys: [...mods, key].join('+') };
}

/* The screen of a device: a picture refreshed while the page is open; clicks, scrolling and keys go to the device. */
function ScreenView(id) {
  let closed = false, live = true, timer = null, url = null, busy = false, chain = Promise.resolve();
  let typed = '', typeTimer = null, clickTimer = null, lastClick = null, down = null, wheel = { dx: 0, dy: 0, at: null, timer: null };
  const img = h('img', { class: 'screen-img', alt: '', draggable: 'false' });
  const stage = h('div', { class: 'screen-stage', tabindex: '0', title: tr('Click to focus: then the keys you press go to the device') }, img);
  const status = h('span', { class: 'tiny muted' });
  const title = h('h1', {}, tr('Screen'));
  const liveBox = h('input', { type: 'checkbox', checked: true, onchange: () => { live = liveBox.checked; if (live) shot(); } });
  const size = select([['1280', '1280 px'], ['1600', '1600 px'], ['1920', '1920 px'], ['2560', '2560 px']], '1600', { onchange: () => shot(true) });
  const text = h('input', { type: 'text', placeholder: tr('Text to type on the device') });
  const combo = h('input', { type: 'text', class: 'mono', placeholder: 'ctrl+s, cmd+tab, alt+f4', style: 'width:180px' });

  const point = e => {
    const r = img.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) };
  };
  function send(action) {
    chain = chain.then(() => post(`/api/devices/${id}/input`, action)).catch(e => toast(e.message, 'err'))
      .then(() => { if (!live) setTimeout(() => shot(true), 350); });
    return chain;
  }
  function flushTyped() {
    clearTimeout(typeTimer);
    if (typed) { const t = typed; typed = ''; send({ action: 'type', text: t }); }
  }

  async function shot(now) {
    if (closed) return;
    if (busy) return;
    clearTimeout(timer);
    busy = true;
    try {
      const res = await fetch(`/api/devices/${id}/screen?max_side=${size.value}`, { credentials: 'same-origin', headers: { 'X-Nightshift': '1' } });
      if (res.status === 401) { showLogin(); closed = true; return; }
      if (!res.ok) {
        let detail = tr('Error {status}', { status: res.status });
        try { detail = (await res.json()).detail || detail; } catch (_) { /* not JSON */ }
        fill(status, h('span', { class: 'warn-text' }, detail));
      } else {
        const blob = await res.blob();
        if (closed) return;
        const old = url;
        url = URL.createObjectURL(blob);
        img.src = url;
        if (old) setTimeout(() => URL.revokeObjectURL(old), 1000);
        fill(status, tr('Updated {time}', { time: new Date().toLocaleTimeString() }));
      }
    } catch (e) {
      fill(status, h('span', { class: 'warn-text' }, e.message));
    } finally {
      busy = false;
      if (live && !closed) timer = setTimeout(shot, document.hidden ? 4000 : now === true ? 300 : 700);
    }
  }

  img.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    e.preventDefault();
    stage.focus();
    down = point(e);
  });
  img.addEventListener('pointerup', e => {
    if (e.button !== 0 || !down) return;
    const p = point(e), start = down;
    down = null;
    flushTyped();
    if (Math.hypot(p.x - start.x, p.y - start.y) > 0.01) { send({ action: 'drag', x: start.x, y: start.y, x2: p.x, y2: p.y }); return; }
    // a second click soon after and close by is a double-click (two separate clicks would arrive too late for the OS)
    if (clickTimer && lastClick && Math.hypot(p.x - lastClick.x, p.y - lastClick.y) < 0.01) {
      clearTimeout(clickTimer); clickTimer = null; lastClick = null;
      send({ action: 'double', x: p.x, y: p.y });
      return;
    }
    lastClick = p;
    clickTimer = setTimeout(() => { clickTimer = null; lastClick = null; send({ action: 'click', x: p.x, y: p.y }); }, 260);
  });
  img.addEventListener('pointercancel', () => { down = null; });
  img.addEventListener('contextmenu', e => { e.preventDefault(); const p = point(e); flushTyped(); send({ action: 'right', x: p.x, y: p.y }); });
  img.addEventListener('auxclick', e => { if (e.button === 1) { e.preventDefault(); const p = point(e); send({ action: 'middle', x: p.x, y: p.y }); } });
  img.addEventListener('wheel', e => {
    e.preventDefault();
    wheel.dx += e.deltaX; wheel.dy += e.deltaY; wheel.at = point(e);
    if (wheel.timer) return;
    wheel.timer = setTimeout(() => {
      const step = v => (Math.abs(v) < 1 ? 0 : Math.sign(v) * Math.max(1, Math.round(Math.abs(v) / 100)));
      const dx = step(wheel.dx), dy = step(wheel.dy), at = wheel.at;
      wheel = { dx: 0, dy: 0, at: null, timer: null };
      if (dx || dy) send({ action: 'scroll', x: at.x, y: at.y, dx: Math.max(-50, Math.min(50, dx)), dy: Math.max(-50, Math.min(50, dy)) });
    }, 150);
  }, { passive: false });
  stage.addEventListener('keydown', e => {
    const k = keyCombo(e);
    if (!k) return;
    e.preventDefault();
    if (k.text !== undefined) {
      typed += k.text;
      clearTimeout(typeTimer);
      typeTimer = setTimeout(flushTyped, 300);
      return;
    }
    flushTyped();
    send({ action: 'key', keys: k.keys });
  });

  const keyBtn = (label, keys, hint) => h('button', { class: 'small', type: 'button', title: hint || keys, onclick: () => { flushTyped(); send({ action: 'key', keys }); } }, label);
  const el = h('div', {},
    h('div', { class: 'page-head' }, h('div', { class: 'grow' }, title,
      h('div', { class: 'sub' }, tr('Click, double-click, right-click, drag and scroll on the picture. Click it once, and the keys you press go to the device.'))),
      h('a', { class: 'btn small', href: '#/settings' }, tr('← Devices'))),
    h('div', { class: 'card col', style: 'gap:10px' },
      h('div', { class: 'row wrap', style: 'gap:10px' },
        h('label', { class: 'check small' }, liveBox, tr('Live')),
        h('button', { class: 'small', type: 'button', onclick: () => shot(true) }, tr('Refresh')),
        h('div', { style: 'width:120px' }, size),
        h('span', { class: 'spacer' }), status),
      stage,
      h('div', { class: 'row wrap', style: 'gap:6px' },
        keyBtn('Esc', 'escape'), keyBtn('Tab', 'tab'), keyBtn('Enter', 'enter'), keyBtn('⌫', 'backspace'), keyBtn('Del', 'delete'),
        keyBtn('←', 'left'), keyBtn('↑', 'up'), keyBtn('↓', 'down'), keyBtn('→', 'right'),
        keyBtn('PgUp', 'pageup'), keyBtn('PgDn', 'pagedown'), keyBtn('Home', 'home'), keyBtn('End', 'end')),
      h('form', { class: 'row wrap', style: 'gap:6px', onsubmit: e => { e.preventDefault(); if (text.value) { send({ action: 'type', text: text.value }); text.value = ''; } } },
        h('div', { class: 'grow', style: 'min-width:200px' }, text), h('button', { class: 'small', type: 'submit' }, tr('Type'))),
      h('form', { class: 'row wrap', style: 'gap:6px', onsubmit: e => { e.preventDefault(); if (combo.value.trim()) send({ action: 'key', keys: combo.value.trim() }); } },
        combo, h('button', { class: 'small', type: 'submit' }, tr('Press')),
        h('span', { class: 'tiny faint' }, tr('A shortcut: modifiers ctrl, shift, alt, cmd (the Windows key on Windows) and a key')))));

  async function load() {
    await refreshDevices();
    const d = (S.devices || []).find(x => x.id === id);
    if (!d) { fill(el, empty(tr('Device not found'), '')); closed = true; return; }
    fill(title, tr('Screen'), ': 💻 ', d.name);
    if (!d.screen) {
      fill(stage, empty(tr('Screen control is off'), tr('Turn it on for this device in Settings → Devices.')));
      closed = true;
      return;
    }
    shot(true);
  }
  const onVisible = () => { if (!document.hidden && live && !closed && !busy) shot(true); };
  document.addEventListener('visibilitychange', onVisible);
  return { el, load, destroy: () => {
    closed = true; clearTimeout(timer); clearTimeout(clickTimer); clearTimeout(typeTimer);
    document.removeEventListener('visibilitychange', onVisible);
    if (url) URL.revokeObjectURL(url);
  } };
}

function devicesCard() {
  const el = h('div', { class: 'card col' });
  const created = h('div');
  let shownToken = null;

  function deviceItem(d) {
    const status = d.online ? h('span', { class: 'badge done' }, tr('online')) : h('span', { class: 'badge' }, tr('offline'));
    const tokenBox = h('div');
    const pausedBadge = d.paused ? h('span', { class: 'badge paused', title: tr('Nothing runs here until you resume it') }, tr('paused')) : null;
    return h('div', { class: 'item', style: 'align-items:flex-start' },
      h('span', { class: `dot ${d.online ? 'ok' : ''}`, style: 'margin-top:6px' }),
      h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 'row wrap', style: 'gap:6px' }, h('b', {}, '💻 ', d.name), status, pausedBadge,
          d.outdated ? h('span', { class: 'badge warn', title: tr('It updates itself between tasks') }, tr('agent {v}', { v: d.agent_version })) : null,
          d.running ? h('a', { class: 'badge running', href: `#/t/${d.running.task_id}` }, d.running.title) : null),
        h('div', { class: 'tiny muted', style: 'overflow-wrap:anywhere' },
          [d.platform, d.info && d.info.hostname, d.root ? tr('projects in {root}', { root: d.root }) : null, d.claude_version ? `Claude Code ${d.claude_version}` : null].filter(Boolean).join(' · ') || tr('not connected yet'),
          d.last_seen ? [' · ', rel(d.last_seen, tr('seen '))] : ''),
        screenToggle(d),
        tokenBox),
      h('div', { class: 'row', style: 'gap:2px' },
        machinePauseBtn(d, load),
        d.screen ? h('a', { class: 'btn small', href: `#/screen/${d.id}`, title: tr('See the screen of the device and control it') }, tr('🖥 Screen')) : null,
        iconBtn('✎', tr('Rename'), async () => { const name = prompt(tr('Device name'), d.name); return name && name.trim() ? patch(`/api/devices/${d.id}`, { name: name.trim() }) : null; }, load),
        h('button', { class: 'small ghost', title: tr('A new token and the connection command; the old token stops working'), onclick: async () => {
          if (!confirm(tr('Make a new token for “{name}”? The agent with the old one is disconnected.', { name: d.name }))) return;
          const r = await act(() => post(`/api/devices/${d.id}/token`));
          if (r) fill(tokenBox, h('div', { style: 'margin-top:10px' }, agentCommands(r.token)));
        } }, tr('New token')),
        iconBtn('✕', tr('Remove'), async () => (confirm(tr('Remove the device “{name}”? Its queued tasks leave the queue, the files on it stay.', { name: d.name })) ? del(`/api/devices/${d.id}`) : null), load, 'danger')));
  }

  function serverItem() {
    const paused = !!(S.status && S.status.server_paused);
    const running = ((S.status && S.status.running) || []).filter(r => !r.device_id);
    return h('div', { class: 'item', style: 'align-items:flex-start' },
      h('span', { class: 'dot ok', style: 'margin-top:6px' }),
      h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 'row wrap', style: 'gap:6px' }, h('b', {}, '🖥 ', tr('Server')),
          paused ? h('span', { class: 'badge paused', title: tr('Nothing runs here until you resume it') }, tr('paused')) : null,
          running.map(r => h('a', { class: 'badge running', href: `#/t/${r.task_id}` }, r.title))),
        h('div', { class: 'tiny muted' }, tr('Here, in Nightshift. A pause holds the tasks and sessions of this machine only; devices go on.'))),
      h('div', { class: 'row', style: 'gap:2px' }, machinePauseBtn(null, load)));
  }

  function render(list) {
    const name = h('input', { type: 'text', placeholder: tr('For example: MacBook') });
    const addBtn = h('button', { class: 'primary small', type: 'submit' }, tr('Add a device'));
    fill(el,
      h('div', { class: 'card-head', style: 'margin-bottom:0' }, h('h2', {}, tr('Devices'))),
      h('div', { class: 'small muted' }, tr('Your computers can run tasks too: a big project (a Godot game, for example) lives and runs on the laptop, while the tasks, the logs and the results are here. Choose where a task runs in the task itself or as the project default. The .env, the Claude sessions and the material from claude.ai are kept on the server, so another computer works with just its token.')),
      h('div', { class: 'list' }, serverItem(), list.map(deviceItem)),
      h('form', { class: 'row wrap', onsubmit: async e => {
        e.preventDefault();
        if (!name.value.trim()) { name.focus(); return; }
        addBtn.disabled = true;
        const r = await act(() => post('/api/devices', { name: name.value.trim() }), tr('Device added'));
        addBtn.disabled = false;
        if (!r) return;
        shownToken = r.token;
        name.value = '';
        await load();
      } }, h('div', { class: 'grow', style: 'min-width:200px' }, name), addBtn),
      created);
    if (shownToken) fill(created, h('div', { style: 'margin-top:4px' }, h('h3', {}, tr('Connect the device')), agentCommands(shownToken)));
  }

  async function load() {
    await refreshDevices();
    render(S.devices || []);
  }

  return { el, load, onDevices: list => { if (!el.contains(document.activeElement)) render(list); } };
}

function SettingsView() {
  const el = h('div', {}, loading());
  const telegram = telegramCard();
  const devicesBox = devicesCard();
  let initial = null;
  const controls = {};

  function control(key, spec, value) {
    const [, , choices] = SETTING_META[key] || [];
    if (spec.type === 'bool') return h('input', { type: 'checkbox', checked: Boolean(value) });
    if (spec.type === 'int' || spec.type === 'float') return h('input', { type: 'number', value, min: spec.extra[0], max: spec.extra[1], step: spec.type === 'int' ? 1 : 0.5 });
    if (spec.type === 'choice') return select(spec.extra.map(v => [v, (choices && choices[v]) || v || tr('default')]), value);
    if (spec.type === 'text') return h('textarea', { rows: 4, value });
    if (spec.type === 'list') {
      const box = h('div', { class: 'col', style: 'gap:6px' });
      Object.entries(choices || {}).forEach(([v, label]) => add(box, h('label', { class: 'check' }, h('input', { type: 'checkbox', value: v, checked: (value || []).includes(v) }), label)));
      return box;
    }
    return h('input', { type: 'text', value: value ?? '' });
  }

  function read(key, spec) {
    const c = controls[key];
    if (spec.type === 'bool') return c.checked;
    if (spec.type === 'int') return parseInt(c.value, 10);
    if (spec.type === 'float') return parseFloat(c.value);
    if (spec.type === 'list') return [...c.querySelectorAll('input:checked')].map(i => i.value);
    return c.value;
  }

  async function load() {
    const d = await api('/api/settings');
    initial = d.settings;
    const save = h('button', { class: 'primary', type: 'submit' }, tr('Save'));
    const groups = SETTING_GROUPS.map(([title, keys]) => {
      const fields = keys.map(key => {
        const spec = d.spec[key];
        const [label, hint] = SETTING_META[key] || [key, ''];
        controls[key] = control(key, spec, d.settings[key]);
        if (spec.type === 'bool') return h('div', { class: 'wide' }, h('label', { class: 'check' }, controls[key], label), hint ? h('div', { class: 'tiny faint', style: 'margin:2px 0 0 24px' }, hint) : null);
        const wide = spec.type === 'text' || key === 'default_permission_mode' || key === 'billing_mode' || key === 'pacing';
        return h('div', { class: wide ? 'wide' : '' }, field(label, controls[key], hint));
      });
      let extra = null;
      if (title === tr('Billing')) extra = h('div', { class: `callout ${d.api_key_set ? 'ok' : 'info'} small`, style: 'margin-top:12px' },
        d.api_key_set ? tr('NIGHTSHIFT_API_KEY is set.') : tr('NIGHTSHIFT_API_KEY is not set: tasks always run on the subscription.'));
      if (title === tr('Notifications and checks')) extra = h('div', { class: 'small muted', style: 'margin-top:12px' },
        d.notify_channels.length ? tr('Channels: {v0}', { v0: d.notify_channels.join(', ') }) : tr('No channels set up: connect the Telegram bot above or set NIGHTSHIFT_WEBHOOK_URL in .env.'));
      return h('div', { class: 'card' }, h('h2', { style: 'margin-bottom:14px' }, title), h('div', { class: 'form-grid' }, fields), extra);
    });
    fill(el, 
      h('div', { class: 'page-head' }, h('div', { class: 'grow' }, h('h1', {}, tr('Settings')), h('div', { class: 'sub' }, tr('General queue rules. Project settings are on the project\'s “Settings” tab.')))),
      h('div', { style: 'margin-bottom:16px' }, telegram.el),
      h('div', { style: 'margin-bottom:16px' }, devicesBox.el),
      h('form', {
        class: 'col', style: 'gap:16px',
        onsubmit: async e => {
          e.preventDefault();
          const changes = {};
          for (const [key, spec] of Object.entries(d.spec)) {
            if (!controls[key]) continue;
            const value = read(key, spec);
            if (JSON.stringify(value) !== JSON.stringify(initial[key])) changes[key] = value;
          }
          if (!Object.keys(changes).length) { toast(tr('Nothing to save')); return; }
          save.disabled = true;
          const r = await act(() => patch('/api/settings', changes), tr('Settings saved'));
          save.disabled = false;
          if (r && 'ui_language' in changes) { location.reload(); return; } // the page comes in the new language
          if (r) { initial = r.settings; refreshStatus(); }
        },
      }, groups,
      h('div', { class: 'card' }, h('h2', { style: 'margin-bottom:12px' }, tr('Server')), h('dl', { class: 'kv small' },
        h('dt', {}, 'Claude Code'), h('dd', { class: 'mono' }, d.claude_bin),
        h('dt', {}, tr('Data')), h('dd', { class: 'mono' }, d.data_dir),
        h('dt', {}, tr('Projects folder')), h('dd', { class: 'mono' }, d.projects_root || tr('not set (NIGHTSHIFT_PROJECTS_ROOT)')))),
      h('div', { class: 'row', style: 'position:sticky;bottom:0;padding:12px 0;background:linear-gradient(transparent, var(--bg) 40%)' },
        h('button', { type: 'button', class: 'ghost', onclick: async () => { await post('/api/logout'); location.reload(); } }, tr('Sign out')),
        h('span', { class: 'spacer' }), save)));
    telegram.load();
    devicesBox.load();
  }

  return { el, load, destroy: telegram.destroy, onDevices: devicesBox.onDevices };
}

/* ================================================================ login & boot */
function showLogin() {
  if (S.loginShown) return;
  S.loginShown = true;
  if (S.sse) { S.sse.close(); S.sse = null; }
  const input = h('input', { type: 'password', placeholder: tr('Password'), autocomplete: 'current-password' });
  const error = h('div', { class: 'callout err small hidden' });
  const submit = h('button', { class: 'primary', type: 'submit' }, tr('Sign in'));
  fill(document.body, h('div', { class: 'login' }, h('div', { class: 'card col', style: 'gap:14px' },
    h('div', { class: 'brand', style: 'padding:0' }, h('img', { src: '/favicon.svg', alt: '' }), h('div', {}, h('b', {}, 'Nightshift'), h('span', {}, tr('a task queue for Claude Code')))),
    h('form', {
      class: 'col',
      onsubmit: async e => {
        e.preventDefault();
        submit.disabled = true;
        try {
          await post('/api/login', { password: input.value });
          S.loginShown = false;
          boot();
        } catch (ex) {
          error.textContent = ex.message;
          error.classList.remove('hidden');
          submit.disabled = false;
        }
      },
    }, input, error, submit),
    h('div', { class: 'tiny faint' }, tr('The password is set by the NIGHTSHIFT_PASSWORD variable. Without it, a temporary password is in data/initial-password.txt on the server.')))));
  input.focus();
}

async function boot() {
  try { S.me = await api('/api/me'); } catch (e) {
    fill(document.body, h('div', { class: 'login' }, h('div', { class: 'callout err' }, tr('Server unavailable: {message}', { message: e.message }))));
    return;
  }
  if (S.me.auth_enabled && !S.me.authenticated) { showLogin(); return; }
  shell();
  connectSSE();
  await Promise.all([refreshStatus(), refreshProjects(), refreshDevices()]);
  route();
}

window.addEventListener('hashchange', () => { if (!S.loginShown) route(); });
boot();

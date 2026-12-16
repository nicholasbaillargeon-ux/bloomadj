import { h, f, dir, api, hideTip, onTick, tick, flash, liveSymbols } from './lib.js';
import { FN, GROUPS } from './screens.js';

const $ = id => document.getElementById(id), line = $('line'), sugg = $('sugg');
const PUBLIC = 'public' in document.documentElement.dataset, KEY = PUBLIC ? 'bloomadj.public' : 'bloomadj.v1', DEMO = 'demo' in document.documentElement.dataset, START = ['HOME', 'SPY GP', DEMO ? 'NVLO DES' : 'TOP', 'W', 'WEI', 'GC'];
const saved = (() => { try { return JSON.parse(localStorage[KEY]); } catch { return null; } })() || {};
let panes = [], active = 0, count = [1, 2, 4, 6].includes(saved.count) ? saved.count : 4;
const SUFFIX = new Set(['US', 'EQUITY', 'INDEX', 'CURNCY', 'COMDTY', '<GO>']);

// Plain English goes to ASK: an explicit "ASK ...", a question mark, or a sentence that opens like a question
const QUESTION = /^(why|what|what's|how|which|when|who|where|compare|is|are|did|does|do|should|will|can|explain|tell|show|summari[sz]e)\s/i;
export const isQuestion = t => /^ask\s+\S/i.test(t) || (/\?$/.test(t) && /\s/.test(t)) || (QUESTION.test(t) && t.split(/\s+/).length > 2);

// "AAPL GP" | "GP" | "AAPL" | "BT SMA_CROSS QQQ" -> {fn, sym, args}
export function parse(text, cur) {
  if (isQuestion(text.trim())) return { fn: 'ASK', sym: cur, args: [text.trim().replace(/^ask\s+/i, '')] };
  const raw = text.trim().toUpperCase().split(/[\s,]+/).filter(Boolean);
  const forced = raw.length > 1 && SUFFIX.has(raw[1]);             // "W US" means the ticker W
  const t = raw.filter((x, i) => i === 0 || !SUFFIX.has(x));
  if (!t.length) return null;
  const isFn = x => Object.hasOwn(FN, x);
  if (t.length > 1 && isFn(t[1]) && FN[t[1]].sec) return { fn: t[1], sym: t[0], args: t.slice(2) };
  if (!forced && isFn(t[0])) { const F = FN[t[0]]; return F.sec ? { fn: t[0], sym: t[1] || cur || 'SPY', args: t.slice(2) } : { fn: t[0], sym: cur, args: t.slice(1) }; }
  if (t.length > 1 && isFn(t.at(-1))) return { fn: t.at(-1), sym: t[0], args: t.slice(0, -1) };
  return { fn: 'DES', sym: t[0], args: [] };
}

class Pane {
  constructor(i) {
    this.i = i; this.link = saved.links?.[i] || ''; this.hist = []; this.prev = new Map();
    this.el = h('section.pane', { 'aria-label': `Pane ${i + 1}`, onpointerdown: () => focusPane(i) });
    this.back = h('button', { title: 'Back', 'aria-label': 'Back', disabled: true, onclick: () => this.goBack() }, '‹');
    this.chain = h('button.lnk', { onclick: e => { e.stopPropagation(); this.setLink(['A', 'B', 'C', ''][['', 'A', 'B', 'C'].indexOf(this.link)]); } }); this.setLink(this.link, true);
    this.bar = h('div.bar'); this.tabs = h('div.tabs'); this.body = h('div.body', { tabIndex: -1 }); this.foot = h('div.meta'); this.load = h('div', { style: { height: '2px', flex: 'none' } });
    this.el.append(this.bar, this.tabs, this.load, this.body, this.foot);
  }
  // Panes in the same group follow each other's security
  setLink(g, quiet) { this.link = g; this.chain.dataset.g = g; this.chain.textContent = g || '∞'; const t = g ? `Linked: group ${g}. Click for the next group` : 'Not linked. Click to link this pane to others'; this.chain.title = t; this.chain.setAttribute('aria-label', t); if (!quiet) save(); }
  lead(sym) { if (this.link && sym) for (const p of panes) if (p !== this && p.link === this.link && FN[p.fn]?.sec && p.sym !== sym) p.run(`${sym} ${p.fn}`, true, Object.fromEntries((FN[p.fn].keep || []).map(k => [k, p.state?.[k]]).filter(x => x[1] !== undefined)), true); }
  run(cmd, push = true, state = {}, led = false) {
    const p = parse(cmd, this.sym); if (!p) return;
    if (push && this.cmd) this.hist.push([this.cmd, this.state]);
    this.sym = p.sym; this.fn = p.fn; this.args = p.args; this.cmd = [FN[p.fn].sec ? p.sym : '', p.fn, ...p.args].filter(Boolean).join(' '); this.state = state; this.items = []; this.prev = new Map();
    this.el.dataset.cmd = this.cmd; this.open(); save(); if (!led && FN[p.fn].sec) this.lead(p.sym);
  }
  goBack() { const x = this.hist.pop(); if (x) this.run(x[0], false, x[1]); }
  open() {
    this.ctx?.dispose?.(); this.ctx = null; hideTip(); const F = FN[this.fn];
    this.back.disabled = !this.hist.length;
    this.bar.replaceChildren(h('span.no', {}, this.i + 1), this.chain, this.back, F.sec ? h('span.sec', { style: { paddingLeft: '6px' } }, this.sym) : '', h('span.fn', {}, this.fn), h('span.ttl', {}, F.name), h('button', { title: 'Reload', 'aria-label': 'Reload', onclick: () => this.draw() }, '⟳'), h('button', { title: 'Zoom this pane', 'aria-label': 'Zoom this pane', onclick: () => { focusPane(this.i); zoom(); } }, '⤢'));
    this.tabs.hidden = !F.sec;
    if (F.sec) this.tabs.replaceChildren(...Object.entries(FN).filter(([, x]) => x.sec).map(([k, x]) => h('button', { class: k === this.fn ? 'on' : '', title: x.name, onclick: () => this.run(`${this.sym} ${k}`) }, k)));
    this.body.className = 'body' + (F.flush ? ' flush' : ''); this.body.replaceChildren(); this.body.scrollTop = 0; this.foot.replaceChildren(); this.draw(); ctxLabel();
  }
  async draw(quiet) {
    const id = this.tick = (this.tick || 0) + 1, F = FN[this.fn], cmd = this.cmd; clearTimeout(this.timer); if (!quiet) this.load.className = 'load';
    const live = () => id === this.tick && cmd === this.cmd, pane = this;
    const c = this.ctx ||= { pane, prev: this.prev, el: this.body, dispose: null, go: (x, e) => { const t = parse(x, pane.sym); if (pane.link && !FN[pane.fn].sec && FN[t?.fn]?.sec && !e?.shiftKey && panes.some(p => p !== pane && p.link === pane.link && FN[p.fn].sec)) return pane.lead(t.sym);   // a linked list drives the panes beside it
      const to = e?.shiftKey && count > 1 ? panes[(pane.i + 1) % count] : pane; to.run(x); focusPane(to.i); }, reload: () => pane.draw(), beside: x => { const to = count > 1 ? panes[(pane.i + 1) % count] : pane; to.run(x); }, term: { snapshot, apply, health: () => health } };
    Object.assign(c, { sym: this.sym, state: this.state, args: this.args });
    c.meta = m => { if (live()) this.foot.replaceChildren(m.stale ? h('span.stale', { title: m.error || '' }, 'STALE') : '', h('span', {}, m.source), h('span', {}, m.as_of ? `as of ${f.when(m.as_of)}` : ''), m.stale && m.error ? h('span', {}, m.error) : ''); };
    c.get = async p => { const r = await api(p); if (!live()) throw new DOMException('superseded', 'AbortError'); c.meta(r.meta || {}); return r.data; };
    try { await F.run(c); } catch (e) { if (e.name !== 'AbortError' && live()) { if (quiet) this.foot.replaceChildren(h('span.stale', {}, 'STALE'), h('span', {}, e.message)); else { console.warn(cmd, e.message); this.fail(e, F); } } }
    if (live()) { this.load.className = ''; if (F.every) { const again = () => { this.timer = setTimeout(() => document.hidden ? again() : this.draw(true), F.every * 1000); }; again(); } }
  }
  async fail(e, F) {
    const box = h('div.msg', {}, h('b', {}, /public demo/.test(e.message) ? 'Not in the demo' : e.feed ? 'This feed is not answering' : 'Nothing to show'), e.message, e.feed && !/public demo/.test(e.message) ? h('p.gap', {}, h('button.btn', { onclick: () => this.draw() }, 'Try again')) : ''); this.ctx?.dispose?.(); this.body.replaceChildren(box);
    if (F.sec && !e.feed) { const r = await api('search?q=' + encodeURIComponent(this.sym)).catch(() => ({ data: [] })), alt = r.data.filter(x => x.symbol !== this.sym).slice(0, 6); if (alt.length) box.append(h('div.gap', {}, h('span', {}, 'Did you mean'), alt.map(x => h('div', {}, h('button.sym', { onclick: () => this.run(`${x.symbol} ${this.fn}`) }, x.symbol), ' ', x.name)))); }
  }
}

function save() { localStorage[KEY] = JSON.stringify({ count, cmds: panes.map(p => p.cmd), links: panes.map(p => p.link) }); const a = panes[active]; if (a) history.replaceState(null, '', '#' + encodeURIComponent(a.cmd)); }
function ctxLabel() { const p = panes[active]; $('ctx').textContent = p ? `${active + 1}>${FN[p.fn]?.sec ? ' ' + p.sym : ''}` : ''; }
function focusPane(i) { if (i >= count) return; active = i; panes.forEach((p, j) => p.el.classList.toggle('on', j === i)); ctxLabel(); save(); }
function zoom() { $('panes').classList.toggle('zoom'); }
function layout(n) {
  count = n; $('panes').dataset.n = n; $('panes').classList.remove('zoom');
  while (panes.length < n) { const p = new Pane(panes.length); panes.push(p); $('panes').append(p.el); p.run(saved.cmds?.[p.i] || START[p.i], false, { restored: 1 }, true); }
  while (panes.length > n) { const p = panes.pop(); (saved.cmds ||= [])[p.i] = p.cmd; (saved.links ||= [])[p.i] = p.link; p.tick = -1; clearTimeout(p.timer); p.ctx?.dispose?.(); p.el.remove(); }
  for (const b of $('layouts').querySelectorAll('[data-n]')) b.setAttribute('aria-pressed', String(+b.dataset.n === n)); focusPane(Math.min(active, n - 1));
}
const snapshot = () => ({ count, cmds: panes.map(p => p.cmd), links: panes.map(p => p.link) });
function apply(l) {
  const cur = panes[active]?.sym, n = innerWidth <= 820 ? 1 : l.count;
  const cmds = l.cmds.map(c => !l.mine && cur && FN[parse(c)?.fn]?.sec && l.links.some(Boolean) ? c.replace(/^\S+/, cur) : c);       // a built-in layout opens on the security you were looking at
  saved.cmds = cmds; saved.links = l.links; const had = panes.length; layout(n);
  panes.slice(0, had).forEach((p, i) => { p.setLink(l.links[i] || '', true); p.run(cmds[i], true, { restored: 1 }, true); }); focusPane(0);
}

// ---- command line
const past = []; let at = 0, opts = [], sel = -1, seq = 0, timer;
const closeSugg = () => { sugg.hidden = true; sel = -1; opts = []; seq++; clearTimeout(timer); line.setAttribute('aria-expanded', 'false'); };
line.addEventListener('input', () => line.classList.toggle('plain', /^ask\s/i.test(line.value) || isQuestion(line.value.trim())));
function submit(text) {
  line.classList.remove('plain'); const t = text.trim(); if (!t) return; const p = panes[active]; closeSugg(); line.value = ''; past.push(t); at = past.length;
  if (/^\d{1,2}$/.test(t) && p.items?.[t - 1]) p.items[t - 1](); else p.run(t);
}
async function suggest() {
  const v = line.value.trim().toUpperCase(), id = ++seq; if (!v || /^\d+$/.test(v) || isQuestion(line.value.trim())) return closeSugg();
  const parts = v.split(/\s+/), last = parts.at(-1), head = parts.slice(0, -1).join(' ');
  const fns = Object.entries(FN).filter(([k, x]) => x.group && (k.startsWith(last) || (last.length > 2 && x.name.toUpperCase().includes(last)))).filter(([, x]) => !head || x.sec).slice(0, 6).map(([k, x]) => ({ cmd: (head ? head + ' ' : '') + k, code: k, name: x.name, kind: 'Function' }));
  const paint = list => { if (id !== seq) return; opts = list; sel = -1; sugg.replaceChildren(...list.map((o, i) => h('li', { role: 'option', id: 'o' + i, onpointerdown: e => { e.preventDefault(); submit(o.cmd); } }, h('b', {}, o.code), h('span', {}, o.name), h('i', {}, o.kind)))); sugg.hidden = !list.length; line.setAttribute('aria-expanded', String(!!list.length)); };
  paint(fns); if (head && Object.hasOwn(FN, parts[0]) === false) return;
  clearTimeout(timer); timer = setTimeout(async () => { try { const r = await api('search?q=' + encodeURIComponent(last)); paint([...fns.slice(0, 4), ...r.data.map(x => ({ cmd: (head ? head + ' ' : '') + x.symbol + (head ? '' : ' US'), code: x.symbol, name: x.name, kind: x.type }))]); } catch { } }, 120);
}
line.addEventListener('input', suggest); line.addEventListener('blur', closeSugg);
line.addEventListener('keydown', e => {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const d = e.key === 'ArrowDown' ? 1 : -1;
    if (opts.length) { sel = (sel + d + opts.length + (sel < 0 && d < 0 ? 1 : 0)) % opts.length; [...sugg.children].forEach((x, i) => x.setAttribute('aria-selected', String(i === sel))); sugg.children[sel].scrollIntoView({ block: 'nearest' }); line.setAttribute('aria-activedescendant', 'o' + sel); }
    else if (past.length) { at = Math.max(0, Math.min(past.length, at + d)); line.value = past[at] || ''; } }
  else if (e.key === 'Escape') { if (!sugg.hidden) closeSugg(); else line.value = ''; }
  else if (e.key === 'Tab' && opts.length && !e.shiftKey) { e.preventDefault(); line.value = opts[Math.max(sel, 0)].cmd.replace(/ US$/, '') + ' '; suggest(); }
});
$('cmd').addEventListener('submit', e => { e.preventDefault(); submit(sel >= 0 ? opts[sel].cmd : line.value); });
addEventListener('keydown', e => {
  const typing = /INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName);
  if (e.altKey && /^Digit[1-6]$/.test(e.code)) { e.preventDefault(); focusPane(+e.code[5] - 1); line.focus(); }
  else if (e.altKey && e.key === 'ArrowLeft') { e.preventDefault(); panes[active].goBack(); }
  else if (e.altKey && e.code === 'KeyZ') { e.preventDefault(); zoom(); }
  else if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey) { if (e.key === '/') { e.preventDefault(); line.focus(); } else if (/^[a-z0-9^$]$/i.test(e.key)) line.focus(); }
});

// ---- chrome
$('brand').onclick = () => panes[active].run('HELP');
$('menus').append(...GROUPS.slice(0, 5).map(g => h('button', { onclick: () => panes[active].run('MENU ' + g.toUpperCase()) }, g)));
$('lay').onclick = () => panes[active].run('LAYT');
$('layouts').addEventListener('click', e => { if (e.target.dataset.n) layout(+e.target.dataset.n); });
const TAPE = [['^GSPC', 'S&P'], ['^NDX', 'NDX'], ['^RUT', 'RTY'], ['^VIX', 'VIX'], ['^TNX', '10Y'], ['DX-Y.NYB', 'DXY'], ['EURUSD=X', 'EUR'], ['USDJPY=X', 'JPY'], ['GC=F', 'Gold'], ['CL=F', 'WTI'], ['BTC-USD', 'BTC'], ['^N225', 'Nikkei'], ['^FTSE', 'FTSE']];
$('tape').replaceChildren(...TAPE.map(([s, n]) => { const px = h('span.num', {}, '–'), ch = h('span.num'); let was;
  return onTick(s, h('button', { title: n, onclick: () => panes[active].run(s + ' GP') }, h('span', {}, n), px, ch), q => { if (q.last != null) { px.textContent = f.px(q.last); if (was != null && was !== q.last) flash(px, q.last > was); was = q.last; } if (q.pct != null) { ch.textContent = f.pc(q.pct); ch.className = 'num ' + dir(q.pct); } }); }));

// ---- one stream for the whole page; the server asks Yahoo once for all of it
const sid = [...crypto.getRandomValues(new Uint8Array(8))].map(x => x.toString(16).padStart(2, 0)).join('');
let es = null, sent = '', heard = 0;
const wanted = () => liveSymbols().sort().slice(0, 300).join(',');
function connect() { es?.close(); sent = wanted(); es = new EventSource(`api/stream?id=${sid}&symbols=${encodeURIComponent(sent)}`); const first = sent;
  es.onopen = () => { sent = first; }; es.onmessage = e => { const d = JSON.parse(e.data); if (d.alert) return toast(d.alert.title, d.alert.body); heard = Date.now(); tick(d.q); const m = d.meta; led(m.stale ? 'bad' : '', m.stale ? 'Quotes are stale' : health.demo ? 'Simulated quotes, streaming' : 'Quotes streaming, up to 15 min delayed'); }; }
async function sync() {
  if (document.hidden) { if (es) { es.close(); es = null; } return; }
  if (!es || es.readyState === 2) return connect();
  const w = wanted(); if (w !== sent && es.readyState === 1) { sent = w; const r = await api('stream/' + sid, { method: 'PUT', json: { symbols: w } }).catch(() => null); if (r && !r.ok) connect(); }
  if (heard && Date.now() - heard > 60000) led('bad', 'Quotes stopped; reconnecting');
}
setInterval(sync, 1500); document.addEventListener('visibilitychange', sync);
function toast(t, b) { const x = h('div', {}, h('b', {}, t), h('button', { 'aria-label': 'Dismiss', onclick: () => x.remove() }, '✕'), h('span', {}, b)); $('toasts').append(x); setTimeout(() => x.remove(), 20000); }
let health = {};
api('health').then(r => { health = r; if (r.public) { $('demo').hidden = false; $('demo').replaceChildren(h('b', {}, 'Public copy. '), 'Real market data, up to 15 minutes delayed. Your watchlist, portfolio, alerts and layouts belong to this browser and are deleted after 30 days unused. ', h('a', { href: 'https://github.com/nicholasbaillargeon-ux/bloomadj' }, 'Source'), ' · ', h('a', { href: '/' }, 'Back to the showcase')); } if (r.demo) { $('demo').hidden = false; $('demo').replaceChildren(h('b', {}, 'Public demo. '), 'Prices are simulated and the companies are invented. Only the Treasury curve and the backtest report (BTR) are real. ', h('a', { href: 'https://github.com/nicholasbaillargeon-ux/bloomadj' }, 'Source'), ' · ', h('a', { href: '/' }, 'Back to the showcase')); } }).catch(() => 0);
const led = (c, t) => $('led').replaceChildren(h('i.dot', { class: c }), t);
const clock = () => $('clocks').replaceChildren(...[['NY', 'America/New_York'], ['LON', 'Europe/London'], ['TKY', 'Asia/Tokyo']].map(([n, z]) => h('span', {}, n + ' ', h('b', {}, new Date().toLocaleTimeString('en-GB', { timeZone: z, hour: '2-digit', minute: '2-digit', second: n === 'NY' ? '2-digit' : undefined })))));
setInterval(clock, 1000); clock();

if (innerWidth <= 820) count = 1;
let first = ''; try { first = decodeURIComponent(location.hash.slice(1)); } catch { }
if (first && saved.cmds) { if (!saved.cmds.includes(first)) saved.cmds[0] = first; }   // a shared link, not our own reload
 else if (first) saved.cmds = [first, ...START.slice(1)];
layout(count); sync(); if (innerWidth > 820) line.focus();
window.terminal = { panes, run: c => panes[active].run(c), parse };

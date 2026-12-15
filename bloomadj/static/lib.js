// DOM, formatting, fetch and chart helpers. Everything is written with textContent, never innerHTML.
export const h = (tag, attrs = {}, ...kids) => {
  const [t, ...cls] = tag.split('.');
  const el = document.createElement(t || 'div');
  if (cls.length) el.className = cls.join(' ');
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className += ' ' + v;
    else if (k === 'style' && typeof v === 'object') for (const [p, x] of Object.entries(v)) p.startsWith('--') ? el.style.setProperty(p, x) : el.style[p] = x;
    else if (k in el && k !== 'list' && typeof v !== 'string') el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...kids.flat(3).filter(k => k != null && k !== false));
  return el;
};
const NS = 'http://www.w3.org/2000/svg';
export const s = (tag, a = {}, ...kids) => { const e = document.createElementNS(NS, tag); for (const k in a) if (a[k] != null) e.setAttribute(k, a[k]); e.append(...kids.flat().filter(x => x != null)); return e; };

const ok = v => v != null && Number.isFinite(+v);
export const f = {
  n: (v, dp) => { const d = Number.isInteger(dp) ? dp : 2; return ok(v) ? (+v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }).replace('-', '−') : '–'; },  // a table hands the row over as dp; ignore it
  px: v => !ok(v) ? '–' : f.n(v, Math.abs(v) >= 1e5 ? 0 : Math.abs(v) >= 10 ? 2 : Math.abs(v) >= 1 ? 3 : 4),
  sg: (v, d = 2) => !ok(v) ? '–' : (v > 0 ? '+' : v < 0 ? '−' : '') + f.n(Math.abs(v), d),
  pc: (v, d = 2) => !ok(v) ? '–' : f.sg(v, d) + '%',            // already in percent
  fr: (v, d = 1) => !ok(v) ? '–' : f.sg(v * 100, d) + '%',      // a fraction, signed
  pf: (v, d = 1) => !ok(v) ? '–' : f.n(v * 100, d) + '%',       // a fraction, unsigned
  big: v => { if (!ok(v)) return '–'; const a = Math.abs(v); for (const [m, u] of [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']]) if (a >= m) return (v < 0 ? '−' : '') + f.n(a / m, a / m >= 100 ? 0 : a / m >= 10 ? 1 : 2) + u; return f.n(v, a % 1 ? 2 : 0); },
  day: v => v ? new Date(typeof v === 'number' ? v * 1000 : v.length === 10 ? v + 'T12:00' : v).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) : '–',
  when: t => { const d = new Date(t * 1000), n = new Date(); return d.toDateString() === n.toDateString() ? d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }); },
};
export const dir = v => !ok(v) || +v === 0 ? '' : v > 0 ? 'up' : 'dn';

export async function api(path, opt = {}) {
  const o = { ...opt, headers: {} };
  if (opt.json) { o.method = opt.method || 'POST'; o.body = JSON.stringify(opt.json); o.headers['Content-Type'] = 'application/json'; delete o.json; }
  let r;
  try { r = await fetch('api/' + path, o); } catch (e) { if (e.name === 'AbortError') throw e; throw new Error('The terminal server is not answering. Check that the bloomadj service is running.'); }
  const j = await r.json().catch(() => ({ error: `The server answered ${r.status}` }));
  if (!r.ok) { const e = new Error(j.error || `The server answered ${r.status}`); e.feed = j.feed; throw e; }
  return j;
}
export const qs = o => new URLSearchParams(Object.entries(o).filter(([, v]) => v != null && v !== '')).toString();

// ---- streaming quotes: anything drawn with a symbol can ask to be told when its quote changes
const LIVE = new Map();                       // symbol -> Set of {el, fn, born}
export const onTick = (sym, el, fn) => { if (!LIVE.has(sym)) LIVE.set(sym, new Set()); LIVE.get(sym).add({ el, fn, born: Date.now() }); return el; };
const prune = () => { for (const [k, set] of LIVE) { for (const w of set) if (!w.el.isConnected && Date.now() - w.born > 5000) set.delete(w); if (!set.size) LIVE.delete(k); } };
export const liveSymbols = () => { prune(); return [...LIVE.keys()]; };
export const tick = quotes => { for (const [k, q] of Object.entries(quotes)) for (const w of LIVE.get(k) || []) if (w.el.isConnected) w.fn(q); };
export const flash = (el, up) => { el.classList.remove('fu', 'fd'); void el.offsetWidth; el.classList.add(up ? 'fu' : 'fd'); };
const TICKS = new Set(['last', 'chg', 'pct', 'high', 'low', 'volume', 'time']);

// ---- CSV
const cell = v => { if (v == null) return ''; if (typeof v === 'object') v = JSON.stringify(v); if (typeof v === 'string' && /^[=+\-@\t\r]/.test(v)) v = "'" + v; v = String(v); return /[",\n]/.test(v) ? '"' + v.replaceAll('"', '""') + '"' : v; };   // a leading = would run as a formula in Excel
export const csvButton = (cols, rows) => h('button.csv', { type: 'button', title: 'Download this table as CSV', 'aria-label': 'Download this table as CSV', onclick: e => {
  e.stopPropagation(); const use = cols.filter(c => c.t && c.k), name = (e.target.closest('.pane')?.dataset.cmd || 'table').replace(/[^\w.-]+/g, '_').slice(0, 60);
  const text = [use.map(c => cell(c.t)), ...rows().map(r => use.map(c => cell(r[c.k] !== undefined || !c.f ? r[c.k] : (x => x instanceof Node ? x.textContent : x)(c.f(undefined, r)))))].map(r => r.join(',')).join('\r\n');
  const a = h('a', { href: URL.createObjectURL(new Blob(['\ufeff' + text], { type: 'text/csv' })), download: `${name}_${new Date().toLocaleDateString('en-CA')}.csv` }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
} }, '⤓');

// ---- tooltip
const tip = document.getElementById('tip');
export const showTip = (e, ...kids) => {
  tip.replaceChildren(...kids.flat()); tip.hidden = false;
  const b = tip.getBoundingClientRect();
  tip.style.left = Math.max(4, Math.min(e.clientX + 14, innerWidth - b.width - 6)) + 'px';
  tip.style.top = Math.max(4, e.clientY + 16 + b.height > innerHeight ? e.clientY - b.height - 10 : e.clientY + 16) + 'px';
};
export const hideTip = () => { tip.hidden = true; };
export const tipOn = (el, fn) => { el.addEventListener('pointermove', e => showTip(e, fn())); el.addEventListener('pointerleave', hideTip); return el; };
export const row = (k, v, c) => h('div', {}, h('span', {}, c && h('i', { style: { background: c } }), k), h('b', {}, v));

// ---- table. cols: {k, t(itle), f(ormat), n(umeric), c(lass fn), sort:false, tip}
export function table(cols, rows, { key, prev, group, sort, cls = '', onrow } = {}) {
  let by = sort?.[0], desc = sort?.[1] ?? true;
  const body = h('tbody'), streams = cols.some(c => c.flash); let shown = rows;
  const draw = () => {
    let r = rows;
    if (by) { const m = desc ? -1 : 1; r = [...rows].sort((a, b) => { const x = a[by], y = b[by]; return x == null || x === '' ? 1 : y == null || y === '' ? -1 : (x > y ? 1 : x < y ? -1 : 0) * m; }); }
    shown = r; let g; const out = [];
    for (const x of r) {
      if (group && !by && x[group] !== g) { g = x[group]; out.push(h('tr.grp', {}, h('td', { colSpan: cols.length }, g))); }
      const cells = []; const tr = h('tr', onrow ? { onclick: e => onrow(x, e), style: { cursor: 'pointer' } } : {});
      for (const c of cols) {
        const v = x[c.k], td = h('td', { class: (c.n ? 'n ' : '') + (c.w || '') + ' ' + (c.c ? c.c(v, x) : '') });
        const out = c.f ? c.f(v, x) : v ?? '';
        td.append(out instanceof Node ? out : String(out));
        if (prev && key && c.flash) { const o = prev.get(x[key]); if (ok(o) && ok(v) && o !== v) td.classList.add(v > o ? 'fu' : 'fd'); }
        tr.append(td); if (TICKS.has(c.k)) cells.push([c, td]);
      }
      if (streams && x.symbol) onTick(x.symbol, tr, q => { const was = x.last; Object.assign(x, q); for (const [c, td] of cells) { const v = x[c.k], s = c.f ? c.f(v, x) : v ?? ''; if (!(s instanceof Node) && td.textContent !== String(s)) { td.textContent = s; if (c.c) { td.classList.remove('up', 'dn'); const k = c.c(v, x); if (k) td.classList.add(k); } if (c.flash && x.last !== was) flash(td, x.last > was); } } });
      out.push(tr);
    }
    body.replaceChildren(...out);
  };
  const ths = cols.map(c => h('th', { class: c.n ? 'n' : '', title: c.tip, 'data-k': c.sort === false ? null : c.k, onclick: c.sort === false ? null : () => { if (by === c.k) desc = !desc; else { by = c.k; desc = !!c.n; } mark(); draw(); } }, c.t ?? '', c === cols[0] && rows.length ? csvButton(cols, () => shown) : null));
  const mark = () => ths.forEach((t, i) => { const on = cols[i].k === by && by; t.classList.toggle('sorted', !!on); on ? t.setAttribute('aria-sort', desc ? 'descending' : 'ascending') : t.removeAttribute('aria-sort'); });
  mark(); draw();
  return h('table', { class: cls }, h('thead', {}, h('tr', {}, ths)), body);
}
export const kv = pairs => h('dl.kv', {}, pairs.filter(p => p && p[1] != null && p[1] !== '–').map(([k, v, c]) => [h('dt', {}, k), h('dd', { class: c || '' }, v)]));
export const tiles = list => h('div.tiles', {}, list.filter(Boolean).map(([k, v, c, sub, t]) => h('div', { title: t }, h('span', {}, k), h('b', { class: c || '' }, v), sub && h('small', {}, sub))));
export const seg = (opts, cur, fn, label) => { const g = h('div.seg', { role: 'group', 'aria-label': label }); g.append(...opts.map(([v, t]) => h('button', { type: 'button', 'aria-pressed': String(v === cur), onclick: e => { for (const b of g.children) b.setAttribute('aria-pressed', String(b === e.currentTarget)); fn(v); } }, t))); return g; };
export const sec = (title, ...kids) => h('section', {}, title && h('h2', {}, title), ...kids);
export const note = (...t) => h('p.note', {}, ...t);

// ---- colour scales
const mix = (a, b, t) => a.map((x, i) => Math.round(x + (b[i] - x) * t));
const scale = (neg, mid, pos) => (v, lim) => { const t = Math.max(-1, Math.min(1, (v || 0) / lim)); return `rgb(${mix(mid, t < 0 ? neg : pos, Math.abs(t) ** .8)})`; };
export const heat = scale([178, 44, 38], [46, 50, 55], [20, 122, 70]);
export const polar = scale([176, 78, 24], [40, 44, 49], [36, 104, 190]);
export const C = ['#c98500', '#3987e5', '#199e70', '#d95926', '#9085e9', '#d55181'];

// ---- line chart
const nice = (lo, hi, n) => { if (hi - lo < 1e-12) { hi += Math.abs(hi) * .01 || 1; lo -= Math.abs(lo) * .01 || 1; } const raw = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(raw)), st = [1, 2, 2.5, 5, 10].map(x => x * p).find(x => x >= raw); const out = []; for (let v = Math.ceil(lo / st) * st; v <= hi + st * 1e-6; v += st) out.push(Math.abs(v) < st * 1e-6 ? 0 : v); return out; };
export function plot(o) {
  // o: {x:[num|date], series:[{name,y,color,area,dots}], date, xf, yf, xt:[[v,label]], height, h:[[v,label]], split:[x,label], xlog, ylog, zero}
  const wrap = h('div.plot'), H = o.height || 180;
  const X = o.date ? o.x.map(d => +new Date(d + 'T12:00')) : o.x;
  const yf = o.yf || (v => f.n(v)), xf = o.xf || (o.date ? (v => f.day(v / 1000)) : (v => f.n(v)));
  const named = o.series.filter(q => q.name);
  if (named.length > 1) wrap.append(h('div.legend', {}, named.map(q => h('span', {}, h('i', { style: { background: q.color } }), q.name))));
  const box = h('div', { style: { height: H + 'px' } }); wrap.append(box);
  const tx = v => o.xlog ? Math.log(v) : v, ty = v => o.ylog ? Math.log(v) : v;
  const draw = () => {
    const W = box.clientWidth; if (W < 60) return;
    const all = o.series.flatMap(q => q.y).filter(ok).concat((o.h || []).map(r => r[0]), o.zero ? [0] : []);
    let lo = Math.min(...all), hi = Math.max(...all); const pad = (hi - lo) * .05 || Math.abs(hi) * .02 || 1;
    if (!o.ylog) { if (!(o.zero && lo === 0)) lo -= pad; if (!(o.zero && hi === 0)) hi += pad; }
    let ticks = nice(lo, hi, Math.max(2, Math.floor(H / 42)));
    const L = Math.max(...ticks.map(t => yf(t).length)) * 6.7 + 10, R = 10, T = 8, B = 20;
    const x0 = tx(X[0]), x1 = tx(X.at(-1)), px = v => L + (tx(v) - x0) / (x1 - x0 || 1) * (W - L - R), py = v => T + (1 - (ty(v) - ty(lo)) / (ty(hi) - ty(lo))) * (H - T - B);
    const g = s('svg', { viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': o.label || named.map(q => q.name).join(', ') });
    for (const t of ticks) g.append(s('line', { class: 'grid', x1: L, x2: W - R, y1: py(t), y2: py(t) }), s('text', { x: L - 6, y: py(t) + 4, 'text-anchor': 'end' }, yf(t)));
    const room = Math.max(2, Math.floor((W - L) / 84));
    let xt = o.xt;
    if (!xt && o.date) { const span = (x1 - x0) / 864e5, yrs = span > 900; xt = []; const a = new Date(x0); let d = yrs ? new Date(a.getFullYear() + 1, 0, 1) : new Date(a.getFullYear(), a.getMonth() + 1, 1); const step = yrs ? Math.ceil(span / 365 / room) : Math.ceil(span / 30 / room) || 1; for (; +d <= x1; yrs ? d.setFullYear(d.getFullYear() + step) : d.setMonth(d.getMonth() + step)) xt.push([+d, yrs ? String(d.getFullYear()) : d.toLocaleDateString('en-US', { month: 'short', year: '2-digit' })]); }
    if (!xt) xt = nice(x0, x1, room).map(v => [v, (o.xtf || xf)(v)]);
    let last = -99; for (const [v, t] of xt) { const p = px(v); if (p - last < t.length * 6.7 + 8 || p < L - 1 || p > W - R + 1) continue; last = p; g.append(s('text', { x: Math.min(p, W - t.length * 3.4), y: H - 5, 'text-anchor': 'middle' }, t)); }
    if (o.split) { const p = px(+new Date(o.split[0] + 'T12:00')); if (p > L && p < W - R) g.append(s('rect', { x: p, y: T, width: W - R - p, height: H - T - B, fill: '#ffffff', opacity: .045 }), s('text', { x: p + 5, y: T + 10, style: 'fill:var(--dim)' }, o.split[1])); }
    for (const [v, t] of o.h || []) g.append(s('line', { x1: L, x2: W - R, y1: py(v), y2: py(v), stroke: 'var(--dim)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4' }), s('text', { x: W - R - 3, y: py(v) - 5, 'text-anchor': 'end', style: 'fill:var(--dim)' }, t));
    for (const v of o.v || []) g.append(s('line', { x1: px(v[0]), x2: px(v[0]), y1: T, y2: H - B, stroke: 'var(--dim)', 'stroke-dasharray': '6 4' }), s('text', { x: px(v[0]) + 4, y: T + 10, style: 'fill:var(--dim)' }, v[1]));
    for (const q of o.series) {
      let d = '', pen = false; q.y.forEach((v, i) => { if (!ok(v)) { pen = false; return; } d += (pen ? 'L' : 'M') + px(X[i]).toFixed(1) + ' ' + py(v).toFixed(1); pen = true; });
      if (q.area) g.append(s('path', { d: d + `L${px(X.at(-1))} ${py(Math.max(lo, Math.min(hi, 0)))}L${px(X[0])} ${py(Math.max(lo, Math.min(hi, 0)))}Z`, fill: q.color, opacity: .13 }));
      if (!q.dots) g.append(s('path', { d, fill: 'none', stroke: q.color, 'stroke-width': q.w || 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', opacity: q.o }));
      if (q.dots) q.y.forEach((v, i) => ok(v) && g.append(s('circle', { cx: px(X[i]), cy: py(v), r: 4, fill: q.color, stroke: 'var(--surface)', 'stroke-width': 2 })));
    }
    const cur = s('g', { visibility: 'hidden' }), vl = s('line', { y1: T, y2: H - B, stroke: 'var(--faint)' }); cur.append(vl);
    const ds = o.series.map(q => { const c = s('circle', { r: 4, fill: q.color, stroke: 'var(--surface)', 'stroke-width': 2 }); cur.append(c); return c; });
    const hit = s('rect', { x: L, y: 0, width: Math.max(W - L, 1), height: H, fill: 'transparent' });
    hit.addEventListener('pointermove', e => { const r = g.getBoundingClientRect(), mx = e.clientX - r.left; let a = 0, b = X.length - 1; while (b - a > 1) { const m = (a + b) >> 1; px(X[m]) < mx ? a = m : b = m; } const i = Math.abs(px(X[a]) - mx) < Math.abs(px(X[b]) - mx) ? a : b;
      cur.setAttribute('visibility', 'visible'); vl.setAttribute('x1', px(X[i])); vl.setAttribute('x2', px(X[i]));
      o.series.forEach((q, j) => { ds[j].setAttribute('visibility', ok(q.y[i]) ? 'inherit' : 'hidden'); if (ok(q.y[i])) { ds[j].setAttribute('cx', px(X[i])); ds[j].setAttribute('cy', py(q.y[i])); } });
      showTip(e, h('div.dim', {}, xf(X[i])), o.series.filter(q => ok(q.y[i])).map(q => row(q.name || o.label || '', yf(q.y[i]), q.color))); });
    hit.addEventListener('pointerleave', () => { cur.setAttribute('visibility', 'hidden'); hideTip(); });
    g.append(cur, hit); box.replaceChildren(g);
  };
  const ro = new ResizeObserver(draw); ro.observe(box);
  return wrap;
}

// ---- horizontal bars, diverging from zero
export function hbars(rows, { fmt = f.n, color, max, click } = {}) {
  const v = rows.map(r => r.value || 0), hi = Math.max(max || 0, ...v, 0), lo = Math.min(0, ...v), span = hi - lo || 1, z = -lo / span * 100;
  return h('div.hbs', {}, rows.map(r => { const w = Math.abs(r.value || 0) / span * 100, neg = r.value < 0; const name = click ? h('button.sym', { onclick: e => click(r, e), style: { textAlign: 'left' } }, r.label) : h('span', {}, r.label);
    const el = h('div.hb', {}, name, h('div.t', { style: { '--z': z + '%' } }, h('i', { style: { left: (neg ? z - w : z) + '%', width: w + '%', background: r.color || (color ? color(r) : neg ? 'var(--dn)' : 'var(--up)'), borderRadius: neg ? '3px 0 0 3px' : '0 3px 3px 0' } })), h('span.v', { class: color || r.color ? '' : dir(r.value) }, fmt(r.value)));
    return r.tip ? tipOn(el, () => r.tip) : el; }));
}

export function matrix(syms, m, click) {
  const g = h('div.mx', { style: { gridTemplateColumns: `minmax(54px,auto) repeat(${syms.length},minmax(34px,1fr))` } }, h('span'), syms.map(x => h('span.h', {}, x)));
  m.forEach((r, i) => { g.append(h('span.l', {}, syms[i])); r.forEach((v, j) => g.append(tipOn(h('span', { style: { background: i === j ? 'var(--raise)' : polar(v, 1), color: i === j ? 'var(--faint)' : '#fff' } }, f.n(v)), () => row(`${syms[i]} / ${syms[j]}`, f.n(v, 3))))); });
  return h('div.scroll', {}, g);
}

// ---- squarified treemap
function squarify(items, x, y, w, hh) {
  const out = [], tot = items.reduce((a, i) => a + i.v, 0); if (!tot) return out;
  const k = w * hh / tot; let q = items.map(i => ({ ...i, a: i.v * k })).sort((a, b) => b.a - a.a);
  const worst = (r, len) => { const t = r.reduce((a, i) => a + i.a, 0); return Math.max(...r.map(i => Math.max(len * len * i.a / (t * t), t * t / (len * len * i.a)))); };
  while (q.length) { const len = Math.min(w, hh); let r = [q[0]], n = 1; while (n < q.length && worst([...r, q[n]], len) <= worst(r, len)) r.push(q[n++]); q = q.slice(n);
    const t = r.reduce((a, i) => a + i.a, 0), d = t / len; let p = 0;
    for (const i of r) { const l = i.a / d; out.push(w < hh ? { ...i, x: x + p, y, w: l, h: d } : { ...i, x, y: y + p, w: d, h: l }); p += l; }
    if (w < hh) { y += d; hh -= d; } else { x += d; w -= d; } }
  return out;
}
export function treemap(rows, lim, click) {
  const box = h('div.tree', { style: { height: '100%', minHeight: '260px' } });
  const draw = () => { const W = box.clientWidth, H = box.clientHeight; if (W < 50) return; const by = {}; for (const r of rows) (by[r.sector] ||= []).push(r);
    const groups = squarify(Object.entries(by).map(([k, v]) => ({ k, kids: v, v: v.reduce((a, r) => a + r.mcap, 0) })), 0, 0, W, H);
    box.replaceChildren(...groups.flatMap(g => [h('span.g', { style: { left: g.x + 'px', top: g.y + 'px', width: g.w + 'px', height: '16px' } }, g.w > 46 ? g.k : ''),
      ...squarify(g.kids.map(r => ({ r, v: r.mcap })), g.x, g.y + 16, g.w, Math.max(g.h - 16, 1)).map(c => { const p = c.r.pct;
        return tipOn(h('button', { style: { left: c.x + 1 + 'px', top: c.y + 1 + 'px', width: Math.max(c.w - 2, 1) + 'px', height: Math.max(c.h - 2, 1) + 'px', background: heat(p, lim) }, 'aria-label': `${c.r.symbol} ${f.pc(p)}`, onclick: e => click(c.r.symbol, e) }, c.w > 32 && c.h > 15 ? h('b', {}, c.r.symbol) : null, c.w > 44 && c.h > 32 ? h('small', {}, f.pc(p, 1)) : null), () => [h('div', {}, c.r.name), row('Change', f.pc(p)), row('Market cap', f.big(c.r.mcap))]); })])); };
  new ResizeObserver(draw).observe(box); return box;
}
export const put = (el, ...kids) => el.replaceChildren(...kids.flat(3).filter(k => k != null && k !== false && k !== ''));

// ASK, the forward test, alerts, layouts, Fed odds, relative value and filing changes.
import { h, f, dir, put, api, qs, table, tiles, seg, sec, note, plot, hbars, C } from './lib.js';

const sym = c => ({ k: 'symbol', t: 'Symbol', f: v => v ? h('button.sym', { onclick: e => { e.stopPropagation(); c.go(`${v} DES`, e); } }, v) : '' });
const fld = (label, name, value, extra = {}) => h('label', {}, label, h('input', { name, value: value ?? '', ...extra }));
const opt = (v, t, on) => h('option', { value: v, selected: on }, t);

// ------------------------------------------------------------------ ASK
const TRY = ['Why is NVDA down today?', 'Compare MSFT and GOOGL margins', 'What are the odds the Fed hikes at the next meeting?', 'Which large caps are most oversold?', 'How has AAPL beaten estimates this year?'];
const VERB = { quotes: 'quotes', price_history: 'price history', company: 'company page', financials: 'financial statements', analysts: 'analyst estimates', company_news: 'company news', market_news: 'market news', peers: 'peer table', sectors: 'sector moves', fed_odds: 'Fed odds', treasury: 'yield curve', economic_calendar: 'economic calendar', screen: 'screener', compare_returns: 'returns', calculate: 'calculator' };
function prose(c, r) {
  const odd = [...r.audit.unchecked].sort((a, b) => b.length - a.length), esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const cut = new RegExp(`(\\[\\d+\\]${odd.length ? '|(?<![\\d.,])(?:' + odd.map(esc).join('|') + ')(?![\\d])' : ''})`);
  return r.answer.split(/\n+/).filter(Boolean).map(p => h('p', {}, p.split(cut).filter(Boolean).map(t => {
    const m = t.match(/^\[(\d+)\]$/), s = m && r.sources.find(x => x.n === +m[1]);
    if (m) return s?.cmd ? h('button.cite', { title: 'Open ' + s.cmd, onclick: () => c.beside(s.cmd) }, m[1]) : h('span.cite', { title: s?.detail || 'Unknown source' }, m[1]);
    return odd.includes(t) ? h('span.odd', { title: 'Not found in the panels cited' }, t) : t; })));
}
export const ASK = { async run(c) {
  const st = c.state, log = st.log ||= [], box = h('div'), inp = h('input', { name: 'q', 'aria-label': 'Question', placeholder: log.length ? 'Ask a follow-up' : 'Ask about a company, the market or rates', maxLength: 600, autocomplete: 'off' });
  const ask = async q => {
    const t = { q, steps: [] }; log.unshift(t); inp.value = ''; st.busy = true; paint();
    try {
      const r = await fetch('api/ask', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: q, history: log.slice(1, 4).filter(x => x.answer).reverse().map(x => ({ q: x.q, a: x.answer })) }) });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `The server answered ${r.status}`);
      const rd = r.body.pipeThrough(new TextDecoderStream()).getReader(); let buf = '';
      for (;;) { const { done, value } = await rd.read(); buf += value || ''; const L = buf.split('\n'); buf = L.pop();
        for (const l of L.filter(Boolean)) { const x = JSON.parse(l); if (x.error) throw new Error(x.error); if (x.step) t.steps.push(x.step); else Object.assign(t, x); } paint(); if (done) break; }
      if (!t.answer && !t.error) throw new Error('The connection closed before an answer came back');
    } catch (e) { t.error = e.message; }
    st.busy = false; paint(); c.meta({ source: t.model || 'language model', as_of: Date.now() / 1000 });
  };
  const paint = () => { btn.disabled = !!st.busy; put(box, log.map(t => h('div.turn', {}, h('p.q', {}, t.q),
    t.error ? h('div.dn', {}, t.error) : t.answer ? [h('div.a', {}, prose(c, t)), t.sources.length ? h('div.src', {}, t.sources.map(s => s.cmd ? h('button', { title: 'Open this panel', onclick: () => c.beside(s.cmd) }, `${s.n} ${s.cmd}`) : h('span', {}, `${s.n} ${s.detail}`))) : null,
      h('p.note.gap', { style: { marginTop: '8px' } }, t.audit.unchecked.length ? h('span.amber', {}, `Not found in the cited panels: ${t.audit.unchecked.join(', ')}. Check before relying on ${t.audit.unchecked.length > 1 ? 'them' : 'it'}.`) : t.audit.figures ? `All ${t.audit.figures} figures match the cited panels.` : 'No figures to check.')]
      : h('div.dim', {}, t.steps.length ? `Reading ${[...new Set(t.steps)].map(s => VERB[s] || s).join(', ')}…` : 'Working out what to look up…', h('div.load', { style: { marginTop: '6px' } })))),
    log.length ? null : h('div.quick', {}, TRY.map(q => h('button', { onclick: () => ask(q) }, q)))); };
  const btn = h('button.btn.pri', { style: { height: '34px' } }, 'Ask');
  put(c.el, h('form.form.ask', { onsubmit: e => { e.preventDefault(); if (inp.value.trim() && !st.busy) ask(inp.value.trim()); } }, h('label', {}, inp), btn), box); paint(); c.meta({ source: 'language model over this terminal\'s panels', as_of: null });
  const q = c.args[0]; if (q && !log.length) { if (st.restored) inp.value = q; else ask(q); }       // reopening the page must not spend tokens again
} };

// ------------------------------------------------------------------ LIVE
export const LIVE = { every: 900, async run(c) {
  const d = await c.get('live'), R = [...d.strategies, ...(d.algo ? [d.algo] : [])], st = c.state;
  const soon = new Date(d.next_open * 1000).toLocaleString('en-US', { weekday: 'long', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'America/New_York' });
  const about = note(`Each strategy runs with its default settings. Its signal is written down after the nightly price download and traded at the next open, ${d.cost_bps} bps per dollar. A signal recorded after the bell is marked late and never traded, so this record cannot be back-filled or curve-fit.`);
  if (!R.length) return put(c.el, h('div.msg', {}, h('b', {}, 'The record has not started'), `The first signals are written after tonight's price download and trade at the next open. Nothing is back-dated.`), about);
  const cur = R.find(x => x.id === st.id) || (d.algo ? d.algo : R[0]), days = Math.max(...R.map(x => x.days));
  put(c.el, h('div.head', {}, h('span.co', {}, days < 60 ? `${days} trading ${days === 1 ? 'day' : 'days'} recorded: too early to judge` : `${days} trading days recorded`)), about,
    d.strategies.length ? null : note(h('b.amber', {}, 'Strategies have not started. '), `Their first signals are written after tonight's price download. Nothing is back-dated.`),
    d.algo_error ? note(h('span.amber', {}, `Your paper account did not answer: ${d.algo_error}`)) : null,
    h('div.gap', {}, tiles([['Signals on record', f.n(d.rows, 0)], ['Ledger', !d.rows ? 'Empty' : d.chain_ok ? 'Intact' : 'ALTERED', !d.rows ? '' : d.chain_ok ? 'up' : 'dn', d.head ? `head ${d.head}` : '', 'Each row carries the hash of the one before it, so an edited or deleted signal breaks the chain'], ['Next fill', soon, '', 'New York'], ['Ahead of SPY', d.strategies.length ? `${R.filter(x => x.ret > x.spy_ret).length} of ${R.length}` : '–', '', 'since each began']])),
    cur.dates.length > 1 ? h('div.gap', {}, sec(`${cur.name} against SPY, growth of $1 since ${f.day(cur.since)}`, plot({ x: cur.dates, date: 1, xt: cur.dates.length < 40 ? cur.dates.filter((_, i) => i % Math.ceil(cur.dates.length / 6) === 0).map(x => [+new Date(x + 'T12:00'), new Date(x + 'T12:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric' })]) : undefined, series: [{ name: cur.name, y: cur.equity, color: C[0] }, cur.spy && { name: 'SPY', y: cur.spy, color: C[1], w: 1.5 }].filter(Boolean), yf: v => '$' + f.n(v, 3), height: 190 }))) : null,
    h('div.gap', {}, sec('Every book', h('div.scroll', {}, table([{ k: 'name', t: 'Strategy', f: (v, r) => h('button.sym', { style: { fontFamily: 'inherit', fontSize: '13px' }, 'aria-pressed': String(r === cur), onclick: () => { st.id = r.id; c.reload(); } }, v) }, { k: 'since', t: 'Since', f: f.day }, { k: 'days', t: 'Days', n: 1 }, { k: 'ret', t: 'Return', n: 1, f: v => f.fr(v, 2), c: dir }, { k: 'spy_ret', t: 'SPY, same days', n: 1, f: v => f.fr(v, 2), c: dir }, { k: 'max_dd', t: 'Worst DD', n: 1, f: v => f.fr(v, 2) },
      { k: 'sharpe', t: 'Sharpe', n: 1, f: v => v == null ? 'from day 20' : f.n(v), c: v => v == null ? 'faint' : '' }, { k: 'backtest_sharpe', t: 'Backtest said', n: 1, f: f.n }, { k: 'psr', t: 'P(Sharpe > 0)', n: 1, f: v => v == null ? 'from day 60' : f.pf(v, 0), c: v => v == null ? 'faint' : '' }, { k: 'late', t: 'Late', n: 1, f: v => v ?? '–', c: v => v ? 'amber' : '' }, { k: 'codes', t: 'Rule changes', n: 1, f: v => v == null ? '–' : v - 1, c: v => v > 1 ? 'amber' : '' }], R, { sort: ['ret', true] }))),
      R.length > 1 ? note(`${R.length} books run side by side, so the best of them will look good by luck alone. Judge one only against what its own backtest promised.`) : null),
    cur.holding && h('div.gap', {}, sec(`${cur.name} holds`, Object.keys(cur.holding).length ? hbars(Object.entries(cur.holding).sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ label: k, value: v * 100 })), { fmt: v => f.n(v, 1) + '%', color: () => 'var(--c2)' }) : note('All cash until the next open.'))),
    d.log.length ? h('div.gap', {}, sec('Latest signals', table([{ k: 'at', t: 'Written', f: v => new Date(v * 1000).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) }, { k: 'bar', t: 'After close of', f: f.day }, { k: 'strategy', t: 'Strategy' }, { k: 'weights', t: 'Signal', w: 'wrap', f: (v, r) => !r.on_time ? 'late, not traded' : v == null ? 'no change' : Object.entries(JSON.parse(v)).map(([k, x]) => `${k} ${f.pf(x, 0)}`).join('  ') || 'all cash', c: (_, r) => r.on_time ? 'mono' : 'amber' }], d.log))) : null);
} };

// ------------------------------------------------------------------ ALRT
export const ALRT = { every: 60, async run(c) {
  if (c.el.contains(document.activeElement) && /INPUT|SELECT/.test(document.activeElement.tagName)) return;
  const d = await c.get('alerts'), st = c.state, k = st.kind || 'price', msg = h('span.dn');
  const send = async (path, o) => { msg.textContent = ''; try { const r = await api(path, o); document.activeElement?.blur(); c.reload(); return r; } catch (e) { msg.textContent = e.message; } };
  const form = h('form.form', { onsubmit: e => { e.preventDefault(); const x = Object.fromEntries(new FormData(form)); send('alerts', { json: { kind: k, symbol: x.symbol || null, op: x.op || '', value: x.value === undefined || x.value === '' ? null : +x.value, rules: x.rules || '' } }); } },
    h('label', {}, 'Alert on', h('select', { onchange: e => { st.kind = e.target.value; e.target.blur(); c.reload(); } }, [['price', 'Price'], ['move', 'Move in a day'], ['rsi', 'RSI 14'], ['screen', 'New on a screen']].map(([v, t]) => opt(v, t, v === k)))),
    k === 'screen' ? h('label', { style: { flex: 1, minWidth: '220px' } }, 'Rules, as in EQS', h('input', { name: 'rules', value: 'mcap>10000000000,rsi<30', style: { width: '100%' }, spellcheck: false })) : [fld('Symbol', 'symbol', c.sym || '', { style: { textTransform: 'uppercase' } }), k !== 'move' && h('label', {}, 'Is', h('select', { name: 'op' }, opt('>', 'above'), opt('<', 'below'))), fld(k === 'move' ? 'Percent, either way' : 'Level', 'value', k === 'move' ? 5 : k === 'rsi' ? 30 : '', { inputMode: 'decimal' })],
    h('button.btn.pri', {}, 'Add alert'), msg);
  const say = a => a.kind === 'screen' ? `New on ${a.rules}` : a.kind === 'move' ? `moves ${f.n(a.value, 1)}% in a day` : `${a.kind === 'rsi' ? 'RSI' : 'price'} ${a.op === '>' ? 'above' : 'below'} ${a.kind === 'rsi' ? f.n(a.value, 0) : f.px(a.value)}`;
  put(c.el, form, d.alerts.length ? table([sym(c), { k: 'what', t: 'Fires when' }, { k: 'armed', t: 'State', f: (v, a) => !a.checked ? 'First check within a minute' : v ? 'Waiting' : a.kind === 'move' ? 'Fired today' : 'Already true; re-arms when it goes back', c: v => v ? 'up' : 'dim' }, { k: 'fires', t: 'Fired', n: 1 }, { k: 'fired', t: 'Last', n: 1, f: v => v ? f.when(v) : '–' }, { k: 'id', t: '', sort: false, f: v => h('button.faint', { title: 'Remove this alert', 'aria-label': 'Remove this alert', onclick: () => send('alerts/' + v, { method: 'DELETE' }) }, '✕') }], d.alerts.map(a => ({ ...a, what: say(a) }))) : h('div.msg', {}, h('b', {}, 'No alerts yet'), d.public ? 'Add one above. It is checked every minute while this terminal is open.' : 'Add one above. It is checked every minute whether or not this page is open.'),
    h('div.gap', {}, sec('Phone', d.push.on ? [note('Install the ntfy app and subscribe to the topic ', h('b.mono.amber', {}, d.push.topic), ` on ${d.push.server.replace('https://', '')}. Anyone who knows the topic can read it, so treat it as a password.`), h('p', { style: { marginTop: '8px' } }, h('button.btn', { onclick: () => send('alerts/test', { method: 'POST' }) }, 'Send a test alert'))] : note(d.public ? 'Phone push is off on the public copy. Alerts show in this terminal.' : 'Phone push is off. Set BA_NTFY_TOPIC in .env on the server and restart. Alerts still show in this terminal.'))),
    d.log.length ? h('div.gap', {}, sec('History', table([{ k: 'at', t: 'When', f: f.when }, { k: 'title', t: 'Alert' }, { k: 'body', t: 'Detail', w: 'wrap' }, { k: 'pushed', t: 'Phone', f: (v, r) => v ? 'Sent' : r.note || 'Not sent', c: v => v ? 'up' : 'dim' }], d.log))) : null);
} };

// ------------------------------------------------------------------ LAYT
export const LAYT = { async run(c) {
  const d = await c.get('layouts'), open = l => c.term.apply(l), want = c.args.join(' ').toLowerCase(), hit = want && !c.state.restored && d.find(l => l.name.toLowerCase() === want); if (hit) { c.args = []; return open(hit); }
  const msg = h('span.dn'), now = c.term.snapshot(), cmds = now.cmds.map((x, i) => i === c.pane.i ? c.pane.hist.at(-1)?.[0] || 'HOME' : x);      // the pane showing this list saves what it showed before
  put(c.el, h('form.form', { onsubmit: async e => { e.preventDefault(); const n = e.target.elements.name.value.trim(); try { if (!n) throw new Error('Give it a name'); await api('layouts/' + encodeURIComponent(n), { method: 'PUT', json: { ...now, cmds } }); c.reload(); } catch (x) { msg.textContent = x.message; } } }, fld(`Save the ${now.count === 1 ? 'pane' : now.count + ' panes'} on screen as`, 'name', '', { maxLength: 24, style: { width: '200px' } }), h('button.btn.pri', {}, 'Save layout'), msg),
    table([{ k: 'name', t: 'Layout', f: (v, l) => h('button.sym', { style: { fontFamily: 'inherit', fontSize: '14px' }, onclick: () => open(l) }, v) }, { k: 'count', t: 'Panes', n: 1 }, { k: 'cmds', t: 'Shows', w: 'wrap', sort: false, f: v => v.join('  ·  '), c: () => 'mono dim' }, { k: 'linked', t: 'Linked', f: (_, l) => l.links.some(Boolean) ? 'Yes' : '' }, { k: 'mine', t: '', sort: false, f: (v, l) => v ? h('button.faint', { title: `Delete ${l.name}`, 'aria-label': `Delete ${l.name}`, onclick: async () => { await api('layouts/' + encodeURIComponent(l.name), { method: 'DELETE' }); c.reload(); } }, '✕') : h('span.faint', {}, 'built in') }], d),
    h('div.gap', {}, note('Or type LAYT and a name, such as LAYT MORNING.')));
} };

// ------------------------------------------------------------------ WIRP
export const WIRP = { every: 600, async run(c) {
  const d = await c.get('wirp'), M = d.meetings, n = M[0], yr = M.filter(m => m.date.slice(0, 4) === n.date.slice(0, 4)).at(-1), rng = (a, b) => `${f.n(a)}–${f.n(b)}%`;
  const all = [...new Set(M.flatMap(m => m.ranges.map(r => r.lo)))].sort((a, b) => a - b), lead = ['hike', 'hold', 'cut'].sort((a, b) => n[b] - n[a])[0];
  put(c.el, tiles([['Target range', rng(d.lo, d.hi)], ['Effective rate', f.n(d.effr) + '%', '', f.day(d.effr_date)], ['Next meeting', f.day(n.date), '', `${f.pf(n[lead], 0)} chance of a ${lead}`], [`Priced by ${f.day(yr.date)}`, f.sg(yr.cum_bp, 0) + ' bp', '', `about ${f.n(Math.abs(yr.cum_bp) / 25, 1)} ${yr.cum_bp < 0 ? 'cuts' : 'hikes'}`]]),
    h('div.gap', {}, sec('Odds at each meeting', table([{ k: 'date', t: 'Decision', f: f.day }, ...[['hike', 'Hike'], ['hold', 'Hold'], ['cut', 'Cut']].map(([k, t]) => ({ k, t, n: 1, f: v => v < .005 ? '–' : f.pf(v, 0) })), { k: 'move_bp', t: 'Priced move', n: 1, f: v => f.sg(v, 1) + ' bp' }, { k: 'cum_bp', t: 'From today', n: 1, f: v => f.sg(v, 0) + ' bp' }, { k: 'implied', t: 'Implied rate after', n: 1, f: v => f.n(v, 3) + '%' }, { k: 'how', t: 'Solved from', c: () => 'dim' }], M))),
    h('div.gap', {}, sec('Implied policy rate', plot({ x: ['Now', ...M.map(m => m.date)].map((_, i) => i), xt: [[0, 'Now'], ...M.map((m, i) => [i + 1, new Date(m.date + 'T12:00').toLocaleDateString('en-US', { month: 'short', year: '2-digit' })])], series: [{ name: 'Effective fed funds, implied', y: [d.effr, ...M.map(m => m.implied)], color: C[0] }], yf: v => f.n(v) + '%', xf: i => i ? 'After ' + f.day(M[i - 1].date) : 'Today', height: 170 }))),
    h('div.gap', {}, sec('Where the target range could be', h('div.scroll', {}, table([{ k: 'date', t: 'After', f: f.day, sort: false }, ...all.map(lo => ({ k: 'r' + lo, t: `${f.n(lo)}–${f.n(lo + .25)}`, n: 1, sort: false, f: v => v == null ? '' : f.pf(v, 0), c: v => v == null ? '' : v > .35 ? 'amber' : v < .05 ? 'faint' : '' }))], M.map(m => ({ date: m.date, ...Object.fromEntries(m.ranges.map(r => ['r' + r.lo, r.p])) })))))),
    h('div.gap', {}, note('Thirty-day fed funds futures settle on the month\'s average rate, so each meeting\'s move is what makes the averages fit. Odds assume 25 bp steps and that each meeting is independent of the last. Futures include a small risk premium, so these are market prices, not forecasts.')));
} };

// ------------------------------------------------------------------ RV
export const RV = { sec: 1, async run(c) {
  const st = c.state; if (c.args.length) { st.peers = c.args; c.args = []; }
  const d = await c.get(`peers/${encodeURIComponent(c.sym)}?` + qs({ symbols: st.peers?.join(',') })), me = d.rows[0], m = d.median;
  const x = v => v == null ? '–' : v < 0 ? 'neg.' : f.n(v, 1), p = v => f.pf(v), cols = [['mcap', 'Mkt cap', f.big], ['pe', 'P/E', x], ['fpe', 'Fwd P/E', x], ['ev_ebitda', 'EV/EBITDA', x], ['ps', 'P/S', x], ['pb', 'P/B', x], ['rev_g', 'Revenue growth', v => f.fr(v)], ['eps_g', 'EPS growth', v => f.fr(v)], ['gm', 'Gross', p], ['om', 'Operating', p], ['nm', 'Net', p], ['roe', 'ROE', p]];
  const prem = (k, t) => { const a = me[k], b = m[k], g = a > 0 && b > 0 ? a / b - 1 : null; return [t, x(a), '', g == null ? 'no comparison' : `${f.pf(Math.abs(g), 0)} ${g < 0 ? 'below' : 'above'} the peer median, ${x(b)}`]; };
  const diff = (k, t) => [t, p(me[k]), '', me[k] != null && m[k] != null ? `peers ${p(m[k])}` : ''];
  const t = table([sym(c), { k: 'name', t: 'Name', w: 'clip' }, ...cols.map(([k, n, fn]) => ({ k, t: n, n: 1, f: v => fn(v), c: v => /_g$/.test(k) ? dir(v) : '' }))], [...d.rows, { symbol: '', name: 'Peer median', ...m }], { sort: ['mcap', true] });
  const mark = () => { for (const r of t.tBodies[0].rows) { const s = r.cells[0].textContent; r.className = s === c.sym ? 'me' : s ? '' : 'med'; } t.tBodies[0].append(t.querySelector('.med')); };       // the median stays at the foot however the table is sorted mark(); t.tHead.addEventListener('click', mark);
  put(c.el, h('form.form', { onsubmit: e => { e.preventDefault(); st.peers = e.target.elements.p.value.toUpperCase().split(/[\s,]+/).filter(Boolean); c.reload(); } }, fld('Peers', 'p', d.rows.slice(1).map(r => r.symbol).join(' '), { class: 'w', style: { width: '330px', textTransform: 'uppercase' }, spellcheck: false }), h('button.btn.pri', {}, 'Compare'), st.peers && h('button.btn', { type: 'button', onclick: () => { st.peers = null; c.reload(); } }, 'Use same industry')),
    tiles([prem('fpe', 'Forward P/E'), prem('ev_ebitda', 'EV / EBITDA'), diff('rev_g', 'Revenue growth'), diff('om', 'Operating margin')]), h('div.gap', {}, h('div.scroll', {}, t)),
    note(`Peers: ${d.how}. Medians leave out ${c.sym} and any negative multiple.`), d.mixed.length ? note(`${d.mixed.join(', ')} ${d.mixed.length > 1 ? 'report' : 'reports'} in another currency, so ratios that mix share price with reported figures are left blank.`) : null, d.missing.length ? note(`No fundamentals for ${d.missing.join(', ')}.`) : null);
} };

// ------------------------------------------------------------------ CF
// Word-level diff by longest common subsequence; paragraphs are a few hundred words, so the table stays small
function words(a, b) {
  const A = a.split(/\s+/).slice(0, 700), B = b.split(/\s+/).slice(0, 700), n = A.length, m = B.length, L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = []; let i = 0, j = 0; const add = (t, w) => { const k = out.at(-1); if (k?.[0] === t) k[1].push(w); else out.push([t, [w]]); };
  while (i < n || j < m) { if (i < n && j < m && A[i] === B[j]) { add('', A[i]); i++; j++; } else if (j >= m || (i < n && L[i + 1][j] >= L[i][j + 1])) add('del', A[i++]); else add('ins', B[j++]); }
  return out.map(([t, w]) => t ? [h(t, {}, w.join(' ')), ' '] : w.join(' ') + ' ');
}
export const CF = { sec: 1, async run(c) {
  const st = c.state, s = encodeURIComponent(c.sym);
  if (!st.id) { const d = await c.get(`company/${s}/filings`); return put(c.el, table([{ k: 'date', t: 'Filed', f: f.day }, { k: 'type', t: 'Form', c: () => 'amber mono' }, { k: 'title', t: 'Document', w: 'wrap', f: (v, r) => r.url?.startsWith('http') ? h('a', { href: r.url, target: '_blank', rel: 'noopener noreferrer' }, v) : v }, { k: 'id', t: 'Read it for me', sort: false, f: (v, r) => /^10-[KQ]$/.test(r.type) && r.doc && v ? h('button.btn', { style: { height: '22px' }, onclick: () => { st.id = v; c.reload(); } }, 'What changed') : '' }], d)); }
  put(c.el, h('div.load'), note('Reading this filing and the one before it…'));
  const r = await api(`filing/${s}?id=${st.id}`), d = r.data, x = d.diff, F = d.filing; c.meta(r.meta); const ai = h('div');
  const load = async () => { put(ai, h('div.load'), note('Summarising. This can take up to a minute the first time.')); try { const z = await api(`filing/${s}/summary?id=${st.id}`), q = z.data; put(ai, h('ul', { style: { paddingLeft: '18px', maxWidth: '85ch', lineHeight: 1.5 } }, q.summary.map(t => h('li', {}, t))), q.risk_changes.length ? [h('h2', { style: { marginTop: '10px' } }, 'Risk factors, in short'), h('ul', { style: { paddingLeft: '18px', maxWidth: '85ch', lineHeight: 1.5 } }, q.risk_changes.map(t => h('li', {}, t)))] : null, note(`Written by ${q.model} from the filing text.`, q.unchecked.length ? h('span.amber', {}, ` Not found in the filing: ${q.unchecked.join(', ')}.`) : ' Every figure appears in the filing.')); } catch (e) { put(ai, h('p.note', {}, e.message)); } };
  const list = (t, rows, draw) => { const box = h('div.diff'), show = n => put(box, rows.slice(0, n).map(draw), rows.length > n ? h('button.btn', { onclick: () => show(rows.length) }, `Show all ${rows.length}`) : null); show(6); return rows.length ? h('div.gap', {}, sec(`${t} (${rows.length})`, box)) : null; };
  put(c.el, h('div.form', {}, h('button.btn', { onclick: () => { st.id = null; c.reload(); } }, '‹ All filings'), h('a', { href: F.url, target: '_blank', rel: 'noopener noreferrer' }, 'Open the filing')), h('div.head', {}, h('span.co', {}, `${c.sym} ${F.type}, filed ${f.day(F.date)}`)),
    sec('Summary', ai), h('div.gap', {}, x ? [sec('Risk factors since the last one', tiles([['Compared with', f.day(d.previous.date), '', `the previous ${F.type} on file`], ['New paragraphs', f.n(x.added.length, 0)], ['Reworded', f.n(x.reworded.length, 0)], ['Dropped', f.n(x.removed.length, 0)], ['Unchanged', f.n(Math.max(x.paragraphs - x.added.length - x.reworded.length, 0), 0)]])), d.gap ? note(h('span.amber', {}, `Yahoo's list is missing the ${F.type} filings in between, so these changes cover more than one period.`)) : null] : note('There is no earlier filing of this type with risk factors to compare with.')),
    x && [list('New', x.added, t => h('p.add', {}, t)), list('Dropped', x.removed, t => h('p.del', {}, t)), list('Reworded', x.reworded, t => h('p', {}, words(t.old, t.new)))]);
  if (r.llm) load(); else put(ai, note('Summaries need a language model key on the server. The comparison below does not.'));
} };

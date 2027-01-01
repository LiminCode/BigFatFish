/* 指令清单：Claude Code 在用户级自动加载进每个会话的文件——CLAUDE.md、它用 @ 引用的文件、rules 目录里的每个 .md。
   每台机器一栏；每个文件一行：路径、怎么被加载的（谁引用的、第几行）、大小、小节。搜索查的是**正文**：
   打一句规则里的原话，就知道它写在哪个文件的第几行。点「展开全文」在原地看整个文件。

   数据不在图里：每次打开都向本机服务要一遍（GET /api/instructions?side=…，一侧一次），看到的是此刻磁盘上的样子。
   页面只说要哪一侧，指不了路径（见 pet/panorama/instructions.py）。离线快照没有服务可问：只说明原因。
   文件内容是别人写的文字：一律转义，命中的词用 <mark> 包起来也是转义之后再包。

   图每重画一次，interact() 就换一个新的 instructions()；面板可能正开着、搜索框里可能正打着字，所以读到的内容、搜索词、
   展开了哪几个都记在面板元素上（box.state），新的一个接过来只重画清单那一块，搜索框不动。 */
import {esc} from './util.js';
import {fileSize} from './viewer.js';

const HIT_LIMIT = 30;        /* 一个文件在搜索结果里最多摆这么多行；再多就说还有几处 */

export function instructions(G, S, on, api) {
const box = document.getElementById('instructions');
const sides = ((G.memory || {}).sides || []).map(s => ({id: s.id, title: s.title}));
const st = box.state || (box.state = {got: {}, q: '', shown: {}, round: 0});
const part = id => document.getElementById(id);
const fill = (text, values) => Object.keys(values).reduce((out, k) => out.replace('{' + k + '}', values[k]), text || '');
const linesOf = f => (f.text || '').replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n');
function mark(line, q) {          /* 转义，命中的地方包上 <mark>；不分大小写 */
  if (!q) return esc(line);
  const low = line.toLowerCase(); let out = '', at = 0, i = low.indexOf(q);
  while (i >= 0) { out += esc(line.slice(at, i)) + '<mark>' + esc(line.slice(i, i + q.length)) + '</mark>'; at = i + q.length; i = low.indexOf(q, at); }
  return out + esc(line.slice(at));
}
const has = (text, q) => String(text || '').toLowerCase().indexOf(q) >= 0;
const origin = f => f.origin === 'import' ? fill(S.instr_origin_import, {from: f.from, line: f.line}) : f.origin === 'rule' ? S.instr_origin_rule : S.instr_origin_user;
function row(side, f, i, q) {      /* → {html, hits}；搜索时没命中的文件不画 */
  const key = side + ':' + i, all = f.text ? linesOf(f) : [];
  const hits = q ? all.map((line, n) => ({n: n + 1, line: line})).filter(h => has(h.line, q)) : [];
  if (q && !hits.length && !has(f.path + ' ' + f.title, q)) return null;
  const open = !!st.shown[key], bad = f.state !== 'ok';
  const facts = bad ? [] : [fill(S.instr_lines, {n: f.lines}), fileSize(f.bytes), f.mtime];
  const warns = [bad ? S['instr_state_' + f.state] : '', f.truncated ? S.instr_truncated : ''].filter(Boolean);
  const notes = [f.real ? fill(S.instr_real, {real: f.real}) : '', f.paths ? fill(S.instr_paths, {paths: f.paths}) : ''].filter(Boolean);
  const heads = !q && !open && (f.headings || []).length ? `<p>${esc(S.instr_sections)}${esc(f.headings.map(h => h.text).join(' · '))}</p>` : '';
  const ln = (n, line, hit) => `<span class="ln${hit ? ' hit' : ''}"><i>${n}</i><span>${mark(line, q)}</span></span>`;
  const text = open ? all.map((line, n) => ln(n + 1, line, q && has(line, q))).join('')
    : hits.slice(0, HIT_LIMIT).map(h => ln(h.n, h.line, true)).join('') +
      (hits.length > HIT_LIMIT ? `<span class="ln note"><i></i><span>${esc(fill(S.instr_more_hits, {n: hits.length - HIT_LIMIT}))}</span></span>` : '');
  return {hits: hits.length, html: `<div class="mrow irow d${Math.min(f.depth || 0, 3)}${bad ? ' bad' : ''}"><div><b>${mark(f.path, q)}</b><em>${esc(origin(f))}</em>` +
    (f.text ? `<button class="peek" data-show="${esc(key)}">${esc(open ? S.instr_hide : S.instr_show)}</button>` : '') + `</div>` +
    `<p>${esc([f.title, f.description].filter(Boolean).join(' — '))}${facts.length ? `<small>${esc(facts.filter(Boolean).join(' · '))}</small>` : ''}</p>` +
    warns.map(n => `<p class="warn">${esc(n)}</p>`).join('') + notes.map(n => `<p class="note">${esc(n)}</p>`).join('') + heads + (text ? `<pre>${text}</pre>` : '') + `</div>`};
}
function body() {
  const q = st.q; let hits = 0, files = 0;
  const columns = sides.map(side => {
    const got = st.got[side.id];
    let inner;
    if (!api) inner = `<p class="hint">${esc(S.instr_needs_service)}</p>`;
    else if (got === undefined) inner = `<p class="hint">${esc(S.instr_loading)}</p>`;
    else if (got === null) inner = `<p class="hint">${esc(S.instr_unavailable)}</p>`;
    else {
      const rows = got.files.map((f, i) => row(side.id, f, i, q)).filter(Boolean);
      rows.forEach(r => { hits += r.hits; }); files += rows.length;
      inner = rows.map(r => r.html).join('') || `<p class="hint">${esc(q ? S.instr_no_hits : S.instr_empty)}</p>`;
      if (got.truncated) inner += `<p class="hint">${esc(S.instr_list_truncated)}</p>`;
    }
    return `<section><h3>${esc(side.title)}${got ? `<small>${esc(fill(S.instr_count, {n: got.files.length}))}</small>` : ''}</h3>${inner}</section>`;
  });
  const main = part('instr-body'), top = main.scrollTop || 0;
  main.innerHTML = columns.join('') || `<p class="hint">${esc(S.instr_empty)}</p>`;
  main.scrollTop = top;
  part('instr-count').textContent = q ? fill(S.instr_hits, {n: hits, files: files}) : '';
}
st.draw = body;                   /* 路上的回答回来时画的是最新的这一个 */
function load() {
  if (!api) return;
  const mine = ++st.round;
  st.got = {};
  sides.forEach(side => api('/api/instructions?side=' + encodeURIComponent(side.id))
    .then(data => { if (mine === st.round) { st.got[side.id] = data; st.draw(); } })
    .then(null, () => { if (mine === st.round) { st.got[side.id] = null; st.draw(); } }));
}
function open() {
  st.q = ''; st.shown = {}; box.hidden = false;
  box.innerHTML = `<div class="sheet"><header><b>${esc(S.instr_title)}</b><input id="instr-q" autocomplete="off">` +
    `<span class="found" id="instr-count"></span><button class="btn" data-close="1">${esc(S.viewer_close)}</button></header>` +
    `<p class="mnote">${esc(S.instr_note)}</p><div class="mbody" id="instr-body"></div></div>`;
  part('instr-q').placeholder = S.instr_search; part('instr-q').value = '';
  load(); body();
}
function close() { st.round++; box.hidden = true; box.innerHTML = ''; }
box.addEventListener('click', ev => {
  if (ev.target === box || ev.target.closest('[data-close]')) return close();
  const see = ev.target.closest('[data-show]'); if (see) { st.shown[see.dataset.show] = !st.shown[see.dataset.show]; body(); } }, on);
box.addEventListener('input', ev => { if (ev.target.id === 'instr-q') { st.q = ev.target.value.trim().toLowerCase(); body(); } }, on);
/* Esc 一次只关最上面那一层：文件查看面板先处理并标记了这次按键，这里就不动 */
document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && !box.hidden && !ev.defaultPrevented) { ev.preventDefault(); close(); } }, on);
if (box.hidden === false) body();
return {open};
}

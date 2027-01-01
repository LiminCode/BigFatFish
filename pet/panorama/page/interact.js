/* 交互与侧栏：点磁贴追踪、详情、待处理、线路筛选、搜索、动效开关、缩放，以及页面上的固定文字。

   数据换了页面会原地重画，所以这里可以反复调：每次调用挂的监听都带同一个中止信号，返回的 dispose() 一次摘干净；
   kept 是上一次 capture() 记下的「用户正看着什么」，重画后照原样恢复（那个节点或那条线还在的话）。 */
import {esc, rich, ago, rowMatches, clampAside} from './util.js';
import {viewer} from './viewer.js';
import {memory} from './memory.js';
import {instructions} from './instructions.js';
import {settingsPanel} from './settings.js';
import {actionButton, runAction} from './repair.js';
import {timelinePanel} from './timeline.js';
import {motionGate} from './motion.js';
import {themeSwitch} from './theme.js';
import {camera} from './zoom.js';

/* 详情里列表的状态放在模块里（不随重画丢）：哪些条目展开着（磁贴 id + 条目名）、每块磁贴的筛选词、「全部展开」。
   「全部展开」和右栏宽度还存 localStorage——只是这个浏览器的便利，不进配置。 */
const expanded = new Set(), filters = new Map();
const store = {get: k => { try { return localStorage.getItem(k); } catch (e) { return null; } },
               set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* 隐私窗口等 */ } }};
let expandAll = store.get('panorama-rows') === 'all';
/* 动效闸门，整页一个（不随重画重建）：线只在图刚画出来 / 数据刚变 / 人在页面上动的那一小段时间里流，之后停成静止画面；
   顶栏「动效：开 / 关」的选择也记在这个浏览器里，模块一装载就照着摆好——选了「关」的，图还没画就是静止的（见 motion.js）。 */
/* 刚加的那一组设置（模型服务）：它的磁贴要等重探完才画出来，画出来的那一次就选中它 */
let coming = '';
const motion = motionGate(document, {store, key: 'panorama-motion'});
const theme = themeSwitch(document, store, 'panorama-theme');      /* 明暗：同样整页一个 */
const cam = camera(document, store, 'panorama-view');      /* 地图的缩放和拖动：同样整页一个（见 zoom.js） */

export function interact(M, E, map, kept, api) {
const {G, R, N, W, H, flies} = M;
const S = G.strings, STATE = S.state, ESTATE = S.edge_state;
const off = new AbortController(), on = {signal: off.signal};
const files = viewer(api, S, on);
const memo = memory(G, S, on, api ? files.open : null);
const instr = instructions(G, S, on, api);
const panel = settingsPanel(api, S);      /* 整页只有一个，重画时拿到的还是它（见 settings.js） */
const tl = timelinePanel(api, S);        /* 右栏里的时间轴：同样整页一个，跨重画开着（见 timeline.js） */
/* 右栏自己滚动；点了什么要看详情时回到最上面，详情在那儿 */
const toTop = () => { document.getElementById('side').scrollTop = 0; };
/* 动作按钮：show=panel 的在右栏里看，不发；别的照旧发。用户自己点了磁贴 / 跳到某块磁贴（pick）就把详情放回来 */
const press = act => act.disabled ? undefined : act.dataset.show === 'panel' ? (toTop(), tl.openFrom(act)) : runAction(api, S, act, group => { coming = group; panel.open(group, ''); });
const pick = id => { if (id) tl.close(); select(N[id] ? id : null); };
/* 「查看」按钮：从肥鱼打开的页面才有服务可问；离线快照里按钮是灰的，悬停说明为什么 */
const viewBtn = (store, title, cls) => `<button class="${cls}" data-view="${esc(store)}" data-title="${esc(title)}"${api ? '' : ` disabled title="${esc(S.view_needs_service)}"`}>${esc(S.view)}</button>`;
let selected = null, lineOn = null, lastRows = new Map(), drawn = false;
/* 悬浮面板跟着选中走：选中会展开的那块、或者它里面的一块，面板就露着；选别的、点空白处、按 Esc 就收起。
   pop：人点开的才放一次弹出动画，数据更新重画后放回来的不放 */
const folderOf = id => !id || !N[id] ? '' : N[id].folder ? id : N[id].parent || '';
function showFly(id) { map.querySelectorAll('.fly').forEach(f => { f.classList.toggle('open', f.dataset.fly === id); f.classList.toggle('pop', drawn && f.dataset.fly === id); });
  map.querySelectorAll('.tile.folder').forEach(t => t.classList.toggle('open', t.dataset.id === id)); }
function trace(id) { const ns = new Set([id]), es = new Set();
  const walk = fwd => { const q = [id], seen = new Set([id]);
    while (q.length) { const c = q.pop(); E.forEach((e, i) => { const a = fwd ? e.from : e.to, b = fwd ? e.to : e.from;
      if (a === c) { es.add(i); ns.add(b); if (!seen.has(b)) { seen.add(b); q.push(b); } } }); } };
  walk(true); walk(false); return {ns, es}; }
function paint(ns, es) { map.classList.toggle('focus', !!ns);
  map.querySelectorAll('.tile').forEach(t => t.classList.toggle('on', !!ns && ns.has(t.dataset.id)));
  map.querySelectorAll('.edge').forEach(p => p.classList.toggle('on', !!es && es.has(+p.dataset.e))); }
function select(id) { selected = id; lineOn = null; document.getElementById('q').value = '';
  document.querySelectorAll('#lines .chip').forEach(c => c.classList.remove('active'));
  map.querySelectorAll('.tile').forEach(t => t.classList.toggle('sel', t.dataset.id === id));
  showFly(folderOf(id));
  if (!id) { paint(null, null); detail(null); return; }
  const n = N[id], seeds = n.head ? G.nodes.filter(m => m.group === n.group).map(m => m.id) : [id], ns = new Set(), es = new Set();
  seeds.forEach(k => { const t = trace(k); t.ns.forEach(x => ns.add(x)); t.es.forEach(x => es.add(x)); });
  /* 子磁贴和「大肥鱼设置」没有连线，没有什么可追踪：只描边，不把整张图压暗。会展开又有连线的（语音）：线照样亮，它里面的卡片也亮着 */
  if ((n.folder || n.parent) && !es.size) paint(null, null);
  else { G.nodes.forEach(m => { if (n.folder && m.parent === id) ns.add(m.id); }); paint(ns, es); }
  detail(id);
  if (drawn) { toTop(); cam.reveal(flies.find(f => f.id === folderOf(id)) || n); } }      /* 从右栏跳过去的可能在视野外面 */
const buttons = list => list.map(q => actionButton(S, q, api).replace(' mini', '')).join('');
function detail(id) { const box = document.getElementById('detail');
  if (!id) { box.innerHTML = `<h2>${esc(S.help_title)}</h2><p class="hint">${esc(S.help_text).split('\n').join('<br>')}</p>`; return; }
  const n = N[id], k = G.kinds[n.kind] || {}, out = E.filter(e => e.from === id), inn = E.filter(e => e.to === id), src = n.source || {};
  /* 「在 VS Code 打开」。WSL 里的路径走远程链接：VS Code 默认把它当文件夹开，结尾带 :行号 才当文件——
     不带的话点一个文件会开出空白窗口。是目录（src.dir）就不带。发行版名字没探到时不给链接，只留路径。
     两种链接都带 ?windowId=_blank：让 VS Code 开一个新窗口，而不是把文件塞进手头正开着的那个项目里。 */
  const enc = path => encodeURI(path.replace(/\\/g, '/')).replace(/#/g, '%23').replace(/\?/g, '%3F');
  const target = !src.path ? '' : src.env !== 'wsl' ? 'vscode://file/' + enc(src.path)
    : src.distro ? `vscode://vscode-remote/wsl+${src.distro}${enc(src.path)}${src.dir ? '' : ':1'}` : '';
  const link = target && target + '?windowId=_blank';
  /* 要处理的（坏了、待授权、警告）在前，这台机器上没有的垫底；探测不到的和正常的不分先后，保持数据给的顺序 */
  const rank = r => r.state === 'off' ? 2 : r.state === 'ok' || r.state === 'unknown' || r.state === 'live' || r.state === 'quiet' ? 1 : 0;
  const rows = (n.items || []).slice().sort((a, b) => rank(a) - rank(b));
  const todo = G.quests.find(q => q.node === id && q.action);     /* 这块磁贴名下有带动作的待处理（装 hooks）：详情里也给一个按钮；磁贴自己带 actions 的（知识库克隆）用它的，一直都在 */
  const own = n.actions ? n.actions.map(a => ({action: a})) : todo ? [todo] : [];      /* 标了 last 的（添加、删除）排到这排按钮的最后 */
  /* 时间值后面补「· N 小时前」；列表默认紧凑：带 more 的条目折着，点 ▸ 展开；超过 5 条给一个筛选框 */
  const when = v => { const a = ago(v, S); return esc(v) + (a ? `<span class="ago"> · ${esc(a)}</span>` : ''); };
  const keyOf = r => id + '\u0000' + r.name, open = r => expandAll || expanded.has(keyOf(r)), q = filters.get(id) || '';
  lastRows = new Map(rows.map(r => [r.name, r]));
  const tools = !rows.length ? '' : `<div class="ltools"><span class="lcount">${esc(String(S.list_count || '{n}').replace('{n}', rows.length))}</span>` +
    (rows.length > 5 ? `<input class="lfilter" data-filter="${esc(id)}" value="${esc(q)}" placeholder="${esc(S.list_filter)}" aria-label="${esc(S.list_filter)}">` : '') +
    (rows.some(r => r.more) ? `<button class="peek" data-expand-all="1">${esc(expandAll ? S.collapse_all : S.expand_all)}</button>` : '') + '</div>';
  const nb = (list, key) => list.map(e => `<button data-go="${e[key]}"><i class="dot ${e.state === 'broken' ? 'bad' : e.state}"></i>${esc(N[e[key]].title)}${e.label ? ' · ' + esc(e.label) : ''}<span style="color:var(--muted)">${ESTATE[e.state]}</span></button>`).join('');
  box.innerHTML = `<h2>${esc(k.name || n.kind)} · ${esc(R[n.region].title)}</h2><h3>${esc(n.title)}</h3>
    ${n.folder && !out.length && !inn.length ? '' : `<div style="display:flex;gap:8px;align-items:center;font-size:12.5px;margin-top:4px"><i class="dot ${n.state}"></i>${STATE[n.state] || ''}</div>`}
    <dl class="kv">${(n.facts || []).filter(f => f[1] !== undefined && f[1] !== null && f[1] !== '').map(([a, b]) => `<dt>${esc(a)}</dt><dd>${when(b)}</dd>`).join('')}</dl>
    ${n.flow ? `<h2>${esc(S.flow_title)}</h2><div class="flow">${rich(n.flow)}</div>` : ''}
    ${rows.length ? tools + `<div class="list">${rows.map(r => `<div class="item" data-row="${esc(r.name)}"${rowMatches(r, q) ? '' : ' hidden'}><div class="row">` +
      (r.more ? `<button class="fold" data-toggle="${esc(r.name)}" aria-expanded="${open(r)}">${open(r) ? '▾' : '▸'}</button>` : '<i class="fold-gap"></i>') +
      `<i class="dot ${r.state === 'auth' ? 'warn' : r.state}"></i>${esc(r.name)}<small>${esc(r.detail || '')}</small>${r.view ? viewBtn(r.view, r.name, 'peek') : ''}</div>` +
      (r.more ? `<dl class="more"${open(r) ? '' : ' hidden'}>${r.more.map(([a, b]) => `<dt>${esc(a)}</dt><dd>${when(b)}</dd>`).join('')}</dl>` : '') + '</div>').join('')}</div>` : ''}
    ${src.path ? `<div class="path">${esc(src.path)}${src.key ? '<br>→ ' + esc(src.key) : ''}</div>` : ''}
    <div class="btns">${buttons(own.filter(q => !q.action.last))}${n.settings ? `<button class="btn" data-settings="${esc(n.settings)}" data-title="${esc(n.title)}"${api ? '' : ` disabled title="${esc(S.settings_needs_service)}"`}>${esc(S.settings_open)}</button>` : ''}${n.view ? viewBtn(n.view, n.title, 'btn') : ''}${n.memory ? `<button class="btn" data-memory="1">${esc(S.memory_button)}</button>` : ''}${n.instructions ? `<button class="btn" data-instructions="1">${esc(S.instr_button)}</button>` : ''}${link ? `<a class="btn" href="${esc(link)}">${esc(S.open_vscode)}</a>` : ''}${src.path ? `<button class="btn" data-copy="${esc(src.path)}">${esc(S.copy_path)}</button>` : ''}
      ${n.page ? `<span class="btn ghost" title="${esc(S.settings_hint)}">${esc(S.settings_at.replace('{page}', n.page))}</span>` : ''}${buttons(own.filter(q => q.action.last))}</div>
    ${n.folder ? `<h2 style="margin-top:14px">${esc(S.folder_inside)}</h2><div class="nb">${G.nodes.filter(m => m.parent === id).map(m => m.face      /* 有自己的页的：去它那张卡片；只有设置的：直接打开设置 */
      ? `<button data-go="${m.id}"><i class="dot ${m.state}"></i>${esc(m.title)}</button>`
      : `<button data-settings="${esc(m.settings)}" data-title="${esc(m.title)}"${api ? '' : ` disabled title="${esc(S.settings_needs_service)}"`}><i class="dot ${m.state}"></i>${esc(m.title)}</button>`).join('')}</div>` : ''}
    ${out.length ? `<h2 style="margin-top:14px">${esc(S.uses)}</h2><div class="nb">${nb(out, 'to')}</div>` : ''}
    ${inn.length ? `<h2 style="margin-top:14px">${esc(S.used_by)}</h2><div class="nb">${nb(inn, 'from')}</div>` : ''}`; }
function pickLine(k) { select(null); lineOn = k;
  document.querySelectorAll('#lines .chip').forEach(x => x.classList.toggle('active', x.dataset.line === k)); if (!k) return;
  const ns = new Set(), es = new Set(); E.forEach((e, i) => { if (e.line === k) { es.add(i); ns.add(e.from); ns.add(e.to); } }); paint(ns, es); }
function search(text) { const q = text.trim().toLowerCase(); if (!q) return paint(null, null);
  /* 收着的子磁贴搜到了：收着它的那一块也亮 */
  paint(new Set(G.nodes.filter(n => [n.title, n.sub, ...(n.lines || []), (G.kinds[n.kind] || {}).name, ...(n.facts || []).reduce((all, f) => all.concat(f), []), ...(n.items || []).map(p => p.name), ...(n.items || []).reduce((all, p) => all.concat((p.more || []).map(m => m[1])), []), (n.source || {}).path, (n.source || {}).key].join(' ').toLowerCase().includes(q)).reduce((ids, n) => ids.concat(n.id, n.parent || []), [])), new Set()); }
map.addEventListener('click', ev => { const act = ev.target.closest('[data-action]');      /* 磁贴正面的按钮：只发动作，不选中磁贴 */
  if (act) { press(act); return; }
  const t = ev.target.closest('.tile');
  if (!t && ev.target.closest('.fly')) return;      /* 点在面板的空隙里：什么也不做 */
  const id = t && t.dataset.id, again = !!t && !tl.isOpen() && (N[id].folder ? folderOf(selected) === id : selected === id);
  pick(again ? N[id].parent || null : id); }, on);      /* 再点一次：子磁贴退回它那一块，别的取消选中 */
/* Esc 收起悬浮面板。上面盖着别的窗口（设置、记忆、文件）时归它们：它们的监听先挂，关掉时会标记这次按键用过了 */
document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && !ev.defaultPrevented && folderOf(selected)) select(null); }, on);
/* 列表内筛选：不重画（重画会丢掉输入焦点），只改每条的 hidden */
function applyFilter(id) { const q = filters.get(id) || '';
  document.getElementById('detail').querySelectorAll('.list .item').forEach(it => { const r = lastRows.get(it.dataset.row); it.hidden = !!r && !rowMatches(r, q); }); }
document.getElementById('detail').addEventListener('input', ev => { const f = ev.target.closest('[data-filter]'); if (!f) return;
  filters.set(f.dataset.filter, f.value); applyFilter(f.dataset.filter); }, on);
document.getElementById('detail').addEventListener('click', ev => {
  const act = ev.target.closest('[data-action]'); if (act) return press(act);
  const tog = ev.target.closest('[data-toggle]'); if (tog) { const k = selected + '\u0000' + tog.dataset.toggle; if (expanded.has(k)) expanded.delete(k); else expanded.add(k); return detail(selected); }
  if (ev.target.closest('[data-expand-all]')) { expandAll = !expandAll; store.set('panorama-rows', expandAll ? 'all' : 'compact'); return detail(selected); }
  const go = ev.target.closest('[data-go]'); if (go) return pick(go.dataset.go);
  const see = ev.target.closest('[data-view]'); if (see) return files.open(see.dataset.view, see.dataset.title);
  const set = ev.target.closest('[data-settings]'); if (set) return panel.open(set.dataset.settings, set.dataset.title);
  if (ev.target.closest('[data-memory]')) return memo.open();
  if (ev.target.closest('[data-instructions]')) return instr.open();
  const cp = ev.target.closest('[data-copy]'); if (cp) { navigator.clipboard?.writeText(cp.dataset.copy); cp.textContent = S.copied; } }, on);
document.getElementById('quests').innerHTML = !G.quests.length ? `<p class="hint">${esc(S.no_quests)}</p>` : G.quests.map(q => `<div class="quest" data-go="${q.node}"><i class="dot ${q.sev}"></i><span>${esc(q.text)}</span>${actionButton(S, q, api)}</div>`).join('');
document.getElementById('quests').addEventListener('click', ev => {
  const act = ev.target.closest('[data-action]'); if (act) return press(act);
  const q = ev.target.closest('[data-go]'); if (q) pick(q.dataset.go); }, on);
document.getElementById('lines').innerHTML = Object.entries(G.lines).map(([k, l]) => `<button class="chip" data-line="${k}" title="${esc(l.tip)}"><i style="background:${l.color}"></i>${esc(l.name)}</button>`).join('');
document.getElementById('lines').addEventListener('click', ev => { const c = ev.target.closest('[data-line]'); if (!c) return;
  pickLine(c.dataset.line === lineOn ? null : c.dataset.line); }, on);
document.getElementById('q').addEventListener('input', ev => search(ev.target.value), on);
document.getElementById('motion').addEventListener('click', ev => { ev.target.textContent = motion.setStill(!motion.still()) ? S.motion_off : S.motion_on; }, on);
const sample = (st, text) => `<span><svg width="54" height="12"><g class="edge st-${st}" style="--lc:#3fc9bb"><path class="rail" d="${st === 'broken' ? 'M2 6H20M34 6H52' : 'M2 6H52'}"/><path class="flow" d="M2 6H52"/>${st === 'broken' ? '<g class="cut" transform="translate(27 6) scale(.7)"><circle r="7.5"/><path d="M-3 -3L3 3M3 -3L-3 3"/></g>' : ''}</g></svg>${text}</span>`;
document.getElementById('legend').innerHTML = ['live', 'ok', 'warn', 'broken', 'unknown', 'off'].map(st => sample(st, esc(ESTATE[st]))).join('');
cam.map(W, H, S);
addEventListener('resize', cam.fit, on);
/* 右栏宽度：拖两列之间的把手改 --aside-w，松手存起来，双击复原；地图跟着重算。单栏（窄屏）时把手藏着。 */
const gutter = document.getElementById('gutter'), rootStyle = document.documentElement && document.documentElement.style;
function setAside(px, persist) { if (!rootStyle || !rootStyle.setProperty) return; const w = clampAside(px); rootStyle.setProperty('--aside-w', w + 'px');
  if (persist) store.set('panorama-aside', String(w)); cam.fit(); }
if (gutter) { gutter.title = S.gutter_tip || ''; const saved = store.get('panorama-aside'); if (saved) setAside(saved);
  gutter.addEventListener('pointerdown', ev => { ev.preventDefault(); gutter.classList.add('drag'); let last = null;
    const move = e => { last = clampAside(innerWidth - e.clientX - 16); setAside(last); };
    const up = () => { gutter.classList.remove('drag'); removeEventListener('pointermove', move); removeEventListener('pointerup', up); if (last !== null) setAside(last, true); };
    addEventListener('pointermove', move); addEventListener('pointerup', up); }, on);
  gutter.addEventListener('dblclick', () => setAside(380, true), on); }
document.getElementById('title').textContent = S.title;
document.getElementById('q').placeholder = S.search_placeholder;
document.getElementById('motion').textContent = motion.still() ? S.motion_off : S.motion_on;
document.getElementById('motion').title = S.motion_tip || '';
/* 明暗的钮：写的是点了会换成什么（和会话看板一样） */
const themeBtn = document.getElementById('theme'), sayTheme = now => { themeBtn.textContent = now === 'dark' ? S.sessions_theme_light : S.sessions_theme_dark; };
sayTheme(theme.follow((G.page || {}).theme)); themeBtn.title = S.theme_tip || '';
themeBtn.addEventListener('click', () => sayTheme(theme.flip()), on);
document.getElementById('memory-open').textContent = S.memory_button;
document.getElementById('memory-open').addEventListener('click', () => memo.open(), on);
document.getElementById('instructions-open').textContent = S.instr_button;
document.getElementById('instructions-open').addEventListener('click', () => instr.open(), on);
document.getElementById('quests-title').textContent = S.quests_title;
document.getElementById('meta').textContent = G.meta.summary;
document.getElementById('foot').textContent = S.footer;
/* WSL 那半张图还在后台探测：这里只管提示条露不露；怎么等到新数据由 boot.js 管 */
const pending = document.getElementById('pending'); pending.hidden = !G.meta.pending; if (G.meta.pending) pending.textContent = S.pending;
detail(null);
/* 重画之后把用户正看着的东西放回去：选中的节点优先，其次是线路筛选，再其次是搜索词 */
const fresh = coming && G.nodes.find(m => m.settings === coming);
if (fresh) { coming = ''; select(fresh.id); }
else if (kept && kept.selected && N[kept.selected]) select(kept.selected);
else if (kept && kept.lineOn && G.lines[kept.lineOn]) pickLine(kept.lineOn);
else if (kept && kept.query) { document.getElementById('q').value = kept.query; search(kept.query); }
else paint(null, null);      /* 刚才选中的那块没了（删掉的模型服务）：地图不能还压着暗 */
drawn = true;
motion.wake();      /* 每画一次（第一次、数据变了原地重画）都放一段动效 */
/* 翻到某一组设置：选中管它的那块磁贴，打开它的设置面板（设置窗口里「到配置全景里改」经网址传来） */
function openSettings(group) { const n = G.nodes.find(m => m.settings === group);
  if (!n || !api) return false;
  select(n.id); panel.open(group, n.title); return true; }
return {select: id => select(N[id] ? id : null), openSettings,
  capture: () => ({selected, lineOn, query: document.getElementById('q').value}),
  dispose: () => off.abort()};
}

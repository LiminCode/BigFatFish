/* 会话看板的脚本（/report/sessions）：取令牌 → 向 /api/report/sessions 要那张表 → 按栏画出来 → 带着编号去等更新
   （会话换了阶段、点了按钮，服务都会发布新的一份，页面原地重画）。

   页面自己只管看法：搜索词、主题片、顶上那排筛选、哪一栏折着、哪一行展开着、正在给哪一行写「下一步」。这些不发给服务，重画后还在；
   筛选还记在本机（localStorage），重开页面照旧。看板自己的深色 / 浅色也记在那里（顶上的钮）：没点过就跟服务给的（肥鱼「外观」里的主题），
   点过的算数，只管这一张页面。
   「等你」那一栏里有 Claude 停着等人的行（row.wait > 0）整片颜色在呼吸，其中等得最久的一行是「下一个」（nextKey）；在干活的行边框上有光在走。
   效果全在 sessions.css 里，这里只给行加类名和几个空元素。它们不是一直动：来了新的一份、或者人在页面上动鼠标 / 键盘时放一小段，
   之后停成静止画面（motion.js 的闸门；常开着的看板不该一直占着显卡）。顶上的「下一个 ↓」点了才滚过去——重画、来新数据都不替人滚屏。
   改东西一律 POST /api/actions/session_board {op, keys | key, days?, text?, on?}：done / park / keep / note / fav / jump / rescan。
   页面不自己改表，等服务的新数据。 */
import {esc, fill, ago, ICONS} from './util.js';
import {takeToken, makeApi, follow, banner} from './client.js';
import {motionGate} from './motion.js';
import {themeSwitch} from './theme.js';

/* 看板自己的图标（24×24 线描，描边跟字色走）：阶段、来源、WSL、标签页、详情各项。认不出的不画 */
var BOARD_ICONS = {
  play: '<circle cx="12" cy="12" r="9"/><path d="M10 8.5l5 3.5-5 3.5z"/>',
  sleep: '<path d="M3.5 11.5h7.5l-7.5 9h7.5M14 4h6.5L14 11.5h6.5"/>',              /* 休息中：一大一小两个 Z */
  ask: '<circle cx="12" cy="12" r="9"/><path d="M9.3 9.4a2.8 2.8 0 0 1 5.4 1c0 2-2.7 2.3-2.7 4.2M12 17.6h.01"/>',   /* 等你回复：问号 */
  shield: '<path d="M12 3l8 3v6c0 4.5-3.5 8-8 9-4.5-1-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  pause: '<circle cx="12" cy="12" r="9"/><path d="M10 9v6M14 9v6"/>',
  off: '<circle cx="12" cy="12" r="8"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="1.5"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  bell: ICONS.bell,
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  /* VS Code 自己的标（Simple Icons 的路径，CC0；标志归微软，这里只用来认出是哪个编辑器）。实心，见 sessions.css 的 .ic-vscode */
  vscode: '<path d="M23.15 2.587L18.21.21a1.494 1.494 0 0 0-1.705.29l-9.46 8.63-4.12-3.128a.999.999 0 0 0-1.276.057L.327 7.261A1 1 0 0 0 .326 8.74L3.899 12 .326 15.26a1 1 0 0 0 .001 1.479L1.65 17.94a.999.999 0 0 0 1.276.057l4.12-3.128 9.46 8.63a1.492 1.492 0 0 0 1.704.29l4.942-2.377A1.5 1.5 0 0 0 24 20.06V3.939a1.5 1.5 0 0 0-.85-1.352zm-5.146 14.861L10.826 12l7.178-5.448v10.896z"/>',
  /* Windows 11 的四块方，实心蓝（.ic-windows） */
  windows: '<path d="M3 3h8.4v8.4H3zM12.6 3H21v8.4h-8.4zM3 12.6h8.4V21H3zM12.6 12.6H21V21h-8.4z"/>',
  /* Claude 桌面版：Claude 的星芒，Claude 的橙（.ic-desktop） */
  desktop: ICONS.claude,
  /* Antigravity：一道拱（自己画的记号，不是它的商标） */
  antigravity: '<path d="M4 20c3 0 4.500-3 5.500-7S11 5 12 5s1.500 4 2.500 8 2.500 7 5.500 7"/>',
  /* Gemini：四角星（自己画的记号，不是它的商标） */
  gemini: '<path d="M12 3c.8 5.200 3.800 8.200 9 9-5.200.8-8.200 3.800-9 9-.8-5.200-3.800-8.200-9-9 5.200-.8 8.200-3.800 9-9z"/>',
  terminal: ICONS.terminal,
  gear: ICONS.gear,
  /* WSL：Ubuntu 的「朋友圈」——橙底圆（bd），白色断开的圆环（rg，三个缺口对着三个头）和三个头（mk）。选中的筛选片里反过来：白底橙环 */
  wsl: '<circle class="bd" cx="12" cy="12" r="12"/><circle class="rg" cx="12" cy="12" r="5.4" stroke-dasharray="8.3 3" stroke-dashoffset="9.8"/>' +
    '<circle class="mk" cx="20.4" cy="12" r="2.2"/><circle class="mk" cx="7.8" cy="19.27" r="2.2"/><circle class="mk" cx="7.8" cy="4.73" r="2.2"/>',
  tab: '<rect x="3" y="5" width="18" height="15" rx="1.5"/><path d="M3 10h18M9 5v5"/>',
  notab: '<rect x="3" y="5" width="18" height="15" rx="1.5" stroke-dasharray="3 2.5"/>',
  user: ICONS.user,
  claude: ICONS.claude,
  folder: ICONS.folder,
  branch: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 7v10M18 10c0 4-6 4-12 7"/>',
  grid: '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/>',
  file: ICONS.file,
};
var PHASE_ICON = {working: 'play', resting: 'sleep', waiting: 'ask', review: 'shield', stalled: 'pause'};
var STATE_ICON = {due: 'bell', done: 'check', parked: 'calendar'};
var HOST_ICON = {antigravity: 'antigravity', gemini: 'gemini', vscode: 'vscode', desktop: 'desktop', terminal: 'terminal', wsl: 'terminal', script: 'gear'};

/* 顶上那排筛选：四组，组里多选是「或」，组和组之间是「且」。of(row) 说这一行落在组里哪个值上；values 是显示顺序 */
var FACETS = [
  {id: 'host', label: 'sessions_f_host', values: ['vscode', 'desktop', 'terminal', 'antigravity', 'gemini', 'script', 'other'],
    of: function (row) { return row.host === 'wsl' ? 'terminal' : (row.host || 'other'); }},       /* WSL 终端和本机终端算一种 */
  {id: 'side', label: 'sessions_f_side', values: ['win', 'wsl'], of: function (row) { return row.side === 'wsl' ? 'wsl' : 'win'; }},
  {id: 'phase', label: 'sessions_f_phase', values: ['run', 'wait', 'rest', 'off'], of: function (row) {
    var p = row.phase;
    return p === 'working' ? 'run' : p === 'waiting' || p === 'review' || p === 'stalled' ? 'wait' : p === 'resting' ? 'rest' : 'off';  /* stalled 在「等你」那栏，筛选里也算等你 */
  }},
  {id: 'tab', label: 'sessions_f_tab', values: ['open', 'closed'], of: function (row) { return row.tab ? 'open' : 'closed'; }},
];
var FACET_ICON = {host: {antigravity: 'antigravity', gemini: 'gemini', vscode: 'vscode', desktop: 'desktop', terminal: 'terminal', script: 'gear'}, side: {win: 'windows', wsl: 'wsl'},
  phase: {run: 'play', wait: 'ask', rest: 'sleep', off: 'off'}, tab: {open: 'tab', closed: 'notab'}};

/* 程序自己的图标（服务从本机装的那个程序里取，随数据送来）：{种类: data:image/png…}。没有的画上面那些记号 */
var appIcons = {};
export function useAppIcons(given) {
  appIcons = {};
  Object.keys(given || {}).forEach(function (kind) {
    if (/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(given[kind])) appIcons[kind] = given[kind];
  });
}

function icon(name) {
  if (appIcons[name]) return '<img class="ic app" src="' + appIcons[name] + '" alt="">';
  return BOARD_ICONS[name] ? '<svg class="ic ic-' + name + '" viewBox="0 0 24 24" aria-hidden="true">' + BOARD_ICONS[name] + '</svg>' : '';
}

/* 这一行合不合顶上那排筛选。picked：{组: {值: true}}；skip：算某一组的数字时不看这一组自己 */
export function facetsMatch(row, picked, skip) {
  for (var i = 0; i < FACETS.length; i++) {
    var facet = FACETS[i], on = picked && picked[facet.id];
    if (facet.id === skip || !on) continue;
    if (!on[facet.of(row)]) return false;
  }
  return true;
}

/* 一行合不合筛选：主题片要正好是它；顶上那排筛选都合；搜索词在标题、主题、提问、Claude 最后说的、下一步、目录、分支、工作区里
   任一处出现（不分大小写） */
export function sessionMatches(row, query, topic, picked) {
  if (topic && row.topic !== topic) return false;
  if (picked && !facetsMatch(row, picked)) return false;
  var q = String(query || '').trim().toLowerCase();
  if (!q) return true;
  return [row.title, row.topic, row.prompt, row.reply, row.note, row.cwd, row.branch, row.workspace].join(' ').toLowerCase().indexOf(q) >= 0;
}

/* 「下一个」是哪一行：有 Claude 停着等人的行里等得最久的那个。谁算在等、谁先谁后是服务排的（row.wait：1 = 等得最久，0 = 不算，
   见 session_board.waiting_order），页面只在 shown(row) 为真的行里取名次最前的——筛选把等得最久的筛掉了，就轮到筛出来的里面最前的。
   没有就是空串 */
export function nextKey(sections, shown) {
  var best = null;
  (sections || []).forEach(function (section) {
    (section.rows || []).forEach(function (row) {
      if (row.wait > 0 && (!shown || shown(row)) && (!best || row.wait < best.wait)) best = row;
    });
  });
  return best ? best.key : '';
}

/* 主题的颜色：按名字算出 0..7 里的一个，同一个主题在行里和顶上那排片里总是同一个色（sessions.css 的 .tone-N） */
export function topicTone(name) {
  var text = String(name || ''), hash = 0;
  for (var i = 0; i < text.length; i++) hash = (hash * 31 + text.charCodeAt(i)) % 2147483647;
  return hash % 8;
}

/* 页面顶上那排主题片：没收掉的对话里出现两次以上的主题，多的在前，最多 limit 个。picked：只数合顶上那排筛选的 */
export function topTopics(sections, limit, picked) {
  var counts = {}, order = [];
  (sections || []).forEach(function (section) {
    if (section.id === 'done') return;
    (section.rows || []).forEach(function (row) {
      if (!row.topic || (picked && !facetsMatch(row, picked))) return;
      if (!(row.topic in counts)) { counts[row.topic] = 0; order.push(row.topic); }
      counts[row.topic]++;
    });
  });
  return order.filter(function (name) { return counts[name] > 1; })
    .sort(function (a, b) { return counts[b] - counts[a] || order.indexOf(a) - order.indexOf(b); })
    .slice(0, limit).map(function (name) { return {topic: name, count: counts[name]}; });
}

/* 顶上那排筛选。每个选项后面的数字是「再点它会多出 / 剩下几个」：按别的组已选的、搜索词和主题片筛过，不看本组自己（所以同组再点是「或」）。
   「完成」那一栏不算（和主题片一样）。整份表里没有的选项不画（选着的除外），剩不到两个选项的组整组不画 */
export function facetsHtml(sections, S, query, topic, picked) {
  var total = {}, count = {}, label = {host: {}}, any = false;
  FACETS.forEach(function (facet) { total[facet.id] = {}; count[facet.id] = {}; if (picked[facet.id]) any = true; });
  (sections || []).forEach(function (section) {
    if (section.id === 'done') return;
    (section.rows || []).forEach(function (row) {
      var matches = sessionMatches(row, query, topic);
      FACETS.forEach(function (facet) {
        var value = facet.of(row);
        total[facet.id][value] = (total[facet.id][value] || 0) + 1;
        if (matches && facetsMatch(row, picked, facet.id)) count[facet.id][value] = (count[facet.id][value] || 0) + 1;
      });
      if (row.host_text && !label.host[FACETS[0].of(row)]) label.host[FACETS[0].of(row)] = row.host_text;
    });
  });
  function text(facet, value) {
    if (facet.id === 'host') return label.host[value] || (value === 'other' ? S.sessions_f_other : value);
    if (facet.id === 'side') return value === 'wsl' ? 'WSL' : 'Windows';
    return S['sessions_f_' + (facet.id === 'tab' ? 'tab_' : '') + value] || value;
  }
  var html = FACETS.map(function (facet) {
    var on = picked[facet.id] || {};
    var values = facet.values.filter(function (value) { return total[facet.id][value] || on[value]; });
    if (values.length < 2) return '';
    return '<span class="fg"><span class="fl">' + esc(S[facet.label] || '') + '</span>' + values.map(function (value) {
      var n = count[facet.id][value] || 0;
      return '<button class="chip f f-' + facet.id + '-' + value + (on[value] ? ' on' : n ? '' : ' zero') + '" data-op="facet" data-facet="' + facet.id +
        '" data-value="' + value + '" aria-pressed="' + (on[value] ? 'true' : 'false') + '">' + icon((FACET_ICON[facet.id] || {})[value]) +
        esc(text(facet, value)) + '<i>' + n + '</i></button>';
    }).join('') + '</span>';
  }).join('');
  return html + (any ? '<button class="chip clear" data-op="facet-clear">' + esc(S.sessions_f_clear || '') + '</button>' : '');
}

/* 存在本机的筛选 ↔ {组: {值: true}}：只认 FACETS 里有的组和值，坏的、认不出的一律当没选 */
export function readPicked(text) {
  var picked = {}, raw;
  try { raw = JSON.parse(text || '{}'); } catch (e) { return picked; }
  FACETS.forEach(function (facet) {
    var values = raw && Array.isArray(raw[facet.id]) ? raw[facet.id] : [];
    values.forEach(function (value) {
      if (facet.values.indexOf(value) < 0) return;
      (picked[facet.id] = picked[facet.id] || {})[value] = true;
    });
  });
  return picked;
}
function writePicked(picked) {
  var out = {};
  Object.keys(picked).forEach(function (id) { out[id] = Object.keys(picked[id]); });
  return JSON.stringify(out);
}

/* 展开后的详情：每项一个图标；路径、分支、命令用代码格式，提问和工作区名是话，照常排 */
function detailHtml(row, S) {
  function line(name, label, value, opts) {
    if (!value) return '';
    var o = opts || {};
    return '<dt>' + icon(name) + esc(label) + '</dt><dd>' + (o.code ? '<code>' + esc(value) + '</code>' : esc(value)) + (o.after || '') +
      (o.copy ? '<button class="btn ghost sm" data-op="copy" data-copy="' + esc(value) + '">' + esc(S.sessions_copy || '') + '</button>' : '') + '</dd>';
  }
  return '<dl class="more">' + line('user', S.sessions_d_prompt, row.prompt) + line('folder', S.sessions_d_cwd, row.cwd, {code: true, copy: true}) +
    line('branch', S.sessions_d_branch, row.branch, {code: true}) + line('grid', S.sessions_d_workspace, row.workspace) +
    line('file', S.sessions_d_store, row.store, {code: true, after: row.size ? '<span class="size">' + esc(row.size) + '</span>' : ''}) +
    line('terminal', S.sessions_d_resume, row.resume, {code: true, copy: true}) + '</dl>';
}

/* 一行。view：{open, parking, editing, draft, park[], now, next}——这一行展开着没有、搁置的几个选项露没露出来、是不是正在写下一步、
   是不是「下一个」。有 Claude 停着等人的行（row.wait > 0）带 flow 和两个空元素（.fx-edge / .fx-fill）：整片颜色在呼吸；
   在干活的行（没被搁置、没标完成）带 run 和三个空元素（.fx-top / .fx-right / .fx-bottom）：边框上有光在走。效果全在 sessions.css 里
   （放真元素不放伪元素：Chrome 给伪元素上的动画每秒在主线程重算十几次样式）；「下一个」再带 next 和标题前的那个记号 */
export function rowHtml(row, S, view) {
  var waits = row.wait > 0, runs = !waits && row.phase === 'working' && !row.state;
  var cls = 'row' + (row.state ? ' st-' + row.state : '') + (row.phase ? ' ph-' + row.phase : '') + (waits ? ' flow' : '') + (runs ? ' run' : '') +
    (view.next ? ' next' : '') + (row.fav ? ' fav' : '') + (view.open ? ' open' : '');
  var fx = (waits ? ['edge', 'fill'] : runs ? ['top', 'right', 'bottom'] : []).map(function (name) {
    return '<i class="fx fx-' + name + '" aria-hidden="true"></i>';
  }).join('');
  var chips = (row.topic ? '<button class="chip topic tone-' + topicTone(row.topic) + '" data-op="topic" data-topic="' + esc(row.topic) + '">' + esc(row.topic) + '</button>' : '') +
    (row.host_text ? '<span class="src h-' + esc(row.host) + '">' + icon(HOST_ICON[row.host]) + esc(row.host_text) + '</span>' : (row.where ? '<span class="src">' + esc(row.where) + '</span>' : '')) +
    (row.side === 'wsl' ? '<span class="wsl">' + icon('wsl') + 'WSL</span>' : '') +
    (row.tab ? '<span class="chip tab">' + icon('tab') + esc(S.sessions_tab_open || '') + '</span>' : '');
  var phaseIcon = icon(STATE_ICON[row.state] || PHASE_ICON[row.phase] || 'off');
  var when = row.state === 'parked' || row.state === 'due' ? fill(S.sessions_until, {date: row.until}) : (ago(row.seen, S, view.now) || row.seen);
  var acts = '<button class="btn" data-op="jump">' + esc(S.sessions_open || '') + '</button>';
  if (row.state === 'done' || row.state === 'parked') {
    acts += '<button class="btn ghost" data-op="keep">' + esc(S.sessions_keep || '') + '</button>';
  } else {
    acts += '<button class="btn ghost" data-op="done">' + esc(S.sessions_done || '') + '</button>' +
      '<button class="btn ghost" data-op="park-menu">' + esc(S.sessions_park || '') + '</button>';
    if (row.state === 'due') acts += '<button class="btn ghost" data-op="keep">' + esc(S.sessions_keep || '') + '</button>';
  }
  if (!row.note && !view.editing) acts += '<button class="btn ghost" data-op="note-edit">' + esc(S.sessions_note_add || '') + '</button>';
  /* 收藏：哪一栏的行都能点（收藏的行在等你 / 在跑 / 完成时不在「收藏」那一栏，靠标题前的星认） */
  acts += '<button class="btn ghost" data-op="fav">' + esc((row.fav ? S.sessions_unfav : S.sessions_fav) || '') + '</button>';
  var parks = view.parking ? '<div class="parks">' + (view.park || []).map(function (choice) {
    return '<button class="btn ghost sm" data-op="park" data-days="' + esc(choice.days) + '">' + esc(choice.label) + '</button>';
  }).join('') + '</div>' : '';
  var note = '';
  if (view.editing) {
    note = '<div class="l3 edit"><input class="note-in" id="note-in" maxlength="300" placeholder="' + esc(S.sessions_note_placeholder || '') +
      '" value="' + esc(view.draft || '') + '"><button class="btn sm" data-op="note-save">' + esc(S.sessions_note_save || '') +
      '</button><button class="btn ghost sm" data-op="note-cancel">' + esc(S.sessions_note_cancel || '') + '</button></div>';
  } else if (row.note) {
    note = '<div class="l3"><button class="note has" data-op="note-edit"><b>' + esc(S.sessions_note_label || '') + '</b>' + esc(row.note) + '</button></div>';
  }
  return '<div class="' + cls + '" data-key="' + esc(row.key) + '">' +
    fx +
    '<button class="tog" data-op="toggle" aria-expanded="' + (view.open ? 'true' : 'false') + '">' + (view.open ? '▾' : '▸') + '</button>' +
    '<div class="main"><div class="l1">' + (view.next ? '<span class="nx">' + esc(S.sessions_next || '') + '</span>' : '') +
    (row.fav ? '<span class="star" title="' + esc(S.sessions_fav_mark || '') + '">★</span>' : '') +
    '<span class="name">' + esc(row.title) + '</span>' +
    '<span class="ph">' + phaseIcon + esc(row.phase_text || '') + '</span>' + chips + '</div>' +
    (row.prompt ? '<div class="tile ask">' + icon('user') + '<div class="say"><b>' + esc(S.sessions_prompt_label || '') + '</b>' + esc(row.prompt) + '</div></div>' : '') +
    (row.reply ? '<div class="tile reply' + (row.speaker ? ' other' : '') + '">' + icon(row.speaker ? HOST_ICON[row.host] : 'claude') + '<div class="say"><b>' + esc(row.speaker ? row.speaker + (S.sessions_reply_colon || ': ') : S.sessions_reply_label || '') + '</b>' + esc(row.reply) + '</div></div>' : '') + note + (view.open ? detailHtml(row, S) : '') + '</div>' +
    '<div class="side"><span class="ago">' + esc(when) + '</span><div class="acts">' + acts + '</div>' + parks + '</div></div>';
}

/* 一栏。rows 是筛过的那些；view：{folded, open{}, parking, editing, draft, park[], now, next（「下一个」那一行的键）} */
export function sectionHtml(section, rows, S, view) {
  var all = (section.rows || []).length;
  var head = '<h2><button class="fold" data-op="fold" data-section="' + esc(section.id) + '">' + (view.folded ? '▸' : '▾') + ' ' + esc(section.title) +
    '</button><span class="n">' + rows.length + (rows.length !== all ? ' / ' + all : '') + '</span>' +
    (section.id === 'stale' && rows.length && !view.folded ? '<button class="btn ghost sm" data-op="all-done" data-section="' + esc(section.id) + '">' +
      esc(S.sessions_all_done || '') + '</button>' : '') + '</h2>';
  if (view.folded) return '<section class="sec folded sec-' + esc(section.id) + '">' + head + '</section>';
  return '<section class="sec sec-' + esc(section.id) + '">' + head + (section.hint ? '<p class="hint">' + esc(section.hint) + '</p>' : '') +
    rows.map(function (row) {
      return rowHtml(row, S, {open: !!view.open[row.key], parking: view.parking === row.key, editing: view.editing === row.key,
        draft: view.draft, park: view.park, now: view.now, next: !!view.next && view.next === row.key});
    }).join('') + '</section>';
}

(function () {
  if (typeof document === 'undefined' || !document.getElementById('board')) return;
  var taken = takeToken('report-token'), api = makeApi(taken.token);
  var el = function (id) { return document.getElementById(id); };
  var dead = false, S = {}, R = {}, alarm = 0;
  var query = '', topic = '', folded = {done: true, parked: true}, open = {}, parking = '', editing = '', draft = '', draftFresh = false;
  var PICKED_KEY = 'sessions-facets', picked = readPicked(local(PICKED_KEY));
  var composing = false, repaintLater = false;   /* 「下一步」里正用输入法打一个词；这期间来的重画先记着 */
  var theme = themeSwitch(document, {get: local, set: local}, 'sessions-theme');   /* 这张看板自己的明暗：没点过就跟肥鱼的主题 */
  var nextUp = '';               /* 此刻标着「下一个」的那一行的键（筛出来的里面等得最久的）；没有就是空 */
  var FLOW_BEAT_MS = 12000;      /* sessions.css 里几个动画的周期（4s、2s）都整除它 */
  var LONGEST_CYCLE_MS = 4000;   /* 其中最长的那个：每过这么久，所有动画同时回到起点（= 静止的样子） */
  /* 告诉样式表「这一拍走到哪了」（负的 animation-delay）：新画出来的行、从静止里醒来的行都接着同一个拍子，不各走各的。
     拍子从动效（重新）开始的那一刻数起（motion.runningFor）：醒来的第一帧是每个动画的起点，和静止的样子接得上 */
  function beat() {
    var board = el('board');
    if (board.style && board.style.setProperty) board.style.setProperty('--sync', -(motion.runningFor() % FLOW_BEAT_MS) + 'ms');
  }
  /* 呼吸和流动只放一小段，之后静止；静下来的那一刻落在整拍上（见 motion.js） */
  var motion = motionGate(document, {onWake: beat, beat: LONGEST_CYCLE_MS});

  function local(key, write) {   /* 本机记着的筛选和明暗；存不了（隐私模式、没有 localStorage）就只在这一页里 */
    try {
      if (typeof localStorage === 'undefined') return '';
      if (write !== undefined) localStorage.setItem(key, write);
      return localStorage.getItem(key) || '';
    } catch (e) { return ''; }
  }
  function sayTheme(now) {          /* 钮上写的是点了会换成什么 */
    el('theme').textContent = (now === 'dark' ? S.sessions_theme_light : S.sessions_theme_dark) || '';
    el('theme').title = S.sessions_theme_tip || '';
  }
  function pick(id, value) {
    var on = picked[id] = picked[id] || {};
    if (on[value]) delete on[value]; else on[value] = true;
    if (!Object.keys(on).length) delete picked[id];
    local(PICKED_KEY, writePicked(picked));
    paint();
  }

  function gone() { dead = true; el('rescan').disabled = true; }   /* 令牌作废：重连也没用 */
  function say(text, cls) { el('status').textContent = text || ''; el('status').className = 'status' + (cls ? ' ' + cls : ''); }
  function shown(row) { return sessionMatches(row, query, topic, picked); }
  function rowsOf(section) { return (section.rows || []).filter(shown); }
  function sectionById(id) { return (R.sections || []).filter(function (section) { return section.id === id; })[0] || null; }
  function rowByKey(key) {
    var found = null;
    (R.sections || []).forEach(function (section) { (section.rows || []).forEach(function (row) { if (row.key === key) found = row; }); });
    return found;
  }

  function paint() {
    if (composing) { repaintLater = true; return; }     /* 重画会把输入框换掉，拼到一半的字就没了：等这个词上了屏再画 */
    /* 输入框也会换成新的一个：刚打开的光标放在末尾；人正在里面打字的，焦点和光标原样还回去；人在别处（搜索框）就不抢焦点 */
    var typed = editing ? el('note-in') : null, caret = null;
    if (editing && draftFresh) caret = [draft.length, draft.length];
    else if (typed) {
      if (typeof typed.value === 'string') draft = typed.value;
      if (document.activeElement === typed) caret = [typed.selectionStart, typed.selectionEnd];
    }
    draftFresh = false;
    /* 搜索、主题片是临时找东西：折着的栏也打开。顶上那排筛选是常开的看法：栏照样折着，栏头写筛出几条 */
    var html = '', count = 0, finding = !!(query || topic), filtering = finding || Object.keys(picked).length > 0;
    nextUp = nextKey(R.sections, shown);
    (R.sections || []).forEach(function (section) {
      var rows = rowsOf(section);
      if (!rows.length && filtering) return;
      count += rows.length;
      html += sectionHtml(section, rows, S, {folded: !!folded[section.id] && !finding, open: open, parking: parking, editing: editing,
        draft: draft, park: R.park || [], next: nextUp});
    });
    /* 重画会把每一行换成新的元素，动画跟着从头来：先对一次拍（beat），新的行接着流，不跳回开头。
       只在重画和从静止里醒来时写这一个值；流动本身没有脚本 */
    beat();
    el('board').innerHTML = html;
    el('next').hidden = !nextUp;
    el('empty').hidden = count > 0;
    el('empty').textContent = filtering ? (S.sessions_no_match || '') : (S.sessions_empty || '');
    el('facets').innerHTML = facetsHtml(R.sections, S, query, topic, picked);
    el('chips').innerHTML = topTopics(R.sections, 14, picked).map(function (item) {
      return '<button class="chip topic tone-' + topicTone(item.topic) + (item.topic === topic ? ' on' : '') + '" data-op="topic" data-topic="' + esc(item.topic) + '">' +
        esc(item.topic) + '<i>' + item.count + '</i></button>';
    }).join('') + (topic ? '<button class="chip clear" data-op="topic" data-topic="">' + esc(S.sessions_all || '') + '</button>' : '');
    if (caret) {
      var input = el('note-in');
      if (input && input.focus) { input.focus(); if (input.setSelectionRange) input.setSelectionRange(caret[0], caret[1]); }
    }
  }

  function show(data) {
    R = data.report || {};
    useAppIcons(R.icons);
    S = data.strings || {};
    document.documentElement.lang = data.page.lang;
    motion.wake();               /* 来了新的一份：呼吸和流动放一段 */
    sayTheme(theme.follow(R.theme));
    document.title = data.page.title;
    el('title').textContent = R.title || '';
    var counts = R.counts || {}, parts = [fill(S.sessions_total, {n: R.total || 0})];
    ['attention', 'working', 'stale'].forEach(function (id) {
      var section = sectionById(id);
      if (section && counts[id]) parts.push(section.title + ' ' + counts[id]);
    });
    if (R.tabs_open) parts.push(fill(S.sessions_tabs, {n: R.tabs_open}));
    el('counts').textContent = parts.join(' · ');
    el('search').placeholder = S.sessions_search || '';
    el('rescan').textContent = S.sessions_rescan || '';
    el('next').textContent = S.sessions_next_go || '';
    el('next').title = S.sessions_next_tip || '';
    el('foot').textContent = [R.note || '', fill(S.sessions_scanned, {time: R.scanned || ''}), R.wsl === 'failed' ? (S.sessions_wsl_failed || '') : '']
      .filter(Boolean).join(' ');
    paint();
    recheckIn(R.recheck);
  }

  /* 「在跑」的行到点会算成没动静、换到「等你」，但那一刻没有会话换阶段，服务不会自己重做：页面到点要一份。
     每来一份新数据就重新定；旧闹钟到点时发现自己不是最新的那个，什么都不做。 */
  function recheckIn(seconds) {
    var mine = ++alarm;
    if (!(seconds > 0)) return;
    setTimeout(function () { if (mine === alarm && document.visibilityState === 'visible') act({op: 'refresh'}); }, seconds * 1000);
  }

  function act(body) {
    if (dead) return;
    api.post('/api/actions/session_board', body).then(function (r) {
      var b = r.body || {}, state = r.status === 200 ? b.state : 'failed';
      if (state === 'refreshed') return;
      var text = state === 'done' ? fill(S.sessions_act_done, {n: b.n}) : (S['sessions_act_' + state] || S.sessions_act_failed || '');
      say(text, state === 'failed' || state === 'missing' || state === 'unreadable' ? 'bad' : 'ok');
    }).then(null, function () { say(S.report_action_lost || '', 'bad'); });
  }

  /* 顶上的「下一个 ↓」：把标着「下一个」的那一行滚到眼前，焦点落在它的「打开」上（再按回车就过去了）。那一栏折着就先打开。
     只在点的时候做——页面自己随时会重画，替人滚屏是抢他的视线 */
  function goNext() {
    if (!nextUp) return;
    var home = (R.sections || []).filter(function (section) {
      return (section.rows || []).some(function (row) { return row.key === nextUp; });
    })[0];
    if (home && folded[home.id] && !(query || topic)) { folded[home.id] = false; paint(); }
    var cards = el('board').querySelectorAll('[data-key]'), card = null;
    for (var i = 0; i < cards.length; i++) if (cards[i].dataset.key === nextUp) { card = cards[i]; break; }
    if (!card) return;
    var calm = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    card.scrollIntoView({block: 'center', behavior: calm ? 'auto' : 'smooth'});
    var go = card.querySelector('[data-op="jump"]');
    if (go && go.focus) go.focus({preventScroll: true});
  }

  function stopEditing() { editing = ''; draft = ''; paint(); }
  function saveNote() {
    var input = el('note-in'), key = editing, text = input && typeof input.value === 'string' ? input.value : draft;
    if (!key) return;
    stopEditing();
    act({op: 'note', key: key, text: text});
  }

  function onClick(event) {
    var b = event.target.closest ? event.target.closest('[data-op]') : null;
    if (!b || b.disabled) return;
    var op = b.dataset.op, holder = event.target.closest('[data-key]'), key = holder ? holder.dataset.key : '';
    if (op === 'fold') { folded[b.dataset.section] = !folded[b.dataset.section]; paint(); }
    else if (op === 'toggle') { open[key] = !open[key]; paint(); }
    else if (op === 'facet') pick(b.dataset.facet, b.dataset.value);
    else if (op === 'facet-clear') { picked = {}; local(PICKED_KEY, writePicked(picked)); paint(); }
    else if (op === 'topic') { topic = topic === b.dataset.topic ? '' : b.dataset.topic; paint(); }
    else if (op === 'park-menu') { parking = parking === key ? '' : key; paint(); }
    else if (op === 'park') { parking = ''; paint(); act({op: 'park', keys: [key], days: +b.dataset.days}); }
    else if (op === 'done' || op === 'keep') act({op: op, keys: [key]});
    else if (op === 'jump') act({op: 'jump', key: key});
    else if (op === 'fav') { var starred = rowByKey(key); act({op: 'fav', key: key, on: !(starred && starred.fav)}); }
    else if (op === 'note-edit') { var row = rowByKey(key); editing = key; draft = row ? row.note || '' : ''; draftFresh = true; paint(); }
    else if (op === 'note-cancel') stopEditing();
    else if (op === 'note-save') saveNote();
    else if (op === 'all-done') {
      var section = sectionById(b.dataset.section), rows = section ? rowsOf(section) : [];
      if (!rows.length || !confirm(fill(S.sessions_confirm_all, {n: rows.length}))) return;
      act({op: 'done', keys: rows.map(function (row) { return row.key; })});
    } else if (op === 'copy') {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(b.dataset.copy || '').then(function () { say(S.sessions_copied || '', 'ok'); }, function () {});
      }
    }
  }

  el('board').addEventListener('click', onClick);
  el('chips').addEventListener('click', onClick);
  el('facets').addEventListener('click', onClick);
  el('search').addEventListener('input', function () { query = el('search').value || ''; paint(); });
  el('rescan').addEventListener('click', function () { act({op: 'rescan'}); });
  el('next').addEventListener('click', goNext);
  el('theme').addEventListener('click', function () { sayTheme(theme.flip()); });
  document.addEventListener('compositionstart', function (event) { composing = !!event.target && event.target.id === 'note-in'; });
  document.addEventListener('compositionend', function () {
    composing = false;
    if (repaintLater) { repaintLater = false; paint(); }
  });
  document.addEventListener('keydown', function (event) {
    if (!editing || !event.target || event.target.id !== 'note-in') return;
    if (event.key === 'Enter') { event.preventDefault(); saveNote(); }
    else if (event.key === 'Escape') { event.preventDefault(); stopEditing(); }
  });

  /* 标签页藏着的时候不挂请求，服务也就不替它重做；回到前台叫一声，拿这一刻的表 */
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible' && R.sections) act({op: 'refresh'}); });

  follow(api, '/api/report/sessions', {show: show, trouble: banner(el('lost'), gone)});
})();

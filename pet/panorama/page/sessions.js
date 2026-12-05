/* 会话看板的脚本（/report/sessions）：取令牌 → 向 /api/report/sessions 要那张表 → 按栏画出来 → 带着编号去等更新
   （会话换了阶段、点了按钮，服务都会发布新的一份，页面原地重画）。

   页面自己只管看法：搜索词、主题片、哪一栏折着、哪一行展开着、正在给哪一行写「下一步」。这些不发给服务，重画后还在。
   改东西一律 POST /api/actions/session_board {op, keys | key, days?, text?}：done / park / keep / note / jump / rescan。
   页面不自己改表，等服务的新数据。 */
import {esc, ago, ICONS} from './util.js';
import {takeToken, makeApi, follow, banner} from './client.js';

/* 看板自己的图标（24×24 线描，描边跟字色走）：阶段、来源、WSL、标签页、详情各项。认不出的不画 */
var BOARD_ICONS = {
  play: '<circle cx="12" cy="12" r="9"/><path d="M10 8.5l5 3.5-5 3.5z"/>',
  moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
  chat: ICONS.chat,
  shield: '<path d="M12 3l8 3v6c0 4.5-3.5 8-8 9-4.5-1-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  pause: '<circle cx="12" cy="12" r="9"/><path d="M10 9v6M14 9v6"/>',
  off: '<circle cx="12" cy="12" r="8"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="1.5"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  bell: ICONS.bell,
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  vscode: '<path d="M16.5 3.5L21 5.7v12.6l-4.5 2.2L3 9.2l1.8-1.6 11.7 9.6V6.8L4.8 16.4 3 14.8z"/>',
  desktop: '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M8 20h8M12 16v4"/>',
  terminal: ICONS.terminal,
  gear: ICONS.gear,
  wsl: '<ellipse cx="12" cy="12.5" rx="6.5" ry="8.5"/><ellipse cx="12" cy="15" rx="3.3" ry="4.8"/><path d="M10 7.8h.01M14 7.8h.01M11 10.2h2M7.5 21.5h3.5M13 21.5h3.5"/>',
  tab: '<rect x="3" y="5" width="18" height="15" rx="1.5"/><path d="M3 10h18M9 5v5"/>',
  user: ICONS.user,
  claude: ICONS.claude,
  folder: ICONS.folder,
  branch: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 7v10M18 10c0 4-6 4-12 7"/>',
  grid: '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/>',
  file: ICONS.file,
};
var PHASE_ICON = {working: 'play', resting: 'moon', waiting: 'chat', review: 'shield', stalled: 'pause'};
var STATE_ICON = {due: 'bell', done: 'check', parked: 'calendar'};
var HOST_ICON = {vscode: 'vscode', desktop: 'desktop', terminal: 'terminal', wsl: 'terminal', script: 'gear'};

function icon(name) {
  return BOARD_ICONS[name] ? '<svg class="ic ic-' + name + '" viewBox="0 0 24 24" aria-hidden="true">' + BOARD_ICONS[name] + '</svg>' : '';
}

function fill(text, values) {
  return String(text || '').replace(/\{(\w+)\}/g, function (all, name) { return name in values ? values[name] : all; });
}

/* 一行合不合筛选：主题片要正好是它；搜索词在标题、主题、提问、Claude 最后说的、下一步、目录、分支、工作区里任一处出现（不分大小写） */
export function sessionMatches(row, query, topic) {
  if (topic && row.topic !== topic) return false;
  var q = String(query || '').trim().toLowerCase();
  if (!q) return true;
  return [row.title, row.topic, row.prompt, row.reply, row.note, row.cwd, row.branch, row.workspace].join(' ').toLowerCase().indexOf(q) >= 0;
}

/* 主题的颜色：按名字算出 0..7 里的一个，同一个主题在行里和顶上那排片里总是同一个色（sessions.css 的 .tone-N） */
export function topicTone(name) {
  var text = String(name || ''), hash = 0;
  for (var i = 0; i < text.length; i++) hash = (hash * 31 + text.charCodeAt(i)) % 2147483647;
  return hash % 8;
}

/* 页面顶上那排主题片：没收掉的对话里出现两次以上的主题，多的在前，最多 limit 个 */
export function topTopics(sections, limit) {
  var counts = {}, order = [];
  (sections || []).forEach(function (section) {
    if (section.id === 'done') return;
    (section.rows || []).forEach(function (row) {
      if (!row.topic) return;
      if (!(row.topic in counts)) { counts[row.topic] = 0; order.push(row.topic); }
      counts[row.topic]++;
    });
  });
  return order.filter(function (name) { return counts[name] > 1; })
    .sort(function (a, b) { return counts[b] - counts[a] || order.indexOf(a) - order.indexOf(b); })
    .slice(0, limit).map(function (name) { return {topic: name, count: counts[name]}; });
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

/* 一行。view：{open, parking, editing, draft, park[], now}——这一行展开着没有、搁置的几个选项露没露出来、是不是正在写下一步 */
export function rowHtml(row, S, view) {
  var cls = 'row' + (row.state ? ' st-' + row.state : '') + (row.phase ? ' ph-' + row.phase : '') + (view.open ? ' open' : '');
  var chips = (row.topic ? '<button class="chip topic tone-' + topicTone(row.topic) + '" data-op="topic" data-topic="' + esc(row.topic) + '">' + esc(row.topic) + '</button>' : '') +
    (row.host_text ? '<span class="src">' + icon(HOST_ICON[row.host]) + esc(row.host_text) + '</span>' : (row.where ? '<span class="src">' + esc(row.where) + '</span>' : '')) +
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
    '<button class="tog" data-op="toggle" aria-expanded="' + (view.open ? 'true' : 'false') + '">' + (view.open ? '▾' : '▸') + '</button>' +
    '<div class="main"><div class="l1"><span class="name">' + esc(row.title) + '</span>' +
    '<span class="ph">' + phaseIcon + esc(row.phase_text || '') + '</span>' + chips + '</div>' +
    (row.prompt ? '<div class="tile ask">' + icon('user') + '<div class="say"><b>' + esc(S.sessions_prompt_label || '') + '</b>' + esc(row.prompt) + '</div></div>' : '') +
    (row.reply ? '<div class="tile reply">' + icon('claude') + '<div class="say"><b>' + esc(S.sessions_reply_label || '') + '</b>' + esc(row.reply) + '</div></div>' : '') + note + (view.open ? detailHtml(row, S) : '') + '</div>' +
    '<div class="side"><span class="ago">' + esc(when) + '</span><div class="acts">' + acts + '</div>' + parks + '</div></div>';
}

/* 一栏。rows 是筛过的那些；view：{folded, open{}, parking, editing, draft, park[], now} */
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
        draft: view.draft, park: view.park, now: view.now});
    }).join('') + '</section>';
}

(function () {
  if (typeof document === 'undefined' || !document.getElementById('board')) return;
  var taken = takeToken('report-token'), api = makeApi(taken.token);
  var el = function (id) { return document.getElementById(id); };
  var dead = false, S = {}, R = {};
  var query = '', topic = '', folded = {done: true, parked: true}, open = {}, parking = '', editing = '', draft = '', draftFresh = false;

  function gone() { dead = true; el('rescan').disabled = true; }   /* 令牌作废：重连也没用 */
  function say(text, cls) { el('status').textContent = text || ''; el('status').className = 'status' + (cls ? ' ' + cls : ''); }
  function rowsOf(section) { return (section.rows || []).filter(function (row) { return sessionMatches(row, query, topic); }); }
  function sectionById(id) { return (R.sections || []).filter(function (section) { return section.id === id; })[0] || null; }
  function rowByKey(key) {
    var found = null;
    (R.sections || []).forEach(function (section) { (section.rows || []).forEach(function (row) { if (row.key === key) found = row; }); });
    return found;
  }

  function paint() {
    if (editing && !draftFresh) { var typed = el('note-in'); if (typed && typeof typed.value === 'string') draft = typed.value; }
    draftFresh = false;
    var html = '', shown = 0, filtering = !!(query || topic);
    (R.sections || []).forEach(function (section) {
      var rows = rowsOf(section);
      if (!rows.length && filtering) return;
      shown += rows.length;
      html += sectionHtml(section, rows, S, {folded: !!folded[section.id] && !filtering, open: open, parking: parking, editing: editing,
        draft: draft, park: R.park || []});
    });
    el('board').innerHTML = html;
    el('empty').hidden = shown > 0;
    el('empty').textContent = filtering ? (S.sessions_no_match || '') : (S.sessions_empty || '');
    el('chips').innerHTML = topTopics(R.sections, 14).map(function (item) {
      return '<button class="chip topic tone-' + topicTone(item.topic) + (item.topic === topic ? ' on' : '') + '" data-op="topic" data-topic="' + esc(item.topic) + '">' +
        esc(item.topic) + '<i>' + item.count + '</i></button>';
    }).join('') + (topic ? '<button class="chip clear" data-op="topic" data-topic="">' + esc(S.sessions_all || '') + '</button>' : '');
    if (editing) {
      var input = el('note-in');
      if (input && input.focus) { input.focus(); if (input.setSelectionRange) input.setSelectionRange(draft.length, draft.length); }
    }
  }

  function show(data) {
    R = data.report || {};
    S = data.strings || {};
    document.documentElement.lang = data.page.lang;
    document.documentElement.dataset.theme = R.theme || 'dark';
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
    el('foot').textContent = [R.note || '', fill(S.sessions_scanned, {time: R.scanned || ''}), R.wsl === 'failed' ? (S.sessions_wsl_failed || '') : '']
      .filter(Boolean).join(' ');
    paint();
  }

  function act(body) {
    if (dead) return;
    api.post('/api/actions/session_board', body).then(function (r) {
      var b = r.body || {}, state = r.status === 200 ? b.state : 'failed';
      if (state === 'refreshed') return;
      var text = state === 'done' ? fill(S.sessions_act_done, {n: b.n}) : (S['sessions_act_' + state] || S.sessions_act_failed || '');
      say(text, state === 'failed' || state === 'missing' ? 'bad' : 'ok');
    }).then(null, function () { say(S.report_action_lost || '', 'bad'); });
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
    else if (op === 'topic') { topic = topic === b.dataset.topic ? '' : b.dataset.topic; paint(); }
    else if (op === 'park-menu') { parking = parking === key ? '' : key; paint(); }
    else if (op === 'park') { parking = ''; paint(); act({op: 'park', keys: [key], days: +b.dataset.days}); }
    else if (op === 'done' || op === 'keep') act({op: op, keys: [key]});
    else if (op === 'jump') act({op: 'jump', key: key});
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
  el('search').addEventListener('input', function () { query = el('search').value || ''; paint(); });
  el('rescan').addEventListener('click', function () { act({op: 'rescan'}); });
  document.addEventListener('keydown', function (event) {
    if (!editing || !event.target || event.target.id !== 'note-in') return;
    if (event.key === 'Enter') { event.preventDefault(); saveNote(); }
    else if (event.key === 'Escape') { event.preventDefault(); stopEditing(); }
  });

  /* 标签页藏着的时候不挂请求，服务也就不替它重做；回到前台叫一声，拿这一刻的表 */
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible' && R.sections) act({op: 'refresh'}); });

  follow(api, '/api/report/sessions', {show: show, trouble: banner(el('lost'), gone)});
})();

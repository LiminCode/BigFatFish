/* 工单页的脚本（/report/work_tickets）：取令牌 → 向 /api/report/work_tickets 要那张表 → 画出来 → 带着编号去等更新。

   这张页面只展示，不改任何东西：没有一个按钮会动 Jira 或工作知识库。能点的只有四样——工单号（在 Jira 里打开）、
   笔记标题（在 VS Code 里打开）、对话后面的「打开」（走会话看板的动作，肥鱼把那个对话调到前面）、顶上的「刷新」。

   页面自己只管看法：搜索词、选着哪几个状态、只看有笔记 / 有对话的、哪一行展开着、哪一组折着、深色还是浅色。这些不发给服务，重画后还在；
   筛选和明暗记在本机（localStorage）。

   什么时候再取一次：数据里的 recheck 是「再过多少秒叫一声」。页面在前台时到点 POST {op: refresh}，服务去问 Jira、发布新的一份；
   标签页藏着就不叫，回到前台时叫一声。肥鱼自己不定时去问。 */
import {esc, fill, ago} from './util.js';
import {takeToken, makeApi, follow, banner} from './client.js';
import {themeSwitch} from './theme.js';

var TICKET_BUCKETS = ['done', 'doing', 'todo'];

/* 一行工单要不要留下：搜索词（工单号、标题、状态、Epic、笔记标题、对话标题里有就算）、状态片、两个开关 */
export function ticketMatches(item, view) {
  var statuses = view.statuses || {}, any = false, name;
  for (name in statuses) if (statuses[name]) any = true;
  if (any && !statuses[item.status]) return false;
  if (view.notes && !(item.notes && item.notes.total)) return false;
  if (view.sessions && !(item.sessions && item.sessions.length)) return false;
  var q = String(view.query || '').trim().toLowerCase();
  if (!q) return true;
  var hay = [item.key, item.summary, item.status, item.type, item.epic ? item.epic.key + ' ' + item.epic.summary : '']
    .concat(((item.notes || {}).files || []).map(function (note) { return note.title + ' ' + note.path; }))
    .concat((item.sessions || []).map(function (session) { return session.title; }));
  return hay.join('\n').toLowerCase().indexOf(q) >= 0;
}

/* 一组里哪些留下：头总在（它是这一组的名字），没被筛中的头画淡；一行都没中的组不画。
   不是我的头（父工单在别人名下）只是个名字，它自己中了不算：不然筛「New」会把别人的工单也筛出来 */
export function ticketGroups(groups, view) {
  var out = [];
  (groups || []).forEach(function (group) {
    var headOn = !!group.head.mine && ticketMatches(group.head, view);
    var rows = group.rows.filter(function (row) { return ticketMatches(row, view); });
    if (headOn || rows.length) out.push({head: group.head, rows: rows, dim: !headOn, counts: group.counts || {}, kids: group.rows.length});
  });
  return out;
}

function ticketBucketOf(group) {
  var counts = group.counts || {};
  return counts.doing ? 'doing' : counts.todo ? 'todo' : counts.done ? 'done' : group.head.bucket;
}

/* 这一组折没折：点过那个三角的照点的算；没点过的，子任务全做完的组默认折着——除非正在筛选 / 搜索（那时折着会把筛中的行藏起来） */
export function ticketFolded(group, view) {
  var picked = (view.fold || {})[group.head.key], counts = group.counts || {};
  if (picked !== undefined) return !!picked;
  return !view.filtering && !counts.doing && !counts.todo && counts.done > 0;
}

function ticketDetail(item, S, now) {
  var notes = item.notes || {total: 0, files: []}, sessions = item.sessions || [];
  var html = '<div class="detail"><h4>' + esc(S.tickets_notes_title) + '</h4>';
  if (!notes.files.length) html += '<p class="none">' + esc(S.tickets_notes_none) + '</p>';
  else html += '<ul>' + notes.files.map(function (note) {
    var title = note.open ? '<a class="nt" href="' + esc(note.open) + '" title="' + esc(S.tickets_open_note) + '">' + esc(note.title) + '</a>'
      : '<span class="nt">' + esc(note.title) + '</span>';
    return '<li><span class="date">' + esc(note.date) + '</span>' + title + '<code>' + esc(note.path) + '</code>' +
      (note.hits > 1 ? '<span class="hits">' + esc(fill(S.tickets_hits, {n: note.hits})) + '</span>' : '') + '</li>';
  }).join('') + '</ul>';
  if (notes.total > notes.files.length) html += '<p class="none">' + esc(fill(S.tickets_notes_more, {n: notes.total - notes.files.length})) + '</p>';
  html += '<h4>' + esc(S.tickets_sessions_title) + '</h4>';
  if (!sessions.length) html += '<p class="none">' + esc(S.tickets_sessions_none) + '</p>';
  else html += '<ul>' + sessions.map(function (session) {
    var cls = session.live ? (session.phase === 'working' ? ' on' : ' wait') : '';
    return '<li><span class="ph' + cls + '">' + esc(session.phase_text) + '</span><span class="st">' + esc(session.title) + '</span>' +
      '<span class="where">' + esc(session.where) + (session.seen ? ' · ' + esc(ago(session.seen, S, now)) : '') + '</span>' +
      '<button class="btn sm ghost" data-op="jump" data-session="' + esc(session.key) + '">' + esc(S.tickets_open_session) + '</button></li>';
  }).join('') + '</ul>';
  return html + '</div>';
}

function ticketRow(item, S, opts) {
  var notes = (item.notes || {}).total || 0, sessions = item.sessions || [];
  var live = sessions.some(function (session) { return session.live; });
  var key = item.url ? '<a class="key" href="' + esc(item.url) + '" target="_blank" rel="noopener noreferrer" title="' + esc(S.tickets_open_jira) + '">' + esc(item.key) + '</a>'
    : '<span class="key">' + esc(item.key) + '</span>';
  var epic = item.epic ? '<span class="epic" title="' + esc(item.epic.key + ' ' + item.epic.summary) + '">' + esc(S.tickets_epic) + ' ' +
    (item.epic.url ? '<a href="' + esc(item.epic.url) + '" target="_blank" rel="noopener noreferrer">' + esc(item.epic.key) + '</a>' : esc(item.epic.key)) +
    ' ' + esc(item.epic.summary) + '</span>' : '';
  /* 组头最左边：有子任务的是一个折叠三角，没有的留同样宽的空位——工单号才对得齐 */
  var fold = !opts.head ? '' : opts.kids ? '<button class="fold" data-op="fold" data-group="' + esc(item.key) + '" data-folded="' + (opts.folded ? '1' : '0') +
    '" title="' + esc(S.tickets_fold) + '">' + (opts.folded ? '▸' : '▾') + '</button>' : '<span class="fold"></span>';
  return '<div class="row' + (opts.head ? ' head' : '') + ' ' + esc(item.bucket) + (opts.dim ? ' dim' : '') + '" data-key="' + esc(item.key) + '">' +
    fold + key + (item.type ? '<span class="type">' + esc(item.type) + '</span>' : '') + '<span class="sum">' + esc(item.summary) + '</span>' + epic +
    (item.mine ? '' : '<span class="other">' + esc(S.tickets_not_mine) + '</span>') + (opts.progress || '') +
    (item.points === null || item.points === undefined ? '' : '<span class="pts">' + esc(fill(S.tickets_points_one, {n: item.points})) + '</span>') +
    (item.status ? '<span class="pill b-' + esc(item.bucket) + '">' + esc(item.status) + '</span>' : '') +
    '<span class="tag' + (notes ? '' : ' none') + '">' + esc(S.tickets_notes_word) + ' <b>' + notes + '</b></span>' +
    '<span class="tag' + (live ? ' live' : sessions.length ? '' : ' none') + '">' + esc(S.tickets_sessions_word) + ' <b>' + sessions.length + '</b></span>' +
    '</div>' + (opts.open ? ticketDetail(item, S, opts.now) : '');
}

export function ticketGroupHtml(group, S, view) {
  var open = view.open || {}, counts = group.counts || {}, folded = !!group.kids && ticketFolded(group, view);
  var mine = (counts.done || 0) + (counts.doing || 0) + (counts.todo || 0);
  /* 有子任务的组在头上写「做完几张 / 一共几张」（只数我的），后面一小条同样的比例 */
  var progress = group.kids && mine ? '<span class="prog" title="' + esc(fill(S.tickets_group_progress, {done: counts.done || 0, n: mine})) + '">' +
    '<i style="width:' + Math.round(100 * (counts.done || 0) / mine) + '%"></i><b>' + (counts.done || 0) + ' / ' + mine + '</b></span>' : '';
  return '<section class="grp b-' + esc(ticketBucketOf(group)) + '">' +
    ticketRow(group.head, S, {head: true, dim: group.dim, open: !!open[group.head.key], now: view.now, kids: group.kids, folded: folded, progress: progress}) +
    (group.rows.length && !folded ? '<div class="kids">' + group.rows.map(function (row) {
      return ticketRow(row, S, {open: !!open[row.key], now: view.now});
    }).join('') + '</div>' : '') + '</section>';
}

/* sprint 那一条：名字、日期、还剩几天，下面三段进度和一道「时间走到哪了」的竖线 */
export function ticketSprintHtml(R, S) {
  var counts = R.counts || {}, total = counts.total || 0, sprint = R.sprint, html = '';
  /* 「报告文件夹」里提到了工单的那几份（sprint 报告）：一份提到几十张工单，不摆进每张工单的笔记里，在这里放链接，新的在前 */
  var reports = (R.reports || []).map(function (report) {
    var tip = fill(S.tickets_report_tip, {n: report.tickets, path: report.path}), words = esc(S.tickets_report) + ' ' + esc(report.date);
    return report.open ? '<a class="sp-report" href="' + esc(report.open) + '" title="' + esc(tip) + '">' + words + '</a>'
      : '<span class="sp-report" title="' + esc(tip) + '">' + words + '</span>';
  }).join('');
  if (!total && !sprint && !reports) return '';
  if (sprint || reports) {
    var left = !sprint ? '' : sprint.state === 'closed' ? S.tickets_sprint_closed : sprint.days_total ? fill(S.tickets_days_left, {n: sprint.days_left}) : '';
    html += '<div class="sp-line">' + (sprint ? '<span class="sp-name">' + esc(sprint.name) + '</span>' : '') +
      (sprint && sprint.start && sprint.end ? '<span class="sp-when">' + esc(sprint.start.slice(5)) + ' → ' + esc(sprint.end.slice(5)) + '</span>' : '') +
      (left ? '<span class="sp-left' + (sprint.days_total && sprint.days_left <= 2 ? ' tight' : '') + '">' + esc(left) + '</span>' : '') + reports + '</div>';
  }
  if (total) {
    var gone = sprint && sprint.days_total ? Math.round(100 * sprint.days_gone / sprint.days_total) : -1;
    html += '<div class="meter">' + TICKET_BUCKETS.map(function (bucket) {
      return counts[bucket] ? '<span class="seg ' + bucket + '" style="width:' + (100 * counts[bucket] / total).toFixed(2) + '%"></span>' : '';
    }).join('') + (gone >= 0 ? '<i class="now" style="left:' + gone + '%" title="' + esc(fill(S.tickets_time_gone, {pct: gone})) + '"></i>' : '') + '</div>';
    html += '<div class="legend">' + TICKET_BUCKETS.map(function (bucket) {
      return '<span><i class="dot ' + bucket + '"></i>' + esc(S['tickets_bucket_' + bucket]) + ' <b>' + (counts[bucket] || 0) + '</b></span>';
    }).join('') + (gone >= 0 ? '<span>' + esc(fill(S.tickets_time_gone, {pct: gone})) + '</span>' : '') +
      (R.points ? '<span>' + esc(fill(S.tickets_points, {done: R.points.done, total: R.points.total})) + '</span>' : '') + '</div>';
  }
  return html;
}

(function () {
  if (typeof document === 'undefined' || !document.getElementById('board')) return;
  var taken = takeToken('report-token'), api = makeApi(taken.token);
  var el = function (id) { return document.getElementById(id); };
  var dead = false, S = {}, R = {}, alarm = 0, busy = false;
  var VIEW_KEY = 'tickets-view', saved = readView(local(VIEW_KEY));
  var view = {query: '', statuses: saved.statuses, notes: saved.notes, sessions: saved.sessions, open: {}, fold: {}, filtering: false};
  var theme = themeSwitch(document, {get: local, set: local}, 'tickets-theme');

  function local(key, write) {   /* 本机记着的筛选和明暗；存不了（隐私模式、没有 localStorage）就只在这一页里 */
    try {
      if (typeof localStorage === 'undefined') return '';
      if (write !== undefined) localStorage.setItem(key, write);
      return localStorage.getItem(key) || '';
    } catch (e) { return ''; }
  }
  function readView(text) {
    var out = {statuses: {}, notes: false, sessions: false};
    try {
      var data = JSON.parse(text || '{}');
      (Array.isArray(data.statuses) ? data.statuses : []).forEach(function (name) { out.statuses[String(name)] = true; });
      out.notes = data.notes === true; out.sessions = data.sessions === true;
    } catch (e) { /* 记坏了就当没记 */ }
    return out;
  }
  function saveView() {
    local(VIEW_KEY, JSON.stringify({statuses: Object.keys(view.statuses).filter(function (name) { return view.statuses[name]; }),
      notes: view.notes, sessions: view.sessions}));
  }
  function say(text, cls) { el('status').textContent = text || ''; el('status').className = 'status' + (cls ? ' ' + cls : ''); }
  function sayTheme(now) {
    el('theme').textContent = now === 'dark' ? (S.sessions_theme_light || '') : (S.sessions_theme_dark || '');
    el('theme').title = S.sessions_theme_tip || '';
  }
  function filtering() {
    return !!(String(view.query).trim() || view.notes || view.sessions || Object.keys(view.statuses).some(function (name) { return view.statuses[name]; }));
  }

  function paint() {
    var ok = R.state === 'ok', groups = ok ? ticketGroups(R.groups, view) : [];
    view.now = Date.now();
    view.filtering = filtering();
    el('sprint').innerHTML = ok ? ticketSprintHtml(R, S) : '';
    var facets = '';
    if (ok && (R.statuses || []).length) {
      facets = '<span class="fl">' + esc(S.tickets_f_status) + '</span>' + R.statuses.map(function (status) {
        return '<button class="chip b-' + esc(status.bucket) + (view.statuses[status.name] ? ' on' : '') + '" data-op="status" data-name="' + esc(status.name) + '">' +
          esc(status.name) + '<i>' + status.n + '</i></button>';
      }).join('') + '<span class="fl gap"></span>' +
        '<button class="chip' + (view.notes ? ' on' : '') + '" data-op="notes">' + esc(S.tickets_f_notes) + '<i>' + (R.with_notes || 0) + '</i></button>' +
        '<button class="chip' + (view.sessions ? ' on' : '') + '" data-op="sessions">' + esc(S.tickets_f_sessions) + '<i>' + (R.with_sessions || 0) + '</i></button>' +
        (filtering() ? '<button class="chip clear" data-op="clear">' + esc(S.tickets_f_clear) + '</button>' : '');
    }
    el('facets').innerHTML = facets;
    el('board').innerHTML = groups.map(function (group) { return ticketGroupHtml(group, S, view); }).join('');
    var notices = [];
    if (!ok) notices.push(R.message || '');
    else {
      if (R.stale) notices.push(fill(S.tickets_stale, {time: R.fetched || '?'}));
      if ((R.jira || {}).text) notices.push(R.jira.text);
      if ((R.jira || {}).truncated) notices.push(S.tickets_truncated || '');
      if ((R.repo || {}).text) notices.push(R.repo.text);
    }
    notices = notices.filter(Boolean);
    el('notice').textContent = notices.join(' ');
    el('notice').className = 'notice' + (ok ? '' : ' plain');
    el('notice').hidden = !notices.length;
    var empty = !ok || groups.length ? '' : (R.groups || []).length ? S.tickets_no_match : (R.jira || {}).state === 'ok' ? S.tickets_empty : '';
    el('empty').textContent = empty || '';
    el('empty').hidden = !empty;
  }

  function show(data) {
    R = data.report || {};
    S = data.strings || {};
    busy = false;
    document.documentElement.lang = data.page.lang;
    sayTheme(theme.follow(R.theme));
    document.title = data.page.title;
    el('title').textContent = R.title || '';
    var counts = R.counts || {};
    el('counts').textContent = R.state === 'ok' && counts.total ? fill(S.tickets_counts, {n: counts.total, done: counts.done, doing: counts.doing, todo: counts.todo}) : '';
    el('search').placeholder = S.tickets_search || '';
    el('refresh').textContent = S.tickets_refresh || '';
    el('refresh').disabled = R.state !== 'ok';
    el('settings').textContent = S.tickets_settings || '';
    el('settings').href = location.origin + '/#' + taken.token + (R.settings_focus ? '&settings=' + encodeURIComponent(R.settings_focus) : '');
    el('foot').textContent = R.state === 'ok' && R.fetched ? fill(S.tickets_foot, {seconds: ((R.jira || {}).seconds || 0).toFixed(1),
      head: (R.repo || {}).head || '—', time: R.fetched, every: R.recheck || 0}) : '';
    if (el('status').className === 'status') say('');          /* 「正在取…」到这里就算说完了；报错的那句留着 */
    paint();
    recheckIn(R.recheck);
  }

  /* 到点叫一声：每来一份新数据就重新定；旧闹钟到点时发现自己不是最新的那个，什么都不做 */
  function recheckIn(seconds) {
    var mine = ++alarm;
    if (!(seconds > 0)) return;
    setTimeout(function () { if (mine === alarm && document.visibilityState === 'visible') ask('refresh'); }, seconds * 1000);
  }

  function ask(op) {
    if (dead || (op === 'refetch' && busy)) return;
    if (op === 'refetch') { busy = true; say(S.tickets_refreshing || ''); }
    api.post('/api/actions/work_tickets', {op: op}).then(function (r) {
      if (r.status === 200) return;
      busy = false;
      if (op === 'refetch') say(S.tickets_refresh_failed || '', 'bad');
    }).then(null, function () { busy = false; if (op === 'refetch') say(S.report_action_lost || '', 'bad'); });
  }

  function jump(key) {
    if (dead || !key) return;
    api.post('/api/actions/session_board', {op: 'jump', key: key}).then(function (r) {
      var state = r.status === 200 ? (r.body || {}).state : 'failed';
      say(state === 'started' ? (S.tickets_jump_started || '') : (S.tickets_jump_missing || ''), state === 'started' ? 'ok' : 'bad');
    }).then(null, function () { say(S.report_action_lost || '', 'bad'); });
  }

  function gone() { dead = true; el('refresh').disabled = true; }

  el('board').addEventListener('click', function (event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var button = target.closest('[data-op]');
    if (button) {
      if (button.dataset.op === 'jump') jump(button.dataset.session);
      else if (button.dataset.op === 'fold') { view.fold[button.dataset.group] = button.dataset.folded !== '1'; paint(); }
      return;
    }
    if (target.closest('a') || target.closest('.detail')) return;      /* 链接照常走；展开的那一块里点字是为了选中复制 */
    var row = target.closest('[data-key]');
    if (!row) return;
    view.open[row.dataset.key] = !view.open[row.dataset.key];
    paint();
  });
  el('facets').addEventListener('click', function (event) {
    var button = event.target && event.target.closest ? event.target.closest('[data-op]') : null;
    if (!button) return;
    var op = button.dataset.op;
    if (op === 'status') view.statuses[button.dataset.name] = !view.statuses[button.dataset.name];
    else if (op === 'notes') view.notes = !view.notes;
    else if (op === 'sessions') view.sessions = !view.sessions;
    else if (op === 'clear') { view.statuses = {}; view.notes = false; view.sessions = false; view.query = ''; el('search').value = ''; }
    saveView();
    paint();
  });
  el('search').addEventListener('input', function () { view.query = el('search').value || ''; paint(); });
  el('refresh').addEventListener('click', function () { ask('refetch'); });
  el('theme').addEventListener('click', function () { sayTheme(theme.flip()); });

  /* 标签页藏着的时候不挂请求，也不叫；回到前台叫一声（缓存还新的话服务不会去问 Jira） */
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible' && R.id) ask('refresh'); });

  follow(api, '/api/report/work_tickets', {show: show, trouble: banner(el('lost'), gone)});
})();

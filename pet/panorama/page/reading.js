/* 朗读页（/report/reading）和长文转语音（/report/reading_paste）的脚本，外壳也共用；是哪一页由地址定，摆什么由数据定：取令牌 → 向 /api/report/reading 要数据 → 摆出来 → 带着编号去等更新
   （任务开始、每合成完一段、结束，服务都发布一份新的）。

   从上到下：要用户动手的说明（没有密钥、朗读目录或盘不在、还没有 inbox）、正在跑的任务（能取消）、播放器、
   贴一段字（切段合成、接成一个 mp3；目录用系统对话框挑，浏览器拿不到本机路径）、
   收件箱（每个文件多少字、大约多少钱、「朗读」）、朗读库（每个 mp3 多大、「播放」）、占用。
   动作一律 POST /api/actions/reading：{op: start, source: inbox, id, voice, confirmed?} / {op: cancel}。
   voice 是下拉里选的音色，只管这一次请求；空 = 跟设置一样。
   估价超过两毛的那一行带着 confirm（一句带数字的话）：点「朗读」先 confirm()，点了「是」才发、并带上 confirmed。
   播放走 player.js：带令牌把 /api/audio/<标识> 取成 blob 交给 <audio>。

   **这一页没有删除按钮。** 朗读库是用户特意生成的，肥鱼只说占了多少、在哪；清理由用户自己到文件夹里做。
   页面不自己改列表，等服务的新数据。标识是服务发的不透明的一段，页面只原样送回去。 */
import {esc} from './util.js';
import {takeToken, makeApi, follow, banner} from './client.js';
import {makePlayer} from './player.js';

/* 收件箱的几行。busy：有任务在跑（或页面已经断了），「朗读」都灰着 */
export function inboxHtml(rows, S, busy) {
  return (rows || []).map(function (row) {
    var can = row.state === 'idle' || row.state === 'failed' || row.state === 'generating';
    var button = can ? '<button class="btn" data-op="start" data-id="' + esc(row.id) + '"' + (busy || row.state === 'generating' ? ' disabled' : '') + '>' +
      esc(row.state === 'generating' ? S.reading_starting || '' : S.reading_listen || '') + '</button>' : '';
    return '<div class="row ' + esc(row.state) + '"><div class="what"><div class="name">' + esc(row.name) + '</div><div class="detail">' + esc(row.detail) +
      '</div>' + (row.status ? '<div class="note' + (row.state === 'failed' ? ' bad' : '') + '">' + esc(row.status) + '</div>' : '') + '</div>' + button + '</div>';
  }).join('');
}

/* 朗读库的几行。playing：播放器里现在是哪一段 */
export function libraryHtml(rows, S, playing, dead) {
  return (rows || []).map(function (row) {
    var button = row.playable ? '<button class="btn ghost" data-op="play" data-id="' + esc(row.id) + '"' + (dead ? ' disabled' : '') + '>' + esc(S.reading_play || '') + '</button>' : '';
    return '<div class="row' + (row.id === playing ? ' playing' : '') + '"><div class="what"><div class="name">' + esc(row.name) + '</div><div class="detail">' +
      esc(row.detail) + '</div>' + (row.status ? '<div class="note">' + esc(row.status) + '</div>' : '') + '</div>' + button + '</div>';
  }).join('');
}

/* 音色下拉的选项：服务给的那几个，最后是「自定义…」（露出输入框填 voice_id） */
const CUSTOM = '__custom__';
export function voiceHtml(V) {
  return V.options.concat({value: CUSTOM, text: V.custom}).map(function (o) { return '<option value="' + esc(o.value) + '">' + esc(o.text) + '</option>'; }).join('');
}

/* 一个音色下拉 + 输入框。show(V)：只有服务那边的值真的变了才盖掉用户正在选的；value()：这一次请求带什么 */
function voicePicker(select, input, label) {
  var server = null, shown = '';
  function toggle() { input.hidden = select.value !== CUSTOM; }
  select.addEventListener('change', toggle);
  return {
    show: function (V) {
      if (!V) return;
      var html = voiceHtml(V), kept = V.value === server ? select.value : V.value;
      label.textContent = V.label || '';
      input.placeholder = V.hint || '';
      input.setAttribute('aria-label', V.hint || '');
      if (html !== shown) { select.innerHTML = html; shown = html; }
      select.value = kept; server = V.value;
      toggle();
    },
    value: function () { return select.value === CUSTOM ? String(input.value || '').trim() : select.value || ''; }
  };
}

(function () {
  if (typeof document === 'undefined' || !document.getElementById('inbox')) return;
  var taken = takeToken('report-token'), token = taken.token, api = makeApi(token);
  var el = function (id) { return document.getElementById(id); };
  var dead = false, S = {}, R = {}, sending = false, playingName = '', hadJob = false;
  var player = makePlayer(api, el('player'), el('speeds'));
  var name = location.pathname.split('/').pop();
  var pasteVoice = voicePicker(el('paste-voice'), el('paste-voice-id'), el('paste-voice-label'));
  var inboxVoice = voicePicker(el('inbox-voice'), el('inbox-voice-id'), el('inbox-voice-label'));
  var model = '', serverModel = '', serverFolder = '', picked = 0, measureTimer = 0, measureSeq = 0;

  function gone() { dead = true; el('cancel').disabled = true; paint(); }   /* 令牌作废：重连也没用 */
  function say(text, cls) { el('status').textContent = text || ''; el('status').className = 'status' + (cls ? ' ' + cls : ''); }
  function find(rows, id) { return (rows || []).filter(function (row) { return row.id === id; })[0] || null; }

  function paint() {
    el('inbox').innerHTML = inboxHtml(R.inbox, S, dead || sending || !!R.job);
    el('library').innerHTML = libraryHtml(R.library, S, player.loaded(), dead);
    var busy = dead || sending || !!(R.paste && R.paste.busy);
    el('paste-start').disabled = busy;
    el('paste-browse').disabled = dead;
    el('paste-open').disabled = dead;
  }

  function paintModels() {
    el('paste-models').innerHTML = ((R.paste && R.paste.models) || []).map(function (name) {
      return '<button type="button" class="spd' + (name === model ? ' on' : '') + '" data-model="' + esc(name) + '" aria-pressed="' + (name === model) + '">' + esc(name) + '</button>';
    }).join('');
  }

  function showPaste(P) {
    el('paste').hidden = !P;
    if (!P) return;
    var W = P.words || {};
    el('paste-title').textContent = W.title || '';
    el('paste-title').hidden = !W.title;
    el('paste-text').placeholder = W.placeholder || '';
    el('paste-text').setAttribute('aria-label', W.placeholder || '');
    el('paste-model-label').textContent = W.model || '';
    el('paste-folder-label').textContent = W.folder || '';
    el('paste-browse').textContent = W.browse || '';
    el('paste-name-label').textContent = W.name || '';
    el('paste-name').placeholder = W.name_hint || '';
    el('paste-start').textContent = W.start || '';
    el('paste-open').textContent = W.open_folder || '';
    pasteVoice.show(P.voice);
    el('paste-result').textContent = P.result || '';
    el('paste-result').className = 'result' + (P.bad ? ' bad' : '');
    el('paste-open').hidden = !P.can_open;
    el('paste-bill').textContent = P.bill || '';
    el('paste-bill').hidden = !P.bill;
    showProgress(P.progress);
    /* 页面每合成完一段就重画一次：只有服务那边的值真的变了才盖掉用户正在改的 */
    if (P.folder !== serverFolder || P.picked !== picked) { el('paste-folder').value = P.folder || ''; serverFolder = P.folder; picked = P.picked; }
    if (P.model !== serverModel) { model = P.model; serverModel = P.model; }
    paintModels();
    if (!el('paste-stats').textContent) measure();
  }

  /* 多段时的进度条：一段都还没好的时候没有数值，浏览器画成来回走的样子 */
  function showProgress(progress) {
    el('paste-progress').hidden = !progress;
    if (!progress) return;
    var bar = el('paste-bar');
    if (progress.done > 0 && progress.total > 0) { bar.max = progress.total; bar.value = progress.done; }
    else bar.removeAttribute('value');
    el('paste-progress-text').textContent = progress.text || '';
  }

  function measure() {
    var seq = ++measureSeq;
    api.post('/api/actions/reading', {op: 'measure', text: el('paste-text').value, model: model}).then(function (r) {
      if (seq === measureSeq && r.status === 200) el('paste-stats').textContent = (r.body || {}).stats || '';
    }).then(null, function () {});
  }

  function measureSoon() { clearTimeout(measureTimer); measureTimer = setTimeout(measure, 400); }

  function startPaste(confirmed) {
    if (dead || sending) return;
    sending = true; paint(); say('');
    api.post('/api/actions/reading', {op: 'start', source: 'paste', text: el('paste-text').value, model: model, voice: pasteVoice.value(),
      folder: el('paste-folder').value, name: el('paste-name').value, confirmed: !!confirmed}).then(function (r) {
      var b = r.body || {}, state = r.status === 200 ? b.state : 'failed';
      sending = false; paint();
      if (state === 'needs_confirm') { if (confirm(b.confirm || '')) startPaste(true); return; }
      el('paste-result').textContent = state === 'started' ? '' : (b.message || S.reading_failed || '');
      el('paste-result').className = 'result bad';
      el('paste-open').hidden = true;
      if (state === 'started') el('paste-bill').hidden = true;
      if (state === 'started') say(S.reading_started || '', 'ok');
    }).then(null, function () { sending = false; paint(); say(S.report_action_lost || '', 'bad'); });
  }

  function show(data) {
    R = data.report || {};
    S = data.strings || {};
    document.documentElement.lang = data.page.lang;
    document.documentElement.dataset.theme = R.theme || 'dark';
    document.title = data.page.title;
    el('title').textContent = R.title || '';
    var on = R.available !== false;
    el('unavailable').hidden = on;
    el('unavailable').textContent = on ? '' : (R.unavailable_text || '');
    el('settings').hidden = !on;
    el('settings').textContent = S.reading_settings || '';
    el('settings').href = location.origin + '/#' + token + (R.settings_focus ? '&settings=' + encodeURIComponent(R.settings_focus) : '');
    el('other').hidden = !on || !R.other;
    if (R.other) { el('other').textContent = R.other.text || ''; el('other').href = location.origin + '/report/' + encodeURIComponent(R.other.report) + '#' + token; }
    el('notices').innerHTML = (R.notices || []).map(function (n) { return '<p class="notice ' + esc(n.kind) + '">' + esc(n.text) + '</p>'; }).join('');
    var job = R.job;
    if (hadJob && !job) say('');           /* 任务结束了（念好、没成、取消）：「开始生成」「正在停」那句旧话不留，结果写在那一行上 */
    hadJob = !!job;
    el('job').hidden = !job;
    el('job-text').textContent = job ? job.text : '';
    el('cancel').textContent = job && job.stopping ? S.reading_stopping || '' : S.reading_cancel || '';
    el('cancel').disabled = dead || !job || !!job.stopping;
    el('lists').hidden = !on || R.lists === false;
    inboxVoice.show(R.voice);
    el('inbox-voice-line').hidden = !R.voice || !(R.inbox || []).length;
    showPaste(on ? R.paste : null);
    el('inbox-title').textContent = S.reading_inbox_title || '';
    el('library-title').textContent = S.reading_library_title || '';
    el('storage-title').textContent = S.reading_storage_title || '';
    el('inbox-empty').hidden = !R.inbox_empty;
    el('inbox-empty').textContent = R.inbox_empty || '';
    el('library-empty').hidden = !R.library_empty;
    el('library-empty').textContent = R.library_empty || '';
    var storage = R.storage || {};
    el('storage').innerHTML = (storage.warn ? '<p class="warn">' + esc(storage.warn) + '</p>' : '') +
      '<p>' + esc(storage.library || '') + '</p><p>' + esc(storage.cache || '') + '</p>';
    player.setLabel(S.reading_speed || '');
    if (player.loaded() && !find(R.library, player.loaded())) { player.release(); el('now').hidden = true; }   /* 那个文件被用户拿走了 */
    paint();
  }

  function start(id, confirmed) {
    var row = find(R.inbox, id);
    if (!row || dead || sending) return;
    if (!confirmed && row.confirm && !confirm(row.confirm)) return;      /* 估价超过两毛：先把数字给人看，点「取消」什么都不发 */
    sending = true; paint(); say('');
    api.post('/api/actions/reading', {op: 'start', source: 'inbox', id: id, voice: inboxVoice.value(), confirmed: !!(confirmed || row.confirm)}).then(function (r) {
      var b = r.body || {}, state = r.status === 200 ? b.state : 'failed';
      sending = false; paint();
      if (state === 'needs_confirm') { if (confirm(b.confirm || '')) start(id, true); return; }
      say(S['reading_' + state] || S.reading_failed || '', state === 'started' ? 'ok' : 'bad');
    }).then(null, function () { sending = false; paint(); say(S.report_action_lost || '', 'bad'); });
  }

  function play(id) {
    var row = find(R.library, id);
    if (!row || dead) return;
    say(S.reading_loading || '');
    player.play(id).then(function (ok) {
      if (!ok) return;
      playingName = row.name;
      el('now').hidden = false;
      el('now-name').textContent = String(S.reading_now || '{name}').replace('{name}', playingName);
      say(''); paint();
    }, function (error) {
      var status = error && error.status;
      say(status === 413 ? S.reading_too_large : status === 404 ? S.reading_gone : S.reading_load_failed, 'bad');
    });
  }

  function clicked(event) {
    var b = event.target.closest ? event.target.closest('[data-op]') : null;
    if (!b || b.disabled) return;
    if (b.dataset.op === 'start') start(b.dataset.id, false);
    else if (b.dataset.op === 'play') play(b.dataset.id);
  }
  el('inbox').addEventListener('click', clicked);
  el('library').addEventListener('click', clicked);
  el('paste-text').addEventListener('input', measureSoon);
  el('paste-models').addEventListener('click', function (event) {
    var b = event.target.closest ? event.target.closest('[data-model]') : null;
    if (!b) return;
    model = b.dataset.model; paintModels(); measure();
  });
  el('paste-start').addEventListener('click', function () { startPaste(false); });
  el('paste-browse').addEventListener('click', function () {
    api.post('/api/actions/reading', {op: 'browse', folder: el('paste-folder').value}).then(function (r) {
      if (r.status !== 200) say(S.reading_failed || '', 'bad');
    }).then(null, function () { say(S.report_action_lost || '', 'bad'); });
  });
  el('paste-open').addEventListener('click', function () {
    api.post('/api/actions/reading', {op: 'open_folder'}).then(function (r) {
      if (r.status !== 200 || (r.body || {}).state !== 'opened') say(S.reading_missing || '', 'bad');
    }).then(null, function () { say(S.report_action_lost || '', 'bad'); });
  });
  el('cancel').addEventListener('click', function () {
    if (dead) return;
    el('cancel').disabled = true;
    api.post('/api/actions/reading', {op: 'cancel'}).then(function (r) {
      var state = r.status === 200 ? (r.body || {}).state : 'failed';
      say(S['reading_' + state] || S.reading_failed || '', state === 'stopping' ? '' : 'bad');
    }).then(null, function () { el('cancel').disabled = false; say(S.report_action_lost || '', 'bad'); });
  });

  follow(api, '/api/report/' + name, {show: show, trouble: banner(el('lost'), gone)});
})();

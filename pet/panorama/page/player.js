/* 朗读的播放器：复习页卡上的「朗读」和朗读页的「播放」共用。

   一段音频怎么到 <audio> 里：GET /api/audio/<标识> 要带令牌头，而 <audio src> 带不了头——所以用 api.blob() 把整个文件
   取回来，URL.createObjectURL 换成一个 blob: 网址交给 <audio>（内容策略里的 media-src 'self' blob: 就是为它开的）。
   暂停、拖动进度是 <audio controls> 自带的；倍速是下面那排按钮，改的是 playbackRate。

   **blob: 网址要自己还**：换一段、卡片翻走、页面关掉时 release()，revokeObjectURL 之后浏览器才放开那几十 MB。
   同一时刻只留一段。只用 .then，不用 async/await：测试里用同步的假 fetch 就能把整条路跑完。 */
import {esc} from './util.js';

export const RATES = [0.75, 1, 1.25, 1.5, 2];

/* 那排倍速按钮的 HTML：当前的那个带 on */
export function speedsHtml(rate, label) {
  return (label ? '<span class="spd-label">' + esc(label) + '</span>' : '') + RATES.map(function (r) {
    return '<button class="spd' + (r === rate ? ' on' : '') + '" data-rate="' + r + '"' + (r === rate ? ' aria-pressed="true"' : '') + '>' + r + '×</button>';
  }).join('');
}

/* audio：页面上那个 <audio controls>；speeds：放倍速按钮的那一块。返回 {play(id), release(), loaded(), setRate(r), setLabel(text)}。
   play(id) 的结果像 Promise：取到并交给 <audio> 了是 true；等的时候被别的 play / release 顶掉了是 false；服务拒了 reject。 */
export function makePlayer(api, audio, speeds) {
  var url = '', loaded = '', wanted = '', rate = 1, label = '';

  /* 画过一次之后只换「当前」那个记号，不重建按钮：重建会让刚点的那个按钮丢掉焦点，焦点落回页面，
     接下来的空格就不归这一条管了（复习页上会变成「看答案」；2026-12-13 在真浏览器里撞到过）。 */
  function paint() {
    var buttons = speeds.querySelectorAll ? speeds.querySelectorAll('[data-rate]') : [];
    if (buttons.length !== RATES.length || speeds.dataset.label !== label) {
      speeds.innerHTML = speedsHtml(rate, label);
      speeds.dataset.label = label;
      return;
    }
    for (var i = 0; i < buttons.length; i++) {
      var on = Number(buttons[i].dataset.rate) === rate;
      buttons[i].classList.toggle('on', on);
      if (on) buttons[i].setAttribute('aria-pressed', 'true'); else buttons[i].removeAttribute('aria-pressed');
    }
  }
  function setRate(r) {
    rate = RATES.indexOf(r) >= 0 ? r : 1;
    audio.defaultPlaybackRate = rate;       /* 换 src 时浏览器把 playbackRate 重置成它 */
    audio.playbackRate = rate;
    paint();
  }
  function drop() {                         /* 把手上那一段还给浏览器 */
    if (!url) return;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
    URL.revokeObjectURL(url);
    url = ''; loaded = '';
  }
  function release() { wanted = ''; drop(); audio.hidden = true; speeds.hidden = true; }
  function start() { var playing = audio.play(); if (playing && playing.then) playing.then(null, function () {}); }   /* 自动播放被拦：用户自己点播放键 */
  function play(id) {
    if (id && id === loaded) { start(); return {then: function (ok) { if (ok) ok(true); return this; }}; }
    wanted = id;
    return api.blob('/api/audio/' + encodeURIComponent(id)).then(function (blob) {
      if (wanted !== id) return false;
      drop();
      url = URL.createObjectURL(blob);
      loaded = id;
      audio.src = url;
      setRate(rate);
      audio.hidden = false; speeds.hidden = false;
      start();
      return true;
    });
  }

  speeds.addEventListener('click', function (event) {
    var b = event.target.closest ? event.target.closest('[data-rate]') : null;
    if (b) setRate(Number(b.dataset.rate));
  });
  if (typeof addEventListener === 'function') addEventListener('pagehide', release);
  paint();
  return {play: play, release: release, loaded: function () { return loaded; }, setRate: setRate,
          setLabel: function (text) { label = text || ''; paint(); }};
}

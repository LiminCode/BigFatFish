/* 动效闸门：页面是常开着的（挂在一块屏幕上），一直循环的 CSS 动画却只在「刚有事」的那一小段时间里放。

   为什么：配置全景和会话看板常开时的成本几乎全在那些无限循环的动画上——全景约 0.9 个核（渲染进程 + 显卡进程），
   停掉以后不到 1%；数据本身几分钟才变一次（数字见 docs/config-panorama.md、docs/session-board.md）。
   动效的用处是「刚变的时候把眼睛引过去」，不是一直动：状态靠颜色、虚线样式、底色这些静态样式认。

   规矩：
   - 页面叫 wake()（来了一份数据、图重画了），或者人在页面上动了（指针挪了地方、点了、按键、滚轮、标签页重新露出来）→ 动效放 AWAKE_MS；
   - 这段时间里再有动静只把到点的时刻往后推；到点没有新动静 → 给 body 加 calm，样式表（app.css / sessions.css 里的 body.calm）
     把循环的动画停成静止画面。静止以后这里没有任何定时器在转；
   - 用户自己关掉的（setStill(true)，body.still）一直静止，闸门什么都不做。给了 store / key 就把这个选择记在这个浏览器里。

   指针没挪地方的 pointermove 不算：页面自己重画、指针底下换了元素时浏览器会补发一个——算进去的话，一只停在页面上的鼠标
   就能让动效永远停不下来。

   onWake 只在「从静止里醒来」时调（先于摘掉 calm）：停掉的动画醒来是从头起的，页面要在这时重对节拍（看板的 --sync）。 */
export const AWAKE_MS = 12000;

export function motionGate(doc, options) {
  var opts = options || {}, body = doc.body, until = 0, armed = false, calmed = false, lastX = null, lastY = null;
  var still = !!opts.store && opts.store.get(opts.key) === 'off';
  if (still) body.classList.add('still');

  function arm(ms) { armed = true; setTimeout(calmDown, ms); }
  function calmDown() {            /* 闹钟到点：期间又有过动静就接着等到新的时刻，没有就停 */
    armed = false;
    var left = until - Date.now();
    if (left > 0) { arm(left); return; }
    calmed = true;
    body.classList.add('calm');
  }
  function wake() {
    if (still) return;
    until = Date.now() + AWAKE_MS;
    if (calmed) {
      calmed = false;
      if (opts.onWake) opts.onWake();
      body.classList.remove('calm');
    }
    if (!armed) arm(AWAKE_MS);
  }
  function moved(event) {
    if (event.screenX === lastX && event.screenY === lastY) return;
    lastX = event.screenX; lastY = event.screenY;
    wake();
  }
  function touched() { wake(); }

  doc.addEventListener('pointermove', moved, {passive: true});
  ['pointerdown', 'keydown', 'wheel'].forEach(function (type) { doc.addEventListener(type, touched, {passive: true}); });
  doc.addEventListener('visibilitychange', function () { if (doc.visibilityState === 'visible') wake(); });

  return {
    wake: wake,
    still: function () { return still; },
    setStill: function (value) {     /* 返回现在是不是静止 */
      still = !!value;
      if (opts.store) opts.store.set(opts.key, still ? 'off' : 'on');
      if (still) body.classList.add('still');
      else { body.classList.remove('still'); wake(); }
      return still;
    }
  };
}

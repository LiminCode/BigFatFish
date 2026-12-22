/* 地图的镜头：滚轮以指针为中心缩放，按住拖动，「复位」回到整张图都看得见。整页一个，不随重画丢；只改 .map 的 transform，不重画。

   没缩放过（view 为空）= 整张图放进左栏、居中，窗口和右栏怎么变都跟着算；这也是能缩到的最小。
   缩放过就记「放大几倍 + 左栏正中对着地图上的哪一点」：窗口变大变小、数据更新重画之后，看的还是同一个地方。
   记在这个浏览器里，刷新、下次打开都还在。 */
const ZOOM = {most: 3, fitMost: 1.3, step: 1.25, drag: 4, edge: 16};   /* 最多放大几倍、自动适应最多几倍、按钮一次几倍、挪多少像素才算拖、挪进视野时留的边 */

export function camera(doc, store, key) {
const el = id => doc.getElementById(id), near = (value, low, high) => Math.max(low, Math.min(high, value));
const parse = text => { const v = String(text || '').split(',').map(Number); return v.length === 3 && v.every(isFinite) && v[0] > 0 ? {k: v[0], cx: v[1], cy: v[2]} : null; };
let W = 1, H = 1, view = parse(store.get(key)), now = {k: 1, x: 0, y: 0}, held = null, dragged = false, wired = false;
const pane = () => { const s = el('stage'); return {w: s.clientWidth || W, h: s.clientHeight || H * ZOOM.fitMost}; };
const whole = p => Math.min(ZOOM.fitMost, p.w / W, p.h / H);
const roomy = () => { const p = pane(); return W * now.k > p.w + 1 || H * now.k > p.h + 1; };      /* 有看不见的部分，拖才有用 */
const save = () => store.set(key, view ? [view.k.toFixed(3), Math.round(view.cx), Math.round(view.cy)].join(',') : '');
/* 比左栏小的方向居中，比左栏大的方向不许把地图边拖进来；glide：按钮和自动挪动滑过去，滚轮和拖动要跟手，不滑 */
function put(glide) { const p = pane(), k = view ? near(view.k, whole(p), ZOOM.most) : whole(p);
  const along = (size, room, center) => size * k <= room ? (room - size * k) / 2 : near(room / 2 - center * k, room - size * k, 0);
  now = {k, x: along(W, p.w, view ? view.cx : 0), y: along(H, p.h, view ? view.cy : 0)};
  if (view) { view.cx = (p.w / 2 - now.x) / k; view.cy = (p.h / 2 - now.y) / k; }
  const stage = el('stage'); stage.classList.toggle('glide', !!glide); stage.classList.toggle('roomy', roomy());
  el('map').style.transform = `translate(${now.x.toFixed(2)}px,${now.y.toFixed(2)}px) scale(${k})`;
  el('zoom-now').textContent = Math.round(k * 100) + '%'; el('zoom-reset').disabled = el('zoom-out').disabled = !view; el('zoom-in').disabled = k >= ZOOM.most; }
/* (px, py) 是左栏里的一点，缩放前后它底下是地图上的同一个地方。缩到整张图都看得见就算复位 */
function zoomTo(k, px, py, glide) { const p = pane(), least = whole(p), next = near(k, least, ZOOM.most);
  view = next <= least * 1.001 ? null : {k: next, cx: (px - now.x) / now.k + (p.w / 2 - px) / next, cy: (py - now.y) / now.k + (p.h / 2 - py) / next};
  put(glide); save(); }
const byButton = factor => { const p = pane(); zoomTo(now.k * factor, p.w / 2, p.h / 2, true); };
function wire() { wired = true; const stage = el('stage');
  stage.addEventListener('wheel', ev => { ev.preventDefault(); const at = stage.getBoundingClientRect();
    const by = near(ev.deltaY * (ev.deltaMode === 1 ? 33 : ev.deltaMode === 2 ? 400 : 1), -300, 300);
    zoomTo(now.k * Math.exp(-by * (ev.ctrlKey ? .01 : .0015)), ev.clientX - at.left, ev.clientY - at.top); }, {passive: false});      /* ctrlKey：触控板双指捏合也是这个事件，每次的量小得多 */
  stage.addEventListener('pointerdown', ev => { dragged = false; held = ev.button === 0 && roomy() && !ev.target.closest('.zoom') ? {id: ev.pointerId, px: ev.clientX, py: ev.clientY, x: now.x, y: now.y} : null; });
  stage.addEventListener('pointermove', ev => { if (!held || ev.pointerId !== held.id) return;
    if (!ev.buttons) { held = null; return; }
    const dx = ev.clientX - held.px, dy = ev.clientY - held.py;
    if (!dragged && Math.hypot(dx, dy) < ZOOM.drag) return;
    if (!dragged) { dragged = true; stage.setPointerCapture(ev.pointerId); stage.classList.add('drag'); }
    const p = pane(); view = {k: now.k, cx: (p.w / 2 - held.x - dx) / now.k, cy: (p.h / 2 - held.y - dy) / now.k}; put(); });
  const drop = () => { held = null; stage.classList.remove('drag'); if (dragged) save(); };
  stage.addEventListener('pointerup', drop); stage.addEventListener('pointercancel', drop);
  /* 拖完松手浏览器还会补一次点击：那不是在点磁贴，也不是在点空白处 */
  stage.addEventListener('click', ev => { if (dragged) { dragged = false; ev.stopPropagation(); } }, true);
  el('zoom-in').addEventListener('click', () => byButton(ZOOM.step)); el('zoom-out').addEventListener('click', () => byButton(1 / ZOOM.step));
  el('zoom-reset').addEventListener('click', () => { view = null; put(true); save(); });
  /* 左栏变大变小（窗口、右栏宽度、时间轴临时放宽、上面多出一条提示）都从这里知道 */
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => put()).observe(stage); }
return {
  fit: () => put(),
  /* 每次画完叫一次：地图多大、按钮上写什么 */
  map: (width, height, S) => { W = width; H = height; if (!wired) wire();
    el('zoom-reset').textContent = S.zoom_reset; el('zoom-reset').title = S.zoom_tip; el('zoom-in').title = S.zoom_in; el('zoom-out').title = S.zoom_out; put(); },
  /* 地图上的一块（选中的磁贴、弹出的面板）有一部分在外面就挪进来，本来就看得见的不动 */
  reveal: b => { if (!roomy()) return; const p = pane();
    const shift = (from, size, room, at) => { const a = from * now.k + at, z = a + size * now.k; return a >= 0 && z <= room ? 0 : a < 0 || z - a > room ? ZOOM.edge - a : room - ZOOM.edge - z; };
    const dx = shift(b.x, b.w, p.w, now.x), dy = shift(b.y, b.h, p.h, now.y); if (!dx && !dy) return;
    view = {k: now.k, cx: (p.w / 2 - now.x - dx) / now.k, cy: (p.h / 2 - now.y - dy) / now.k}; put(true); save(); }
};
}

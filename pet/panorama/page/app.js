/* 配置全景的页面程序：start(G) 把一份图画出来，并接好页面上的交互。
   数据从哪来不归这里管——离线快照把它嵌在页面里，本机服务的页面向 /api/graph 要（见 boot.js）。
   这里没有任何功能名和界面文字：版面、走线只按图的结构算，文字都在 G.strings 里。
   四步各一个模块：layout（版面）→ roads（走线）→ draw（画）→ interact（交互）。 */
import {layout} from './layout.js';
import {roads} from './roads.js';
import {draw} from './draw.js';
import {interact, store} from './interact.js';

/* 展开着的磁贴（大肥鱼设置这种点了会展开的）：整页一份，不随重画丢，也记在这个浏览器里；默认都收着 */
const FOLD_KEY = 'panorama-folders';
const unfolded = new Set(String(store.get(FOLD_KEY) || '').split(',').filter(Boolean));

/* kept 是上一张图的 capture() 结果：有它就是「数据换了，原地重画」，没有就是第一次画。
   返回的 view：select(id) 选中一个节点；openSettings(组) 打开那一组设置；capture() 记下用户正看着什么；dispose() 摘掉这一次挂的监听。
   重画的顺序固定是：kept = view.capture() → view.dispose() → view = start(新数据, kept)。
   收着的子磁贴不进版面：展开 / 收起 = 换一批节点，在这里面从版面重算一遍；拿着 view 的人（boot.js）不用管。
   api 是「带着令牌向本机服务要东西」的函数（boot.js 给）；离线快照没有服务，不给，页面上要问服务的功能就停用。 */
export function start(G, kept, api) {
const all = G.all || (G.all = {nodes: G.nodes, edges: G.edges});      /* 版面会就地改 G：留着全的那份 */
const find = id => all.nodes.find(n => n.id === id);
const folded = n => !!n && !!n.parent && !unfolded.has(n.parent);
let M = null, view = null;
function paint(kept, fresh) {
  G.nodes = all.nodes.filter(n => !folded(n));
  G.edges = all.edges.map(e => Object.assign({}, e));                 /* 走线把算出来的东西记在线上，不能带进下一次 */
  M = layout(G);
  const E = roads(M);
  view = interact(M, E, draw(M, E, !!kept, !!api, fresh), kept, api, folders);
}
function turn(id, open, selected) {
  view.dispose();
  if (open) unfolded.add(id); else unfolded.delete(id);
  store.set(FOLD_KEY, [...unfolded].join(','));
  paint({selected: selected, lineOn: null, query: ''}, open ? id : '');
}
/* 给 interact 用的：all 所有节点（搜索要看收着的）；show 展开收着它的那块、选中它；toggle 点磁贴 */
const folders = {
  all: all.nodes,
  show: id => { const n = find(id); if (!folded(n)) return false; turn(n.parent, true, id); return true; },
  toggle: id => { const open = !unfolded.has(id); turn(id, open, open ? id : null); }
};
paint(kept, '');
return {get width() { return M.W; }, get height() { return M.H; },
  select: id => folders.show(id) || view.select(id),
  openSettings: group => { const n = api && all.nodes.find(m => m.settings === group); if (n) folders.show(n.id); return view.openSettings(group); },
  capture: () => view.capture(), dispose: () => view.dispose()};
}

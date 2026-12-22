/* 这张页面的明暗：顶栏的钮换这一张，选择记在这个浏览器里；没点过就跟肥鱼「外观」里的主题（数据里的 page.theme）。
   只改 <html data-theme>，两套颜色都在样式表里，不用重画。和会话看板是一样的规矩（各记各的，见 sessions.js）。 */
export function themeSwitch(doc, store, key) {
const known = text => text === 'dark' || text === 'light' ? text : '';
let picked = known(store.get(key)), follow = 'dark';
const now = () => picked || follow;
const apply = () => { const root = doc.documentElement; if (root && root.dataset) root.dataset.theme = now(); return now(); };
if (picked) apply();          /* 数据还没到就先按记着的上色：不先闪一下别的颜色 */
return {now, follow: theme => { follow = known(theme) || 'dark'; return apply(); },
  flip: () => { picked = now() === 'dark' ? 'light' : 'dark'; store.set(key, picked); return apply(); }};
}

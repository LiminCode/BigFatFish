/* 配置全景页面的小工具：转义、图标、颜色。不碰 DOM，不认识图的结构。 */
export const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
/* 自己文案库里的长说明：只放行加粗和换行，别的照样转义 */
export const rich = text => esc(text).replace(/&lt;(\/?b|br)&gt;/g, '<$1>');
export const ICONS = {
  terminal:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3M12 15h5"/>',
  window:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M6.5 6.5h.01M9.5 6.5h.01"/>',
  fish:'<path d="M3 12c3-5 9-6 13-3l5-3v12l-5-3c-4 3-10 2-13-3z"/><path d="M8 11h.01"/>',
  chat:'<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>',
  eye:'<path d="M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12z"/><circle cx="12" cy="12" r="2.5"/>',
  file:'<path d="M6 3h8l4 4v14H6zM14 3v4h4M9 13h6M9 17h6"/>',
  user:'<circle cx="12" cy="8" r="4"/><path d="M4 21c1-4 4-6 8-6s7 2 8 6"/>',
  funnel:'<path d="M3 4h18l-7 8v7l-4 2v-9z"/>',
  news:'<rect x="3" y="4" width="18" height="16" rx="1"/><path d="M7 8h6M7 12h10M7 16h10"/>',
  hash:'<path d="M9 3L7 21M17 3l-2 18M4 9h17M3 15h17"/>',
  note:'<path d="M5 3h11l3 3v15H5zM9 8h6M9 12h6M9 16h4"/>',
  link:'<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  chip:'<rect x="7" y="7" width="10" height="10" rx="1"/><path d="M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"/>',
  key:'<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3M14 9l2 2"/>',
  plug:'<path d="M9 2v6M15 2v6M6 8h12v3a6 6 0 0 1-12 0zM12 17v5"/>',
  plugoff:'<path d="M9 2v4M15 2v6M6 8h12v3a6 6 0 0 1-9 5M12 17v5M3 3l18 18"/>',
  book:'<path d="M4 4h7a3 3 0 0 1 1 2 3 3 0 0 1 1-2h7v15h-7a2 2 0 0 0-1 1 2 2 0 0 0-1-1H4zM12 6v14"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  stack:'<path d="M12 3l9 5-9 5-9-5zM3 13l9 5 9-5M3 17l9 5 9-5"/>',
  bell:'<path d="M6 16v-5a6 6 0 0 1 12 0v5l2 2H4zM10 20a2 2 0 0 0 4 0"/>',
  island:'<rect x="2" y="7.5" width="20" height="9" rx="4.5"/><circle cx="7" cy="12" r="1.6"/><path d="M11.5 12H18"/>',
  gear:'<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
  puzzle:'<path d="M4 8h4a2 2 0 1 1 4 0h4v4a2 2 0 1 1 0 4v4H4z"/>',
  repo:'<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="9" r="2"/><path d="M6 7v10M18 11c0 4-6 3-12 6"/>',
  github:'<path d="M9 19c-4 1.5-4-2.5-6-3m12 5v-3.5c0-1 .1-1.4-.5-2 2.8-.3 5.5-1.4 5.5-6a4.6 4.6 0 0 0-1.3-3.2 4.2 4.2 0 0 0-.1-3.2s-1.1-.3-3.5 1.3a12.3 12.3 0 0 0-6.2 0C6.500 2.800 5.400 3.100 5.400 3.100a4.200 4.200 0 0 0-.100 3.200A4.600 4.600 0 0 0 4 9.500c0 4.600 2.700 5.700 5.500 6-.600.600-.600 1.200-.500 2V21"/>',
  wrench:'<path d="M14 6a4 4 0 0 0 5 5l-9 9-3-3 9-9M7 17l-3 3"/>',
  disk:'<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.700 3.600 3 8 3s8-1.300 8-3V6M4 12c0 1.700 3.600 3 8 3s8-1.300 8-3"/>',
  folder:'<path d="M3 6h6l2 2h10v11H3z"/><path d="M3 11h18"/>',
  dot:'<circle cx="12" cy="12" r="4"/>',
  /* 公司标志：照着样子自己画的单色简化版，只用来认出这是谁家的账号 */
  google:'<path d="M20.5 12H12.5M20.5 12a8.5 8.5 0 1 1-2.6-6.1"/>',
  claude:'<path stroke-width="2.3" d="M12.0 9.8L12.0 2.4M13.1 10.1L16.3 4.6M13.9 10.9L20.1 7.3M14.2 12.0L21.6 12.0M13.9 13.1L19.4 16.3M13.1 13.9L16.7 20.1M12.0 14.2L12.0 21.6M10.9 13.9L7.7 19.4M10.1 13.1L3.9 16.7M9.8 12.0L2.4 12.0M10.1 10.9L4.6 7.7M10.9 10.1L7.3 3.9"/>',
  antigravity:'<path fill="#fff" stroke="none" d="M2.6 19.2C7.2 16.6 6.8 3.5 12 3.5S16.8 16.6 21.4 19.2C22.3 19.9 21.2 21.3 20 20.5C16.6 18.2 15.6 12.8 12 12.8S7.4 18.2 4 20.5C2.8 21.3 1.7 19.9 2.6 19.2z"/>',
  gemini:'<path fill="#fff" stroke="none" d="M12 1C13 7.8 16.2 11 23 12C16.2 13 13 16.2 12 23C11 16.2 7.8 13 1 12C7.8 11 11 7.8 12 1z"/>',
};
/* 磁贴底色：和蒸馏流程页同一条规则——强调色的饱和度 ×0.6、明度 ×0.8 */
export function hsv(hex) { const n = parseInt(hex.slice(1), 16), r = (n >> 16) / 255, g = (n >> 8 & 255) / 255, b = (n & 255) / 255;
  const mx = Math.max(r, g, b), d = mx - Math.min(r, g, b); let h = 0;
  if (d) h = mx === r ? ((g - b) / d + 6) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, mx ? d / mx : 0, mx]; }
export function rgb(h, s, v) { const f = k => { const x = (k + h / 60) % 6; return Math.round(255 * (v - v * s * Math.max(0, Math.min(x, 4 - x, 1)))); };
  return `rgb(${f(5)},${f(3)},${f(1)})`; }
export const soften = (hex, ks = .6, kv = .8) => { const [h, s, v] = hsv(hex); return rgb(h, s * ks, v * kv); };
export const tint = (hex, kv) => { const [h, s] = hsv(hex); return rgb(h, Math.min(s, .55) * .5, kv); };
export const pale = (hex, ks, kv) => { const [h, s] = hsv(hex); return rgb(h, Math.min(s, 1) * ks, kv); };

/* 文案里的 {名字} 换成值；没给的原样留着 */
export function fill(text, values) {
  return String(text || '').replace(/\{(\w+)\}/g, (all, name) => name in values ? values[name] : all);
}

/* 「3 小时前」：值长得像 YYYY-MM-DD HH:MM(:SS) 才算，别的给空串；now 可注入（测试）。不到 1 分钟是「刚刚」。 */
export function ago(value, S, now) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?$/.exec(String(value || '').trim());
  if (!m) return '';
  const then = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)).getTime();
  const sec = Math.round(((now === undefined ? Date.now() : now) - then) / 1000);
  if (!isFinite(sec) || sec < 0) return '';
  if (sec < 60) return S.ago_now || '';
  const pick = sec < 3600 ? [Math.floor(sec / 60), 'ago_minutes'] : sec < 86400 ? [Math.floor(sec / 3600), 'ago_hours'] : [Math.floor(sec / 86400), 'ago_days'];
  return String(S[pick[1]] || '{n}').replace('{n}', pick[0]);
}
/* 列表内筛选：名字、右侧那一句、more 里的值，任一包含就留（不分大小写）；空词全留 */
export function rowMatches(row, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return true;
  return [row.name, row.detail, ...(row.more || []).map(m => m[1])].join(' ').toLowerCase().includes(q);
}
/* 右栏宽度：300–720 之间，不是数就回到默认 380 */
export const clampAside = px => Math.max(300, Math.min(720, Math.round(+px || 380)));

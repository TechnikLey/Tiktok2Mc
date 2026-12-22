/**
 * @file GUI preference model (theme, layout, sidebar tabs) stored in localStorage.
 *
 * This module is UI-only: it never touches backend config.yaml. It provides
 * defaults, migration from legacy keys, persistence, and DOM application helpers.
 */
const GUI_PREFS_KEY = 'tiktok2mc_gui_prefs';
const GUI_PREFS_LEGACY_THEME_KEY = 'theme';
const GUI_PREFS_DEFAULTS = Object.freeze({
  version: 1,
  theme: 'system',           // system | dark | light
  accent: 'gold',            // gold | blue | green | violet | red
  uiScale: 100,              // percent
  density: 'comfortable',    // comfortable | compact
  reduceMotion: false,
  sidebarDefaultMode: 'full', // full | icons | hidden
  hiddenTabs: [],            // [viewId]
  tabOrder: [],              // [viewId] - empty means default DOM order
  startView: 'status',
  rememberLastView: true,
  lastView: 'status',
});

const GUI_ACCENTS = Object.freeze({
  gold:   { accent: '#f5c518', hover: '#e6b800', subtle: 'rgba(245,197,24,0.08)',  darkAccent: '#d4a017', darkHover: '#b88a0e', darkSubtle: 'rgba(212,160,23,0.10)' },
  blue:   { accent: '#58a6ff', hover: '#79b8ff', subtle: 'rgba(88,166,255,0.10)', darkAccent: '#3b8eea', darkHover: '#2f7ed6', darkSubtle: 'rgba(59,142,234,0.10)' },
  green:  { accent: '#3fb950', hover: '#56d364', subtle: 'rgba(63,185,80,0.10)',  darkAccent: '#2ea043', darkHover: '#2c974b', darkSubtle: 'rgba(46,160,67,0.10)' },
  violet: { accent: '#bc8cff', hover: '#d2a8ff', subtle: 'rgba(188,140,255,0.10)',darkAccent: '#a371f7', darkHover: '#8957e5', darkSubtle: 'rgba(163,113,247,0.10)' },
  red:    { accent: '#f85149', hover: '#ff7b72', subtle: 'rgba(248,81,73,0.10)',  darkAccent: '#da3633', darkHover: '#c93c37', darkSubtle: 'rgba(218,54,51,0.10)' },
});

const GUI_PROTECTED_TABS = Object.freeze(['status', 'settings']);

let guiPrefs = loadGuiPrefs();

/** Return a deep-cloned copy of default GUI prefs. */
function _guiPrefsDefaults() {
  return JSON.parse(JSON.stringify(GUI_PREFS_DEFAULTS));
}

function _normalizeHexColor(value) {
  if (typeof value !== 'string') return null;
  let v = value.trim();
  if (!v) return null;
  if (/^[0-9a-fA-F]{6}$/.test(v)) v = '#' + v;
  if (/^#[0-9a-fA-F]{6}$/.test(v)) return v.toLowerCase();
  return null;
}

/** Clamp/normalize a raw prefs object against defaults. */
function normalizeGuiPrefs(raw) {
  const d = _guiPrefsDefaults();
  const p = (raw && typeof raw === 'object') ? raw : {};
  const out = Object.assign({}, d, p);
  out.version = 1;
  out.theme = ['system', 'dark', 'light'].includes(p.theme) ? p.theme : d.theme;
  const customHex = _normalizeHexColor(p.accent);
  out.accent = GUI_ACCENTS[p.accent] ? p.accent : (customHex || d.accent);
  const scale = Number(p.uiScale);
  out.uiScale = [90, 100, 110, 125].includes(scale) ? scale : d.uiScale;
  out.density = ['comfortable', 'compact'].includes(p.density) ? p.density : d.density;
  out.reduceMotion = !!p.reduceMotion;
  out.sidebarDefaultMode = ['full', 'icons', 'hidden'].includes(p.sidebarDefaultMode) ? p.sidebarDefaultMode : d.sidebarDefaultMode;
  out.hiddenTabs = Array.isArray(p.hiddenTabs) ? [...new Set(p.hiddenTabs.filter(x => typeof x === 'string'))] : [];
  out.hiddenTabs = out.hiddenTabs.filter(id => !GUI_PROTECTED_TABS.includes(id));
  out.tabOrder = Array.isArray(p.tabOrder) ? [...new Set(p.tabOrder.filter(x => typeof x === 'string'))] : [];
  out.startView = typeof p.startView === 'string' && p.startView ? p.startView : d.startView;
  out.rememberLastView = p.rememberLastView !== undefined ? !!p.rememberLastView : d.rememberLastView;
  out.lastView = typeof p.lastView === 'string' && p.lastView ? p.lastView : d.lastView;
  return out;
}

/** Load GUI prefs from localStorage, migrating legacy keys when present. */
function loadGuiPrefs() {
  let raw;
  try {
    raw = JSON.parse(localStorage.getItem(GUI_PREFS_KEY) || 'null');
  } catch (_) { /* keep raw unset on invalid storage data */ }
  const migrated = raw && typeof raw === 'object' ? raw : {};
  try {
    const legacyTheme = localStorage.getItem(GUI_PREFS_LEGACY_THEME_KEY);
    if (!migrated.theme && (legacyTheme === 'dark' || legacyTheme === 'light')) {
      migrated.theme = legacyTheme;
    }
  } catch (_) {}
  return normalizeGuiPrefs(migrated);
}

/** Persist current GUI prefs to localStorage. */
function saveGuiPrefs(prefs) {
  guiPrefs = normalizeGuiPrefs(prefs || guiPrefs);
  try { localStorage.setItem(GUI_PREFS_KEY, JSON.stringify(guiPrefs)); } catch (_) {}
  // Keep legacy key for backward compat with older code paths.
  try { localStorage.setItem(GUI_PREFS_LEGACY_THEME_KEY, resolveGuiTheme(guiPrefs)); } catch (_) {}
  return guiPrefs;
}

/** Resolve effective theme (`dark`/`light`) from prefs. */
function resolveGuiTheme(prefs) {
  const p = prefs || guiPrefs;
  if (p.theme === 'dark' || p.theme === 'light') return p.theme;
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  return prefersDark ? 'dark' : 'light';
}

/** Apply theme to the document root. */
function applyGuiTheme(prefs) {
  const p = prefs || guiPrefs;
  const effective = resolveGuiTheme(p);
  document.documentElement.setAttribute('data-theme', effective);
  document.documentElement.setAttribute('data-theme-pref', p.theme);
  document.documentElement.style.colorScheme = effective === 'light' ? 'light' : 'dark';
  return effective;
}

function _hexToRgb(hex) {
  const h = _normalizeHexColor(hex);
  if (!h) return null;
  return {
    r: parseInt(h.slice(1, 3), 16),
    g: parseInt(h.slice(3, 5), 16),
    b: parseInt(h.slice(5, 7), 16),
  };
}

function _rgbToHex(rgb) {
  const clamp = (n) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, '0');
  return `#${clamp(rgb.r)}${clamp(rgb.g)}${clamp(rgb.b)}`;
}

function _mixHex(hex, targetHex, amount) {
  const rgb = _hexToRgb(hex);
  const target = _hexToRgb(targetHex);
  if (!rgb || !target) return _normalizeHexColor(hex) || '#f5c518';
  return _rgbToHex({
    r: rgb.r + (target.r - rgb.r) * amount,
    g: rgb.g + (target.g - rgb.g) * amount,
    b: rgb.b + (target.b - rgb.b) * amount,
  });
}

function _rgbaFromHex(hex, alpha) {
  const rgb = _hexToRgb(hex);
  if (!rgb) return `rgba(245,197,24,${alpha})`;
  return `rgba(${rgb.r},${rgb.g},${rgb.b},${alpha})`;
}

function _accentFromHex(hex) {
  const base = _normalizeHexColor(hex) || '#f5c518';
  const darkAccent = _mixHex(base, '#000000', 0.22);
  return {
    accent: base,
    hover: _mixHex(base, '#ffffff', 0.18),
    subtle: _rgbaFromHex(base, 0.10),
    darkAccent,
    darkHover: _mixHex(base, '#000000', 0.34),
    darkSubtle: _rgbaFromHex(darkAccent, 0.10),
  };
}

function _resolveAccentDef(accent) {
  if (GUI_ACCENTS[accent]) return GUI_ACCENTS[accent];
  const hex = _normalizeHexColor(accent);
  if (hex) return _accentFromHex(hex);
  return GUI_ACCENTS.gold;
}

/** Apply accent CSS variables for both dark/light palettes. */
function applyGuiAccent(prefs) {
  const p = prefs || guiPrefs;
  _syncAccentStyleTag(_resolveAccentDef(p.accent));
}

/** Keep a style tag for theme-specific accent overrides (light mode uses different shades). */
function _syncAccentStyleTag(a) {
  let el = document.getElementById('gui-accent-style');
  if (!el) {
    el = document.createElement('style');
    el.id = 'gui-accent-style';
    document.head.appendChild(el);
  }
  el.textContent = `[data-theme="light"]{--color-accent:${a.darkAccent};--color-accent-hover:${a.darkHover};--color-accent-subtle:${a.darkSubtle};--accent:${a.darkAccent};--accent-hover:${a.darkHover};}` +
    `[data-theme="dark"]{--color-accent:${a.accent};--color-accent-hover:${a.hover};--color-accent-subtle:${a.subtle};--accent:${a.accent};--accent-hover:${a.hover};}`;
}

/** Apply UI scale and density. */
function applyGuiLayout(prefs) {
  const p = prefs || guiPrefs;
  const root = document.documentElement;
  root.style.setProperty('--gui-scale', String(p.uiScale / 100));
  root.style.fontSize = '';
  root.setAttribute('data-density', p.density);
  root.classList.toggle('reduce-motion', !!p.reduceMotion);
}

/** Apply all GUI prefs to the document. */
function applyGuiPrefs(prefs) {
  guiPrefs = normalizeGuiPrefs(prefs || guiPrefs);
  const effective = applyGuiTheme(guiPrefs);
  applyGuiAccent(guiPrefs);
  applyGuiLayout(guiPrefs);
  return effective;
}

/** Reset GUI prefs to defaults and apply them. */
function resetGuiPrefs() {
  const fresh = _guiPrefsDefaults();
  saveGuiPrefs(fresh);
  applyGuiPrefs(fresh);
  return guiPrefs;
}

/** Export GUI prefs as JSON string. */
function exportGuiPrefs() {
  return JSON.stringify(guiPrefs, null, 2);
}

/** Import GUI prefs from JSON string; returns normalized prefs or throws. */
function importGuiPrefs(jsonText) {
  const parsed = JSON.parse(String(jsonText || ''));
  const normalized = normalizeGuiPrefs(parsed);
  saveGuiPrefs(normalized);
  applyGuiPrefs(normalized);
  return guiPrefs;
}

/** Watch system theme changes when theme mode is `system`. */
function _initGuiPrefsSystemThemeListener() {
  if (!window.matchMedia) return;
  const mq = window.matchMedia('(prefers-color-scheme: dark)');
  const handler = () => {
    if (guiPrefs.theme !== 'system') return;
    const effective = applyGuiTheme(guiPrefs);
    _updateThemeLabel(effective);
    if (typeof _retargetPluginFrames === 'function') _retargetPluginFrames(effective);
  };
  if (mq.addEventListener) mq.addEventListener('change', handler);
  else if (mq.addListener) mq.addListener(handler);
}

/* ---------- GUI Settings modal / UI ---------- */

const GUI_TAB_ICON_SVGS = {
  status: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm-2 15l-5-5 1.41-1.41L10 14.17l7.59-7.59L19 8l-9 9z" fill="currentColor"/></svg>',
  revenue: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M11.8 10.9c-2.27-.59-3-1.2-3-2.15 0-1.09 1.01-1.85 2.7-1.85 1.78 0 2.44.85 2.5 2.1h2.21c-.07-1.72-1.12-3.3-3.21-3.81V3h-3v2.16c-1.94.42-3.5 1.68-3.5 3.61 0 2.31 1.91 3.46 4.7 4.13 2.5.6 3 1.48 3 2.41 0 .69-.49 1.79-2.7 1.79-2.06 0-2.87-.92-2.98-2.1h-2.2c.12 2.19 1.76 3.42 3.68 3.83V21h3v-2.15c1.95-.37 3.5-1.5 3.5-3.55 0-2.84-2.43-3.81-4.7-4.4z" fill="currentColor"/></svg>',
  sessions: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zM9 17H7v-7h2v7zm4 0h-2V7h2v10zm4 0h-2v-4h2v4z" fill="currentColor"/></svg>',
  log: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M14 2H6c-1.1 0-2 .9-2 2v16c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V8l-6-6zM6 20V4h7v5h5v11H6z" fill="currentColor"/></svg>',
  settings: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M19.43 12.98c.04-.32.07-.64.07-.98s-.03-.66-.07-.98l2.11-1.65c.19-.15.24-.42.12-.64l-2-3.46c-.12-.22-.39-.3-.61-.22l-2.49 1c-.52-.4-1.08-.73-1.69-.98l-.38-2.65A.488.488 0 0014 2h-4c-.25 0-.46.18-.49.42l-.38 2.65c-.61.25-1.17.59-1.69.98l-2.49-1c-.23-.09-.49 0-.61.22l-2 3.46c-.13.22-.07.49.12.64l2.11 1.65c-.04.32-.07.65-.07.98s.03.66.07.98l-2.11 1.65c-.19.15-.24.42-.12.64l2 3.46c.12.22.39.3.61.22l2.49-1c.52.4 1.08.73 1.69.98l.38 2.65c.03.24.24.42.49.42h4c.25 0 .46-.18.49-.42l.38-2.65c.61-.25 1.17-.59 1.69-.98l2.49 1c.23.09.49 0 .61-.22l2-3.46c.12-.22.07-.49-.12-.64l-2.11-1.65zM12 15.6A3.6 3.6 0 1115.6 12 3.611 3.611 0 0112 15.6z" fill="currentColor"/></svg>',
  servers: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M20 13H4c-.55 0-1 .45-1 1v6c0 .55.45 1 1 1h16c.55 0 1-.45 1-1v-6c0-.55-.45-1-1-1zM7 19H5v-2h2v2zM20 3H4c-.55 0-1 .45-1 1v6c0 .55.45 1 1 1h16c.55 0 1-.45 1-1V4c0-.55-.45-1-1-1zM7 9H5V7h2v2z" fill="currentColor"/></svg>',
  console: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M20 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zM4 18V6h16v12H4zm7.5-5.18l-1.41 1.41L12 15.59l3.5-3.5-1.41-1.41L12 12.82l-2.09-2.09-1.41 1.41L11.5 12.82zM7.5 14h4v1.5h-4V14z" fill="currentColor"/></svg>',
  triggers: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" fill="currentColor"/></svg>',
  actions: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M14.06 9.02l.92.92L5.92 19H5v-.92l9.06-9.06M17.66 3c-.25 0-.51.1-.7.29l-1.83 1.83 3.75 3.75 1.83-1.83a.996.996 0 000-1.41l-2.34-2.34c-.2-.2-.45-.29-.71-.29zm-3.6 3.19L3 17.25V21h3.75L17.81 9.94l-3.75-3.75z" fill="currentColor"/></svg>',
  reactions: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M11.99 2C6.47 2 2 6.48 2 12s4.47 10 9.99 10C17.52 22 22 17.52 22 12S17.52 2 11.99 2zM12 20c-4.42 0-8-3.58-8-8s3.58-8 8-8 8 3.58 8 8-3.58 8-8 8zm3.5-9c.83 0 1.5-.67 1.5-1.5S16.33 8 15.5 8 14 8.67 14 9.5s.67 1.5 1.5 1.5zm-7 0c.83 0 1.5-.67 1.5-1.5S9.33 8 8.5 8 7 8.67 7 9.5 7.67 11 8.5 11zm3.5 6.5c2.33 0 4.31-1.46 5.11-3.5H6.89c.8 2.04 2.78 3.5 5.11 3.5z" fill="currentColor"/></svg>',
  commands: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H6l-2 2V4h16v12z" fill="currentColor"/></svg>',
  chatbot: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M12 2a2 2 0 0 1 2 2c0 .36-.1.7-.27 1H18a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4.27A2 2 0 0 1 10 4a2 2 0 0 1 2-2zM8.5 10a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3zm7 0a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3zM8 15h8v1.5H8V15z" fill="currentColor"/></svg>',
  plugins: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M19.14 12.94c.04-.3.06-.61.06-.94 0-.32-.02-.64-.07-.94l2.03-1.58a.49.49 0 00.12-.61l-1.92-3.32a.488.488 0 00-.59-.22l-2.39.96c-.5-.38-1.03-.7-1.62-.94l-.36-2.54a.484.484 0 00-.48-.41h-3.84c-.24 0-.43.17-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96c-.22-.08-.47 0-.59.22L2.74 8.87c-.12.21-.08.47.12.61l2.03 1.58c-.05.3-.07.62-.07.94s.02.64.07.94l-2.03 1.58a.49.49 0 00-.12.61l1.92 3.32c.12.22.37.29.59.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.05.24.24.41.48.41h3.84c.24 0 .44-.17.47-.41l.36-2.54c.61-.25 1.17-.59 1.69-.98l2.49 1c.23.09.49 0 .61-.22l2-3.46c.12-.22.07-.47-.12-.61l-2.01-1.58zM12 15.6A3.6 3.6 0 1115.6 12 3.611 3.611 0 0112 15.6z" fill="currentColor"/></svg>',
  hooks: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M17 1H7c-1.1 0-2 .9-2 2v18c0 1.1.9 2 2 2h10c1.1 0 2-.9 2-2V3c0-1.1-.9-2-2-2zm0 17H7V6h10v12zM9 8h6v2H9V8zm0 4h6v2H9v-2z" fill="currentColor"/></svg>',
  builtins: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm-1 14H9V8h2v8zm4 0h-2V8h2v8z" fill="currentColor"/></svg>',
  overlays: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm0 16H5V5h14v14zM12 6c-3.31 0-6 2.69-6 6s2.69 6 6 6 6-2.69 6-6-2.69-6-6-6zm0 10c-2.21 0-4-1.79-4-4s1.79-4 4-4 4 1.79 4 4-1.79 4-4 4z" fill="currentColor"/></svg>',
  backups: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M13 3c-4.97 0-9 4.03-9 9H1l3.89 3.89.07.14L9 12H6c0-3.87 3.13-7 7-7s7 3.13 7 7-3.13 7-7 7c-1.93 0-3.68-.79-4.94-2.06l-1.42 1.42C8.27 19.99 10.51 21 13 21c4.97 0 9-4.03 9-9s-4.03-9-9-9zm-1 5v5l4.28 2.54.72-1.21-3.5-2.08V8H12z" fill="currentColor"/></svg>',
  updates: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M17.65 6.35A7.958 7.958 0 0012 4c-4.42 0-7.99 3.58-7.99 8s3.57 8 7.99 8c3.73 0 6.84-2.55 7.73-6h-2.08A5.99 5.99 0 0112 18c-3.31 0-6-2.69-6-6s2.69-6 6-6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z" fill="currentColor"/></svg>',
  diagnostics: '<svg class="nav-icon" viewBox="0 0 24 24" width="20" height="20"><path d="M3 12h4l2-6 4 12 2-6h6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
};

const GUI_TAB_DEFS = [
  { id: 'status',      labelKey: 'nav.status' },
  { id: 'revenue',     labelKey: 'nav.revenue' },
  { id: 'sessions',    labelKey: 'nav.sessions' },
  { id: 'log',         labelKey: 'nav.log' },
  { id: 'settings',    labelKey: 'nav.settings' },
  { id: 'servers',     labelKey: 'nav.servers' },
  { id: 'console',     labelKey: 'nav.console' },
  { id: 'triggers',    labelKey: 'nav.triggers' },
  { id: 'actions',     labelKey: 'nav.actions' },
  { id: 'reactions',   labelKey: 'nav.reactions' },
  { id: 'commands',    labelKey: 'nav.commands' },
  { id: 'chatbot',     labelKey: 'nav.chatbot' },
  { id: 'plugins',     labelKey: 'nav.plugins' },
  { id: 'hooks',       labelKey: 'nav.hooks' },
  { id: 'builtins',    labelKey: 'nav.builtins' },
  { id: 'overlays',    labelKey: 'nav.overlays' },
  { id: 'backups',     labelKey: 'nav.backups' },
  { id: 'updates',     labelKey: 'nav.updates' },
  { id: 'diagnostics', labelKey: 'nav.diagnostics' },
];

function _guiTabLabel(def) {
  try { if (typeof I18N !== 'undefined' && I18N.t) { const v = I18N.t(def.labelKey); if (v && v !== def.labelKey) return v; } } catch (_) {}
  return def.id;
}

function resolveGuiStartView() {
  const allowed = new Set(_guiOrderedTabDefs().map(d => d.id).filter(id => !guiPrefs.hiddenTabs.includes(id) || GUI_PROTECTED_TABS.includes(id)));
  let target = guiPrefs.rememberLastView ? guiPrefs.lastView : guiPrefs.startView;
  if (!allowed.has(target)) target = guiPrefs.startView;
  if (!allowed.has(target)) target = 'status';
  return target;
}

function noteGuiLastView(viewId) {
  if (!viewId || typeof viewId !== 'string') return;
  if (guiPrefs.lastView === viewId) return;
  guiPrefs.lastView = viewId;
  saveGuiPrefs(guiPrefs);
}

function _guiOrderedTabDefs() {
  const byId = new Map(GUI_TAB_DEFS.map(d => [d.id, d]));
  const order = Array.isArray(guiPrefs.tabOrder) ? guiPrefs.tabOrder : [];
  const result = [];
  for (const id of order) { if (byId.has(id)) { result.push(byId.get(id)); byId.delete(id); } }
  for (const def of GUI_TAB_DEFS) { if (byId.has(def.id)) result.push(def); }
  return result;
}

function openGuiSettings() {
  renderGuiSettingsModal();
  document.getElementById('gui-settings-modal')?.classList.remove('hidden');
}
function closeGuiSettings() {
  document.getElementById('gui-settings-modal')?.classList.add('hidden');
}

function _initGuiSettingsModal() {
  const modal = document.getElementById('gui-settings-modal');
  if (!modal) return;
  modal.addEventListener('click', (e) => { if (e.target === modal) closeGuiSettings(); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !modal.classList.contains('hidden')) closeGuiSettings();
  });
}

function renderGuiSettingsModal() {
  const theme = document.getElementById('gui-pref-theme');
  const scale = document.getElementById('gui-pref-scale');
  const density = document.getElementById('gui-pref-density');
  const motion = document.getElementById('gui-pref-reduce-motion');
  const sidebar = document.getElementById('gui-pref-sidebar-mode');
  const remember = document.getElementById('gui-pref-remember-last-view');
  if (theme) theme.value = guiPrefs.theme;
  if (scale) scale.value = String(guiPrefs.uiScale);
  if (density) density.value = guiPrefs.density;
  if (motion) motion.checked = !!guiPrefs.reduceMotion;
  if (sidebar) sidebar.value = guiPrefs.sidebarDefaultMode;
  if (remember) remember.checked = !!guiPrefs.rememberLastView;
  _initGuiAccentCustomInputs();
  _renderGuiAccentSwatches();
  _renderGuiStartViewSelect();
  _renderGuiTabOrderList();
}

function _renderGuiAccentSwatches() {
  const accent = guiPrefs.accent;
  const customHex = _normalizeHexColor(accent);
  const isPreset = !!GUI_ACCENTS[accent];

  document.querySelectorAll('.gui-accent-swatch').forEach(btn => {
    const active = btn.dataset.accent === accent;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
  });

  const colorInput = document.getElementById('gui-pref-accent-color');
  const hexInput = document.getElementById('gui-pref-accent-hex');
  const resolvedHex = isPreset
    ? (GUI_ACCENTS[accent]?.accent || '#f5c518')
    : (customHex || '#f5c518');

  if (colorInput && colorInput.value.toLowerCase() !== resolvedHex) {
    colorInput.value = resolvedHex;
  }
  if (hexInput) {
    const active = document.activeElement === hexInput;
    // Don't fight the user while typing; only normalize when not focused.
    if (!active && hexInput.value.trim().toLowerCase() !== resolvedHex) {
      hexInput.value = resolvedHex;
    }
  }
}

function _initGuiAccentCustomInputs() {
  const colorInput = document.getElementById('gui-pref-accent-color');
  const hexInput = document.getElementById('gui-pref-accent-hex');
  if (colorInput && !colorInput.dataset.bound) {
    colorInput.dataset.bound = '1';
    colorInput.addEventListener('input', (e) => {
      const hex = _normalizeHexColor(e.target.value);
      if (hex) setGuiPref('accent', hex);
    });
  }
  if (hexInput && !hexInput.dataset.bound) {
    hexInput.dataset.bound = '1';
    const commit = () => {
      const raw = hexInput.value.trim();
      const hex = _normalizeHexColor(raw) || _normalizeHexColor('#' + raw);
      if (hex) {
        setGuiPref('accent', hex);
      } else {
        // Restore current value on invalid input.
        _renderGuiAccentSwatches();
      }
    };
    hexInput.addEventListener('change', commit);
    hexInput.addEventListener('blur', commit);
    hexInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        commit();
        hexInput.blur();
      }
    });
  }
}

function _renderGuiStartViewSelect() {
  const sel = document.getElementById('gui-pref-start-view');
  if (!sel) return;
  const current = guiPrefs.startView || 'status';
  sel.innerHTML = '';
  for (const def of _guiOrderedTabDefs()) {
    if (guiPrefs.hiddenTabs.includes(def.id)) continue;
    const opt = document.createElement('option');
    opt.value = def.id;
    opt.textContent = _guiTabLabel(def);
    if (def.id === current) opt.selected = true;
    sel.appendChild(opt);
  }
  if (!sel.value) {
    sel.innerHTML = '<option value="status">Status</option>';
    sel.value = 'status';
  }
}

function _renderGuiTabOrderList() {
  const list = document.getElementById('gui-tab-order-list');
  if (!list) return;
  list.innerHTML = '';
  for (const def of _guiOrderedTabDefs()) {
    const row = document.createElement('div');
    row.className = 'gui-tab-order-item';
    row.dataset.view = def.id;
    row.draggable = !GUI_PROTECTED_TABS.includes(def.id) || true; // allow reorder even for protected, but not hide
    row.draggable = true;

    const handle = document.createElement('span');
    handle.className = 'gui-tab-drag-handle';
    handle.textContent = '⠿';
    handle.title = 'Drag to reorder';

    const label = document.createElement('span');
    label.className = 'gui-tab-order-label';
    const icon = document.createElement('span');
    icon.className = 'gui-tab-icon';
    icon.innerHTML = GUI_TAB_ICON_SVGS[def.id] || '';
    const text = document.createElement('span');
    text.textContent = _guiTabLabel(def);
    label.append(icon, text);

    const hiddenWrap = document.createElement('label');
    hiddenWrap.className = 'gui-tab-hide-toggle';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !guiPrefs.hiddenTabs.includes(def.id);
    cb.disabled = GUI_PROTECTED_TABS.includes(def.id);
    cb.addEventListener('change', () => setGuiTabVisible(def.id, cb.checked));
    const cbText = document.createElement('span');
    cbText.textContent = GUI_PROTECTED_TABS.includes(def.id) ? (I18N?.t?.('guiSettings.required') || 'Required') : (I18N?.t?.('guiSettings.visible') || 'Visible');
    hiddenWrap.append(cb, cbText);

    row.append(handle, label, hiddenWrap);
    _wireGuiTabDragRow(row);
    list.appendChild(row);
  }
}

function setGuiPref(key, value) {
  guiPrefs[key] = value;
  saveGuiPrefs(guiPrefs);
  applyGuiPrefs(guiPrefs);
  if (key === 'sidebarDefaultMode' && typeof _initSidebarMode === 'function') _initSidebarMode();
  if (key === 'theme' && typeof _updateThemeLabel === 'function') _updateThemeLabel(resolveGuiTheme(guiPrefs));
  if (key === 'theme' && typeof _retargetPluginFrames === 'function') _retargetPluginFrames(resolveGuiTheme(guiPrefs));
  if (key === 'hiddenTabs' || key === 'tabOrder' || key === 'startView') {
    applyGuiTabLayout();
  }
  renderGuiSettingsModal();
}

function setGuiTabVisible(viewId, visible) {
  if (GUI_PROTECTED_TABS.includes(viewId)) return;
  const hidden = new Set(guiPrefs.hiddenTabs || []);
  if (visible) hidden.delete(viewId); else hidden.add(viewId);
  guiPrefs.hiddenTabs = [...hidden];
  // if start/last view became hidden, fall back
  if (guiPrefs.hiddenTabs.includes(guiPrefs.startView)) guiPrefs.startView = 'status';
  if (guiPrefs.hiddenTabs.includes(guiPrefs.lastView)) guiPrefs.lastView = 'status';
  saveGuiPrefs(guiPrefs);
  applyGuiTabLayout();
  renderGuiSettingsModal();
}

function resetGuiSettingsToDefaults() {
  resetGuiPrefs();
  if (typeof _initSidebarMode === 'function') _initSidebarMode();
  if (typeof _updateThemeLabel === 'function') _updateThemeLabel(resolveGuiTheme(guiPrefs));
  applyGuiTabLayout();
  renderGuiSettingsModal();
  if (typeof showToast === 'function') showToast(I18N?.t?.('guiSettings.resetDone') || 'GUI settings reset.', 'success');
}

function exportGuiSettingsFile() {
  const content = exportGuiPrefs();
  const filename = 'tiktok2mc-gui-settings.json';

  if (typeof pywebview !== 'undefined' && pywebview.api && pywebview.api.download_file) {
    pywebview.api.download_file(content, filename).then(path => {
      if (path && !path.startsWith('error:') && path !== 'cancelled') {
        showToast((I18N?.t?.('guiSettings.exportedPath') || 'GUI settings exported to {path}').replace('{path}', path), 'success');
      } else if (path && path.startsWith('error:')) {
        showToast(I18N?.t?.('guiSettings.exportFailed') || 'Export failed.', 'error');
      }
    }).catch(() => {
      showToast(I18N?.t?.('guiSettings.exportFailed') || 'Export failed.', 'error');
    });
    return;
  }

  const blob = new Blob([content], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function importGuiSettingsFile() {
  document.getElementById('gui-settings-import-file')?.click();
}
function handleGuiSettingsImportFile(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    try {
      importGuiPrefs(String(reader.result || ''));
      if (typeof _initSidebarMode === 'function') _initSidebarMode();
      if (typeof _updateThemeLabel === 'function') _updateThemeLabel(resolveGuiTheme(guiPrefs));
      applyGuiTabLayout();
      renderGuiSettingsModal();
      if (typeof showToast === 'function') showToast(I18N?.t?.('guiSettings.importDone') || 'GUI settings imported.', 'success');
    } catch (e) {
      if (typeof showToast === 'function') showToast((I18N?.t?.('guiSettings.importFailed') || 'Import failed: ') + e.message, 'error');
    }
  };
  reader.readAsText(file);
  event.target.value = '';
}

/* ---------- Tab order / visibility ---------- */
let _guiTabDragId = null;

function applyGuiTabLayout() {
  const nav = document.querySelector('.sidebar-nav');
  if (!nav) return;
  const items = Array.from(nav.querySelectorAll('.nav-item[data-view]'));
  const byId = new Map(items.map(el => [el.dataset.view, el]));
  const ordered = _guiOrderedTabDefs();
  for (const def of ordered) {
    const el = byId.get(def.id);
    if (el) nav.appendChild(el);
  }
  for (const [id, el] of byId) {
    const hidden = guiPrefs.hiddenTabs.includes(id) && !GUI_PROTECTED_TABS.includes(id);
    el.classList.toggle('nav-item-hidden-pref', hidden);
    el.style.display = hidden ? 'none' : '';
  }
  // If active view is hidden, switch to start/status
  const active = document.querySelector('.nav-item.active[data-view]')?.dataset?.view;
  if (active && guiPrefs.hiddenTabs.includes(active) && !GUI_PROTECTED_TABS.includes(active)) {
    const fallback = (!guiPrefs.hiddenTabs.includes(guiPrefs.startView) && guiPrefs.startView) || 'status';
    if (typeof switchViewNow === 'function') switchViewNow(fallback);
  }
}

function _wireGuiTabDragRow(row) {
  row.addEventListener('dragstart', (e) => {
    _guiTabDragId = row.dataset.view;
    row.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
  });
  row.addEventListener('dragend', () => { row.classList.remove('dragging'); _guiTabDragId = null; });
  row.addEventListener('dragover', (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; row.classList.add('drag-over'); });
  row.addEventListener('dragleave', () => row.classList.remove('drag-over'));
  row.addEventListener('drop', (e) => {
    e.preventDefault();
    row.classList.remove('drag-over');
    const from = _guiTabDragId;
    const to = row.dataset.view;
    if (!from || !to || from === to) return;
    const order = _guiOrderedTabDefs().map(d => d.id);
    const fromIdx = order.indexOf(from);
    const toIdx = order.indexOf(to);
    if (fromIdx < 0 || toIdx < 0) return;
    order.splice(fromIdx, 1);
    order.splice(toIdx, 0, from);
    guiPrefs.tabOrder = order;
    saveGuiPrefs(guiPrefs);
    applyGuiTabLayout();
    renderGuiSettingsModal();
  });
}

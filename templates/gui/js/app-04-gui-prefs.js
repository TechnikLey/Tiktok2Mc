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

/** Clamp/normalize a raw prefs object against defaults. */
function normalizeGuiPrefs(raw) {
  const d = _guiPrefsDefaults();
  const p = (raw && typeof raw === 'object') ? raw : {};
  const out = Object.assign(d, p);
  out.version = 1;
  out.theme = ['system', 'dark', 'light'].includes(p.theme) ? p.theme : d.theme;
  out.accent = GUI_ACCENTS[p.accent] ? p.accent : d.accent;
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
  let raw = null;
  try {
    raw = JSON.parse(localStorage.getItem(GUI_PREFS_KEY) || 'null');
  } catch (_) { raw = null; }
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
  return effective;
}

/** Apply accent CSS variables for both dark/light palettes. */
function applyGuiAccent(prefs) {
  const p = prefs || guiPrefs;
  const a = GUI_ACCENTS[p.accent] || GUI_ACCENTS.gold;
  _syncAccentStyleTag(a);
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

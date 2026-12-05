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
  dashboardCardOrder: [],    // [cardId]
  hiddenDashboardCards: [],  // [cardId]
});

const GUI_ACCENTS = Object.freeze({
  gold:   { accent: '#f5c518', hover: '#e6b800', subtle: 'rgba(245,197,24,0.08)',  darkAccent: '#d4a017', darkHover: '#b88a0e', darkSubtle: 'rgba(212,160,23,0.10)' },
  blue:   { accent: '#58a6ff', hover: '#79b8ff', subtle: 'rgba(88,166,255,0.10)', darkAccent: '#3b8eea', darkHover: '#2f7ed6', darkSubtle: 'rgba(59,142,234,0.10)' },
  green:  { accent: '#3fb950', hover: '#56d364', subtle: 'rgba(63,185,80,0.10)',  darkAccent: '#2ea043', darkHover: '#2c974b', darkSubtle: 'rgba(46,160,67,0.10)' },
  violet: { accent: '#bc8cff', hover: '#d2a8ff', subtle: 'rgba(188,140,255,0.10)',darkAccent: '#a371f7', darkHover: '#8957e5', darkSubtle: 'rgba(163,113,247,0.10)' },
  red:    { accent: '#f85149', hover: '#ff7b72', subtle: 'rgba(248,81,73,0.10)',  darkAccent: '#da3633', darkHover: '#c93c37', darkSubtle: 'rgba(218,54,51,0.10)' },
});

const GUI_PROTECTED_TABS = Object.freeze(['status', 'settings']);

const GUI_DASHBOARD_CARDS = Object.freeze([
  { id: 'server',    labelKey: 'status.server' },
  { id: 'plugins',   labelKey: 'status.pluginsActive' },
  { id: 'config',    labelKey: 'status.configuration' },
  { id: 'uptime',    labelKey: 'status.uptime' },
  { id: 'tiktok',    labelKey: 'status.tiktokStream' },
  { id: 'liveStats', labelKey: 'status.liveStats' },
]);
const GUI_PROTECTED_DASHBOARD_CARDS = Object.freeze(['server']);

let guiPrefs = loadGuiPrefs();

/** Return a deep-cloned copy of default GUI prefs. */
function _guiPrefsDefaults() {
  return JSON.parse(JSON.stringify(GUI_PREFS_DEFAULTS));
}

/** Clamp/normalize a raw prefs object against defaults. */
function normalizeGuiPrefs(raw) {
  const d = _guiPrefsDefaults();
  const p = (raw && typeof raw === 'object') ? raw : {};
  const out = Object.assign({}, d, p);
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
  const dashIds = GUI_DASHBOARD_CARDS.map(c => c.id);
  out.dashboardCardOrder = Array.isArray(p.dashboardCardOrder) ? [...new Set(p.dashboardCardOrder.filter(x => dashIds.includes(x)))] : [];
  for (const id of dashIds) if (!out.dashboardCardOrder.includes(id)) out.dashboardCardOrder.push(id);
  out.hiddenDashboardCards = Array.isArray(p.hiddenDashboardCards) ? [...new Set(p.hiddenDashboardCards.filter(x => dashIds.includes(x) && !GUI_PROTECTED_DASHBOARD_CARDS.includes(x)))] : [];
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
  if (typeof applyDashboardCardLayout === 'function') applyDashboardCardLayout();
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

/* ---------- GUI Settings modal / UI ---------- */

const GUI_TAB_DEFS = [
  { id: 'status',      icon: '📊', labelKey: 'nav.status' },
  { id: 'revenue',     icon: '💰', labelKey: 'nav.revenue' },
  { id: 'sessions',    icon: '📈', labelKey: 'nav.sessions' },
  { id: 'log',         icon: '📋', labelKey: 'nav.log' },
  { id: 'settings',    icon: '⚙️', labelKey: 'nav.settings' },
  { id: 'servers',     icon: '🖥️', labelKey: 'nav.servers' },
  { id: 'console',     icon: '💻', labelKey: 'nav.console' },
  { id: 'triggers',    icon: '⚡', labelKey: 'nav.triggers' },
  { id: 'actions',     icon: '📝', labelKey: 'nav.actions' },
  { id: 'reactions',   icon: '⚡', labelKey: 'nav.reactions' },
  { id: 'commands',    icon: '💬', labelKey: 'nav.commands' },
  { id: 'chatbot',     icon: '🤖', labelKey: 'nav.chatbot' },
  { id: 'plugins',     icon: '🔌', labelKey: 'nav.plugins' },
  { id: 'hooks',       icon: '🪝', labelKey: 'nav.hooks' },
  { id: 'builtins',    icon: '🧩', labelKey: 'nav.builtins' },
  { id: 'overlays',    icon: '📺', labelKey: 'nav.overlays' },
  { id: 'backups',     icon: '💾', labelKey: 'nav.backups' },
  { id: 'updates',     icon: '🔄', labelKey: 'nav.updates' },
  { id: 'diagnostics', icon: '🔍', labelKey: 'nav.diagnostics' },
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
  _renderGuiAccentSwatches();
  _renderGuiStartViewSelect();
  _renderGuiDashboardCardList();
  _renderGuiTabOrderList();
}

function _renderGuiAccentSwatches() {
  document.querySelectorAll('.gui-accent-swatch').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.accent === guiPrefs.accent);
    btn.setAttribute('aria-pressed', String(btn.dataset.accent === guiPrefs.accent));
  });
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
    opt.textContent = `${def.icon} ${_guiTabLabel(def)}`;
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
    label.textContent = `${def.icon} ${_guiTabLabel(def)}`;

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

function _guiDashboardCardLabel(def) {
  return I18N?.t?.(def.labelKey) || def.id;
}
function _renderGuiDashboardCardList() {
  const list = document.getElementById('gui-dashboard-card-list');
  if (!list) return;
  list.innerHTML = '';
  const order = _dashboardCardOrder();
  const byId = new Map(GUI_DASHBOARD_CARDS.map(c => [c.id, c]));
  for (const id of order) {
    const def = byId.get(id);
    if (!def) continue;
    const row = document.createElement('div');
    row.className = 'gui-tab-order-item';
    row.dataset.card = def.id;
    row.draggable = true;
    const handle = document.createElement('span');
    handle.className = 'gui-tab-drag-handle';
    handle.textContent = '⋮⋮';
    const label = document.createElement('span');
    label.className = 'gui-tab-order-label';
    label.textContent = _guiDashboardCardLabel(def);
    const wrap = document.createElement('label');
    wrap.className = 'gui-tab-hide-toggle';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = _dashboardCardVisible(def.id);
    cb.disabled = GUI_PROTECTED_DASHBOARD_CARDS.includes(def.id);
    cb.addEventListener('change', () => setGuiDashboardCardVisible(def.id, cb.checked));
    const txt = document.createElement('span');
    txt.textContent = GUI_PROTECTED_DASHBOARD_CARDS.includes(def.id) ? (I18N?.t?.('guiSettings.required') || 'Required') : (I18N?.t?.('guiSettings.visible') || 'Visible');
    wrap.append(cb, txt);
    row.append(handle, label, wrap);
    _wireGuiDashboardDragRow(row);
    list.appendChild(row);
  }
}
let _guiDashDragId = null;
function _wireGuiDashboardDragRow(row) {
  row.addEventListener('dragstart', (e) => { _guiDashDragId = row.dataset.card; row.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; });
  row.addEventListener('dragend', () => { row.classList.remove('dragging'); _guiDashDragId = null; });
  row.addEventListener('dragover', (e) => { e.preventDefault(); row.classList.add('drag-over'); });
  row.addEventListener('dragleave', () => row.classList.remove('drag-over'));
  row.addEventListener('drop', (e) => {
    e.preventDefault(); row.classList.remove('drag-over');
    const from = _guiDashDragId; const to = row.dataset.card;
    if (!from || !to || from === to) return;
    const order = _dashboardCardOrder();
    const fromIdx = order.indexOf(from); const toIdx = order.indexOf(to);
    if (fromIdx < 0 || toIdx < 0) return;
    order.splice(fromIdx, 1); order.splice(toIdx, 0, from);
    guiPrefs.dashboardCardOrder = order;
    saveGuiPrefs(guiPrefs); applyDashboardCardLayout(); _renderGuiDashboardCardList();
  });
}
function setGuiDashboardCardVisible(id, visible) {
  if (GUI_PROTECTED_DASHBOARD_CARDS.includes(id)) return;
  const hidden = new Set(guiPrefs.hiddenDashboardCards || []);
  if (visible) hidden.delete(id); else hidden.add(id);
  guiPrefs.hiddenDashboardCards = [...hidden];
  saveGuiPrefs(guiPrefs);
  applyDashboardCardLayout();
  _renderGuiDashboardCardList();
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
  const blob = new Blob([exportGuiPrefs()], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'tiktok2mc-gui-settings.json';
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

/**
 * @file Viewer-session list, analytics details, all-time leaderboards and report download.
 *
 *
 * Part of the split dashboard controller; load order is defined by index.html.
 */
/* ─── Sessions ─── */
let _sessionsData = {
  total: 0,
  sessions: [],
  total_gifts: 0,
  total_gift_events: 0,
  total_gift_units: 0,
  total_gift_diamonds: 0,
  total_gift_value_usd: 0,
  total_unique_gifters: 0,
  total_unique_viewers: 0,
  total_likes: 0,
  total_likes_raw: 0,
  total_likes_counted: 0,
  total_follows: 0,
  total_comments: 0,
  total_shares: 0,
  total_joins: 0,
};
let _sessionsLeaderboard = {};
let _sessionsLeaderboardTab = 'gifters';
let _sessionsDetail = null;
const _SESSIONS_VIEWERS_PER_PAGE = 50;
let _sessionsDetailId = null;
let _sessionsDetailPage = 0;
let _sessionsDetailViewersTotal = 0;
let _sessionsDetailViewers = [];
let _sessionsViewersRequest = 0;

/** Return a whole number as a display string, tolerating missing values. */
function _sessionNumber(value) {
  return String(Math.trunc(Number(value) || 0));
}

/** Return the most useful display name for a viewer, gift or top entry. */
function _sessionEntryName(entry) {
  if (!entry) return '—';
  return String(
    entry.display_name ||
    entry.name ||
    entry.username ||
    entry.entry_key ||
    entry.user_key ||
    entry.gift_name ||
    '—'
  );
}

/** Return the active dashboard locale for date formatting. */
function _sessionLocale() {
  return I18N.lang() === 'de' ? 'de-DE' : 'en-US';
}

/** Format a session timestamp as a readable date. */
function _sessionDate(value) {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return value || '—';
  return new Intl.DateTimeFormat(_sessionLocale(), { dateStyle: 'medium' }).format(date);
}

/** Format the start and end of a session as a compact time range. */
function _sessionTimeRange(start, end) {
  const startDate = new Date(start);
  if (!start || Number.isNaN(startDate.getTime())) return '';
  const fmt = new Intl.DateTimeFormat(_sessionLocale(), { hour: '2-digit', minute: '2-digit' });
  const startText = fmt.format(startDate);
  const endDate = new Date(end);
  if (!end || Number.isNaN(endDate.getTime())) return startText;
  return startText + ' – ' + fmt.format(endDate);
}

/** Return a small highlight card used by the overview and detail panel. */
function _sessionHighlightCard(tone, label, value, meta) {
  return '<div class="sessions-highlight sessions-highlight--' + tone + '">' +
    '<span class="sessions-highlight__label">' + escapeHtml(label) + '</span>' +
    '<span class="sessions-highlight__value">' + value + '</span>' +
    '<span class="sessions-highlight__meta">' + escapeHtml(meta) + '</span>' +
  '</div>';
}

/** Return a compact metric tile used below the highlights. */
function _sessionMetric(label, value) {
  return '<div class="sessions-metric">' +
    '<span class="sessions-metric__label">' + escapeHtml(label) + '</span>' +
    '<span class="sessions-metric__value">' + value + '</span>' +
  '</div>';
}

/** Return the shared empty state markup. */
function _sessionEmpty(titleKey, descKey) {
  return '<div class="empty-state sessions-empty">' +
    '<div class="empty-state__title">' + escapeHtml(I18N.t(titleKey)) + '</div>' +
    '<div class="empty-state__desc">' + escapeHtml(I18N.t(descKey)) + '</div>' +
  '</div>';
}

/** Return interaction chips for a session row. */
function _sessionInteractionChips(session) {
  const parts = [];
  const add = (labelKey, count) => {
    if (Number(count) > 0) {
      parts.push('<span class="sessions-interaction">' +
        _sessionNumber(count) + ' ' + escapeHtml(I18N.t(labelKey)) +
      '</span>');
    }
  };
  add('sessions.totalComments', session.comments);
  add('sessions.totalFollows', session.follows);
  add('sessions.totalShares', session.shares);
  add('sessions.totalJoins', session.joins);
  return parts.length ? parts.join('') : '<span class="text-muted">—</span>';
}

/** Fetch recorded stream sessions, render the view and refresh leaderboards. */
async function loadSessions() {
  try {
    const data = await fetchJSON('/sessions');
    _sessionsData = data && Array.isArray(data.sessions) ? data : { total: 0, sessions: [] };
    renderSessionsView();
  } catch (e) {
    log('Sessions load failed: ' + e.message, 'err');
    const wrap = document.getElementById('sessions-table-wrap');
    const summary = document.getElementById('sessions-summary');
    const highlights = document.getElementById('sessions-highlights');
    if (wrap) wrap.innerHTML = '<p class="text-muted">' + I18N.t('sessions.failedLoad') + '</p>';
    if (summary) summary.innerHTML = '';
    if (highlights) highlights.innerHTML = '';
    return;
  }
  await loadAnalyticsLeaderboard();
}

/** Format a duration in seconds as hours, minutes and seconds. */
function formatDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, '0');
  const ss = String(s).padStart(2, '0');
  return h > 0 ? h + 'h ' + mm + 'm ' + ss + 's' : (m > 0 ? m + 'm ' + ss + 's' : s + 's');
}

/** Render the four headline cards above the detailed metrics. */
function renderSessionsHighlights() {
  const el = document.getElementById('sessions-highlights');
  if (!el) return;
  const d = _sessionsData;
  const units = d.total_gift_units != null ? d.total_gift_units : d.total_gifts;
  el.innerHTML = [
    _sessionHighlightCard(
      'accent',
      I18N.t('sessions.total'),
      _sessionNumber(d.total),
      I18N.t('sessions.recordedStreams')
    ),
    _sessionHighlightCard(
      'success',
      I18N.t('sessions.highlightGiftValue'),
      formatCurrency(d.total_gift_value_usd),
      I18N.t('sessions.unitsShort', { count: _sessionNumber(units) })
    ),
    _sessionHighlightCard(
      'warning',
      I18N.t('sessions.highlightGiftUnits'),
      _sessionNumber(units),
      I18N.t('sessions.diamondsShort', { count: _sessionNumber(d.total_gift_diamonds) })
    ),
    _sessionHighlightCard(
      'info',
      I18N.t('sessions.highlightViewers'),
      _sessionNumber(d.total_unique_viewers),
      I18N.t('sessions.giftersShort', { count: _sessionNumber(d.total_unique_gifters) })
    ),
  ].join('');
}

/** Render the compact all-time engagement metrics. */
function renderSessionsSummary() {
  const el = document.getElementById('sessions-summary');
  if (!el) return;
  const d = _sessionsData;
  const countedLikes = d.total_likes_counted != null ? d.total_likes_counted : d.total_likes;
  el.innerHTML = [
    _sessionMetric(I18N.t('sessions.giftEvents'), _sessionNumber(d.total_gift_events)),
    _sessionMetric(I18N.t('sessions.giftDiamonds'), _sessionNumber(d.total_gift_diamonds)),
    _sessionMetric(I18N.t('sessions.uniqueGifters'), _sessionNumber(d.total_unique_gifters)),
    _sessionMetric(I18N.t('sessions.totalLikes'), _sessionNumber(countedLikes)),
    _sessionMetric(I18N.t('sessions.likesRaw'), _sessionNumber(d.total_likes_raw)),
    _sessionMetric(I18N.t('sessions.totalFollows'), _sessionNumber(d.total_follows)),
    _sessionMetric(I18N.t('sessions.totalComments'), _sessionNumber(d.total_comments)),
    _sessionMetric(I18N.t('sessions.totalShares'), _sessionNumber(d.total_shares)),
    _sessionMetric(I18N.t('sessions.totalJoins'), _sessionNumber(d.total_joins)),
  ].join('');
}

/** Render the session count chip next to the history heading. */
function renderSessionsCount() {
  const el = document.getElementById('sessions-count-badge');
  if (!el) return;
  el.textContent = I18N.t('sessions.countBadge', { count: _sessionNumber(_sessionsData.total) });
}

/** Render the session table, newest first, with a button per detail view. */
function renderSessionsTable() {
  const wrap = document.getElementById('sessions-table-wrap');
  if (!wrap) return;
  const sessions = _sessionsData.sessions || [];
  if (!sessions.length) {
    wrap.innerHTML = _sessionEmpty('sessions.noSessionsTitle', 'sessions.noSessionsDesc');
    return;
  }
  // The API already returns newest-first; sort defensively as a safeguard
  // against out-of-order responses.
  const ordered = [...sessions].sort((a, b) => String(b.start || '').localeCompare(String(a.start || '')));
  const rows = ordered.map(s => {
    const sessionId = s.session_id || '';
    const units = s.gift_units != null ? s.gift_units : s.gifts;
    const events = s.gift_events != null ? s.gift_events : units;
    const countedLikes = s.likes_counted != null ? s.likes_counted : s.likes;
    const rawLikes = s.likes_raw != null ? s.likes_raw : countedLikes;
    const detailsCell = sessionId
      ? '<button class="btn btn--secondary btn--sm sessions-detail-btn" data-session-id="' + escapeHtml(sessionId) +
        '" onclick="showSessionDetail(this.dataset.sessionId)" data-i18n="sessions.details">' +
        escapeHtml(I18N.t('sessions.details')) + '</button>'
      : '<span class="text-muted">—</span>';
    return '<tr>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colSession')) + '">' +
        '<div class="sessions-session-cell">' +
          '<span class="sessions-session-date">' + escapeHtml(_sessionDate(s.start)) + '</span>' +
          '<span class="sessions-session-time">' + escapeHtml(_sessionTimeRange(s.start, s.end)) + '</span>' +
        '</div>' +
      '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colDuration')) + '">' + formatDuration(s.duration_seconds) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colValue')) + '"><span class="sessions-value">' + formatCurrency(s.gift_value_usd) + '</span></td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colGiftUnits')) + '">' +
        '<div class="sessions-stacked"><span>' + _sessionNumber(units) + '</span>' +
        '<span class="sessions-subvalue">' + I18N.t('sessions.eventsShort', { count: _sessionNumber(events) }) + '</span></div>' +
      '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colUniqueViewers')) + '">' + _sessionNumber(s.unique_viewers) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colLikes')) + '">' +
        '<div class="sessions-stacked"><span>' + _sessionNumber(countedLikes) + '</span>' +
        '<span class="sessions-subvalue">' + I18N.t('sessions.rawShort', { count: _sessionNumber(rawLikes) }) + '</span></div>' +
      '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colInteractions')) + '">' +
        '<div class="sessions-interactions">' + _sessionInteractionChips(s) + '</div>' +
      '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colDetails')) + '">' + detailsCell + '</td>' +
    '</tr>';
  }).join('');
  wrap.innerHTML = '<table class="plugin-table sessions-table"><thead><tr>' +
    '<th>' + I18N.t('sessions.colSession') + '</th>' +
    '<th>' + I18N.t('sessions.colDuration') + '</th>' +
    '<th>' + I18N.t('sessions.colValue') + '</th>' +
    '<th>' + I18N.t('sessions.colGiftUnits') + '</th>' +
    '<th>' + I18N.t('sessions.colUniqueViewers') + '</th>' +
    '<th>' + I18N.t('sessions.colLikes') + '</th>' +
    '<th>' + I18N.t('sessions.colInteractions') + '</th>' +
    '<th>' + I18N.t('sessions.colDetails') + '</th>' +
    '</tr></thead><tbody>' + rows + '</tbody></table>';
}

/** Render the loaded sessions. */
function renderSessionsView() {
  renderSessionsHighlights();
  renderSessionsSummary();
  renderSessionsCount();
  renderSessionsTable();
}

/** Return the leaderboard groups for each tab. */
function _sessionLeaderboardGroups() {
  return {
    gifters: [
      { key: 'top_gifters_value', title: 'sessions.topGiftersValue', format: entry => formatCurrency(entry.value) },
      { key: 'top_gifters_units', title: 'sessions.topGiftersUnits', format: entry => _sessionNumber(entry.units) },
    ],
    engagement: [
      { key: 'top_likers', title: 'sessions.topLikers', format: entry => _sessionNumber(entry.value) },
      { key: 'top_commenters', title: 'sessions.topCommenters', format: entry => _sessionNumber(entry.value) },
    ],
    gifts: [
      { key: 'top_gifts_units', title: 'sessions.topGiftsUnits', format: entry => _sessionNumber(entry.units) },
      { key: 'top_gifts_value', title: 'sessions.topGiftsValue', format: entry => formatCurrency(entry.value) },
    ],
  };
}

/** Switch the visible all-time leaderboard tab. */
function setSessionLeaderboardTab(tab) {
  _sessionsLeaderboardTab = tab;
  renderSessionsLeaderboard();
}

/** Render one ranked list with relative value bars. */
function _renderRankedEntries(entries, formatter) {
  if (!Array.isArray(entries) || !entries.length) {
    return '<p class="sessions-empty-line text-muted">' + escapeHtml(I18N.t('sessions.noEntries')) + '</p>';
  }
  const max = Math.max(...entries.map(entry => Number(entry.value) || 0), 1);
  const rows = entries.map((entry, index) => {
    const value = Number(entry.value) || 0;
    const width = Math.max(4, Math.round((value / max) * 100));
    return '<div class="sessions-rank-row">' +
      '<span class="sessions-rank-badge">' + (index + 1) + '</span>' +
      '<div class="sessions-rank-main">' +
        '<span class="sessions-rank-name">' + escapeHtml(_sessionEntryName(entry)) + '</span>' +
        '<span class="sessions-rank-bar"><span class="sessions-rank-bar__fill" style="width:' + width + '%"></span></span>' +
      '</div>' +
      '<span class="sessions-rank-value">' + formatter(entry) + '</span>' +
    '</div>';
  }).join('');
  return '<div class="sessions-rank">' + rows + '</div>';
}

/** Render the all-time leaderboards for the active tab. */
function renderSessionsLeaderboard() {
  const el = document.getElementById('sessions-leaderboard');
  if (!el) return;
  const tabs = _sessionLeaderboardGroups();
  const groups = tabs[_sessionsLeaderboardTab] || tabs.gifters;
  const hasAny = groups.some(group =>
    Array.isArray(_sessionsLeaderboard[group.key]) && _sessionsLeaderboard[group.key].length
  );
  if (!hasAny) {
    el.innerHTML = _sessionEmpty('sessions.noLeaderboardTitle', 'sessions.noLeaderboardDesc');
  } else {
    el.innerHTML = '<div class="sessions-top-grid sessions-top-grid--leaderboard">' + groups.map(group =>
      '<div class="sessions-top-block">' +
        '<h4>' + escapeHtml(I18N.t(group.title)) + '</h4>' +
        _renderRankedEntries(_sessionsLeaderboard[group.key], group.format) +
      '</div>'
    ).join('') + '</div>';
  }
  document.querySelectorAll('[data-sessions-tab]').forEach(btn => {
    btn.classList.toggle('is-active', btn.dataset.sessionsTab === _sessionsLeaderboardTab);
  });
}

/** Fetch and render the all-time leaderboards. */
async function loadAnalyticsLeaderboard() {
  const el = document.getElementById('sessions-leaderboard');
  if (!el) return;
  try {
    const data = await fetchJSON('/analytics/leaderboard');
    _sessionsLeaderboard = data && typeof data === 'object' ? data : {};
    renderSessionsLeaderboard();
  } catch (e) {
    log('Analytics leaderboard load failed: ' + e.message, 'err');
    el.innerHTML = '<p class="text-muted">' + escapeHtml(I18N.t('sessions.leaderboardFailed')) + '</p>';
  }
}

/** Return the number of viewer pages for the currently open session. */
function _sessionViewerPages() {
  return Math.max(1, Math.ceil(_sessionsDetailViewersTotal / _SESSIONS_VIEWERS_PER_PAGE));
}

/** Load one page (50 viewers) of the open session's viewer detail. */
async function loadSessionViewersPage(page) {
  const sessionId = _sessionsDetailId;
  const container = document.getElementById('sessions-detail-viewers');
  if (!sessionId || !container) return;
  const pages = _sessionViewerPages();
  const target = Math.max(0, Math.min(Math.trunc(Number(page) || 0), pages - 1));
  const requestId = ++_sessionsViewersRequest;
  container.innerHTML = '<p class="text-muted">' + escapeHtml(I18N.t('sessions.loadingDetail')) + '</p>';
  try {
    const offset = target * _SESSIONS_VIEWERS_PER_PAGE;
    const data = await fetchJSON(
      '/sessions/' + encodeURIComponent(sessionId) + '/viewers?limit=' +
      _SESSIONS_VIEWERS_PER_PAGE + '&offset=' + offset
    );
    // Ignore stale responses when another session was opened or page changed.
    if (requestId !== _sessionsViewersRequest || _sessionsDetailId !== sessionId) return;
    _sessionsDetailViewers = data && Array.isArray(data.viewers) ? data.viewers : [];
    _sessionsDetailViewersTotal = Number(data && data.total) || _sessionsDetailViewers.length;
    _sessionsDetailPage = target;
    renderSessionViewersPage();
  } catch (e) {
    if (requestId !== _sessionsViewersRequest || _sessionsDetailId !== sessionId) return;
    log('Session viewers load failed: ' + e.message, 'err');
    container.innerHTML = '<p class="text-muted">' + escapeHtml(I18N.t('sessions.detailFailed')) + '</p>';
  }
}

/** Render the current viewer page plus its pagination controls. */
function renderSessionViewersPage() {
  const container = document.getElementById('sessions-detail-viewers');
  if (!container) return;
  const total = _sessionsDetailViewersTotal;
  const pages = _sessionViewerPages();
  const page = Math.min(_sessionsDetailPage, pages - 1);
  const start = total ? page * _SESSIONS_VIEWERS_PER_PAGE + 1 : 0;
  const end = Math.min((page + 1) * _SESSIONS_VIEWERS_PER_PAGE, total);
  let pager = '';
  if (total > 0) {
    const prevDisabled = page <= 0 ? ' disabled' : '';
    const nextDisabled = page >= pages - 1 ? ' disabled' : '';
    pager = '<div class="sessions-pager">' +
      '<span class="sessions-pager__info">' + escapeHtml(I18N.t('sessions.viewersShowing', {
        start: start, end: end, total: total
      })) + '</span>' +
      '<div class="sessions-pager__actions">' +
        '<button type="button" class="btn btn--secondary btn--sm" data-sessions-viewers-prev="1"' +
          prevDisabled + ' onclick="window.loadSessionViewersPage(' + (page - 1) + ')"' +
          ' data-i18n="sessions.prevPage">' + escapeHtml(I18N.t('sessions.prevPage')) + '</button>' +
        '<span class="sessions-pager__status">' + escapeHtml(I18N.t('sessions.pageOf', {
          page: page + 1, pages: pages
        })) + '</span>' +
        '<button type="button" class="btn btn--secondary btn--sm" data-sessions-viewers-next="1"' +
          nextDisabled + ' onclick="window.loadSessionViewersPage(' + (page + 1) + ')"' +
          ' data-i18n="sessions.nextPage">' + escapeHtml(I18N.t('sessions.nextPage')) + '</button>' +
      '</div>' +
    '</div>';
  }
  container.innerHTML = '<div class="sessions-table-card">' +
    _renderSessionViewers(_sessionsDetailViewers) + '</div>' + pager;
}

/** Open and load the detail panel for one session (viewers loaded on demand). */
async function showSessionDetail(sessionId) {
  if (!sessionId) return;
  const section = document.getElementById('sessions-detail-section');
  const el = document.getElementById('sessions-detail');
  if (!section || !el) return;
  section.hidden = false;
  _sessionsDetailId = sessionId;
  _sessionsDetailPage = 0;
  _sessionsDetailViewersTotal = 0;
  _sessionsDetailViewers = [];
  const requestId = ++_sessionsViewersRequest;
  el.innerHTML = '<p class="text-muted">' + escapeHtml(I18N.t('sessions.loadingDetail')) + '</p>';
  try {
    const data = await fetchJSON(
      '/sessions/' + encodeURIComponent(sessionId) + '?include_viewers=false'
    );
    if (requestId !== _sessionsViewersRequest || _sessionsDetailId !== sessionId) return;
    if (!data || typeof data !== 'object') throw new Error('invalid session detail');
    _sessionsDetail = data;
    renderSessionDetail(data);
    await loadSessionViewersPage(0);
  } catch (e) {
    if (requestId !== _sessionsViewersRequest || _sessionsDetailId !== sessionId) return;
    log('Session detail load failed: ' + e.message, 'err');
    el.innerHTML = '<p class="text-muted">' + escapeHtml(I18N.t('sessions.detailFailed')) + '</p>';
  }
}

/** Hide the session detail panel and discard its viewer pagination state. */
function closeSessionDetail() {
  const section = document.getElementById('sessions-detail-section');
  if (section) section.hidden = true;
  _sessionsDetail = null;
  _sessionsDetailId = null;
  _sessionsDetailPage = 0;
  _sessionsDetailViewersTotal = 0;
  _sessionsDetailViewers = [];
  _sessionsViewersRequest += 1;
}

/** Render the viewer detail table for one page of viewers (at most 50 rows). */
function _renderSessionViewers(viewers) {
  if (!Array.isArray(viewers) || !viewers.length) {
    return _sessionEmpty('sessions.noDetailTitle', 'sessions.noDetails');
  }
  const rows = viewers.map(viewer =>
    '<tr>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colViewer')) + '">' + escapeHtml(_sessionEntryName(viewer)) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colGiftUnits')) + '">' + _sessionNumber(viewer.gift_units) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colValue')) + '">' + formatCurrency(viewer.gift_value_usd) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colLikes')) + '">' +
        _sessionNumber(viewer.likes_counted) + ' <span class="sessions-subvalue">/ ' + _sessionNumber(viewer.likes_raw) + '</span></td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colComments')) + '">' + _sessionNumber(viewer.comments) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colFollows')) + '">' + _sessionNumber(viewer.follows) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colShares')) + '">' + _sessionNumber(viewer.shares) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colJoins')) + '">' + _sessionNumber(viewer.joins) + '</td>' +
    '</tr>'
  ).join('');
  return '<table class="plugin-table sessions-table sessions-table--compact"><thead><tr>' +
    '<th>' + I18N.t('sessions.colViewer') + '</th>' +
    '<th>' + I18N.t('sessions.colGiftUnits') + '</th>' +
    '<th>' + I18N.t('sessions.colValue') + '</th>' +
    '<th>' + I18N.t('sessions.colLikes') + '</th>' +
    '<th>' + I18N.t('sessions.colComments') + '</th>' +
    '<th>' + I18N.t('sessions.colFollows') + '</th>' +
    '<th>' + I18N.t('sessions.colShares') + '</th>' +
    '<th>' + I18N.t('sessions.colJoins') + '</th>' +
    '</tr></thead><tbody>' + rows + '</tbody></table>';
}

/** Render the per-gift detail table of one session. */
function _renderSessionGifts(gifts) {
  if (!Array.isArray(gifts) || !gifts.length) {
    return _sessionEmpty('sessions.noDetailTitle', 'sessions.noDetails');
  }
  const rows = gifts.map(gift =>
    '<tr>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colGift')) + '">' + escapeHtml(gift.gift_name || gift.gift_id || '—') + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colEvents')) + '">' + _sessionNumber(gift.events) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colGiftUnits')) + '">' + _sessionNumber(gift.units) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colDiamonds')) + '">' + _sessionNumber(gift.diamonds) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colValue')) + '">' + formatCurrency(gift.value_usd) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colUniqueGifters')) + '">' + _sessionNumber(gift.unique_gifters) + '</td>' +
      '<td data-label="' + escapeHtml(I18N.t('sessions.colLargestCombo')) + '">' + _sessionNumber(gift.largest_combo_units) + '</td>' +
    '</tr>'
  ).join('');
  return '<table class="plugin-table sessions-table sessions-table--compact"><thead><tr>' +
    '<th>' + I18N.t('sessions.colGift') + '</th>' +
    '<th>' + I18N.t('sessions.colEvents') + '</th>' +
    '<th>' + I18N.t('sessions.colGiftUnits') + '</th>' +
    '<th>' + I18N.t('sessions.colDiamonds') + '</th>' +
    '<th>' + I18N.t('sessions.colValue') + '</th>' +
    '<th>' + I18N.t('sessions.colUniqueGifters') + '</th>' +
    '<th>' + I18N.t('sessions.colLargestCombo') + '</th>' +
    '</tr></thead><tbody>' + rows + '</tbody></table>';
}

/** Return the top-list groups shown in the session detail panel. */
function _sessionDetailTopGroups() {
  return [
    { key: 'top_gifters_value', title: 'sessions.topGiftersValue', format: entry => formatCurrency(entry.value) },
    { key: 'top_gifters_units', title: 'sessions.topGiftersUnits', format: entry => _sessionNumber(entry.units) },
    { key: 'top_likers', title: 'sessions.topLikers', format: entry => _sessionNumber(entry.value) },
    { key: 'top_commenters', title: 'sessions.topCommenters', format: entry => _sessionNumber(entry.value) },
    { key: 'top_gifts_units', title: 'sessions.topGiftsUnits', format: entry => _sessionNumber(entry.units) },
    { key: 'top_gifts_value', title: 'sessions.topGiftsValue', format: entry => formatCurrency(entry.value) },
    { key: 'largest_gift', title: 'sessions.largestGift', format: entry => formatCurrency(entry.value) },
    { key: 'largest_combo', title: 'sessions.largestCombo', format: entry => _sessionNumber(entry.units) },
  ];
}

/** Render one session's totals, top lists, viewers and gift details. */
function renderSessionDetail(detail) {
  const el = document.getElementById('sessions-detail');
  if (!el) return;
  const units = detail.gift_units != null ? detail.gift_units : detail.gifts;
  const countedLikes = detail.likes_counted != null ? detail.likes_counted : detail.likes;
  const badges = [];
  if (detail.tiktok_user) {
    badges.push('<span class="chip chip--info">@' + escapeHtml(detail.tiktok_user) + '</span>');
  }
  if (detail.reconnect_count) {
    badges.push('<span class="chip chip--warning">' +
      escapeHtml(I18N.t('sessions.reconnectBadge', { count: _sessionNumber(detail.reconnect_count) })) + '</span>');
  }
  if (detail.end_reason) {
    badges.push('<span class="chip chip--neutral">' +
      escapeHtml(I18N.t('sessions.endedBadge', { reason: detail.end_reason })) + '</span>');
  }

  const highlights = [
    _sessionHighlightCard('success', I18N.t('sessions.highlightGiftValue'), formatCurrency(detail.gift_value_usd),
      I18N.t('sessions.eventsShort', { count: _sessionNumber(detail.gift_events) })),
    _sessionHighlightCard('warning', I18N.t('sessions.highlightGiftUnits'), _sessionNumber(units),
      I18N.t('sessions.diamondsShort', { count: _sessionNumber(detail.gift_diamonds) })),
    _sessionHighlightCard('info', I18N.t('sessions.highlightViewers'), _sessionNumber(detail.unique_viewers),
      I18N.t('sessions.giftersShort', { count: _sessionNumber(detail.unique_gifters) })),
    _sessionHighlightCard('accent', I18N.t('sessions.totalLikes'), _sessionNumber(countedLikes),
      I18N.t('sessions.rawShort', { count: _sessionNumber(detail.likes_raw) })),
  ].join('');

  const metrics = [
    _sessionMetric(I18N.t('sessions.giftEvents'), _sessionNumber(detail.gift_events)),
    _sessionMetric(I18N.t('sessions.giftDiamonds'), _sessionNumber(detail.gift_diamonds)),
    _sessionMetric(I18N.t('sessions.uniqueGifters'), _sessionNumber(detail.unique_gifters)),
    _sessionMetric(I18N.t('sessions.likesRaw'), _sessionNumber(detail.likes_raw)),
    _sessionMetric(I18N.t('sessions.totalFollows'), _sessionNumber(detail.follows)),
    _sessionMetric(I18N.t('sessions.totalComments'), _sessionNumber(detail.comments)),
    _sessionMetric(I18N.t('sessions.totalShares'), _sessionNumber(detail.shares)),
    _sessionMetric(I18N.t('sessions.totalJoins'), _sessionNumber(detail.joins)),
    _sessionMetric(I18N.t('sessions.reconnects'), _sessionNumber(detail.reconnect_count)),
  ].join('');

  const tops = detail.tops && typeof detail.tops === 'object' ? detail.tops : {};
  const topGroups = _sessionDetailTopGroups().filter(group =>
    Array.isArray(tops[group.key]) && tops[group.key].length
  );
  const topHtml = topGroups.length
    ? '<div class="sessions-top-grid sessions-top-grid--leaderboard">' + topGroups.map(group =>
        '<div class="sessions-top-block">' +
          '<h4>' + escapeHtml(I18N.t(group.title)) + '</h4>' +
          _renderRankedEntries(tops[group.key], group.format) +
        '</div>'
      ).join('') + '</div>'
    : '<p class="sessions-empty-line text-muted">' + escapeHtml(I18N.t('sessions.noEntries')) + '</p>';

  el.innerHTML =
    '<div class="sessions-detail-hero">' +
      '<div>' +
        '<h4>' + escapeHtml(_sessionDate(detail.start)) + '</h4>' +
        '<p class="sessions-detail-meta">' +
          escapeHtml(_sessionTimeRange(detail.start, detail.end) + ' · ' + formatDuration(detail.duration_seconds)) +
        '</p>' +
      '</div>' +
      (badges.length ? '<div class="sessions-badges">' + badges.join('') + '</div>' : '') +
    '</div>' +
    '<div class="sessions-highlight-grid sessions-highlight-grid--detail">' + highlights + '</div>' +
    '<div class="sessions-metric-grid">' + metrics + '</div>' +
    '<h4 class="sessions-subhead">' + escapeHtml(I18N.t('sessions.topLists')) + '</h4>' + topHtml +
    '<h4 class="sessions-subhead">' + escapeHtml(I18N.t('sessions.viewers')) + '</h4>' +
    '<div id="sessions-detail-viewers"><p class="text-muted">' +
      escapeHtml(I18N.t('sessions.loadingDetail')) + '</p></div>' +
    '<h4 class="sessions-subhead">' + escapeHtml(I18N.t('sessions.gifts')) + '</h4>' +
    '<div class="sessions-table-card">' + _renderSessionGifts(detail.gift_stats) + '</div>';
}

/** Download the Markdown session report through pywebview or a browser blob. */
async function downloadSessionsReport() {
  try {
    showToast(I18N.t('sessions.downloading'), 'info');
    const resp = await fetch(API + '/sessions/report', { headers: _withApiKey({}) });
    if (!resp.ok) await _throwResError(resp);
    const content = await resp.text();
    const filename = 'tiktok2mc-session-report-' + new Date().toISOString().slice(0, 10) + '.md';

    if (typeof pywebview !== 'undefined' && pywebview.api && pywebview.api.download_file) {
      const path = await pywebview.api.download_file(content, filename);
      if (path && !path.startsWith('error:')) {
        showToast(I18N.t('sessions.reportSaved', { path }), 'success');
      } else {
        showToast(I18N.t('sessions.downloadFailed'), 'error');
      }
      return;
    }

    const blob = new Blob([content], { type: 'text/markdown' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    showToast(I18N.t('sessions.reportSaved', { path: filename }), 'success');
  } catch (e) {
    showToast(e.message || I18N.t('sessions.downloadFailed'), 'error');
  }
}

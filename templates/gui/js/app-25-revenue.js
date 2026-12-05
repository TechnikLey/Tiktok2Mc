/**
 * @file Revenue dashboard: configuration, statistics, charts and table rendering.
 *
 *
 * Part of the split dashboard controller; load order is defined by index.html.
 */
/* ─── Revenue View ─── */

let _revenueData = { entries: [], file: {} };

/* Real TikTok payout model (community-estimated 2026 rates).
   Net = diamond value × $0.004 (creator cash-out). Gross = what the
   viewer actually spent: 2 coins become 1 diamond, coins cost ≈ $0.013
   on average, so gross = net × (2 × 0.013) / 0.005 ≈ net × 5.2 and the
   creator keeps ≈ 19 % of the viewer's spend. */
let REVENUE_NET_PER_DIAMOND_USD = 0.004;
const REVENUE_COINS_PER_DIAMOND = 2;
const REVENUE_USD_PER_COIN = 0.013;

/** Load the TikTok revenue settings used by the revenue view. */
async function loadRevenueConfig() {
  try {
    const data = await fetchJSON('/config');
    const rate = Number(data && data.config && data.config.tiktok && data.config.tiktok.diamond_value_usd);
    if (Number.isFinite(rate) && rate > 0) REVENUE_NET_PER_DIAMOND_USD = rate;
  } catch (e) {
    // keep default
  }
}

/** Round a monetary value to two decimal places. */
function _revenueRound2(value) {
  return Math.round(value * 100) / 100;
}

/** Return the creator's net share of gift revenue as a percentage. */
function _revenueNetSharePct() {
  return (
    (REVENUE_NET_PER_DIAMOND_USD /
      (REVENUE_COINS_PER_DIAMOND * REVENUE_USD_PER_COIN)) *
    100
  );
}

/** Convert a net USD amount to its gross value using the configured net share. */
function revenueGrossFromNet(netUsd) {
  const v = Number(netUsd) || 0;
  return _revenueRound2(
    (v * (REVENUE_COINS_PER_DIAMOND * REVENUE_USD_PER_COIN)) /
      REVENUE_NET_PER_DIAMOND_USD
  );
}

/** Enrich a revenue entry with gross values and derived display fields. */
function revenueEnrichEntry(e) {
  const net = Number(e && e.estimated_revenue_usd) || 0;
  const gross = revenueGrossFromNet(net);
  return {
    date: e && e.date,
    netUsd: _revenueRound2(net),
    grossUsd: gross,
    tiktokUsd: _revenueRound2(gross - net),
    giftCount: Math.max(0, Number(e && e.gift_count) || 0),
    diamonds: Math.max(0, Number(e && e.diamonds) || 0),
    uniqueGifters: Math.max(0, Number(e && e.unique_gifters) || 0),
  };
}

/** Fetch revenue entries and render the revenue view. */
async function loadRevenueView() {
  await loadRevenueConfig();
  refreshUsdToEurRate();
  try {
    const data = await fetchJSON('/revenue');
    _revenueData = data && Array.isArray(data.entries) ? data : { entries: [], file: {} };
    renderRevenueView();
  } catch (e) {
    log('Revenue load failed: ' + e.message, 'err');
    const chart = document.getElementById('revenue-chart');
    const wrap = document.getElementById('revenue-table-wrap');
    if (chart) chart.innerHTML = '<p class="text-muted">' + I18N.t('revenue.failedLoad') + '</p>';
    if (wrap) wrap.innerHTML = '';
  }
}

/** Format a date as an ISO calendar day (`YYYY-MM-DD`). */
function _revenueISODate(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

/** Set the revenue filter to the last `days` days and re-render. */
function revenueSetPeriod(days) {
  const from = document.getElementById('revenue-from');
  const to = document.getElementById('revenue-to');
  if (days > 0) {
    const end = new Date();
    const start = new Date();
    start.setDate(start.getDate() - (days - 1));
    from.value = _revenueISODate(start);
    to.value = _revenueISODate(end);
  } else {
    from.value = '';
    to.value = '';
  }
  document.querySelectorAll('.revenue-period').forEach(el => {
    el.classList.toggle('active', Number(el.dataset.days) === days);
  });
  revenueApplyFilters();
}

/** Clear the revenue date filters and show all entries. */
function revenueClearFilters() {
  document.getElementById('revenue-from').value = '';
  document.getElementById('revenue-to').value = '';
  document.querySelectorAll('.revenue-period').forEach(el => el.classList.remove('active'));
  revenueApplyFilters();
}

/** Apply the revenue date filters to the loaded entries. */
function revenueApplyFilters() {
  renderRevenueView();
}

/** Return revenue entries whose dates fall inside the inclusive ISO date range. */
function filterRevenueEntries(entries, from, to) {
  return (entries || []).filter(e => {
    if (from && e.date < from) return false;
    if (to && e.date > to) return false;
    return true;
  }).sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
}

/** Compute revenue totals, averages, best/worst days and week-over-week change. */
function computeRevenueStats(entries) {
  const values = (entries || []).map(e => Number(e.estimated_revenue_usd) || 0);
  const giftCounts = (entries || []).map(e => Math.max(0, Number(e.gift_count) || 0));
  const diamonds = (entries || []).map(e => Math.max(0, Number(e.diamonds) || 0));
  const uniqueGifters = (entries || []).map(e => Math.max(0, Number(e.unique_gifters) || 0));
  const count = values.length;
  if (!count) {
    return {
      count: 0,
      totalUsd: 0,
      totalGrossUsd: 0,
      tiktokUsd: 0,
      averageUsd: 0,
      averageGrossUsd: 0,
      netSharePct: _revenueNetSharePct(),
      best: null,
      worst: null,
      lastChangeUsd: null,
      last7Usd: 0,
      prev7Usd: 0,
      delta7Usd: 0,
      totalGifts: 0,
      totalDiamonds: 0,
      uniqueGiftersTotal: 0,
      averageGifts: 0,
      averageDiamonds: 0,
    };
  }
  let best = null;
  let worst = null;
  for (const e of entries) {
    if (!best || e.estimated_revenue_usd > best.value) best = { date: e.date, value: e.estimated_revenue_usd };
    if (!worst || e.estimated_revenue_usd < worst.value) worst = { date: e.date, value: e.estimated_revenue_usd };
  }
  const total = values.reduce((s, v) => s + v, 0);
  const totalGross = values.reduce((s, v) => s + revenueGrossFromNet(v), 0);
  const totalGifts = giftCounts.reduce((s, v) => s + v, 0);
  const totalDiamonds = diamonds.reduce((s, v) => s + v, 0);
  const uniqueGiftersTotal = uniqueGifters.reduce((s, v) => s + v, 0);
  const last = values[count - 1];
  const prev = values[count - 2];
  const last7 = values.slice(-7).reduce((s, v) => s + v, 0);
  const prev7 = values.slice(-14, -7).reduce((s, v) => s + v, 0);
  return {
    count,
    totalUsd: _revenueRound2(total),
    totalGrossUsd: _revenueRound2(totalGross),
    tiktokUsd: _revenueRound2(totalGross - total),
    averageUsd: _revenueRound2(total / count),
    averageGrossUsd: _revenueRound2(totalGross / count),
    netSharePct: _revenueNetSharePct(),
    best,
    worst,
    lastChangeUsd: count >= 2 ? _revenueRound2(last - prev) : null,
    last7Usd: _revenueRound2(last7),
    prev7Usd: _revenueRound2(prev7),
    delta7Usd: _revenueRound2(last7 - prev7),
    totalGifts,
    totalDiamonds,
    uniqueGiftersTotal,
    averageGifts: _revenueRound2(totalGifts / count),
    averageDiamonds: _revenueRound2(totalDiamonds / count),
  };
}

/** Format a USD amount with two decimals. */
function formatUSD(value) {
  const v = Number(value) || 0;
  const neg = v < 0;
  const abs = Math.abs(v);
  const parts = abs.toFixed(2).split('.');
  parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return (neg ? '-' : '') + '$' + parts.join('.');
}

/** Format an amount in EUR using German separators. */
function formatEUR(value) {
  const v = Number(value) || 0;
  const neg = v < 0;
  const [int, dec] = Math.abs(v).toFixed(2).split('.');
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return (neg ? '-' : '') + grouped + ',' + dec + ' €';
}

let USD_TO_EUR_RATE = 0.86; // 1 USD ≈ 0.86 EUR (default; refreshed at runtime)

/** Refresh the cached USD-to-EUR exchange rate, keeping the fallback on failure. */
async function refreshUsdToEurRate() {
  try {
    const res = await fetch('https://api.exchangerate.host/latest?base=USD&symbols=EUR');
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    const rate = Number(data && data.rates && data.rates.EUR);
    if (Number.isFinite(rate) && rate > 0) {
      USD_TO_EUR_RATE = rate;
      return rate;
    }
    throw new Error('invalid rate');
  } catch (e) {
    // keep default (today's value) on error
    return USD_TO_EUR_RATE;
  }
}

/** Format a value in the currency selected by the current GUI language. */
function formatCurrency(value) {
  const v = Number(value) || 0;
  if (I18N.lang() === 'de') {
    return formatEUR(v * USD_TO_EUR_RATE);
  }
  return formatUSD(v);
}

/** Format a signed currency delta with an explicit plus or minus. */
function formatCurrencyDelta(value) {
  if (value == null || Number.isNaN(Number(value))) return '—';
  const sign = value > 0 ? '+' : '';
  return sign + formatCurrency(value);
}

/**
 * Build one revenue highlight card.
 *
 * Args:
 *   label: Card caption (escaped).
 *   value: Pre-formatted value markup (trusted HTML, not escaped).
 *   meta: Optional pre-formatted caption line markup; empty string omits it.
 *   variant: Optional colour variant (``accent``/``info``/``warning``/``success``/``danger``).
 *   tone: Optional up/down tone; colours the meta line, or the value when no meta is given.
 *
 * Returns:
 *   HTML string for a single ``.revenue-highlight`` card.
 */
function _revenueHighlight(label, value, meta, variant, tone) {
  const variantClass = variant ? ' revenue-highlight--' + variant : '';
  const metaTone = tone ? ' revenue-highlight__meta--' + tone : '';
  const valueTone = !meta && tone ? ' revenue-highlight__value--' + tone : '';
  return (
    '<div class="revenue-highlight' + variantClass + '">' +
      '<span class="revenue-highlight__label">' + escapeHtml(label) + '</span>' +
      '<span class="revenue-highlight__value' + valueTone + '">' + value + '</span>' +
      (meta ? '<span class="revenue-highlight__meta' + metaTone + '">' + meta + '</span>' : '') +
    '</div>'
  );
}

/** Render the KPI highlights for the currently filtered entries. */
function renderRevenueSummary(entries) {
  const el = document.getElementById('revenue-summary');
  if (!el) return;
  const stats = computeRevenueStats(entries);
  const netPct = Math.round(stats.netSharePct || 0);
  const feePct = 100 - netPct;
  const bestMeta = stats.best ? escapeHtml(stats.best.date) : '';
  const worstMeta = stats.worst ? escapeHtml(stats.worst.date) : '';
  const deltaTone = stats.delta7Usd == null ? null : stats.delta7Usd >= 0 ? 'up' : 'down';

  el.innerHTML = [
    _revenueHighlight(
      I18N.t('revenue.net'),
      formatCurrency(stats.totalUsd),
      escapeHtml(I18N.t('revenue.netSub', { pct: netPct })),
      'accent'
    ),
    _revenueHighlight(
      I18N.t('revenue.gross'),
      formatCurrency(stats.totalGrossUsd),
      escapeHtml(I18N.t('revenue.grossSub')),
      'info'
    ),
    _revenueHighlight(
      I18N.t('revenue.tiktokShare'),
      formatCurrency(stats.tiktokUsd),
      '≈ ' + feePct + '%',
      'warning'
    ),
    _revenueHighlight(I18N.t('revenue.giftCount'), String(stats.totalGifts), I18N.t('revenue.averageGiftsPerDay') + ': ' + stats.averageGifts),
    _revenueHighlight(I18N.t('revenue.diamonds'), String(stats.totalDiamonds), I18N.t('revenue.averageDiamondsPerDay') + ': ' + stats.averageDiamonds),
    _revenueHighlight(I18N.t('revenue.uniqueGifters'), String(stats.uniqueGiftersTotal)),
    _revenueHighlight(I18N.t('revenue.daysWithRevenue'), String(stats.count)),
    _revenueHighlight(I18N.t('revenue.averagePerDay'), formatCurrency(stats.averageUsd)),
    _revenueHighlight(
      I18N.t('revenue.bestDay'),
      stats.best ? formatCurrency(stats.best.value) : '—',
      bestMeta,
      'success'
    ),
    _revenueHighlight(
      I18N.t('revenue.worstDay'),
      stats.worst ? formatCurrency(stats.worst.value) : '—',
      worstMeta,
      'danger'
    ),
    _revenueHighlight(I18N.t('revenue.last7Days'), formatCurrency(stats.last7Usd)),
    _revenueHighlight(
      I18N.t('revenue.last7VsPrev7'),
      formatCurrencyDelta(stats.delta7Usd),
      '',
      '',
      deltaTone
    ),
  ].join('');
}

/** Render the stacked daily bars (payout + TikTok share per day). */
function renderRevenueChart(entries) {
  const el = document.getElementById('revenue-chart');
  if (!el) return;
  if (!entries || entries.length === 0) {
    el.innerHTML = '';
    return;
  }
  const today = _revenueISODate(new Date());
  const enriched = entries.map(revenueEnrichEntry);
  const max = Math.max(...enriched.map((e) => e.grossUsd), 0.01);
  const labelEvery = Math.max(1, Math.ceil(enriched.length / 12));

  el.innerHTML = enriched
    .map((e, i) => {
      const netPct = Math.max(0, Math.round((e.netUsd / max) * 100));
      const feePct = Math.max(0, Math.round((e.tiktokUsd / max) * 100));
      const latest = e.date === today ? ' revenue-bar--latest' : '';
      const label = i % labelEvery === 0 || i === enriched.length - 1 ? e.date.slice(5) : '';
      const title =
        e.date +
        '\n' + I18N.t('revenue.gross') + ': ' + formatCurrency(e.grossUsd) +
        '\n' + I18N.t('revenue.net') + ': ' + formatCurrency(e.netUsd) +
        '\n' + I18N.t('revenue.legendFee') + ': ' + formatCurrency(e.tiktokUsd);
      return (
        '<div class="revenue-bar' + latest + '" title="' + escapeHtml(title) + '">' +
          '<div class="revenue-bar-stack">' +
            (e.netUsd > 0
              ? '<span class="revenue-bar-segment revenue-bar-segment--net" style="height:' + netPct + '%"></span>'
              : '') +
            (e.tiktokUsd > 0
              ? '<span class="revenue-bar-segment revenue-bar-segment--fee" style="height:' + feePct + '%"></span>'
              : '') +
          '</div>' +
          '<span class="revenue-bar-label">' + label + '</span>' +
        '</div>'
      );
    })
    .join('');
}

/** Render the per-day history table for the filtered entries. */
function renderRevenueTable(entries) {
  const wrap = document.getElementById('revenue-table-wrap');
  if (!wrap) return;
  if (!entries || entries.length === 0) {
    wrap.innerHTML = '';
    return;
  }

  const rows = [];
  let prev = null;
  for (const e of entries) {
    const item = revenueEnrichEntry(e);
    const delta = prev == null ? null : item.netUsd - prev;
    const deltaClass =
      delta == null ? '' : ' ' + (delta >= 0 ? 'revenue-delta--up' : 'revenue-delta--down');
    rows.push(
      '<tr>' +
        '<td data-label="' + escapeHtml(I18N.t('revenue.date')) + '">' + escapeHtml(item.date) + '</td>' +
        '<td data-label="' + escapeHtml(I18N.t('revenue.gross')) + '">' + formatCurrency(item.grossUsd) + '</td>' +
        '<td data-label="' + escapeHtml(I18N.t('revenue.net')) + '" class="revenue-table__net">' + formatCurrency(item.netUsd) + '</td>' +
        '<td data-label="' + escapeHtml(I18N.t('revenue.tiktokShare')) + '">' + formatCurrency(item.tiktokUsd) + '</td>' +
        '<td data-label="' + escapeHtml(I18N.t('revenue.giftCount')) + '">' + String(item.giftCount) + '</td>' +
        '<td data-label="' + escapeHtml(I18N.t('revenue.diamonds')) + '">' + String(item.diamonds) + '</td>' +
        '<td data-label="' + escapeHtml(I18N.t('revenue.uniqueGifters')) + '">' + String(item.uniqueGifters) + '</td>' +
        '<td data-label="' + escapeHtml(I18N.t('revenue.change')) + '">' +
          (delta == null
            ? '-'
            : '<span class="revenue-delta' + deltaClass + '">' + formatCurrencyDelta(delta) + '</span>') +
        '</td>' +
      '</tr>'
    );
    prev = item.netUsd;
  }

  wrap.innerHTML =
    '<table class="plugin-table revenue-table revenue-table--compact">' +
      '<thead><tr>' +
        '<th>' + escapeHtml(I18N.t('revenue.date')) + '</th>' +
        '<th>' + escapeHtml(I18N.t('revenue.gross')) + '</th>' +
        '<th>' + escapeHtml(I18N.t('revenue.net')) + '</th>' +
        '<th>' + escapeHtml(I18N.t('revenue.tiktokShare')) + '</th>' +
        '<th>' + escapeHtml(I18N.t('revenue.giftCount')) + '</th>' +
        '<th>' + escapeHtml(I18N.t('revenue.diamonds')) + '</th>' +
        '<th>' + escapeHtml(I18N.t('revenue.uniqueGifters')) + '</th>' +
        '<th>' + escapeHtml(I18N.t('revenue.change')) + '</th>' +
      '</tr></thead>' +
      '<tbody>' + rows.join('') + '</tbody>' +
    '</table>';
}

/** Update the entry-count badge and the "days shown" filter hint. */
function _renderRevenueMeta(entries) {
  const badge = document.getElementById('revenue-count-badge');
  if (badge) badge.textContent = String(entries.length);
  const hint = document.getElementById('revenue-filter-hint');
  if (hint) {
    hint.textContent = entries.length
      ? I18N.t('revenue.showingDays', { count: entries.length })
      : I18N.t('revenue.noData');
  }
}

/** Re-render highlights, chart and history for the active date filter. */
function renderRevenueView() {
  const from = (document.getElementById('revenue-from') || {}).value || '';
  const to = (document.getElementById('revenue-to') || {}).value || '';
  const entries = filterRevenueEntries(_revenueData.entries, from, to);
  renderRevenueSummary(entries);
  renderRevenueChart(entries);
  renderRevenueTable(entries);
  _renderRevenueMeta(entries);
}


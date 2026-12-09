/**
 * Diagnostics view: health summary, crash history and the error-code catalog.
 *
 * Loads data from the `/diagnostics` endpoints and renders three sections in
 * the `view-diagnostics` container. Everything is escaped before it enters
 * the DOM; the subsystem filter re-queries `/diagnostics/error-codes`.
 */

/* global API, _throwResError, _withApiKey, fetchJSON, I18N, showToast, escapeHtml */

class DiagnosticsView {
  /** Create the diagnostics view and cache its DOM elements. */
  constructor() {
    this.healthEl = document.getElementById('diag-health');
    this.crashListEl = document.getElementById('diag-crash-list');
    this.crashEmptyEl = document.getElementById('diag-crash-empty');
    this.codesListEl = document.getElementById('diag-codes-list');
    this.subsystemEl = document.getElementById('diag-subsystem');
    this.metricsEl = document.getElementById('diag-metrics');
    this.traceEl = document.getElementById('diag-trace');
    this.manifestsEl = document.getElementById('diag-manifests');
    this._subsystemsLoaded = false;
  }

  /** Fetch health, metrics, trace, manifests, crash history and error codes. */
  async load() {
    const health = this._loadHealth();
    const metrics = this._loadMetrics();
    const trace = this._loadTrace();
    const manifests = this._loadManifests();
    const crashes = this._loadCrashes();
    const codes = this.loadCodes();
    await Promise.allSettled([health, metrics, trace, manifests, crashes, codes]);
  }

  /**
   * Fetch and render the health summary.
   *
   * @returns {Promise<void>} resolves regardless of fetch success
   * @private
   */
  async _loadHealth() {
    if (!this.healthEl) return;
    try {
      const data = await fetchJSON('/diagnostics/health');
      this._renderHealth(data);
    } catch (e) {
      this.healthEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.loadFailed') + '</p>';
    }
  }

  /**
   * Render the health summary card: uptime, component counts and the
   * degraded/failed component lists.
   *
   * @param {Object} data - health summary from `/diagnostics/health`
   * @private
   */
  _renderHealth(data) {
    const uptime = Number(data.uptime_seconds || 0);
    const mins = Math.floor(uptime / 60);
    const secs = Math.floor(uptime % 60);
    const degraded = data.degraded_components || [];
    const failed = data.failed_components || [];
    const row = (label, value) =>
      '<div class="diag-stat"><span class="diag-stat-label">' + label + '</span>' +
      '<span class="diag-stat-value">' + value + '</span></div>';
    const list = (items, emptyKey, cls) => items.length
      ? '<ul class="diag-component-list ' + cls + '">' +
        items.map(c => '<li>' + escapeHtml(c) + '</li>').join('') + '</ul>'
      : '<p class="muted">' + I18N.t(emptyKey) + '</p>';

    this.healthEl.innerHTML =
      '<div class="diag-stats">' +
      row(I18N.t('diagnostics.health.uptime'), mins + ':' + String(secs).padStart(2, '0') + ' min') +
      row(I18N.t('diagnostics.health.components'), String(data.total_components || 0)) +
      row(I18N.t('diagnostics.health.running'), String(data.running || 0)) +
      row(I18N.t('diagnostics.health.degraded'), String(data.degraded || 0)) +
      row(I18N.t('diagnostics.health.failed'), String(data.failed || 0)) +
      '</div>' +
      '<h4 class="diag-subhead">' + I18N.t('diagnostics.health.degradedList') + '</h4>' +
      list(degraded, 'diagnostics.health.noneDegraded', 'diag-degraded') +
      '<h4 class="diag-subhead">' + I18N.t('diagnostics.health.failedList') + '</h4>' +
      list(failed, 'diagnostics.health.noneFailed', 'diag-failed');
  }

  /**
   * Fetch and render runtime metrics from the bridge, event bus, plugin
   * registry and TikTok tracker.
   *
   * @returns {Promise<void>} resolves regardless of fetch success
   * @private
   */
  async _loadMetrics() {
    if (!this.metricsEl) return;
    try {
      const data = await fetchJSON('/diagnostics/metrics');
      const bridge = data.bridge || {};
      const bus = data.event_bus || {};
      const plugins = data.plugins || {};
      const tiktok = data.tiktok || {};
      const num = (v) => (v === null || v === undefined ? '—' : String(v));
      const row = (label, value) =>
        '<div class="diag-stat"><span class="diag-stat-label">' + label + '</span>' +
        '<span class="diag-stat-value">' + value + '</span></div>';
      const tiktokState = tiktok.connected === true
        ? I18N.t('triggers.on')
        : tiktok.connected === false
          ? I18N.t('triggers.off')
          : num(tiktok.state);

      this.metricsEl.innerHTML = '<div class="diag-stats">' +
        row(I18N.t('diagnostics.metrics.eventsPerMinute'), num(bridge.events_per_minute)) +
        row(I18N.t('diagnostics.metrics.rconQueue'), num(bridge.rcon_queue_size)) +
        row(I18N.t('diagnostics.metrics.triggerQueue'), num(bridge.trigger_queue_size)) +
        row(I18N.t('diagnostics.metrics.dropped'), num(bus.dropped)) +
        row(I18N.t('diagnostics.metrics.subscribers'), num(bus.subscriber_queues)) +
        row(I18N.t('diagnostics.metrics.plugins'), num(plugins.active) + '/' + num(plugins.total)) +
        row(I18N.t('diagnostics.metrics.tiktok'), escapeHtml(tiktokState)) +
        '</div>';
    } catch (e) {
      this.metricsEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.loadFailed') + '</p>';
    }
  }

  /**
   * Fetch the recent event trace and render why each event did or did not
   * match an actions.mca trigger.
   *
   * @returns {Promise<void>} resolves regardless of fetch success
   * @private
   */
  async _loadTrace() {
    if (!this.traceEl) return;
    try {
      const data = await fetchJSON('/events/trace?limit=50');
      const entries = data.entries || [];
      if (data.actions_error) {
        this.traceEl.innerHTML = '<p class="text-warning">' + escapeHtml(data.actions_error) + '</p>';
        return;
      }
      if (!entries.length) {
        this.traceEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.trace.empty') + '</p>';
        return;
      }
      const statusKey = {
        matched: 'diagnostics.trace.statusMatched',
        disabled: 'diagnostics.trace.statusDisabled',
        no_trigger: 'diagnostics.trace.statusNoTrigger',
        no_commands: 'diagnostics.trace.statusNoCommands',
        not_tiktok: 'diagnostics.trace.statusNotTiktok'
      };
      const cols = 'style="grid-template-columns: 0.9fr 1.5fr 0.7fr 0.9fr 2.6fr"';
      this.traceEl.innerHTML = '<div class="diag-table">' +
        '<div class="diag-table-head" ' + cols + '><span>' + I18N.t('diagnostics.trace.colTime') + '</span>' +
        '<span>' + I18N.t('diagnostics.trace.colType') + '</span>' +
        '<span>' + I18N.t('diagnostics.trace.colSource') + '</span>' +
        '<span>' + I18N.t('diagnostics.trace.colStatus') + '</span>' +
        '<span>' + I18N.t('diagnostics.trace.colMessage') + '</span></div>' +
        entries.map(e => {
          const exp = e.explanation || {};
          const when = typeof e.timestamp === 'number'
            ? new Date(e.timestamp * 1000).toLocaleTimeString()
            : (e.timestamp || '—');
          const status = exp.status || 'unknown';
          return '<div class="diag-table-row" ' + cols + '>' +
            '<span>' + escapeHtml(when) + '</span>' +
            '<span class="diag-code">' + escapeHtml(e.type || '') + '</span>' +
            '<span>' + escapeHtml(e.source || '') + '</span>' +
            '<span class="diag-trace-status diag-trace-' + escapeHtml(status) + '">' +
              escapeHtml(I18N.t(statusKey[status] || 'diagnostics.trace.colStatus')) + '</span>' +
            '<span>' + escapeHtml(exp.message || '') + '</span>' +
            '</div>';
        }).join('') +
        '</div>';
    } catch (e) {
      this.traceEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.loadFailed') + '</p>';
    }
  }

  /** Clear the in-memory event trace buffer. */
  async clearTrace() {
    try {
      const res = await fetch(API + '/events/trace', {
        method: 'DELETE',
        headers: _withApiKey({})
      });
      if (!res.ok) await _throwResError(res);
      showToast(I18N.t('diagnostics.trace.cleared'), 'success');
      await this._loadTrace();
    } catch (e) {
      showToast(e.message, 'error');
    }
  }

  /**
   * Fetch and render plugin/hook manifest validation results.
   *
   * @returns {Promise<void>} resolves regardless of fetch success
   * @private
   */
  async _loadManifests() {
    if (!this.manifestsEl) return;
    try {
      const data = await fetchJSON('/plugins/validate');
      const issues = data.issues || [];
      if (!issues.length) {
        this.manifestsEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.manifests.ok') + '</p>';
        return;
      }
      const cols = 'style="grid-template-columns: 0.7fr 1.2fr 3fr"';
      this.manifestsEl.innerHTML =
        '<p class="text-warning">' + escapeHtml(I18N.t('diagnostics.manifests.issues', { count: issues.length })) + '</p>' +
        '<div class="diag-table">' +
        '<div class="diag-table-head" ' + cols + '><span>' + I18N.t('diagnostics.manifests.colSeverity') + '</span>' +
        '<span>' + I18N.t('diagnostics.manifests.colComponent') + '</span>' +
        '<span>' + I18N.t('diagnostics.manifests.colIssue') + '</span></div>' +
        issues.map(i => '<div class="diag-table-row" ' + cols + '>' +
          '<span class="diag-severity diag-severity-' + escapeHtml((i.severity || '').toLowerCase()) + '">' +
            escapeHtml(i.severity || '') + '</span>' +
          '<span>' + escapeHtml((i.kind || '') + ': ' + (i.name || '')) + '</span>' +
          '<span>' + escapeHtml(i.message || '') + '</span>' +
          '</div>').join('') +
        '</div>';
    } catch (e) {
      this.manifestsEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.loadFailed') + '</p>';
    }
  }

  /**
   * Fetch and render the crash history.
   *
   * @returns {Promise<void>} resolves regardless of fetch success
   * @private
   */
  async _loadCrashes() {
    if (!this.crashListEl) return;
    try {
      const data = await fetchJSON('/diagnostics/crash-history');
      const history = data.history || [];
      if (!history.length) {
        this.crashListEl.innerHTML = '';
        if (this.crashEmptyEl) this.crashEmptyEl.classList.remove('hidden');
        return;
      }
      if (this.crashEmptyEl) this.crashEmptyEl.classList.add('hidden');
      this.crashListEl.innerHTML = history.map(c => `
        <div class="crash-report-item">
          <div class="crash-report-meta">
            <span class="crash-report-time">${escapeHtml(c.timestamp || I18N.t('common.unknown'))}</span>
            <span class="crash-report-module">${escapeHtml(c.code || '—')}</span>
          </div>
          <div class="crash-report-type">${escapeHtml(c.exception || I18N.t('common.unknown'))}</div>
          ${c.context ? '<div class="crash-detail-context">' + escapeHtml(typeof c.context === 'string' ? c.context : JSON.stringify(c.context)) + '</div>' : ''}
        </div>
      `).join('');
    } catch (e) {
      this.crashListEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.loadFailed') + '</p>';
    }
  }

  /**
   * Fetch and render the error-code catalog for the selected subsystem.
   * Also populates the subsystem filter once from an unfiltered response.
   *
   * @returns {Promise<void>} resolves regardless of fetch success
   */
  async loadCodes() {
    if (!this.codesListEl) return;
    const subsystem = this.subsystemEl ? this.subsystemEl.value : '';
    const url = '/diagnostics/error-codes' + (subsystem ? '?subsystem=' + encodeURIComponent(subsystem) : '');
    try {
      const data = await fetchJSON(url);
      const codes = data.codes || [];
      if (!subsystem && !this._subsystemsLoaded) {
        this._populateSubsystems(codes);
      }
      if (!codes.length) {
        this.codesListEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.codes.empty') + '</p>';
        return;
      }
      this.codesListEl.innerHTML = '<div class="diag-table">' +
        '<div class="diag-table-head"><span>' + I18N.t('diagnostics.codes.colCode') + '</span>' +
        '<span>' + I18N.t('diagnostics.codes.colSeverity') + '</span>' +
        '<span>' + I18N.t('diagnostics.codes.colMessage') + '</span></div>' +
        codes.map(c => `
          <div class="diag-table-row">
            <span class="diag-code">${escapeHtml(c.code || '')}</span>
            <span class="diag-severity diag-severity-${escapeHtml((c.severity || '').toLowerCase())}">${escapeHtml(c.severity || '')}</span>
            <span>${escapeHtml(c.message || '')}</span>
          </div>
        `).join('') +
        '</div>';
    } catch (e) {
      this.codesListEl.innerHTML = '<p class="muted">' + I18N.t('diagnostics.loadFailed') + '</p>';
    }
  }

  /**
   * Fill the subsystem filter dropdown from the unfiltered code list.
   *
   * @param {Array<Object>} codes - error-code dicts with `code` fields
   * @private
   */
  _populateSubsystems(codes) {
    if (!this.subsystemEl) return;
    this._subsystemsLoaded = true;
    const seen = {};
    codes.forEach(c => {
      const code = c.code || '';
      const sub = code.split('-')[0];
      if (sub && !seen[sub]) seen[sub] = true;
    });
    const current = this.subsystemEl.value;
    Object.keys(seen).sort().forEach(sub => {
      const opt = document.createElement('option');
      opt.value = sub;
      opt.textContent = sub;
      this.subsystemEl.appendChild(opt);
    });
    this.subsystemEl.value = current;
  }

  /**
   * Report a failed diagnostics fetch as a toast.
   *
   * @param {string} endpoint - endpoint name for the message
   */
  reportError(endpoint) {
    showToast(I18N.t('diagnostics.loadFailed') + ' (' + endpoint + ')', 'error');
  }
}

const diagnosticsView = new DiagnosticsView();

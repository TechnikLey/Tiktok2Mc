import { beforeEach, describe, expect, it } from 'vitest';

describe('gui prefs', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
    document.documentElement.removeAttribute('data-theme-pref');
    document.documentElement.removeAttribute('data-density');
    document.documentElement.className = '';
    document.documentElement.style.cssText = '';
  });

  it('normalizes invalid values to defaults', () => {
    const prefs = normalizeGuiPrefs({ theme: 'nope', uiScale: 999, density: 'x', hiddenTabs: ['status', 'foo', 'foo'], hiddenDashboardCards: ['server', 'uptime', 'nope'], dashboardCardOrder: ['uptime', 'nope', 'uptime'] });
    expect(prefs.theme).toBe('system');
    expect(prefs.uiScale).toBe(100);
    expect(prefs.density).toBe('comfortable');
    expect(prefs.hiddenTabs).toEqual(['foo']); // status is protected
    expect(prefs.hiddenDashboardCards).toEqual(['uptime']); // server protected
    expect(prefs.dashboardCardOrder[0]).toBe('uptime');
    expect(prefs.dashboardCardOrder).toContain('server');
    expect(prefs.dashboardCardOrder).toContain('liveStats');
  });

  it('migrates legacy theme key', () => {
    localStorage.setItem('theme', 'light');
    const prefs = loadGuiPrefs();
    expect(prefs.theme).toBe('light');
  });

  it('applies theme/accent/scale/density', () => {
    saveGuiPrefs({ ..._guiPrefsDefaults(), theme: 'dark', accent: 'blue', uiScale: 110, density: 'compact', reduceMotion: true });
    const effective = applyGuiPrefs(guiPrefs);
    expect(effective).toBe('dark');
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(document.documentElement.getAttribute('data-density')).toBe('compact');
    expect(document.documentElement.style.getPropertyValue('--gui-scale')).toBe('1.1');
    expect(document.documentElement.classList.contains('reduce-motion')).toBe(true);
  });

  it('resolves system theme using matchMedia', () => {
    window.matchMedia = (q) => ({ matches: true, media: q, addEventListener(){}, removeEventListener(){}, addListener(){}, removeListener(){} });
    saveGuiPrefs({ ..._guiPrefsDefaults(), theme: 'system' });
    expect(resolveGuiTheme(guiPrefs)).toBe('dark');
  });
});

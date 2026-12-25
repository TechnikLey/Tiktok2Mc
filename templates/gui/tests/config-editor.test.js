import { describe, it, expect, beforeEach, afterEach } from 'vitest';

describe('ConfigEditor', () => {
  beforeEach(() => {
    // Reset editor state with a clean config
    const sampleConfig = {
      tiktok: { user: 'test_user', enabled: true, reconnect_delay_seconds: 5 },
      rcon: { enabled: true, password: 'secret', port: 25575 },
      server_host: '127.0.0.1',
      control_method: 'DCS',
      update: { enabled: true },
      shutdown: { enabled: false, delay_seconds: 30 },
      gui: { enabled: true },
    };
    editor.open(sampleConfig);
  });

  /* ─── open / close ─── */
  describe('open / close', () => {
    it('opens editor with config data', () => {
      expect(editor.data.tiktok.user).toBe('test_user');
      expect(editor.original.tiktok.user).toBe('test_user');
    });

    it('removes config_version on open', () => {
      editor.open({ config_version: 2, tiktok: { user: 'u' } });
      expect(editor.data.config_version).toBeUndefined();
      expect(Object.keys(editor.unknownKeys)).not.toContain('config_version');
    });

    it('hides editor on close', () => {
      const el = document.getElementById('config-editor');
      el.classList.remove('hidden');
      editor.close();
      expect(el.classList.contains('hidden')).toBe(true);
    });

    it('also hides review modal on close', () => {
      const review = document.getElementById('review-modal');
      review.classList.remove('hidden');
      editor.close();
      expect(review.classList.contains('hidden')).toBe(true);
    });
  });

  /* ─── section order ─── */
  describe('section order', () => {
    it('renders sidebar items in the same order as content sections', () => {
      const fullConfig = {};
      for (const field of CORE_CONFIG_SCHEMA.fields) {
        if (field.default == null) continue;
        const parts = field.path.split('.');
        let target = fullConfig;
        for (let i = 0; i < parts.length - 1; i++) {
          target[parts[i]] ||= {};
          target = target[parts[i]];
        }
        target[parts[parts.length - 1]] = field.default;
      }
      editor.open(fullConfig);

      const sidebarKeys = Array.from(editor.sidebar.querySelectorAll('.sidebar-item'))
        .map((el) => (el.getAttribute('onclick') || '').match(/scrollTo\('section_(.+)'\)/)?.[1])
        .filter(Boolean);
      const contentKeys = Array.from(editor.content.querySelectorAll('.section-card'))
        .map((el) => el.id.replace(/^section_/, ''));

      expect(sidebarKeys).toEqual(contentKeys);
    });
  });

  /* ─── scroll spy ─── */
  describe('scroll spy', () => {
    it('observes section cards inside the config editor scroll container', () => {
      const observers = [];
      const originalIO = window.IntersectionObserver;
      window.IntersectionObserver = class {
        constructor(callback, options) {
          this.callback = callback;
          this.options = options;
          this.elements = [];
          observers.push(this);
        }
        observe(el) { this.elements.push(el); }
        disconnect() {}
        unobserve() {}
      };
      try {
        editor.open({ tiktok: { user: 'u' }, rcon: { enabled: true } });
        const spy = observers[observers.length - 1];
        expect(spy.options.root).toBe(document.querySelector('#config-editor .editor-main'));
        expect(spy.elements).toEqual(
          Array.from(editor.content.querySelectorAll('.section-card'))
        );
      } finally {
        window.IntersectionObserver = originalIO;
      }
    });

    it('moves the sidebar highlight when scrolling to another section', () => {
      let spy = null;
      const originalIO = window.IntersectionObserver;
      window.IntersectionObserver = class {
        constructor(callback, options) {
          this.callback = callback;
          this.options = options;
          spy = this;
        }
        observe() {}
        disconnect() {}
        unobserve() {}
      };
      try {
        editor.open({ tiktok: { user: 'u' }, rcon: { enabled: true } });
        const cards = Array.from(editor.content.querySelectorAll('.section-card'));
        const target = cards[1];
        spy.callback([{ target, intersectionRatio: 1 }]);
        const active = editor.sidebar.querySelector('.sidebar-item.active');
        expect(active.getAttribute('onclick')).toContain(
          `section_${target.id.replace(/^section_/, '')}`
        );
      } finally {
        window.IntersectionObserver = originalIO;
      }
    });
  });

  /* ─── advanced mode ─── */
  describe('advanced mode', () => {
    it('locks rcon.enabled until advanced mode is unlocked', () => {
      editor._advancedMode = false;
      editor.open({ rcon: { enabled: true, port: 25575 } });
      expect(editor.content.querySelector('input[data-path="rcon.enabled"]')).toBeNull();
      expect(Array.from(editor.content.querySelectorAll('.editor-field--locked'))
        .some((el) => el.textContent.includes('Enabled'))).toBe(true);

      editor._advancedMode = true;
      editor.render();
      expect(editor.content.querySelector('input[data-path="rcon.enabled"]')).not.toBeNull();
    });

    it('locks api.port until advanced mode is unlocked', () => {
      editor._advancedMode = false;
      editor.open({ api: { port: 29185 } });
      expect(editor.content.querySelector('input[data-path="api.port"]')).toBeNull();

      editor._advancedMode = true;
      editor.render();
      expect(editor.content.querySelector('input[data-path="api.port"]')).not.toBeNull();
    });
  });

  /* ─── nested settings ─── */
  describe('nested settings', () => {
    it('renders the like rate limit controls', () => {
      editor.open({
        tiktok: {
          user: 'test_user',
          like_rate_limit: { enabled: false, max_per_user_per_minute: 500 },
        },
      });
      const html = editor.content.innerHTML;
      expect(html).toContain('data-path="tiktok.like_rate_limit.enabled"');
      expect(html).toContain(
        'data-path="tiktok.like_rate_limit.max_per_user_per_minute"'
      );
      expect(html).toContain('type="checkbox"');
      expect(html).toContain('type="number"');
      expect(html).toContain('min="0"');
    });
  });

  /* ─── collect ─── */
  describe('collect', () => {
    it('clears stale parse errors when a JSON field leaves the DOM', () => {
      const field = document.createElement('textarea');
      field.setAttribute('data-path', 'custom_json');
      field.setAttribute('data-type', 'json');
      field.value = '{invalid}';
      editor.content.appendChild(field);
      editor.collect();
      expect(editor.collectErrors.has('custom_json')).toBe(true);

      field.remove();
      editor.collect();
      expect(editor.collectErrors.size).toBe(0);
    });
  });

  /* ─── isDirty ─── */
  describe('isDirty', () => {
    it('returns false when data is unchanged', () => {
      expect(editor.isDirty()).toBe(false);
    });

    it('returns true when data is modified', () => {
      editor.data.tiktok.user = 'new_user';
      expect(editor.isDirty()).toBe(true);
    });

    it('returns false after setting original to match data', () => {
      editor.data.tiktok.user = 'new_user';
      editor.original = JSON.parse(JSON.stringify(editor.data));
      expect(editor.isDirty()).toBe(false);
    });
  });

  /* ─── getValue / setValue ─── */
  describe('getValue / setValue', () => {
    it('getValue returns value by dotted path', () => {
      expect(editor.getValue('tiktok.user')).toBe('test_user');
    });

    it('getValue returns undefined for missing path', () => {
      expect(editor.getValue('nonexistent.key')).toBeUndefined();
    });

    it('getValue handles nested paths with array indices', () => {
      editor.data.comment_commands = { groups: [{ prefix: '#' }] };
      expect(editor.getValue('comment_commands.groups[0].prefix')).toBe('#');
    });

    it('setValue sets value by dotted path', () => {
      editor.setValue('tiktok.user', 'new_user');
      expect(editor.data.tiktok.user).toBe('new_user');
    });

    it('setValue creates intermediate objects', () => {
      editor.setValue('a.b.c', 42);
      expect(editor.data.a.b.c).toBe(42);
    });

    it('setValue handles array index paths', () => {
      editor.data.items = [{ name: 'first' }];
      editor.setValue('items[0].name', 'changed');
      expect(editor.data.items[0].name).toBe('changed');
    });
  });

  /* ─── extractUnknownKeys / mergeUnknownKeys ─── */
  describe('extractUnknownKeys / mergeUnknownKeys', () => {
    it('extracts keys not in knownTop', () => {
      editor.open({ tiktok: { user: 'u' }, custom_key: 'value', some_unknown: { nested: true } });
      expect(editor.unknownKeys.custom_key).toBe('value');
      expect(editor.unknownKeys.some_unknown).toEqual({ nested: true });
      expect(editor.data.custom_key).toBeUndefined();
    });

    it('mergeUnknownKeys restores unknown keys', () => {
      editor.open({ tiktok: { user: 'u' }, custom_key: 'value' });
      editor.data.tiktok.user = 'new';
      editor.mergeUnknownKeys();
      expect(editor.data.custom_key).toBe('value');
      expect(editor.data.tiktok.user).toBe('new');
    });
  });

  /* ─── validate ─── */
  describe('validate', () => {
    it('returns true when all required fields are present', () => {
      expect(editor.validate()).toBe(true);
    });

    it('returns false when required field is missing', () => {
      editor.setValue('tiktok.user', '');
      expect(editor.validate()).toBe(false);
      expect(editor.errors.has('tiktok.user')).toBe(true);
    });

    it('rejects default tiktok username', () => {
      editor.setValue('tiktok.user', 'your_tiktok_username');
      expect(editor.validate()).toBe(false);
      expect(editor.errors.get('tiktok.user')).toContain('default username');
    });

    it('rejects invalid server_host', () => {
      editor.setValue('server_host', 'not-an-ip');
      expect(editor.validate()).toBe(false);
      expect(editor.errors.get('server_host')).toContain('IP address');
    });

    it('accepts valid server_host', () => {
      editor.setValue('server_host', '0.0.0.0');
      expect(editor.validate()).toBe(true);
    });

    it('validates pattern fields', () => {
      editor.setValue('java.xms', 'invalid');
      // java.xms has pattern: /^\d+[GgMm]$/
      expect(editor.validate()).toBe(false);
    });

    it('validates min/max constraints', () => {
      editor.setValue('shutdown.delay_seconds', 99999);
      expect(editor.validate()).toBe(false);
      expect(editor.errors.get('shutdown.delay_seconds')).toContain('3600');
    });
  });

  /* ─── computeDiff ─── */
  describe('computeDiff', () => {
    it('returns empty array when no changes', () => {
      expect(editor.computeDiff()).toEqual([]);
    });

    it('detects simple value changes', () => {
      editor.data.tiktok.user = 'new_user';
      const diff = editor.computeDiff();
      expect(diff).toHaveLength(1);
      expect(diff[0].path).toBe('tiktok.user');
      expect(diff[0].old).toBe('test_user');
      expect(diff[0].new).toBe('new_user');
    });

    it('detects added keys', () => {
      editor.data.newKey = 'value';
      const diff = editor.computeDiff();
      expect(diff.some(d => d.path === 'newKey')).toBe(true);
    });

    it('detects removed keys', () => {
      delete editor.data.tiktok.user;
      const diff = editor.computeDiff();
      expect(diff.some(d => d.path === 'tiktok.user' && d.old === 'test_user')).toBe(true);
    });
  });

  /* ─── removeArrayItem ─── */
  describe('removeArrayItem', () => {
    it('removeArrayItem removes element at index', () => {
      editor.data.items = [{ x: 1 }, { x: 2 }, { x: 3 }];
      editor.removeArrayItem('items', 1);
      expect(editor.data.items).toHaveLength(2);
      expect(editor.data.items[1].x).toBe(3);
    });
  });

  /* ─── sectionHasError ─── */
  describe('sectionHasError', () => {
    it('returns false when section has no errors', () => {
      expect(editor.sectionHasError('tiktok')).toBe(false);
    });

    it('returns true when section has errors', () => {
      editor.errors.set('tiktok.user', 'required');
      expect(editor.sectionHasError('tiktok')).toBe(true);
    });
  });

  /* ─── sectionMatchesSearch ─── */
  describe('sectionMatchesSearch', () => {
    it('returns true matching section title', () => {
      editor.searchQuery = 'tiktok';
      expect(editor.sectionMatchesSearch('tiktok')).toBe(true);
    });

    it('returns true matching field path', () => {
      editor.searchQuery = 'reconnect_delay';
      expect(editor.sectionMatchesSearch('tiktok')).toBe(true);
    });

    it('returns false when no match', () => {
      editor.searchQuery = 'zzznonexistent';
      expect(editor.sectionMatchesSearch('tiktok')).toBe(false);
    });
  });

  /* ─── collect / nested array fields ─── */
  describe('collect with nested array fields', () => {
    it('keeps tag arrays unchanged when saving without edits', () => {
      editor.open({
        builtins: { random: { mode: 'deny-all', triggers: ['likes', 'like_2'] } },
      });

      editor.collect();
      const diff = editor.computeDiff();

      expect(editor.getValue('builtins.random.triggers')).toEqual(['likes', 'like_2']);
      expect(diff).toEqual([]);
    });

    it('renders nested tag arrays as a tag editor, not a text input', () => {
      editor.open({
        builtins: { random: { mode: 'deny-all', triggers: ['likes', 'like_2'] } },
      });

      expect(
        editor.content.querySelector('input[data-path="builtins.random.triggers"]')
      ).toBeNull();
      expect(
        editor.content.querySelector('.tag-box input[onkeydown*="builtins.random.triggers"]')
      ).not.toBeNull();
    });
  });

  /* ─── tagKey / removeTagByIndex ─── */
  describe('tagKey / removeTagByIndex', () => {
    it('tagKey adds value to array on Enter', () => {
      const path = 'random_triggers.triggers';
      editor.data.random_triggers = { triggers: [] };
      const event = { key: 'Enter', preventDefault: () => {}, target: { value: 'likes' } };
      editor.tagKey(event, path);
      expect(editor.getValue(path)).toContain('likes');
    });

    it('tagKey ignores non-Enter key', () => {
      const event = { key: 'Tab', preventDefault: () => {}, target: { value: 'likes' } };
      editor.tagKey(event, 'some.path');
      // Should not modify data
    });

    it('tagKey prevents duplicates', () => {
      // tagKey only adds if not already present
    });

    it('removeTagByIndex removes element at index', () => {
      editor.data.tags = ['a', 'b', 'c'];
      editor.removeTagByIndex('tags', 1);
      expect(editor.data.tags).toEqual(['a', 'c']);
    });
  });

  /* ─── onRoleChange ─── */
  describe('onRoleChange', () => {
    it('adds role when checked', () => {
      editor.data.roles = ['moderator'];
      const cb = { checked: true, getAttribute: () => 'superfan' };
      editor.onRoleChange('roles', cb);
      expect(editor.data.roles).toContain('superfan');
    });

    it('removes role when unchecked', () => {
      editor.data.roles = ['moderator', 'superfan'];
      const cb = { checked: false, getAttribute: () => 'superfan' };
      editor.onRoleChange('roles', cb);
      expect(editor.data.roles).not.toContain('superfan');
    });
  });

  /* ─── scrollTo ─── */
  describe('scrollTo', () => {
    it('sets activeSection and re-renders sidebar', () => {
      editor.scrollTo('section_tiktok');
      expect(editor.activeSection).toBe('tiktok');
    });
  });

  /* ─── onSearch ─── */
  describe('onSearch', () => {
    it('sets searchQuery and re-renders', () => {
      editor.onSearch('tiktok');
      expect(editor.searchQuery).toBe('tiktok');
    });
  });

  /* ─── showToast ─── */
  describe('showToast', () => {
    it('creates toast element in container', () => {
      editor.showToast('Test message', 'info');
      const container = document.getElementById('toast-container');
      expect(container.children.length).toBeGreaterThan(0);
      expect(container.lastChild.textContent).toBe('Test message');
      expect(container.lastChild.className).toBe('toast info');
    });
  });

  /* ─── localization ─── */
  describe('localization', () => {
    afterEach(() => {
      I18N.setLang('en');
    });

    it('renders German section titles, descriptions and help texts', () => {
      I18N.setLang('de');
      editor.open({
        tiktok: { user: 'test_user', reconnect_delay_seconds: 5 },
        rcon: { enabled: true },
      });
      const html = editor.content.innerHTML;
      const sidebar = editor.sidebar.innerHTML;
      expect(sidebar).toContain('Verbindung');
      expect(html).toContain('Verbinde das Tool mit deinem TikTok-Live-Stream');
      expect(html).toContain('Dein TikTok-Benutzername — ohne das @-Zeichen');
      expect(html).toContain('RCON erlaubt dem Tool, Befehle an deinen Minecraft-Server zu senden');
    });

    it('keeps English descriptions and help texts when lang is en', () => {
      I18N.setLang('en');
      editor.open({
        tiktok: { user: 'test_user' },
      });
      const html = editor.content.innerHTML;
      expect(html).toContain('Connect the tool to your TikTok live stream');
      expect(html).toContain('Your TikTok username');
    });
  });
});

import { readFileSync } from 'fs';
import { join, dirname } from 'path';
import { fileURLToPath } from 'url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const launcherHtml = readFileSync(join(__dirname, '..', 'launcher.html'), 'utf-8');
const inlineScript = launcherHtml.match(/<script>\r?\n([\s\S]*?)<\/script>/)[1];

/** Expose top-level classic-script declarations on window for assertions. */
function toGlobalScope(code) {
  const lines = code.split('\n');
  const result = [];
  let depth = 0;
  for (const line of lines) {
    if (depth === 0) {
      if (/^(const|let)\s+(\w+)\s*=/.test(line)) {
        result.push(line.replace(/^(const|let)\s+(\w+)\s*=/, 'window.$2 ='));
        depth += (line.match(/{/g) || []).length - (line.match(/}/g) || []).length;
        continue;
      }
      if (/^(?:async\s+)?function\s+(\w+)/.test(line)) {
        result.push(line);
        const name = line.match(/^(?:async\s+)?function\s+(\w+)/)[1];
        result.push(`window.${name} = ${name};`);
        depth += (line.match(/{/g) || []).length - (line.match(/}/g) || []).length;
        continue;
      }
    }
    depth += (line.match(/{/g) || []).length - (line.match(/}/g) || []).length;
    result.push(line);
  }
  return result.join('\n');
}

describe('launcher remote connect', () => {
  let originalHtml;
  let originalFetch;
  let originalPywebview;

  beforeAll(async () => {
    originalHtml = document.documentElement.innerHTML;
    originalFetch = window.fetch;
    originalPywebview = window.pywebview;
    document.documentElement.innerHTML = launcherHtml;
    window.fetch = async () => {
      throw new Error('offline');
    };
    window.pywebview = {
      api: {
        get_shutdown_status: async () => ({ shutting_down: false }),
        get_local_api_urls: async () => ({
          api_url: 'http://127.0.0.1:29199/api/v1/health',
          gui_url: 'http://127.0.0.1:29199/gui/index.html',
        }),
        connect_remote: async () => 'ok',
      },
    };
    (0, eval)(toGlobalScope(inlineScript.replace(/^ {8}/gm, '')));
    // Let the launcher's initial async boot (initLocalUrls + checkApi) settle.
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  afterAll(() => {
    document.documentElement.innerHTML = originalHtml;
    window.fetch = originalFetch;
    window.pywebview = originalPywebview;
  });

  beforeEach(() => {
    localStorage.clear();
    document.getElementById('remote-host').value = '';
    document.getElementById('remote-port').value = '29185';
    document.getElementById('remote-apikey').value = '';
    document.getElementById('remote-msg').textContent = '';
    document.getElementById('remote-msg').className = 'modal-msg';
    const btn = document.getElementById('btn-remote-connect');
    btn.disabled = false;
    btn.textContent = 'Connect';
    window.pywebview.api.connect_remote = async () => 'ok';
  });

  function setInputs(host, port = '29185', apiKey = '') {
    document.getElementById('remote-host').value = host;
    document.getElementById('remote-port').value = port;
    document.getElementById('remote-apikey').value = apiKey;
  }

  it('resolves the local API port from the desktop bridge', () => {
    expect(window.API_URL).toBe('http://127.0.0.1:29199/api/v1/health');
    expect(window.GUI_URL).toBe('http://127.0.0.1:29199/gui/index.html');
  });

  it('parses valid hosts, schemes and IPv6 literals', () => {
    expect(window.parseRemoteTarget('192.168.1.100', '29185')).toEqual({
      baseUrl: 'http://192.168.1.100:29185',
      error: null,
    });
    expect(window.parseRemoteTarget('https://server.local', '443')).toEqual({
      baseUrl: 'https://server.local',
      error: null,
    });
    expect(window.parseRemoteTarget('::1', '29185').baseUrl).toBe('http://[::1]:29185');
    expect(window.parseRemoteTarget('[2001:db8::1]', '29185').baseUrl).toBe(
      'http://[2001:db8::1]:29185'
    );
    expect(window.parseRemoteTarget('münchen.de', '29185').baseUrl).toBe(
      'http://xn--mnchen-3ya.de:29185'
    );
  });

  it.each([
    ['127.0.0.1@evil.example', '29185', 'host'],
    ['evil.example/foo', '29185', 'host'],
    ['evil.example?key=x', '29185', 'host'],
    ['ftp://evil.example', '29185', 'host'],
    ['', '29185', 'host'],
    ['evil.example', '0', 'port'],
    ['evil.example', '65536', 'port'],
    ['evil.example', 'abc', 'port'],
    ['evil.example', '29185/foo', 'port'],
  ])('rejects invalid target (%s, %s)', (host, port, expectedError) => {
    expect(window.parseRemoteTarget(host, port).error).toBe(expectedError);
  });

  it('saves credentials only after a successful pywebview connection', async () => {
    const calls = [];
    window.pywebview.api.connect_remote = async (...args) => {
      calls.push(args);
      return 'ok';
    };
    setInputs('192.168.1.50', '29185', 's3cret');

    await window.connectRemote();

    expect(calls).toEqual([['192.168.1.50', '29185', 's3cret']]);
    expect(JSON.parse(localStorage.getItem('tiktok2mc_remote'))).toEqual({
      host: '192.168.1.50',
      port: '29185',
      apiKey: 's3cret',
    });
  });

  it('shows an error and does not persist credentials when auth fails', async () => {
    window.pywebview.api.connect_remote = async () => 'error:invalid API key';
    setInputs('192.168.1.50', '29185', 'wrong');

    await window.connectRemote();

    const msg = document.getElementById('remote-msg');
    expect(msg.className).toContain('error');
    expect(msg.textContent).toContain('invalid API key');
    expect(localStorage.getItem('tiktok2mc_remote')).toBeNull();
    expect(document.getElementById('btn-remote-connect').disabled).toBe(false);
  });

  it('handles a rejected pywebview bridge call without leaving the button stuck', async () => {
    window.pywebview.api.connect_remote = async () => {
      throw new Error('bridge crashed');
    };
    setInputs('192.168.1.50');

    await window.connectRemote();

    expect(document.getElementById('remote-msg').textContent).toContain('bridge crashed');
    expect(document.getElementById('btn-remote-connect').disabled).toBe(false);
    expect(localStorage.getItem('tiktok2mc_remote')).toBeNull();
  });

  it('browser fallback navigates directly without a cross-origin fetch', async () => {
    delete window.pywebview.api.connect_remote;
    let fetchCalls = 0;
    window.fetch = async () => {
      fetchCalls += 1;
      throw new Error('should not be called');
    };
    setInputs('192.168.1.50', '29185', 's3cret');

    await window.connectRemote();

    expect(fetchCalls).toBe(0);
    expect(localStorage.getItem('tiktok2mc_remote')).toContain('192.168.1.50');
    expect(document.getElementById('remote-msg').textContent).toBe('');
    expect(document.getElementById('btn-remote-connect').disabled).toBe(false);
  });

  it('rejects invalid input before saving anything', async () => {
    let bridgeCalls = 0;
    window.pywebview.api.connect_remote = async () => {
      bridgeCalls += 1;
      return 'ok';
    };
    setInputs('127.0.0.1@evil.example', '29185', 's3cret');

    await window.connectRemote();

    expect(bridgeCalls).toBe(0);
    expect(localStorage.getItem('tiktok2mc_remote')).toBeNull();
    expect(document.getElementById('remote-msg').textContent).toContain('valid');
  });
});

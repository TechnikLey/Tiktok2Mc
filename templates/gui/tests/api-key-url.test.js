import { readFileSync } from 'fs';
import { join, dirname } from 'path';
import { fileURLToPath } from 'url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const coreJs = readFileSync(join(__dirname, '..', 'js', 'app-00-core.js'), 'utf-8');
const keySnippet = coreJs.slice(
  coreJs.indexOf('let _apiKey ='),
  coreJs.indexOf('/** Return a copy of `headers`')
);

/** Run the dashboard's API-key URL snippet against a simulated location. */
function runKeySnippet(href, storedKey = '') {
  let replaced = null;
  const store = new Map([['tiktok2mc_api_key', storedKey]]);
  const fakeWindow = {
    location: { href, title: 'Dashboard' },
    history: {
      replaceState(_state, _title, url) {
        replaced = url;
      },
    },
  };
  const fakeLocalStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, v),
  };
  const apiKey = new Function('window', 'localStorage', `${keySnippet}\nreturn _apiKey;`)(
    fakeWindow,
    fakeLocalStorage
  );
  return { apiKey, replaced, storedKey: store.get('tiktok2mc_api_key') };
}

describe('dashboard ?key= handling', () => {
  it('removes only the key parameter when other query params exist', () => {
    const result = runKeySnippet('http://192.168.1.10:29185/gui/index.html?foo=bar&key=s3cret&baz=1#top');
    expect(result.apiKey).toBe('s3cret');
    expect(result.storedKey).toBe('s3cret');
    expect(result.replaced).toBe('/gui/index.html?foo=bar&baz=1#top');
  });

  it('removes a trailing key parameter without leaving ? or &', () => {
    const result = runKeySnippet('http://192.168.1.10:29185/gui/index.html?key=s3cret');
    expect(result.apiKey).toBe('s3cret');
    expect(result.replaced).toBe('/gui/index.html');
  });

  it('preserves a leading key parameter and drops the remaining ?', () => {
    const result = runKeySnippet('http://192.168.1.10:29185/gui/index.html?key=s3cret&foo=bar');
    expect(result.apiKey).toBe('s3cret');
    expect(result.replaced).toBe('/gui/index.html?foo=bar');
  });

  it('falls back to localStorage when no ?key= is present', () => {
    const result = runKeySnippet('http://127.0.0.1:29185/gui/index.html', 'saved-key');
    expect(result.apiKey).toBe('saved-key');
    expect(result.replaced).toBeNull();
  });
});

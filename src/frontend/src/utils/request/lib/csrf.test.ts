import {
  csrfHeader,
  getCsrfToken,
  installBkVisionCsrf,
  setCsrfToken,
} from './csrf';

const api = 'https://api.example.com/audit';
const vision = new URL(`${api}/bkvision/api/v1/dataset/query/`);

function expect(actual: unknown, expected: unknown, message: string) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(message);
  }
}

class TestRequest {
  headers: [string, string][] = [];

  open(method: string, url: string | URL): void;
  open() {
    this.headers = [];
  }

  setRequestHeader(name: string, value: string) {
    this.headers.push([name, value]);
  }

  send() {}
}

Object.defineProperty(globalThis, 'window', {
  value: {
    location: { href: 'https://web.example.com/' },
    PROJECT_CONFIG: { AJAX_URL_PREFIX: api },
  },
});
Object.defineProperty(globalThis, 'XMLHttpRequest', { value: TestRequest });

setCsrfToken('exampleToken');
expect(getCsrfToken(`${api}/api/v1/items/`, 'POST'), 'exampleToken', 'Audit POST should use the token unchanged');
expect(getCsrfToken(`${api}/api/v1/items/`, 'GET'), undefined, 'Safe requests should omit the token');
expect(getCsrfToken('https://other.example.com/items/', 'POST'), undefined, 'Other origins should omit the token');

installBkVisionCsrf();
const request = new TestRequest();
request.open('POST', vision);
request.send();
expect(request.headers, [[csrfHeader, 'exampleToken']], 'BKVision POST should include the token');

request.open('POST', vision);
request.setRequestHeader(csrfHeader.toLowerCase(), '');
request.setRequestHeader(csrfHeader, 'sdkCookieToken');
request.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
request.send();
expect(
  request.headers,
  [['X-Requested-With', 'XMLHttpRequest'], [csrfHeader, 'exampleToken']],
  'BKVision POST should send only the current session token and preserve unrelated headers',
);

request.open('GET', vision);
request.send();
expect(request.headers, [], 'BKVision GET should omit the token');

request.open('POST', `${api}/other/bkvision/items/`);
request.send();
expect(request.headers, [], 'Other audit endpoints should not use the BKVision adapter');

request.open('POST', 'https://other.example.com/audit/bkvision/items/');
request.setRequestHeader(csrfHeader, 'otherAppToken');
request.send();
expect(request.headers, [[csrfHeader, 'otherAppToken']], 'Other origins should keep their own header');

setCsrfToken(undefined);
request.open('POST', vision);
request.setRequestHeader(csrfHeader, 'sdkCookieToken');
request.send();
expect(request.headers, [], 'A missing session token should leave the header unset');

import { loadBkVisionSdk } from '../../bkvision';

import {
  getCsrfToken,
  setCsrfToken,
} from './csrf';

const api = 'https://api.example.com/audit';

function expect(actual: unknown, expected: unknown, message: string) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(message);
  }
}

Object.defineProperty(globalThis, 'window', {
  value: {
    location: new URL('https://web.example.com/'),
    BkVisionSDK: {},
    PROJECT_CONFIG: { AJAX_URL_PREFIX: api },
  },
});
Object.defineProperty(globalThis, 'document', { value: { cookie: '' } });

setCsrfToken('exampleToken');
expect(getCsrfToken(`${api}/api/v1/items/`, 'POST'), 'exampleToken', 'Audit POST should use the token unchanged');
expect(getCsrfToken(`${api}/api/v1/items/`, 'GET'), undefined, 'Safe requests should omit the token');
expect(getCsrfToken('https://other.example.com/items/', 'POST'), undefined, 'Other origins should omit the token');

async function testBkVision() {
  expect(document.cookie, '', 'Regular requests should not create a BKVision cookie');
  await loadBkVisionSdk();
  const name = 'bk-audit_bkvision_csrf';
  expect(window.csrf_cookie_name, name, 'The SDK should use its dedicated cookie');
  expect(document.cookie.split(';')[0], `${name}=exampleToken`, 'The SDK should receive the session token');
  expect(/; secure/i.test(document.cookie), true, 'HTTPS should set Secure');
  expect(/; path=\//i.test(document.cookie), true, 'All report routes should share the cookie');
  expect(/; samesite=lax/i.test(document.cookie), true, 'The cookie should use SameSite=Lax');
  expect(/; (domain|expires|max-age)=/i.test(document.cookie), false, 'Use a host-only session cookie');

  window.location.protocol = 'http:';
  setCsrfToken('updatedToken');
  await loadBkVisionSdk();
  expect(document.cookie.split(';')[0], `${name}=updatedToken`, 'Cached SDK should use the updated token');
  expect(/; secure/i.test(document.cookie), false, 'Local HTTP should work without Secure');

  setCsrfToken(undefined);
  await loadBkVisionSdk();
  expect(document.cookie.split(';')[0], `${name}=`, 'Do not reuse a stale token');
  expect(/; expires=/i.test(document.cookie), true, 'Remove the stale cookie');
}

testBkVision();

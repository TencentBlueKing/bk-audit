import Cookie from 'js-cookie';

export const csrfHeader = 'X-CSRFToken';

const safeMethods = new Set(['GET', 'HEAD', 'OPTIONS', 'TRACE']);
let csrfToken: string | undefined;

export const setCsrfToken = (token: string | undefined) => {
  csrfToken = token;
};

const getApiUrl = () => new URL(window.PROJECT_CONFIG.AJAX_URL_PREFIX, window.location.href);

export const getCsrfToken = (url: string, method: string) => {
  if (
    csrfToken && !safeMethods.has(method.toUpperCase())
    && new URL(url, window.location.href).origin === getApiUrl().origin
  ) {
    return csrfToken;
  }
};

// BKVision reads its own request header from the configured page cookie.
export const configureBkVisionCsrf = () => {
  const name = 'bk-audit_bkvision_csrf';
  window.csrf_cookie_name = name;
  const options = { path: '/', sameSite: 'Lax', secure: window.location.protocol === 'https:' };
  if (csrfToken) {
    Cookie.set(name, csrfToken, options);
  } else {
    Cookie.remove(name, options);
  }
};

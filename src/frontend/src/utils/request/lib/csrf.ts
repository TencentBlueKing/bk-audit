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

export const installBkVisionCsrf = () => {
  // BKVision maintains its own Axios instance and does not expose a request interceptor.
  const apiUrl = getApiUrl();
  const path = `${apiUrl.pathname.replace(/\/$/, '')}/bkvision/`;
  const requests = new WeakSet<XMLHttpRequest>();
  const xhr = XMLHttpRequest.prototype;
  const { open, send, setRequestHeader } = xhr;

  xhr.open = function (
    method: string,
    url: string | URL,
    async: boolean = true,
    username?: string | null,
    password?: string | null,
  ) {
    open.call(this, method, url, async, username, password);
    requests.delete(this);
    const target = new URL(url, window.location.href);
    if (!safeMethods.has(method.toUpperCase()) && target.origin === apiUrl.origin && target.pathname.startsWith(path)) {
      requests.add(this);
    }
  };

  xhr.setRequestHeader = function (name, value) {
    // The SDK reads a CSRF cookie. Send the current session token once in send().
    if (requests.has(this) && name.toLowerCase() === csrfHeader.toLowerCase()) {
      return;
    }
    setRequestHeader.call(this, name, value);
  };

  xhr.send = function (body) {
    if (requests.delete(this) && csrfToken) {
      setRequestHeader.call(this, csrfHeader, csrfToken);
    }
    send.call(this, body);
  };
};

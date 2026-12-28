import { Button, Notify } from 'bkui-vue';
import { h } from 'vue';

import i18n from '@language/index.js';

import './check-version.css';

const CHECK_INTERVAL = 5 * 60 * 1000;
const VERSION_PATTERN = /^[0-9a-f]{32}$/i;

let staticVersion = '';
let timerId: ReturnType<typeof setTimeout> | null = null;
let hasShownConfirm = false;

const versionUrl = () => {
  const base = import.meta.env.BASE_URL || '/';
  const normalized = base.endsWith('/') ? base : `${base}/`;
  return `${normalized}static_version.txt`;
};

const clearVersionTimer = () => {
  if (timerId !== null) {
    clearTimeout(timerId);
    timerId = null;
  }
};

export const checkForNewVersion = (checkInterval = CHECK_INTERVAL) => {
  clearVersionTimer();
  timerId = setTimeout(async () => {
    try {
      const recheck = await fetchStaticVersion(false);
      if (recheck) {
        checkForNewVersion(checkInterval);
      }
    } catch {
      checkForNewVersion(checkInterval);
    }
  }, checkInterval);
};

const fetchStaticVersion = async (shouldClearTimer = true) => {
  if (shouldClearTimer) {
    clearVersionTimer();
  }
  if (hasShownConfirm) {
    return false;
  }

  const response = await fetch(versionUrl(), { cache: 'no-store' });
  if (!response.ok) {
    throw new Error('static version unavailable');
  }
  const newVersion = (await response.text()).trim();
  if (!VERSION_PATTERN.test(newVersion)) {
    throw new Error('static version invalid');
  }

  if (!staticVersion) {
    staticVersion = newVersion;
    return true;
  }
  if (staticVersion !== newVersion) {
    return promptForReload();
  }
  return true;
};

const closeVersionNotify = () => {
  const nodes = document.querySelectorAll('.check-version-wrapper');
  const current = nodes[nodes.length - 1];
  const closer = current?.querySelector('.bk-notify-close');
  if (closer instanceof HTMLElement) {
    closer.click();
  }
};

const promptForReload = () => {
  if (hasShownConfirm) {
    return Promise.resolve(false);
  }
  document.removeEventListener('visibilitychange', handleVisibilityChange);
  hasShownConfirm = true;

  const { t } = i18n.global;

  return new Promise<boolean>((resolve) => {
    let settled = false;
    const resume = () => {
      if (settled) {
        return;
      }
      settled = true;
      hasShownConfirm = false;
      document.addEventListener('visibilitychange', handleVisibilityChange);
      resolve(true);
    };

    Notify({
      title: t('审计版本已更新'),
      message: h('div', { class: 'check-version-txt' }, [
        h('div', t('建议「刷新页面」体验新的特性，「暂不刷新」可能会遇到未知异常，可手动刷新解决。')),
        h('div', { class: 'check-version-btn' }, [
          h(Button, {
            theme: 'primary',
            size: 'small',
            onClick: () => {
              window.location.reload();
            },
          }, {
            default: () => t('刷新页面'),
          }),
          h(Button, {
            size: 'small',
            onClick: () => {
              closeVersionNotify();
            },
          }, {
            default: () => t('暂不刷新'),
          }),
          // 「查看新特性」暂不提供，也不读取发布文档链接。
        ]),
      ]),
      delay: 0,
      offsetY: 46,
      extCls: 'check-version-wrapper',
      onClose: resume,
    });

    document.querySelectorAll('.bk-notify').forEach((node) => {
      if (!node.classList.contains('check-version-wrapper')
        && node.querySelector('.check-version-txt')) {
        node.classList.add('check-version-wrapper');
      }
    });
  });
};

const handleVisibilityChange = () => {
  if (!hasShownConfirm && document.visibilityState === 'visible') {
    fetchStaticVersion()
      .catch(() => false)
      .finally(() => checkForNewVersion());
  } else {
    clearVersionTimer();
  }
};

export const useCheckVersion = () => {
  document.addEventListener('visibilitychange', handleVisibilityChange);
  fetchStaticVersion()
    .catch(() => false)
    .finally(() => checkForNewVersion());
};

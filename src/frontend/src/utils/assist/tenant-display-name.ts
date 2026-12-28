import type Config from '@model/root/config';

type ReadyListener = (ready: boolean) => void;

let tenantDisplayNameReady = false;
const readyListeners = new Set<ReadyListener>();

const setTenantDisplayNameReady = (ready: boolean) => {
  if (tenantDisplayNameReady === ready) {
    return;
  }
  tenantDisplayNameReady = ready;
  readyListeners.forEach(listener => listener(ready));
};

export const isTenantDisplayNameReady = () => tenantDisplayNameReady;

// 通知变量（如 $OPERATOR）和空值占位符不是用户账号。
export const isDisplayableUserId = (id: string) => !!id && !id.startsWith('$') && id !== '-' && id !== '--';

export const subscribeTenantDisplayNameReady = (listener: ReadyListener) => {
  readyListeners.add(listener);
  return () => {
    readyListeners.delete(listener);
  };
};

/** 配置完成后才渲染自定义元素；缺少配置或加载失败时保留原账号展示。 */
export async function configureTenantDisplayName(config?: Config['tenant_config']) {
  if (config?.BKPAAS_MULTI_TENANT_MODE !== true
    || !config.BK_TENANT_ID
    || !/^https:\/\//i.test(config.BK_USER_WEB_APIGW_URL)) {
    setTenantDisplayNameReady(false);
    return false;
  }
  try {
    const { default: BkUserDisplayName } = await import('@blueking/bk-user-display-name');
    BkUserDisplayName.configure({
      tenantId: config.BK_TENANT_ID,
      apiBaseUrl: config.BK_USER_WEB_APIGW_URL,
    });
    setTenantDisplayNameReady(true);
    return true;
  } catch {
    setTenantDisplayNameReady(false);
    return false;
  }
}

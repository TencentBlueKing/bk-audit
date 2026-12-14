/* eslint-env node, es2020 */
import { build } from 'esbuild';
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

// 保留真实 service、source 和用户模型，只替换审计 HTTP 客户端。
let service;
before(async () => {
  const { outputFiles: [bundle] } = await build({
    entryPoints: ['src/domain/service/meta-manage.ts'],
    bundle: true,
    format: 'esm',
    platform: 'node',
    write: false,
    plugins: [{
      name: 'audit-http',
      setup(builder) {
        builder.onResolve({ filter: /^@utils\/request$/ }, () => ({ path: 'http', namespace: 'test' }));
        builder.onLoad({ filter: /.*/, namespace: 'test' }, () => ({
          contents: 'export default { get: (...args) => globalThis.auditGet(...args) }',
        }));
      },
    }],
  });
  const bundleModule = await import(`data:text/javascript;base64,${Buffer.from(bundle.contents).toString('base64')}`);
  service = bundleModule.default;
});
const tenant = {
  BKPAAS_MULTI_TENANT_MODE: true,
  BK_USER_WEB_APIGW_URL: 'https://gateway.example.test/bk-user-web/prod/',
  BK_TENANT_ID: 'lingxi',
};
globalThis.window = { PROJECT_CONFIG: { NAMESPACE: 'default' } };
const configure = (config) => {
  globalThis.sessionStorage = { getItem: () => JSON.stringify({ tenant_config: config }) };
};
globalThis.auditGet = async (url, { params }) => {
  assert.equal(url, '/api/v1/meta/namespaces/default/user_manage/list_users/');
  assert.equal(params.page_size, 30);
  return { data: { count: 1, results: [{ id: 7, username: 'alice', display_name: 'Alice', bk_username: 'other' }] } };
};

test('多租户用当前登录态检索，按 bk_username 筛选，不拼接内部 ID', async (t) => {
  configure(tenant);
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(String(url), 'https://gateway.example.test/bk-user-web/prod/api/v3/open-web/tenant/users/-/search/?keyword=a%26b');
    assert.equal(options.credentials, 'include');
    assert.equal(options.headers['X-Bk-Tenant-Id'], 'lingxi');
    return Response.json({ data: [{ bk_username: 'uid1', login_name: 'alice', display_name: 'alice(Alice)' }] });
  });
  const { results } = await service.fetchUserList({ fuzzy_lookups: 'a&b', page_size: 30 });
  assert.deepEqual(results.map(u => [u.id, u.username, u.label]), [['uid1', 'uid1', 'alice(Alice)']]);
});

test('多租户无匹配时不回退到全员列表', async (t) => {
  configure(tenant);
  t.mock.method(globalThis, 'fetch', async () => Response.json({ data: [] }));
  assert.deepEqual(await service.fetchUserList({ fuzzy_lookups: 'unknown', page_size: 30 }), { count: 0, results: [] });
});

test('单租户继续走审计接口，保留数字 ID 和原展示格式', async () => {
  configure({ ...tenant, BKPAAS_MULTI_TENANT_MODE: false });
  const { results } = await service.fetchUserList({ fuzzy_lookups: 'ali', page_size: 30 });
  assert.deepEqual(results.map(u => [u.id, u.username, u.label]), [[7, 'alice', 'alice(Alice)']]);
});

test('多租户不带关键词的分页读取仍走审计接口', async () => {
  configure(tenant);
  const { results } = await service.fetchUserList({ page_size: 30 });
  assert.equal(results[0].id, 7);
});

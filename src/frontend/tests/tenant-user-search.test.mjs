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

test('多租户空关键词不请求人员搜索或用户列表', async (t) => {
  configure(tenant);
  t.mock.method(globalThis, 'auditGet', () => assert.fail('不应请求审计列表'));
  t.mock.method(globalThis, 'fetch', () => assert.fail('不应请求人员搜索'));
  for (const params of [{}, { page: 2, page_size: 30 }, { fuzzy_lookups: '   ' }]) {
    assert.deepEqual(await service.fetchUserList(params), { count: 0, results: [] });
  }
});

test('单租户不带关键词的分页读取仍走审计接口', async () => {
  configure({ ...tenant, BKPAAS_MULTI_TENANT_MODE: false });
  const { results } = await service.fetchUserList({ page_size: 30 });
  assert.equal(results[0].id, 7);
});

test('多租户详情精确匹配操作人，前端查组织，后端只查上级', async (t) => {
  configure(tenant);
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    const request = new URL(url);
    assert.equal(request.pathname, '/bk-user-web/prod/api/v3/open-web/tenant/users/-/lookup/');
    assert.deepEqual(Object.fromEntries(request.searchParams), {
      lookup_fields: 'bk_username', lookups: 'uid1', with_organization_paths: 'true',
    });
    assert.equal(options.credentials, 'include');
    assert.equal(options.headers['X-Bk-Tenant-Id'], 'lingxi');
    return Response.json({ data: [
      { bk_username: 'other', display_name: 'Other' },
      { bk_username: 'uid1', display_name: 'alice(Alice)', organization_paths: ['A/B'] },
    ] });
  });
  t.mock.method(globalThis, 'auditGet', async (url, { params }) => {
    assert.equal(url, '/api/v1/meta/namespaces/default/user_manage/retrieve_user/');
    assert.deepEqual(params, { id: 'uid1', fields: 'leader' });
    return { data: { leader: [{ username: 'uid2', display_name: 'bob(Bob)' }] } };
  });
  const user = await service.fetchRetrieveUser({ id: 'uid1' });
  assert.deepEqual([user.name, user.departmentText, user.leaders], ['alice(Alice)', 'A/B', 'bob(Bob)']);
});

test('用户未命中或上级请求失败时不串用其他人的展示信息', async (t) => {
  configure(tenant);
  t.mock.method(globalThis, 'fetch', async () => Response.json({ data: [
    { bk_username: 'other', display_name: 'Other', organization_paths: ['Other'] },
  ] }));
  t.mock.method(globalThis, 'auditGet', async () => { throw new Error('unavailable'); });
  const user = await service.fetchRetrieveUser({ id: 'uid1' });
  assert.deepEqual([user.name, user.departmentText, user.leaders], ['uid1', undefined, undefined]);
});

test('单租户详情仍由审计接口提供', async (t) => {
  configure({ ...tenant, BKPAAS_MULTI_TENANT_MODE: false });
  t.mock.method(globalThis, 'fetch', () => assert.fail('不应请求用户网关'));
  t.mock.method(globalThis, 'auditGet', async (url, { params }) => {
    assert.deepEqual(params, { id: 'alice' });
    return { data: { username: 'alice', display_name: 'Alice', departments: [{ full_name: 'A' }] } };
  });
  const user = await service.fetchRetrieveUser({ id: 'alice' });
  assert.deepEqual([user.name, user.departmentText], ['alice(Alice)', 'A']);
});

/* eslint-env node, es2020 */
import { build } from 'esbuild';
import assert from 'node:assert/strict';
import { test } from 'node:test';

const { outputFiles: [bundle] } = await build({
  stdin: {
    contents: `
      export * from './src/views/risk-manage/manual-strategy';
      export { default as StrategyInfo } from './src/domain/model/risk/strategy-info';
    `,
    resolveDir: process.cwd(),
  },
  bundle: true,
  format: 'esm',
  platform: 'node',
  write: false,
});
const { toManualStrategyOption, getAddEventDisabledReason, StrategyInfo } = await import(
  `data:text/javascript;base64,${Buffer.from(bundle.contents).toString('base64')}`
);

test('all-risk options preserve the strategy status and never assume running', () => {
  const item = { label: 'rule', value: 12 };
  for (const status of ['running', 'disabled', 'draft', undefined]) {
    assert.deepEqual(toManualStrategyOption({ ...item, status }), {
      strategy_id: 12, strategy_name: 'rule', status,
    });
  }
  assert.notEqual(toManualStrategyOption(item).status, 'running');
});

test('risk status stays separate from the strategy status used by both event entry points', () => {
  const detail = { status: 'await_deal', ...new StrategyInfo({ strategy_status: 'disabled' }) };
  assert.equal(detail.status, 'await_deal');
  assert.equal(getAddEventDisabledReason(detail.strategy_status), '该策略已停用，暂不支持新增关联事件');
  assert.match(getAddEventDisabledReason('draft'), /草稿/);
  assert.match(getAddEventDisabledReason(), /未获取/);
  assert.equal(getAddEventDisabledReason('running'), '');
});

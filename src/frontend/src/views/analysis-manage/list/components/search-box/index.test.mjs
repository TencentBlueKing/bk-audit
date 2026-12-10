/* eslint-disable vue/one-component-per-file -- The fixture mounts both form modes and their dropdowns. */
import { transformSync } from 'esbuild';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';
import { runInThisContext } from 'node:vm';
import {
  createRenderer, defineComponent, h, nextTick, onMounted,
} from 'vue';
import { compileScript, parse } from 'vue/compiler-sfc';

const requireFromTest = createRequire(import.meta.url);

function loadSearchBox(renderKey) {
  const source = readFileSync(new URL('./index.vue', import.meta.url), 'utf8');
  const { descriptor } = parse(source, { filename: 'index.vue' });
  const { content } = compileScript(descriptor, { id: 'search-box', inlineTemplate: true });
  const { code } = transformSync(content, { loader: 'ts', format: 'cjs' });
  const imports = {
    '@hooks/use-url-search': () => ({
      getSearchParams: () => ({}),
      getSearchParamsPost: () => ({}),
      appendSearchParams: () => {},
    }),
    './components/render-field-config/config': {},
    './components/render-key.vue': renderKey,
    './components/render-value/index.vue': defineComponent({ render: () => h('div') }),
  };
  const module = { exports: {} };
  const evaluate = runInThisContext(`(function (module, require) { ${code}\n })`);
  evaluate(module, id => imports[id] ?? requireFromTest(id));
  return module.exports.default;
}

test('折叠时切换场景，重新展开会加载新场景的三个下拉', async () => {
  const fields = ['system_id', 'action_id', 'resource_type_id'];
  const fieldConfig = new Set(fields);
  const requestedOptions = [];
  let scene = 'scene-a';
  const Dropdown = defineComponent({
    props: { field: { type: String, required: true } },
    setup(props) {
      onMounted(() => requestedOptions.push([props.field, scene]));
      return () => h('div');
    },
  });
  const RenderKey = defineComponent({
    setup(_, { expose }) {
      const defaultFields = new Set(fieldConfig);
      expose({
        resetFieldConfig() {
          fieldConfig.forEach((field) => {
            if (!defaultFields.has(field)) fieldConfig.delete(field);
          });
        },
      });
      return () => h('div', [...defaultFields].map(field => h(Dropdown, { key: field, field })));
    },
  });
  const parents = new WeakMap();
  const clickHandlers = new WeakMap();
  let toggle;
  const renderer = createRenderer({
    createElement: () => ({}),
    createText: () => ({}),
    createComment: () => ({}),
    setText() {},
    setElementText() {},
    insert(node, parent) {
      parents.set(node, parent);
    },
    remove(node) {
      parents.delete(node);
    },
    parentNode: node => parents.get(node),
    nextSibling: () => null,
    patchProp(node, key, previous, value) {
      if (key === 'onClick') {
        clickHandlers.set(node, value);
      }
      if (key === 'class' && value?.includes('panel-toggle-btn')) {
        toggle = node;
      }
    },
  });

  const app = renderer.createApp(loadSearchBox(RenderKey));
  app.component('AuditIcon', () => null);
  const searchBox = app.mount({});
  const togglePanel = async () => {
    clickHandlers.get(toggle)();
    await nextTick();
  };
  const expectedOptions = id => fields.map(field => [field, id]);
  try {
    assert.deepEqual(requestedOptions, expectedOptions('scene-a'));
    fieldConfig.add('custom_field');
    fieldConfig.add('favourite_field');
    await togglePanel();
    await togglePanel();
    assert.deepEqual(requestedOptions, expectedOptions('scene-a'), '同一场景折叠展开时应保留已加载选项');
    assert.deepEqual([...fieldConfig], [...fields, 'custom_field', 'favourite_field']);

    await togglePanel();
    scene = 'scene-b';
    searchBox.clearValue();
    await nextTick();
    assert.deepEqual(requestedOptions, expectedOptions('scene-a'), '折叠状态下应延迟加载展开表单');
    assert.deepEqual([...fieldConfig], fields, '重建缓存前应清理旧场景的自定义和收藏字段');

    await togglePanel();
    assert.deepEqual(requestedOptions, [...expectedOptions('scene-a'), ...expectedOptions('scene-b')]);
  } finally {
    app.unmount();
  }
});

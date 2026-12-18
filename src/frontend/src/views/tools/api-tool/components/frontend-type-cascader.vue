<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on an "AS IS" BASIS,
  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
  See the License for the specific language governing permissions and limitations under the License.
-->
<template>
  <bk-cascader
    class="type-cascader"
    :clearable="false"
    :list="options"
    :model-value="selectedPath"
    scroll-width="180"
    trigger="click"
    @update:model-value="onChange">
    <template #trigger="{ isShow }">
      <div
        class="type-trigger"
        :class="{ 'is-pending': pending, 'is-open': isShow }">
        <panel-state
          :open="isShow"
          @close="emit('blur')"
          @open="emit('focus')" />
        <span class="type-trigger-text">
          <span>{{ primaryLabel }}</span>
          <span
            v-if="secondaryLabel"
            class="type-trigger-sub">{{ secondaryLabel }}</span>
        </span>
        <audit-icon
          class="type-trigger-arrow"
          type="angle-line-down" />
      </div>
    </template>
    <template #default="scope">
      <span
        class="type-option"
        v-bk-tooltips="optionTip(scope) ? {
          content: optionTip(scope),
          placement: 'right',
        } : { disabled: true }">
        <span class="type-option-name">{{ optionName(scope) }}</span>
      </span>
    </template>
  </bk-cascader>
</template>
<script setup lang="ts">
  import { computed, defineComponent, h, ref, watch } from 'vue';

  import type { DataSourceInfo } from '@model/tool/tool-manage-types';

  import { bindingPending, buildParamBindings, businessParams, paramLabel, schemaRequiresPerson, timeRangeRawName } from '../selector-link';
  import type { SelectorBinding } from '../ui-extension';

  interface ParamRow {
    raw_name?: string;
    var_name?: string;
    display_name?: string;
    field_category?: string;
    selector_binding?: SelectorBinding;
    default_value?: unknown;
    value?: unknown;
  }

  interface CascaderOption {
    id: string;
    name: string;
    disabled?: boolean;
    tip?: string;
    children?: CascaderOption[];
  }

  const props = defineProps<{
    fieldCategory: string;
    binding?: SelectorBinding | null;
    params: ParamRow[];
    selfKey: string;
    dataSources?: DataSourceInfo[];
  }>();

  const emit = defineEmits<{
    (e: 'change', payload: { fieldCategory: string; binding: SelectorBinding | null }): void;
    (e: 'focus'): void;
    (e: 'blur'): void;
  }>();

  const PanelState = defineComponent({
    props: { open: { type: Boolean, default: false } },
    emits: ['open', 'close'],
    setup(stateProps, { emit: emitState }) {
      const opened = ref(false);
      watch(() => stateProps.open, (open) => {
        if (open && !opened.value) emitState('open');
        if (!open && opened.value) emitState('close');
        opened.value = open;
      }, { immediate: true });
      return () => h('span', { class: 'type-panel-state', style: 'display: none' });
    },
  });

  const optionData = (scope: { data?: CascaderOption; node?: { data?: CascaderOption } }) => scope?.data || scope?.node?.data;
  const optionTip = (scope: { data?: CascaderOption; node?: { data?: CascaderOption } }) => optionData(scope)?.tip || '';
  const optionName = (scope: { data?: CascaderOption; node?: { data?: CascaderOption; name?: string } }) => (
    optionData(scope)?.name || scope?.node?.name || ''
  );

  const basicTypes = [
    { value: 'input', label: '输入框' },
    { value: 'number_input', label: '数字输入框' },
    { value: 'person_select', label: '人员选择器(多选)' },
    { value: 'single_person_select', label: '人员选择器(单选)' },
    { value: 'time_range_select', label: '时间范围选择器' },
    { value: 'time_select', label: '时间选择器' },
  ];

  const self = computed(() => props.params.find(item => (item.raw_name || item.var_name) === props.selfKey) || {
    field_category: props.fieldCategory,
    selector_binding: props.binding || {},
  });
  const pending = computed(() => bindingPending({
    ...self.value,
    field_category: props.fieldCategory,
    selector_binding: props.binding || {},
  }, props.params));
  const personOptions = computed(() => props.params
    .map((item, index) => ({ item, index }))
    .filter(({ item, index }) => (
      (item.field_category === 'person_select' || item.field_category === 'single_person_select')
      && (item.raw_name || item.var_name || String(index)) !== props.selfKey
    ))
    .map(({ item, index }) => {
      const displayName = String(item.display_name || '').trim();
      const paramName = String(item.var_name || '').trim();
      return {
        key: item.raw_name || item.var_name || String(index),
        label: paramLabel(item),
        displayName,
        paramName,
        // 列表里优先显示名，没有显示名再用参数名。参数名为空不影响是否可选。
        shown: displayName || paramName,
        single: item.field_category === 'single_person_select',
      };
    }));
  const businessOptions = computed(() => businessParams(props.params, props.selfKey).map(item => ({
    key: item.raw_name || item.var_name || '',
    label: paramLabel(item),
  })));

  const isAccountSource = (source: DataSourceInfo) => (source.parameter_schema || []).some(item => item.source?.kind === 'platform');
  const businessSources = computed(() => (props.dataSources || []).filter(source => !isAccountSource(source)));
  const accountSources = computed(() => (props.dataSources || []).filter(source => isAccountSource(source)));

  const businessChildren = (): CascaderOption[] => {
    const sources = businessSources.value;
    if (!sources.length) {
      return [{
        id: '__empty',
        name: '当前范围没有可用数据源',
        disabled: true,
        tip: '当前范围没有可用数据源',
      }];
    }
    const allNode: CascaderOption = sources.length === 1
      ? { id: `all:${sources[0].uid}`, name: '全部游戏业务' }
      : {
        id: 'all',
        name: '全部游戏业务',
        children: sources.map(source => ({ id: `all:${source.uid}`, name: source.name })),
      };
    // 游戏业务只能关联单选人员。多选不出现在可选列表里。
    const persons = personOptions.value.filter(item => item.single).map(item => ({
      id: `person:${item.key}`,
      name: item.displayName ? `按人员筛选-${item.displayName}` : (item.shown || '人员选择器'),
      disabled: !item.displayName,
      tip: item.displayName ? '' : '请先配置显示名',
    }));
    return [allNode, ...persons];
  };

  const accountChildren = (): CascaderOption[] => {
    if (!businessOptions.value.length) {
      return [{
        id: '__empty',
        name: '待关联业务',
        disabled: true,
        tip: '待关联业务',
      }];
    }
    const sources = accountSources.value;
    if (!sources.length) {
      return [{
        id: '__empty',
        name: '当前范围没有可用数据源',
        disabled: true,
        tip: '当前范围没有可用数据源',
      }];
    }
    const leaves = (source: DataSourceInfo) => businessOptions.value.map((item) => {
      const business = props.params.find(row => (row.raw_name || row.var_name) === item.key);
      const personRaw = business?.selector_binding?.mode === 'by_person'
        ? (business.selector_binding.source_raw_name || '')
        : '';
      const person = props.params.find(row => (row.raw_name || row.var_name) === personRaw);
      const multiPerson = Boolean(personRaw) && person?.field_category !== 'single_person_select';
      const needsPerson = schemaRequiresPerson(source.parameter_schema);
      const unlinkedPerson = needsPerson && business?.selector_binding?.mode !== 'by_person';
      return {
        id: `${source.uid}:${item.key}`,
        name: item.label,
        disabled: multiPerson || unlinkedPerson,
        tip: multiPerson ? '不支持多选人员选择器' : (unlinkedPerson ? '未关联人员的业务选择器无法使用' : ''),
      };
    });
    if (sources.length === 1) return leaves(sources[0]);
    return sources.map(source => ({
      id: source.uid,
      name: source.name,
      children: leaves(source),
    }));
  };

  const bindingsFor = (
    source: DataSourceInfo | undefined,
    picked: { personRaw?: string; platformRaw?: string },
  ) => buildParamBindings(source?.parameter_schema, {
    ...picked,
    timeRaw: timeRangeRawName(props.params, props.selfKey),
  });

  const options = computed<CascaderOption[]>(() => [
    ...basicTypes.map(item => ({ id: item.value, name: item.label })),
    { id: 'game_business', name: '游戏业务选择器', children: businessChildren() },
    { id: 'game_account', name: '游戏账号选择器', children: accountChildren() },
  ]);

  const selectedPath = computed(() => {
    if (props.fieldCategory === 'game_business') {
      const uid = props.binding?.data_source_uid || '';
      if (props.binding?.mode === 'by_person') {
        return ['game_business', `person:${props.binding.source_raw_name || ''}`];
      }
      const allId = `all:${uid}`;
      return businessSources.value.length > 1
        ? ['game_business', 'all', allId]
        : ['game_business', allId];
    }
    if (props.fieldCategory === 'game_account') {
      const uid = props.binding?.data_source_uid || '';
      const sourceRaw = props.binding?.source_raw_name || '';
      const leaf = `${uid}:${sourceRaw}`;
      return accountSources.value.length > 1
        ? ['game_account', uid, leaf]
        : ['game_account', leaf];
    }
    return [props.fieldCategory || 'input'];
  });

  const primaryLabel = computed(() => {
    if (props.fieldCategory === 'game_business') return '游戏业务选择器';
    if (props.fieldCategory === 'game_account') return '游戏账号选择器';
    if (props.fieldCategory === 'person_select' || props.fieldCategory === 'single_person_select') return '人员选择器';
    return basicTypes.find(item => item.value === props.fieldCategory)?.label || '输入框';
  });
  const secondaryLabel = computed(() => {
    if (props.fieldCategory === 'person_select') return '(多选)';
    if (props.fieldCategory === 'single_person_select') return '(单选)';
    if (props.fieldCategory === 'game_business') {
      if (bindingPending({
        field_category: props.fieldCategory,
        selector_binding: props.binding || {},
      }, props.params)) return '待关联人员';
      if (props.binding?.mode === 'by_person') {
        const linked = personOptions.value.find(item => item.key === props.binding?.source_raw_name);
        if (!linked) return '待关联人员';
        return linked.displayName ? `按人员筛选-${linked.displayName}` : (linked.shown || '待关联人员');
      }
      if (props.binding?.data_source_uid) return '全部游戏业务';
      return '待选择数据源';
    }
    if (props.fieldCategory !== 'game_account') return '';
    const linked = businessOptions.value.find(item => item.key === props.binding?.source_raw_name);
    if (!props.binding?.source_raw_name || !linked) return '待关联业务';
    const source = accountSources.value.find(item => item.uid === props.binding?.data_source_uid);
    if (!source) return '待关联业务';
    return `${source.name} / ${linked.label}`;
  });

  const onChange = (value: Array<string | number>) => {
    if (!Array.isArray(value)) return;
    const path = value.map(item => String(item));
    const current = selectedPath.value.map(item => String(item));
    const token = path[path.length - 1] || '';
    if (path[0] === 'game_business' && token.startsWith('person:')) {
      const personRaw = token.slice(7);
      const person = props.params.find(item => (item.raw_name || item.var_name) === personRaw);
      if (personRaw && person?.field_category !== 'single_person_select') {
        const source = businessSources.value.find(item => (
          item.parameter_schema?.some(field => field.source?.field_category === 'person_select' || field.source?.field_category === 'single_person_select')
        )) || businessSources.value[0];
        emit('change', {
          fieldCategory: 'game_business',
          binding: {
            mode: 'by_person',
            data_source_uid: props.binding?.data_source_uid || source?.uid || '',
            source_raw_name: '',
            param_bindings: {},
          },
        });
        return;
      }
    }
    if (path.length === current.length && path.every((item, index) => item === current[index])) return;
    if (!token || token === '__empty' || token === 'all' || token === 'by_person') return;
    if (path[0] === 'game_business' && token.startsWith('all:')) {
      const uid = token.slice(4);
      const source = businessSources.value.find(item => item.uid === uid);
      emit('change', {
        fieldCategory: 'game_business',
        binding: {
          mode: 'all',
          data_source_uid: uid,
          source_raw_name: '',
          param_bindings: bindingsFor(source, { personRaw: '' }).bindings,
        },
      });
      return;
    }
    if (path[0] === 'game_business' && token.startsWith('person:')) {
      const personRaw = token.slice(7);
      const person = props.params.find((item, index) => (
        (item.raw_name || item.var_name || String(index)) === personRaw
      ));
      if (person?.field_category !== 'single_person_select') return;
      if (!String(person.display_name || '').trim()) return;
      const source = businessSources.value.find(item => (
        item.parameter_schema?.some(field => field.source?.field_category === 'person_select' || field.source?.field_category === 'single_person_select')
      )) || businessSources.value[0];
      if (!source || !personRaw) return;
      emit('change', {
        fieldCategory: 'game_business',
        binding: {
          mode: 'by_person',
          data_source_uid: source.uid,
          source_raw_name: personRaw,
          param_bindings: bindingsFor(source, { personRaw }).bindings,
        },
      });
      return;
    }
    if (path[0] === 'game_account' && token.includes(':')) {
      const splitAt = token.indexOf(':');
      const uid = token.slice(0, splitAt);
      const businessRaw = token.slice(splitAt + 1);
      const source = accountSources.value.find(item => item.uid === uid);
      const business = props.params.find(item => (item.raw_name || item.var_name) === businessRaw);
      if (!source || !businessRaw) return;
      if (schemaRequiresPerson(source.parameter_schema) && business?.selector_binding?.mode !== 'by_person') return;
      const linkedPersonRaw = business?.selector_binding?.mode === 'by_person'
        ? (business.selector_binding.source_raw_name || '')
        : '';
      const linkedPerson = props.params.find(item => (item.raw_name || item.var_name) === linkedPersonRaw);
      if (linkedPersonRaw && linkedPerson?.field_category !== 'single_person_select') return;
      const personRaw = business?.selector_binding?.mode === 'by_person'
        ? (business.selector_binding.source_raw_name || '')
        : '';
      emit('change', {
        fieldCategory: 'game_account',
        binding: {
          mode: personRaw ? 'by_person' : 'all',
          data_source_uid: uid,
          source_raw_name: businessRaw,
          param_bindings: bindingsFor(source, { personRaw, platformRaw: businessRaw }).bindings,
        },
      });
      return;
    }
    if (path[0] && path[0] !== 'game_business' && path[0] !== 'game_account') {
      emit('change', { fieldCategory: path[0], binding: null });
    }
  };
</script>
<style lang="postcss" scoped>
  .type-cascader {
    width: 100%;
  }

  .type-panel-state {
    display: none;
  }

  .type-cascader :deep(.bk-cascader-wrapper),
  .type-cascader :deep(.bk-cascader) {
    width: 100%;
    background: transparent;
    border: 0;
    box-shadow: none;
  }

  .type-trigger {
    display: flex;
    align-items: center;
    justify-content: space-between;
    width: 100%;
    height: 42px;
    padding: 0 8px;
    font-size: 12px;
    line-height: 16px;
    cursor: pointer;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 0;
    outline: none;
    box-shadow: none;
  }

  .type-trigger:hover:not(.is-open) {
    border-color: var(--bk-theme-border-hover);
  }

  .type-trigger.is-open {
    border-color: var(--bk-theme-color-brand-2);
  }

  .type-trigger-text {
    display: flex;
    flex-direction: column;
    justify-content: center;
    overflow: hidden;
    line-height: 16px;
  }

  .type-trigger-sub {
    color: var(--bk-theme-text-weak);
  }

  .type-trigger.is-pending .type-trigger-sub {
    color: var(--bk-theme-status-danger-text);
  }

  .type-cascader :deep(.is-disabled) {
    pointer-events: auto;
    cursor: not-allowed;
  }

  .type-option {
    display: flex;
    flex: 1;
    align-items: center;
    width: 100%;
    min-width: 0;
    min-height: 32px;
  }

  .type-option-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .type-trigger-arrow {
    flex: none;
    margin-left: 4px;
    font-size: 12px;
  }
</style>

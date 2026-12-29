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
  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
  either express or implied. See the License for the
  specific language governing permissions and limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
-->
<template>
  <div
    class="bksec-var-panel"
    :class="{
      'is-single-line': singleLine,
      'has-aggregate': showAggregateColumn,
      'has-sample': showSampleColumn,
    }"
    data-testid="bksec-variable-picker"
    :style="panelStyle"
    @mousedown="keepFieldFocus">
    <div class="bksec-var-search">
      <audit-icon
        class="bksec-var-search-icon"
        type="search1" />
      <input
        v-model="keyword"
        class="bksec-var-search-input"
        :placeholder="searchPlaceholder || t('搜索变量名称或标识')">
    </div>
    <div
      v-if="groups.length"
      class="bksec-var-tabs"
      role="tablist">
      <button
        v-for="group in groups"
        :key="group.key"
        class="bksec-var-tab"
        :class="{ 'is-active': group.key === activeKey }"
        role="tab"
        type="button"
        @click="activeKey = group.key">
        <span>{{ t(group.label) }}</span>
        <span class="bksec-var-count">{{ filteredCount(group.key) }}</span>
      </button>
    </div>
    <div class="bksec-var-list">
      <div
        v-if="!activeItems.length"
        class="bksec-var-empty"
        data-testid="bksec-variable-empty">
        {{ t('暂无匹配的变量') }}
      </div>
      <div
        v-for="item in activeItems"
        :key="`${activeKey}-${item.token}`"
        class="bksec-var-row"
        @click="handleRowClick($event, item)">
        <span class="bksec-var-name">
          <show-tooltips-text
            class="bksec-var-label"
            :data="item.label"
            :line="1"
            placement="top" />
          <show-tooltips-text
            class="bksec-var-token"
            :data="item.insertText"
            :line="1"
            placement="top" />
        </span>
        <div
          v-if="showAggregateColumn"
          class="bksec-var-aggregate"
          :class="{ 'is-collect': collectOn(item) }"
          @click="guardAggregateEvent($event, item)"
          @mousedown="guardAggregateEvent($event, item)">
          <bk-select
            v-if="aggregateOn(item)"
            class="bksec-var-aggregate-select"
            :clearable="false"
            data-testid="bksec-variable-aggregate"
            :filterable="false"
            :loading="noticeAggregation ? false : aggregationLoading"
            :model-value="selectedAggregate(item)"
            :popover-options="aggregatePopoverOptions"
            size="small"
            @change="setAggregate(item, $event)">
            <bk-option
              v-for="option in aggregationOptions(item)"
              :id="option.id"
              :key="option.id"
              :name="aggregateOptionName(option)" />
          </bk-select>
          <bk-select
            v-if="collectOn(item)"
            class="bksec-var-delimiter-select"
            :clearable="false"
            data-testid="bksec-variable-delimiter"
            :filterable="false"
            :model-value="selectedDelimiter(item)"
            :popover-options="aggregatePopoverOptions"
            size="small"
            @change="setDelimiter(item, $event)">
            <bk-option
              :id="NOTICE_COLLECT_DELIMITER.id"
              :name="t(NOTICE_COLLECT_DELIMITER.name)" />
          </bk-select>
        </div>
        <span
          v-if="showSampleColumn"
          class="bksec-var-sample"
          :data-testid="sampleOn(item) ? 'bksec-variable-sample' : undefined">
          <show-tooltips-text
            v-if="sampleOn(item)"
            :data="displaySample(item.sample)"
            :line="1"
            placement="top" />
        </span>
        <span class="bksec-var-insert">{{ t('引用') }}</span>
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
  import { computed, ref, watch, type CSSProperties } from 'vue';
  import { useI18n } from 'vue-i18n';

  import StrategyManageService from '@service/strategy-manage';

  import useRequest from '@hooks/use-request';

  import ShowTooltipsText from '@/components/show-tooltips-text/index.vue';

  import {
    NOTICE_COLLECT_DELIMITER,
    defaultNoticeAggregationId,
    insertNoticeEventAggregate,
    noticeAggregationOptions,
    type NoticeAggregateOption,
  } from '@/components/notification-template/cite-aggregate';
  import { noticeEventFieldName } from '@/components/notification-template/cite-variables';

  import {
    type AggregationFunctionOption,
    type VariableGroup,
    type VariableItem,
    aggregationOptionsForField,
    defaultAggregationId,
    displaySample,
    insertTextWithAggregate,
    variableFlagOn,
  } from './variable-groups';

  interface Props {
    groups: VariableGroup[];
    /** 面板宽度。传入后按该宽度展示，字段名与表达式同一行 */
    width?: number | string;
    /** 字段名与表达式不换行，超出面板时横向滚动 */
    singleLine?: boolean;
    aggregationPreset?: 'api' | 'notice';
    searchPlaceholder?: string;
  }
  interface Emits {
    (e: 'insert', value: string): void;
  }

  const props = withDefaults(defineProps<Props>(), {
    width: undefined,
    singleLine: false,
    aggregationPreset: 'api',
    searchPlaceholder: '',
  });
  const noticeAggregation = computed(() => props.aggregationPreset === 'notice');
  const emit = defineEmits<Emits>();
  const panelStyle = computed<CSSProperties>(() => {
    if (props.width === undefined || props.width === '') return {};
    const width = typeof props.width === 'number' ? `${props.width}px` : props.width;
    return { width };
  });
  const { t } = useI18n();

  // 点变量、切换分组时不把焦点从字段输入框抢走，避免先失焦再插入。
  const keepFieldFocus = (event: MouseEvent) => {
    const target = event.target;
    if (!(target instanceof Element) || target.closest('input, textarea')) return;
    event.preventDefault();
  };
  const keyword = ref('');
  const activeKey = ref<VariableGroup['key']>('risk');
  const aggregateSelections = ref<Record<string, string>>({});
  const delimiterSelections = ref<Record<string, string>>({});
  const aggregatePopoverOptions = { boundary: 'parent' };

  const {
    data: aggregationLists,
    loading: aggregationLoading,
    run: fetchAggregationFunctions,
  } = useRequest<AggregationFunctionOption[]>(
    StrategyManageService.fetchAggregationFunctions,
    { defaultValue: [] },
  );

  const matchItem = (item: VariableGroup['items'][number], rule: RegExp) => (
    rule.test(item.label) || rule.test(item.token) || rule.test(item.insertText)
  );

  const filteredGroups = computed(() => {
    const text = keyword.value.trim();
    if (!text) return props.groups;
    const rule = new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i');
    return props.groups.map(group => ({
      ...group,
      items: group.items.filter(item => matchItem(item, rule)),
    }));
  });

  const filteredCount = (key: VariableGroup['key']) => (
    filteredGroups.value.find(group => group.key === key)?.items.length || 0
  );
  const activeGroup = computed(() => (
    filteredGroups.value.find(group => group.key === activeKey.value) || filteredGroups.value[0]
  ));
  const activeItems = computed(() => activeGroup.value?.items || []);

  const sampleOn = (item: VariableItem) => variableFlagOn(item.showSample, activeGroup.value?.showSample);
  const aggregateOn = (item: VariableItem) => variableFlagOn(
    item.showAggregate,
    activeGroup.value?.showAggregate,
  );
  const showSampleColumn = computed(() => activeItems.value.some(item => sampleOn(item)));
  const showAggregateColumn = computed(() => activeItems.value.some(item => aggregateOn(item)));
  const aggregateRequested = computed(() => props.groups.some(group => (
    group.showAggregate || group.items.some(item => item.showAggregate)
  )));

  const aggregationList = computed(() => (
    Array.isArray(aggregationLists.value) ? aggregationLists.value : []
  ));
  const aggregationOptions = (item: VariableItem) => (
    noticeAggregation.value
      ? noticeAggregationOptions(item.fieldType, eventFieldName(item))
      : aggregationOptionsForField(aggregationList.value, item.fieldType)
  );
  const aggregateOptionName = (option: AggregationFunctionOption | NoticeAggregateOption) => (
    noticeAggregation.value ? t(option.name) : `${option.name}(${option.id})`
  );
  const eventFieldName = (item: VariableItem) => noticeEventFieldName(item.token);
  const selectionKey = (item: VariableItem) => `${activeKey.value}:${item.token}`;
  const selectedAggregate = (item: VariableItem) => {
    const options = aggregationOptions(item);
    const saved = aggregateSelections.value[selectionKey(item)];
    if (saved && options.some(option => option.id === saved)) return saved;
    return noticeAggregation.value ? defaultNoticeAggregationId() : defaultAggregationId(options);
  };
  const setAggregate = (item: VariableItem, value: unknown) => {
    const id = typeof value === 'string' || typeof value === 'number' ? String(value) : '';
    if (!id) return;
    aggregateSelections.value = {
      ...aggregateSelections.value,
      [selectionKey(item)]: id,
    };
  };
  const collectOn = (item: VariableItem) => (
    noticeAggregation.value && aggregateOn(item) && selectedAggregate(item) === 'collect'
  );
  const selectedDelimiter = (item: VariableItem) => (
    delimiterSelections.value[selectionKey(item)] || NOTICE_COLLECT_DELIMITER.id
  );
  const setDelimiter = (item: VariableItem, value: unknown) => {
    const id = typeof value === 'string' || typeof value === 'number' ? String(value) : '';
    if (!id) return;
    delimiterSelections.value = {
      ...delimiterSelections.value,
      [selectionKey(item)]: id,
    };
  };
  const resolveInsert = (item: VariableItem) => {
    if (!aggregateOn(item)) return item.insertText;
    if (noticeAggregation.value) {
      return insertNoticeEventAggregate(
        item.insertText,
        selectedAggregate(item),
        item.fieldType,
        eventFieldName(item),
        selectedDelimiter(item),
      );
    }
    return insertTextWithAggregate(item.insertText, selectedAggregate(item));
  };
  const guardAggregateEvent = (event: MouseEvent, item: VariableItem) => {
    if (!aggregateOn(item)) return;
    event.stopPropagation();
  };
  const handleRowClick = (event: MouseEvent, item: VariableItem) => {
    if (event.target instanceof Element && event.target.closest('.bksec-var-aggregate')) return;
    emit('insert', resolveInsert(item));
  };

  watch(aggregateRequested, (enabled) => {
    if (noticeAggregation.value) return;
    if (enabled && !aggregationList.value.length) {
      fetchAggregationFunctions();
    }
  }, { immediate: true });

  watch(() => props.groups, (groups) => {
    if (!groups.some(group => group.key === activeKey.value)) {
      activeKey.value = groups[0]?.key || 'risk';
    }
  }, { immediate: true });
</script>
<style lang="postcss" scoped>
.bksec-var-panel {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-height: 360px;
  overflow: hidden;
  background: var(--bk-theme-surface-default);
}

.bksec-var-panel.is-single-line .bksec-var-list {
  display: grid;
  grid-template-columns: max-content max-content minmax(0, 1fr);
  column-gap: var(--bk-theme-space-16);
  align-items: center;
  width: 100%;
  overflow: auto;
}

.bksec-var-panel.is-single-line.has-sample .bksec-var-list,
.bksec-var-panel.is-single-line.has-aggregate .bksec-var-list {
  display: flex;
  flex-direction: column;
  overflow: auto;
}

.bksec-var-panel.is-single-line.has-sample:not(.has-aggregate) .bksec-var-row {
  display: grid;
  grid-column: auto;
  grid-template-columns: 300px 122px minmax(0, 1fr);
  width: 100%;
  padding: 0;
  gap: 0;
}

.bksec-var-panel.is-single-line.has-aggregate .bksec-var-row {
  display: grid;
  grid-column: auto;
  grid-template-columns: 205px 146px 46px 122px minmax(0, 1fr);
  width: 100%;
  padding: 0;
  gap: 0;
}

.bksec-var-panel.is-single-line.has-aggregate .bksec-var-sample {
  grid-column: 4;
}

.bksec-var-panel.is-single-line.has-sample .bksec-var-insert,
.bksec-var-panel.is-single-line.has-aggregate .bksec-var-insert {
  justify-self: end;
  padding-right: var(--bk-theme-space-12);
}

.bksec-var-panel.is-single-line.has-aggregate .bksec-var-insert {
  grid-column: 5;
}

.bksec-var-panel.is-single-line.has-sample .bksec-var-name,
.bksec-var-panel.is-single-line.has-aggregate .bksec-var-name {
  display: flex;
  min-width: 0;
  padding-left: var(--bk-theme-space-12);
  flex-wrap: nowrap;
  overflow: hidden;
}

.bksec-var-panel.is-single-line.has-sample .bksec-var-label,
.bksec-var-panel.is-single-line.has-aggregate .bksec-var-label,
.bksec-var-panel.is-single-line.has-sample .bksec-var-token,
.bksec-var-panel.is-single-line.has-aggregate .bksec-var-token {
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}

.bksec-var-panel.is-single-line.has-sample .bksec-var-label,
.bksec-var-panel.is-single-line.has-aggregate .bksec-var-label {
  padding-left: 0;
  flex: none;
}

.bksec-var-panel.is-single-line.has-sample .bksec-var-token,
.bksec-var-panel.is-single-line.has-aggregate .bksec-var-token {
  min-width: 0;
}

.bksec-var-panel.is-single-line .bksec-var-empty {
  grid-column: 1 / -1;
}

.bksec-var-panel.is-single-line .bksec-var-row {
  display: grid;
  grid-column: 1 / -1;
  grid-template-columns: subgrid;
  align-items: center;
  width: auto;
  min-height: var(--bk-theme-space-32);
  padding: 0;
  gap: 0;
}

.bksec-var-panel.is-single-line .bksec-var-row:hover {
  background: var(--bk-theme-surface-muted);
}

.bksec-var-panel.is-single-line .bksec-var-name {
  display: contents;
}

.bksec-var-panel.is-single-line .bksec-var-label,
.bksec-var-panel.is-single-line .bksec-var-token,
.bksec-var-panel.is-single-line .bksec-var-insert {
  white-space: nowrap;
  overflow-wrap: normal;
}

.bksec-var-panel.is-single-line .bksec-var-label {
  padding-left: var(--bk-theme-space-12);
}

.bksec-var-panel.is-single-line .bksec-var-insert {
  justify-self: end;
  padding-right: var(--bk-theme-space-12);
}

.bksec-var-list {
  min-height: 0;
  overflow: auto;
  flex: 1 1 auto;
}

.bksec-var-search {
  display: flex;
  margin: 0 var(--bk-theme-space-8);
  border-bottom: 1px solid var(--bk-theme-border-default);
  align-items: center;
  gap: var(--bk-theme-space-8);
  flex-shrink: 0;
}

.bksec-var-search-icon {
  font-size: var(--bk-theme-font-size-lg);
  color: var(--bk-theme-text-weak);
}

.bksec-var-search-input {
  width: 100%;
  height: 32px;
  padding: var(--bk-theme-space-6) 0;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-strong);
  background: transparent;
  border: 0;
  outline: none;
}

.bksec-var-search-input::placeholder {
  color: var(--bk-theme-text-disabled);
}

.bksec-var-tabs {
  display: flex;
  height: 32px;
  padding: var(--bk-theme-space-4);
  margin: var(--bk-theme-space-4) var(--bk-theme-space-8) 0;
  background: var(--bk-theme-surface-muted);
  border-radius: var(--bk-theme-control-radius);
  flex-shrink: 0;
}

.bksec-var-tab {
  display: flex;
  height: 24px;
  min-width: 0;
  padding: 0 var(--bk-theme-space-12);
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-default);
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--bk-theme-control-radius);
  flex: 1;
  align-items: center;
  justify-content: center;
  gap: var(--bk-theme-space-4);
}

.bksec-var-tab.is-active {
  color: var(--bk-theme-color-brand-2);
  background: var(--bk-theme-surface-default);
  box-shadow: var(--bk-theme-card-shadow-hover);
}

.bksec-var-count {
  display: inline-flex;
  height: 16px;
  padding: 0 var(--bk-theme-space-6);
  font-size: var(--bk-theme-font-size-mini);
  line-height: var(--bk-theme-line-height-mini);
  color: var(--bk-theme-text-default);
  background: var(--bk-theme-surface-default);
  border-radius: var(--bk-theme-message-radius);
  align-items: center;
}

.bksec-var-tab.is-active .bksec-var-count {
  color: var(--bk-theme-color-brand-1);
  background: var(--bk-theme-color-brand-6);
}

.bksec-var-empty {
  padding: var(--bk-theme-space-16) 0;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-weak);
  text-align: center;
}

.bksec-var-row {
  display: flex;
  width: 100%;
  padding: var(--bk-theme-space-6) var(--bk-theme-space-12);
  text-align: left;
  cursor: pointer;
  background: var(--bk-theme-surface-default);
  border: 0;
  align-items: center;
  gap: var(--bk-theme-space-8);
}

.bksec-var-row:hover {
  background: var(--bk-theme-surface-page);
}

.bksec-var-name {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-wrap: wrap;
  align-items: center;
  column-gap: var(--bk-theme-space-8);
}

.bksec-var-label,
.bksec-var-token {
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  overflow-wrap: anywhere;
}

.bksec-var-name :deep(.show-tooltips-text) {
  min-width: 0;
}

.bksec-var-label {
  color: var(--bk-theme-text-default);
}

.bksec-var-token {
  color: var(--bk-theme-text-weak);
}

.bksec-var-aggregate {
  display: flex;
  flex: none;
  width: 146px;
  align-items: center;
  gap: var(--bk-theme-space-6);
}

.bksec-var-aggregate-select,
.bksec-var-delimiter-select {
  width: 100%;
}

.bksec-var-aggregate.is-collect .bksec-var-aggregate-select {
  width: 84px;
}

.bksec-var-aggregate.is-collect .bksec-var-delimiter-select {
  width: 56px;
}

.bksec-var-aggregate.is-collect :deep(.bk-input--text) {
  padding-left: var(--bk-theme-space-4);
  padding-right: calc(var(--bk-theme-space-16) + var(--bk-theme-space-4));
}

.bksec-var-aggregate :deep(.bk-input),
.bksec-var-aggregate :deep(.bk-input--text) {
  background-color: var(--bk-theme-surface-soft);
}

.bksec-var-aggregate :deep(.angle-down) {
  background-color: transparent;
}

.bksec-var-aggregate :deep(.bk-input),
.bksec-var-aggregate :deep(.bk-input:hover:not(.is-disabled):not(.is-simplicity)),
.bksec-var-aggregate :deep(.bk-input.is-focused),
.bksec-var-aggregate :deep(.bk-input.is-focused:hover) {
  border-color: transparent;
  box-shadow: none;
}

.bksec-var-row:hover .bksec-var-aggregate :deep(.bk-input),
.bksec-var-row:hover .bksec-var-aggregate :deep(.bk-input--text) {
  background-color: var(--bk-theme-surface-soft);
}

.bksec-var-sample {
  display: flex;
  flex: none;
  width: 122px;
  min-width: 0;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-default);
}

.bksec-var-sample :deep(.show-tooltips-text) {
  width: 100%;
}

.bksec-var-insert {
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-color-brand-2);
  white-space: nowrap;
  visibility: hidden;
  flex: none;
}

.bksec-var-row:hover .bksec-var-insert {
  visibility: visible;
}
</style>

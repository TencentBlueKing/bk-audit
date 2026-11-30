<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on
  an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
  either express or implied. See the License for the
  specific language governing permissions and limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
-->
<template>
  <div
    class="event-table"
    :class="{ 'is-model': strategyType !== 'rule' }"
    :style="{ '--group-col': locale === 'en-US' ? '140px' : '96px' }">
    <!-- 表头 -->
    <div class="head">
      <div
        v-for="(item, index) in columns"
        :key="index"
        class="header-cell"
        :class="getHeaderClass(item.key)">
        <span
          v-if="item.tips"
          v-bk-tooltips="{ content: item.tips }"
          class="tips">
          {{ item.label }}
        </span>
        <tooltips
          v-else
          :data="item.label"
          :line="1" />
      </div>
    </div>

    <div
      v-if="showFieldSkeleton"
      class="table-section is-skeleton"
      data-testid="event-field-skeleton">
      <div class="group-cell">
        <audit-skeleton
          height="16"
          width="48" />
      </div>
      <div class="rows-container">
        <div
          v-for="row in skeletonRows"
          :key="row"
          class="skeleton-row">
          <div
            v-for="(column, columnIndex) in skeletonColumns"
            :key="columnIndex"
            class="cell">
            <audit-skeleton
              height="16"
              :width="column" />
          </div>
        </div>
      </div>
    </div>
    <!-- 表格内容 -->
    <template
      v-for="(item, key) in tableData"
      :key="key">
      <!-- strategyType === 'rule'时不显示 event_evidence_field_configs -->
      <template v-if="(strategyType === 'rule' && key === 'event_evidence_field_configs') || !item || !item.length" />
      <div
        v-else
        class="table-section">
        <div class="group-cell">
          <tooltips
            :data="groupMap[key] || ''"
            :line="1" />
        </div>
        <div class="rows-container">
          <table-row
            ref="tableRowRef"
            :all-tools-data="allToolsData"
            :event-item-arr="item"
            :event-item-key="key"
            :output-fields="outputFields"
            :select="select"
            :strategy-name="strategyName"
            :strategy-type="strategyType"
            :tag-data="tagData"
            @open-tool="handleOpenTool"
            @refresh-tool-list="handleRefreshToolList" />
        </div>
      </div>
    </template>
  </div>
  <!-- 循环所有工具 -->
  <div
    v-for="item in allOpenToolsData"
    :key="item">
    <component
      :is="DialogVue"
      :ref="(el:any) => dialogRefs[item] = el"
      :all-tools-data="allToolsData"
      :tags-enums="tagData"
      @open-field-down="openFieldDown" />
  </div>
</template>

<script setup lang='tsx'>
  import { computed, onActivated, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute } from 'vue-router';

  import StrategyManageService from '@service/strategy-manage';
  import ToolManageService from '@service/tool-manage';

  import DatabaseTableFieldModel from '@model/strategy/database-table-field';
  import StrategyModel from '@model/strategy/strategy';
  import StrategyFieldEvent from '@model/strategy/strategy-field-event';

  // import ToolDetailModel from '@model/tool/tool-detail';
  import Tooltips from '@components/show-tooltips-text/index.vue';

  import DialogVue from '@views/tools/tools-square/components/dialog/dialog.vue';

  import TableRow from './table-raw.vue';

  import useRequest from '@/hooks/use-request';
  import { useToolDialog } from '@/hooks/use-tool-dialog';
  import {
    getStrategySystemScopeParams,
    isStrategyCloneRoute,
    isStrategyEditRoute,
  } from '../../../../../utils/strategy-routes';
  import {
    buildStrategyEventOutputFields,
    findSelectField,
    isSameSelectField,
  } from '../../../../utils/strategy-protocol';

  interface Exposes{
    getData: () => Omit<StrategyFieldEvent, 'risk_meta_field_config'>,
    getValue: () => Promise<any>;
  }

  interface Props {
    strategyId: number,
    data: StrategyModel,
    select: Array<DatabaseTableFieldModel>,
    strategyType: string,
    strategyName: string
  }


  const props = defineProps<Props>();
  const route = useRoute();

  const { t, locale } = useI18n();
  const tableRowRef = ref();

  // 使用工具对话框hooks
  const {
    allOpenToolsData,
    dialogRefs,
    openFieldDown,
    handleOpenTool,
  } = useToolDialog();

  const isEditMode = isStrategyEditRoute(route.name);
  const isCloneMode = isStrategyCloneRoute(route.name);
  // 用于自动填充参数
  const fieldMap: Record<string, string> = {
    event_id: 'raw_event_id',
    username: 'operator',
    start_timeaccess_source_ip: 'event_source',
  };

  const tableData = ref<Omit<StrategyFieldEvent, 'risk_meta_field_config'>>({
    event_basic_field_configs: [],
    event_data_field_configs: [],
    event_evidence_field_configs: [],
  });

  //  strategyType === 'rule'时显示全部列，否则排除 map_config
  const columns = computed(() => {
    const initColumns = [
      { label: t('事件分组') },
      { key: 'field_name', label: t('字段名称') },
      { key: 'display_name', label: t('字段显示名') },
      { key: 'is_show', label: t('在单据中展示') },
      { key: 'is_priority', label: t('重点展示'), tips: t('设为重点展示的字段将在风险单据中直接显示，其他字段将被折叠收起') },
      { key: 'duplicate_field', label: t('去重字段'), tips: t('同一风险单据内，当所有启用的去重字段值与历史事件匹配时，使用新事件替换历史事件') },
      { key: 'map_config', label: t('字段关联'), tips: t('将本字段与指定字段值关联') },
      { key: 'enum_mappings', label: t('字段值映射'), tips: t('为储存值配置可读的展示文本') },
      { key: 'drill_config', label: t('字段下钻'), tips: t('为字段配置下钻工具后，可以在风险单据中点击该字段，查询其关联信息') },
      { key: 'description', label: t('字段说明'), tips: t('在单据页，鼠标移入label，即可显示字段说明') },
    ];

    return props.strategyType === 'rule'
      ? initColumns
      : initColumns.filter(item => item.key !== 'map_config');
  });

  //  strategyType === 'rule'时不显示 event_evidence_field_configs
  const groupMap = computed(() => (props.strategyType === 'rule'
    ? {
      event_basic_field_configs: t('基本信息'),
      event_data_field_configs: t('事件内容'),
    } : {
      event_basic_field_configs: t('基本信息'),
      event_data_field_configs: t('事件内容'),
      event_evidence_field_configs: t('事件证据'),
    }));

  const outputFields = computed(() => {
    const eventFields = buildStrategyEventOutputFields({
      event_basic_field_configs: tableData.value.event_basic_field_configs,
      event_data_field_configs: tableData.value.event_data_field_configs,
      event_evidence_field_configs: tableData.value.event_evidence_field_configs,
      strategy_type: props.strategyType,
    });
    const selectDataFields = (props.select || [])
      .map(item => ({
        raw_name: item.raw_name || item.display_name || '',
        display_name: item.display_name || item.raw_name || '',
        description: '',
        target_field_type: 'data' as const,
      }))
      .filter(item => item.raw_name);
    return [
      ...eventFields,
      ...selectDataFields.filter(item => !eventFields.some(field => (
        isSameSelectField(item, field.raw_name) || isSameSelectField(item, field.display_name)
      ))),
    ];
  });


  const buildToolListParams = () => ({
    ...getStrategySystemScopeParams(route),
  });

  // 获取所有工具
  const {
    data: allToolsData,
    run: fetchAllTools,
  } = useRequest(ToolManageService.fetchAllTools, {
    defaultValue: [],
    defaultParams: buildToolListParams(),
    manual: true,
  });

  // 获取标签列表
  const {
    data: tagData,
    run: fetchToolTags,
  } = useRequest(ToolManageService.fetchToolTags, {
    defaultValue: [],
    defaultParams: buildToolListParams(),
    manual: true,
  });

  const handleRefreshToolList = () => {
    fetchAllTools(buildToolListParams());
    fetchToolTags(buildToolListParams());
  };

  const getHeaderClass = (valueKey: string | undefined) => ({
    'field-name': valueKey === 'field_name',
    'display-name': valueKey === 'display_name',
    'is-priority': valueKey === 'is_priority' || valueKey === 'is_show' || valueKey === 'enum_mappings' || valueKey === 'duplicate_field',
    'map-config': valueKey === 'map_config',
    'drill-config': valueKey === 'drill_config',
    description: valueKey === 'description',
  });

  const createField = (item: DatabaseTableFieldModel) => ({
    field_name: item.display_name,
    display_name: item.display_name,
    is_show: true,
    is_priority: false,
    duplicate_field: false,
    map_config: {
      target_value: '',
      source_field: '',
    },
    enum_mappings: {
      collection_id: '',
      mappings: [],
    },
    drill_config: [],
    description: '',
    example: '',
    prefix: 'event_data',
  });

  const setTableData = (key: 'event_basic_field_configs' | 'event_data_field_configs') => {
    switch (key) {
    case 'event_basic_field_configs':
      if (tableData.value[key].length && props.select && props.select.length) {
        // 把不匹配的项清空(非固定值)
        tableData.value.event_basic_field_configs = tableData.value.event_basic_field_configs.map((item) => {
          if (item.map_config && !item.map_config.target_value) {
            const value = item.map_config.source_field || item.map_config.target_value;
            const matched = findSelectField(props.select, value);
            if (!matched) {
              // eslint-disable-next-line no-param-reassign
              item.map_config = {
                source_field: undefined,
                target_value: undefined,
              };
            } else {
              // eslint-disable-next-line no-param-reassign
              item.map_config.source_field = matched.display_name;
            }
          }
          return item;
        });
        // 根据select填充event_basic_field_configs参数
        props.select.forEach((item) => {
          if (fieldMap[item.raw_name]) {
            const field = tableData.value[key].find(fieldItem => fieldItem.field_name === fieldMap[item.raw_name]);
            if (field && field.map_config && !field.map_config.source_field) {
              field.map_config.source_field = item.display_name;
            }
          }
        });
      }
      break;
    case 'event_data_field_configs':
      if (props.select && props.select.length) {
        // 保持原有顺序，只保留 props.select 中存在的字段（兼容 raw_name / 中文名(raw_name)）
        tableData.value.event_data_field_configs = tableData.value.event_data_field_configs
          .filter(fieldItem => props.select.some(item => (
            isSameSelectField(item, fieldItem.field_name)
            || isSameSelectField(item, fieldItem.display_name)
          )));

        // 添加 props.select 中有但 tableData 中没有的新字段到末尾
        props.select.forEach((item) => {
          const existingField = tableData.value.event_data_field_configs
            .find(fieldItem => (
              isSameSelectField(item, fieldItem.field_name)
              || isSameSelectField(item, fieldItem.display_name)
            ));

          if (!existingField) {
            tableData.value.event_data_field_configs.push(createField(item));
          }
        });
      }
    }
  };

  const skeletonRows = [1, 2, 3, 4, 5, 6];
  const skeletonColumnWidths = [72, 96, 36, 36, 36, 88, 72, 72, 64];
  const skeletonColumns = computed(() => {
    const count = Math.max(columns.value.length - 1, 1);
    return skeletonColumnWidths.slice(0, count);
  });
  const hasVisibleEventRows = computed(() => Object.entries(tableData.value).some(([key, rows]) => {
    if (props.strategyType === 'rule' && key === 'event_evidence_field_configs') return false;
    return Array.isArray(rows) && rows.length > 0;
  }));

  const process = () => {
    // 填充内容（字段自动填充, 根据select更新event_data_field_configs)
    setTableData('event_basic_field_configs');
    setTableData('event_data_field_configs');
  };

  const { loading: fieldsLoading } = useRequest(StrategyManageService.fetchStrategyEvent, {
    defaultValue: new StrategyFieldEvent(),
    defaultParams: {
      strategy_id: props.strategyId,
    },
    manual: true,
    onSuccess: (data) => {
      tableData.value.event_basic_field_configs = data.event_basic_field_configs;
      tableData.value.event_data_field_configs = data.event_data_field_configs;
      tableData.value.event_evidence_field_configs = data.event_evidence_field_configs;

      if (isEditMode || isCloneMode) {
        (Object.keys(tableData.value) as Array<keyof typeof tableData.value>).forEach((key)  => {
          if (props.data[key]?.length && tableData.value[key]?.length) {
            // 编辑填充参数，保持与 props.data[key] 相同的顺序
            const orderedTableData = props.data[key].map((editItem) => {
              // 在 tableData.value[key] 中查找对应的字段
              const originalItem = tableData.value[key].find(item => item.field_name === editItem.field_name);

              if (originalItem) {
                return {
                  field_name: originalItem.field_name,
                  display_name: originalItem.display_name,
                  is_show: editItem.is_show ?? true,
                  is_priority: !originalItem.prefix ? editItem.is_show ?? true : editItem.is_priority,
                  duplicate_field: editItem.duplicate_field,
                  map_config: {
                    target_value: editItem.map_config?.target_value,
                    source_field: editItem.map_config?.source_field || editItem.map_config?.target_value, // 固定值赋值，用于反显
                  },
                  enum_mappings: {
                    collection_id: editItem.enum_mappings?.collection_id || '',
                    mappings: editItem.enum_mappings?.mappings || [],
                  },
                  drill_config: editItem.drill_config ? editItem.drill_config.map(drill => ({
                    tool: {
                      uid: drill.tool.uid || '',
                      version: drill.tool.version || 1,
                    },
                    drill_name: drill.drill_name || '',
                    config: drill.config || [],
                  })) : [],
                  description: editItem.description,
                  example: originalItem.example,
                  prefix: originalItem.prefix || '',
                };
              }

              // 如果找不到对应的原始项，返回编辑项（这种情况应该很少见）
              return editItem;
            });

            // 将重新排序后的数据赋值给 tableData.value[key]
            tableData.value[key] = orderedTableData;
          }
        });
      }
      process();
    },
  });

  const showFieldSkeleton = computed(() => fieldsLoading.value && !hasVisibleEventRows.value);

  onActivated(() => {
    process();
  });

  watch(
    () => props.select,
    () => {
      process();
    },
    { deep: true },
  );

  defineExpose<Exposes>({
    getData() {
      return tableData.value;
    },
    getValue() {
      return Promise.all((tableRowRef.value as { getValue: () => any }[])?.map(item => item.getValue()));
    },
  });
</script>

<style lang="postcss" scoped>
.event-table {
  --group-col: 96px;
  --table-min: 1260px;
  --event-row-cols: minmax(148px, 1.15fr) minmax(148px, 1.15fr) minmax(112px, .75fr) minmax(112px, .75fr) minmax(112px, .75fr) minmax(168px, 1.5fr) minmax(112px, .75fr) minmax(148px, 1.15fr) minmax(120px, 1fr);

  &.is-model {
    --table-min: 1092px;
    --event-row-cols: minmax(148px, 1.15fr) minmax(148px, 1.15fr) minmax(112px, .75fr) minmax(112px, .75fr) minmax(112px, .75fr) minmax(112px, .75fr) minmax(148px, 1.15fr) minmax(120px, 1fr);
  }

  @mixin cell-base {
    display: flex;
    padding: 0 var(--bk-theme-space-12);
    border-right: 1px solid var(--bk-theme-border-default);
    border-bottom: 1px solid var(--bk-theme-border-default);
    align-items: center;
    box-sizing: border-box;
    min-width: 0;
  }

  display: flex;
  margin-bottom: var(--bk-theme-space-12);
  overflow-x: auto;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-default);

  :deep(.bk-input),
  :deep(.bk-input--text),
  :deep(.bk-input--text::placeholder),
  :deep(.bk-select),
  :deep(.bk-select-trigger),
  :deep(.bk-select-tag),
  :deep(.bk-select-tag-input),
  :deep(.show-tooltips-text),
  :deep(.field-cell-text) {
    font-size: var(--bk-theme-font-size-sm);
  }
  border-top: 1px solid var(--bk-theme-border-default);
  border-left: 1px solid var(--bk-theme-border-default);
  flex-direction: column;

  .head {
    display: grid;
    grid-template-columns: var(--group-col) var(--event-row-cols);
    width: 100%;
    min-width: var(--table-min);
    height: 42px;
    background-color: var(--bk-theme-surface-subtle);

    .header-cell {
      @include cell-base;

      overflow: hidden;
      font-size: var(--bk-theme-font-size-sm);
      font-weight: 500;
      line-height: var(--bk-theme-line-height-sm);
      color: var(--bk-theme-text-strong);
      background-color: var(--bk-theme-surface-subtle);

      span,
      :deep(.show-tooltips-text) {
        max-width: 100%;
        min-width: 0;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
    }
  }

  .skeleton-row {
    display: grid;
    grid-template-columns: var(--event-row-cols);
    width: 100%;
    min-width: 0;
    height: 42px;
    background: var(--bk-theme-surface-default);

    .cell {
      @include cell-base;

      background: var(--bk-theme-surface-default);
    }
  }

  .table-section {
    display: grid;
    grid-template-columns: var(--group-col) minmax(0, 1fr);
    width: 100%;
    min-width: var(--table-min);
    min-height: 42px;

    .group-cell {
      @include cell-base;

      overflow: hidden;
      font-size: var(--bk-theme-font-size-sm);
      background-color: var(--bk-theme-table-header-bg);
      justify-content: center;
      white-space: nowrap;

      :deep(.show-tooltips-text) {
        max-width: 100%;
        min-width: 0;
      }
    }

    .rows-container {
      min-width: 0;

      :deep(> *) {
        width: 100%;
      }
    }
  }
}
</style>

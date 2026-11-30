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
  <div class="strategy-table">
    <div class="head">
      <div
        v-for="(item, index) in columns"
        :key="index"
        class="header-cell"
        :class="getHeaderClass(item.key)"
        :style="{minWidth: (locale === 'en-US' && index === 0) ? '140px' : '80px'}">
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
      class="skeleton-rows"
      data-testid="strategy-field-skeleton">
      <div
        v-for="row in skeletonRows"
        :key="row"
        class="skeleton-row">
        <div class="skeleton-cell field-name">
          <audit-skeleton
            height="16"
            width="96" />
        </div>
        <div class="skeleton-cell display-name">
          <audit-skeleton
            height="16"
            width="120" />
        </div>
        <div class="skeleton-cell is-priority">
          <audit-skeleton
            height="16"
            width="36" />
        </div>
        <div class="skeleton-cell drill-config">
          <audit-skeleton
            height="16"
            width="88" />
        </div>
      </div>
    </div>
    <div
      v-else
      class="table-section">
      <div class="rows-container">
        <table-row
          ref="tableRowRef"
          :all-tools-data="allToolsData"
          :event-item-arr="tableData"
          event-item-key="event_basic_field_configs"
          :output-fields="outputFields"
          :select="select"
          :strategy-name="strategyName"
          :strategy-type="strategyType"
          :tag-data="tagData"
          @open-tool="handleOpenTool"
          @refresh-tool-list="handleRefreshToolList" />
      </div>
    </div>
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
<script setup lang="ts">
  import { computed, ref } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute } from 'vue-router';

  import StrategyManageService from '@service/strategy-manage';
  import ToolManageService from '@service/tool-manage';

  import DatabaseTableFieldModel from '@model/strategy/database-table-field';
  import StrategyModel from '@model/strategy/strategy';
  import StrategyFieldEvent from '@model/strategy/strategy-field-event';

  import Tooltips from '@components/show-tooltips-text/index.vue';

  import DialogVue from '@views/tools/tools-square/components/dialog/dialog.vue';

  import tableRow from './table-raw.vue';

  import useRequest from '@/hooks/use-request';
  import { useToolDialog } from '@/hooks/use-tool-dialog';
  import {
    getStrategySystemScopeParams,
    isStrategyCloneRoute,
    isStrategyEditRoute,
  } from '../../../../../utils/strategy-routes';
  import {
    buildStrategyEventOutputFields,
    isSameSelectField,
  } from '../../../../utils/strategy-protocol';

  interface Exposes {
    getData: () => { risk_meta_field_config: StrategyFieldEvent['risk_meta_field_config'] };
  }

  interface Props {
    data: StrategyModel,
    select: Array<DatabaseTableFieldModel>,
    strategyId: number,
    strategyType: string,
    strategyName: string
  }


  const props = defineProps<Props>();
  const { t, locale } = useI18n();
  const route = useRoute();

  const isEditMode = isStrategyEditRoute(route.name);
  const isCloneMode = isStrategyCloneRoute(route.name);
  const disabledList = ['risk_level', 'status', 'current_operator'];
  const isPriorityList = ['risk_id', 'risk_tags', 'risk_hazard', 'risk_guidance'];

  // 使用工具对话框hooks
  const {
    allOpenToolsData,
    dialogRefs,
    openFieldDown,
    handleOpenTool,
  } = useToolDialog();

  const columns = [
    { key: 'field_name', label: t('字段名称') },
    { key: 'display_name', label: t('字段显示名') },
    { key: 'is_priority', label: t('重点展示'), tips: t('设为重点展示的字段将在风险单据中直接显示，其他字段将被折叠收起') },
    { key: 'drill_config', label: t('字段下钻'), tips: t('为字段配置下钻工具后，可以在风险单据中点击该字段，查询其关联信息') },
    // { key: 'description', label: t('字段说明'), tips: t('在单据页，鼠标移入label，即可显示字段说明') },
  ];

  const getHeaderClass = (valueKey: string) => ({
    'field-name': valueKey === 'field_name',
    'display-name': valueKey === 'display_name',
    'is-priority': valueKey === 'is_priority',
    'drill-config': valueKey === 'drill_config',
    // description: valueKey === 'description',
  });

  const tableData = ref<StrategyFieldEvent['risk_meta_field_config']>([]);
  const eventFieldConfigs = ref({
    event_basic_field_configs: [] as StrategyFieldEvent['event_basic_field_configs'],
    event_data_field_configs: [] as StrategyFieldEvent['event_data_field_configs'],
    event_evidence_field_configs: [] as StrategyFieldEvent['event_evidence_field_configs'],
  });

  const syncEventFieldConfigsFromEditData = () => {
    eventFieldConfigs.value = {
      event_basic_field_configs: props.data.event_basic_field_configs || [],
      event_data_field_configs: props.data.event_data_field_configs || [],
      event_evidence_field_configs: props.data.event_evidence_field_configs || [],
    };
    if (props.data.risk_meta_field_config?.length && !tableData.value.length) {
      tableData.value = props.data.risk_meta_field_config.map(item => ({ ...item }));
    }
  };
  syncEventFieldConfigsFromEditData();

  const outputFields = computed(() => {
    const riskFields = tableData.value
      .filter(item => item.field_name)
      .map(item => ({
        raw_name: item.field_name,
        display_name: item.display_name || '',
        description: item.description || '',
        target_field_type: 'basic' as const,
      }));
    const eventFields = buildStrategyEventOutputFields({
      ...eventFieldConfigs.value,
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
    const mergedEventFields = eventFields.filter(item => !riskFields.some(risk => risk.raw_name === item.raw_name));
    const existingFields = [...riskFields, ...mergedEventFields];
    return [
      ...riskFields,
      ...mergedEventFields,
      ...selectDataFields.filter(item => !existingFields.some(field => (
        isSameSelectField(item, field.raw_name) || isSameSelectField(item, field.display_name)
      ))),
    ];
  });

  const skeletonRows = [1, 2, 3, 4, 5, 6];
  const { loading: fieldsLoading } = useRequest(StrategyManageService.fetchStrategyEvent, {
    defaultValue: new StrategyFieldEvent(),
    defaultParams: {
      strategy_id: props.strategyId,
    },
    manual: true,
    onSuccess: (data) => {
      eventFieldConfigs.value = {
        event_basic_field_configs: data.event_basic_field_configs || [],
        event_data_field_configs: data.event_data_field_configs || [],
        event_evidence_field_configs: data.event_evidence_field_configs || [],
      };
      tableData.value = data.risk_meta_field_config.map(item => ({
        ...item,
        is_priority: disabledList.concat(isPriorityList).includes(item.field_name) ? true : item.is_priority,
      }));
      if ((isEditMode || isCloneMode) && props.data.risk_meta_field_config?.length && tableData.value.length) {
        // 以 tableData 的顺序为主，用 props.data 填充数据
        const propsDataMap = new Map();
        props.data.risk_meta_field_config.forEach((item) => {
          propsDataMap.set(item.field_name, item);
        });

        tableData.value = tableData.value.map((tableItem) => {
          const propsItem = propsDataMap.get(tableItem.field_name);
          if (propsItem) {
            return {
              ...tableItem,
              field_name: propsItem.field_name,
              display_name: propsItem.display_name,
              is_show: propsItem.is_show ?? true,
              is_priority: propsItem.is_priority,
              duplicate_field: propsItem.duplicate_field,
              map_config: {
                target_value: propsItem.map_config?.target_value,
                source_field: propsItem.map_config?.source_field || propsItem.map_config?.target_value, // 固定值赋值，用于反显
              },
              enum_mappings: {
                collection_id: propsItem.enum_mappings?.collection_id || '',
                mappings: propsItem.enum_mappings?.mappings || [],
              },
              drill_config: propsItem.drill_config || [],
              description: propsItem.description,
              example: propsItem.example,
              prefix: propsItem.prefix || '',
            };
          }
          return tableItem;
        });
      }
    },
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
  const showFieldSkeleton = computed(() => fieldsLoading.value && tableData.value.length === 0);

  defineExpose<Exposes>({
    getData() {
      return {
        risk_meta_field_config: tableData.value,
      };
    },
  });
</script>
<style scoped lang="postcss">
.strategy-table {
  @mixin cell-base {
    display: flex;
    padding: 0 var(--bk-theme-space-12);
    border-right: 1px solid var(--bk-theme-border-default);
    border-bottom: 1px solid var(--bk-theme-border-default);
    align-items: center;
  }

  display: flex;
  margin-bottom: var(--bk-theme-space-12);
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-default);

  :deep(.bk-input),
  :deep(.bk-input--text),
  :deep(.bk-select),
  :deep(.bk-select-tag),
  :deep(.bk-select-tag-input),
  :deep(.show-tooltips-text) {
    font-size: var(--bk-theme-font-size-sm);
  }
  border-top: 1px solid var(--bk-theme-border-default);
  border-left: 1px solid var(--bk-theme-border-default);
  flex-direction: column;

  .head {
    display: flex;
    height: 42px;
    background-color: var(--bk-theme-editable-table-header-bg);

    .header-cell {
      @include cell-base;

      min-width: 0;
      overflow: hidden;
      font-size: var(--bk-theme-font-size-sm);
      font-weight: 500;
      line-height: var(--bk-theme-line-height-sm);
      color: var(--bk-theme-text-strong);
      background-color: var(--bk-theme-editable-table-header-bg);

      span,
      :deep(.show-tooltips-text) {
        max-width: 100%;
        min-width: 0;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }

      &.field-name {
        width: 250px;
      }

      &.display-name {
        width: 250px;
      }

      &.is-priority {
        width: 200px;
      }

      &.drill-config {
        width: 250px;
      }

      &:last-child {
        flex: 1;
      }
    }
  }

  .skeleton-rows {
    border-bottom: 1px solid var(--bk-theme-border-default);
  }

  .skeleton-row {
    display: flex;
    height: 42px;
    background: var(--bk-theme-surface-default);

    .skeleton-cell {
      @include cell-base;

      background: var(--bk-theme-surface-default);

      &.field-name {
        width: 250px;
      }

      &.display-name {
        width: 250px;
      }

      &.is-priority {
        width: 200px;
      }

      &.drill-config {
        width: 250px;
      }

      &:last-child {
        flex: 1;
      }
    }
  }

  .table-section {
    display: flex;
    min-height: 42px;

    .group-cell {
      @include cell-base;

      display: flex;
      background-color: var(--bk-theme-surface-subtle);
      align-items: center;
      justify-content: center;
    }

    .rows-container {
      width: 100%;
    }
  }
}
</style>

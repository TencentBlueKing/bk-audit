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
  <div class="event-info">
    <div class="tips-banner">
      <audit-icon
        class="info-icon"
        type="tishi" />
      <span class="tips-text">
        {{ t('一个审计风险工单可能关联多条事件,可以使用聚合函数对数据进行处理;若不使用聚合函数,系统将默认提取最后一个事件的数据') }}
      </span>
    </div>
    <div class="search-input-box">
      <bk-input
        v-model="searchKey"
        class="search-input"
        clearable
        :placeholder="t('搜索变量名称、变量显示名称')">
        <template #suffix>
          <audit-icon
            class="search-input-suffix"
            type="search1" />
        </template>
      </bk-input>
    </div>
    <div class="event-info-table">
      <div class="table-header">
        <div class="table-cell header-cell table-cell-right-border w1">
          {{ t('变量名称') }}
        </div>
        <div class="table-cell header-cell table-cell-right-border w2">
          {{ t('聚合函数') }}
        </div>
        <div class="table-cell header-cell table-cell-right-border w3">
          {{ t('引用方式') }}
        </div>
        <div class="table-cell header-cell w5">
          {{ t('操作') }}
        </div>
      </div>
      <div
        v-for="(row, index) in filteredTableData"
        :key="index"
        class="table-row">
        <div class="table-cell table-cell-right-border w1">
          <div class="table-cell-text">
            <tool-tip-text
              :data="`${row.frontend_name}(${row.raw_name})`"
              :line="1"
              placement="top" />
          </div>
        </div>

        <div class="table-cell table-cell-right-border w2 pn">
          <bk-select
            v-model="row.aggregate"
            class="event-info-aggregation-select"
            :clearable="false">
            <bk-option
              v-for="item in handlerAggregationLists(row.field_type)"
              :id="item.id"
              :key="item.id"
              :name="`${item.name}(${item.id})`" />
          </bk-select>
        </div>
        <div class="table-cell table-cell-right-border w3">
          <div class="table-cell-text">
            <tool-tip-text
              :data="referenceModeText(row)"
              :line="1"
              placement="top" />
          </div>
          <audit-icon
            class="copy-icon"
            type="copy"
            @click="handleCopy(referenceModeText(row))" />
        </div>

        <div class="table-cell w5">
          <span
            class="insert-link"
            @click="handleInsert(row)">
            {{ t('插入') }}
          </span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="tsx">
  import { computed, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import StrategyManageService from '@service/strategy-manage';

  import useRequest from '@hooks/use-request';

  import { encodeRegexp, execCopy } from '@utils/assist';

  import ToolTipText from '@/components/show-tooltips-text/index.vue';


  interface aggregation {
    id: string | undefined;
    name: string;
    supported_field_types: string[];
  }

  interface Props {
    tableData?: any[];
    eventData?: any[];
  }

  interface Emits {
    (e: 'insert', value: string): void;
  }
  interface expose {
    getEventVariables: () => any[];
  }
  const props = withDefaults(defineProps<Props>(), {
    tableData: () => [],
    eventData: () => ([]),
  });

  const emits = defineEmits<Emits>();
  const { t } = useI18n();
  const searchKey = ref('');

  // localTableData 来自 expected-results/index.vue 中的 expectedResultList
  // 数据流：
  // 1. expected-results/index.vue 中的 <vuedraggable :list="expectedResultList">
  // 2. expectedResultList 通过 handleUpdateExpectedResult 保存到 formData.configs.select
  // 3. formData.configs.select 保存到 editData.configs.select
  // 4. event-report/index.vue: eventInfoData = computed(() => props.editData?.configs?.select || [])
  // 5. eventInfoData -> ai-editor -> inset-var -> event-info (作为 tableData prop)
  // 6. tableData -> localTableData
  const localTableData = ref<any[]>([]);
  const filteredTableData = computed(() => {
    const keyword = searchKey.value.trim();
    if (!keyword) {
      return localTableData.value;
    }
    const rule = new RegExp(encodeRegexp(keyword), 'i');
    return localTableData.value.filter(item => rule.test(String(item.frontend_name || ''))
      || rule.test(String(item.raw_name || '')));
  });

  // 初始化表格数据
  const initTableData = () => {
    if (props.tableData && props.tableData.length > 0 && props.eventData && props.eventData.length > 0) {
      const eventDataMap = new Map<string, any>();
      props.eventData.forEach((item: any) => {
        if (item.field_name) {
          eventDataMap.set(item.field_name, item);
        }
        if (item.display_name) {
          eventDataMap.set(item.display_name, item);
        }
      });
      const allowedNameSet = new Set(props.eventData
        .filter((item: any) => item.is_show === true)
        .flatMap((item: any) => [item.field_name, item.display_name].filter(Boolean)));
      localTableData.value = props.tableData
        .filter((item: any) => allowedNameSet.has(item.display_name) || allowedNameSet.has(item.raw_name))
        .map((item: any) => ({
          ...item,
          frontend_name: eventDataMap.get(item.display_name)?.display_name,
          aggregate: 'latest',
        }));
    } else {
      localTableData.value = [];
    }
  };

  // 监听 props.tableData 变化，同步到本地数据
  // props.tableData 来自 expected-results/index.vue 的 expectedResultList (vuedraggable 的 :list)
  watch(() => [props.tableData, props.eventData], () => {
    initTableData();
  }, { deep: true, immediate: true });

  const referenceModeText = (item: any) => {
    if (item.aggregate === 'null') {
      return `{{ event.${item.display_name} }}`;
    }
    return  `{{ ${item.aggregate}(event.${item.display_name}) }}`;
  };
  const aggregationLists = ref<aggregation[]>([]);
  // 聚合函数
  const handlerAggregationLists = (fieldType: string) => {
    const list = aggregationLists.value.map((aggregationItem: aggregation) => {
      if (aggregationItem.supported_field_types.length === 0) {
        return aggregationItem;
      }
      if (aggregationItem.supported_field_types.includes(fieldType)) {
        return aggregationItem;
      }
      return null;
    }).filter((item: aggregation | null) => item !== null) as aggregation[];
    return list;
  };

  // 获取聚合函数列表
  const {
    run: fetchAggregationFunctions,
  } = useRequest(StrategyManageService.fetchAggregationFunctions, {
    defaultValue: [],
    onSuccess(data) {
      aggregationLists.value = data;
    },
  });
  // 复制
  const handleCopy = (item: any) => {
    execCopy(item, t('复制成功'));
  };
  // 插入
  const handleInsert = (item: any) => {
    emits('insert', `{{ ${item.aggregate}(event.${item.display_name}) }}`);
  };
  // 获取事件变量
  const getEventVariables = () => localTableData.value ;

  onMounted(() => {
    fetchAggregationFunctions();
  });

  defineExpose<expose>({
    getEventVariables,
  });
</script>

<style lang="postcss" scoped>
.event-info {
  .tips-banner {
    display: flex;
    height: 32px;
    padding: 0 var(--bk-theme-space-8);
    margin: var(--bk-theme-space-16) var(--bk-theme-space-40) 0;
    line-height: 32px;
    background: var(--bk-theme-select-banner-bg);
    border: 1px solid var(--bk-theme-color-brand-4);
    border-radius: var(--bk-theme-tag-radius);
    align-items: center;

    .info-icon {
      font-size: 14px;
      color: var(--bk-theme-color-brand-2);
    }

    .tips-text {
      font-size: 12px;
      line-height: 20px;
      color: var(--bk-theme-text-default);
    }
  }

  .search-input-box {
    position: relative;
    margin: var(--bk-theme-space-16) var(--bk-theme-space-40) 0;
  }

  .search-input-suffix {
    position: absolute;
    top: 0;
    right: 10px;
    bottom: 0;
    display: flex;
    font-size: 20px;
    color: var(--bk-theme-text-weak);
    align-items: center;
    justify-content: center;
  }

  .search-input {
    width: 100%;
  }

  .event-info-table {
    margin: var(--bk-theme-space-16) var(--bk-theme-space-40);
    background: var(--bk-theme-surface-default);
    border: var(--bk-theme-table-frame-border);
    border-radius: var(--bk-theme-table-frame-radius);

    .table-header {
      display: flex;
      background: var(--bk-theme-surface-muted);
      border-bottom: 1px solid var(--bk-theme-border-default);
      border-radius: var(--bk-theme-table-frame-radius) var(--bk-theme-table-frame-radius) 0 0;
    }

    .table-row {
      display: flex;
      border-bottom: 1px solid var(--bk-theme-border-default);
      transition: background-color .2s;

      &:last-child {
        border-bottom: none;
      }

      &:hover {
        background: var(--bk-theme-surface-subtle);
      }
    }

    .table-cell {
      display: flex;
      height: 42px;
      padding-left: var(--bk-theme-space-16);
      font-size: 12px;
      color: var(--bk-theme-text-default);
      white-space: nowrap;
      align-items: center;

      .table-cell-text {
        width: 100%;
        min-width: 0;
        flex: 1 1 0;

        :deep(.show-tooltips-text) {
          width: 100%;
        }
      }

      &.header-cell {
        font-weight: 500;
        color: var(--bk-theme-text-strong);
      }

      &.table-cell-right-border {
        border-right: 1px solid var(--bk-theme-border-default);
      }

      &.w1 {
        width: 320px;
      }

      &.w2 {
        width: 201px;
      }

      &.w3 {
        width: 290px;
      }

      &.w5 {
        width: 60px;
        flex-shrink: 0;
      }

      &.pn {
        padding: 0;
      }

      .copy-icon,
      .expand-icon {
        font-size: 14px;
        cursor: pointer;
        transition: color .2s;
      }

      .copy-icon {
        margin-right: var(--bk-theme-space-12);
        margin-left: var(--bk-theme-space-4);
        color: var(--bk-theme-text-default);

        &:hover {
          color: var(--bk-theme-color-brand-2);
        }
      }

      .expand-icon {
        color: var(--bk-theme-text-weak);
      }

      .insert-link {
        color: var(--bk-theme-color-brand-2);
        cursor: pointer;
        transition: opacity .2s;

        &:hover {
          opacity: 80%;
        }
      }
    }
  }

  :deep(.t-table) {
    .reference-cell {
      display: flex;
      align-items: center;
      gap: var(--bk-theme-space-8);

      .copy-icon {
        font-size: 14px;
        color: var(--bk-theme-color-brand-2);
        cursor: pointer;
        transition: opacity .2s;

        &:hover {
          opacity: 80%;
        }
      }
    }

    .insert-link {
      color: var(--bk-theme-color-brand-2);
      cursor: pointer;
      transition: opacity .2s;

      &:hover {
        opacity: 80%;
      }
    }
  }

  .footer-tips {
    padding-top: var(--bk-theme-space-16);
    margin-top: var(--bk-theme-space-16);border-top: 1px solid var(--bk-theme-border-weak);

    .tip-item {
      margin-bottom: var(--bk-theme-space-8);
      font-size: 12px;
      line-height: 20px;
      color: var(--bk-theme-text-default);

      &:last-child {
        margin-bottom: 0;
      }
    }
  }
}

.empty-text {
  padding: var(--bk-theme-space-16);
  font-size: 14px;
  color: var(--bk-theme-text-weak);
  text-align: center;
}

.event-info-aggregation-select {
  :deep(.bk-input) {
    width: 200px;
    height: 42px;
    border: none;
  }
}
</style>


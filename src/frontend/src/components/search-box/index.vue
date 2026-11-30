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
  <div class="analysis-search-box bk-theme-card bk-theme-card--flush">
    <component
      :is="renderComponent"
      :key="renderType"
      ref="searchRef"
      v-model="searchModel"
      :field-config="fieldConfig"
      @clear="handleClear"
      @model-value-watch="handleUpdateModelValue"
      @submit="handleSubmit">
        <template #button>
          <span
            v-if="isReassignment"
            v-bk-tooltips="{ content: reassignmentTooltip, disabled: !reassignmentDisabled || !reassignmentTooltip }"
            class="reassignment-btn-wrapper"
            :class="{ 'is-reassignment-disabled': reassignmentDisabled }">
            <bk-button
              class="risk-toolbar-secondary"
              :disabled="reassignmentDisabled"
              @click="handleBatch">
              {{ t('批量转单') }}
            </bk-button>
          </span>
          <risk-export-button
            v-if="isExport"
            :disabled="exportDisabled"
            :export-fn="handleExport"
            :tooltip="resolvedExportTooltip" />
        </template>
        <template #more-list>
          <div class="box-row">
            <div
              v-for="item in selectedItemList"
              :key="item.id"
              class="more-list-item">
              <div class="list-item-lable">
                <span class="item-label">{{ `${item.display_name}[${item.field_name}]` }}</span>
                <audit-icon
                  class="close-btn"
                  type="close"
                  @click="handleRemove(item.id)" />
              </div>
              <div class="item-value">
                <bk-select
                  v-model="item.operator"
                  class="bk-select"
                  :clearable="false"
                  :placeholder="t('请选择')"
                  style="width: 150px;padding-right: 5px;"
                  @change="handleOperatorChange(item)">
                  <bk-option
                    v-for="condition in conditionList"
                    :id="condition.id"
                    :key="condition.id"
                    :name="condition.name" />
                </bk-select>
                <bk-tag-input
                  v-if="item.operator === 'IN' || item.operator === 'NOT IN'"
                  v-model="item.value"
                  allow-create
                  collapse-tags
                  has-delete-icon
                  :list="[]"
                  :paste-fn="pasteFn"
                  :placeholder="t('请输入并按回车键结束')"
                  style="width: 100%;"
                  @change="(val: any) => handleValueChange(val, item)" />
                <bk-input
                  v-else
                  v-model="item.value"
                  :placeholder="t('')" />
              </div>
            </div>
          </div>
        </template>
        <template #more-button>
          <bk-select
            ref="selectRef"
            v-model="selectedVal"
            :auto-height="false"
            collapse-tags
            display-key="name"
            filterable
            id-key="id"
            multiple
            :popover-options="{
              'width': 'auto',
              extCls: 'add-search-tree-pop',
              boundary: 'document.body'
            }"
            @change="handleSelectChange">
            <template #trigger>
              <span class="search-add-condition">
                <audit-icon
                  class="search-add-condition-icon"
                  type="add" />
                <span>{{ t('添加关联事件条件') }}</span>
              </span>
            </template>
            <bk-option-group
              v-if="groupedSelectedItems.basic.length > 0"
              collapsible
              :label="t('基本信息')">
              <bk-option
                v-for="item in groupedSelectedItems.basic"
                :id="item.id"
                :key="item.id"
                :name="`${item.display_name}[${item.field_name}]`" />
            </bk-option-group>
            <bk-option-group
              v-if="groupedSelectedItems.detail.length > 0"
              collapsible
              :label="t('事件详情')">
              <bk-option
                v-for="item in groupedSelectedItems.detail"
                :id="item.id"
                :key="item.id"
                :name="`${item.display_name}[${item.field_name}]`" />
            </bk-option-group>
          </bk-select>
        </template>
    </component>
    <div
      class="panel-toggle-btn"
      :class="{
        'is-floded': renderType === 'value'
      }"
      @click="handleRenderTypeChange">
      <audit-icon type="angle-line-up" />
    </div>
  </div>
</template>
<script setup lang="ts">
  import dayjs from 'dayjs';
  import _ from 'lodash';
  import {
    computed,
    nextTick,
    onMounted,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import MetaManageService from '@service/meta-manage';
  import RiskManageService from '@service/risk-manage';

  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';
  import type { RiskExportDataOptions } from '@hooks/use-risk-export-types';

  import RiskExportButton from '@components/risk-export-button/index.vue';
  import useUrlSearch from '@hooks/use-url-search';

  import { sortByBasicEventFieldOrder } from '@utils/assist';
  import { isSystemScopedContextQuery } from '@/utils/assist/scene-system-params';
  import { applyTableFiltersToSearchModel } from '@utils/sync-table-filter-fields';
  import {
    applyDatetimeUrlParams,
    ensureDatetimeSynced,
    isRelativeDatetimeOrigin,
    syncDatetimeFromOrigin,
  } from '@utils/sync-datetime-from-url';

  import type { IFieldConfig } from './components/render-field-config/config';
  // import FieldConfig from './components/render-field-config/config';
  import RenderKey from './components/render-key.vue';
  import RenderValue from './components/render-value/index.vue';

  interface Emits {
    (e: 'change', value: Record<string, any>, otherValue?: any, isClear?: boolean): void;
    (e: 'changeTableHeight'): void;
    (e: 'export'): void;
    (e: 'batch'): void;
    (e: 'modelValueWatch', value: Record<string, any>): void;
    (e: 'sync', value: Record<string, any>, otherValue?: any): void;
  }
  interface Props {
    fieldConfig: Record<string, IFieldConfig>;
    isReassignment?: boolean,
    reassignmentDisabled?: boolean,
    reassignmentTooltip?: string,
    isExport?: boolean,
    exportDisabled?: boolean,
    exportDisabledTooltip?: string,
    exportTooltip?: Record<string, unknown>,
    exportRequest?: () => Promise<void>,
  }
  interface ExportOptions extends RiskExportDataOptions {}
  interface Exposes {
    clearValue: () => void;
    exportData: (
      val: string[],
      type: string,
      options?: ExportOptions,
    ) => Promise<unknown>;
    initSelectedItems:(val: Array< Record<string, any>>) => void;
    getSelectedItemList: (val: Array< Record<string, any>>) => void;
    syncTableFilterFields: (filters: Record<string, any>) => void;
  }


  const props = withDefaults(defineProps<Props>(), {
    isReassignment: false,
    reassignmentDisabled: false,
    reassignmentTooltip: '',
    isExport: false,
    exportDisabled: false,
    exportDisabledTooltip: '',
    exportTooltip: undefined,
    exportRequest: undefined,
  });
  const emit = defineEmits<Emits>();


  const searchRef = ref();
  const SEARCH_TYPE_QUERY_KEY = 'searchType';
  const { t } = useI18n();

  const resolvedExportTooltip = computed(() => {
    if (props.exportTooltip) {
      return props.exportTooltip;
    }
    if (!props.exportDisabled) {
      return { disabled: true, content: '' };
    }
    return {
      disabled: false,
      content: props.exportDisabledTooltip || t('请至少选择 1 条风险单'),
    };
  });
  const comMap = {
    key: RenderKey,
    value: RenderValue,
  };
  const { messageSuccess } = useMessage();
  const selectedVal = ref();
  const selectedItems = ref<Array<Record<string, any>>>([]);

  const groupedSelectedItems = computed(() => ({
    basic: sortByBasicEventFieldOrder(selectedItems.value.filter(item => item.type === 'basic_event_field')),
    detail: selectedItems.value.filter(item => item.type !== 'basic_event_field'),
  }));
  const selectedItemList = ref<Array<Record<string, any>>>([]);
  const {
    getSearchParamsPost,
    appendSearchParams,
    mergeAndReplaceSearchParams,
    replaceSearchParams,
  } = useUrlSearch();
  const urlSearchParams = getSearchParamsPost('event_filters');

  const conditionList = computed(() => GlobalChoices.value.event_filter_operator);
  const eventFiltersParams = computed(() => {
    const data = selectedItemList.value.map(item => ({
      field: item.field_name,
      display_name: item.display_name,
      operator: item.operator,
      // 判断 item.value 是否是数组
      value: _.isArray(item.value) ? item.value.join(',') : item.value,
      ...(item.type === 'basic_event_field' ? { type: item.type } : {}),
    }));
    return data;
  });

  const selectedItemListOperator = ref();

  const {
    data: GlobalChoices,
  } = useRequest(MetaManageService.fetchGlobalChoices, {
    defaultValue: {},
    manual: true,
  });
  const handleOperatorChange = (val: Record<string, any>) => {
    const isNewOperatorInOrNotIn = val.operator === 'IN' || val.operator === 'NOT IN';
    // 找到当前项的操作符
    const currentItem = selectedItemListOperator.value.find((item: Record<string, any>) => item.id === val.id);
    const isOldOperatorInOrNotIn = currentItem.operator === 'IN' || currentItem.operator === 'NOT IN';

    selectedItemList.value = selectedItemList.value.map((item) => {
      if (item.id === val.id) {
        if (isOldOperatorInOrNotIn && isNewOperatorInOrNotIn) {
          return {
            ...item,
            operator: val.operator,
            value: item.value,
          };
        } if (isOldOperatorInOrNotIn && !isNewOperatorInOrNotIn) {
          return {
            ...item,
            operator: val.operator,
            value: '',
          };
        } if (!isOldOperatorInOrNotIn && isNewOperatorInOrNotIn) {
          return {
            ...item,
            operator: val.operator,
            value: [],
          };
        }
        return {
          ...item,
          operator: val.operator,
          value: item.value,
        };
      }
      return item;
    });
    selectedItemListOperator.value = selectedItemList.value.map(item => ({
      id: item.id,
      operator: item.operator,
    }));
  };
  const pasteFn = (value: string) => ([{ id: value, name: value }]);
  // 删除
  const handleRemove = (val: string) => {
    // 使用filter删除指定项目，filter会保持剩余元素的相对顺序
    selectedItemList.value = selectedItemList.value.filter(item => item.id !== val);
    selectedVal.value = selectedItemList.value.map(item => item.id);
    const EventFiltersParams = {
      ...getSearchParams(),
      event_filters: eventFiltersParams.value,
    };
    replaceSearchParams(EventFiltersParams);
  };
  // 更多选项 选择
  const handleSelectChange = (val: string[]) => {
    // 按照勾选顺序构建新的列表并去重
    const newSelectedItemList = [];
    const seenIds = new Set();

    for (const id of val) {
      if (seenIds.has(id)) continue; // 去重

      const item = selectedItems.value.find(item => item.id === id);
      if (item) {
        const existingItem = selectedItemList.value.find(existing => existing.id === id);
        newSelectedItemList.push({
          ...item,
          value: existingItem?.value || '',
          operator: existingItem?.operator || '=',
        });
        seenIds.add(id);
      }
    }

    selectedItemList.value = newSelectedItemList;
    selectedItemListOperator.value = newSelectedItemList.map((item: Record<string, any>) => ({
      id: item.id,
      operator: item.operator,
    }));
  };
  const renderType = ref<keyof typeof comMap>('key');
  if (comMap[urlSearchParams[SEARCH_TYPE_QUERY_KEY] as keyof typeof comMap]) {
    renderType.value = urlSearchParams[SEARCH_TYPE_QUERY_KEY] as keyof typeof comMap;
  }

  const renderComponent = computed(() => comMap[renderType.value]);
  // 转单
  const handleBatch = () => {
    emit('batch');
  };
  // 批量导出
  const {
    run: submitRiskExport,
    loading: isExportRequestLoading,
  } = useRequest(RiskManageService.submitRiskExport, {
    defaultValue: null,
  });

  let exportPromise: Promise<unknown> | null = null;

  const handleExport = async () => {
    if (props.exportDisabled) {
      return;
    }
    if (!props.exportRequest) {
      return;
    }
    await props.exportRequest();
  };

  const handleExportData = (
    val: string[],
    type: string,
    options?: RiskExportDataOptions,
  ) => {
    if (isExportRequestLoading.value && exportPromise) {
      return exportPromise;
    }
    const isAsyncExport = options?.async === true;
    const exportParams: Record<string, any> = {
      risk_view_type: type,
      async: isAsyncExport,
    };
    if (options?.filters) {
      exportParams.filters = options.filters;
    } else if (val.length) {
      exportParams.risk_ids = val;
    }
    exportPromise = submitRiskExport(exportParams as Parameters<typeof submitRiskExport>[0])
      .then((result) => {
        if (isAsyncExport) {
          const asyncResult = result as { message?: string };
          messageSuccess(asyncResult?.message || t('导出任务已提交'));
          return result;
        }
        if (options?.showSuccessMessage !== false) {
          messageSuccess(t('导出成功'));
        }
        return result;
      })
      .finally(() => {
        exportPromise = null;
      });
    return exportPromise;
  };


  const searchModel = ref<Record<string, any>>({
    datetime: [
      dayjs(Date.now() - (86400000 * 182)).format('YYYY-MM-DD HH:mm:ss'),
      dayjs().format('YYYY-MM-DD HH:mm:ss'),
    ],
    datetime_origin: [
      'now-6M',
      'now',
    ],
  });

  const normalizeParamArray = (value: unknown) => {
    if (_.isArray(value)) {
      return value.map(item => (item === null ? '' : item.toString())).filter(item => item !== '');
    }
    if (value === null || value === '') {
      return [];
    }
    return value?.toString().split(',') ?? [];
  };
  // 解析 url 上面附带的查询参数
  Object.keys(urlSearchParams).forEach((searchFieldName) => {
    const config = props.fieldConfig[searchFieldName];
    if (!config) {
      return;
    }
    if (urlSearchParams[searchFieldName] === undefined
      || urlSearchParams[searchFieldName] === null
      || urlSearchParams[searchFieldName] === '') return;
    // 场景选择器写入的占位值、以及系统范围的 scene_id，都不是「所属场景」筛选
    if (searchFieldName === 'scene_id') {
      const sceneId = String(urlSearchParams.scene_id);
      if (sceneId === 'allSecen' || sceneId === 'allSystem') return;
      if (isSystemScopedContextQuery(urlSearchParams)) return;
    }
    if (config.type !== 'string') {
      searchModel.value[searchFieldName] = normalizeParamArray(urlSearchParams[searchFieldName]);
    } else {
      const value = urlSearchParams[searchFieldName];
      searchModel.value[searchFieldName] = value === null ? '' : value.toString();
    }
  });
  applyDatetimeUrlParams(searchModel.value, urlSearchParams, normalizeParamArray);

  const handleRenderTypeChange = () => {
    if (renderType.value === 'key') {
      ensureDatetimeSynced(searchModel.value);
    }
    renderType.value = renderType.value === 'key' ? 'value' : 'key';
    const nextType = renderType.value;
    nextTick(() => {
      appendSearchParams({
        [SEARCH_TYPE_QUERY_KEY]: nextType,
      });
      emit('changeTableHeight');
    });
  };
  const allText = t('全部');
  const normalizeSearchArray = (value: Array<string | number>) => (
    value
      .map(item => (item === null ? '' : item.toString()))
      .filter(item => item !== '' && item !== allText)
  );
  const getSearchParams = () => {
    if (isRelativeDatetimeOrigin(searchModel.value.datetime_origin)) {
      searchModel.value.datetime = syncDatetimeFromOrigin(searchModel.value.datetime_origin);
    }
    const result = Object.keys(searchModel.value).reduce((result, key) => {
      const value = searchModel.value[key];
      if (key === 'datetime') {
        return {
          ...result,
          start_time: value[0],
          end_time: value[1],
        };
      }
      if (value === allText) {
        return result;
      }
      if (!_.isEmpty(value)) {
        if (_.isArray(value)) {
          const normalized = normalizeSearchArray(value);
          if (normalized.length === 0) {
            return result;
          }
          return {
            ...result,
            [key]: normalized.join(','),
          };
        }
        return {
          ...result,
          [key]: value,
        };
      }
      return result;
    }, {} as Record<string, any>);
    return result;
  };
  // 提交搜索条件
  const syncSearchParamsToUrl = (options?: { includeEventFilters?: boolean }) => {
    const searchParams = getSearchParams();
    const replaceUrl: Record<string, any> = { ...searchParams };
    if (Array.isArray(searchModel.value.datetime_origin) && searchModel.value.datetime_origin.length) {
      replaceUrl.datetime_origin = searchModel.value.datetime_origin.join(',');
    }
    if (options?.includeEventFilters !== false && eventFiltersParams.value.length > 0) {
      replaceUrl.event_filters = eventFiltersParams.value;
    }
    mergeAndReplaceSearchParams(replaceUrl);
  };
  const handleSubmit = (isClear = false) => {
    emit('change', getSearchParams(), eventFiltersParams.value, isClear);
  };
  const syncTableFilterFields = (filters: Record<string, any>) => {
    searchModel.value = applyTableFiltersToSearchModel(
      searchModel.value,
      filters,
      props.fieldConfig,
    );
    syncSearchParamsToUrl();
    emit('sync', getSearchParams(), eventFiltersParams.value);
  };
  const handleClear = () => {
    searchModel.value = {
      datetime: [
        dayjs(Date.now() - (86400000 * 182)).format('YYYY-MM-DD HH:mm:ss'),
        dayjs().format('YYYY-MM-DD HH:mm:ss'),
      ],
      datetime_origin: [
        'now-6M',
        'now',
      ],
    };
    selectedItemList.value = selectedItemList.value.map(item => ({
      ...item,
      value: '',
      operator: '=',
    }));

    selectedVal.value = selectedItemList.value.map(item => item.id);
    syncSearchParamsToUrl({ includeEventFilters: false });
    handleSubmit(true);
  };
  const findIdByDisplayAndField = (display: string, field: string, ary: Array<Record<string, any>>) => {
    const foundItem = ary.find(item => item
      && item.display_name === display
      && item.field_name === field);

    return foundItem ? foundItem.id : null;
  };

  const handleUpdateModelValue = (val: any) => {
    emit('modelValueWatch', val);
  };

  const handleValueChange = (val: any[], changeItem: Record<string, any>) => {
    let processedVal = val;
    if (Array.isArray(val)) {
      // 处理包含逗号分隔的字符串，拆分并去重
      const flattenedValues: any[] = [];
      val.forEach((item) => {
        if (typeof item === 'string' && item.includes(',')) {
          // 拆分逗号分隔的字符串，并去除空白字符
          const splitItems = item.split(',').map(s => s.trim())
            .filter(s => s !== '');
          flattenedValues.push(...splitItems);
        } else {
          flattenedValues.push(item);
        }
      });
      // 去重
      processedVal = [...new Set(flattenedValues)];
    }

    selectedItemList.value = selectedItemList.value.map((item) => {
      if (item.id === changeItem.id) {
        return {
          ...item,
          value: processedVal,
        };
      }
      return item;
    });
  };

  watch(() => selectedItems.value, (val) => {
    selectedVal.value =  eventFiltersParams.value.map((item) => {
      const foundId = findIdByDisplayAndField(item.display_name, item.field, val);
      return foundId;
    });
  });
  onMounted(() => {
    if (urlSearchParams?.event_filters) {
      selectedItemList.value = urlSearchParams?.event_filters?.map((item: Record<string, any>) => ({
        id: item.id ? item.id :  `${item.field}:${item.display_name}`,
        field_name: item.field,
        display_name: item.display_name,
        operator: item.operator,
        value: (item.operator === 'IN' || item.operator === 'NOT IN') ? item.value.split(',') : item.value,
        ...(item.type ? { type: item.type } : {}),
      }));
      selectedItemListOperator.value = urlSearchParams?.event_filters?.map((item: Record<string, any>) => ({
        id: item.id ? item.id :  `${item.field}:${item.display_name}`,
        operator: item.operator,
      }));
    }
    ensureDatetimeSynced(searchModel.value);
    nextTick(() => {
      syncSearchParamsToUrl();
      handleSubmit();
    });
  });

  defineExpose<Exposes>({
    clearValue() {
      handleClear();
    },
    exportData(val: string[], type: string, options?: ExportOptions) {
      return handleExportData(val, type, options);
    },
    initSelectedItems(val) {
      selectedItems.value = val;
    },
    getSelectedItemList() {
      return selectedItemList.value;
    },
    syncTableFilterFields,
  });

</script>
<style lang="postcss">
.search-add-condition {
  display: inline-flex;
  align-items: center;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;
}

.search-add-condition-icon {
  display: inline-flex;
  margin-right: var(--bk-theme-space-4);
  font-size: var(--bk-theme-font-size-sm);
  line-height: 1;
}

.analysis-search-box {
  position: relative;

  .panel-toggle-btn {
    position: absolute;
    bottom: 0;
    left: 50%;
    display: flex;
    width: 64px;
    height: 16px;
    justify-content: center;
    align-items: center;
    font-size: 12px;
    color: var(--bk-theme-surface-default);
    text-align: center;
    cursor: pointer;
    background: var(--bk-theme-border-default);
    border-radius: 0 0 var(--bk-theme-table-frame-radius) var(--bk-theme-table-frame-radius);
    transform: translate(-50%, 100%);
    transition: all .15s;

    &:hover {
      background: var(--bk-theme-border-strong);
    }

    &.is-floded {
      i {
        transform: rotateZ(-180deg);
      }
    }
  }
}


.box-row {
  display: grid;
  margin-bottom: var(--bk-theme-space-12);
  grid-template-columns: repeat(4, 1fr);
  gap: var(--bk-theme-space-16) var(--bk-theme-space-16);

  .more-list-item {
    .list-item-lable {
      display: flex;
      align-items: center;
      justify-content: space-between;
      width: 100%;

      .item-label {
        font-size: 12px;
        line-height: 20px;
        color: var(--bk-theme-text-default);
        vertical-align: top;
      }

      .close-btn {
        color: var(--bk-theme-text-default);
        cursor: pointer;
      }
    }


    .item-value {
      display: flex;
      padding-top: var(--bk-theme-space-6);
    }
  }
}

.reassignment-btn-wrapper {
  display: inline-flex;
  margin-right: var(--bk-theme-space-8);

  &.is-reassignment-disabled {
    cursor: not-allowed;

    .bk-button {
      pointer-events: none;
    }
  }
}
</style>

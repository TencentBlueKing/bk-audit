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
  <div class="nl-search-box bk-theme-search-card">
    <div
      class="nl-search-box-decor"
      aria-hidden="true" />
    <!-- 智能搜索标题 -->
    <div
      v-if="aiCapabilityEnabled"
      class="nl-search-header">
      <img
        class="nl-search-header-icon"
        :src="aiXiaojingIcon">
      <span class="nl-search-header-title">{{ t('智能搜索') }}</span>
    </div>

    <!-- 自然语言搜索输入框 -->
    <nl-input
      v-if="aiCapabilityEnabled"
      ref="nlInputRef"
      :history-refresh-key="historyRefreshKey"
      :loading="isNLSearching"
      :risk-view-type="riskViewType"
      @submit="handleNLSubmit" />

    <!-- NLP 解析结果提示（未识别搜索条件时的红色警告提示） -->
    <div
      v-if="aiCapabilityEnabled && showParseWarning"
      class="nl-search-warning-tips">
      <div class="nl-search-warning-content">
        <img
          class="nl-search-warning-icon"
          :src="infoIcon">
        <span>{{ t('未识别到有效搜索条件，请输入责任人、风险等级、处理状态等关键词') }}</span>
      </div>
      <audit-icon
        class="nl-search-warning-close"
        type="close"
        @click="handleCloseWarning" />
    </div>

    <!-- 条件标签区域 -->
    <div class="nl-search-condition-area">
      <!-- 解析后的条件标签  -->
      <condition-tags
        ref="conditionTagsRef"
        :condition-list="conditionList"
        :event-field-items="selectedItemList"
        :field-config="fieldConfig"
        :search-model="searchModel"
        @clear-all="handleClear"
        @finish-edit="handleConditionFinishEdit"
        @remove="handleRemoveCondition"
        @remove-event-field="handleRemoveEventField"
        @start-edit="handleConditionStartEdit"
        @update="handleUpdateCondition"
        @update-event-operator="handleUpdateEventOperator"
        @update-event-value="handleUpdateEventValue">
        <add-condition
          :event-fields="selectedItems"
          :field-config="fieldConfig"
          :selected-event-field-ids="selectedVal"
          :selected-fields="selectedFieldNames"
          @add-event-field="handleAddEventField"
          @add-field="handleAddField"
          @remove-event-field="handleRemoveEventField" />
      </condition-tags>
    </div>
  </div>
</template>
<script setup lang="ts">
  import dayjs from 'dayjs';
  import _ from 'lodash';
  import { Message } from 'bkui-vue';
  import {
    computed,
    h,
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
  import useUrlSearch from '@hooks/use-url-search';

  import AuditIcon from '@components/audit-icon';
  import type { IFieldConfig } from '@components/search-box/components/render-field-config/config';
  import { isPageReload } from '@utils/assist';
  import { isAiCapabilityEnabled, readStoredAuditConfig } from '@utils/feature-toggle';
  import { applyTableFiltersToSearchModel } from '@utils/sync-table-filter-fields';
  import {
    applyDatetimeUrlParams,
    ensureDatetimeSynced,
    isRelativeDatetimeOrigin,
    syncDatetimeFromOrigin,
  } from '@utils/sync-datetime-from-url';

  import { RISK_STATUS_TAG_MAP } from '@views/risk-manage/constants';

  import aiXiaojingIcon from '@/images/aixiaojing.svg?inline';
  import infoIcon from '@/images/info.svg';
  import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

  import AddCondition from './components/add-condition.vue';
  import ConditionTags from './components/condition-tags.vue';
  import NlInput from './components/nl-input.vue';
  import useNLParse from './hooks/use-nl-parse';
  import type { INLSearchBoxExposes } from './types';
  import type { RiskExportDataOptions } from '@hooks/use-risk-export-types';

  interface Emits {
    (e: 'change', value: Record<string, any>, otherValue?: any, isClear?: boolean): void;
    (e: 'sync', value: Record<string, any>, otherValue?: any): void;
    (e: 'export'): void;
    (e: 'batch'): void;
    (e: 'modelValueWatch', value: Record<string, any>): void;
    (e: 'parsing', value: boolean): void;
  }
  interface Props {
    fieldConfig: Record<string, IFieldConfig>;
    scenes?: Array<{ scene_id: number; name: string }>;
    riskViewType?: string;
    /** 固定场景范围，不随页面场景选择器变化 */
    scopeType?: string;
    /** 页面带顶部场景选择器：URL 中的 scene_id/scope_* 是场景上下文，不能当作「所属场景」筛选读写 */
    withSceneSelector?: boolean;
  }

  const props = withDefaults(defineProps<Props>(), {
    scenes: undefined,
    riskViewType: 'all',
    scopeType: '',
    withSceneSelector: false,
  });

  const emit = defineEmits<Emits>();

  const riskViewType = computed(() => props.riskViewType || 'all');
  const aiCapabilityEnabled = isAiCapabilityEnabled(readStoredAuditConfig());

  const { t } = useI18n();
  const { messageSuccess } = useMessage();
  const statusToMap = RISK_STATUS_TAG_MAP;
  const nlInputRef = ref();
  const conditionTagsRef = ref();
  const historyRefreshKey = ref(0);
  // URL 参数同步（与 search-box 保持一致）
  const {
    getSearchParamsPost,
    mergeAndReplaceSearchParams,
    replaceSearchParams,
  } = useUrlSearch();
  const urlSearchParams = getSearchParamsPost('event_filters');
  const shouldRestoreFromUrl = !isPageReload();
  // 搜索模型（与 search-box 完全一致的数据结构）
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

  // 解析 URL 上面附带的查询参数（与 search-box 一致）
  const normalizeParamArray = (value: unknown) => {
    if (_.isArray(value)) {
      return value.map(item => (item === null ? '' : item.toString())).filter(item => item !== '');
    }
    if (value === null || value === '') {
      return [];
    }
    return value?.toString().split(',') ?? [];
  };

  if (shouldRestoreFromUrl) {
    Object.keys(urlSearchParams).forEach((searchFieldName) => {
      const config = props.fieldConfig[searchFieldName];
      if (!config) return;
      if (urlSearchParams[searchFieldName] === undefined
        || urlSearchParams[searchFieldName] === null
        || urlSearchParams[searchFieldName] === '') return;
      // 场景选择器写入的 scene_id（含 allSecen/allSystem、以及带 scope_type 的空间上下文残留）不是「所属场景」筛选
      if (searchFieldName === 'scene_id') {
        const sceneId = String(urlSearchParams.scene_id);
        if (
          sceneId === 'allSecen'
          || sceneId === 'allSystem'
          || props.scopeType
          || props.withSceneSelector
          || urlSearchParams.scope_type
        ) return;
      }
      if (config.type !== 'string') {
        searchModel.value[searchFieldName] = normalizeParamArray(urlSearchParams[searchFieldName]);
      } else {
        const value = urlSearchParams[searchFieldName];
        searchModel.value[searchFieldName] = value === null ? '' : value.toString();
      }
    });
    applyDatetimeUrlParams(searchModel.value, urlSearchParams, normalizeParamArray);
  }

  // 事件字段相关（与 search-box 完全一致）
  const selectedVal = ref<string[]>([]);
  const selectedItems = ref<Array<Record<string, any>>>([]);
  const selectedItemList = ref<Array<Record<string, any>>>([]);
  const selectedItemListOperator = ref<Array<Record<string, any>>>([]);

  const {
    data: GlobalChoices,
  } = useRequest(MetaManageService.fetchGlobalChoices, {
    defaultValue: {},
    manual: true,
  });

  const conditionList = computed(() => GlobalChoices.value.event_filter_operator);

  const eventFiltersParams = computed(() => selectedItemList.value.map(item => ({
    field: item.field_name,
    display_name: item.display_name,
    operator: item.operator,
    value: _.isArray(item.value) ? item.value.join(',') : item.value,
    ...(item.type === 'basic_event_field' ? { type: item.type } : {}),
  })));

  // 当前已选择的风险字段名列表（用于 add-condition 组件判断哪些已选中）
  const selectedFieldNames = computed(() => Object.keys(searchModel.value).filter(key => key !== 'datetime_origin' && props.fieldConfig[key]));

  // 生成当前搜索条件的快照字符串
  const takeSearchSnapshot = () => JSON.stringify({
    model: searchModel.value,
    eventFilters: selectedItemList.value.map(item => ({
      id: item.id,
      operator: item.operator,
      value: item.value,
    })),
  });
  // 编辑开始前的快照
  let editSnapshot = '';

  const {
    data: riskStatusCommon,
    run: fetchRiskStatusCommon,
  } = useRequest(RiskManageService.fetchRiskStatusCommon, {
    manual: true,
    defaultValue: [],
  });

  // NLP 自然语言解析
  const {
    parse,
    clearParseResult,
  } = useNLParse();

  const parseSuccessMessage = ref<any>('');
  const optionsCache = ref<Record<string, Array<Record<string, any>>>>({});
  // 是否显示未识别警告提示
  const showParseWarning = ref(false);

  // 是否处于智能搜索整体流程中（NLP 解析 + 表格数据加载）
  const isNLSearching = ref(false);

  const getDisplayValue = (value: any): string => {
    if (Array.isArray(value)) {
      return value.map(item => getDisplayValue(item)).filter(Boolean)
        .join('，');
    }
    if (_.isPlainObject(value)) {
      return String(value.display_name || value.name || value.label || value.id || value.value || '');
    }
    if (_.isNil(value) || value === '') {
      return '--';
    }
    return String(value);
  };

  const getConditionTags = () => {
    const datetimeTags: any[] = [];
    const otherTags: any[] = [];

    Object.entries(props.fieldConfig).forEach(([fieldName, config]) => {
      if (config.type === 'datetimerange') {
        const value = searchModel.value[fieldName] || searchModel.value.datetime || [];
        datetimeTags.push({
          fieldName,
          label: config.label,
          value,
          type: config.type,
          config,
          removable: false,
        });
      }
    });

    Object.keys(searchModel.value).forEach((fieldName) => {
      if (fieldName === 'datetime' || fieldName === 'datetime_origin' || fieldName === 'sort') return;
      const config = props.fieldConfig[fieldName];
      if (!config || config.type === 'datetimerange') return;

      const value = searchModel.value[fieldName];
      otherTags.push({
        fieldName,
        label: config.label,
        value: (value !== undefined && value !== null) ? value : '',
        type: config.type,
        config,
        removable: true,
      });
    });

    return [...datetimeTags, ...otherTags];
  };

  const loadFieldOptions = async (fieldName: string, config: IFieldConfig) => {
    if (!config.service) {
      return [];
    }
    if (optionsCache.value[fieldName]) {
      return optionsCache.value[fieldName];
    }
    try {
      const data = await config.service(config.defaultParams || {});
      const valName = config.valName || 'id';
      const options = config.filterList
        ? data.filter((item: Record<string, any>) => !config.filterList?.includes(item[valName]))
        : data;
      optionsCache.value[fieldName] = options;
      return options;
    } catch {
      optionsCache.value[fieldName] = [];
      return [];
    }
  };

  const getOptionLabel = (config: IFieldConfig, option: Record<string, any>) => {
    if (config.formatLabel) {
      return config.formatLabel(option);
    }
    const labelName = config.labelName || 'name';
    return option[labelName];
  };

  const getTagDisplayValues = async (tag: ReturnType<typeof getConditionTags>[number]) => {
    if (tag.type !== 'select') {
      return Array.isArray(tag.value)
        ? tag.value.map((item: any) => getDisplayValue(item)).filter(Boolean)
        : [getDisplayValue(tag.value)];
    }
    const options = await loadFieldOptions(tag.fieldName, tag.config);
    if (!options.length) {
      return Array.isArray(tag.value)
        ? tag.value.map((item: any) => String(item))
        : [getDisplayValue(tag.value)];
    }
    const valName = tag.config.valName || 'id';
    const values = Array.isArray(tag.value) ? tag.value : [tag.value];
    return values.map((value: any) => {
      const matched = options.find((item: any) => String(item[valName]) === String(value));
      return matched ? getOptionLabel(tag.config, matched) : String(value);
    });
  };

  const renderRiskLevelNode = (values: string[]) => {
    const riskLevelStyleMap: Record<string, { label: string; color: string }> = {
      HIGH: { label: t('高'), color: '#ea3636' },
      MIDDLE: { label: t('中'), color: '#ff9c01' },
      LOW: { label: t('低'), color: '#979ba5' },
    };
    return h('span', {
      style: 'display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;vertical-align:middle;',
    }, values.map((value) => {
      const config = riskLevelStyleMap[String(value)];
      return h('span', {
        style: `display:inline-flex;align-items:center;padding:3px 8px;border-radius:var(--bk-theme-tag-radius);color:#fff;background:${config?.color || '#c4c6cc'};line-height:18px;vertical-align:middle;`,
      }, config?.label || value);
    }));
  };

  const renderStatusNode = (values: string[], labels: string[]) => h('span', {
    style: 'display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;vertical-align:middle;',
  }, values.map((value, index) => {
    const config = statusToMap[String(value)] || {};
    const themeStyleMap: Record<string, string> = {
      info: 'color:#3a84ff;background:#edf4ff;border:1px solid #a3c5fd;',
      warning: 'color:#ff9e00;background:#fff3e1;border:1px solid #ffd48a;',
      success: 'color:#0ca668;background:#e4faf0;border:1px solid rgba(12,166,104,.3);',
    };
    return h('span', {
      style: `display:inline-flex;align-items:center;padding:1px 8px;font-size:12px;line-height:18px;border-radius:2px;${themeStyleMap[config.tag] || 'color:#63656e;background:#f0f1f5;border:1px solid #dcdee5;'}`,
    }, [
      h('span', { style: 'display:flex;align-items:center;' }, [
        h(AuditIcon as any, {
          type: config.icon,
          style: `margin-right: 6px; color: ${config.color || ''}; font-size: 14px;`,
        }),
        h('span', labels[index] || value || '--'),
      ]),
    ]);
  }));

  const renderRiskLabelNode = (values: string[]) => h('span', {
    style: 'display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;vertical-align:middle;',
  }, values.map((value) => {
    const isMisreport = value === 'misreport';
    return h('span', {
      style: `display:inline-flex;align-items:center;padding:1px 8px;font-size:12px;border-radius:11px;line-height:18px;border:1px solid ${isMisreport ? '#ea35364d' : 'rgb(20 165 104 / 30%)'};background:${isMisreport ? '#fedddc99' : '#e4faf0'};color:${isMisreport ? '#ea3536' : '#14a568'};vertical-align:middle;`,
    }, isMisreport ? t('误报') : t('正常'));
  }));

  const renderCommonTagNode = (values: string[]) => h('span', {
    style: 'display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;vertical-align:middle;',
  }, values.map(value => h('span', {
    class: 'audit-ellipsis-tag',
    style: 'display:inline-block;align-items:center;padding:1px 8px;font-size:12px;line-height:18px;color:#63656e;background:#f0f1f5;border:1px solid #dcdee5;border-radius:2px;vertical-align:middle;',
  }, value || '--')));

  const renderEditTagNode = (values: string[]) => h('span', {
    style: 'display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;vertical-align:middle;',
  }, values.map(value => h('span', {
    class: 'audit-ellipsis-tag',
    style: 'display:inline-block;align-items:center;padding:1px 8px;font-size:12px;line-height:18px;color:#63656e;background:#f0f1f5;border:1px solid #dcdee5;border-radius:2px;vertical-align:middle;',
  }, value || '--')));

  const renderPlainTextNode = (values: string[]) => h('span', values.join('，') || '--');

  const renderTagValueNode = async (tag: ReturnType<typeof getConditionTags>[number]) => {
    const displayValues = await getTagDisplayValues(tag);
    if (tag.fieldName === 'risk_level') {
      return renderRiskLevelNode(Array.isArray(tag.value) ? tag.value.map(String) : [String(tag.value)]);
    }
    if (tag.fieldName === 'status') {
      const rawValues = Array.isArray(tag.value) ? tag.value.map(String) : [String(tag.value)];
      const labels = rawValues.map((value: string, index: number) => (
        riskStatusCommon.value.find((item: any) => item.id === value)?.name
        || displayValues[index]
        || value
      ));
      return renderStatusNode(rawValues, labels);
    }
    if (tag.fieldName === 'risk_label') {
      return renderRiskLabelNode(Array.isArray(tag.value) ? tag.value.map(String) : [String(tag.value)]);
    }
    if (tag.fieldName === 'has_report') {
      return renderCommonTagNode(displayValues);
    }
    if (['tags', 'operator', 'current_operator', 'notice_users'].includes(tag.fieldName)) {
      return renderEditTagNode(displayValues);
    }
    return renderPlainTextNode(displayValues);
  };

  const getRecognizedTagsFromFilterConditions = (filterConditions: Record<string, any>) => (
    Object.entries(fieldTransformMap).reduce((result, [field, transform]) => {
      if (!Object.prototype.hasOwnProperty.call(filterConditions, field)) {
        return result;
      }
      const config = props.fieldConfig[field];
      if (!config || config.type === 'datetimerange') {
        return result;
      }

      const value = filterConditions[field];
      const hasValue = transform === 'bool-array'
        ? value !== undefined
        : value !== undefined && value !== null && value !== '';
      if (!hasValue) {
        return result;
      }

      result.push({
        fieldName: field,
        label: config.label,
        value: transformFieldValue(value, transform),
        type: config.type,
        config,
        removable: true,
      });
      return result;
    }, [] as ReturnType<typeof getConditionTags>)
  );

  const buildParseSuccessMessage = async (filterConditions: Record<string, any>) => {
    const recognizedTags = getRecognizedTagsFromFilterConditions(filterConditions);
    if (!recognizedTags.length) {
      return t('已识别到搜索条件');
    }
    const visibleTags = await Promise.all(recognizedTags.map(async tag => ({
      label: t(tag.label),
      valueNode: await renderTagValueNode(tag),
    })));

    return h('span', {
      style: 'display:inline;line-height:30px;max-width:100%;white-space:normal;word-break:break-word;',
    }, [
      h('span', `${t('已识别为')}`),
      ...visibleTags.flatMap((item, index) => ([
        h('span', {
          style: 'display:inline;white-space:normal;',
        }, [
          h('span', `${item.label}：`),
          item.valueNode,
        ]),
        ...(index < visibleTags.length - 1 ? [h('span', '；')] : []),
      ])),
    ]);
  };

  const showParseSuccessTip = () => {
    historyRefreshKey.value += 1;
    nlInputRef.value?.clear();
    Message({
      theme: 'success',
      message: parseSuccessMessage.value || t('已识别到搜索条件'),
      delay: 8000,
      width: 720,
      extCls: 'audit-nl-success-message',
    });
  };

  // 关闭警告提示
  const handleCloseWarning = () => {
    showParseWarning.value = false;
  };

  /**
   * 将 filter_conditions 中的字段映射到 searchModel
   * filter_conditions 的结构与 ListRisk 接口请求参数一致
   */

  // 字段转换类型：wrap-array 单值包数组, split-array 逗号分隔转数组, direct 直接赋值, bool-array 布尔转字符串数组
  type FieldTransform = 'wrap-array' | 'split-array' | 'direct' | 'bool-array';

  // 字段映射表：字段名 → 转换类型
  const fieldTransformMap: Record<string, FieldTransform> = {
    risk_level: 'split-array',
    status: 'split-array',
    operator: 'split-array',
    current_operator: 'split-array',
    notice_users: 'split-array',
    risk_label: 'split-array',
    strategy_id: 'split-array',
    tags: 'split-array',
    scene_id: 'split-array',
    // 直接赋值的字段
    risk_id: 'direct',
    event_content: 'direct',
    title: 'direct',
    // 布尔值转字符串数组的字段
    has_report: 'bool-array',
  };

  // 根据转换类型对字段值进行转换
  const transformFieldValue = (value: any, transform: FieldTransform) => {
    switch (transform) {
    case 'wrap-array':
      return [value];
    case 'split-array':
      return value.split(',').map((id: string) => id.trim());
    case 'direct':
      return value;
    case 'bool-array':
      return [String(value)];
    default:
      return value;
    }
  };

  const createDefaultDatetime = () => ([
    dayjs(Date.now() - (86400000 * 182)).format('YYYY-MM-DD HH:mm:ss'),
    dayjs().format('YYYY-MM-DD HH:mm:ss'),
  ]);

  const createDefaultDatetimeOrigin = () => ([
    'now-6M',
    'now',
  ]);

  const normalizeEventFilterValue = (operator: string, value: any) => {
    const isInOperator = operator === 'IN' || operator === 'NOT IN';
    if (isInOperator && typeof value === 'string') {
      return value.split(',');
    }
    return value;
  };

  const syncEventFilterState = () => {
    selectedVal.value = selectedItemList.value.map(item => item.id);
    selectedItemListOperator.value = selectedItemList.value.map(item => ({
      id: item.id,
      operator: item.operator,
    }));
  };

  const applyFilterConditions = (filterConditions: Record<string, any>) => {
    const defaultDatetime = createDefaultDatetime();
    const defaultDatetimeOrigin = createDefaultDatetimeOrigin();
    const nextModel = _.cloneDeep(searchModel.value);

    if (!Array.isArray(nextModel.datetime) || nextModel.datetime.length < 2) {
      nextModel.datetime = defaultDatetime;
    }
    if (!Array.isArray(nextModel.datetime_origin) || nextModel.datetime_origin.length < 2) {
      nextModel.datetime_origin = defaultDatetimeOrigin;
    }

    // 仅覆盖 AI 本次明确识别出的时间条件，未识别则保留当前条件
    // 用户使用「最近 xx」等相对说法时后端返回 datetime_origin（如 ['now-4d', 'now']），以其为准保持相对窗口
    const nlDatetimeOrigin = filterConditions.datetime_origin;
    if (Array.isArray(nlDatetimeOrigin)
      && nlDatetimeOrigin.length >= 2
      && isRelativeDatetimeOrigin(nlDatetimeOrigin)) {
      const origin = nlDatetimeOrigin.map(String);
      nextModel.datetime_origin = origin;
      nextModel.datetime = syncDatetimeFromOrigin(origin);
    } else if (filterConditions.start_time || filterConditions.end_time) {
      const currentDatetime = Array.isArray(nextModel.datetime) && nextModel.datetime.length >= 2
        ? nextModel.datetime
        : defaultDatetime;
      const startTime = filterConditions.start_time
        ? dayjs(filterConditions.start_time).format('YYYY-MM-DD HH:mm:ss')
        : currentDatetime[0];
      const endTime = filterConditions.end_time
        ? dayjs(filterConditions.end_time).format('YYYY-MM-DD HH:mm:ss')
        : currentDatetime[1];
      nextModel.datetime = [startTime, endTime];
      nextModel.datetime_origin = [startTime, endTime];
    }

    // 仅覆盖本次命中的字段，未命中的保留现有标签
    Object.entries(fieldTransformMap).forEach(([field, transform]) => {
      if (!Object.prototype.hasOwnProperty.call(filterConditions, field)) {
        return;
      }
      const value = filterConditions[field];
      const hasValue = transform === 'bool-array'
        ? value !== undefined
        : value !== undefined && value !== null && value !== '';
      if (!hasValue) {
        return;
      }
      nextModel[field] = transformFieldValue(value, transform);
    });

    // 处理排序条件
    if (Array.isArray(filterConditions.sort) && filterConditions.sort.length > 0) {
      const needSecondarySortFields = ['risk_level', 'last_operate_time', 'display_status'];
      const sortArray: string[] = [...filterConditions.sort];
      const primaryField = sortArray[0].replace(/^-/, '');
      const isEventDataSort = primaryField.startsWith('event_data.');
      if (!isEventDataSort
        && needSecondarySortFields.includes(primaryField)
        && !sortArray.includes('-event_time')) {
        sortArray.push('-event_time');
      }
      nextModel.sort = sortArray;
    }

    searchModel.value = nextModel;

    // 事件字段按字段增量合并：已存在则替换操作符和值，不存在则追加
    if (Array.isArray(filterConditions.event_filters) && filterConditions.event_filters.length > 0) {
      const mergedEventFilters = [...selectedItemList.value];
      filterConditions.event_filters.forEach((ef: any) => {
        const id = `${ef.field}:${ef.display_name}`;
        const nextItem = {
          id,
          field_name: ef.field,
          display_name: ef.display_name,
          operator: ef.operator,
          value: normalizeEventFilterValue(ef.operator, ef.value),
          ...(ef.type ? { type: ef.type } : {}),
        };
        const matchIndex = mergedEventFilters.findIndex(item => item.id === id);
        if (matchIndex > -1) {
          mergedEventFilters.splice(matchIndex, 1, {
            ...mergedEventFilters[matchIndex],
            operator: nextItem.operator,
            value: nextItem.value,
          });
          return;
        }
        mergedEventFilters.push(nextItem);
      });
      selectedItemList.value = mergedEventFilters;
      syncEventFilterState();
    }
  };

  const getNlParseScope = () => {
    if (props.withSceneSelector) {
      return getSceneSystemParams();
    }
    return {
      scope_type: props.scopeType || urlSearchParams.scope_type,
      scope_id: props.scopeType ? '' : urlSearchParams.scope_id,
    };
  };

  const getNlParseOptions = () => {
    const [startTime, endTime] = searchModel.value.datetime || [];
    return {
      risk_view_type: riskViewType.value || urlSearchParams.risk_view_type || 'all',
      start_time: startTime,
      end_time: endTime,
      ...getNlParseScope(),
      scenes: props.scenes
        ?.filter((item: any) => item && item.scene_id && item.name)
        .map((item: any) => ({ id: Number(item.scene_id), name: item.name })) || [],
    };
  };

  // 自然语言搜索提交
  const handleNLSubmit = async (query: string) => {
    if (!aiCapabilityEnabled) return;
    // 进入智能搜索整体流程（input 按钮开始转动）
    isNLSearching.value = true;
    parseSuccessMessage.value = '';
    showParseWarning.value = false;
    // 通知父组件：NL 解析开始，列表进入 loading 状态
    emit('parsing', true);

    const result = await parse(query, getNlParseOptions());
    if (!result) {
      // 解析失败，取消列表 loading 和 input 转动
      isNLSearching.value = false;
      emit('parsing', false);
      return;
    }

    const { filterConditions, message } = result;

    // AI 服务异常或无法理解：filter_conditions 为空，message 有值
    if (_.isEmpty(filterConditions) && message) {
      // 显示警告提示（红色警告提示框）
      parseSuccessMessage.value = '';
      showParseWarning.value = true;
      isNLSearching.value = false;
      emit('parsing', false);
      return;
    }

    // AI 正常解析：filter_conditions 有值
    if (!_.isEmpty(filterConditions)) {
      showParseWarning.value = false;
      applyFilterConditions(filterConditions);
      parseSuccessMessage.value = await buildParseSuccessMessage(filterConditions);
      showParseSuccessTip();
      isNLSearching.value = false;
      emit('parsing', false);

      // 通知父组件字段变化（用于获取事件字段）
      emit('modelValueWatch', searchModel.value);

      // 触发搜索（列表 loading 会由 fetchData 接管，无需手动取消）
      handleSubmit();
    } else {
      isNLSearching.value = false;
      emit('parsing', false);
    }
  };

  // ========================
  // 手动添加/编辑/删除条件
  // ========================
  // 添加风险字段条件（已添加的字段不会出现在下拉列表中，因此仅做添加）
  const handleAddField = async (fieldName: string, config: IFieldConfig) => {
    // 添加默认空值
    let defaultValue: any = '';
    if (config.type === 'select') {
      defaultValue = [];
    } else if (config.type === 'datetimerange') {
      defaultValue = [
        dayjs(Date.now() - (86400000 * 182)).format('YYYY-MM-DD HH:mm:ss'),
        dayjs().format('YYYY-MM-DD HH:mm:ss'),
      ];
    } else if (config.type === 'user-selector') {
      defaultValue = [];
    }
    searchModel.value = {
      ...searchModel.value,
      [fieldName]: defaultValue,
    };
    // 与 searchModel 更新同一渲染周期内进入编辑态，避免 select 标签先以非编辑态挂载导致下拉不自动展开
    conditionTagsRef.value?.startEditField?.(fieldName);
    await nextTick();
  };

  // 移除单个条件
  const handleRemoveCondition = (fieldName: string) => {
    const newModel = { ...searchModel.value };
    delete newModel[fieldName];
    searchModel.value = newModel;
    emit('modelValueWatch', searchModel.value);
    handleSubmit();
  };
  // 标签开始编辑时记录快照
  const handleConditionStartEdit = () => {
    editSnapshot = takeSearchSnapshot();
  };

  const handleUpdateCondition = (fieldName: string, value: any) => {
    if (fieldName === 'datetime') {
      if (Array.isArray(value) && value.length >= 2) {
        const formatted = value.map((item: any) => (
          typeof item === 'number' || item instanceof Date
            ? dayjs(item).format('YYYY-MM-DD HH:mm:ss')
            : item
        ));
        searchModel.value.datetime = formatted;
      }
    } else if (fieldName === 'datetime_origin') {
      // 快捷选项变更时同步 datetime_origin（如 ['now-6M', 'now']）
      searchModel.value.datetime_origin = value;
    } else {
      searchModel.value[fieldName] = value;
    }
    // 仅更新数据，不触发搜索，等待编辑面板关闭时统一触发
  };

  // 编辑面板关闭时统一触发搜索（仅在值实际变化时才触发）
  const handleConditionFinishEdit = () => {
    const currentSnapshot = takeSearchSnapshot();
    if (currentSnapshot === editSnapshot) {
      // 条件值未发生变化，跳过搜索
      return;
    }
    // 通知父组件字段变化（用于获取事件字段）
    emit('modelValueWatch', searchModel.value);
    handleSubmit();
  };

  // 事件字段操作（与 search-box 一致）
  // 事件字段标签 —— 更新操作符
  const handleUpdateEventOperator = (id: string, operator: string) => {
    handleOperatorChange({ id, operator });
    // 仅更新数据，不触发搜索，等待编辑面板关闭时统一触发
  };

  // 事件字段标签 —— 更新值
  const handleUpdateEventValue = (id: string, value: any) => {
    selectedItemList.value = selectedItemList.value.map((item) => {
      if (item.id === id) {
        return { ...item, value };
      }
      return item;
    });
    // 仅更新数据，不触发搜索，等待编辑面板关闭时统一触发
  };

  const handleOperatorChange = (val: Record<string, any>) => {
    const isNewOperatorInOrNotIn = val.operator === 'IN' || val.operator === 'NOT IN';
    const currentItem = selectedItemListOperator.value.find((item: Record<string, any>) => item.id === val.id);
    const isOldOperatorInOrNotIn = currentItem?.operator === 'IN' || currentItem?.operator === 'NOT IN';

    selectedItemList.value = selectedItemList.value.map((item) => {
      if (item.id === val.id) {
        let newValue = item.value;
        if (isOldOperatorInOrNotIn && !isNewOperatorInOrNotIn) {
          newValue = '';
        } else if (!isOldOperatorInOrNotIn && isNewOperatorInOrNotIn) {
          newValue = [];
        }
        return { ...item, operator: val.operator, value: newValue };
      }
      return item;
    });
    selectedItemListOperator.value = selectedItemList.value.map(item => ({
      id: item.id,
      operator: item.operator,
    }));
  };


  const handleAddEventField = async (item: Record<string, any>) => {
    selectedItemList.value.push({
      ...item,
      value: '',
      operator: '=',
    });
    selectedVal.value = selectedItemList.value.map(i => i.id);
    selectedItemListOperator.value = selectedItemList.value.map(i => ({
      id: i.id,
      operator: i.operator,
    }));
    await nextTick();
    conditionTagsRef.value?.startEditEventField?.(item.id);
  };

  const handleRemoveEventField = (id: string) => {
    selectedItemList.value = selectedItemList.value.filter(item => item.id !== id);
    selectedVal.value = selectedItemList.value.map(item => item.id);
    const EventFiltersParams = omitScopeSearchParams({
      ...getSearchParams(),
      event_filters: eventFiltersParams.value,
    });
    replaceSearchParams(EventFiltersParams);
    handleSubmit();
  };

  // 搜索参数序列化（与 search-box 完全一致）
  const allText = t('全部');
  const normalizeSearchArray = (value: Array<string | number>) => (
    value
      .map(item => (item === null ? '' : item.toString()))
      .filter(item => item !== '' && item !== allText)
  );

  const omitScopeSearchParams = (params: Record<string, any>) => {
    if (!props.scopeType && !props.withSceneSelector) return params;
    const next = { ...params };
    delete next.scene_id;
    delete next.scope_id;
    delete next.scope_type;
    return next;
  };

  const getSearchParams = () => {
    if (isRelativeDatetimeOrigin(searchModel.value.datetime_origin)) {
      searchModel.value.datetime = syncDatetimeFromOrigin(searchModel.value.datetime_origin);
    }
    const result = Object.keys(searchModel.value).reduce((res, key) => {
      const value = searchModel.value[key];
      if (key === 'datetime') {
        return {
          ...res,
          start_time: value[0],
          end_time: value[1],
        };
      }
      if (key === 'sort') {
        if (_.isArray(value) && value.length > 0) {
          return { ...res, sort: value };
        }
        return res;
      }
      if (value === allText) return res;
      if (key === 'has_report') {
        if (_.isArray(value)) {
          const normalized = normalizeSearchArray(value);
          if (normalized.length === 0) return res;
          return {
            ...res,
            has_report: normalized[0] === 'true',
          };
        }
        if (value === true || value === false) {
          return { ...res, has_report: value };
        }
        if (value === 'true' || value === 'false') {
          return { ...res, has_report: value === 'true' };
        }
        return res;
      }
      if (!_.isEmpty(value)) {
        if (_.isArray(value)) {
          const normalized = normalizeSearchArray(value);
          if (normalized.length === 0) return res;
          return {
            ...res,
            [key]: normalized.join(','),
          };
        }
        return {
          ...res,
          [key]: value,
        };
      }
      return res;
    }, {} as Record<string, any>);
    return result;
  };

  // 提交搜索
  const syncTableFilterFields = (filters: Record<string, any>) => {
    searchModel.value = applyTableFiltersToSearchModel(
      searchModel.value,
      filters,
      props.fieldConfig,
    );

    const searchParams = getSearchParams();
    const replaceUrl: Record<string, any> = omitScopeSearchParams({ ...searchParams });
    if (searchModel.value.datetime_origin) {
      const origin = searchModel.value.datetime_origin;
      if (Array.isArray(origin) && origin.length > 0) {
        replaceUrl.datetime_origin = origin.join(',');
      }
    }
    if (eventFiltersParams.value.length > 0) {
      replaceUrl.event_filters = eventFiltersParams.value;
    }
    mergeAndReplaceSearchParams(replaceUrl);
    emit('sync', searchParams, eventFiltersParams.value);
  };

  const handleSubmit = (isClear = false) => {
    // 将搜索参数同步到 URL（刷新后可恢复）
    const searchParams = getSearchParams();
    const replaceUrl: Record<string, any> = omitScopeSearchParams({ ...searchParams });
    // 同步 datetime_origin
    if (searchModel.value.datetime_origin) {
      const origin = searchModel.value.datetime_origin;
      if (Array.isArray(origin) && origin.length > 0) {
        replaceUrl.datetime_origin = origin.join(',');
      }
    }
    // 同步 event_filters
    if (eventFiltersParams.value.length > 0) {
      replaceUrl.event_filters = eventFiltersParams.value;
    }
    mergeAndReplaceSearchParams(replaceUrl);

    emit('change', searchParams, eventFiltersParams.value, isClear);
  };

  // 重置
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
    selectedItemList.value = [];
    selectedItemListOperator.value = [];
    selectedVal.value = [];
    parseSuccessMessage.value = '';
    showParseWarning.value = false;
    isNLSearching.value = false;
    clearParseResult();
    nlInputRef.value?.clear();
    // 清空 URL 上的搜索参数
    replaceSearchParams({});
    emit('modelValueWatch', searchModel.value);
    handleSubmit(true);
  };


  // 导出
  const {
    run: submitRiskExport,
    loading: isExportRequestLoading,
  } = useRequest(RiskManageService.submitRiskExport, {
    defaultValue: null,
  });

  let exportPromise: Promise<unknown> | null = null;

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

  // URL 事件字段初始化（与 search-box 一致）
  const findIdByDisplayAndField = (display: string, field: string, ary: Array<Record<string, any>>) => {
    const foundItem = ary.find(item => item
      && item.display_name === display
      && item.field_name === field);
    return foundItem ? foundItem.id : null;
  };

  watch(() => selectedItems.value, (val) => {
    selectedVal.value = eventFiltersParams.value.map((item) => {
      const foundId = findIdByDisplayAndField(item.display_name, item.field, val);
      return foundId;
    });
  });

  onMounted(() => {
    if (!riskStatusCommon.value.length) {
      fetchRiskStatusCommon();
    }
    if (!isPageReload() && urlSearchParams?.event_filters) {
      selectedItemList.value = urlSearchParams?.event_filters?.map((item: Record<string, any>) => ({
        id: item.id ? item.id : `${item.field}:${item.display_name}`,
        field_name: item.field,
        display_name: item.display_name,
        operator: item.operator,
        value: (item.operator === 'IN' || item.operator === 'NOT IN') ? item.value.split(',') : item.value,
        ...(item.type ? { type: item.type } : {}),
      }));
      selectedItemListOperator.value = urlSearchParams?.event_filters?.map((item: Record<string, any>) => ({
        id: item.id ? item.id : `${item.field}:${item.display_name}`,
        operator: item.operator,
      }));
    }
    ensureDatetimeSynced(searchModel.value);
    nextTick(() => {
      emit('modelValueWatch', searchModel.value);
      handleSubmit(isPageReload());
    });
  });

  // Expose（与 search-box 完全一致的对外接口）
  defineExpose<INLSearchBoxExposes>({
    notifySearchComplete() {
      if (isNLSearching.value) {
        isNLSearching.value = false;
      }
    },
    clearValue() {
      handleClear();
    },
    exportData(val, type, options) {
      return handleExportData(val, type, options);
    },
    initSelectedItems(val) {
      selectedItems.value = val;
    },
    getSelectedItemList() {
      return selectedItemList.value;
    },
    getConditionTags() {
      return getConditionTags();
    },
    syncTableFilterFields,
  });
</script>
<style lang="postcss">
  .nl-search-box {
    position: relative;
    z-index: 500;
    overflow: visible;

    .nl-search-box-decor {
      position: absolute;
      inset: 0;
      z-index: 0;
      overflow: hidden;
      pointer-events: none;
      border-radius: inherit;

      /* 右上角下层半圆色块 */
      &::before {
      position: absolute;
      top: -90px;
      right: 60px;
      width: 214px;
      height: 167px;
      pointer-events: none;
      background: radial-gradient(48.2% 48.2% at 74.55% 49.7%, #5392ff 0%, #eae8ff 100%);
      border-radius: 52.8px;
      content: '';
      opacity: 100%;
      filter: blur(12px);
    }

    /* 右上角上层半圆色块 */
    &::after {
      position: absolute;
      top: -127px;
      right: -30px;
      width: 193.54px;
      height: 154.6px;
      pointer-events: none;
      background: linear-gradient(135.4deg, #9e8bff 33.62%, #db82fe 89.39%);
      border-radius: 72.8px;
      content: '';
      opacity: 100%;
      filter: blur(16px);
      transform: rotate(307deg);
      }

    }

    .nl-search-header {
      position: relative;
      z-index: 1;
      display: flex;
      padding: var(--bk-theme-space-16) var(--bk-theme-space-24) 0;
      align-items: center;

      .nl-search-header-icon {
        width: 24px;
        height: 24px;
        margin-right: var(--bk-theme-space-6);
      }

      .nl-search-header-title {
        font-size: var(--bk-theme-font-size-lg);
        font-weight: var(--bk-theme-font-weight-bold);
        line-height: var(--bk-theme-line-height-base);
        color: var(--bk-theme-text-strong);
      }
    }

    .nl-search-condition-area {
      position: relative;
      z-index: 1;
      padding: 0 var(--bk-theme-space-24) var(--bk-theme-space-16);
    }

    .nl-search-warning-tips {
      position: relative;
      z-index: 1;
      display: flex;
      padding: var(--bk-theme-space-6) var(--bk-theme-space-8);
      margin: 0 var(--bk-theme-space-24) var(--bk-theme-space-8);
      font-size: var(--bk-theme-font-size-sm);
      color: var(--bk-theme-text-default);background: var(--bk-theme-fill-danger);border: 1px solid var(--bk-theme-color-danger-4);
      border-radius: var(--bk-theme-tag-radius);
      align-items: center;
      justify-content: space-between;

      .nl-search-warning-content {
        display: flex;
        align-items: center;
        flex: 1;
      }

      .nl-search-warning-icon {
        width: 14px;
        height: 14px;
        margin-right: var(--bk-theme-space-4);
        flex-shrink: 0;
      }

      .nl-search-warning-close {
        margin-left: var(--bk-theme-space-8);
        font-size: 14px;
        color: var(--bk-theme-text-weak);
        cursor: pointer;
        flex-shrink: 0;
        transition: color .15s;

        &:hover {
          color: var(--bk-theme-text-default);
        }
      }
    }
  }
</style>
<style lang="postcss">
  .audit-nl-success-message {
    width: fit-content;
    max-width: calc(100vw - 80px);

    .bk-message-content {
      width: 100%;
      word-break: break-word;
      white-space: normal;
    }
  }
</style>

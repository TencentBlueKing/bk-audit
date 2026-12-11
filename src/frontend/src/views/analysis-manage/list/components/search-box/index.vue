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
    <keep-alive :key="renderCacheVersion">
      <component
        :is="renderComponent"
        :ref="setExpandedFormRef"
        v-model="searchModel"
        :loading="loading"
        @reset="clearValue"
        @submit="handleSubmit" />
    </keep-alive>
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
    onMounted,
    ref,
  } from 'vue';

  import useUrlSearch from '@hooks/use-url-search';

  import FieldConfig from './components/render-field-config/config';
  import RenderKey from './components/render-key.vue';
  import RenderValue from './components/render-value/index.vue';


  interface Emits {
    (e: 'change', value: Record<string, any>): void;
    (e: 'changeTableHeight'): void
  }
  interface Exposes {
    clearValue: () => void;
  }
  interface Props {
    loading?: boolean;
  }
  withDefaults(defineProps<Props>(), {
    loading: false,
  });
  const emit = defineEmits<Emits>();
  const SEARCH_TYPE_QUERY_KEY = 'searchType';

  const comMap = {
    key: RenderKey,
    value: RenderValue,
  };

  interface UrlCondition {
    field: {
      raw_name: string;
      keys?: string[];
    };
    operator?: string;
    filters?: Array<string | number>;
  }

  const getConditionFieldKey = (condition: UrlCondition) => {
    const { raw_name: rawName, keys = [] } = condition.field || {};
    if (keys.length) {
      return JSON.stringify([rawName, ...keys]);
    }
    return rawName;
  };

  const getConditionFieldValue = (condition: UrlCondition) => {
    const filters = condition.filters || [];
    if (!filters.length) {
      return '';
    }
    const fieldKey = getConditionFieldKey(condition);
    const config = FieldConfig[fieldKey as keyof typeof FieldConfig];
    // 多选类字段（system-id / select / user-selector 等）需回填为数组，否则组件无法选中并会清空条件
    if (config && config.type !== 'string') {
      return filters.map(item => String(item));
    }
    if (filters.length === 1) {
      return String(filters[0]);
    }
    return filters.map(item => String(item)).join(',');
  };

  const {
    getSearchParams,
    getSearchParamsPost,
    appendSearchParams,
  } = useUrlSearch();
  const urlSearchParams = getSearchParams();
  const urlPostParams = getSearchParamsPost('conditions');

  const renderType = ref<keyof typeof comMap>('key');
  if (comMap[urlSearchParams[SEARCH_TYPE_QUERY_KEY] as keyof typeof comMap]) {
    renderType.value = urlSearchParams[SEARCH_TYPE_QUERY_KEY] as keyof typeof comMap;
  }

  const renderComponent = computed(() => comMap[renderType.value]);
  interface ExpandedForm {
    clearValue: () => void;
    resetFieldConfig: () => void;
  }
  let expandedForm: ExpandedForm | undefined;
  const setExpandedFormRef = (instance: unknown) => {
    const form = instance as ExpandedForm | null;
    // 折叠后仍需保留展开表单的引用，以便清理它添加的动态字段。
    if (form?.resetFieldConfig) {
      expandedForm = form;
    }
  };
  const renderCacheVersion = ref(0);

  const searchModel = ref<Record<string, any>>({
    datetime: [
      dayjs(Date.now() - 3600000).format('YYYY-MM-DDTHH:mm:ssZ'),
      dayjs().format('YYYY-MM-DDTHH:mm:ssZ'),
    ],
    datetime_origin: [
      'now-1h',
      'now',
    ],
  });
  // 添加时间格式转换函数
  const formatTimeWithTimezone = (timeStr: string) => {
    let normalized = timeStr;
    // 兼容链接中残留的 %2B / %252B，避免再次 encode 后变成非法时间
    for (let i = 0; i < 3 && /%2B/i.test(normalized); i += 1) {
      try {
        const decoded = decodeURIComponent(normalized);
        if (decoded === normalized) {
          break;
        }
        normalized = decoded;
      } catch {
        break;
      }
    }
    // 如果已经是标准格式，直接返回
    if (normalized.includes('+')) {
      return normalized;
    }

    return normalized.replace(/\s(\d{2}:\d{2})$/, '+$1');
  };
  const normalizeParamArray = (value: unknown) => {
    if (_.isArray(value)) {
      return value.map(item => (item === null ? '' : item.toString())).filter(item => item !== '');
    }
    if (value === null || value === '') {
      return [];
    }
    return value?.toString().split(',');
  };
  // 解析 url 上面附带的查询参数
  Object.keys(urlSearchParams).forEach((searchFieldName) => {
    const config = FieldConfig[searchFieldName as keyof typeof FieldConfig];
    if (!config) {
      return;
    }
    if (urlSearchParams[searchFieldName] === undefined
      || urlSearchParams[searchFieldName] === null
      || urlSearchParams[searchFieldName] === '') {
      return;
    }
    if (config.type !== 'string') {
      searchModel.value[searchFieldName] = normalizeParamArray(urlSearchParams[searchFieldName]);
    } else {
      const value = urlSearchParams[searchFieldName];
      searchModel.value[searchFieldName] = value === null ? '' : value.toString();
    }
  });
  if (urlSearchParams.start_time && urlSearchParams.end_time) {
    searchModel.value.datetime = [urlSearchParams.start_time, urlSearchParams.end_time];
    searchModel.value.datetime = [
      formatTimeWithTimezone(urlSearchParams.start_time),
      formatTimeWithTimezone(urlSearchParams.end_time),
    ];
  }
  if (urlSearchParams.datetime_origin) {
    searchModel.value.datetime_origin = normalizeParamArray(urlSearchParams.datetime_origin);
  }

  const pendingUrlConditions = ref<UrlCondition[]>([]);
  if (urlPostParams.conditions) {
    const rawConditions = _.isArray(urlPostParams.conditions)
      ? urlPostParams.conditions
      : [urlPostParams.conditions];
    // 拍平，避免 conditions[] 多值被错误解析成嵌套数组后无法回填
    const conditions = rawConditions.flatMap((item: UrlCondition | UrlCondition[]) => (
      _.isArray(item) ? item : [item]
    )).filter((condition: UrlCondition) => Boolean(condition?.field?.raw_name));
    pendingUrlConditions.value = conditions;
    conditions.forEach((condition: UrlCondition) => {
      const fieldKey = getConditionFieldKey(condition);
      const fieldValue = getConditionFieldValue(condition);
      if (fieldValue) {
        searchModel.value[fieldKey] = fieldValue;
      }
    });
  }

  const handleRenderTypeChange = () => {
    renderType.value = renderType.value === 'key' ? 'value' : 'key';
    appendSearchParams({
      [SEARCH_TYPE_QUERY_KEY]: renderType.value,
    });
    emit('changeTableHeight');
  };

  // 提交搜索条件
  const handleSubmit = () => {
    const result = Object.keys(searchModel.value).reduce((result, key) => {
      const value = searchModel.value[key];
      if (key === 'datetime') {
        return {
          ...result,
          start_time: value[0],
          end_time: value[1],
        };
      }
      if (!_.isEmpty(value)) {
        return {
          ...result,
          [key]: _.isArray(value) ? value.join(',') : value,
        };
      }
      return result;
    }, {} as Record<string, any>);
    emit('change', result);
  };

  const clearValue = () => {
    // 重置搜索模型
    searchModel.value = {
      // 用于查询的date参数
      datetime: [
        dayjs(Date.now() - 3600000).format('YYYY-MM-DDTHH:mm:ssZ'),
        dayjs().format('YYYY-MM-DDTHH:mm:ssZ'),
      ],
      // 用于now语法的date参数（只用使用now语法，选择最近时间才会实时更新）
      datetime_origin: [
        'now-1h',
        'now',
      ],
    };
    if (renderType.value === 'value') {
      // 折叠时完整表单在缓存中，下次展开需要按当前场景重新加载下拉选项。
      expandedForm?.resetFieldConfig();
      expandedForm = undefined;
      renderCacheVersion.value += 1;
    } else {
      expandedForm?.clearValue();
    }
    handleSubmit();
  };

  onMounted(() => {
    handleSubmit();
  });

  defineExpose<Exposes>({
    clearValue,
  });

</script>
<style lang="postcss">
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
      border-radius: 0 0 var(--bk-theme-control-radius) var(--bk-theme-control-radius);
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
</style>

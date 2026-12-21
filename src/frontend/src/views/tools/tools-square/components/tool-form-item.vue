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
  <div class="form-item">
    <bk-input
      v-if="dataConfig.field_category === 'input' ||
        dataConfig.field_category === 'inputer' ||
        dataConfig.field_category === 'variable'"
      v-model="inputData"
      v-bk-tooltips="{
        disabled: !fieldDisabled,
        content: disabledTip,
        placement: 'top',
      }"
      :disabled="fieldDisabled"
      :placeholder="t(inputPlaceholder)"
      @update:model-value="handleInputDataChange" />

    <bk-input
      v-else-if="dataConfig.field_category === 'number_input'"
      v-model="numberInputData"
      v-bk-tooltips="{
        disabled: !fieldDisabled,
        content: disabledTip,
        placement: 'top',
      }"
      :disabled="fieldDisabled"
      :placeholder="t(inputPlaceholder)"
      type="number"
      @update:model-value="handleNumberInputDataChange" />

    <audit-user-selector-tenant
      v-else-if="dataConfig.field_category === 'person_select' || dataConfig.field_category === 'single_person_select'"
      v-model="user"
      v-bk-tooltips="{
        disabled: !fieldDisabled,
        content: disabledTip,
        placement: 'top',
      }"
      allow-create
      :disabled="fieldDisabled"
      :multiple="dataConfig.field_category !== 'single_person_select'"
      @change="handleUserChange" />

    <tool-time-range-picker
      v-else-if="dataConfig.field_category === 'time_range_select' || dataConfig.field_category === 'time-ranger'"
      v-model="pickerRangeValue"
      v-bk-tooltips="{
        disabled: !fieldDisabled,
        content: disabledTip,
        placement: 'top',
      }"
      class="date-picker"
      :disabled="fieldDisabled"
      style="width: 100%"
      @update:model-value="handleRangeChange" />

    <bk-date-picker
      v-else-if="dataConfig.field_category === 'time_select' || dataConfig.field_category === 'time-picker'"
      v-model="pickerValue"
      v-bk-tooltips="{
        disabled: !fieldDisabled,
        content: disabledTip,
        placement: 'top',
      }"
      append-to-body
      clearable
      :disabled="fieldDisabled"
      style="width: 100%"
      type="datetime"
      @change="handleTimeChange" />

    <bk-select
      v-else-if="dataConfig.field_category === 'multiselect'"
      v-model="enumValue"
      v-bk-tooltips="{
        disabled: !fieldDisabled,
        content: disabledTip,
        placement: 'top',
      }"
      class="bk-select"
      :disabled="fieldDisabled"
      filterable
      :input-search="false"
      multiple
      :search-placeholder="t('请输入关键字')"
      @change="handleEnumChange">
      <bk-option
        v-for="(selectItem, selectIndex) in dataConfig.choices"
        :key="selectIndex"
        :label="selectItem.name"
        :value="selectItem.key" />
    </bk-select>

    <game-linked-select
      v-else-if="dataConfig.field_category === 'game_business' || dataConfig.field_category === 'game_account' || dataConfig.field_category === 'dynamic_select'"
      v-bk-tooltips="{
        disabled: !fieldDisabled,
        content: disabledTip,
        placement: 'top',
      }"
      :binding="dataConfig.selector_binding"
      :disabled="fieldDisabled"
      :field-category="dataConfig.field_category"
      locate="tool"
      :model-value="gameValue"
      :peers="peers"
      :self-key="dataConfig.raw_name"
      :tool-uid="toolUid"
      @update:model-value="handleGameChange" />

    <bk-tag-input
      v-else
      v-model="selectorValue"
      v-bk-tooltips="{
        disabled: !fieldDisabled,
        content: disabledTip,
        placement: 'top',
      }"
      allow-create
      collapse-tags
      :disabled="fieldDisabled"
      has-delete-icon
      :list="[]"
      @change="handleSelectorChange" />
  </div>
</template>

<script setup lang="ts">
  import { computed, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import MetaManageService from '@service/meta-manage';
  import useRequest from '@hooks/use-request';

  import { DateRange } from '@blueking/date-picker';

  import { toEpochRange } from '@views/tools/tools-square/utils/time-range-value';

  import GameLinkedSelect from '@views/tools/api-tool/components/game-linked-select.vue';
  import ToolTimeRangePicker from '@views/tools/api-tool/components/tool-time-range-picker.vue';
  import type { SelectorBinding } from '@views/tools/api-tool/ui-extension';

  interface SearchItem {
    // value: string;
    raw_name: string;
    default_value?: any;
    required: boolean;
    description: string;
    display_name: string;
    field_category: string;
    choices:Array<{
      key: string,
      name: string
    }>;
    disabled?: boolean;
    selector_binding?: SelectorBinding;
    data_source?: { uid?: string; param_bindings?: Record<string, string> };
    tool_uid?: string;
    is_show?: boolean | string;
    value?: any;
  }
  interface FieldCategoryItem {
    id: string;
    name: string;
  }
  interface Props {
    dataConfig: SearchItem,
    originModel?: boolean,
    targetValue?: any,
    peers?: SearchItem[],
    toolUid?: string,
    locked?: boolean,
    inputPlaceholder?: string,
  }
  interface Emits {
    (e: 'change', value: any): void
  }
  interface Exposes {
    resetValue: () => void,
    setData: (val: any) => void,
    getData: () => void,
  }

  const props = withDefaults(defineProps<Props>(), {
    targetValue: undefined,
    peers: () => [],
    toolUid: '',
    locked: false,
    inputPlaceholder: '请输入默认值',
  });
  const emits = defineEmits<Emits>();
  const { t } = useI18n();
  const fieldDisabled = computed(() => Boolean(props.dataConfig.disabled) || props.locked);
  const disabledTip = computed(() => (
    props.dataConfig.disabled
      ? t('下钻场景中，为确保数据安全，禁止更改查询输入参数')
      : '任务进行中暂不可修改条件'
  ));

  const inputData = ref<string>('');
  const numberInputData = ref<number>(NaN);
  const pickerRangeValue = ref<Array<string>>([]);
  const pickerValue = ref<string>('');
  const user = ref<Array<string> | string>([]);
  const enumValue = ref<Array<string>>([]);
  const selectorValue = ref<Array<string>>([]);
  const gameValue = ref<string | number | null>(null);
  const FieldCategory = ref<FieldCategoryItem[]>([]);

  // 获取字段类型
  const { run: fetchGlobalChoices } = useRequest(
    MetaManageService.fetchGlobalChoices,
    {
      defaultValue: {},
      onSuccess(result) {
        FieldCategory.value = result.FieldCategory;
      },
    },
  );

  const handleInputDataChange = (value: string) => {
    const val =  handleShowText(value);
    inputData.value = val;
    emits('change', val || '');
  };
  const handleNumberInputDataChange = (value: number | string) => {
    if (value === '' || value === null || value === undefined || Number.isNaN(Number(value))) {
      numberInputData.value = Number.NaN;
      emits('change', null);
      return;
    }
    const number = Number(value);
    numberInputData.value = number;
    emits('change', number);
  };
  const handleUserChange = (value: Array<string> | string) => {
    const val =  handleShowText(value);
    if (props.dataConfig.field_category === 'single_person_select') {
      const one = val === '' ? '' : val.split(',')[0].trim();
      user.value = one;
      emits('change', one);
      return;
    }
    const formattedValue = val === '' ? [] :  val.split(',');
    user.value = formattedValue;
    emits('change', formattedValue || []);
  };
  const handleRangeChange = (value: unknown) => {
    const range = Array.isArray(value) ? value.map(item => String(item)) : [];
    // 新增工具配置默认值，只用原始值
    if (props.originModel) {
      pickerRangeValue.value = range;
      emits('change', range);
      return;
    }
    // 工具使用查询，使用format值
    const date = new DateRange(range, 'YYYY-MM-DD HH:mm:ss', window.timezone);
    pickerRangeValue.value = range;
    // 如果值为空，则返回空数组
    range.length > 0 ? emits('change', [date.startDisplayText, date.endDisplayText]) : emits('change', []);
  };
  const handleTimeChange = (value: string) => {
    pickerValue.value = value;
    emits('change', value || '');
  };
  const handleEnumChange = (value: Array<string>) => {
    enumValue.value = value;
    emits('change', value || []);
  };
  const handleGameChange = (value: unknown) => {
    const next = typeof value === 'string' || typeof value === 'number' ? value : null;
    gameValue.value = next;
    emits('change', next ?? '');
  };
  const handleSelectorChange = (value: Array<string>) => {
    selectorValue.value = value;
    emits('change', value || []);
  };

  // 时间戳转换为格式化字符串
  const formatTimestamp = (timestamp: number): string => {
    const date = new Date(timestamp);
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')} ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}:${String(date.getSeconds()).padStart(2, '0')}`;
  };

  // 处理时间选择器的值兼容（支持字符串和时间戳）
  const handleTimeValue = (val: any) => {
    // 如果已经是正确的格式字符串，直接使用
    // 支持完整格式：2025-01-01 12:00:00 或只有日期：2025-01-01
    if (typeof val === 'string') {
      const fullDateTimePattern = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/;
      const dateOnlyPattern = /^\d{4}-\d{2}-\d{2}$/;

      if (fullDateTimePattern.test(val)) {
        handleTimeChange(val);
        return;
      }
      // 如果只有日期，补充时间部分（默认 00:00:00）
      if (dateOnlyPattern.test(val)) {
        handleTimeChange(`${val} 00:00:00`);
        return;
      }
    }
    // 尝试转换时间戳
    const timestamp = Number(val);
    if (!isNaN(timestamp) && timestamp > 0) {
      handleTimeChange(formatTimestamp(timestamp));
      return;
    }
    // 配置里的值无法显示时清空，避免空框仍带着无效值被当成已填
    handleTimeChange('');
  };
  // 判断值是否为数组（包括字符串形式的数组）
  const handleShowText = (value: any) => {
    // 1. 如果是真正的数组，直接连接
    if (Array.isArray(value)) {
      const normalized = value
        .map((u) => {
          if (!u) return '';
          if (typeof u === 'string') return u;
          return u.id
            || u.bk_username
            || u.username
            || u.login_name
            || u.name
            || u.display_name
            || '';
        })
        .filter(Boolean);
      return normalized.length > 0 ? normalized.join(',') : '';
    }

    // 2. 如果是字符串且看起来像数组，尝试解析
    if (typeof value === 'string' && value.trim().startsWith('[') && value.trim().endsWith(']')) {
      try {
        const parsedArray = JSON.parse(value);
        if (Array.isArray(parsedArray)) {
          return parsedArray.length > 0 ? parsedArray.join(',') : '';
        }
      } catch (error) {
        return value  || '';
      }
    }
    // 3. 其他情况直接返回原值
    return value || '';
  };
  const setData = (val: any) => {
    const type = props.dataConfig.field_category;
    // 字段类型处理映射表
    const handlers: Record<string, () => void> = {
      // 文本输入类（统一处理）
      inputer: () => handleInputDataChange(val),
      variable: () => handleInputDataChange(val),
      input: () => handleInputDataChange(val),

      // 数字输入
      number_input: () => handleNumberInputDataChange(val),

      // 人员选择
      person_select: () => handleUserChange(val),
      single_person_select: () => handleUserChange(val),

      // 时间范围选择（统一处理）
      time_range_select: () => handleRangeChange(val),
      'time-ranger': () => handleRangeChange(val),

      // 时间选择（统一处理，支持字符串和时间戳）
      'time-picker': () => handleTimeValue(val),
      time_select: () => handleTimeValue(val),

      // 多选
      multiselect: () => handleEnumChange(val),
      game_business: () => handleGameChange(val),
      game_account: () => handleGameChange(val),
    };

    // 执行对应的处理器，未匹配则使用默认的 selector 处理
    const handler = handlers[type];
    if (handler) {
      handler();
    } else {
      handleSelectorChange(val);
    }
  };

  watch(() => props.targetValue, (newVal) => {
    if (newVal) {
      setData(newVal);
    }
  }, {
    immediate: true,
  });

  onMounted(() => {
    fetchGlobalChoices();
  });

  defineExpose<Exposes>({
    resetValue() {
      inputData.value = '';
      numberInputData.value = NaN;
      pickerRangeValue.value = [];
      pickerValue.value = '';
      user.value = [];
      enumValue.value = [];
      gameValue.value = null;
    },
    setData(val: any) {
      setData(val);
    },
    getData() {
      // 工具使用每次查询取最新值。没有选择时保持空，不把组件内部默认区间写进提交值
      const category = props.dataConfig.field_category;
      if (category !== 'time_range_select' && category !== 'time-ranger') return;
      const value = pickerRangeValue.value;
      if (!Array.isArray(value) || value.length !== 2 || value.some(item => item === '' || item == null)) {
        emits('change', '');
        return;
      }
      if (category === 'time-ranger') {
        emits('change', value);
        return;
      }
      emits('change', toEpochRange(value) || '');
    },
  });
</script>
<style lang="postcss" scoped> /* stylelint-disable */
  .form-item {
    :deep(.__bk_date_picker__) {
       .date-icon {
        background-color: transparent;
       }
      .date-icon-right{
        display: inline-block;
        position: absolute;
        right: 0;
      }
      .date-content{
       position: absolute;
       width: 85%;
       margin-left: var(--bk-theme-space-16);
      }
    }

    :deep(.date-wrapper) {
      width: 100%;
    }

    :deep(.date-wrapper .date-input .date-picker) {
      width: 100%;
      min-width: 0;
    }

    :deep(.date-wrapper .date-input .date-picker-start),
    :deep(.date-wrapper .date-input .date-picker-end) {
      flex: 1;
      min-width: 0;
    }

    .date-content {
      flex: 1;
      justify-content: space-between;

      span {
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
    }
  }
</style>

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
  <div class="bk-vision-component">
    <div class="component">
      <div class="lable">
        <span
          v-bk-tooltips="{
            disabled: tooltipsText === '',
            content: tooltipsText
          }">{{ config?.display_name }}({{ config?.raw_name }})</span>
        <bk-popover
          ext-cls="default-value-confirm-pop"
          :is-show="showDefaultConfirm"
          :width="280"
          placement="top"
          theme="light"
          trigger="manual">
          <bk-checkbox
            class="title-right"
            :disabled="disabled"
            :model-value="config.is_default_value"
            size="small"
            @change="handleDefaultValueToggle">
            {{ t('使用默认值') }}
          </bk-checkbox>
          <template #content>
            <div
              class="default-value-confirm"
              style="font-size: var(--bk-theme-font-size-sm); line-height: var(--bk-theme-line-height-sm); color: var(--bk-theme-text-default);">
              <div style="display: flex; align-items: flex-start; gap: var(--bk-theme-space-8);">
                <audit-icon
                  style="flex: none; font-size: 14px; color: var(--bk-theme-border-strong);"
                  type="info-fill" />
                <span>{{ t('当启用「使用默认值」选项后，若在 BKVision 嵌入管理页面中对变量值进行修改，当前工具会有参数更新提示') }}</span>
              </div>
              <div
                class="confirm-actions"
                style="margin-top: var(--bk-theme-space-16); text-align: right;">
                <bk-button
                  size="small"
                  theme="primary"
                  @click="handleConfirmDefaultValue">
                  {{ t('确认') }}
                </bk-button>
                <bk-button
                  size="small"
                  style="margin-left: var(--bk-theme-space-8)"
                  @click="handleCancelDefaultValue">
                  {{ t('取消') }}
                </bk-button>
              </div>
            </div>
          </template>
        </bk-popover>
      </div>
      <div
        v-bk-tooltips="{
          disabled: !disabled,
          theme: 'light',
          content: t('当前工具引用的 BKVision 参数有更新，请先完成 BKVision 参数的更新操作，再编辑参数')
        }"
        class="content">
        <bk-date-picker
          v-if="config?.field_category === 'time-picker'"
          v-model="dateValue"
          append-to-body
          :disabled="disabled || config.is_default_value"
          format="yyyy-MM-dd HH:mm:ss"
          :shortcuts="dateShortCut"
          type="datetime"
          use-shortcut-text
          style="width: 100%;"
          @change="handlePickerChange" />
        <div
          v-else-if="config?.field_category === 'time-ranger'"
          style="position: relative;"
          @mouseenter="showDeleteIcon = true"
          @mouseleave="showDeleteIcon = false">
          <date-picker
            v-model="pickerValue"
            :disabled="disabled || config.is_default_value"
            style="width: 100%;"
            @update:model-value="handleRangeChange" />
          <audit-icon
            v-if="showDeleteIcon && !disabled && !config.is_default_value"
            class="delete"
            type="delete-fill"
            @click="initPickerValue" />
        </div>
        <bk-input
          v-else-if="config?.field_category === 'inputer' "
          v-model="inputVal"
          :disabled="disabled || config.is_default_value"
          @change="handleInputChange" />
        <bk-tag-input
          v-else
          v-model="selectorValue"
          allow-create
          collapse-tags
          :disabled="disabled || config.is_default_value"
          has-delete-icon
          :list="[]"
          @change="handleSelectorChange" />
      </div>
    </div>
  </div>
</template>

<script setup lang='ts'>
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  interface Props {
    reportListsPanels: Array<Record<string, any>>;
    config: {
      raw_name: string;
      display_name: string;
      description: string;
      required: boolean;
      field_category: string;
      is_default_value: boolean;
      default_value: string | Array<string>;
      choices: Array<{
        key: string,
        name: string
      }>
    };
    disabled: boolean;
  }
  interface Emits {
    (e: 'change', value: any): void
    (e: 'changeIsDefaultValue', value: boolean): void
  }
  const props = defineProps<Props>();
  const emits = defineEmits<Emits>();
  const { t } = useI18n();
  const now = new Date();
  const dateValue = ref<string | Date>(props.config.default_value instanceof Date ? props.config.default_value : '');
  const pickerValue = ref<Array<string>>(Array.isArray(props.config.default_value) ? props.config.default_value : []);
  const inputVal = ref(typeof props.config.default_value === 'string' ? props.config.default_value : '');
  const selectorValue = ref(Array.isArray(props.config.default_value) ? props.config.default_value : []);
  const showDeleteIcon = ref(false);
  const dateShortCut: any = [
    {
      text: '今天',
      value: () => getLastMillisecondOfDate(now.getTime()),
      short: 'now/d',
    },
    {
      text: '昨天',
      value: () => getLastMillisecondOfDate(now.getTime() - 1 * 24 * 60 * 60 * 1000),
      short: 'now-1d/d',
    },
    {
      text: '前天',
      value: () => getLastMillisecondOfDate(now.getTime() - 2 * 24 * 60 * 60 * 1000),
      short: 'now-2d/d',
    },
    {
      text: '一星期前',
      value: () => getLastMillisecondOfDate(now.getTime() - 7 * 24 * 60 * 60 * 1000),
      short: 'now-7d/d',
    },
    {
      text: '一个月前',
      value: () => getLastMillisecondOfDate(now.getTime() - 30 * 24 * 60 * 60 * 1000),
      short: 'now-1M/d',
    },
    {
      text: '一年前',
      value: () => getLastMillisecondOfDate(now.getTime() - 365 * 24 * 60 * 60 * 1000),
      short: 'now-1y/d',
    },
  ];
  const tooltipsText = computed(() => {
    const A =  props.reportListsPanels.filter(item => item.uid === props.config.description);
    return A[0]?.description || '';
  });
  const getLastMillisecondOfDate = (ts: any) => {
    const date = new Date(ts);
    date.setHours(0, 0, 0, 0);
    return date;
  };

  const initPickerValue = () => {
    pickerValue.value = [];
    emits('change', []);
  };
  const handlePickerChange = (val: Date) => {
    dateValue.value = val || '';
    emits('change', val || '');
  };
  const handleRangeChange = (val: Array<string>) => {
    pickerValue.value = val;
    emits('change', val);
  };
  const handleInputChange = (val: string) => {
    inputVal.value = val;
    emits('change', val || '');
  };
  const handleSelectorChange = (val: string[]) => {
    selectorValue.value = val;
    emits('change', val);
  };
  const showDefaultConfirm = ref(false);
  // 勾选即时生效（输入框随之禁用），气泡只作说明与可撤销入口
  const handleDefaultValueToggle = (checked: boolean | string | number) => {
    emits('changeIsDefaultValue', checked === true);
    showDefaultConfirm.value = checked === true;
  };
  const handleConfirmDefaultValue = () => {
    showDefaultConfirm.value = false;
  };
  const handleCancelDefaultValue = () => {
    showDefaultConfirm.value = false;
    emits('changeIsDefaultValue', false);
  };
  // 监听 props.config.default_value 的变化
  watch(() => props.config?.default_value, (newValue) => {
    dateValue.value = newValue instanceof Date ? newValue : new Date();
    pickerValue.value = Array.isArray(newValue) ? newValue : [];
    inputVal.value = typeof newValue === 'string' ? newValue : '';
    selectorValue.value = Array.isArray(newValue) ? newValue : [];
  }, {
    immediate: true,
    deep: true,
  });
</script>

<style scoped lang="postcss">
.bk-vision-component {
  width: 100%;
  height: 100%;

  .component {
    .lable {
      display: flex;
      padding-bottom: var(--bk-theme-space-4);
      font-size: 12px;
      line-height: 20px;
      letter-spacing: 0;
      color: var(--bk-theme-text-default);
      justify-content: space-between;
      align-items: center;

      .title-right {
        font-size: var(--bk-theme-font-size-sm);
        color: var(--bk-theme-text-default);
        cursor: pointer;

        :deep(.bk-checkbox-label) {
          font-size: var(--bk-theme-font-size-sm);
          color: var(--bk-theme-text-default);
        }

        :deep(.bk-checkbox-input) {
          border-radius: var(--bk-theme-radius-4);
        }
      }
    }
  }

  .delete {
    position: absolute;
    top: 8px;
    right: 10px;
    font-size: 14px;
    color: var(--bk-theme-border-strong);
    cursor: pointer;
  }
}
</style>

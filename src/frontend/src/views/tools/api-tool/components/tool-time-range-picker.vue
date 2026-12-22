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
    ref="rootRef"
    class="tool-time-range-picker"
    :class="{ 'is-filled': Boolean(rangeText), 'is-icon-only': !rangeText && !placeholder }">
    <date-picker
      v-bind="attrs"
      :disabled="disabled"
      :model-value="displayValue"
      :placeholder="placeholder"
      @update:model-value="handleUpdate" />
    <span
      v-if="rangeText"
      class="tool-time-range-text"
      :style="textStyle">{{ rangeText }}</span>
  </div>
</template>
<script setup lang="ts">
  import { computed, nextTick, onMounted, ref, useAttrs, watch } from 'vue';

  import {
    formatTimeRangeLabel,
    toTimeRangePickerDisplayValue,
  } from '@views/tools/tools-square/utils/time-range-value';

  defineOptions({
    inheritAttrs: false,
  });

  const props = withDefaults(defineProps<{
    modelValue?: unknown;
    disabled?: boolean;
    placeholder?: string;
  }>(), {
    modelValue: () => [],
    disabled: false,
    placeholder: '',
  });

  const emit = defineEmits<{
    (e: 'update:modelValue', value: unknown): void;
  }>();

  const attrs = useAttrs();
  const rootRef = ref<HTMLElement>();
  const textStyle = ref<Record<string, string>>({});

  const displayValue = computed(() => toTimeRangePickerDisplayValue(props.modelValue));
  const rangeText = computed(() => formatTimeRangeLabel(props.modelValue));

  const handleUpdate = (value: unknown) => {
    emit('update:modelValue', value);
  };

  const syncTextInset = () => {
    const root = rootRef.value;
    if (!root || !rangeText.value) return;
    const clock = root.querySelector('.date-content-icon');
    const icons = root.querySelectorAll('.date-icon');
    const rightIcon = icons[icons.length - 1];
    const rootRect = root.getBoundingClientRect();
    const gap = 4;
    const left = clock
      ? Math.ceil(clock.getBoundingClientRect().right - rootRect.left + gap)
      : gap;
    const right = rightIcon
      ? Math.ceil(rootRect.right - rightIcon.getBoundingClientRect().left + gap)
      : gap;
    textStyle.value = {
      left: `${left}px`,
      right: `${right}px`,
    };
  };

  watch(rangeText, () => {
    nextTick(syncTextInset);
  });

  onMounted(() => {
    nextTick(syncTextInset);
  });
</script>
<style lang="postcss" scoped>
  .tool-time-range-picker {
    position: relative;
    width: 100%;
  }

  .tool-time-range-picker :deep(.__bk_date_picker__) {
    width: 100%;
  }

  .tool-time-range-picker.is-icon-only :deep(.__bk_date_picker__ .date-content) {
    flex: 1;
    justify-content: center;
    margin-inline: 0;
  }

  .tool-time-range-picker.is-icon-only :deep(.date-content-icon) {
    margin-right: 0;
  }

  .tool-time-range-picker.is-filled :deep(.__bk_date_picker__) {
    display: flex;
    align-items: center;
    width: 100%;
  }

  .tool-time-range-picker.is-filled :deep(.__bk_date_picker__ .date-content) {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
  }

  .tool-time-range-picker.is-filled :deep(.__bk_date_picker__ .date-content > span:not(.date-content-utc)) {
    visibility: hidden;
    min-width: 0;
    overflow: hidden;
  }

  .tool-time-range-text {
    position: absolute;
    top: 50%;
    right: 0;
    left: 0;
    overflow: hidden;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    text-overflow: ellipsis;
    white-space: nowrap;
    pointer-events: none;
    transform: translateY(-50%);
  }
</style>

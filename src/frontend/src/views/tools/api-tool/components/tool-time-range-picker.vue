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
    :class="{
      'is-filled': Boolean(rangeText),
      'is-icon-only': !rangeText,
      'is-disabled': disabled,
    }">
    <date-picker
      ref="pickerRef"
      v-bind="attrs"
      :disabled="disabled"
      :model-value="displayValue"
      :placeholder="placeholder"
      @update:model-value="handleUpdate" />
    <span
      v-if="rangeText"
      v-bk-tooltips="{
        content: absoluteText,
        disabled: !shortcutText || disabled,
        placement: 'top',
      }"
      class="tool-time-range-text"
      :style="textStyle"
      @click="openPanel">{{ rangeText }}</span>
  </div>
</template>
<script setup lang="ts">
  import {
    computed,
    nextTick,
    onBeforeUnmount,
    onMounted,
    ref,
    useAttrs,
    watch,
  } from 'vue';

  import {
    formatTimeRangeAbsoluteLabel,
    formatTimeRangeLabel,
    formatTimeRangeShortcutLabel,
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
  const pickerRef = ref<{ handleShowPanel?: () => void }>();
  const textStyle = ref<Record<string, string>>({});
  let resizeObserver: ResizeObserver | null = null;
  let retryFrame = 0;
  let retryLeft = 8;

  const displayValue = computed(() => toTimeRangePickerDisplayValue(props.modelValue));
  const rangeText = computed(() => formatTimeRangeLabel(props.modelValue));
  const shortcutText = computed(() => formatTimeRangeShortcutLabel(props.modelValue));
  const absoluteText = computed(() => formatTimeRangeAbsoluteLabel(props.modelValue));

  const handleUpdate = (value: unknown) => {
    emit('update:modelValue', value);
  };

  const openPanel = () => {
    if (props.disabled) return;
    pickerRef.value?.handleShowPanel?.();
  };

  const syncTextInset = () => {
    const root = rootRef.value;
    const clock = root?.querySelector('.date-content-icon') as HTMLElement | null;
    if (!root || !rangeText.value) {
      if (clock) clock.style.marginLeft = '';
      return false;
    }
    const content = root.querySelector('.date-content');
    const textEl = root.querySelector('.tool-time-range-text') as HTMLElement | null;
    const rootRect = root.getBoundingClientRect();
    const contentRect = content?.getBoundingClientRect();
    const clockWidth = clock?.getBoundingClientRect().width || 0;
    if (!clock || !content || !contentRect?.width || !clockWidth || !textEl || !rootRect.width) return false;
    const gap = 4;
    const contentStyle = getComputedStyle(content);
    const padLeft = Number.parseFloat(contentStyle.paddingLeft) || 0;
    const padRight = Number.parseFloat(contentStyle.paddingRight) || 0;
    const previousWidth = textEl.style.width;
    const previousLeft = textEl.style.left;
    const previousRight = textEl.style.right;
    textEl.style.width = 'auto';
    textEl.style.left = '0';
    textEl.style.right = 'auto';
    const textWidth = Math.ceil(textEl.getBoundingClientRect().width);
    textEl.style.width = previousWidth;
    textEl.style.left = previousLeft;
    textEl.style.right = previousRight;
    const innerWidth = Math.max(0, contentRect.width - padLeft - padRight);
    const maxTextWidth = Math.max(0, innerWidth - clockWidth - gap);
    const usedTextWidth = Math.min(textWidth, maxTextWidth);
    const groupWidth = clockWidth + gap + usedTextWidth;
    const offset = Math.max(0, (innerWidth - groupWidth) / 2);
    clock.style.marginLeft = `${Math.round(offset)}px`;
    const clockRect = clock.getBoundingClientRect();
    textStyle.value = {
      left: `${Math.round(clockRect.right - rootRect.left + gap)}px`,
      right: 'auto',
      width: `${Math.round(usedTextWidth)}px`,
    };
    return true;
  };

  const scheduleSyncTextInset = () => {
    nextTick(() => {
      if (syncTextInset()) {
        retryLeft = 8;
        return;
      }
      if (retryFrame) cancelAnimationFrame(retryFrame);
      const retry = () => {
        retryFrame = 0;
        if (syncTextInset() || retryLeft <= 0) {
          retryLeft = 8;
          return;
        }
        retryLeft -= 1;
        retryFrame = requestAnimationFrame(retry);
      };
      retryFrame = requestAnimationFrame(retry);
    });
  };

  watch(rangeText, () => {
    if (!rangeText.value) {
      const clock = rootRef.value?.querySelector('.date-content-icon') as HTMLElement | null;
      if (clock) clock.style.marginLeft = '';
    }
    scheduleSyncTextInset();
  });

  onMounted(() => {
    scheduleSyncTextInset();
    if (!rootRef.value || typeof ResizeObserver === 'undefined') return;
    resizeObserver = new ResizeObserver(() => {
      if (!syncTextInset()) scheduleSyncTextInset();
    });
    resizeObserver.observe(rootRef.value);
    const picker = rootRef.value.querySelector('.__bk_date_picker__');
    if (picker) resizeObserver.observe(picker);
  });

  onBeforeUnmount(() => {
    resizeObserver?.disconnect();
    if (retryFrame) cancelAnimationFrame(retryFrame);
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

  .tool-time-range-picker.is-icon-only :deep(.__bk_date_picker__) {
    display: flex;
    align-items: center;
  }

  .tool-time-range-picker.is-icon-only :deep(.__bk_date_picker__ .date-content) {
    flex: 1;
    justify-content: center;
    margin-inline: 0;
  }

  .tool-time-range-picker.is-icon-only :deep(.date-content-icon) {
    margin-right: 0;
  }

  .tool-time-range-picker.is-icon-only :deep(.__bk_date_picker__ .date-content > span:not(.date-content-utc)) {
    display: none;
  }

  .tool-time-range-picker.is-filled :deep(.__bk_date_picker__) {
    display: flex;
    align-items: center;
    width: 100%;
  }

  .tool-time-range-picker.is-filled :deep(.__bk_date_picker__ .date-content) {
    flex: 1 1 auto;
    justify-content: flex-start;
    min-width: 0;
    overflow: hidden;
  }

  .tool-time-range-picker.is-filled :deep(.date-content-icon) {
    flex-shrink: 0;
  }

  .tool-time-range-picker.is-filled :deep(.__bk_date_picker__ .date-content > span:not(.date-content-utc)) {
    display: none;
  }

  .tool-time-range-picker.is-disabled :deep(.__bk_date_picker__),
  .tool-time-range-picker.is-disabled :deep(.__bk_date_picker__:hover) {
    color: var(--bk-theme-text-disabled);
    cursor: not-allowed;
    background-color: var(--bk-theme-surface-subtle);
    border-color: var(--bk-theme-border-default);
  }

  .tool-time-range-text {
    position: absolute;
    top: 50%;
    right: 33px;
    left: 57px;
    overflow: hidden;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    text-overflow: ellipsis;
    white-space: nowrap;
    cursor: pointer;
    transform: translateY(-50%);
  }

  .tool-time-range-picker.is-disabled .tool-time-range-text {
    color: var(--bk-theme-text-disabled);
    cursor: not-allowed;
    pointer-events: none;
  }
</style>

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
    class="bksec-ticket-preview-panel"
    :class="{ 'is-error': error }"
    data-testid="bksec-ticket-preview-panel">
    <div
      v-if="loading"
      class="bksec-preview-body"
      data-testid="bksec-ticket-preview-loading">
      <div
        v-for="row in skeletonRows"
        :key="row.id"
        class="bksec-desc-row">
        <span class="bksec-desc-label">
          <i
            class="bksec-skeleton-bar is-label"
            :class="row.label" />
        </span>
        <span class="bksec-desc-value">
          <i
            class="bksec-skeleton-bar"
            :class="[row.value, { 'is-tall': row.tall }]" />
        </span>
      </div>
    </div>
    <bk-exception
      v-else-if="error"
      class="bksec-preview-error"
      data-testid="bksec-ticket-preview-error"
      scene="part"
      type="500">
      <div class="bksec-preview-error-body">
        <div>{{ t('工单预览加载失败') }}</div>
        <bk-button
          text
          theme="primary"
          @click="emit('retry')">
          {{ t('重试') }}
        </bk-button>
      </div>
    </bk-exception>
    <div
      v-else
      class="bksec-preview-body">
      <div
        v-if="warnings.length"
        class="bksec-preview-warnings"
        data-testid="bksec-ticket-preview-warnings">
        <p
          v-for="(warning, index) in warnings"
          :key="index">
          {{ warning }}
        </p>
      </div>
      <div
        v-for="group in previewGroups"
        :key="group.key"
        class="bksec-desc-group"
        :class="{ 'is-extension': group.extension }">
        <div
          v-for="row in group.rows"
          :key="row.key"
          class="bksec-desc-row">
          <span class="bksec-desc-label">
            <span
              class="bksec-desc-label-text"
              v-bk-tooltips="labelTip(row.key, row.label)"
              @mouseenter="syncLabelOverflow($event, row.key)">{{ row.label }}：</span>
          </span>
          <span class="bksec-desc-value">
            <span
              v-if="row.kind === 'level' && row.value && row.value !== '--'"
              class="bksec-level"
              :class="levelClass(row.value)">
              {{ row.value }}
            </span>
            <span
              v-else-if="row.kind === 'status' && row.value && row.value !== '--'"
              class="bksec-status">
              <i class="bksec-status-mark" />
              {{ row.value }}
            </span>
            <span
              v-else
              class="bksec-desc-value-text"
              :class="{ 'is-multiline': row.kind === 'multiline' }">
              {{ row.value || '--' }}
            </span>
          </span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
  import { computed, reactive } from 'vue';
  import { useI18n } from 'vue-i18n';

  import type { BksecTicketPreviewRow } from '@model/bksec/ticket-preview';

  interface Props {
    loading?: boolean;
    error?: boolean;
    rows?: BksecTicketPreviewRow[];
    warnings?: string[];
  }

  const props = withDefaults(defineProps<Props>(), {
    loading: false,
    error: false,
    rows: () => [],
    warnings: () => [],
  });

  const emit = defineEmits<{(e: 'retry'): void }>();
  const { t } = useI18n();

  const labelOverflowed = reactive<Record<string, boolean>>({});
  const syncLabelOverflow = (event: MouseEvent, key: string) => {
    const el = event.currentTarget as HTMLElement;
    labelOverflowed[key] = el.scrollWidth > el.clientWidth;
  };
  const labelTip = (key: string, content: string) => ({
    content,
    disabled: !labelOverflowed[key],
    delay: 80,
  });

  const skeletonRows = [
    { id: '1', label: 'is-w64', value: 'is-v72', tall: false },
    { id: '2', label: 'is-w80', value: 'is-v48', tall: false },
    { id: '3', label: 'is-w48', value: 'is-v36', tall: false },
    { id: '4', label: 'is-w64', value: 'is-v72', tall: false },
    { id: '5', label: 'is-w48', value: 'is-v48', tall: false },
    { id: '6', label: 'is-w80', value: 'is-v72', tall: false },
    { id: '7', label: 'is-w64', value: 'is-v48', tall: false },
    { id: '8', label: 'is-w96', value: 'is-v88', tall: false },
    { id: '9', label: 'is-w64', value: 'is-v88', tall: true },
    { id: '10', label: 'is-w64', value: 'is-v88', tall: true },
    { id: '11', label: 'is-w48', value: 'is-v48', tall: false },
    { id: '12', label: 'is-w80', value: 'is-v72', tall: false },
  ];

  const levelClass = (value: string) => {
    if (value === '高') return 'is-high';
    if (value === '中') return 'is-medium';
    if (value === '低') return 'is-low';
    return '';
  };

  const previewGroups = computed(() => {
    const list = props.rows || [];
    const guidanceIndex = list.findIndex(row => row.key === 'guidance');
    const splitAt = guidanceIndex === -1 ? list.length : guidanceIndex + 1;
    const groups = [{ key: 'base', extension: false, rows: list.slice(0, splitAt) }];
    const extension = list.slice(splitAt);
    if (extension.length) {
      groups.push({ key: 'extension', extension: true, rows: extension });
    }
    return groups;
  });
</script>

<style lang="postcss" scoped>
.bksec-ticket-preview-panel {
  min-width: 0;
}

.bksec-ticket-preview-panel.is-error {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 240px;
}

.bksec-preview-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 240px;
  max-height: 50vh;
  overflow-x: hidden;
  overflow-y: auto;
  font-size: var(--bk-theme-font-size-sm);
  line-height: 20px;
  /* 与工具弹窗 / 检索下拉等同款细滚动条：无箭头、细、浅 */
  scrollbar-width: thin;
  scrollbar-color: var(--bk-theme-border-default) transparent;

  &::-webkit-scrollbar {
    width: 6px;
  }

  &::-webkit-scrollbar-button {
    display: none;
    width: 0;
    height: 0;
  }

  &::-webkit-scrollbar-thumb {
    background-color: var(--bk-theme-border-default);
    border-radius: var(--bk-theme-tag-radius);
  }

  &:hover::-webkit-scrollbar-thumb {
    background-color: var(--bk-theme-border-strong);
  }

  &::-webkit-scrollbar-track {
    background: transparent;
  }

  &::-webkit-scrollbar-corner {
    background: transparent;
  }
}

.bksec-preview-warnings {
  margin-bottom: var(--bk-theme-space-16);
  padding: var(--bk-theme-space-8) var(--bk-theme-space-12);
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-color-danger-2);
  background: var(--bk-theme-color-danger-6, #fdeceb);
  border-radius: var(--bk-theme-control-radius);
}

.bksec-preview-warnings p {
  margin: 0;
}

.bksec-preview-warnings p + p {
  margin-top: var(--bk-theme-space-4);
}

.bksec-preview-error {
  width: 100%;
}

.bksec-preview-error-body {
  display: flex;
  flex-direction: column;
  gap: var(--bk-theme-space-8);
  align-items: center;
}

.bksec-desc-group.is-extension {
  margin-top: var(--bk-theme-space-24);
}

.bksec-desc-row {
  display: flex;
  align-items: flex-start;
  box-sizing: border-box;
  min-height: 32px;
  padding: var(--bk-theme-space-6) 0;
  gap: var(--bk-theme-space-8);
}

.bksec-desc-label {
  display: flex;
  flex: 0 0 140px;
  align-items: flex-start;
  justify-content: flex-end;
  width: 140px;
  min-width: 140px;
  max-width: 140px;
  overflow: hidden;
}

.bksec-desc-label-text {
  display: block;
  max-width: 100%;
  overflow: hidden;
  font-size: var(--bk-theme-font-size-sm);
  line-height: 20px;
  color: var(--bk-theme-text-default);
  text-align: right;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bksec-desc-value {
  display: flex;
  flex: 1 1 0%;
  align-items: flex-start;
  width: 0;
  min-width: 0;
  overflow: hidden;
  color: var(--bk-theme-text-strong);
}

.bksec-desc-value-text {
  display: block;
  width: 100%;
  margin: 0;
  font-size: var(--bk-theme-font-size-sm);
  line-height: 20px;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: break-word;
}

.bksec-desc-value-text.is-multiline {
  white-space: pre-wrap;
}

.bksec-skeleton-bar {
  display: block;
  height: 12px;
  margin: var(--bk-theme-space-4) 0;
  background: var(--bk-theme-border-weak);
  border-radius: var(--bk-theme-control-radius);
  animation: bksec-dispatch-shimmer 1.2s ease-in-out infinite;
}

.bksec-skeleton-bar.is-label {
  margin-left: auto;
}

.bksec-skeleton-bar.is-tall {
  height: 32px;
}

.bksec-skeleton-bar.is-w48 { width: 48px; }
.bksec-skeleton-bar.is-w64 { width: 64px; }
.bksec-skeleton-bar.is-w80 { width: 80px; }
.bksec-skeleton-bar.is-w96 { width: 96px; }
.bksec-skeleton-bar.is-v36 { width: 36%; }
.bksec-skeleton-bar.is-v48 { width: 48%; }
.bksec-skeleton-bar.is-v72 { width: 72%; }
.bksec-skeleton-bar.is-v88 { width: 88%; }

@keyframes bksec-dispatch-shimmer {
  0%,
  100% {
    background: var(--bk-theme-border-weak);
  }

  50% {
    background: var(--bk-theme-surface-muted);
  }
}

.bksec-level {
  box-sizing: border-box;
  display: inline-flex;
  width: 48px;
  height: 26px;
  font-size: var(--bk-theme-font-size-sm);
  line-height: 24px;
  color: var(--bk-theme-text-inverse);
  border: 1px solid transparent;
  border-radius: var(--bk-theme-control-radius);
  align-items: center;
  justify-content: center;
}

.bksec-level.is-high {
  background: var(--bk-theme-color-danger-2);
  border-color: var(--bk-theme-color-danger-2);
}

.bksec-level.is-medium {
  background: var(--bk-theme-color-warn-2);
  border-color: var(--bk-theme-color-warn-2);
}

.bksec-level.is-low {
  background: var(--bk-theme-text-weak);
  border-color: var(--bk-theme-text-weak);
}

.bksec-status {
  display: inline-flex;
  align-items: center;
  gap: var(--bk-theme-space-8);
}

.bksec-status-mark {
  display: inline-flex;
  width: 16px;
  height: 16px;
  align-items: center;
  justify-content: center;
  flex: none;
}

.bksec-status-mark::after {
  width: 8px;
  height: 8px;
  content: '';
  background: var(--bk-theme-color-warn-7);
  border: 1px solid var(--bk-theme-color-warn-2);
  border-radius: 50%;
  box-sizing: border-box;
}
</style>

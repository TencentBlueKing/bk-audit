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
  <audit-sideslider
    :is-show="isShow"
    :show-footer="false"
    show-header-slot
    title=""
    :quick-close="true"
    :show-mask="showMask"
    :width="640"
    :z-index="100010"
    @update:is-show="emit('update:isShow', $event)">
    <template #header>
      <div class="detail-header">
        <span class="detail-title">{{ title }}</span>
        <bk-tag
          v-if="statusTag && !loading"
          :theme="statusTag.theme">
          {{ statusTag.text }}
        </bk-tag>
      </div>
    </template>
    <bk-loading
      v-if="loading"
      class="detail-loading"
      loading
      title="加载中">
      <div class="detail-loading-holder" />
    </bk-loading>
    <div
      v-else-if="error"
      class="detail-request-error">
      {{ error }}
    </div>
    <div
      v-else-if="record"
      class="task-detail">
      <bk-alert
        v-if="record.status === 'failed' || record.status === 'timeout'"
        theme="error"
        :title="alertText" />
      <section>
        <div class="task-section">
          {{ sectionTitle }}
        </div>
        <div class="task-fields">
          <div
            v-for="item in taskFields"
            :key="item.label"
            class="task-row">
            <div class="task-label">
              <show-tooltips-text
                :data="item.label"
                :max-width="480" />
              <span class="task-label-mark">：</span>
            </div>
            <show-tooltips-text
              class="task-value"
              :data="item.value"
              :max-width="480" />
          </div>
        </div>
      </section>
      <section>
        <div class="task-section">
          {{ scene === 'data_analysis' ? '分析条件' : '查询条件' }}
        </div>
        <div class="task-fields">
          <div
            v-for="item in detailConditions"
            :key="item.label"
            class="task-row">
            <div class="task-label">
              <show-tooltips-text
                :data="item.label"
                :max-width="480" />
              <span class="task-label-mark">：</span>
            </div>
            <show-tooltips-text
              class="task-value"
              :data="conditionValue(item)"
              :max-width="480" />
          </div>
        </div>
      </section>
      <section v-if="audience === 'debug'">
        <div class="task-section">
          响应结果
        </div>
        <div
          v-if="resultLoading"
          class="result-loading">
          <audit-icon
            class="result-loading-icon"
            type="loading" />
          <span>加载中</span>
        </div>
        <div
          v-else-if="resultError"
          class="result-error">
          {{ resultError }}
        </div>
        <template v-else>
          <file-result-list
            :files="detailFiles"
            @preview="emit('preview', $event)" />
          <div
            v-if="jsonText"
            class="json-view">
            <pre>{{ jsonText }}</pre>
          </div>
          <div
            v-if="!detailFiles.length && !jsonText"
            class="result-empty">
            暂无响应结果
          </div>
        </template>
      </section>
      <file-result-list
        v-else
        :files="files"
        title="结果文件"
        @preview="emit('preview', $event)" />
    </div>
  </audit-sideslider>
</template>
<script setup lang="ts">
  import { computed, onUnmounted, ref, watch } from 'vue';

  import ToolManageService from '@service/tool-manage';

  import ShowTooltipsText from '@components/show-tooltips-text/index.vue';

  import { attachmentsToFiles, resolveToolElapsed } from '../execution-map';
  import { displayGameBusinessValue, type GameBusinessLabelMap } from '../game-business-label';
  import { usageCopy, type ResultFile } from '../ui-extension';

  import FileResultList from './file-result-list.vue';
  import type { HistoryRecord, RecordAudience } from './history-drawer.vue';

  interface Emits {
    (e: 'update:isShow', value: boolean): void;
    (e: 'preview', file: ResultFile): void;
  }

  const props = withDefaults(defineProps<{
    isShow: boolean;
    scene: string;
    record: HistoryRecord | null;
    audience?: RecordAudience;
    showMask?: boolean;
    loading?: boolean;
    error?: string;
    businessLabels?: GameBusinessLabelMap;
  }>(), {
    audience: 'plaza',
    showMask: true,
    loading: false,
    error: '',
    businessLabels: () => ({}),
  });

  const emit = defineEmits<Emits>();

  const now = ref(Date.now());
  let durationTimer: number | undefined;
  const stopDurationTimer = () => {
    if (durationTimer == null) return;
    window.clearInterval(durationTimer);
    durationTimer = undefined;
  };
  watch(() => props.isShow && props.record?.status === 'running', (active) => {
    if (!active) {
      stopDurationTimer();
      return;
    }
    now.value = Date.now();
    if (durationTimer != null) return;
    durationTimer = window.setInterval(() => {
      now.value = Date.now();
    }, 1000);
  }, { immediate: true });
  onUnmounted(stopDurationTimer);

  const durationText = computed(() => {
    const record = props.record;
    if (!record) return '--';
    return resolveToolElapsed({
      status: record.status,
      submittedAt: record.submittedAt,
      finishedAt: record.finishedAtRaw,
      durationMs: record.durationMs,
      now: now.value,
    });
  });

  const detailConditionOrder = ['时间范围', '企微ID', '游戏业务', '游戏账号'];

  const conditionValue = (item: { rawName?: string; value: string }) => (
    displayGameBusinessValue(item.rawName, item.value, props.businessLabels || {}) || '--'
  );

  const detailConditions = computed(() => {
    const rows = (props.record?.conditions || []).filter(item => !item.hidden);
    return [...rows].sort((left, right) => {
      const leftIndex = detailConditionOrder.indexOf(left.label);
      const rightIndex = detailConditionOrder.indexOf(right.label);
      if (leftIndex === -1 && rightIndex === -1) return 0;
      if (leftIndex === -1) return 1;
      if (rightIndex === -1) return -1;
      return leftIndex - rightIndex;
    });
  });

  const responseModeText = (mode?: string) => {
    if (mode === 'async') return '异步 · 轮询查询';
    if (mode === 'sync') return '同步返回';
    return mode || '--';
  };

  const taskFields = computed(() => {
    const record = props.record;
    if (!record) return [];
    const idLabel = props.audience === 'debug'
      ? '调试编号'
      : (props.scene === 'data_query' ? '查询编号' : '任务编号');
    return [
      { label: idLabel, value: record.taskId || '--' },
      { label: '响应方式', value: responseModeText(record.responseMode) },
      { label: '提交时间', value: record.time || '--' },
      { label: '结束时间', value: record.finishedAt || '--' },
      { label: '耗时', value: durationText.value },
    ];
  });

  const title = computed(() => {
    if (props.audience === 'debug') return '调试详情';
    return props.scene === 'data_query' ? '查询详情' : '任务详情';
  });
  const sectionTitle = computed(() => title.value);
  const runningLabel = computed(() => `${usageCopy(props.scene).actionText}中`);

  const statusTag = computed(() => {
    const status = props.record?.status;
    if (!status) return null;
    if (status === 'timeout') return { text: '已超时', theme: 'danger' as const };
    if (props.audience === 'debug') {
      if (status === 'success') return { text: '调试成功', theme: 'success' as const };
      if (status === 'running') return { text: '调试中', theme: 'warning' as const };
      return { text: '调试失败', theme: 'danger' as const };
    }
    if (status === 'success') return { text: '已完成', theme: 'success' as const };
    if (status === 'running') return { text: runningLabel.value, theme: 'warning' as const };
    return { text: '失败', theme: 'danger' as const };
  });

  const alertText = computed(() => {
    if (props.record?.upstreamStatus === 'submit_unknown') {
      return props.record.reason || '提交结果未知，请确认是否重新提交';
    }
    if (props.record?.reason) return props.record.reason;
    if (props.record?.status === 'timeout') return '任务超时';
    return props.audience === 'debug' ? '调试失败' : '分析失败';
  });

  const files = computed(() => props.record?.files || []);
  const detailFiles = ref<ResultFile[]>([]);
  const jsonText = ref('');
  const resultLoading = ref(false);
  const resultError = ref('');
  let resultTicket = 0;

  const formatResult = (result: unknown) => {
    if (result === null || result === undefined || result === '') return '';
    if (typeof result === 'string') {
      const trimmed = result.trim();
      if (!trimmed) return '';
      try {
        return JSON.stringify(JSON.parse(trimmed), null, 2);
      } catch {
        return trimmed;
      }
    }
    if (typeof result === 'object') {
      if (Array.isArray(result) && result.length === 0) return '';
      if (!Array.isArray(result) && Object.keys(result).length === 0) return '';
      try {
        return JSON.stringify(result, null, 2);
      } catch {
        return '';
      }
    }
    return String(result);
  };

  watch(() => [props.isShow, props.audience, props.record?.id] as const, async ([show, audience, id]) => {
    detailFiles.value = [];
    jsonText.value = '';
    resultError.value = '';
    if (!show || audience !== 'debug' || !id) {
      resultLoading.value = false;
      return;
    }
    const ticket = resultTicket + 1;
    resultTicket = ticket;
    resultLoading.value = true;
    try {
      const detail = await ToolManageService.fetchExecutionDetail(id);
      if (ticket !== resultTicket) return;
      detailFiles.value = attachmentsToFiles(detail?.attachments || []);
      jsonText.value = formatResult(detail?.result);
    } catch (error: any) {
      if (ticket !== resultTicket) return;
      resultError.value = error?.message || '响应结果读取失败';
    } finally {
      if (ticket === resultTicket) resultLoading.value = false;
    }
  }, { immediate: true });
</script>
<style lang="postcss" scoped>
  .detail-loading-holder {
    height: 240px;
  }

  .detail-request-error {
    padding: 24px 40px;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-weak);
  }

  .detail-header {
    display: inline-flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
  }

  .detail-title {
    font-size: 16px;
    line-height: 24px;
    color: var(--bk-theme-text-strong);
  }

  .task-detail {
    display: flex;
    flex-direction: column;
    gap: 24px;
    box-sizing: border-box;
    padding: 24px 40px;
  }

  .task-detail > section {
    display: flex;
    flex-direction: column;
    gap: 12px;
    width: 100%;
  }

  .task-section {
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    color: var(--bk-theme-color-neutral-3);
  }

  .task-fields {
    box-sizing: border-box;
    width: 100%;
    padding: 0 24px;
  }

  .task-row {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    box-sizing: border-box;
    width: 100%;
    padding: 6px 0;
    font-size: 12px;
    line-height: 20px;
  }

  .task-label {
    display: flex;
    flex: 0 0 84px;
    justify-content: flex-end;
    width: 84px;
    max-width: 84px;
    overflow: hidden;
    color: var(--bk-theme-color-neutral-3);
  }

  .task-label :deep(.show-tooltips-text) {
    min-width: 0;
  }

  .task-label-mark {
    flex: none;
  }

  .task-row :deep(.task-value) {
    flex: 1 1 0;
    width: 0;
    min-width: 0;
    overflow: hidden;
    color: var(--bk-theme-text-strong);
    text-align: left;
  }

  .result-loading,
  .result-empty,
  .result-error {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-weak);
  }

  .result-loading-icon {
    font-size: 16px;
  }

  .json-view {
    max-height: 428px;
    padding: 12px 16px;
    overflow: auto;
    background: var(--bk-theme-color-neutral-10);
    border-radius: var(--bk-theme-radius-8);
  }

  .json-view pre {
    margin: 0;
    font-family: Consolas, monospace;
    font-size: 12px;
    line-height: 18px;
    color: var(--bk-theme-color-neutral-3);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
</style>

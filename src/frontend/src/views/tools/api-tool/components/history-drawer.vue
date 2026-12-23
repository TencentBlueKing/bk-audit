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
    :quick-close="false"
    :title="drawerTitle"
    :width="analysis ? 1280 : 960"
    :z-index="100000"
    @update:is-show="emit('update:isShow', $event)">
    <div class="history-panel">
      <div
        v-if="fetchPage"
        class="history-remote">
        <bk-exception
          v-if="remoteError"
          scene="part"
          type="500">
          {{ remoteError }}
          <bk-button
            class="history-retry"
            theme="primary"
            @click="reloadRemote">
            重试
          </bk-button>
        </bk-exception>
        <tdesign-list
          v-show="!remoteError"
          ref="listRef"
          :class="{ 'history-list-compact': remoteTotal <= 10 }"
          :columns="columns"
          :data-source="dataSource"
          disable-url-sync
          :fit-viewport-height="false"
          row-key="id"
          table-max-height="calc(100vh - 180px)"
          use-skeleton>
          <template #empty>
            <bk-exception
              scene="part"
              type="empty">
              {{ audience === 'debug' ? '暂无调试记录' : '暂无历史记录' }}
            </bk-exception>
          </template>
        </tdesign-list>
      </div>
      <table-skeleton
        v-else-if="loading"
        :columns="skeletonColumns"
        :row-count="6"
        row-size="medium" />
      <bk-exception
        v-else-if="error"
        scene="part"
        type="500">
        {{ error }}
        <bk-button
          class="history-retry"
          theme="primary"
          @click="emit('retry')">
          重试
        </bk-button>
      </bk-exception>
      <bk-exception
        v-else-if="!records.length"
        scene="part"
        type="empty">
        {{ audience === 'debug' ? '暂无调试记录' : '暂无历史记录' }}
      </bk-exception>
      <tdesign-list
        v-else
        ref="listRef"
        :class="{ 'history-list-compact': records.length <= 10 }"
        :columns="columns"
        :data-source="dataSource"
        disable-url-sync
        :fit-viewport-height="false"
        row-key="id"
        table-max-height="calc(100vh - 180px)"
        use-skeleton />
    </div>
  </audit-sideslider>
</template>
<script setup lang="tsx">
  import tippy, { type Instance, type SingleTarget } from 'tippy.js';
  import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';

  import ShowTooltipsText from '@components/show-tooltips-text/index.vue';
  import TableSkeleton from '@components/table-skeleton/index.vue';
  import TdesignList from '@components/tdesign-list/index.vue';

  import { mapExecution, resolveToolElapsed } from '../execution-map';
  import { executionListOrigin, subscribeExecutionDetail } from '../execution-sync';
  import { displayGameBusinessValue, type GameBusinessLabelMap } from '../game-business-label';
  import { usageCopy, type ResultFile } from '../ui-extension';

  export type RecordAudience = 'plaza' | 'debug';

  export interface HistoryCondition {
    label: string;
    value: string;
    rawName?: string;
    hidden?: boolean;
  }

  export interface HistoryRecord {
    id: string;
    time: string;
    submittedAt?: string;
    conditions: HistoryCondition[];
    durationMs?: number | null;
    durationText: string;
    status: 'success' | 'failed' | 'running' | 'timeout';
    upstreamStatus?: string;
    reason?: string;
    refill: Record<string, unknown>;
    taskId?: string;
    responseMode?: string;
    updatedAt?: string;
    finishedAt?: string;
    finishedAtRaw?: string;
    files?: ResultFile[];
  }

  interface Emits {
    (e: 'update:isShow', value: boolean): void;
    (e: 'detail', record: HistoryRecord): void;
    (e: 'refill', record: HistoryRecord): void;
    (e: 'retry'): void;
  }

  const props = withDefaults(defineProps<{
    isShow: boolean;
    scene: string;
    records: HistoryRecord[];
    audience?: RecordAudience;
    loading?: boolean;
    error?: string;
    fetchPage?: (page: number, pageSize: number, sort?: string | string[]) => Promise<{
      results: HistoryRecord[];
      total: number;
      page?: number;
      num_pages?: number;
    }>;
    /** 当前工具实例已有执行在进行。其他记录不能再发起重新分析。 */
    refillLocked?: boolean;
    /** 游戏业务 ID 到显示名。只影响条件展示，不改回填值。 */
    businessLabels?: GameBusinessLabelMap;
  }>(), {
    audience: 'plaza',
    loading: false,
    error: '',
    refillLocked: false,
    businessLabels: () => ({}),
  });

  const emit = defineEmits<Emits>();

  const listRef = ref<InstanceType<typeof TdesignList>>();
  const remoteError = ref('');
  const remoteTotal = ref(0);
  let historyPollTimer = 0;
  const stopHistoryPoll = () => {
    if (!historyPollTimer) return;
    window.clearInterval(historyPollTimer);
    historyPollTimer = 0;
  };
  const reloadRemote = () => {
    remoteError.value = '';
    listRef.value?.fetchData({ page: 1 });
  };
  const statusPatch = ref<Record<string, HistoryRecord>>({});
  const stopExecutionSync = subscribeExecutionDetail((detail, origin) => {
    const record = mapExecution(detail);
    if (!record.id) return;
    const previous = statusPatch.value[record.id];
    // 列表行没有最近更新、结束时间和结果。只改状态和耗时，避免把详情里已经拿到的字段盖空。
    const next = origin === executionListOrigin && previous
      ? {
        ...previous,
        status: record.status,
        upstreamStatus: record.upstreamStatus,
        durationMs: record.durationMs ?? previous.durationMs,
        durationText: record.durationText,
        submittedAt: record.submittedAt || previous.submittedAt,
        reason: record.reason || previous.reason,
      }
      : record;
    statusPatch.value = { ...statusPatch.value, [record.id]: next };
  });
  const hoverKey = ref('');
  let popTimer: number | undefined;
  let pointerDown = false;
  const markPointerDown = () => {
    pointerDown = true;
  };
  const markPointerUp = () => {
    pointerDown = false;
  };
  const popStillHovered = () => Boolean(
    document.querySelector('.history-condition-pop:hover')
    || document.querySelector('[data-tippy-root]:hover'),
  );
  let failTip: Instance | null = null;
  const hideFailTip = () => {
    failTip?.destroy();
    failTip = null;
  };
  const showFailTip = (event: MouseEvent, content: string) => {
    const el = event.currentTarget;
    if (!(el instanceof HTMLElement) || !content) return;
    hideFailTip();
    failTip = tippy(el as SingleTarget, {
      content,
      placement: 'top',
      appendTo: () => document.body,
      theme: 'history-fail-tip',
      maxWidth: 300,
      interactive: false,
      arrow: true,
      offset: [0, 8],
      zIndex: 100030,
      trigger: 'manual',
    });
    failTip.show();
  };
  const openPop = (key: string) => {
    window.clearTimeout(popTimer);
    hoverKey.value = key;
  };
  const closePop = (key: string) => {
    window.clearTimeout(popTimer);
    const tryClose = () => {
      // 选中文字时指针可能暂时离开浮层，松手前不要收起，方便复制。
      if (pointerDown || popStillHovered()) {
        popTimer = window.setTimeout(tryClose, 200);
        return;
      }
      if (hoverKey.value === key) hoverKey.value = '';
    };
    popTimer = window.setTimeout(tryClose, 200);
  };
  const keepPop = () => {
    window.clearTimeout(popTimer);
  };
  const now = ref(Date.now());
  const listedRows = ref<HistoryRecord[]>([]);
  let durationTimer: number | undefined;
  const stopDurationTimer = () => {
    if (durationTimer == null) return;
    window.clearInterval(durationTimer);
    durationTimer = undefined;
  };
  watch(() => props.isShow && listedRows.value.some(item => item.status === 'running'), (active) => {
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
  onMounted(() => {
    window.addEventListener('pointerdown', markPointerDown, true);
    window.addEventListener('pointerup', markPointerUp, true);
  });
  onUnmounted(() => {
    stopDurationTimer();
    stopHistoryPoll();
    window.clearTimeout(popTimer);
    window.removeEventListener('pointerdown', markPointerDown, true);
    window.removeEventListener('pointerup', markPointerUp, true);
    hideFailTip();
    stopExecutionSync();
  });

  const durationOf = (row: HistoryRecord) => (
    row.status === 'running'
      ? resolveToolElapsed({
        status: 'running',
        submittedAt: row.submittedAt,
        now: now.value,
      })
      : (row.durationText || '--')
  );
  const analysis = computed(() => props.scene === 'data_analysis');
  const skeletonColumns = [
    { width: 180 },
    { width: 360, grow: true },
    { width: 120 },
    { width: 120 },
    { width: 180 },
  ];
  const drawerTitle = computed(() => (props.audience === 'debug' ? '调试记录' : '历史记录'));

  const statusText = (status: HistoryRecord['status'], row?: HistoryRecord) => {
    if (props.audience === 'debug') {
      if (status === 'success') return '调试成功';
      if (status === 'running') return '调试中';
      if (status === 'timeout') return '已超时';
      return '调试失败';
    }
    if (status === 'success') return '已完成';
    if (status === 'running') return `${usageCopy(props.scene).actionText}中`;
    if (status === 'timeout') return '已超时';
    return '失败';
  };

  const conditionValue = (item: HistoryCondition) => (
    displayGameBusinessValue(item.rawName, item.value, props.businessLabels || {}) || '--'
  );

  const renderConditions = (row: HistoryRecord) => {
    const conditions = row.conditions.filter(item => !item.hidden);
    if (!conditions.length) return '--';
    return (
      <span class="history-tags audit-tag-no-ellipsis">
        {conditions.map((item) => {
          const key = `${row.id}-${item.label}`;
          return (
            <bk-popover
              key={key}
              arrow
              boundary="body"
              clickContentAutoHide={false}
              disableOutsideClick
              extCls="history-condition-pop"
              isShow={hoverKey.value === key}
              padding={0}
              placement="bottom"
              theme="light"
              trigger="manual"
              zIndex={100030}
              v-slots={{
                default: () => (
                  <bk-tag
                    class="audit-tag-no-ellipsis"
                    onMouseenter={() => openPop(key)}
                    onMouseleave={() => closePop(key)}>
                    {`${item.label} ${conditionValue(item)}`}
                  </bk-tag>
                ),
                content: () => (
                  <div
                    class="history-pop"
                    onMouseenter={keepPop}
                    onMouseleave={() => closePop(key)}>
                    {conditions.map(condition => (
                      <div class="history-pop-row" key={`${key}-${condition.label}`}>
                        <div class="history-pop-label">
                          <ShowTooltipsText
                            data={condition.label}
                            maxWidth={320} />
                          <span>：</span>
                        </div>
                        <ShowTooltipsText
                          class="history-pop-value"
                          data={conditionValue(condition)}
                          maxWidth={320} />
                      </div>
                    ))}
                  </div>
                ),
              }} />
          );
        })}
      </span>
    );
  };

  const columns = computed(() => {
    const clock = now.value;
    const patch = statusPatch.value;
    const currentRow = (row: HistoryRecord) => patch[row.id] || row;
    void props.businessLabels;
    const isDebug = props.audience === 'debug';
    const showRefill = !isDebug;
    const listedIds = new Set(listedRows.value.map(row => row.id));
    const hasRunningExecution = props.refillLocked
      || listedRows.value.some(row => currentRow(row).status === 'running')
      || Object.values(patch).some(row => row.status === 'running' && !listedIds.has(row.id));
    const refillTip = (row: HistoryRecord) => {
      if (row.status === 'running') {
        return analysis.value ? '任务进行中暂不可重新分析' : '任务进行中暂不可重新查询';
      }
      if (hasRunningExecution) return '已有任务正在执行中';
      return '';
    };
    return [
      {
        title: analysis.value ? '提交时间' : '查询时间',
        colKey: 'time',
        width: 180,
        sorter: true,
        sortType: 'all',
      },
      {
        title: analysis.value ? '分析条件' : '查询条件',
        colKey: 'conditions',
        minWidth: 240,
        cell: (_: unknown, { row }: { row: HistoryRecord }) => renderConditions(row),
      },
      {
        title: '耗时',
        colKey: 'durationText',
        width: 120,
        align: 'center',
        className: 'history-duration-col',
        cell: (_: unknown, { row }: { row: HistoryRecord }) => {
          const current = currentRow(row);
          const text = current.status === 'running'
            ? resolveToolElapsed({
              status: 'running',
              submittedAt: current.submittedAt,
              now: clock,
            })
            : durationOf(current);
          return <div class="history-duration">{text}</div>;
        },
        sorter: true,
        sortType: 'all',
      },
      {
        title: '状态',
        colKey: 'status',
        width: 120,
        cell: (_: unknown, { row }: { row: HistoryRecord }) => {
          const current = currentRow(row);
          const theme = current.status === 'success' ? 'success' : current.status === 'running' ? 'warning' : 'danger';
          const failed = current.status === 'failed' || current.status === 'timeout';
          const reason = failed ? (current.reason || '').trim() : '';
          return (
            <span
              class="history-status audit-tag-no-ellipsis"
              onMouseenter={(event: MouseEvent) => showFailTip(event, reason)}
              onMouseleave={hideFailTip}>
              <bk-tag
                class="audit-tag-no-ellipsis"
                theme={theme}>
                {statusText(current.status, current)}
              </bk-tag>
            </span>
          );
        },
      },
      {
        title: '操作',
        colKey: 'ops',
        width: showRefill ? 180 : 120,
        cell: (_: unknown, { row }: { row: HistoryRecord }) => {
          const current = currentRow(row);
          return (
          <span class="history-ops">
            <bk-button text theme="primary" onClick={() => emit('detail', current)}>查看详情</bk-button>
            {showRefill ? (
              <span
                class="history-refill"
                v-bk-tooltips={refillTip(current) ? {
                  content: refillTip(current),
                  extCls: 'history-refill-tip',
                } : { disabled: true }}>
                <bk-button
                  disabled={!!refillTip(current)}
                  text
                  theme="primary"
                  onClick={() => emit('refill', current)}>
                  {analysis.value ? '重新分析' : '重新查询'}
                </bk-button>
              </span>
            ) : null}
          </span>
          );
        },
      },
    ];
  });

  const dataSource = async (params: { page?: number; page_size?: number; sort?: string | string[] }) => {
    const page = Number(params.page) || 1;
    const pageSize = Number(params.page_size) || 10;
    if (props.fetchPage) {
      try {
        const data = await props.fetchPage(page, pageSize, params.sort);
        const total = Number(data.total) || 0;
        remoteTotal.value = total;
        remoteError.value = '';
        listedRows.value = data.results;
        return {
          results: data.results,
          page: data.page || page,
          num_pages: data.num_pages || Math.max(1, Math.ceil(total / pageSize)),
          total,
        };
      } catch (error: any) {
        if (error?.code === 'CANCEL') throw error;
        remoteError.value = error?.message || '历史记录读取失败';
        listedRows.value = [];
        return { results: [], page, num_pages: 1, total: 0 };
      }
    }
    const capped = props.scene === 'data_query' ? props.records.slice(0, 20) : props.records;
    const sortKey = Array.isArray(params.sort) ? params.sort[0] : params.sort;
    const rows = [...capped];
    if (sortKey) {
      const desc = String(sortKey).startsWith('-');
      const key = String(sortKey).replace(/^-/, '') as 'time' | 'durationText';
      rows.sort((left, right) => {
        const compared = String(left[key] || '').localeCompare(String(right[key] || ''));
        return desc ? -compared : compared;
      });
    }
    const start = (page - 1) * pageSize;
    const pageRows = rows.slice(start, start + pageSize);
    listedRows.value = pageRows;
    return Promise.resolve({
      results: pageRows,
      page,
      num_pages: Math.max(1, Math.ceil(rows.length / pageSize)),
      total: rows.length,
    });
  };

  let historyOpenSeq = 0;
  watch(() => props.isShow, async (show) => {
    historyOpenSeq += 1;
    const seq = historyOpenSeq;
    if (!show) {
      stopHistoryPoll();
      return;
    }
    await nextTick();
    if (seq !== historyOpenSeq || !props.isShow) return;
    // 远程列表随侧栏挂载，onMounted 会拉第一页。这里再 fetch 会把同一次打开打成两次。
    if (!props.fetchPage) {
      listRef.value?.fetchData({});
      return;
    }
    stopHistoryPoll();
    historyPollTimer = window.setInterval(() => {
      if (!props.isShow) return;
      listRef.value?.silentRefreshList();
    }, 5000);
  });

  watch(() => [props.records, props.scene, props.audience], async () => {
    if (!props.isShow || props.fetchPage) return;
    await nextTick();
    if (props.audience === 'debug') {
      listRef.value?.silentRefreshList();
      return;
    }
    listRef.value?.fetchData({});
  }, { deep: true });
</script>
<style lang="postcss" scoped>
  /* 白底抽屉里的表不再套外框，和卡片内表格同一条 */
  .history-panel {
    --bk-theme-table-frame-radius: 0;
    --bk-theme-table-frame-border: none;
    box-sizing: border-box;
    padding: var(--bk-theme-space-24);
  }

  .history-retry {
    margin-top: var(--bk-theme-space-12);
  }

  .history-list-compact :deep(.tdesign-list-pagination) {
    display: none;
  }

  :deep(.history-ops) {
    display: inline-flex;
    gap: var(--bk-theme-space-8);
  }

  :deep(.history-refill) {
    display: inline-flex;
  }

  :deep(.history-refill button[disabled]) {
    pointer-events: none;
  }

  :global(.bk-popper.history-refill-tip) {
    z-index: 100050 !important;
  }

  :deep(.history-tags) {
    display: inline-flex;
    flex-wrap: wrap;
    gap: var(--bk-theme-space-4);
  }

  :deep(th.history-duration-col),
  :deep(td.history-duration-col) {
    text-align: center !important;
  }

  :deep(th.history-duration-col .t-table__th-cell-inner) {
    justify-content: center;
  }

  :deep(.history-duration) {
    width: 100%;
    text-align: center;
  }

  :global(.bk-select-popover) {
    z-index: 100040 !important;
  }

  :deep(.history-status) {
    display: inline-flex;
    gap: var(--bk-theme-space-4);
    align-items: center;
  }

  :deep(.history-status .bk-tag-success) {
    background-color: var(--bk-theme-color-success-6);
    color: var(--bk-theme-color-success-1);
  }

  :deep(.history-status .bk-tag-danger) {
    background-color: var(--bk-theme-color-danger-6);
    color: var(--bk-theme-color-danger-1);
  }

  :global(.tippy-box[data-theme~='history-fail-tip']) {
    z-index: 100030;
    max-width: 300px;
    color: var(--bk-theme-text-strong);
    background-color: var(--bk-theme-surface-default);
    border-radius: var(--bk-theme-overlay-radius);
    box-shadow: var(--bk-theme-shadow-popover);
  }

  :global(.tippy-box[data-theme~='history-fail-tip'] > .tippy-content) {
    max-height: 240px;
    padding: 8px 12px;
    overflow-x: hidden;
    overflow-y: auto;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    word-break: break-word;
    white-space: pre-wrap;
    user-select: text;
  }

  :global(.tippy-box[data-theme~='history-fail-tip'][data-placement^='top'] > .tippy-arrow::before) {
    border-top-color: var(--bk-theme-surface-default);
  }

  :global(.history-condition-pop.bk-pop2-content) {
    z-index: 100030;
    padding: 12px 16px;
    border-radius: var(--bk-theme-overlay-radius);
    box-shadow: var(--bk-theme-shadow-popover);
    user-select: text;
  }

  :global(.history-condition-pop .history-pop) {
    display: grid;
    grid-template-columns: fit-content(120px) minmax(0, max-content);
    align-items: center;
    column-gap: 8px;
    box-sizing: border-box;
    width: max-content;
    max-width: 420px;
    font-size: 12px;
    line-height: 20px;
    user-select: text;
  }

  :global(.history-condition-pop .history-pop-row) {
    display: contents;
  }

  :global(.history-condition-pop .history-pop-label) {
    display: flex;
    justify-content: flex-end;
    max-width: 120px;
    min-width: 0;
    padding: 3px 0;
    overflow: hidden;
    color: var(--bk-theme-text-default);
  }

  :global(.history-condition-pop .history-pop-label .show-tooltips-text) {
    min-width: 0;
  }

  :global(.history-condition-pop .history-pop-value) {
    min-width: 0;
    max-width: 280px;
    padding: 3px 0;
    overflow: hidden;
    color: var(--bk-theme-text-strong);
    text-align: left;
  }
</style>

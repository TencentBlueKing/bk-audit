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
    :title="drawerTitle"
    :width="analysis ? 1280 : 960"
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
  import { computed, nextTick, onUnmounted, ref, watch } from 'vue';

  import ShowTooltipsText from '@components/show-tooltips-text/index.vue';
  import TableSkeleton from '@components/table-skeleton/index.vue';
  import TdesignList from '@components/tdesign-list/index.vue';

  import { resolveToolElapsed } from '../execution-map';
  import { usageCopy, type ResultFile } from '../ui-extension';

  export type RecordAudience = 'plaza' | 'debug';

  export interface HistoryCondition {
    label: string;
    value: string;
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
  }>(), {
    audience: 'plaza',
    loading: false,
    error: '',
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
  const hoverKey = ref('');
  let popTimer: number | undefined;
  const openPop = (key: string) => {
    window.clearTimeout(popTimer);
    hoverKey.value = key;
  };
  const closePop = (key: string) => {
    window.clearTimeout(popTimer);
    popTimer = window.setTimeout(() => {
      if (hoverKey.value === key) hoverKey.value = '';
    }, 200);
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
  onUnmounted(() => {
    stopDurationTimer();
    stopHistoryPoll();
    window.clearTimeout(popTimer);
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
      if (status === 'timeout') return '调试超时';
      return '调试失败';
    }
    if (row?.upstreamStatus === 'submit_unknown') return '提交结果未知';
    if (status === 'success') return '已完成';
    if (status === 'failed') return '失败';
    if (status === 'running') return `${usageCopy(props.scene).actionText}中`;
    return '已超时';
  };

  const conditionValue = (item: HistoryCondition) => item.value || '--';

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
              extCls="history-condition-pop"
              isShow={hoverKey.value === key}
              padding={0}
              placement="bottom"
              theme="light"
              trigger="manual"
              zIndex={3000}
              v-slots={{
                default: () => (
                  <bk-tag
                    class="audit-tag-no-ellipsis"
                    onMouseenter={() => openPop(key)}
                    onMouseleave={() => closePop(key)}>
                    {`${item.label} ${item.value || '--'}`}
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
    const isDebug = props.audience === 'debug';
    const showDetail = isDebug || analysis.value;
    const showRefill = !isDebug;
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
        cell: (_: unknown, { row }: { row: HistoryRecord }) => (
          row.status === 'running'
            ? resolveToolElapsed({
              status: 'running',
              submittedAt: row.submittedAt,
              now: clock,
            })
            : durationOf(row)
        ),
        sorter: true,
        sortType: 'all',
      },
      {
        title: '状态',
        colKey: 'status',
        width: 120,
        cell: (_: unknown, { row }: { row: HistoryRecord }) => {
          const theme = row.status === 'success' ? 'success' : row.status === 'running' ? 'warning' : 'danger';
          const tag = <bk-tag theme={theme}>{statusText(row.status, row)}</bk-tag>;
          const showFailTip = !isDebug
            && Boolean(row.reason)
            && (row.status === 'failed' || row.status === 'timeout');
          if (!showFailTip) {
            return <span class="history-status">{tag}</span>;
          }
          return (
            <span class="history-status">
              <bk-popover
                boundary="body"
                extCls="history-fail-tip"
                maxWidth={300}
                placement="top"
                theme="light"
                width={300}
                zIndex={3000}
                v-slots={{
                  default: () => tag,
                  content: () => <div class="history-fail-tip-body">{row.reason}</div>,
                }} />
            </span>
          );
        },
      },
      {
        title: '操作',
        colKey: 'ops',
        width: showDetail && showRefill ? 180 : 120,
        cell: (_: unknown, { row }: { row: HistoryRecord }) => (
          <span class="history-ops">
            {showDetail ? (
              <bk-button text theme="primary" onClick={() => emit('detail', row)}>查看详情</bk-button>
            ) : null}
            {showRefill ? (
              <span v-bk-tooltips={row.status === 'running' ? { content: analysis.value ? '任务进行中暂不可重新分析' : '任务进行中暂不可重新查询' } : { disabled: true }}>
                <bk-button
                  disabled={row.status === 'running'}
                  text
                  theme="primary"
                  onClick={() => emit('refill', row)}>
                  {analysis.value ? '重新分析' : '重新查询'}
                </bk-button>
              </span>
            ) : null}
          </span>
        ),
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

  :deep(.history-tags) {
    display: inline-flex;
    flex-wrap: wrap;
    gap: var(--bk-theme-space-4);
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

  :global(.history-fail-tip.bk-pop2-content) {
    z-index: 3000;
    box-sizing: border-box;
    width: 300px;
    max-width: 300px;
    overflow: visible;
  }

  :global(.history-fail-tip .history-fail-tip-body) {
    max-height: 240px;
    overflow-x: hidden;
    overflow-y: auto;
    word-break: break-word;
    white-space: pre-wrap;
    user-select: text;
  }

  :global(.history-condition-pop.bk-pop2-content) {
    z-index: 3000;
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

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
  <div class="ai-analyzes">
    <div class="tip-bar">
      <audit-icon
        class="info-fill"
        type="info-fill" />
      <span class="text">{{ tipContent.prefix }}</span>
      <span class="highlight">{{ total }}</span>
      <span class="text">{{ tipContent.suffix }}</span>
    </div>
    <div class="list-panel bk-theme-card bk-theme-card--flush">
      <div class="action-toolbar">
        <div class="action-left">
          <slot name="toolbar-before-analyze" />
          <span
            v-if="aiCapabilityEnabled"
            v-bk-tooltips="analyzeTooltip"
            class="analyze-btn-wrapper"
            :class="{ 'is-analyze-disabled': !isAnalyzeEnabled }">
            <bk-button
              class="analyze-btn risk-toolbar-analyze"
              :disabled="!isAnalyzeEnabled"
              outline
              @click="handleAnalyze">
              <img
                class="ai-agent-ai"
                height="14"
                src="@images/ai.svg"
                width="24">
              {{ t('智能分析') }}
            </bk-button>
          </span>
          <slot name="toolbar-after-analyze" />
        </div>
        <div class="action-right">
          <bk-button
            v-if="aiCapabilityEnabled"
            class="history-btn risk-toolbar-secondary"
            outline
            @click="handleHistory">
            <svg
              aria-hidden="true"
              class="ai-agent-history"
              fill="none"
              height="14"
              viewBox="0 0 14 12"
              width="24">
              <path
                clip-rule="evenodd"
                d="M7.83455 0C11.2342 0 14 2.6916 14 6C14 9.3084 11.2342 12 7.83455 12V11.04C10.6901 11.04 13.0135 8.7792 13.0135 6C13.0135 3.2208 10.6901 0.96 7.83455 0.96C5.06232 0.96 2.79813 3.09264 2.66816 5.76H4.43912L2.21956 8.25408L0 5.76H1.67527C1.80549 2.56248 4.51755 0 7.83455 0ZM8.04635 3.27273V6.13636H11.3539V7.09091H7.02863V3.27273H8.04635Z"
                fill="currentColor"
                fill-rule="evenodd" />
            </svg>
            {{ t('历史分析报告') }}
          </bk-button>
        </div>
      </div>
      <div class="list-content">
        <slot />
      </div>
    </div>
  </div>
  <analyze-dialog
    v-if="aiCapabilityEnabled"
    ref="analyzeDialogRef"
    :analyze-count="analyzeCount"
    :condition-tags="conditionTags"
    :resolve-selected-risk-ids="resolveSelectedRiskIds"
    :search-params="searchParams"
    @analyze-failed="handleAnalyzeFailed"
    @analyze-started="handleAnalyzeStarted" />

  <report-drawer
    v-model:isShow="showReportDrawer"
    :item-info="itemInfo"
    @refresh="handleRefreshList"
    @update:item-info="(val:string) => handleUpdate(val)" />

  <history-report-drawer
    ref="historyDrawerRef"
    v-model:isShow="showHistoryDrawer"
    :cover-width="showReportDrawer ? 1100 : 0"
    @analyze-finished="handleAnalyzeFinished"
    @open-report="handleOpenReport"
    @view-risks="handleViewRisks" />
</template>

<script setup lang="tsx">
  import { computed, nextTick, ref } from 'vue';
  import { useI18n } from 'vue-i18n';

  import RiskManageService from '@service/risk-manage';

  import useRequest from '@hooks/use-request';
  import { isAiCapabilityEnabled, readStoredAuditConfig } from '@utils/feature-toggle';

  import AnalyzeDialog from './dialog.vue';
  import type { AnalyzeStartPayload } from './dialog.vue';
  import type { HistoryReportItem } from './history-report-drawer.vue';
  import HistoryReportDrawer from './history-report-drawer.vue';
  import ReportDrawer from './report-drawer.vue';

  interface SelectionMeta {
    mode: '' | 'page' | 'all',
    count: number,
    total: number,
    isSelectAll: boolean,
  }

  interface Props {
    total?: number;
    conditionTags?: any[];
    searchParams?: Record<string, any>;
    selectionMeta?: SelectionMeta;
    resolveSelectedRiskIds?: () => Promise<string[]>;
  }

  interface Exposes {
    changeIsSearch: () => void;
  }

  const props = withDefaults(
    defineProps<Props>(),
    {
      total: 0,
      conditionTags: () => [],
      searchParams: () => ({}),
      selectionMeta: () => ({
        mode: '',
        count: 0,
        total: 0,
        isSelectAll: false,
      }),
      resolveSelectedRiskIds: () => Promise.resolve([]),
    },
  );

  const ANALYZE_RISK_ID_LIMIT = 100;
  const aiCapabilityEnabled = isAiCapabilityEnabled(readStoredAuditConfig());

  const analyzeCount = computed(() => props.selectionMeta.count);

  const hasTagValue = (value: unknown) => {
    if (value === undefined || value === null || value === '') {
      return false;
    }
    if (Array.isArray(value)) {
      return value.some(item => item !== undefined && item !== null && item !== '');
    }
    return true;
  };

  const hasUserSearchConditions = computed(() => {
    const hasFieldFilters = props.conditionTags.some((tag: any) => tag.removable && hasTagValue(tag.value));
    const eventFilters = props.searchParams?.event_filters;
    const hasEventFilters = Array.isArray(eventFilters)
      ? eventFilters.length > 0
      : !!eventFilters;
    return hasFieldFilters || hasEventFilters;
  });

  const { t } = useI18n();

  const analyzeDialogRef = ref<InstanceType<typeof AnalyzeDialog>>();
  const historyDrawerRef = ref<InstanceType<typeof HistoryReportDrawer>>();
  const showReportDrawer = ref(false);
  const showHistoryDrawer = ref(false);
  const itemInfo = ref<string>('');

  const tipContent = computed(() => {
    if (!aiCapabilityEnabled) {
      return {
        prefix: t('当前共有'),
        suffix: t('条风险单'),
      };
    }
    if (!hasUserSearchConditions.value) {
      return {
        prefix: t('当前共有'),
        suffix: t('条风险单，请勾选目标风险单后进行智能分析，或查看历史分析报告'),
      };
    }
    if (props.total === 0) {
      return {
        prefix: t('共搜索到'),
        suffix: t('条风险单，建议修改筛选条件后重新搜索'),
      };
    }
    if (props.total >= ANALYZE_RISK_ID_LIMIT) {
      return {
        prefix: t('共搜索到'),
        suffix: t('条风险单，请勾选不超过 {limit} 条风险单后进行智能分析，或查看历史分析报告', {
          limit: ANALYZE_RISK_ID_LIMIT,
        }),
      };
    }
    return {
      prefix: t('共搜索到'),
      suffix: t('条风险单，请勾选目标风险单后进行智能分析，或查看历史分析报告'),
    };
  });

  const isAnalyzeEnabled = computed(() => (
    analyzeCount.value > 0 && analyzeCount.value <= ANALYZE_RISK_ID_LIMIT
  ));

  const analyzeTooltip = computed(() => {
    if (isAnalyzeEnabled.value) {
      return { disabled: true, content: '' };
    }
    if (analyzeCount.value === 0) {
      return { disabled: false, content: t('请至少选择 1 条风险单') };
    }
    if (analyzeCount.value > ANALYZE_RISK_ID_LIMIT) {
      return {
        disabled: false,
        content: t('当前最多支持分析100条数据'),
      };
    }
    return { disabled: true, content: '' };
  });

  const handleAnalyze = () => {
    if (aiCapabilityEnabled && isAnalyzeEnabled.value) {
      analyzeDialogRef.value?.show();
    }
  };


  // 获取ai报告详情
  const {
    run: getAiAnalyseReportDetail,
  } = useRequest(RiskManageService.getAiAnalyseReportDetail, {
    defaultValue: [],
    onSuccess(data) {
      showReportDrawer.value = true;
      itemInfo.value = JSON.stringify(data);
    },
  });
  const handleOpenReport = (item: HistoryReportItem) => {
    getAiAnalyseReportDetail({
      report_id: item.report_id ?? item.id,
    });
  };

  const handleViewRisks = () => {
    // TODO: 跳转到关联风险列表或弹窗
  };

  const handleRefreshList = () => {
    // 如果历史报告抽屉是打开的，刷新列表
    if (showHistoryDrawer.value && historyDrawerRef.value) {
      // 通过ref直接调用history-report-drawer组件的刷新方法
      historyDrawerRef.value?.listRef?.fetchData({
        keyword: undefined,
        title: undefined,
        analysis_scope: undefined,
        sort: ['-created_at'],
      });
    }
  };

  const handleUpdate = (val: string) => {
    itemInfo.value = val;
  };

  const handleAnalyzeStarted = (payload: AnalyzeStartPayload) => {
    showHistoryDrawer.value = true;
    nextTick(() => {
      historyDrawerRef.value?.beginAnalyzeWatch(payload);
    });
  };

  const handleAnalyzeFailed = (payload: { title: string; reportId?: string | number }) => {
    if (payload.reportId) {
      historyDrawerRef.value?.markAnalyzeFailed(payload.reportId);
    }
  };

  const handleAnalyzeFinished = (data: string) => {
    itemInfo.value = data;
    showReportDrawer.value = true;
  };

  const handleHistory = () => {
    if (aiCapabilityEnabled) {
      showHistoryDrawer.value = true;
    }
  };
  defineExpose<Exposes>({
    changeIsSearch() {
      // 保留对外接口，搜索状态由筛选条件自动计算
    },
  });
</script>

<style lang='postcss' scoped>
.ai-analyzes {
  position: relative;
  z-index: 1;
  width: 100%;
  min-width: 0;
  margin-top: var(--bk-theme-space-16);

  .tip-bar {
    display: flex;
    height: 32px;
    padding: 0;
    margin-bottom: var(--bk-theme-space-16);
    font-size: 12px;
    line-height: 32px;
    align-items: center;

    .info-fill {
      margin-right: var(--bk-theme-space-4);
      color: var(--bk-theme-text-weak);
    }

    .text {
      color: var(--bk-theme-text-default);
    }

    .highlight {
      margin: 0 var(--bk-theme-space-4);
      font-weight: bold;
      color: var(--bk-theme-text-default);
    }
  }

  .list-panel {
    width: 100%;
    min-width: 0;
    padding: var(--bk-theme-space-24);
    overflow: visible;
    box-sizing: border-box;
  }

  .action-toolbar {
    display: flex;
    margin-bottom: var(--bk-theme-space-16);
    align-items: center;
    justify-content: space-between;

    .action-left,
    .action-right {
      display: flex;
      align-items: center;
      gap: var(--bk-theme-space-8);
    }

    :deep(.add-icon) {
      margin-right: var(--bk-theme-space-4);
      font-size: 12px;
    }

    .analyze-btn-wrapper {
      display: inline-flex;

      &.is-analyze-disabled :deep(.analyze-btn) {
        color: var(--bk-theme-border-strong);
        pointer-events: none;
        cursor: not-allowed;
        background-color: var(--bk-theme-surface-default);
        border-color: var(--bk-theme-border-default);

        .ai-agent-ai {
          opacity: 50%;
        }

        &:hover,
        &:active {
          color: var(--bk-theme-border-strong);
          background-color: var(--bk-theme-surface-default);
          border-color: var(--bk-theme-border-default);
        }
      }
    }

    :deep(.analyze-btn) {
      .ai-agent-ai {
        margin-right: var(--bk-theme-space-4);
      }
    }

    :deep(.history-btn) {
      .ai-agent-history {
        margin-right: var(--bk-theme-space-4);
      }
    }
  }

  .list-content {
    width: 100%;
    min-width: 0;
    padding: 0;
    overflow: visible;

    :deep(.audit-tdesign-list) {
      width: 100%;
      max-width: 100%;
      min-width: 0;
    }

    :deep(.tdesign-list-pagination) {
      padding-right: 0;
      padding-left: 0;
    }
  }
}
</style>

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
  <bk-loading :loading="pageLoading">
    <div class="risk-manage-detail-wrap">
      <div class="left">
        <!-- {{ detailData }} -->
        <base-info
          :data="detailData"
          :risk-status-common="riskStatusCommon"
          :strategy-list="strategyList"
          @updated-data="handleUpdatedData" />
        <!-- 关联事件列表 / 事件调查报告 -->
        <bk-tab
          :key="detailData.has_report ? 'risk-detail-with-report' : 'risk-detail-link-only'"
          v-model:active="active"
          class="risk-detail-tab"
          :class="{ 'risk-detail-tab--hide-panel-header': !detailData.has_report }"
          type="card-grid">
          <bk-tab-panel
            v-for="item in visiblePanels"
            :key="item.name"
            :label="item.label"
            :name="item.name">
            <component
              :is="comMap[item.name]"
              ref="renderComRef"
              :data="detailData"
              :show-section-title="!detailData.has_report"
              :strategy-list="strategyList"
              @get-event-data="handleGetEventData"
              @updated-data="handleUpdatedData" />
          </bk-tab-panel>
        </bk-tab>
      </div>
      <risk-handle-dock
        v-if="route.name !== 'attentionManageDetail'"
        :current-stage-name="currentStageName"
        :default-expanded="shouldExpandHandleDock">
        <confirm-risk-handle
          v-if="showConfirmHandle"
          :key="`confirm-handle-${riskData.risk_id}`"
          :data="riskData"
          :risk-id="riskData.risk_id"
          @update="handleUpdate" />
        <risk-handle
          v-else-if="!!riskData.risk_id"
          :key="`risk-handle-${riskData.risk_id}`"
          :data="detailData"
          embedded
          :event-data-list="eventDataList"
          :risk-id="riskData.risk_id"
          @update="handleUpdate" />
      </risk-handle-dock>
    </div>
  </bk-loading>
  <teleport
    v-if="isHeaderSlotActive"
    to="#teleport-router-link">
    <bk-button
      :key="`risk-copy-link-${route.fullPath}`"
      v-bk-tooltips="t('复制链接')"
      text
      theme="primary"
      @click="handleCopyLink">
      <audit-icon
        style="font-size: 14px;"
        type="link" />
    </bk-button>
  </teleport>
  <teleport
    v-if="isHeaderSlotActive && canGenerateReport"
    to="#teleport-generate-report">
    <bk-button
      :key="`risk-generate-report-${route.fullPath}`"
      v-bk-tooltips="t('生成调查报告')"
      theme="primary"
      @click="handleGenerateReport">
      <audit-icon
        style="margin-right: 8px;font-size: 14px;"
        type="add" />
      {{ t('创建调查报告') }}
    </bk-button>
  </teleport>
  <edit-event-report
    v-model:isShowEditEventReport="isShowEditEventReport"
    :report-auto-render="detailData.report_auto_render"
    :report-enabled="detailData.report_enabled"
    :status="detailData.report?.status"
    :strategy-id="detailData.strategy_id"
    @update="handleUpdate" />
</template>

<script setup lang='ts'>
  import {
    computed,
    nextTick,
    onBeforeUnmount,
    onMounted,
    provide,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';
  import {
    useRoute,
    useRouter,
  } from 'vue-router';

  import RiskManageService from '@service/risk-manage';

  import RiskManageModel from '@model/risk/risk';
  import StrategyInfo from '@model/risk/strategy-info';

  import useRequest from '@hooks/use-request';
  import usePageHeaderSlot from '@hooks/use-page-header-slot';
  import useRouterBack from '@hooks/use-router-back';

  import {
    execCopy,
  } from '@utils/assist';

  import ConfirmRiskHandle from '@views/confirm-manage/components/confirm-risk-handle/index.vue';
  import { isPendingConfirmStatus } from '@views/risk-manage/constants';
  import {
    getRiskViewTypeByDetailRoute,
    useRiskListStrategyList,
  } from '@views/risk-manage/hooks/use-risk-list-strategy-list';
  import { shouldPollRiskDetail } from '@views/risk-manage/whitelist';

  import BaseInfo from './components/base-info.vue';
  import EditEventReport from './components/event-report/edit-event-report.vue';
  import EventReport from './components/event-report/index.vue';
  import LinkEvent from './components/link-event.vue';
  import RiskHandleDock from './components/risk-handle-dock.vue';
  import RiskHandle from './components/risk-handle/index.vue';

  const router = useRouter();
  const route = useRoute();
  const { t } = useI18n();
  const eventDataList = ref();
  const isShowEditEventReport = ref(false);
  const renderComRef = ref();
  const hasAutoOpenedReport = ref(false);
  const { isActive: isHeaderSlotActive, refresh: refreshHeaderSlot } = usePageHeaderSlot();

  const stageNameMap: Record<string, string> = {
    await_deal: t('人工处理'),
    processing: t('人工处理'),
    for_approve: t('执行处理套餐'),
    auto_process: t('执行处理套餐'),
    closed: t('风险单关闭'),
    new: t('风险单产生'),
    stand_by: t('风险创建中'),
    pending_confirm: t('风险确认'),
    await_confirm: t('风险确认'),
  };

  const comMap: Record<string, any> = {
    eventReport: EventReport,
    linkEvent: LinkEvent,
  };

  const panels = [
    { name: 'eventReport', label: t('事件调查报告') },
    { name: 'linkEvent', label: t('关联事件列表') },
  ];

  const active = ref<keyof typeof comMap>('eventReport');

  let timeout: undefined | number = undefined;
  let reportGeneratingTimer: undefined | number = undefined;
  let syncedActiveTabRiskId: string | undefined;

  const {
    strategyList,
    strategyLoading,
  } = useRiskListStrategyList(getRiskViewTypeByDetailRoute(String(route.name || '')));

  const {
    data: riskStatusCommon,
    loading: statusLoading,
  } = useRequest(RiskManageService.fetchRiskStatusCommon, {
    manual: true,
    defaultValue: [],
  });
  // 查询详情
  const {
    loading,
    data: riskData,
    run: fetchRiskList,
  } = useRequest(RiskManageService.fetchRiskById, {
    defaultValue: new RiskManageModel(),
    defaultParams: {
      id: route.params.riskId,
    },
    manual: true,
    onSuccess(data) {
      const riskIdKey = String(data.risk_id ?? route.params.riskId);
      if (syncedActiveTabRiskId !== riskIdKey) {
        syncedActiveTabRiskId = riskIdKey;
        nextTick(() => {
          active.value = data.has_report ? 'eventReport' : 'linkEvent';
        });
      }
      // 如果正在生成报告，启动快速轮询（每3秒）
      if (data.report_generating) {
        startReportGeneratingPolling();
      } else {
        stopReportGeneratingPolling();
        // 套餐审批/执行中，或最新加白节点 ITSM 仍待审批时轮询（冒险加白风险 status 不变也要拿关单与节点更新）
        if (shouldPollRiskDetail(data)) {
          startPolling();
        } else {
          clearTimeout(timeout);
        }
      }
    },
  });

  // 获取策略事件信息
  const {
    data: strategyInfoData,
  } = useRequest(RiskManageService.fetchRiskInfo, {
    defaultValue: new StrategyInfo(),
    defaultParams: {
      id: route.params.riskId,
    },
    manual: true,
  });

  const showConfirmHandle = computed(() => (
    route.name === 'riskManageDetail' && isPendingConfirmStatus(riskData.value.status)
  ));

  const currentStageName = computed(() => (
    showConfirmHandle.value
      ? t('风险确认')
      : (stageNameMap[riskData.value.status] || t('人工处理'))
  ));

  // 列表「处理」入口带 tab=handleRisk，进入详情时默认展开工单处理
  const shouldExpandHandleDock = computed(() => route.query.tab === 'handleRisk');

  // 仅首次进入详情展示全页 loading；这段时间子模块不再各自转圈，避免同时出现两个 loading
  const pageLoading = computed(() => (
    (!riskData.value.risk_id && loading.value)
    || strategyLoading.value
    || statusLoading.value
  ));
  provide('riskDetailPageLoading', pageLoading);

  const refreshLinkEventList = () => {
    nextTick(() => {
      const refs = renderComRef.value;
      const list = Array.isArray(refs) ? refs : [refs];
      list.forEach((item: any) => {
        item?.refreshLinkEvents?.();
      });
    });
  };

  const handleUpdate = () => {
    fetchRiskList({
      id: route.params.riskId,
    }).then(() => {
      // 添加事件 / 创建调查报告后同步刷新关联事件列表
      refreshLinkEventList();
    });
  };
  // 轮训查询详情（原有逻辑，60秒一次）
  const startPolling = () => {
    clearTimeout(timeout);
    timeout = setTimeout(() => {
      handleUpdate();
    }, 60 * 1000);
  };
  // 报告生成时的轮询（10秒一次）
  const startReportGeneratingPolling = () => {
    stopReportGeneratingPolling();
    const poll = () => {
      fetchRiskList({
        id: route.params.riskId,
      });
    };
    // 立即执行一次 +++
    poll();
    // 每5秒轮询一次
    reportGeneratingTimer = window.setInterval(poll, 5000);
  };
  // 停止报告生成轮询
  const stopReportGeneratingPolling = () => {
    if (reportGeneratingTimer !== undefined) {
      clearInterval(reportGeneratingTimer);
      reportGeneratingTimer = undefined;
    }
  };

  const handleCopyLink = () => {
    const route = window.location.href;
    execCopy(route, t('复制成功'));
  };

  const handleGenerateReport = () => {
    isShowEditEventReport.value = true;
  };

  const pickStrategyText = (...values: Array<string | null | undefined>) => (
    values.find(item => item !== undefined && item !== null && item !== '') || ''
  );

  // 合并数据（包含事件信息配置）
  const detailData = computed(() => {
    const risk = riskData.value;
    const strategyInfo = strategyInfoData.value;
    return {
      ...risk,
      ...strategyInfo,
      risk_level: pickStrategyText(strategyInfo?.risk_level, risk?.risk_level),
      risk_hazard: pickStrategyText(strategyInfo?.risk_hazard, risk?.risk_hazard),
      risk_guidance: pickStrategyText(strategyInfo?.risk_guidance, risk?.risk_guidance),
    };
  });

  // 无调查报告时仅挂载「关联事件列表」panel，并隐藏页签头（由内容区展示区块标题）
  const visiblePanels = computed(() => (
    detailData.value.has_report
      ? panels
      : panels.filter(item => item.name === 'linkEvent')
  ));

  watch(
    () => route.params.riskId,
    () => {
      syncedActiveTabRiskId = undefined;
    },
  );

  // 新建调查报告后自动切到报告 Tab；轮询刷新不打扰用户当前选中的 Tab
  watch(
    () => riskData.value.has_report,
    (hasReport, hadReport) => {
      if (hasReport && hadReport === false) {
        nextTick(() => {
          active.value = 'eventReport';
          // tab key 变化会重建子组件，稍后再拉一次关联事件，避免列表停在旧状态
          nextTick(() => {
            refreshLinkEventList();
          });
        });
      } else if (!hasReport && hadReport === true) {
        active.value = 'linkEvent';
        nextTick(() => {
          refreshLinkEventList();
        });
      }
    },
  );

  const canGenerateReport = computed(() => (
    !!detailData.value.permission?.edit_risk_v2
    && !detailData.value.has_report
  ));

  // 获取事件信息
  const handleGetEventData = (data: any) => {
    eventDataList.value = data;
  };
  // 更新
  const handleUpdatedData = () => {
    handleUpdate();
  };
  useRouterBack(() => {
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    const { tab, ...rest } = route.query;
    const listNameMap = {
      riskManageDetail: 'riskManageList',
      handleManageDetail: 'handleManageList',
      attentionManageDetail: 'attentionManageList',
      processedManageDetail: 'processedManageList',
      sceneRiskManageDetail: 'sceneRiskManageList',
      confirmManageDetail: 'confirmManageList',
    };
    router.push({
      name: listNameMap[route.name as keyof typeof listNameMap],
      query: rest,
    });
  });
  const tryOpenEditReport = () => {
    if (hasAutoOpenedReport.value) {
      return;
    }
    if (route.query.openEditReport !== 'true' || active.value !== 'eventReport') {
      return;
    }
    nextTick(() => {
      const refs = renderComRef.value;
      const reportRef = Array.isArray(refs)
        ? refs.find((item: any) => typeof item?.showReport === 'function')
        : refs;
      if (reportRef?.showReport) {
        reportRef.showReport();
        hasAutoOpenedReport.value = true;
      }
    });
  };

  watch(
    () => [detailData.value, active.value, route.query.openEditReport],
    (val) => {
      if (val[0]) {
        tryOpenEditReport();
      }
    },
    {
      immediate: true,
    },
  );
  watch(
    () => route.fullPath,
    () => {
      refreshHeaderSlot();
    },
  );

  onMounted(() => {
    nextTick(() => {
      if (route.query.openEditReport === 'false') {
        handleGenerateReport();
      }
    });
  });

  onBeforeUnmount(() => {
    if (timeout) {
      clearTimeout(timeout);
    }
    stopReportGeneratingPolling();
  });
</script>
<style scoped lang="postcss">
.risk-manage-detail-wrap {
  margin-bottom: var(--bk-theme-space-12);
  .left {
    width: 100%;
    padding-right: 0;

    .risk-detail-tab {
      margin-top: var(--bk-theme-space-16);
      overflow: visible;

      :deep(.bk-tab-header),
      :deep(.bk-tab-label),
      :deep(.bk-tab-header .bk-tab-header-item) {
        font-family: 'Microsoft YaHei', '微软雅黑', sans-serif;
        font-size: 14px;
        font-style: normal;
        font-weight: 400;
        line-height: 22px;
        letter-spacing: 0;
      }

      :deep(.bk-tab-content) {
        height: auto;
        min-height: 0;
        padding: 0;
        overflow: visible;
        border-radius: 0 var(--bk-theme-card-radius) var(--bk-theme-card-radius) var(--bk-theme-card-radius);
      }

      /* 无调查报告时隐藏 bk-tab-panel 页签头，避免与内容区「关联事件列表」标题重复 */
      &.risk-detail-tab--hide-panel-header {
        /* 与上方基本信息区间距 16px；内部顶距由 link-event .body padding-top 提供 */
        margin-top: var(--bk-theme-space-16);

        :deep(.bk-tab-header) {
          display: none;
        }

        :deep(.bk-tab-content) {
          padding: 0;
          border-radius: var(--bk-theme-card-radius);
        }
      }
    }
  }
}


</style>

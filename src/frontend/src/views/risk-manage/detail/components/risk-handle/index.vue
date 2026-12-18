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
    class="risk-manage-detail-handle-part"
    :class="{ 'is-embedded': embedded }">
    <div
      v-if="!embedded"
      class="title">
      {{ t('工单处理') }}
    </div>
    <!-- 操作按钮在面板内容区顶部靠左（标题栏下方、时间线上方），不是 dock 标题栏右上角 -->
    <div
      v-if="showHeaderActions"
      class="header">
      <div class="header-actions">
        <mark-misreport-btn
          v-if="showHeaderMisreportBtn"
          :data="data"
          :last-ticket-history="_.last(ticketHistory)"
          :user-info="userInfo"
          @update="handleUpdate" />
        <reopen-btn
          v-if="data.status==='closed' && data.risk_label ==='normal'"
          :data="data"
          :user-info="userInfo"
          @update="handleUpdate" />
        <span id="risk-manage-content-btn" />
        <risk-content-btn
          v-if="data.status==='closed'"
          ref="riskContentRef"
          :data="data"
          :user-info="userInfo"
          @update="handleUpdate" />
      </div>
    </div>
    <bk-timeline
      v-if="list && list.length"
      class="risk-handle-timeline"
      :list="list">
      <template #content="{tag}">
        <!-- {{ getIndexByTag(tag).action }} -->
        <component
          :is="getTimelineComponent(getIndexByTag(tag).action)"
          :data="getIndexByTag(tag)"
          :detail-data="data"
          :event-data-list="eventDataList"
          :itsm-status-data="itsmStatusData"
          :process-application-list="processApplicationList"
          :process-detail="processPackageIdToDetailMap"
          :risk-field-map="riskFieldMap"
          :risk-id="riskId"
          :status-data="statusData"
          :user-info="userInfo"
          v-bind="getTimelineContentProps(getIndexByTag(tag))"
          @edit="handleEditRiskExperience"
          @update="handleUpdate" />
      </template>
    </bk-timeline>
  </div>
</template>

<script setup lang='tsx'>
  import _ from 'lodash';
  import {
    computed,
    nextTick,
    onMounted,
    provide,
    ref,
    watch,
    withDefaults,
  } from 'vue';
  import {
    useI18n,
  } from 'vue-i18n';
  import { useRoute } from 'vue-router';

  import AccountManageService from '@service/account-manage';
  import ItsmManageService from '@service/itsm-manage';
  import ProcessApplicationManageService from '@service/process-application-manage';
  import RiskExperienceManage from '@service/risk-experience-manage';
  import RiskManageService from '@service/risk-manage';
  import SoapManageService from '@service/soap-manage';

  import AccountModel from '@model/account/account';
  import type RiskManageModel from '@model/risk/risk';

  import AuditUserDisplay from '@components/audit-user-display/index.vue';

  import dialogueIconUrl from '@images/dialogue.svg';

  import useRequest from '@hooks/use-request';
  import useUrlSearch from '@hooks/use-url-search';


  import AwaitDeal from './components/await-deal.vue';
  import WhitelistApply from './components/whitelist-apply.vue';
  import MarkMisreportBtn from './components/button/mark-misreport.vue';
  import ReopenBtn from './components/button/re-open.vue';
  import RiskContentBtn from './components/button/risk-content.vue';
  import CloseRisk from './components/closerisk.vue';
  import CustomProcess  from './components/custom-process.vue';
  import ForApprove from './components/for-approve.vue';
  import ConfirmDescription from './components/confirm-description.vue';
  import MisReport from './components/misreport.vue';
  import RiskExperience from './components/risk-experience.vue';
  import ReOpenMisReport from './components/reopen-misreport.vue';

  interface Emits{
    (e:'update'): void
  }
  interface Props{
    data: RiskManageModel,
    riskId: number,
    eventDataList: Record<string, any>[],
    embedded?: boolean,
  }
  const props = withDefaults(defineProps<Props>(), {
    embedded: false,
  });
  const emits = defineEmits<Emits>();

  const showHeaderMisreportBtn = computed(() => {
    // 已标记误报时展示「解除误报」
    if (props.data.risk_label === 'misreport') {
      return true;
    }
    // 单据关闭后不展示「标记误报」
    if (props.data.status === 'closed') {
      return false;
    }
    if (props.data.risk_label !== 'normal') {
      return false;
    }
    if (props.embedded && ['await_deal', 'processing'].includes(props.data.status)) {
      return false;
    }
    return true;
  });

  const showHeaderActions = computed(() => (
    showHeaderMisreportBtn.value
    || (props.data.status === 'closed' && props.data.risk_label === 'normal')
    || props.data.status === 'closed'
  ));

  const { getSearchParams, removeSearchParam } = useUrlSearch();
  const route = useRoute();
  const { t } = useI18n();
  const requestedMethod = ref(String(route.query.handleMethod || ''));
  provide('openHandleMethod', (method: string) => {
    requestedMethod.value = `${method}:${Date.now()}`;
  });
  const ticketHistory = ref([] as Record<string, any>[]);

  const rootRef = ref();
  const riskContentRef = ref<InstanceType<typeof RiskContentBtn> | null>(null);
  const needScrollToContent = ref(false);

  const historyActionMap: Record<string, {
    name: string,
    icon: string,
  }> = {
    await_deal: {
      name: t('人工处理'),
      icon: 'user',
    },
    NewRisk: {
      name: t('风险单产生'),
      icon: 'gaojingshijian',
    },
    MisReport: {
      name: t('标记误报'),
      icon: 'biaojiwubao',
    },
    WhitelistApply: {
      name: t('加入白名单'),
      icon: 'user',
    },
    ReOpenMisReport: {
      name: t('解除误报'),
      icon: 'jiechuwubao',
    },
    ForApprove: {
      name: t('执行处理套餐'),
      icon: 'taocanchulizhong',
    },
    CustomProcess: {
      name: t('人工处理'),
      icon: 'user',
    },
    OperateFailed: {
      name: t('自动处理失败'),
      icon: 'alert',
    },
    AutoProcess: {
      name: t('执行处理套餐'),
      icon: 'taocanchulizhong',
    },
    CloseRisk: {
      name: t('风险单关闭'),
      icon: 'jieshu',
    },
    ReOpen: {
      name: t('重开单据'),
      icon: 'reopen',
    },
    RiskExperience: {
      name: t('风险总结'),
      icon: 'dialogue',
    },
    ConfirmRisk: {
      name: t('风险确认'),
      icon: 'user',
    },
    ConfirmAsMisreport: {
      name: t('标记误报'),
      icon: 'biaojiwubao',
    },
    ConfirmAsMisReport: {
      name: t('标记误报'),
      icon: 'biaojiwubao',
    },
    TransOperator: {
      name: t('转单'),
      icon: 'user',
    },
  };
  const getActionMeta = (action: string) => historyActionMap[action] || {
    name: action,
    icon: 'user',
  };
  const comMap = {
    ReOpenMisReport,
    MisReport,
    ForApprove,
    CloseRisk,
    OperateFailed: CloseRisk,
    CustomProcess,
    ReOpen: ReOpenMisReport,
    AutoProcess: ForApprove,
    NewRisk: 'div',
    ConfirmRisk: ConfirmDescription,
    ConfirmAsMisreport: MisReport,
    ConfirmAsMisReport: MisReport,
    TransOperator: CustomProcess,
    await_deal: AwaitDeal,
    WhitelistApply,
    RiskExperience,
  };
  const processPackageIdToDetailMap = ref<Record<string, any>>({});
  let isInit = false;
  let renderedTimelineKey = '';
  let timelineBuildSeq = 0;
  /** 同一笔加白只锚点一次，避免详情轮询反复抢滚动 */
  let anchoredWhitelistKey = '';
  const list = ref<Record<string, any>[]>([]);
  const riskFieldMap = ref<Record<string, string>>({});

  // 自动处理节点 - 获取单据状态枚举值
  const {
    data: statusData,
  } = useRequest(SoapManageService.fetchStatusCommon, {
    manual: true,
    defaultValue: [],
  });

  // 审批节点=状态
  const {
    data: itsmStatusData,
  } = useRequest(ItsmManageService.fetchStatusCommon, {
    manual: true,
    defaultValue: [],
  });
  // 获取处理套餐列表
  const {
    data: processApplicationList,
    run: fetchApplicationsAll,
  } = useRequest(ProcessApplicationManageService.fetchApplicationsAll, {
    defaultValue: [],
    defaultParams: {
      scene_id: props.data.scene_id,
      include_builtin: false,
    },
    // manual: true,
    onSuccess() {
      // 查询所有套餐详情参数
      handleFetchParamsDetail();
    },
  });
  //  获取风险可用字段
  useRequest(RiskManageService.fetchFields, {
    defaultValue: [],
    manual: true,
    onSuccess(data) {
      riskFieldMap.value = data.reduce((res, item) => {
        res[item.id] = item.name;
        return res;
      }, {} as Record<string, string>);
    },
  });
  // 获取处理套餐详情
  const {
    run: fetchDetail,
  } = useRequest(SoapManageService.fetchDetail, {
    defaultValue: {},
  });
  // 获取userinfo
  const {
    data: userInfo,
  } = useRequest(AccountManageService.fetchUserInfo, {
    defaultValue: new AccountModel(),
    manual: true,
  });

  const {
    run: fetchExperience,
    data: experienceData,
  } = useRequest(RiskExperienceManage.fetchExperience, {
    defaultValue: [],
  });

  const handleEditRiskExperience = () => {
    riskContentRef.value?.handleEditExperience();
  };

  const isOwnRiskExperience = (item: Record<string, any>) => (
    item?.action === 'RiskExperience'
    && item.experience?.created_by === userInfo.value.username
  );

  const compareExperienceByTime = (
    a: { created_at: string },
    b: { created_at: string },
  ) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime();

  const appendRiskExperienceTimeline = () => {
    const experiences = [...(experienceData.value || [])].sort(compareExperienceByTime);
    experiences.forEach((exp) => {
      const action = 'RiskExperience';
      list.value.unshift({
        nodeType: 'vnode',
        tag: renderTimelineTag(
          action,
          `exp-${exp.id}`,
          historyActionMap[action].name,
          exp.created_at,
        ),
        content: '<template/>',
        icon: () => renderTimelineIcon(action),
      });
      ticketHistory.value.unshift({
        action: 'RiskExperience',
        time: exp.created_at,
        experience: exp,
      });
    });
  };

  const handleUpdate = () => {
    isInit = false;
    emits('update');
  };

  const getTimelineContentProps = (item: Record<string, any>) => {
    if (item?.action === 'RiskExperience') {
      return {
        showEditBtn: isOwnRiskExperience(item),
      };
    }
    if (item?.action === 'await_deal') {
      return {
        requestedMethod: requestedMethod.value,
      };
    }
    return {};
  };

  const renderTimelineIcon = (action: string, active = false) => (
    <span
      class="risk-handle-timeline-icon"
      style={{
        background: active ? '#E1ECFF' : '#F0F1F5',
        color: active ? '#3A84FF' : '#989CA7',
      }}>
      {action === 'RiskExperience' ? (
        <img
          alt=""
          class="risk-handle-timeline-dialogue-icon"
          src={dialogueIconUrl} />
      ) : (
        <audit-icon type={ getActionMeta(action).icon } />
      )}
    </span>
  );

  const renderTimelineTag = (action: string, index: number | string, title: string, time: string, user?: string) => (
    <p class={`risk-handle-timeline-tag ${action}-${index}`}>
      <span class="risk-handle-timeline-tag__title">
        {user && <><AuditUserDisplay userId={user} />{' '}</>}{title}
      </span>
      <span class="risk-handle-timeline-tag__time">{time}</span>
    </p>
  );

  const getTimelineTitle = (item: Record<string, any>) => getActionMeta(item.action).name || item.action;

  const getTimelineComponent = (action: string) => (
    comMap[action as keyof typeof comMap] || 'div'
  );

  const getIndexByTag = (tag: unknown) => {
    const index = list.value.findIndex(item => item.tag === tag);
    return ticketHistory.value[index];
  };
  // 查询所有套餐详情参数
  const handleFetchParamsDetail = () => {
    if (!isInit) return;
    const paIds = [] as string[];
    ticketHistory.value.forEach((item) => {
      if (item.action === 'CustomProcess') {
        if (item.pa_id && !paIds.includes(item.pa_id)) {
          paIds.push(item.pa_id);
        }
      }
    });
    paIds.forEach((id) => {
      const sopsTemplateId = processApplicationList.value
        .find(item => item.id === id)?.sops_template_id;
      if (sopsTemplateId) {
        fetchDetail({
          id: sopsTemplateId,
        }).then((data) => {
          if (!data) return;
          processPackageIdToDetailMap.value[id] = data;
        });
      }
    });
  };
  onMounted(() => {
    const params = getSearchParams();
    if (params.scrollToContent) {
      needScrollToContent.value = true;
    }
  });

  /** 在工单 dock 内把最新「加入白名单」节点滚到可视区域顶部（不改变时间线顺序） */
  const scrollWhitelistNodeIntoDockTop = () => {
    const root = rootRef.value as HTMLElement | undefined;
    const dockBody = root?.closest?.('.risk-handle-dock__body') as HTMLElement | null;
    // 翻转后 DOM 中第一个 WhitelistApply tag 即最新加白节点
    const tag = root?.querySelector('.risk-handle-timeline-tag[class*="WhitelistApply-"]') as HTMLElement | null;
    if (!dockBody || !tag) {
      return;
    }
    const item = tag.closest('.bk-timeline-dot') as HTMLElement | null;
    if (!item) {
      return;
    }
    const bodyRect = dockBody.getBoundingClientRect();
    const itemRect = item.getBoundingClientRect();
    dockBody.scrollTop += itemRect.top - bodyRect.top;
  };

  // 详情轮询会整体替换 data，签名不变时不重建，避免清空人工处理表单中的输入
  const getTimelineKey = (data: RiskManageModel) => `${data.status}|${JSON.stringify(data.ticket_history)}`;

  watch(() => props.data, (data) => {
    const timelineKey = data?.ticket_history ? getTimelineKey(data) : '';
    if (data && data.ticket_history && (!isInit || timelineKey !== renderedTimelineKey)) {
      isInit = false;
      renderedTimelineKey = timelineKey;
      timelineBuildSeq += 1;
      const buildSeq = timelineBuildSeq;
      list.value = [];
      ticketHistory.value = [];
      data.ticket_history.forEach((item, index) => {
        const listParam = {
          nodeType: 'vnode',
          tag: renderTimelineTag(
            item.action,
            index,
            getTimelineTitle(item),
            item.time,
            ['MisReport', 'ReOpenMisReport', 'ConfirmAsMisreport', 'ConfirmAsMisReport'].includes(item.action)
              ? item.operator : undefined,
          ),
          content: '<template/>',
          icon: () => renderTimelineIcon(item.action),
        };
        if (!['ForApprove', 'AutoProcess'].includes(item.action)) {
          list.value.push(listParam);
          ticketHistory.value.push(item);
        } else {
          // 不合并的情况
          if ((item.action === 'ForApprove' && data.ticket_history[index + 1]?.action !== 'AutoProcess')
            || (item.action === 'AutoProcess' && data.ticket_history[index - 1]?.action !== 'ForApprove')) {
            list.value.push(listParam);
            ticketHistory.value.push(item);
          } else if (item.action === 'AutoProcess' && data.ticket_history[index - 1]?.action === 'ForApprove') {
            // 合并
            const lastForApproveItem = data.ticket_history[index - 1];
            if (lastForApproveItem) {
              list.value.push(listParam);
              ticketHistory.value.push({
                ...item,
                forApproveItem: lastForApproveItem,
              });
            }
          }
        }
      });
      // await_deal和processing的情况多渲染一个表单
      const latestWhitelist = [...data.ticket_history].reverse()
        .find(item => item.action === 'WhitelistApply');
      const whitelistStatus = latestWhitelist?.whitelist?.itsm_status
        || latestWhitelist?.whitelist?.itsm_status_display
        || latestWhitelist?.whitelist?.apply_status
        || latestWhitelist?.whitelist?.status
        || '';
      const whitelistRejected = ['rejected', '已驳回'].includes(String(whitelistStatus));
      if (!route.query.handleMethod && whitelistRejected && data.status === 'await_deal') {
        requestedMethod.value = 'whitelist';
      }
      const showHandleForm = ['await_deal', 'processing'].includes(data.status)
        || (data.status === 'closed' && data.risk_label === 'normal');
      // 时间线顺序不变（人工处理仍在上）；最新为未驳回加白时，进入后锚点滚到「加入白名单」节点
      const latestHistoryAction = data.ticket_history[data.ticket_history.length - 1]?.action;
      const shouldAnchorWhitelist = latestHistoryAction === 'WhitelistApply' && !whitelistRejected;
      if (showHandleForm) {
        const item = Object.assign({}, data.ticket_history[data.ticket_history.length - 1]);
        item.action = 'await_deal'; // 使用await_deal组件来处理两种状态
        list.value.push({
          nodeType: 'vnode',
          tag: renderTimelineTag(
            item.action,
            data.ticket_history.length,
            historyActionMap[item.action]?.name || getActionMeta(item.action).name || item.action,
            item.time,
          ),
          content: '<template/>',
          icon: () => renderTimelineIcon(item.action, true),
        });
        ticketHistory.value.push(item);
      }
      // 翻转列表
      list.value.reverse();
      ticketHistory.value.reverse();

      fetchExperience({
        risk_id: data.risk_id,
      }).then(() => {
        if (buildSeq !== timelineBuildSeq) return;
        appendRiskExperienceTimeline();
        isInit = true;

        if (ticketHistory.value.length > 0) {
          handleFetchParamsDetail();
        }
        nextTick(() => {
          const el =  document.getElementById('risk-manage-content-btn');
          if (el && needScrollToContent.value) {
            el.scrollIntoView();
            needScrollToContent.value = false;
            removeSearchParam('scrollToContent');
          }
          if (shouldAnchorWhitelist) {
            const whitelistAnchorId = [
              data.risk_id,
              latestWhitelist?.time || '',
              latestWhitelist?.whitelist?.id
                || latestWhitelist?.whitelist?.whitelist_id
                || latestWhitelist?.whitelist?.itsm_sn
                || '',
            ].join('|');
            if (anchoredWhitelistKey !== whitelistAnchorId) {
              anchoredWhitelistKey = whitelistAnchorId;
              scrollWhitelistNodeIntoDockTop();
            }
          } else {
            anchoredWhitelistKey = '';
          }
        });
      });
    }
    if (data.scene_id) {
      fetchApplicationsAll({
        scene_id: data.scene_id,
        include_builtin: false,
      });
    }
  }, {
    immediate: true,
    deep: true,
  });
</script>
<style scoped lang="postcss">
.risk-manage-detail-handle-part {
  padding: 0 var(--bk-theme-space-12) var(--bk-theme-space-12);

  &.is-embedded {
    padding: 0;

    .risk-handle-timeline {
      padding-left: 0;
    }
  }

  .title {
    margin-bottom: var(--bk-theme-space-16);
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    color: var(--bk-theme-text-strong);
  }

  .header {
    display: flex;
    padding-bottom: var(--bk-theme-space-12);
    justify-content: space-between;
    align-items: center;
  }

  .header-actions {
    display: flex;
    gap: var(--bk-theme-space-16);
    align-items: center;
  }
}

.risk-handle-timeline {
  --timeline-icon-size: 26px;
  --timeline-icon-gap: 12px;

  width: 100%;
  margin-top: 0;

  :deep(.bk-timeline) {
    margin-top: 0;
  }

  :deep(.bk-timeline-dot) {
    position: relative;
    display: grid;
    grid-template-columns: var(--timeline-icon-size) minmax(0, 1fr);
    grid-template-rows: auto auto;
    column-gap: var(--timeline-icon-gap);
    padding: 0 0 var(--bk-theme-space-24) !important;
    margin-top: 0 !important;
    overflow: visible;
    font-size: 12px;
    border-left: none !important;

    &::before {
      display: none !important;
    }

    &:not(:last-child)::after {
      position: absolute;
      top: var(--timeline-icon-size);
      bottom: 0;
      left: calc(var(--timeline-icon-size) / 2 - .5px);
      width: 1px;
      background: var(--bk-theme-border-default);
      content: '';
    }

    &:last-child {
      padding-bottom: 0 !important;
    }
  }

  :deep(.bk-timeline-item-custom-icon) {
    margin-top: 0 !important;
  }

  :deep(.bk-timeline-icon) {
    position: relative !important;
    top: auto !important;
    left: auto !important;
    z-index: 1;
    display: flex;
    width: var(--timeline-icon-size) !important;
    height: var(--timeline-icon-size) !important;
    background: transparent !important;
    border: none !important;
    grid-column: 1;
    grid-row: 1;
    align-self: start;
    align-items: center;
    justify-content: center;

    .bk-timeline-icon-inner {
      display: flex;
      width: var(--timeline-icon-size);
      height: var(--timeline-icon-size);
      align-items: center;
      justify-content: center;
      transform: none !important;
    }
  }

  :deep(.bk-timeline-section) {
    position: static !important;
    top: auto !important;
    display: contents !important;
  }

  :deep(.bk-timeline-title) {
    display: block;
    grid-column: 2;
    grid-row: 1;
    align-self: start;
    padding-bottom: var(--bk-theme-space-12);
    margin-top: 0;
    font-size: 12px;
    line-height: 20px;
    color: inherit;
    cursor: default;
  }

  :deep(.bk-timeline-dot:has(.bk-timeline-content:empty) .bk-timeline-title) {
    padding-bottom: 0;
  }

  :deep(.bk-timeline-content) {
    position: relative;
    z-index: 1;
    width: 100%;
    max-width: none !important;
    font-size: 12px;
    color: inherit;
    word-break: normal;
    grid-column: 2;
    grid-row: 2;

    &:empty {
      display: none;
    }
  }

  :deep(.risk-handle-timeline-tag) {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-4);
    margin: 0;
  }

  :deep(.risk-handle-timeline-tag__title) {
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    color: var(--bk-theme-text-strong);
  }

  :deep(.risk-handle-timeline-tag__time) {
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-weak);
  }

  :deep(.risk-handle-timeline-icon) {
    display: inline-flex;
    width: var(--timeline-icon-size);
    height: var(--timeline-icon-size);
    border-radius: 50%;
    align-items: center;
    justify-content: center;

    .audit-icon {
      font-size: 16px;
      line-height: 1;
    }

    .risk-handle-timeline-dialogue-icon {
      display: block;
      width: 12px;
      height: 12px;
      object-fit: contain;
    }
  }

  :deep(.bk-timeline-content .reopen-mis-report-wrap),
  :deep(.bk-timeline-content .approve-wrap),
  :deep(.bk-timeline-content .risk-experience-wrap) {
    padding: 0;
    font-size: 12px;
    color: var(--bk-theme-text-default);
    background: transparent;
    border: none;
    border-radius: 0;
    box-shadow: none;
  }

  :deep(.bk-timeline-content .approve-wrap > .mis-content),
  :deep(.bk-timeline-content .reopen-mis-report-wrap > .mis-content),
  :deep(.bk-timeline-content .risk-experience-wrap > .mis-content) {
    display: grid;
    grid-template-columns: max-content auto minmax(0, 1fr);
    row-gap: var(--bk-theme-space-8);
    align-items: start;
    padding: var(--bk-theme-space-12) var(--bk-theme-space-8) var(--bk-theme-space-12) var(--bk-theme-space-12);
    margin-top: var(--bk-theme-space-8);
    background: var(--bk-theme-surface-subtle);
    border-radius: var(--bk-theme-tag-radius);

    .render-info-item {
      display: contents;
    }

    .render-info-item .info-label {
      width: auto !important;
      max-width: none !important;
      min-width: 0 !important;
      line-height: 20px;
      text-align: right;
      flex: none !important;
    }

    .render-info-item .info-colon {
      line-height: 20px;
    }

    .render-info-item .info-value {
      padding-left: var(--bk-theme-space-4);
      line-height: 20px;
    }
  }

  :deep(.bk-timeline-content .reopen-mis-report-wrap > .mis-title),
  :deep(.bk-timeline-content .approve-wrap > .mis-title) {
    padding: 0;
  }
}

</style>

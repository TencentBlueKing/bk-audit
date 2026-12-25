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
  <div class="tool-content-root">
  <div
    id="scroll-dialog-content"
    :style="contentStyle">
    <template
      v-if="toolDetails?.tool_type === 'data_search' || toolDetails?.tool_type === 'api'">
      <div class="tool-query-card">
        <div class="top-search">
          <div class="top-search-title">
            {{ t(usage.conditionTitle) }}
          </div>
          <div
            v-if="!showQueryInput"
            class="query-condition-empty">
            该工具没有查询条件
          </div>
          <bk-form
            v-else
            ref="formRef"
            class="example"
            form-type="vertical"
            :model="searchFormData"
            :rules="rules">
            <div class="formref-item">
              <bk-form-item
                v-for="(item, index) in localSearchList"
                v-show="item?.is_show !== false"
                :key="index"
                class="formref-item-item"
                :property="item?.raw_name"
                :required="isParamRequired(item?.required) && item?.is_show !== false">
                <template #label>
                  <span
                    v-bk-tooltips="{
                      disabled: !item?.description && !item?.raw_name.replace(/(body|path|query)$/, ''),
                      content: item?.description || item?.raw_name.replace(/(body|path|query)$/, ''),
                    }">
                    {{ formItemLabel(item) }}
                  </span>
                </template>
                <tool-form-item
                  ref="formItemRef"
                  :data-config="item"
                  input-placeholder="请输入"
                  :locked="analysisLocked"
                  :peers="localSearchList"
                  :tool-uid="uid"
                  @change="(val:any) => handleFormItemChange(val, item)" />
              </bk-form-item>
            </div>
          </bk-form>
          <div v-if="source === ''">
            <span
              class="query-action-wrap"
              :class="{ 'is-busy': analysisLocked }">
              <bk-button
                class="query-action-btn"
                :class="{ 'is-busy': analysisLocked }"
                :loading="analysisLocked"
                theme="primary"
                @click.stop="submit">
                {{ usage.actionText }}
              </bk-button>
            </span>
            <bk-button
              :disabled="analysisLocked"
              @click.stop="handleReset" style="margin-right: var(--bk-theme-space-8)">
              重置
            </bk-button>
          </div>
        </div>
        <div class="top-search result-card">
          <div class="top-search-title result-title">
            <span>{{ t(usage.resultTitle) }}</span>
            <bk-button
              v-if="toolDetails?.tool_type === 'api'"
              class="history-entry"
              text
              theme="primary"
              @click="onHistoryClick">
              <svg
                aria-hidden="true"
                class="history-entry-icon"
                fill="none"
                height="12"
                viewBox="0 0 14 12"
                width="14">
                <path
                  clip-rule="evenodd"
                  :d="historyIconPath"
                  fill="currentColor"
                  fill-rule="evenodd" />
              </svg>
              历史记录
            </bk-button>
          </div>
          <bk-alert
            v-if="isApiTool && analysisPhase === 'success' && usageScene !== 'data_query'"
            class="analysis-done-alert"
            theme="success">
            <template #icon>
              <audit-icon
                class="analysis-done-icon"
                type="tishi-2" />
            </template>
            <template #title>
              <span>已完成{{ usage.actionText }}，耗时 {{ elapsedText }}</span>
              <bk-button
                v-if="activeExecutionId && usageScene !== 'data_query'"
                class="phase-link"
                text
                theme="primary"
                @click="openCurrentDetail">
                查看任务详情
              </bk-button>
            </template>
          </bk-alert>
          <div
            v-if="isApiTool && analysisPhase === 'success' && showSettledEmpty"
            class="result-phase is-empty">
            <img
              alt=""
              class="phase-empty-image"
              src="/images/not-data.png">
            <div class="phase-empty-title">暂无{{ usage.resultTitle }}</div>
            <div class="phase-empty-desc">填写{{ usage.conditionTitle }}并点击「{{ usage.actionText }}」后在此查看结果</div>
          </div>
          <div
            v-else-if="isApiTool && analysisPhase !== 'success'"
            class="result-phase"
            :class="{ 'is-empty': analysisPhase === 'idle' && !entryQuerying }">
            <template v-if="analysisPhase === 'idle' && !entryQuerying">
              <img
                alt=""
                class="phase-empty-image"
                src="/images/not-data.png">
              <div class="phase-empty-title">暂无{{ usage.resultTitle }}</div>
              <div class="phase-empty-desc">填写{{ usage.conditionTitle }}并点击「{{ usage.actionText }}」后在此查看结果</div>
            </template>
            <template v-else-if="analysisPhase === 'processing' || entryQuerying">
              <audit-icon
                class="phase-spinner"
                type="loading" />
              <div class="phase-title">{{ usage.actionText }}中...</div>
              <div class="phase-desc">{{ usage.actionText }}完成后自动显示结果</div>
              <div class="phase-meta">
                <span class="phase-time">已耗时 <b>{{ elapsedText || '--' }}</b></span>
                <bk-button
                  v-if="activeExecutionId && usageScene !== 'data_query'"
                  class="phase-link"
                  text
                  theme="primary"
                  @click="openCurrentDetail">
                  查看任务详情
                </bk-button>
              </div>
            </template>
            <template v-else>
              <div class="phase-fail-mark">
                <audit-icon type="delete-fill" />
              </div>
              <div class="phase-title">{{ failureTitle }}</div>
              <div class="phase-desc is-fail">
                <span>{{ analysisReason }}</span>
                <span
                  v-if="sceneManagers.length"
                  class="scene-admin-list">
                  <img
                    alt=""
                    class="admin-qw-icon"
                    :src="qwIcon">
                  <span class="admin-name">
                    <span
                      v-for="(user, userIndex) in visibleSceneManagers"
                      :key="user"
                      class="admin-name-item"
                      @click="handleOpenUserWx(user)">
                      {{ user }}<template v-if="userIndex !== visibleSceneManagers.length - 1">、</template>
                    </span>
                  </span>
                  <span
                    v-if="sceneManagers.length > 3"
                    v-bk-tooltips="{
                      content: sceneManagers.slice(3).join('、'),
                      placement: 'top',
                    }"
                    class="admin-more">
                    +{{ sceneManagers.length - 3 }}
                  </span>
                </span>
              </div>
              <div class="phase-meta">
                <span class="phase-time">耗时 <b>{{ elapsedText }}</b></span>
                <bk-button
                  v-if="activeExecutionId && usageScene !== 'data_query'"
                  class="phase-link"
                  text
                  theme="primary"
                  @click="openCurrentDetail">
                  查看任务详情
                </bk-button>
              </div>
            </template>
          </div>
          <div
            v-show="showResultArea"
            class="top-search-result">
            <bk-loading :loading="isLoading && !resultLocked">
              <!-- sql工具 -->
              <data-search-result
                v-if="toolDetails?.tool_type === 'data_search'"
                ref="dataSearchResultRef"
                :get-tool-name-and-type="getToolNameAndType"
                :max-height="maxHeight"
                remote-pagination
                :risk-tool-params="riskToolParams"
                :search-list="localSearchList"
                :tool-details="toolDetails"
                :uid="uid"
                @handle-field-down-click="handleFieldDownClick" />

              <!-- api工具 -->
              <api-search-result
                v-show="showApiResult && resultHasFields"
                ref="apiSearchResultRef"
                :get-tool-name-and-type="getToolNameAndType"
                :has-result-files="resultFiles.length > 0"
                hide-status
                :max-height="maxHeight"
                :risk-tool-params="riskToolParams"
                :search-list="localSearchList"
                :tool-details="toolDetails"
                :uid="uid"
                @display-change="resultHasFields = $event"
                @executed="onToolExecuted"
                @handle-field-down-click="handleFieldDownClick" />
            </bk-loading>
            <file-result-list
              v-if="toolDetails?.tool_type === 'api'"
              :files="resultFiles"
              :title="resultFiles.length ? '结果文件' : ''"
              @preview="openReport" />
          </div>
        </div>
      </div>
    </template>

    <!-- bkVision工具 -->
    <bk-vision-result
      v-if="toolDetails?.tool_type === 'bk_vision'"
      ref="bkVisionResultRef"
      :drill-down-item-config="drillDownItemConfig"
      :drill-down-item-row-data="drillDownItemRowData"
      :is-drill-down-open="isDrillDownOpen"
      :risk-tool-params="riskToolParams"
      :search-list="localSearchList"
      :tool-details="toolDetails"
      :uid="uid"
      @executed="emit('query')" />
  </div>
  <history-drawer
    audience="plaza"
    :error="historyError"
    :is-show="historyShow"
    :loading="historyLoading"
    :fetch-page="fetchHistoryPage"
    :records="historyRecords"
    :refill-locked="analysisLocked || entryQuerying"
    :scene="usageScene || 'data_query'"
    :business-labels="businessLabels"
    :show-detail="usageScene !== 'data_query'"
    @detail="openHistoryDetail"
    @refill="refillHistory"
    @retry="loadHistory"
    @update:is-show="onHistoryShowChange" />
  <task-detail-drawer
    audience="plaza"
    :error="detailError"
    :is-show="detailShow"
    :loading="detailLoading"
    :record="activeRecord"
    :scene="usageScene || 'data_query'"
    :show-mask="!historyShow"
    :business-labels="businessLabels"
    @preview="openReport"
    @update:is-show="onDetailShowChange" />
  <report-preview-drawer
    :file="previewFile"
    :is-show="reportShow"
    :show-mask="!historyShow && !detailShow"
    @update:is-show="reportShow = $event" />
  </div>
</template>

<script setup lang="ts">
  import _ from 'lodash';
  import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import ToolDetailModel from '@model/tool/tool-detail';

  import SceneManageService from '@service/scene-manage';
  import ToolManageService from '@service/tool-manage';

  import useRequest from '@hooks/use-request';

  import { executionListOrigin, publishExecutionDetail, subscribeExecutionDetail } from '@views/tools/api-tool/execution-sync';

  import FileResultList from '@views/tools/api-tool/components/file-result-list.vue';
  import HistoryDrawer from '@views/tools/api-tool/components/history-drawer.vue';
  import type { HistoryRecord } from '@views/tools/api-tool/components/history-drawer.vue';
  import ReportPreviewDrawer from '@views/tools/api-tool/components/report-preview-drawer.vue';
  import TaskDetailDrawer from '@views/tools/api-tool/components/task-detail-drawer.vue';

  import qwIcon from '@/images/qw.svg';

  import { getSceneSystemParams } from '@utils/assist/scene-system-params';

  import { attachmentsToFiles, isRunningStatus, keepKnownTimes, mapExecution, mapStatus, resolveToolElapsed } from '@views/tools/api-tool/execution-map';
  import { collectGameBusinessFields, createGameBusinessLabelCache } from '@views/tools/api-tool/game-business-label';
  import { clearDownstream } from '@views/tools/api-tool/selector-link';
  import { extractResultFiles, readUsageScene, type ResultFile, unpackInputVariables, usageCopy } from '@views/tools/api-tool/ui-extension';

  import ApiSearchResult from './dialog/api-search-result.vue';
  import BkVisionResult from './dialog/bk-vision-result.vue';
  import DataSearchResult from './dialog/data-search-result.vue';

  import ToolFormItem from '@/views/tools/tools-square/components/tool-form-item.vue';
  import { restoreSearchDefaults } from '@/views/tools/tools-square/utils/search-item-default';
  import { hasVisibleSearchParams, isParamRequired, isSearchFieldValueFilled, shouldAutoExecuteToolOnLoad } from '@/views/tools/tools-square/utils/tool-url-params';
  import { formatTimeRangeFieldLabel, isTimeRangeCategory } from '@/views/tools/tools-square/utils/time-range-value';

  interface SearchItem {
    value: any;
    default_value?: unknown;
    raw_name: string;
    required: boolean;
    description: string;
    display_name: string;
    field_category: string;
    choices: Array<{
      key: string;
      name: string;
    }>;
    disabled: boolean;
    is_show?: boolean;
    split_config?: {
      start_field?: string;
      end_field?: string;
    };
  }

  const formItemLabel = (item?: SearchItem) => {
    if (isTimeRangeCategory(item?.field_category)) {
      return formatTimeRangeFieldLabel(item)
        || item?.display_name
        || String(item?.raw_name || '').replace(/(body|path|query)$/, '');
    }
    return item?.display_name || String(item?.raw_name || '').replace(/(body|path|query)$/, '');
  };

  interface DrillDownItemConfig {
    source_field: string;
    target_value_type: string;
    target_value: string;
    target_field_type?: string;
  }

  interface Props {
    toolDetails: ToolDetailModel | null;
    uid: string;
    source?: string;
    searchList: SearchItem[];
    riskToolParams?: Record<string, any>;
    isDrillDownOpen?: boolean;
    drillDownItemConfig?: DrillDownItemConfig[];
    drillDownItemRowData?: Record<string, any>;
    /** 弹窗打开且参数已齐时自动执行。工具广场进入不自动执行。 */
    autoExecuteOnEnter?: boolean;
    maxHeight?: string;
    contentStyle?: Record<string, string>;
    getToolNameAndType: (uid: string) => { name: string; type: string };
  }

  interface Emits {
    (e: 'openFieldDown', drillDownItem: any, drillDownItemRowData: Record<string, any>, activeUid?: string): void;
    (e: 'update:searchList', val: SearchItem[]): void;
    (e: 'query'): void;
  }

  interface Exposes {
    submit: () => void;
    handleReset: () => void;
    setFormItemData: (list: SearchItem[]) => void;
    clearValidate: () => void;
    executeBkVision: () => void;
    resetApiGroupData: () => void;
    armAutoQuery: () => void;
    isLoading: boolean;
  }

  const props = withDefaults(defineProps<Props>(), {
    source: '',
    isDrillDownOpen: false,
    drillDownItemConfig: () => [],
    drillDownItemRowData: () => ({}),
    autoExecuteOnEnter: false,
    maxHeight: '600px',
    contentStyle: () => ({}),
    riskToolParams: undefined,
  });

  const emit = defineEmits<Emits>();
  const { t } = useI18n();

  const usageScene = computed(() => (
    props.toolDetails?.tool_type === 'api'
      ? readUsageScene(props.toolDetails?.config, props.toolDetails?.display_purpose)
      : ''
  ));
  const usage = computed(() => (
    props.toolDetails?.tool_type === 'api'
      ? usageCopy(usageScene.value)
      : usageCopy('')
  ));
  const isApiTool = computed(() => props.toolDetails?.tool_type === 'api');
  const isAsyncTool = computed(() => props.toolDetails?.config?.output_config?.response_mode === 'async');
  const historyIconPath = 'M7.83455 0C11.2342 0 14 2.6916 14 6C14 9.3084 11.2342 12'
    + ' 7.83455 12V11.04C10.6901 11.04 13.0135 8.7792 13.0135 6C13.0135 3.2208'
    + ' 10.6901 0.96 7.83455 0.96C5.06232 0.96 2.79813 3.09264 2.66816 5.76H4.43912'
    + 'L2.21956 8.25408L0 5.76H1.67527C1.80549 2.56248 4.51755 0 7.83455 0Z'
    + 'M8.04635 3.27273V6.13636H11.3539V7.09091H7.02863V3.27273H8.04635Z';

  const showApiResult = computed(() => isApiTool.value && analysisPhase.value === 'success');
  const analysisPhase = ref<'idle' | 'processing' | 'success' | 'failed' | 'timeout'>('idle');
  // 进入详情且会自动查询时，先展示分析中，避免空闲文案闪一下再出结果
  const entryQuerying = ref(false);
  watch(analysisPhase, (phase) => {
    if (phase !== 'idle') entryQuerying.value = false;
    if (phase === 'failed' || phase === 'timeout') loadSceneManagers();
    else sceneManagers.value = [];
  });
  const sceneManagers = ref<string[]>([]);
  const visibleSceneManagers = computed(() => sceneManagers.value.slice(0, 3));
  const { run: fetchSceneList } = useRequest(SceneManageService.fetchSceneAll, {
    defaultValue: [],
    manual: true,
  });
  const loadSceneManagers = () => {
    const params = getSceneSystemParams();
    const toolSceneId = props.toolDetails?.config?.property?.scene_id;
    const sceneId = params.scope_type === 'scene' && params.scope_id
      ? String(params.scope_id)
      : (toolSceneId != null && toolSceneId !== '' ? String(toolSceneId) : '');
    if (!sceneId) {
      sceneManagers.value = [];
      return;
    }
    fetchSceneList({ status: 'enabled' }).then((list) => {
      const scene = (list || []).find(item => String(item.scene_id) === sceneId);
      sceneManagers.value = (scene?.managers || []).filter(Boolean);
    });
  };
  const handleOpenUserWx = (username: string) => {
    const link = document.createElement('a');
    link.href = `wxwork://message/?username=${username}`;
    link.click();
  };
  const analysisLocked = computed(() => isApiTool.value && analysisPhase.value === 'processing');
  const resultLocked = computed(() => isApiTool.value && analysisPhase.value === 'processing');
  const showResultArea = computed(() => !resultLocked.value
    && (!isApiTool.value || analysisPhase.value === 'success'));
  const failureTitle = computed(() => (
    analysisPhase.value === 'timeout' ? `${usage.value.actionText}超时` : `${usage.value.actionText}失败`
  ));
  const analysisReason = ref('');
  const resultHasFields = ref(false);
  const showSettledEmpty = computed(() => analysisPhase.value === 'success'
    && resultFiles.value.length === 0
    && !resultHasFields.value);
  // 受理回包里的业务失败。轮询把任务记成完成后，没有可展示结果时仍用这条原因走失败态
  const resultError = ref('');
  const analysisEmpty = ref(false);
  const submittedAtRaw = ref('');
  const finishedAtRaw = ref('');
  const durationMsRaw = ref<number | null>(null);
  const nowTick = ref(Date.now());
  const resultFiles = ref<ResultFile[]>([]);
  const historyShow = ref(false);
  const historyLoading = ref(false);
  const historyError = ref('');
  const historyRecords = ref<HistoryRecord[]>([]);
  const detailShow = ref(false);
  const activeRecord = ref<HistoryRecord | null>(null);
  const reportShow = ref(false);
  const previewFile = ref<ResultFile | null>(null);
  let elapsedTimer = 0;
  let pollTimer = 0;
  let bootHistory: Promise<void> | null = null;
  const activeExecutionId = ref('');

  const elapsedStatus = computed((): HistoryRecord['status'] => {
    if (analysisPhase.value === 'processing' || entryQuerying.value) return 'running';
    if (analysisPhase.value === 'timeout') return 'timeout';
    if (analysisPhase.value === 'failed') return 'failed';
    return 'success';
  });
  const elapsedText = computed(() => resolveToolElapsed({
    status: elapsedStatus.value,
    submittedAt: submittedAtRaw.value,
    finishedAt: finishedAtRaw.value,
    durationMs: durationMsRaw.value,
    now: nowTick.value,
  }));

  const startTick = () => {
    window.clearInterval(elapsedTimer);
    nowTick.value = Date.now();
    elapsedTimer = window.setInterval(() => {
      nowTick.value = Date.now();
    }, 1000);
  };

  const stopTick = () => {
    window.clearInterval(elapsedTimer);
  };

  const applyExecution = (detail: any) => {
    const record = mapExecution(detail);
    const keepOpenedDetail = detailShow.value
      && !!openedDetailId.value
      && openedDetailId.value !== record.id;
    if (!keepOpenedDetail) activeRecord.value = keepKnownTimes(record, activeRecord.value);
    activeExecutionId.value = record.id;
    resultFiles.value = mapStatus(detail?.status) === 'success'
      ? attachmentsToFiles(detail?.attachments || [])
      : [];
    const status = mapStatus(detail?.status);
    submittedAtRaw.value = detail?.submitted_at ? String(detail.submitted_at) : '';
    finishedAtRaw.value = detail?.finished_at ? String(detail.finished_at) : '';
    durationMsRaw.value = record.durationMs ?? null;
    if (status === 'running') startTick();
    else stopTick();
    if (!isApiTool.value) return;
    if (status === 'running') {
      analysisPhase.value = 'processing';
      analysisReason.value = '';
      return;
    }
    if (status === 'success') {
      const structured = detail?.result;
      const innerCode = structured?.status_code ?? detail?.status_code;
      const innerMessage = [detail?.message, structured?.message]
        .find(item => typeof item === 'string' && item.trim());
      if (innerCode != null && Number(innerCode) !== 200) {
        analysisPhase.value = 'failed';
        analysisReason.value = innerMessage || resultError.value || `${usage.value.actionText}失败`;
        resultError.value = '';
        resultHasFields.value = false;
        return;
      }
      if (!structured && resultError.value) {
        analysisPhase.value = 'failed';
        analysisReason.value = resultError.value;
        resultError.value = '';
        resultHasFields.value = false;
        return;
      }
      resultError.value = '';
      analysisPhase.value = 'success';
      const displayable = structured !== null && structured !== undefined
        && !(typeof structured === 'object' && !Array.isArray(structured) && Object.keys(structured).length === 0)
        && !(Array.isArray(structured) && structured.length === 0);
      analysisEmpty.value = resultFiles.value.length === 0 && !displayable;
      resultHasFields.value = false;
      if (displayable) {
        apiSearchResultRef.value?.setPreviewData?.({
          data: { status_code: 200, result: structured },
        });
      }
      return;
    }
    analysisPhase.value = status === 'timeout' ? 'timeout' : 'failed';
    analysisReason.value = detail?.message
      || (detail?.status === 'submit_unknown'
        ? '提交结果未知，请到历史记录确认'
        : (status === 'timeout'
          ? `${usage.value.actionText}超时，请稍后重新${usage.value.actionText}`
          : '工具执行失败，请联系场景管理员处理'));
  };

  let executionSeq = 0;
  const refreshExecution = async (executionId: string) => {
    const seq = executionSeq + 1;
    executionSeq = seq;
    try {
      const detail = await ToolManageService.fetchExecutionDetail(executionId);
      if (seq !== executionSeq) return;
      const published = publishExecutionDetail(detail);
      // 列表摘要已经把这条标成结束时，这次进行中的回包会被丢掉。广场还停在查询中就再取一次详情，不能停轮询。
      if (!published) {
        if (isRunningStatus(detail?.status) && (analysisPhase.value === 'processing' || entryQuerying.value)) {
          schedulePoll(executionId);
        }
        return;
      }
      if (isRunningStatus(detail?.status)) schedulePoll(executionId);
    } catch (error: any) {
      if (seq !== executionSeq) return;
      stopTick();
      analysisPhase.value = 'failed';
      analysisReason.value = error?.message || '任务状态读取失败';
    }
  };

  const schedulePoll = (executionId: string) => {
    window.clearTimeout(pollTimer);
    pollTimer = window.setTimeout(() => {
      refreshExecution(executionId);
    }, 5000);
  };

  const historySortField: Record<string, string> = {
    time: 'submitted_at',
    durationText: 'duration_ms',
  };
  const toHistorySort = (sort?: string | string[]) => {
    const raw = Array.isArray(sort) ? sort[0] : sort;
    if (!raw) return undefined;
    const desc = String(raw).startsWith('-');
    const field = historySortField[String(raw).replace(/^-/, '')];
    if (!field) return undefined;
    return [`${desc ? '-' : ''}${field}`];
  };
  const fetchHistoryPage = async (page: number, pageSize: number, sort?: string | string[]) => {
    const scope = executionScope();
    const load = () => ToolManageService.fetchExecutions({
      source: 'square',
      tool_uid: props.uid,
      scope_type: scope.scope_type,
      scope_id: scope.scope_id,
      page,
      page_size: pageSize,
      sort: toHistorySort(sort),
    });
    const publish = (data: { results?: Array<Record<string, any>>; page?: number; num_pages?: number; total?: number }) => {
      const rows = Array.isArray(data?.results) ? data.results : [];
      rows.forEach(row => publishExecutionDetail(row, executionListOrigin));
      return {
        results: rows.map(mapExecution),
        page: Number(data?.page) || page,
        num_pages: Number(data?.num_pages) || 1,
        total: Number(data?.total) || 0,
      };
    };
    try {
      return publish(await load());
    } catch (error: any) {
      if (error?.code !== 'CANCEL') throw error;
      return publish(await load());
    }
  };

  const executionScope = () => {
    const scope = getSceneSystemParams();
    const scoped = scope.scope_type === 'scene' || scope.scope_type === 'system';
    return {
      scope_type: scoped ? scope.scope_type : scope.scope_type,
      scope_id: scoped ? scope.scope_id : '',
    };
  };

  let historyRequestSeq = 0;

  const loadHistory = async (silent = false, restoreResult = false) => {
    if (props.toolDetails?.tool_type !== 'api' || !props.uid) {
      historyRecords.value = [];
      return;
    }
    const seq = historyRequestSeq + 1;
    historyRequestSeq = seq;
    if (!silent) {
      historyLoading.value = true;
      historyError.value = '';
    }
    const query = () => {
      const scope = executionScope();
      return ToolManageService.fetchExecutions({
        source: 'square',
        tool_uid: props.uid,
        scope_type: scope.scope_type,
        scope_id: scope.scope_id,
        page: 1,
        page_size: 10,
      });
    };
    const applyRows = (data: { results?: Array<Record<string, any>> }) => {
      const rows = Array.isArray(data?.results) ? data.results : [];
      historyRecords.value = rows.map(mapExecution);
      if (silent || !restoreResult) return null;
      return rows[0]?.execution_id ? rows[0] : null;
    };
    try {
      let data;
      try {
        data = await query();
      } catch (error: any) {
        // 历史抽屉里的列表初始化会取消当前全局请求，被取消的那次不展示成失败
        if (error?.code !== 'CANCEL' || seq !== historyRequestSeq) throw error;
        await nextTick();
        if (seq !== historyRequestSeq) return;
        data = await query();
      }
      if (seq !== historyRequestSeq) return;
      const latest = applyRows(data);
      if (latest?.execution_id) {
        const restoredStatus = mapStatus(latest.status);
        // 广场进入不自动执行。只有上一条还在执行时才接回来。
        if (!props.autoExecuteOnEnter && restoredStatus !== 'running') return;
        // 弹窗会再查一次。上一条已结束的记录先画出来，查询中会变成完成再变回查询中。
        if (entryQuerying.value && restoredStatus !== 'running') {
          const snapshot = latest;
          setTimeout(() => {
            if (analysisPhase.value === 'idle' && entryQuerying.value) applyExecution(snapshot);
          }, 0);
          return;
        }
        applyExecution(latest);
        await refreshExecution(latest.execution_id);
      }
    } catch (error: any) {
      if (seq !== historyRequestSeq || error?.code === 'CANCEL' || silent) return;
      historyError.value = error?.message || '历史记录读取失败';
      historyRecords.value = [];
    } finally {
      if (seq === historyRequestSeq) historyLoading.value = false;
    }
  };

  const beginLocalElapsed = () => {
    submittedAtRaw.value = new Date().toISOString();
    finishedAtRaw.value = '';
    durationMsRaw.value = null;
    startTick();
  };

  const formRef = ref();
  const formItemRef = ref();
  const dataSearchResultRef = ref();
  const apiSearchResultRef = ref();
  const bkVisionResultRef = ref();
  const rules = ref({});

  // 本地搜索列表，与父组件同步
  const localSearchList = computed({
    get: () => props.searchList,
    set: val => emit('update:searchList', val),
  });

  const businessLabelCache = createGameBusinessLabelCache();
  const businessLabels = businessLabelCache.labels;
  const plazaBusinessFields = computed(() => {
    const fromSearch = collectGameBusinessFields(localSearchList.value);
    if (fromSearch.length) return fromSearch;
    return collectGameBusinessFields(unpackInputVariables(
      props.toolDetails?.config?.input_variable || [],
      props.toolDetails?.config,
    ));
  });
  const ensureBusinessLabels = () => {
    if (!isApiTool.value || !props.uid) {
      businessLabelCache.reset();
      return;
    }
    const scope = getSceneSystemParams();
    businessLabelCache.ensure({
      fields: plazaBusinessFields.value,
      toolUid: props.uid,
      locate: 'tool',
      scopeType: scope.scope_type,
      scopeId: scope.scope_id,
    });
  };
  watch(
    [historyShow, detailShow, plazaBusinessFields, () => props.uid],
    () => {
      if (!historyShow.value && !detailShow.value) return;
      ensureBusinessLabels();
    },
  );

  const searchFormData = computed(() => {
    const formData: Record<string, any> = {};
    localSearchList.value.forEach((item) => {
      formData[item.raw_name] = item.value;
    });
    return formData;
  });

  // API / SQL 工具在无参数或参数均不可见时，隐藏查询输入区域
  const showQueryInput = computed(() => hasVisibleSearchParams(localSearchList.value));

  const isLoading = computed(() => {
    if (dataSearchResultRef.value) {
      return dataSearchResultRef.value.isLoading;
    }
    if (apiSearchResultRef.value) {
      return apiSearchResultRef.value.isLoading;
    }
    return false;
  });


  const handleFormItemChange = (val: any, item: SearchItem) => {
    if (analysisLocked.value) return;
    const target = localSearchList.value.find(i => i.raw_name === item.raw_name);
    if (target) {
      if (_.isEqual(target.value, val)) {
        return;
      }
      target.value = val;
      const cleared = clearDownstream(localSearchList.value.map(row => ({ ...row })), item.raw_name);
      emit('update:searchList', cleared);
      nextTick(() => setFormItemData(cleared));
    }
  };

  const executeQuery = () => {
    formItemRef.value && formItemRef.value.forEach((item: any) => {
      item?.getData();
    });
    // 调用子组件的执行方法
    if (props.toolDetails?.tool_type === 'data_search' && dataSearchResultRef.value) {
      dataSearchResultRef.value.executeTool();
    } else if (props.toolDetails?.tool_type === 'api' && apiSearchResultRef.value) {
      analysisPhase.value = 'processing';
      analysisReason.value = '';
      analysisEmpty.value = false;
      resultHasFields.value = false;
      resultFiles.value = [];
      beginLocalElapsed();
      apiSearchResultRef.value.executeTool();
    }
    emit('query');
  };

  let submitting = false;
  const submit = () => {
    if (submitting || analysisLocked.value) return;
    submitting = true;
    const finish = () => {
      submitting = false;
    };
    const run = () => {
      const missingRequired = localSearchList.value.some(item => (
        isParamRequired(item.required) && !isSearchFieldValueFilled(item)
      ));
      if (missingRequired) {
        formRef.value?.validate();
        entryQuerying.value = false;
        finish();
        return;
      }
      // 查询输入隐藏时无表单，直接执行查询
      if (!formRef.value) {
        executeQuery();
        finish();
        return;
      }
      formRef.value.validate().then(() => {
        executeQuery();
        finish();
      }).catch(() => {
        entryQuerying.value = false;
        finish();
      });
    };
    // 刷新后先用接口里已有的执行计时。进行中的任务不再另起一次，避免耗时从 0 重计。
    if (bootHistory) {
      const pending = bootHistory;
      pending.then(() => {
        if (bootHistory && bootHistory !== pending) {
          finish();
          return;
        }
        if (analysisLocked.value) {
          finish();
          return;
        }
        run();
      }).catch(finish);
      return;
    }
    run();
  };

  const onToolExecuted = (payload: { ok: boolean; data: unknown; errorMessage: string }) => {
    const outer = payload.data as any;
    const body = outer?.data || outer || {};
    const asyncTask = Boolean(body.execution_id && (isAsyncTool.value || body.response_mode === 'async' || body.status));
    const failureText = (asyncTask
      ? [body?.message, outer?.message, payload.errorMessage]
      : [outer?.message, body?.message, payload.errorMessage])
      .find(item => typeof item === 'string' && item.trim()) || '';
    const failedCode = body?.status_code != null && Number(body.status_code) !== 200;
    const hasResult = body?.result != null && body.result !== ''
      && !(typeof body.result === 'object' && !Array.isArray(body.result) && Object.keys(body.result).length === 0)
      && !(Array.isArray(body.result) && body.result.length === 0);
    resultFiles.value = attachmentsToFiles(body.attachments || []).length
      ? attachmentsToFiles(body.attachments || [])
      : extractResultFiles(payload.data);
    if (body.execution_id && (isAsyncTool.value || body.status)) {
      activeExecutionId.value = body.execution_id;
      resultError.value = failedCode ? (failureText || `${usage.value.actionText}失败`) : '';
      if (body.submitted_at || body.duration_ms != null || body.status) applyExecution(body);
      refreshExecution(body.execution_id);
      return;
    }
    if (!isApiTool.value) return;
    const timeout = /超时|timeout/i.test(payload.errorMessage || '');
    if (body.submitted_at) submittedAtRaw.value = String(body.submitted_at);
    else if (!submittedAtRaw.value) submittedAtRaw.value = new Date().toISOString();
    if (body.finished_at) finishedAtRaw.value = String(body.finished_at);
    else finishedAtRaw.value = new Date().toISOString();
    if (body.duration_ms != null && body.duration_ms !== '' && Number.isFinite(Number(body.duration_ms))) {
      durationMsRaw.value = Number(body.duration_ms);
    }
    stopTick();
    const errorOnly = !body.execution_id
      && body?.status_code == null
      && !!failureText
      && !hasResult
      && resultFiles.value.length === 0;
    if (!body.execution_id) activeExecutionId.value = '';
    if (payload.ok && !failedCode && !errorOnly) {
      resultError.value = '';
      resultHasFields.value = false;
      analysisPhase.value = 'success';
      analysisEmpty.value = resultFiles.value.length === 0 && !hasResult;
      if (body.execution_id) activeExecutionId.value = body.execution_id;
    } else {
      analysisPhase.value = timeout ? 'timeout' : 'failed';
      analysisReason.value = failureText || (timeout
        ? `${usage.value.actionText}超时，请稍后重新${usage.value.actionText}`
        : '工具执行失败，请联系场景管理员处理');
    }
  };

  const onHistoryClick = () => {
    historyShow.value = true;
  };

  const openReport = (file: ResultFile) => {
    previewFile.value = file;
    reportShow.value = true;
  };

  const detailLoading = ref(false);
  const detailError = ref('');
  const openedDetailId = ref('');
  let detailTicket = 0;

  const loadOpenedDetail = async (executionId: string) => {
    const ticket = detailTicket + 1;
    detailTicket = ticket;
    openedDetailId.value = executionId;
    detailShow.value = true;
    detailLoading.value = true;
    detailError.value = '';
    try {
      const detail = await ToolManageService.fetchExecutionDetail(executionId);
      if (ticket !== detailTicket) return;
      const same = activeRecord.value?.id === executionId ? activeRecord.value : null;
      activeRecord.value = keepKnownTimes(mapExecution(detail), same);
      publishExecutionDetail(detail);
    } catch (error: any) {
      if (ticket !== detailTicket) return;
      detailError.value = error?.message || '详情读取失败';
    } finally {
      if (ticket === detailTicket) detailLoading.value = false;
    }
  };

  watch(detailShow, (show) => {
    if (show) return;
    detailTicket += 1;
    detailLoading.value = false;
    detailError.value = '';
    openedDetailId.value = '';
  });

  const onHistoryShowChange = (show: boolean) => {
    historyShow.value = show;
    if (!show) {
      detailShow.value = false;
      reportShow.value = false;
    }
  };

  const onDetailShowChange = (show: boolean) => {
    detailShow.value = show;
    if (!show) reportShow.value = false;
  };

  const openCurrentDetail = () => {
    if (!activeExecutionId.value) return;
    loadOpenedDetail(activeExecutionId.value);
  };

  const openHistoryDetail = (record: HistoryRecord) => {
    if (!record.id) return;
    loadOpenedDetail(record.id);
  };

  const refillHistory = (record: HistoryRecord) => {
    if (record.status === 'running' || analysisLocked.value || entryQuerying.value) return;
    historyShow.value = false;
    const next = localSearchList.value.map((item) => {
      if (item.is_show === false || !(item.raw_name in record.refill)) return item;
      return { ...item, value: record.refill[item.raw_name] };
    });
    emit('update:searchList', next);
    setFormItemData(next);
  };

  const handleReset = () => {
    if (analysisLocked.value) return;
    localSearchList.value = restoreSearchDefaults(localSearchList.value, props.toolDetails?.config?.input_variable);
    nextTick(() => {
      formItemRef.value?.forEach((item: InstanceType<typeof ToolFormItem>) => item?.resetValue());
      formRef.value?.clearValidate();
    });
  };

  const handleFieldDownClick = (
    drillDownItem: any,
    drillDownItemRowData: Record<string, any>,
    activeUid?: string,
  ) => {
    emit('openFieldDown', drillDownItem, drillDownItemRowData, activeUid);
  };

  // 设置表单项数据
  const setFormItemData = (list: SearchItem[]) => {
    nextTick(() => {
      if (formItemRef.value) {
        formItemRef.value.forEach((item: any, index: number) => {
          item?.setData(list[index].value);
        });
        nextTick(() => {
          formRef.value?.clearValidate();
        });
      }
    });
  };

  const clearValidate = () => {
    formRef.value?.clearValidate();
  };

  const executeBkVision = () => {
    nextTick(() => {
      if (bkVisionResultRef.value) {
        bkVisionResultRef.value.executeTool();
      }
    });
  };

  const resetApiGroupData = () => {
    if (apiSearchResultRef.value) {
      apiSearchResultRef.value.resetGroupData();
    }
  };


  const armAutoQuery = () => {
    if (!isApiTool.value || bootHistory) return;
    entryQuerying.value = true;
    analysisPhase.value = 'idle';
    activeExecutionId.value = '';
    const loading = loadHistory(false, true).finally(() => {
      if (bootHistory === loading) bootHistory = null;
    });
    bootHistory = loading;
  };

  const willAutoExecuteOnEnter = () => props.autoExecuteOnEnter && isApiTool.value && shouldAutoExecuteToolOnLoad(
    props.toolDetails?.tool_type,
    {
      searchList: props.searchList,
      hasDrillParams: props.isDrillDownOpen || props.drillDownItemConfig.length > 0,
    },
  );

  watch(() => props.uid, () => {
    businessLabelCache.reset();
    if (historyShow.value || detailShow.value) ensureBusinessLabels();
    analysisPhase.value = 'idle';
    entryQuerying.value = willAutoExecuteOnEnter();
    activeExecutionId.value = '';
    resultFiles.value = [];
    submittedAtRaw.value = '';
    finishedAtRaw.value = '';
    durationMsRaw.value = null;
    stopTick();
    if (entryQuerying.value) beginLocalElapsed();
    const loading = loadHistory(false, true).finally(() => {
      if (bootHistory === loading) bootHistory = null;
    });
    bootHistory = loading;
  }, { immediate: true });

  const stopExecutionSync = subscribeExecutionDetail((detail, origin) => {
    const id = String(detail?.execution_id || '');
    if (!id || origin === executionListOrigin) return;
    if (activeExecutionId.value === id) {
      applyExecution(detail);
      if (!isRunningStatus(detail?.status)) window.clearTimeout(pollTimer);
      return;
    }
    if (openedDetailId.value === id) {
      activeRecord.value = keepKnownTimes(mapExecution(detail), activeRecord.value);
    }
  });

  onBeforeUnmount(() => {
    stopExecutionSync();
    window.clearInterval(elapsedTimer);
    window.clearTimeout(pollTimer);
  });

  defineExpose<Exposes>({
    submit,
    handleReset,
    setFormItemData,
    clearValidate,
    executeBkVision,
    resetApiGroupData,
    armAutoQuery,
    get isLoading() {
      return isLoading.value;
    },
  });
</script>

<style scoped lang="postcss">
.result-title {
  display: flex;
  gap: 19px;
  align-items: center;
}

.query-action-wrap {
  display: inline-flex;
  margin-right: var(--bk-theme-space-8);
}

.query-action-wrap.is-busy {
  cursor: not-allowed;
}

.query-action-btn.is-busy {
  pointer-events: none;
}

.query-action-btn.is-busy:active,
.query-action-btn.is-busy:hover {
  filter: none;
}

.history-entry {
  height: 20px;
  font-size: 12px;
  line-height: 20px;
}

.history-entry-icon {
  width: 14px;
  height: 12px;
  margin-right: 4px;
}

.tool-content-root {
  height: 100%;
}

.analysis-done-alert {
  width: 100%;
  margin-top: var(--bk-theme-space-16);
}

.analysis-done-alert :deep(.bk-alert-title) {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.analysis-done-icon {
  margin-top: 2px;
  font-size: 16px;
  line-height: 1;
  color: var(--bk-theme-color-success-2);
}

.phase-fail-mark :deep(.bk-icon) {
  font-size: 48px;
  color: var(--bk-theme-color-danger-2);
}

.result-phase {
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: center;
  padding: 48px 24px 24px;
  text-align: center;
}

.result-phase.is-empty {
  gap: var(--bk-theme-space-8);
}

.phase-empty-image {
  display: block;
  width: 220px;
  height: 100px;
}

.phase-empty-title {
  font-size: var(--bk-theme-font-size-base);
  font-weight: 400;
  line-height: var(--bk-theme-line-height-base);
  color: var(--bk-theme-text-strong);
}

.phase-empty-desc {
  font-size: var(--bk-theme-font-size-sm);
  font-weight: 400;
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-default);
}

.phase-title {
  font-size: 16px;
  font-weight: 700;
  line-height: 24px;
  color: var(--bk-theme-color-neutral-3);
}

.phase-title.is-strong {
  color: var(--bk-theme-color-neutral-2);
}

.phase-desc {
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-color-neutral-3);
}

.phase-desc.is-fail {
  display: flex;
  flex-wrap: wrap;
  gap: 4px var(--bk-theme-space-8);
  align-items: center;
  justify-content: center;
  margin-top: 4px;
  font-size: 14px;
  line-height: 22px;
}

.scene-admin-list {
  display: inline-flex;
  flex-wrap: wrap;
  gap: var(--bk-theme-space-6);
  align-items: center;
  justify-content: center;
}

.admin-qw-icon {
  display: inline-block;
  width: 18px;
  height: 18px;
  vertical-align: text-bottom;
}

.admin-name {
  font-size: 14px;
  line-height: 22px;
  color: var(--bk-theme-color-brand-2);
}

.admin-name-item {
  cursor: pointer;
}

.admin-more {
  font-size: 14px;
  line-height: 22px;
  color: var(--bk-theme-text-weak);
  text-decoration: underline;
  text-decoration-style: dashed;
  text-underline-offset: 2px;
  cursor: pointer;
}

.phase-meta {
  display: flex;
  gap: 16px;
  align-items: center;
  margin-top: 12px;
}

.phase-time {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-color-neutral-3);
}

.phase-time b {
  font-size: 16px;
  line-height: 24px;
  color: var(--bk-theme-color-neutral-3);
}

.phase-link {
  height: 20px;
  font-size: 12px;
  line-height: 20px;
}

.phase-link :deep(.bk-button-text) {
  font-size: 12px;
  line-height: 20px;
}

.phase-spinner {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  margin-bottom: 4px;
  font-size: 48px;
  line-height: 1;
  color: var(--bk-theme-color-brand-2);
  animation: phase-spin 1s linear infinite;
}

.phase-fail-mark {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  margin-bottom: 4px;
  font-size: 48px;
  line-height: 1;
  color: var(--bk-theme-color-danger-2);
}

@keyframes phase-spin {
  to {
    transform: rotate(360deg);
  }
}

.mock-done {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding: 6px 8px;
  margin-top: 12px;
  margin-bottom: 16px;
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-color-neutral-3);
  background: var(--bk-theme-color-success-6);
  border-radius: var(--bk-theme-control-radius);
}

.mock-done-main {
  display: inline-flex;
  gap: 8px;
  align-items: center;
}

.tool-query-card {
  display: flex;
  flex-direction: column;
  gap: var(--bk-theme-space-16);

  > .top-search {
    border-radius: var(--bk-theme-card-radius);
    box-shadow: var(--bk-theme-card-shadow);
  }
}

.top-search {
  padding: var(--bk-theme-space-16);
  background: var(--bk-theme-surface-default);

  &.result-card {
    padding: 24px;
  }

  .top-search-title {
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    letter-spacing: 0;
    color: var(--bk-theme-text-strong);
  }

  .query-condition-empty {
    margin: var(--bk-theme-space-12) 0;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-weak);
  }

  .top-search-result {
    position: relative;
    margin-top: 16px;

    /* 不再固定 height，避免与表格 max-height 产生嵌套滚动条 */
    overflow: visible;

    :deep(.bk-loading) {
      display: block;
    }

    .top-search-table-title {
      margin-bottom: var(--bk-theme-space-16);
      font-size: 12px;
      line-height: 20px;
      letter-spacing: 0;
      color: var(--bk-theme-text-strong);
    }
  }

  .example {
    margin-top: var(--bk-theme-space-12);

    .formref-item {
      display: flex;
      flex-wrap: wrap;

      .formref-item-item {
        min-width: 400px;
        margin-right: var(--bk-theme-space-16);
      }
    }
  }

  .list-data {
    margin-top: var(--bk-theme-space-12);
  }
}

/* 结果区跟卡片内表格同一套：表格不要圆角，风险列表这层容器不要外框 */

:deep(.bk-table.bordered-outer) {
  border-top: none;
  border-right: none;
  border-left: none;

  .bk-table-footer {
    background-color: var(--bk-theme-surface-default);
    border-bottom: none;
  }
}

:deep(.bk-table) {
  .bk-table-head table thead th,
  .bk-table-body table thead th,
  table thead th {
    background-color: var(--bk-theme-surface-muted) !important;
  }
}
</style>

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
  <bk-sideslider
    v-model:isShow="isShow"
    ext-cls="api-debug-sideslider"
    quick-close
    :title="t('接口调试')"
    transfer
    :width="640"
    @close="handleClose">
    <div class="debug-body">
      <div class="request-panel">
        <div class="request-row">
          <span>URL：</span>
          <span>{{ designMode ? 'https://mock.invalid/employee-behavior' : (apiConfig.url || 'https://mock.invalid/employee-behavior') }}</span>
        </div>
        <div class="request-row">
          <span>请求方法：</span>
          <span>{{ designMode ? 'POST' : (apiConfig.method || 'POST') }}</span>
        </div>
        <div class="request-row">
          <span>认证方式：</span>
          <span>{{ designMode ? '服务端配置' : authLabel }}</span>
        </div>
        <div class="request-row">
          <span>请求头：</span>
          <span>服务端配置</span>
        </div>
        <div
          v-for="item in pollExtras || []"
          :key="item.name"
          class="request-row">
          <span>{{ item.name }}：</span>
          <span>{{ item.value || '--' }}（轮询请求）</span>
        </div>
      </div>
      <template v-if="designMode">
        <div class="design-field">
          <div class="design-label">
            时间范围<span>*</span>
          </div>
          <div class="design-control">
            <span>近 12 个月</span>
          </div>
        </div>
        <div class="design-field">
          <div class="design-label">
            企微ID(name)<span>*</span>
          </div>
          <div class="design-control">
            <span class="design-tag">
              frodomei
              <audit-icon type="close" />
            </span>
            <audit-icon type="angle-fill-down" />
          </div>
        </div>
        <div class="design-field">
          <div class="design-label">
            游戏业务(game_name)<span>*</span>
          </div>
          <div class="design-control">
            <span>{{ designBusiness }}</span>
            <audit-icon type="angle-fill-down" />
          </div>
        </div>
        <div class="design-field">
          <div class="design-label">
            游戏账号(openid)<span>*</span>
          </div>
          <div
            class="design-control"
            :class="{ 'is-placeholder': !designAccount }"
            @click="designAccount = designAccount ? '' : 'wx_frodomei_work（账号ID待确认）'">
            <span>{{ designAccount || '请选择游戏账号' }}</span>
            <audit-icon type="angle-fill-down" />
          </div>
        </div>
        <button
          class="debug-submit"
          :class="{ 'is-disabled': !designAccount }"
          :disabled="!designAccount"
          type="button"
          @click="handleDebug">
          调试
        </button>
      </template>
      <bk-form
        v-if="!designMode && isParams"
        ref="formRef"
        class="example"
        form-type="vertical"
        :model="formModel"
        :rules="rules">
        <template
          v-for="(item, index) in list"
          :key="index">
          <bk-form-item
            v-if="handleIsShow(item.is_show)"
            :class="{ 'is-error': debugErrors[item.raw_name] }"
            :property="item.raw_name"
            :required="item.required === 'true'">
            <template
              #label>
              <bk-popover
                v-if="item.description !== ''"
                placement="top"
                theme="dark">
                <span class="dashed-underline">{{ fieldLabel(item) }}</span>
                <template #content>
                  <div>{{ t(item.description) }}</div>
                </template>
              </bk-popover>
              <span v-if="item.description ===''">{{ fieldLabel(item) }}</span>
            </template>
            <span>
              <bk-input
                v-if="item.field_category == 'number_input'"
                v-model="formModel[item.raw_name]"
                clearable
                :disabled="processing"
                type="number" />
              <audit-user-selector-tenant
                v-else-if="item.field_category === 'person_select'
                  || item.field_category === 'single_person_select'"
                v-model="formModel[item.raw_name]"
                allow-create
                :is-disabled="processing"
                :multiple="item.field_category !== 'single_person_select'"
                placeholder="请选择人员"
                @change="() => syncLinkedValue(item.raw_name)" />
              <div
                v-else-if="item.field_category === 'time_range_select' || item.field_category === 'time-ranger'"
                @mouseenter.stop="handleMouseEnterTimeRange(item.raw_name)"
                @mouseleave.stop="handleMouseLeaveTimeRange">

                <tool-time-range-picker
                  v-model="formModel[item.raw_name]"
                  :disabled="processing"
                  style="width: 100%" />
                <audit-icon
                  v-show="!processing && MouseEnterTimeRange === item.raw_name && formModel[item.raw_name].length > 0"
                  class="delete-fill-btn"
                  type="delete-fill"
                  @click.stop="handleDeleteTimeRange(item.raw_name)" />
              </div>

              <bk-date-picker
                v-else-if="item.field_category === 'time_select' || item.field_category === 'time-picker'"
                v-model="formModel[item.raw_name]"
                append-to-body
                clearable
                :disabled="processing"
                style="width: 100%"
                type="datetime" />
              <game-linked-select
                v-else-if="item.field_category === 'game_business' || item.field_category === 'game_account'"
                v-model="formModel[item.raw_name]"
                :binding="item.selector_binding"
                :disabled="processing"
                :field-category="item.field_category"
                locate="draft"
                :peers="debugPeers"
                :self-key="item.raw_name"
                @update:model-value="() => syncLinkedValue(item.raw_name)" />
              <bk-input
                v-else
                v-model="formModel[item.raw_name]"
                clearable
                :disabled="processing" />
            </span>
            <div
              v-if="debugErrors[item.raw_name]"
              class="debug-field-error">
              {{ debugErrors[item.raw_name] }}
            </div>
          </bk-form-item>
        </template>
      </bk-form>
      <div
        v-if="hiddenDefaultError"
        class="debug-field-error is-static">
        {{ hiddenDefaultError }}
      </div>
      <bk-button
        v-if="!designMode"
        class="debug-submit"
        :loading="processing"
        theme="primary"
        @click="handleDebug">
        {{ t('调试') }}
      </bk-button>
    </div>
    <div class="response-panel">
      <div
        class="response-head"
        @click="responseOpen = !responseOpen">
        <span class="response-head-title">
          <audit-icon
            :class="{ 'is-collapsed': !responseOpen }"
            type="angle-fill-down" />
          {{ t('响应结果') }}
        </span>
        <button
          v-if="canCopy"
          class="response-copy is-ready"
          type="button"
          @click.stop="copyResult">
          <audit-icon type="copy" />
          复制
        </button>
      </div>
      <div
        v-show="responseOpen"
        class="response-body">
        <div
          v-if="responsePhase === 'empty'"
          class="response-state">
          <img
            alt=""
            class="response-empty-image"
            src="/images/not-data.png">
          <div class="response-empty-title">
            暂无响应结果
          </div>
          <div class="response-empty-desc">
            请输入请求参数后点击「调试」按钮出调试结果
          </div>
        </div>
        <div
          v-else-if="responsePhase === 'settled-empty'"
          class="response-state">
          <img
            alt=""
            class="response-empty-image"
            src="/images/not-data.png">
          <div class="response-empty-title">
            暂无响应结果
          </div>
        </div>
        <div
          v-else-if="responsePhase === 'processing'"
          class="response-state">
          <audit-icon
            class="response-spinner"
            type="loading" />
          <div class="response-process-title">
            调试中
          </div>
          <div
            v-if="runningExecutionId"
            class="response-process-desc">
            系统会定时查询任务状态，完成后在这里显示结果
          </div>
        </div>
        <div
          v-else-if="responsePhase === 'failed'"
          class="response-fail">
          <div class="response-state">
            <div class="response-fail-mark">
              <span>×</span>
            </div>
            <div class="response-fail-title">
              调试失败
            </div>
            <div class="response-fail-desc">
              {{ failReason }}
            </div>
          </div>
          <div
            v-if="failureBody"
            class="json-view">
            <!-- eslint-disable-next-line vue/html-indent -->
            <pre class="json-code"><span
              v-for="(seg, index) in failureSegments"
              :key="index"
              :class="seg.kind">{{ seg.text }}</span></pre>
          </div>
        </div>
        <div
          v-else-if="responsePhase === 'json'"
          class="json-view">
          <!-- eslint-disable-next-line vue/html-indent -->
          <pre class="json-code"><span
            v-for="(seg, index) in jsonSegments"
            :key="index"
            :class="seg.kind">{{ seg.text }}</span></pre>
        </div>
        <div
          v-else-if="responsePhase === 'files'"
          class="response-files">
          <div
            v-for="file in resultFiles"
            :key="file.id"
            class="response-file"
            :class="{ 'is-download': !file.previewable }"
            @click="file.previewable && openReport(file)">
            <div class="response-file-main">
              <div class="response-file-name">
                <show-tooltips-text :data="file.name" />
              </div>
              <div
                v-if="file.description"
                class="response-file-desc">
                <show-tooltips-text :data="file.description" />
              </div>
            </div>
            <audit-icon
              v-if="file.previewable"
              class="response-file-arrow"
              type="angle-line-up" />
            <button
              v-else
              class="response-file-download"
              :disabled="downloadingId === file.id"
              type="button"
              @click.stop="downloadFile(file)">
              <audit-icon type="download" />
              下载
            </button>
          </div>
        </div>
      </div>
    </div>
    <report-preview-drawer
      :file="previewFile"
      :is-show="reportShow"
      @update:is-show="reportShow = $event" />
  </bk-sideslider>
</template>
<script setup lang="ts">
  import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import ToolManageService from '@service/tool-manage';

  import { DateRange } from '@blueking/date-picker';

  import { formatDate } from '@utils/assist/timestamp-conversion';

  import useMessage from '@/hooks/use-message';
  import useRequest from '@/hooks/use-request';

  import { getConcreteSceneId } from '@utils/assist/scene-system-params';

  import { useToolManageContext } from '@views/tool-manage-shared/context';

  import ShowTooltipsText from '@components/show-tooltips-text/index.vue';

  import GameLinkedSelect from '@views/tools/api-tool/components/game-linked-select.vue';
  import ReportPreviewDrawer from '@views/tools/api-tool/components/report-preview-drawer.vue';
  import ToolTimeRangePicker from '@views/tools/api-tool/components/tool-time-range-picker.vue';
  import { formatTimeRangeFieldLabel, isTimeRangeCategory } from '@views/tools/tools-square/utils/time-range-value';
  import { attachmentsToFiles, isRunningStatus, saveAttachment } from '@views/tools/api-tool/execution-map';
  import { executionListOrigin, publishExecutionDetail, subscribeExecutionDetail } from '@views/tools/api-tool/execution-sync';
  import { clearDownstream } from '@views/tools/api-tool/selector-link';
  import { type ResultFile } from '@views/tools/api-tool/ui-extension';

  interface FormItem {
    display_name: string;
    description: string;
    required:string;
    field_category: string;
    default_value?: any;
    time_range?: any;
    var_name: string;
    raw_name: string;
    is_show: boolean | string;
    position: string;
    split_config?: {
      start_field?: string;
      end_field?: string;
      start_display_name?: string;
      end_display_name?: string;
    };
    start_display_name?: string;
    end_display_name?: string;
    selector_binding?: { mode?: 'all' | 'by_person'; source_raw_name?: string };
  }

  const fieldLabel = (item: FormItem) => {
    if (isTimeRangeCategory(item.field_category)) {
      return formatTimeRangeFieldLabel(item) || item.display_name || item.var_name || item.raw_name;
    }
    return item.display_name === '' ? item.var_name : `${item.display_name}(${item.var_name})`;
  };
  interface Props {
    apiConfig: Record<string, any>,
    isParams: boolean,
    authList:Array<{
      id: string,
      name: string
    }>,
    isSuccess: boolean,
    responseMode?: 'sync' | 'async',
    toolUid?: string,
    getDraftConfig?: () => Record<string, any>,
    pollExtras?: Array<{ name: string; value: string }>,
  }
  interface Exposes {
    init: (data: FormItem[]) => void;
    open: (data: FormItem[], resumeId?: string) => void;
    runningExecutionId: () => string;
    isProcessing: () => boolean;
    requestSample: (data: FormItem[], payload?: { stage?: 'submit' | 'poll'; taskId?: string; values?: Record<string, unknown> }) => Promise<unknown> | undefined;
    clearPreview: () => void;
  }

  interface Emits {
    (e: 'deBugDone', id: string, is: boolean, executionId?: string, resultKind?: 'json' | 'files' | 'mixed', conditions?: Array<{ label: string; value: string; hidden: boolean }>): void;
    (e: 'debugStart'): void;
    (e: 'sample', payload: unknown): void;
  }

  const props = defineProps<Props>();
  const toolManageScope = useToolManageContext().scope;
  const emits = defineEmits<Emits>();
  const isErr = ref(false);
  const isNoSuccess = ref(false);
  const failureMessage = ref('');
  const isDebug = ref(false);
  const isNOJson = ref(false);
  const { t } = useI18n();
  const { messageSuccess, messageError } = useMessage();
  const responseOpen = ref(false);
  const responsePhases = ['empty', 'settled-empty', 'processing', 'failed', 'json', 'files'] as const;
  const responsePhase = ref<(typeof responsePhases)[number]>('empty');
  let debugSeq = 0;
  const resultFiles = ref<ResultFile[]>([]);
  const debugStage = ref<'submit' | 'poll' | 'full'>('full');
  const pollTaskId = ref('');
  let pollTimer = 0;
  const processing = ref(false);
  const runningExecutionId = ref('');
  const sampleOnly = ref(false);
  const reportShow = ref(false);
  const previewFile = ref<ResultFile | null>(null);
  const formRef = ref();
  const isShow = ref(false);
  const designMode = ref(new URLSearchParams(window.location.search).get('debug_preview') === '1');
  const designAccount = ref('');
  const designBusiness = computed(() => (designAccount.value ? '146（146b）' : '146（146a）'));
  const formModel = ref<Record<string, any>>({});
  const lastDebugValues = ref<{ uid: string; values: Record<string, any> } | null>(null);
  const rules = ref({});

  const list = ref<FormItem[]>([]);

  const result = ref();
  const MouseEnterTimeRange = ref<string| null>(null);

  const handleMouseEnterTimeRange = (e: string) => {
    MouseEnterTimeRange.value = e;
  };
  const handleMouseLeaveTimeRange = () => {
    MouseEnterTimeRange.value = null;
  };

  // 时间组件删除
  const handleDeleteTimeRange = (rawName: string) => {
    formModel.value[rawName] = [];
  };
  const {
    run: fetchToolsDebug,
  } = useRequest(ToolManageService.fetchToolsDebug, {
    defaultValue: {},
    onSuccess: () => {
    },
  });

  const handleIsShow = (val: boolean | string) => val === true || val === 'true';
  // 处理表单字段值转换
  const processFieldValue = (field: FormItem) => {
    const value = formModel.value[field.raw_name];

    if (field.field_category === 'time_range_select' || field.field_category === 'time-ranger') {
      const date = new DateRange(value, 'YYYY-MM-DD HH:mm:ss', window.timezone);
      const start = date.startDate?.valueOf();
      const end = date.endDate?.valueOf();
      if (typeof start === 'number' && typeof end === 'number') {
        return [Math.trunc(start), Math.trunc(end)];
      }
      return [date.startDisplayText, date.endDisplayText];
    }

    if (field.field_category === 'time_select' || field.field_category === 'time-picker') {
      return formatDate(value);
    }
    if (field.field_category === 'number_input') {
      if (value === '' || value === null || value === undefined) return value;
      const numeric = typeof value === 'number' ? value : Number(value);
      return Number.isFinite(numeric) ? numeric : value;
    }
    if (field.field_category === 'single_person_select') {
      const one = Array.isArray(value) ? value[0] : value;
      if (!one) return '';
      if (typeof one === 'string') return one;
      return one.id
        || one.bk_username
        || one.username
        || one.login_name
        || one.name
        || one.display_name
        || '';
    }
    if (field.field_category === 'person_select') {
      let arr: any[] = [];
      if (Array.isArray(value)) {
        arr = value;
      } else if (value) {
        arr = [value];
      }
      const normalized = arr
        .map((u) => {
          if (!u) return '';
          if (typeof u === 'string') return u;
          return u.id
            || u.bk_username
            || u.username
            || u.login_name
            || u.name
            || u.display_name
            || '';
        })
        .filter(Boolean);
      return normalized.join(',');
    }
    return value;
  };

  // 构建调试请求参数
  const buildDebugParams = () => list.value.flatMap((field) => {
    const value = processFieldValue(field);
    if (!isParamRequired(field.required) && isBlankValue(value)) return [];
    return [{ raw_name: field.raw_name, value }];
  });

  const sentConditions = () => list.value.map((field) => {
    const hidden = !handleIsShow(field.is_show);
    const raw = processFieldValue(field);
    const value = raw == null || raw === ''
      ? ''
      : Array.isArray(raw) ? raw.join(',') : String(raw);
    return {
      label: fieldLabel(field),
      value: hidden ? '' : value,
      hidden,
    };
  });

  // 处理调试响应结果
  const showFiles = (files: ResultFile[]) => {
    resultFiles.value = files;
    responsePhase.value = files.length ? 'files' : 'json';
    isDebug.value = true;
  };

  const toPrettyJson = (payload: unknown) => {
    if (typeof payload === 'string') {
      try {
        return JSON.stringify(JSON.parse(payload), null, 2);
      } catch {
        return payload;
      }
    }
    try {
      return JSON.stringify(payload ?? {}, null, 2);
    } catch {
      return String(payload);
    }
  };

  const finishSuccess = (payload: unknown, executionId = '') => {
    runningExecutionId.value = '';
    messageSuccess('调试成功');
    isErr.value = false;
    isNoSuccess.value = false;
    isNOJson.value = false;
    failureMessage.value = '';
    processing.value = false;
    result.value = toPrettyJson(payload ?? {});
    const hasJson = payload !== undefined && payload !== null && payload !== ''
      && !(typeof payload === 'object' && !Array.isArray(payload) && Object.keys(payload as object).length === 0)
      && !(Array.isArray(payload) && payload.length === 0);
    responsePhase.value = !hasJson && resultFiles.value.length === 0
      ? 'settled-empty'
      : (resultFiles.value.length ? 'files' : 'json');
    if (!hasJson && resultFiles.value.length === 0) result.value = '';
    const resultKind = resultFiles.value.length ? (hasJson ? 'mixed' : 'files') : 'json';
    emits('deBugDone', result.value, true, executionId, resultKind, sentConditions());
  };

  const finishFailure = (reason: string) => {
    runningExecutionId.value = '';
    processing.value = false;
    isErr.value = true;
    isNoSuccess.value = false;
    failureMessage.value = '';
    responsePhase.value = 'failed';
    result.value = reason;
    emits('deBugDone', '', false, '', 'json', sentConditions());
  };

  const pollExecution = async (executionId: string) => {
    const seq = debugSeq;
    window.clearTimeout(pollTimer);
    try {
      const detail = await ToolManageService.fetchExecutionDetail(executionId);
      if (seq !== debugSeq) return;
      resultFiles.value = attachmentsToFiles(detail?.attachments || []);
      const published = publishExecutionDetail(detail);
      if (!published) {
        if (processing.value && isRunningStatus(detail?.status)) {
          pollTimer = window.setTimeout(() => {
            if (seq !== debugSeq) return;
            pollExecution(executionId);
          }, 5000);
        }
        return;
      }
      if (!processing.value) return;
      if (isRunningStatus(detail?.status)) {
        responsePhase.value = 'processing';
        processing.value = true;
        pollTimer = window.setTimeout(() => {
          if (seq !== debugSeq) return;
          pollExecution(executionId);
        }, 5000);
        return;
      }
      if (detail?.status === 'succeeded') {
        finishSuccess(detail.result, executionId);
        return;
      }
      finishFailure(detail?.message || '调试失败');
    } catch (error: any) {
      if (seq !== debugSeq) return;
      finishFailure(error?.message || '调试记录读取失败');
    }
  };

  const handleDebugResponse = (res: any) => {
    const body = res?.data || {};
    if (sampleOnly.value || debugStage.value === 'submit' || debugStage.value === 'poll') {
      sampleOnly.value = false;
      const sample = body.result ?? body;
      const files = attachmentsToFiles(body.attachments || []);
      if (body.http_status && body.http_status >= 400) {
        emits('sample', null);
        const upstreamText = [res?.message, body?.message]
          .find(item => typeof item === 'string' && item.trim()) || '';
        // 三方状态含 403 只展示外层 message，不按审计权限申请处理。
        messageError(upstreamText || '发送请求失败');
        return;
      }
      if (files.length) showFiles(files);
      emits('sample', sample);
      result.value = toPrettyJson(sample ?? {});
      responsePhase.value = files.length ? 'files' : 'json';
      return;
    }
    if (body.execution_id && (body.response_mode === 'async' || isRunningStatus(body.status))) {
      runningExecutionId.value = body.execution_id;
      responsePhase.value = 'processing';
      processing.value = true;
      pollExecution(body.execution_id);
      return;
    }
    if (res && res.data) {
      switch (res.data.err_type) {
      case 'non_json_response':
        isErr.value = false;
        isNoSuccess.value = false;
        isNOJson.value = true;
        failureMessage.value = '';
        processing.value = false;
        result.value = toPrettyJson(res.data);
        responsePhase.value = 'failed';
        emits('deBugDone', '', false, '', 'json', sentConditions());
        break;
      case 'request_error':
        finishFailure('请求失败');
        break;
      case 'none':
        if (res.data.status_code !== 200) {
          isErr.value = false;
          isNoSuccess.value = true;
          isNOJson.value = false;
          processing.value = false;
          const upstreamText = [res?.message, res.data?.message]
            .find(item => typeof item === 'string' && item.trim()) || '';
          failureMessage.value = upstreamText || '工具调试接口失败';
          result.value = toPrettyJson(res.data);
          responsePhase.value = 'failed';
          emits('deBugDone', '', false, '', 'json', sentConditions());
        } else {
          resultFiles.value = attachmentsToFiles(res.data.attachments || []);
          finishSuccess(res.data.result, res.data.execution_id || '');
        }
        break;
      default: {
        const files = attachmentsToFiles(body.attachments || []);
        if (body.status === 'failed' || body.status === 'submit_unknown' || body.status === 'timed_out') {
          finishFailure(body.message || '调试失败');
        } else if (body.result || files.length) {
          if (files.length) resultFiles.value = files;
          finishSuccess(body.result, body.execution_id || '');
        } else {
          finishFailure('调试失败');
        }
      }
      }
    } else {
      finishFailure('调试失败');
    }
  };

  // 执行调试请求
  const formattedResult = computed(() => {
    if (!result.value) return '';
    if (typeof result.value === 'string') return result.value;
    return JSON.stringify(result.value, null, 2);
  });
  const failureBody = computed(() => (
    formattedResult.value && formattedResult.value !== failReason.value ? formattedResult.value : ''
  ));
  const failureSegments = computed(() => tokenizeJson(failureBody.value));
  const hasCopyableJson = (text: string) => {
    const trimmed = text.trim();
    return !!trimmed && trimmed !== '{}' && trimmed !== '[]' && trimmed !== 'null';
  };
  const canCopy = computed(() => {
    if (responsePhase.value === 'json' || responsePhase.value === 'files') {
      return hasCopyableJson(formattedResult.value);
    }
    if (responsePhase.value === 'failed') return hasCopyableJson(failureBody.value);
    return false;
  });
  const authLabel = computed(() => props.authList
    ?.find(item => item.id === props.apiConfig?.auth_config?.method)?.name || '服务端配置');
  const jsonSegments = computed(() => tokenizeJson(formattedResult.value));
  const failReason = computed(() => {
    if (isNOJson.value) return '工具目前仅支持解析Json格式的数据';
    if (isNoSuccess.value) return failureMessage.value || '工具调试接口失败';
    return typeof result.value === 'string' && result.value ? result.value : '调试失败';
  });
  const copyResult = async () => {
    if (!canCopy.value) return;
    try {
      await navigator.clipboard.writeText(formattedResult.value);
      messageSuccess('已复制');
    } catch {
      messageError('复制失败');
    }
  };
  const debugPeers = computed(() => list.value.map(item => ({
    ...item,
    value: formModel.value[item.raw_name] ?? item.default_value,
  })));
  const debugErrors = ref<Record<string, string>>({});
  const hiddenDefaultError = ref('');
  const isParamRequired = (required: unknown) => required === true || required === 'true';
  const isBlankValue = (value: unknown) => {
    if (Array.isArray(value)) {
      return value.length === 0 || value.every(item => item === '' || item === null || item === undefined);
    }
    if (typeof value === 'string') return value.trim() === '';
    if (typeof value === 'number') return false;
    return value === null || value === undefined;
  };
  watch(formModel, () => {
    if (!Object.keys(debugErrors.value).length) return;
    const next = { ...debugErrors.value };
    Object.keys(next).forEach((key) => {
      if (!isBlankValue(formModel.value[key])) delete next[key];
    });
    debugErrors.value = next;
  }, { deep: true });

  const openReport = (file: ResultFile) => {
    previewFile.value = file;
    reportShow.value = true;
  };
  const downloadingId = ref('');
  const downloadFile = async (file: ResultFile) => {
    if (downloadingId.value === file.id) return;
    downloadingId.value = file.id;
    try {
      const url = file.downloadUrl || file.url;
      if (url) {
        await saveAttachment(url, file.name);
        return;
      }
      if (file.content) {
        const blob = new Blob([file.content], { type: 'text/plain;charset=utf-8' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = file.name;
        link.click();
        URL.revokeObjectURL(link.href);
        return;
      }
      messageError('下载失败，请重试');
    } catch (error) {
      messageError(error instanceof Error ? error.message : '下载失败，请重试');
    } finally {
      downloadingId.value = '';
    }
  };

  const clearPreview = () => {
    debugSeq += 1;
    window.clearTimeout(pollTimer);
    runningExecutionId.value = '';
    result.value = '';
    failureMessage.value = '';
    resultFiles.value = [];
    isDebug.value = false;
    processing.value = false;
    previewFile.value = null;
    responsePhase.value = 'empty';
  };

  const executeDebugRequest = () => {
    const seq = ++debugSeq;
    window.clearTimeout(pollTimer);
    runningExecutionId.value = '';
    const isFullDebug = !sampleOnly.value && debugStage.value === 'full';
    if (isFullDebug) rememberDebugValues();
    isDebug.value = isFullDebug;
    processing.value = isFullDebug;
    responsePhase.value = isFullDebug ? 'processing' : 'empty';
    if (isFullDebug) emits('debugStart');
    result.value = null;
    failureMessage.value = '';
    resultFiles.value = [];

    const draft = props.getDraftConfig?.() || {};
    const config = {
      api_config: draft.api_config || props.apiConfig,
      input_variable: draft.input_variable || (props.isParams ? list.value : []),
      output_config: draft.output_config || {
        enable_grouping: false,
        groups: [],
        response_mode: props.responseMode || 'sync',
      },
    };
    if (sampleOnly.value && Array.isArray(config.input_variable)) {
      config.input_variable = config.input_variable.map((item: any) => (
        Object.prototype.hasOwnProperty.call(formModel.value, item.raw_name)
          ? { ...item, default_value: formModel.value[item.raw_name] }
          : item
      ));
    }
    const sceneId = toolManageScope === 'scene' ? getConcreteSceneId() : undefined;
    const params = buildDebugParams();
    const pollParams = debugStage.value === 'poll'
      ? (config.output_config?.polling?.poll_request?.parameters || [])
        .filter((item: any) => item?.name)
        .map((item: any) => ({
          position: item.position,
          name: item.name,
          value: item.source === 'task_id' ? pollTaskId.value : String(item.value ?? item.path ?? ''),
        }))
      : undefined;

    return fetchToolsDebug({
      tool_type: 'api',
      ...(props.toolUid ? { uid: props.toolUid } : {}),
      ...(sceneId ? { scene_id: sceneId } : {}),
      config,
      params: {
        debug_stage: debugStage.value,
        ...(props.isParams && debugStage.value !== 'poll' ? { tool_variables: params } : {}),
        ...(pollParams ? { poll_params: pollParams } : {}),
      },
    }).then((res) => {
      if (seq !== debugSeq) return;
      handleDebugResponse(res);
    })
      .catch((error: any) => {
        if (seq !== debugSeq) return;
        if (sampleOnly.value || debugStage.value === 'submit' || debugStage.value === 'poll') {
          emits('sample', null);
        }
        finishFailure(error?.message || '调试失败');
      })
      .finally(() => {
        if (seq !== debugSeq) return;
        if (!runningExecutionId.value) processing.value = false;
      });
  };

  // 调试
  const handleDebug = () => {
    const errors: Record<string, string> = {};
    const hiddenMissing: string[] = [];
    list.value.forEach((item) => {
      if (!isParamRequired(item.required)) return;
      const value = formModel.value[item.raw_name];
      if (!isBlankValue(value)) return;
      if (handleIsShow(item.is_show)) {
        errors[item.raw_name] = '不能为空';
        return;
      }
      hiddenMissing.push(fieldLabel(item));
    });
    debugErrors.value = errors;
    hiddenDefaultError.value = hiddenMissing.length ? `${hiddenMissing.join('、')}的默认值不能为空` : '';
    if (Object.keys(errors).length || hiddenMissing.length) return;
    responseOpen.value = true;
    debugStage.value = 'full';
    sampleOnly.value = false;
    executeDebugRequest();
  };

  const rememberDebugValues = () => {
    const values = JSON.parse(JSON.stringify(formModel.value));
    lastDebugValues.value = { uid: props.toolUid || '', values };
  };
  const savedDebugValues = () => {
    const saved = lastDebugValues.value;
    if (!saved || saved.uid !== (props.toolUid || '')) return {};
    return saved.values;
  };
  const debugHistoryScope = () => {
    if (toolManageScope !== 'scene') return { scope_type: '' };
    const sceneId = getConcreteSceneId();
    return {
      scope_type: 'scene',
      ...(sceneId ? { scope_id: String(sceneId) } : {}),
    };
  };
  const restoreFieldValue = (field: FormItem, value: unknown) => {
    if (field.field_category === 'single_person_select') {
      const text = Array.isArray(value) ? String(value[0] ?? '') : String(value ?? '');
      return text.split(',')[0].trim();
    }
    if (field.field_category === 'person_select') {
      if (Array.isArray(value)) return value.map(item => String(item)).filter(Boolean);
      const text = String(value ?? '').trim();
      return text ? text.split(',').map(item => item.trim()).filter(Boolean) : [];
    }
    if (field.field_category === 'time_range_select' || field.field_category === 'time-ranger') {
      return Array.isArray(value) ? value.slice(0, 2) : [];
    }
    return value;
  };
  let restoreTicket = 0;
  const restoreFromLatestExecution = async (data: FormItem[]) => {
    if (!props.toolUid || Object.keys(savedDebugValues()).length) return;
    const ticket = restoreTicket + 1;
    restoreTicket = ticket;
    try {
      const result = await ToolManageService.fetchExecutions({
        source: 'debug',
        tool_uid: props.toolUid,
        ...debugHistoryScope(),
        page: 1,
        page_size: 1,
      });
      if (ticket !== restoreTicket || !isShow.value) return;
      const row = Array.isArray(result?.results) ? result.results[0] : undefined;
      const summary = Array.isArray(row?.input_summary) ? row.input_summary : [];
      const saved = { ...savedDebugValues() };
      summary.forEach((item: { raw_name?: string; refillable?: boolean; hidden?: boolean; value?: unknown }) => {
        if (!item?.refillable || item.hidden === true || !item.raw_name) return;
        if (Object.prototype.hasOwnProperty.call(saved, item.raw_name)) return;
        const field = data.find(entry => entry.raw_name === item.raw_name);
        if (!field) return;
        const current = formModel.value[field.raw_name];
        if (!isBlankValue(current)) return;
        const next = restoreFieldValue(field, item.value);
        if (isBlankValue(next)) return;
        formModel.value[field.raw_name] = next;
        saved[field.raw_name] = next;
      });
      if (Object.keys(saved).length) {
        lastDebugValues.value = { uid: props.toolUid, values: saved };
      }
    } catch (error: any) {
      if (error?.code === 'CANCEL') return;
    }
  };
  const initWithData = (data: FormItem[]) => {
    isShow.value = true;
    list.value = JSON.parse(JSON.stringify(data));
    const saved = savedDebugValues();
    formModel.value = data.reduce((obj: Record<string, any>, item: Record<string, any>) => {
      const preset = item.field_category === 'time_range_select' || item.field_category === 'time-ranger'
        ? item.time_range
        : item.default_value;
      // eslint-disable-next-line no-param-reassign
      obj[item.raw_name] = Object.prototype.hasOwnProperty.call(saved, item.raw_name)
        ? saved[item.raw_name]
        : preset;
      return obj;
    }, {});
  };
  // 关闭初始化数据
  const handleClose = () => {
    if (props.isSuccess) {
      return;
    }
    isShow.value = false;
    list.value = [];
    formModel.value = {};
    isErr.value = false;
    isNoSuccess.value = false;
    result.value = '';
    isDebug.value = false;
    isNOJson.value = false;
  };
  const requestSample = (data: FormItem[], payload?: { stage?: 'submit' | 'poll'; taskId?: string; values?: Record<string, unknown> }) => {
    sampleOnly.value = true;
    debugStage.value = payload?.stage || 'submit';
    pollTaskId.value = payload?.taskId || '';
    if (debugStage.value === 'poll' && !pollTaskId.value) return Promise.resolve();
    list.value = JSON.parse(JSON.stringify(data));
    const typed = payload?.values || {};
    const dialogValue = (item: FormItem) => {
      const keys = [item.var_name, item.raw_name, `${item.var_name || ''}${item.position || ''}`];
      const matched = keys.find(key => key && Object.prototype.hasOwnProperty.call(typed, key));
      return matched ? typed[matched] : undefined;
    };
    formModel.value = list.value.reduce((model: Record<string, any>, item) => {
      const fromDialog = dialogValue(item);
      const preset = item.field_category === 'time_range_select' || item.field_category === 'time-ranger'
        ? (item as FormItem & { time_range?: unknown }).time_range
        : item.default_value;
      const next = fromDialog !== undefined ? fromDialog : preset;
      model[item.raw_name] = next;
      if (fromDialog !== undefined) item.default_value = next;
      return model;
    }, {});
    if (debugStage.value !== 'poll' && list.value.some(item => (
      isParamRequired(item.required) && isBlankValue(formModel.value[item.raw_name])
    ))) {
      return Promise.resolve();
    }
    return executeDebugRequest();
  };

  const stopExecutionSync = subscribeExecutionDetail((detail, origin) => {
    if (origin === executionListOrigin) return;
    if (String(detail?.execution_id || '') !== runningExecutionId.value || !processing.value) return;
    if (isRunningStatus(detail?.status)) return;
    window.clearTimeout(pollTimer);
    if (detail?.status === 'succeeded') finishSuccess(detail.result, runningExecutionId.value);
    else finishFailure(detail?.message || '调试失败');
  });

  onUnmounted(() => {
    stopExecutionSync();
    window.clearTimeout(pollTimer);
  });

  const syncLinkedValue = (rawName: string) => {
    list.value = clearDownstream(list.value.map(item => ({
      ...item,
      value: formModel.value[item.raw_name],
    })), rawName).map((item) => {
      formModel.value[item.raw_name] = item.value ?? item.default_value;
      const next = { ...item } as FormItem & { value?: unknown };
      delete next.value;
      return next;
    });
  };

  const resetFreshDebug = () => {
    window.clearTimeout(pollTimer);
    runningExecutionId.value = '';
    processing.value = false;
    responseOpen.value = false;
    responsePhase.value = 'empty';
    result.value = '';
    resultFiles.value = [];
    isErr.value = false;
    isNoSuccess.value = false;
    isDebug.value = false;
    isNOJson.value = false;
    failureMessage.value = '';
    debugErrors.value = {};
    hiddenDefaultError.value = '';
  };

  const open = (data: FormItem[], resumeId = '') => {
    initWithData(data);
    restoreFromLatestExecution(data);
    if (!resumeId) return;
    responseOpen.value = true;
    emits('debugStart');
    if (processing.value && runningExecutionId.value === resumeId) return;
    window.clearTimeout(pollTimer);
    runningExecutionId.value = resumeId;
    responseOpen.value = true;
    responsePhase.value = 'processing';
    processing.value = true;
    isErr.value = false;
    failureMessage.value = '';
    pollExecution(resumeId);
  };

  defineExpose<Exposes>({
    init(data: FormItem[]) {
      resetFreshDebug();
      initWithData(data);
      restoreFromLatestExecution(data);
    },
    open,
    runningExecutionId: () => runningExecutionId.value,
    isProcessing: () => processing.value,
    requestSample,
    clearPreview,
  });

  const tokenizeJson = (source: string) => {
    const segments: Array<{ text: string; kind: string }> = [];
    const pattern = /"(?:\\.|[^"\\])*"(?:\s*:)?/g;
    let cursor = 0;
    source.replace(pattern, (match, offset) => {
      if (offset > cursor) segments.push({ text: source.slice(cursor, offset), kind: 'json-plain' });
      const isKey = match.trimEnd().endsWith(':');
      const colon = isKey ? match.match(/\s*:$/)?.[0] || ':' : '';
      const body = isKey ? match.slice(0, match.length - colon.length) : match;
      segments.push({ text: body, kind: isKey ? 'json-key' : 'json-string' });
      if (colon) segments.push({ text: colon, kind: 'json-plain' });
      cursor = offset + match.length;
      return match;
    });
    if (cursor < source.length) segments.push({ text: source.slice(cursor), kind: 'json-plain' });
    return segments;
  };

  onMounted(() => {
    if (designMode.value) isShow.value = true;
  });

</script>

<style lang="postcss" scoped>
.debug-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 24px;
  padding: 24px 40px;
  overflow: auto;
}

.debug-body :deep(.bk-form-item) {
  margin-bottom: 0;
}

.debug-body .example {
  display: flex;
  flex-direction: column;
  gap: 24px;
  padding-top: 0;
}

.debug-body :deep(.bk-form-label) {
  height: auto;
  padding: 0;
  margin-bottom: 6px;
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-color-neutral-3);
}

.debug-body :deep(.bk-form-content) {
  position: relative;
  margin: 0;
  line-height: 20px;
}

.debug-field-error {
  position: absolute;
  top: 100%;
  left: 0;
  font-size: 12px;
  line-height: 16px;
  color: var(--bk-theme-status-danger-text);
}

.debug-field-error.is-static {
  position: static;
}

.debug-body :deep(.bk-form-item.is-error .bk-input),
.debug-body :deep(.bk-form-item.is-error .bk-select-trigger),
.debug-body :deep(.bk-form-item.is-error .tags-container),
.debug-body :deep(.bk-form-item.is-error .bk-date-picker-editor) {
  border-color: var(--bk-theme-status-danger-text);
}

.request-panel {
  display: flex;
  flex-direction: column;
  padding: 12px 0;
  background: var(--bk-theme-color-neutral-9);
  border-radius: var(--bk-theme-radius-8);
}

.request-row {
  display: flex;
  gap: 8px;
  padding: 6px 0;
  font-size: 12px;
  line-height: 20px;
}

.request-row span:first-child {
  flex: none;
  width: 84px;
  color: var(--bk-theme-color-neutral-3);
  text-align: right;
}

.request-row span:last-child {
  flex: 1;
  min-width: 0;
  color: var(--bk-theme-text-strong);
  word-break: break-all;
}

button.debug-submit {
  width: 88px;
  height: 32px;
  padding: 0 16px;
  font-size: 14px;
  line-height: 22px;
  color: var(--bk-theme-color-neutral-11);
  cursor: pointer;
  background: var(--bk-theme-color-brand-2);
  border: 0;
  border-radius: var(--bk-theme-radius-6);
}

.bk-button.debug-submit,
.debug-body :deep(.bk-button.debug-submit.is-loading) {
  flex: none;
  align-self: flex-start;
  width: 88px !important;
  min-width: 88px !important;
  height: 32px !important;
  padding: 0 16px;
}

.debug-submit.is-disabled,
.debug-submit:disabled {
  color: var(--bk-theme-color-neutral-11);
  cursor: not-allowed;
  background: var(--bk-theme-color-neutral-6);
}

.design-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.design-label {
  display: flex;
  gap: 2px;
  align-items: center;
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-color-neutral-3);
}

.design-label span {
  color: var(--bk-theme-color-danger-1);
}

.design-control {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 32px;
  padding: 0 8px;
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-color-neutral-3);
  background: var(--bk-theme-color-neutral-11);
  border: 1px solid var(--bk-theme-color-neutral-6);
  border-radius: var(--bk-theme-radius-6);
}

.design-control.is-placeholder {
  color: var(--bk-theme-color-neutral-5);
  cursor: pointer;
}

.design-control :deep(.audit-icon) {
  font-size: 12px;
  color: var(--bk-theme-color-neutral-4);
}

.design-tag {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  background: var(--bk-theme-color-neutral-8);
  border-radius: var(--bk-theme-radius-4);
}

.design-tag :deep(.audit-icon) {
  font-size: 12px;
}

.response-panel {
  padding: 12px 24px 24px;
  background: var(--bk-theme-color-neutral-11);
  box-shadow: 0 -4px 6px rgb(0 0 0 / 8%);
}

.response-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 24px;
  cursor: pointer;
}

.response-head-title {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  font-size: 14px;
  font-weight: 700;
  line-height: 22px;
  color: var(--bk-theme-color-neutral-3);
}

.response-head-title :deep(.audit-icon) {
  font-size: 14px;
}

.response-head-title :deep(.is-collapsed) {
  transform: rotate(-90deg);
}

.response-copy-wrap {
  display: inline-flex;
}

.response-copy-wrap.is-disabled {
  cursor: not-allowed;
}

.response-copy-wrap.is-disabled .response-copy {
  pointer-events: none;
}

.response-copy {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  padding: 0;
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-color-neutral-5);
  cursor: pointer;
  background: transparent;
  border: 0;
}

.response-copy :deep(.audit-icon) {
  font-size: 16px;
}

.response-copy :deep(svg) {
  width: 16px;
  height: 16px;
}

.response-copy.is-ready {
  color: var(--bk-theme-color-brand-2);
}

.response-body {
  padding-top: 12px;
}

.response-state {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: center;
  text-align: center;
}

.response-empty-image {
  display: block;
  width: 220px;
  height: 100px;
}

.response-empty-title {
  font-size: 14px;
  line-height: 22px;
  color: var(--bk-theme-text-strong);
}

.response-empty-desc,
.response-process-desc,
.response-fail-desc {
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-color-neutral-3);
}

.response-fail-desc {
  font-size: 14px;
  line-height: 22px;
}

.response-process-title,
.response-fail-title {
  font-size: 16px;
  font-weight: 700;
  line-height: 24px;
}

.response-process-title {
  color: var(--bk-theme-color-neutral-3);
}

.response-fail-title {
  color: var(--bk-theme-text-strong);
}

.response-spinner {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  overflow: hidden;
  font-size: 48px;
  line-height: 1;
  color: var(--bk-theme-color-brand-2);
  animation: debug-spin 1s linear infinite;
}

.response-spinner :deep(svg) {
  width: 48px;
  height: 48px;
}

.response-fail-mark {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  color: var(--bk-theme-color-neutral-11);
  background: var(--bk-theme-color-danger-1);
  border-radius: 50%;
}

.response-fail-mark span {
  display: block;
  font-size: 28px;
  line-height: 1;
}

.response-files {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.response-file {
  display: flex;
  gap: 4px;
  align-items: center;
  padding: 12px 16px;
  cursor: pointer;
  background: linear-gradient(90deg, var(--bk-theme-color-brand-6), var(--bk-theme-color-brand-7));
  border: 1px solid var(--bk-theme-color-brand-4);
  border-radius: var(--bk-theme-radius-8);
}

.response-file.is-download {
  cursor: default;
  background: linear-gradient(90deg, var(--bk-theme-color-neutral-9), var(--bk-theme-color-neutral-11));
  border-color: var(--bk-theme-color-neutral-7);
}

.response-file-main {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  overflow: hidden;
}

.response-file-name {
  min-width: 0;
  overflow: hidden;
  font-size: 14px;
  font-weight: 700;
  line-height: 22px;
  color: var(--bk-theme-color-neutral-2);
}

.response-file-desc {
  min-width: 0;
  overflow: hidden;
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-text-weak);
}

.response-file-arrow {
  flex: none;
  font-size: 16px;
  color: var(--bk-theme-color-neutral-3);
  transform: rotate(90deg);
}

.response-file-download {
  display: inline-flex;
  flex: none;
  gap: 6px;
  align-items: center;
  height: 32px;
  padding: 0 16px;
  font-size: 14px;
  line-height: 22px;
  color: var(--bk-theme-color-neutral-3);
  cursor: pointer;
  background: var(--bk-theme-color-neutral-11);
  border: 1px solid var(--bk-theme-color-neutral-6);
  border-radius: var(--bk-theme-radius-6);
}

.json-view {
  max-height: 428px;
  padding: 12px 16px;
  overflow: auto;
  background: var(--bk-theme-color-neutral-10);
  border-radius: var(--bk-theme-radius-8);
  scrollbar-color: var(--bk-theme-color-neutral-6) transparent;
  scrollbar-width: thin;
}

.json-view::-webkit-scrollbar {
  width: 6px;
}

.json-view::-webkit-scrollbar-thumb {
  background: var(--bk-theme-color-neutral-6);
  border-radius: 999px;
}

.response-fail {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.json-view pre {
  margin: 0;
  font-family: "JetBrains Mono", Consolas, monospace;
  font-size: 12px;
  line-height: 18px;
  color: var(--bk-theme-color-neutral-3);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.json-view :deep(.json-key) {
  color: #92278f;
}

.json-view :deep(.json-string) {
  color: #1b8045;
}

@keyframes debug-spin {
  to {
    transform: rotate(360deg);
  }
}

.response-title {
  display: flex;
  gap: var(--bk-theme-space-8);
  align-items: center;
  cursor: pointer;
}

.info {
  padding: var(--bk-theme-space-16);

  .info-concent {
    display: flex;
    flex-direction: column;
    padding: var(--bk-theme-space-12);
    margin-top: var(--bk-theme-space-12);
    font-size: 12px;
    line-height: 20px;
    letter-spacing: 0;
    color: var(--bk-theme-text-default);
    background-color: var(--bk-theme-surface-subtle);

    .info-concent-item {
      display: flex;
      margin-bottom: var(--bk-theme-space-12);

      .info-concent-item-left {
        width: 60px;
        margin-right: var(--bk-theme-space-8);
        text-align: right;
      }

      .info-concent-item-value {
        word-break: break-all;
        white-space: normal;
        flex: 1;
        overflow-wrap: break-word;
      }
    }

  }
}

.title {
  padding-bottom: var(--bk-theme-space-12);
  font-size: 14px;
  font-weight: 700;
  line-height: 22px;
  letter-spacing: 0;
  color: var(--bk-theme-text-default);
}

.example {
  padding-top: 0;
}

.params {
  padding: var(--bk-theme-space-16);
}

.result {
  margin-top: var(--bk-theme-space-12);

  .json-result {
    padding: var(--bk-theme-space-16);
    margin: 0;
    font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
    font-size: 12px;
    line-height: 1.5;
    color: var(--bk-theme-text-default);
    word-break: break-word;
    word-wrap: break-word;
    overflow-wrap: break-word;
    white-space: pre-wrap;
    background-color: var(--bk-theme-surface-subtle);
    border-radius: var(--bk-theme-tag-radius);
  }
}

.err {
  height: 32px;
  padding-right: var(--bk-theme-space-12);
  padding-left: var(--bk-theme-space-12);
  margin-top: var(--bk-theme-space-4);
  line-height: 32px;background: var(--bk-theme-fill-danger);
  border-radius: var(--bk-theme-tag-radius);

  .alert {
    margin-right: var(--bk-theme-space-4);
    font-size: 14px;
    color: var(--bk-theme-color-danger-2);
  }
}

.data-structure {
  padding: var(--bk-theme-space-16);background: var(--bk-theme-surface-subtle);
  border: 1px solid var(--bk-theme-border-default);
  border-radius: var(--bk-theme-tag-radius);

  .data-header {
    padding-bottom: var(--bk-theme-space-8);
    margin-bottom: var(--bk-theme-space-16);
    border-bottom: 1px solid var(--bk-theme-border-default);

    .tool-type {
      font-size: 14px;
      font-weight: 600;
      color: var(--bk-theme-text-strong);
    }
  }

  .data-content {
    .data-section {
      margin-bottom: var(--bk-theme-space-16);

      .section-title {
        padding-left: var(--bk-theme-space-8);
        margin-bottom: var(--bk-theme-space-8);
        font-size: 13px;
        font-weight: 600;
        color: var(--bk-theme-text-default);
        border-left: 3px solid var(--bk-theme-color-brand-2);
      }

      .data-row {
        display: flex;
        padding: var(--bk-theme-space-6) var(--bk-theme-space-8);
        margin-bottom: var(--bk-theme-space-8);
        background: white;
        border-radius: var(--bk-theme-tag-radius);
        align-items: flex-start;

        .label {
          min-width: 80px;
          font-size: 12px;
          font-weight: 500;
          color: var(--bk-theme-text-default);
        }

        .value {
          margin-left: var(--bk-theme-space-12);
          font-size: 12px;
          font-weight: 600;
          color: var(--bk-theme-text-strong);
        }

        .sql-code {
          padding: var(--bk-theme-space-4) var(--bk-theme-space-8);
          font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
          font-size: 11px;
          color: var(--bk-theme-text-strong);
          word-break: break-word;
          word-wrap: break-word;
          overflow-wrap: break-word;
          white-space: pre-wrap;
          background: var(--bk-theme-surface-muted);
          border-radius: var(--bk-theme-tag-radius);
          flex: 1;
        }
      }
    }

    .results-preview {
      .result-item {
        display: flex;
        padding: var(--bk-theme-space-8);
        margin-bottom: var(--bk-theme-space-8);
        background: white;
        border: 1px solid var(--bk-theme-border-default);
        border-radius: var(--bk-theme-tag-radius);
        align-items: flex-start;

        .result-index {
          min-width: 30px;
          margin-right: var(--bk-theme-space-8);
          font-size: 11px;
          font-weight: 500;
          color: var(--bk-theme-text-weak);
        }

        .result-content {
          margin: 0;
          font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
          font-size: 11px;
          color: var(--bk-theme-text-strong);
          word-break: break-word;
          word-wrap: break-word;
          overflow-wrap: break-word;
          white-space: pre-wrap;
          flex: 1;
        }
      }

      .more-results {
        padding: var(--bk-theme-space-8);
        font-size: 11px;
        color: var(--bk-theme-text-weak);
        text-align: center;
        background: var(--bk-theme-surface-muted);
        border-radius: var(--bk-theme-tag-radius);
      }
    }
  }
}

.no-data {
  padding: var(--bk-theme-space-32);
  font-size: 14px;
  color: var(--bk-theme-text-weak);
  text-align: center;background: var(--bk-theme-surface-subtle);
  border: 1px dashed var(--bk-theme-border-default);
  border-radius: var(--bk-theme-tag-radius);
}

.delete-fill-btn {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 1000;
  color: var(--bk-theme-border-strong);

  &:hover {
    color: var(--bk-theme-text-weak);
    cursor: pointer;
  }
}
</style>
<style  lang="postcss">
.jv-push {
  .open {
    background-color: transparent;  /* 透明背景 */
  }}

/*
  bk-sideslider 在内容高于视口时会给 .bk-modal-content 写死 height / overflow / scrollbar-gutter。
  高度一变，ResizeObserver 又按新高度重算，滚动开关来回翻转，JSON 区域就闪并且滚不下去。
  这里把调试侧栏锁成「标题以下剩余高度」，滚动只发生在 JSON 区域。
*/
.api-debug-sideslider .bk-modal-body {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.api-debug-sideslider .bk-modal-header,
.api-debug-sideslider .bk-modal-footer {
  flex: none;
}

.api-debug-sideslider .bk-modal-content {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  height: auto !important;
  max-height: none !important;
  min-height: 0;
  overflow: hidden !important;
  scrollbar-gutter: auto !important;
}

.api-debug-sideslider .bk-modal-content > div {
  display: flex !important;
  flex: 1 1 auto;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 0;
}

.api-debug-sideslider .bk-sideslider-content {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.bk-sideslider-content:has(.debug-body) {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 52px);
  padding: 0;
}

.bk-modal-wrapper:has(.debug-body) .bk-sideslider-title {
  font-size: 16px;
  font-weight: 400;
  line-height: 24px;
  color: var(--bk-theme-color-neutral-2);
}
</style>

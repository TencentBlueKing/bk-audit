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
    :width="640">
    <div
      ref="debugShellRef"
      class="debug-shell"
      :class="{ 'is-response-open': responseOpen }">
    <div class="debug-body">
      <div class="request-panel">
        <div class="request-row">
          <span>URL：</span>
          <span>{{ designMode ? 'https://mock.invalid/employee-behavior' : (displayApi.url || 'https://mock.invalid/employee-behavior') }}</span>
        </div>
        <div class="request-row">
          <span>请求方法：</span>
          <span>{{ designMode ? 'POST' : (displayApi.method || 'POST') }}</span>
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
      <div class="debug-actions">
        <span
          class="debug-action-wrap"
          :class="{ 'is-busy': processing }">
          <bk-button
            class="debug-submit"
            :class="{ 'is-busy': processing }"
            :disabled="designMode && !designAccount"
            :loading="processing"
            theme="primary"
            @click="handleDebug">
            {{ t('调试') }}
          </bk-button>
        </span>
        <bk-button
          class="w88"
          :disabled="processing"
          @click="handleReset">
          {{ t('重置') }}
        </bk-button>
      </div>
    </div>
    <div
      class="response-panel"
      :class="responseOpen ? 'is-open' : 'is-collapsed'">
      <div
        class="response-head"
        @click="toggleResponse">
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
    </div>
    <report-preview-drawer
      :file="previewFile"
      :is-show="reportShow"
      @update:is-show="reportShow = $event" />
  </bk-sideslider>
</template>
<script setup lang="ts">
  import { cloneDeep } from 'lodash';
  import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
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
  import { getSearchItemDefaultValue } from '@views/tools/tools-square/utils/search-item-default';
  import { formatTimeRangeFieldLabel, isTimeRangeCategory } from '@views/tools/tools-square/utils/time-range-value';
  import { attachmentsToFiles, isRunningStatus, saveAttachment } from '@views/tools/api-tool/execution-map';
  import { publishExecutionDetail } from '@views/tools/api-tool/execution-sync';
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
    configChanged: boolean,
    isParams: boolean,
    authList:Array<{
      id: string,
      name: string
    }>,
    responseMode?: 'sync' | 'async',
    toolUid?: string,
    getDraftConfig?: () => Record<string, any>,
    pollExtras?: Array<{ name: string; value: string }>,
  }
  interface Exposes {
    open: (data: FormItem[]) => void;
    requestSample: (data: FormItem[], payload?: { stage?: 'submit' | 'poll'; taskId?: string; values?: Record<string, unknown> }) => Promise<unknown> | undefined;
  }

  interface Emits {
    (e: 'deBugDone', result: string, is: boolean, executionId?: string, resultKind?: 'json' | 'files' | 'mixed'): void;
    (e: 'debugStart'): void;
  }

  const props = defineProps<Props>();
  const toolManageScope = useToolManageContext().scope;
  const emits = defineEmits<Emits>();
  const isNoSuccess = ref(false);
  const failureMessage = ref('');
  const isNOJson = ref(false);
  const { t } = useI18n();
  const { messageSuccess, messageError, messageWarn } = useMessage();
  const responseOpen = ref(false);
  const responsePhases = ['empty', 'settled-empty', 'processing', 'failed', 'json', 'files'] as const;
  const responsePhase = ref<(typeof responsePhases)[number]>('empty');
  let debugSeq = 0;
  const resultFiles = ref<ResultFile[]>([]);
  let pollTimer = 0;
  const processing = ref(false);
  const runningExecutionId = ref('');
  const reportShow = ref(false);
  const previewFile = ref<ResultFile | null>(null);
  const formRef = ref();
  const debugShellRef = ref<HTMLElement>();
  const isShow = ref(false);
  const designMode = ref(new URLSearchParams(window.location.search).get('debug_preview') === '1');
  const designAccount = ref('');
  const designBusiness = computed(() => (designAccount.value ? '146（146b）' : '146（146a）'));
  const formModel = ref<Record<string, any>>({});
  // 只保留本次编辑中实际发送过的值，不缓存关闭抽屉前未发送的修改。
  const lastDebugValues = new Map<string, { type: string; value: unknown }>();
  const displayApi = ref<{ url?: string; method?: string; authMethod?: string }>({});
  let viewingExecution = false;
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
  const { run: fetchToolsDebug } = useRequest(ToolManageService.fetchToolsDebug, { defaultValue: {} });
  const { run: fetchSample } = useRequest(ToolManageService.fetchToolsDebug, { defaultValue: {} });

  const handleIsShow = (val: boolean | string) => val === true || val === 'true';
  // 处理表单字段值转换
  const processFieldValue = (field: FormItem, value: any) => {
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
  const buildDebugParams = (fields: FormItem[], values: Record<string, any>) => fields.flatMap((field) => {
    const value = processFieldValue(field, values[field.raw_name]);
    if (!isParamRequired(field.required) && isBlankValue(value)) return [];
    return [{ raw_name: field.raw_name, value }];
  });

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
    emits('deBugDone', result.value, true, executionId, resultKind);
  };

  const finishFailure = (reason: string) => {
    runningExecutionId.value = '';
    processing.value = false;
    isNoSuccess.value = false;
    failureMessage.value = '';
    responsePhase.value = 'failed';
    result.value = reason;
    emits('deBugDone', '', false);
  };

  const pollExecution = async (executionId: string) => {
    const seq = debugSeq;
    window.clearTimeout(pollTimer);
    try {
      const detail = await ToolManageService.fetchExecutionDetail(executionId);
      if (seq !== debugSeq) return;
      resultFiles.value = attachmentsToFiles(detail?.attachments || []);
      // 仅向历史视图广播本次任务；历史视图的查询不能反向驱动编辑态。
      publishExecutionDetail(detail);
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
        isNoSuccess.value = false;
        isNOJson.value = true;
        failureMessage.value = '';
        processing.value = false;
        result.value = toPrettyJson(res.data);
        responsePhase.value = 'failed';
        emits('deBugDone', '', false);
        break;
      case 'request_error':
        finishFailure('请求失败');
        break;
      case 'none':
        if (res.data.status_code !== 200) {
          isNoSuccess.value = true;
          isNOJson.value = false;
          processing.value = false;
          const upstreamText = [res?.message, res.data?.message]
            .find(item => typeof item === 'string' && item.trim()) || '';
          failureMessage.value = upstreamText || '工具调试接口失败';
          result.value = toPrettyJson(res.data);
          responsePhase.value = 'failed';
          emits('deBugDone', '', false);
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
    ?.find(item => item.id === displayApi.value.authMethod)?.name || '服务端配置');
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
  watch(responsePhase, () => {
    if (responseOpen.value) scrollDebugToResponseTitle();
  });
  watch(runningExecutionId, () => {
    if (responseOpen.value && responsePhase.value === 'processing') scrollDebugToResponseTitle();
  });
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

  const buildRequest = (
    stage: 'full' | 'submit' | 'poll',
    fields: FormItem[],
    values: Record<string, any>,
    taskId = '',
  ) => {
    const draft = props.getDraftConfig?.() || {};
    const config = {
      api_config: draft.api_config || props.apiConfig,
      input_variable: draft.input_variable || (props.isParams ? fields : []),
      output_config: draft.output_config || {
        enable_grouping: false,
        groups: [],
        response_mode: props.responseMode || 'sync',
      },
    };
    if (stage !== 'full' && Array.isArray(config.input_variable)) {
      config.input_variable = config.input_variable.map((item: any) => (
        Object.prototype.hasOwnProperty.call(values, item.raw_name)
          ? { ...item, default_value: values[item.raw_name] }
          : item
      ));
    }
    const sceneId = toolManageScope === 'scene' ? getConcreteSceneId() : undefined;
    const pollParams = stage === 'poll'
      ? (config.output_config?.polling?.poll_request?.parameters || [])
        .filter((item: any) => item?.name)
        .map((item: any) => ({
          position: item.position,
          name: item.name,
          value: item.source === 'task_id' ? taskId : String(item.value ?? item.path ?? ''),
        }))
      : undefined;

    return {
      tool_type: 'api',
      ...(props.toolUid ? { uid: props.toolUid } : {}),
      ...(sceneId ? { scene_id: sceneId } : {}),
      config,
      params: {
        debug_stage: stage,
        ...(props.isParams && stage !== 'poll' ? { tool_variables: buildDebugParams(fields, values) } : {}),
        ...(pollParams ? { poll_params: pollParams } : {}),
      },
    };
  };

  const executeDebugRequest = () => {
    const request = buildRequest('full', list.value, formModel.value);
    const seq = ++debugSeq;
    lastDebugValues.clear();
    list.value.forEach((field) => {
      if (handleIsShow(field.is_show)) {
        lastDebugValues.set(field.raw_name, {
          type: field.field_category,
          value: cloneDeep(formModel.value[field.raw_name]),
        });
      }
    });
    viewingExecution = true;
    processing.value = true;
    responsePhase.value = 'processing';
    result.value = null;
    resultFiles.value = [];
    isNOJson.value = false;
    isNoSuccess.value = false;
    failureMessage.value = '';
    emits('debugStart');
    return fetchToolsDebug(request).then((res) => {
      if (seq !== debugSeq) return;
      handleDebugResponse(res);
    })
      .catch((error: any) => {
        if (seq !== debugSeq) return;
        finishFailure(error?.message || '调试失败');
      })
      .finally(() => {
        if (seq !== debugSeq) return;
        if (!runningExecutionId.value) processing.value = false;
      });
  };

  // 调试
  const handleDebug = () => {
    if (processing.value) return;
    // 查看进行中的旧任务时，抽屉仍是发起时的参数，不能直接把它们发给修改后的接口。
    if (viewingExecution && props.configChanged) {
      messageWarn('配置已修改，请重新打开接口调试');
      return;
    }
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
    scrollDebugToResponseTitle();
    executeDebugRequest();
  };

  // 运行时的人员、业务联动会清空下游默认值，单独保留打开时的草稿。
  let draftFields: FormItem[] = [];
  const defaultValueOf = (item: FormItem) => getSearchItemDefaultValue(
    isTimeRangeCategory(item.field_category) && item.time_range != null
      ? { ...item, default_value: item.time_range }
      : item,
  );
  const fillParams = (restoreSent: boolean) => {
    debugErrors.value = {};
    hiddenDefaultError.value = '';
    list.value = cloneDeep(draftFields);
    formModel.value = list.value.reduce((obj: Record<string, any>, item) => {
      const saved = restoreSent ? lastDebugValues.get(item.raw_name) : undefined;
      // eslint-disable-next-line no-param-reassign
      obj[item.raw_name] = handleIsShow(item.is_show) && saved?.type === item.field_category
        ? cloneDeep(saved.value)
        : defaultValueOf(item);
      return obj;
    }, {});
  };

  const handleReset = () => {
    if (processing.value) return;
    designAccount.value = '';
    fillParams(false);
    formRef.value?.clearValidate();
  };

  const scrollDebugToResponseTitle = () => {
    nextTick(() => {
      if (!responseOpen.value) return;
      const scroller = debugShellRef.value;
      const head = scroller?.querySelector<HTMLElement>('.response-head');
      if (!scroller || !head || scroller.scrollHeight <= scroller.clientHeight) return;
      const maxScroll = scroller.scrollHeight - scroller.clientHeight;
      if (responsePhase.value === 'processing') {
        scroller.scrollTop = maxScroll;
        return;
      }
      const headTop = head.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
      scroller.scrollTop = Math.min(maxScroll, Math.max(0, headTop));
    });
  };

  const toggleResponse = () => {
    responseOpen.value = !responseOpen.value;
    if (responseOpen.value) scrollDebugToResponseTitle();
  };

  const open = (data: FormItem[]) => {
    isShow.value = true;
    responseOpen.value = responsePhase.value !== 'empty';
    if (responseOpen.value) scrollDebugToResponseTitle();
    if (processing.value) return;
    viewingExecution = false;
    displayApi.value = {
      url: props.apiConfig.url,
      method: props.apiConfig.method,
      authMethod: props.apiConfig.auth_config?.method,
    };
    draftFields = cloneDeep(data);
    fillParams(true);
  };

  // 试发只使用弹窗的局部参数，不重置完整调试的序号、定时器或响应面板。
  const requestSample = async (data: FormItem[], payload?: { stage?: 'submit' | 'poll'; taskId?: string; values?: Record<string, unknown> }) => {
    const stage = payload?.stage || 'submit';
    if (stage === 'poll' && !payload?.taskId) return;
    const typed = payload?.values || {};
    const dialogValue = (item: FormItem) => {
      const keys = [item.var_name, item.raw_name, `${item.var_name || ''}${item.position || ''}`];
      const matched = keys.find(key => key && Object.prototype.hasOwnProperty.call(typed, key));
      return matched ? typed[matched] : undefined;
    };
    const values = data.reduce((model: Record<string, any>, item) => {
      const fromDialog = dialogValue(item);
      model[item.raw_name] = fromDialog !== undefined ? fromDialog : defaultValueOf(item);
      return model;
    }, {});
    if (stage !== 'poll' && data.some(item => (
      isParamRequired(item.required) && isBlankValue(values[item.raw_name])
    ))) return;
    const res: any = await fetchSample(buildRequest(stage, data, values, payload?.taskId));
    const body = res?.data;
    if (!body) return null;
    if (body.http_status >= 400) {
      const message = [res.message, body.message].find(item => typeof item === 'string' && item.trim());
      messageError(message || '发送请求失败');
      return null;
    }
    return body.result ?? body;
  };

  onUnmounted(() => {
    debugSeq += 1;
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

  defineExpose<Exposes>({ open, requestSample });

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
.debug-shell {
  position: relative;
  display: flex;
  flex: 1;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.debug-shell.is-response-open {
  overflow: auto;
}

.debug-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 24px;
  padding: 24px 40px;
  overflow: auto;
}

.debug-shell:not(.is-response-open) .debug-body {
  padding-bottom: 84px;
}

.debug-shell.is-response-open .debug-body {
  flex: none;
  overflow: visible;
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

.debug-actions {
  display: flex;
  gap: var(--bk-theme-space-8);
  align-items: center;
}

.debug-action-wrap {
  display: inline-flex;
}

.debug-action-wrap.is-busy {
  cursor: not-allowed;
}

.debug-submit.is-busy {
  pointer-events: none;
}

.debug-submit.is-busy:active,
.debug-submit.is-busy:hover {
  filter: none;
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

.response-panel.is-collapsed {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  z-index: 2;
  padding-bottom: 12px;
}

.response-panel.is-open {
  display: flex;
  flex: 1 0 auto;
  flex-direction: column;
  position: static;
}

.response-panel.is-open .response-body {
  flex: 1;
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
  max-height: none;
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

.api-debug-sideslider .debug-shell {
  flex: 1 1 auto;
  min-height: 0;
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

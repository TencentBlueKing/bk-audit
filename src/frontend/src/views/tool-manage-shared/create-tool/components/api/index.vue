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
  <card-part-vue :title="t('查询输入设置')">
    <template #content>
      <audit-form
        ref="formRef"
        form-type="vertical"
        :model="formData"
        :rules="rules">
        <div class="flex-item">
          <bk-form-item
            :label="t('URL')"
            label-width="160"
            property="api_config.url"
            required
            style="width: 50%;">
            <bk-input v-model="formData.api_config.url" />
          </bk-form-item>
          <bk-form-item
            :label="t('请求方式')"
            label-width="160"
            property="api_config.method"
            required
            style="margin-left: 30px;">
            <bk-radio-group
              v-model="formData.api_config.method"
              type="card"
              @change="handleMethodChange">
              <bk-radio-button label="GET" />
              <bk-radio-button label="POST" />
            </bk-radio-group>
          </bk-form-item>
        </div>
        <bk-form-item
          :label="t('认证方式')"
          label-width="160"
          property="api_config.auth_config.method"
          required
          style="width: 50%;">
          <bk-select
            v-model="formData.api_config.auth_config.method"
            auto-focus
            class="bk-select"
            @change="handleAuthMethodChange">
            <bk-option
              v-for="(item, index) in authList"
              :id="item.id"
              :key="index"
              :name="item.name" />
          </bk-select>
        </bk-form-item>
        <div
          v-if="formData.api_config.auth_config.method === 'bk_app_auth'"
          class="auth-box">
          <bk-form-item
            :label="t('应用ID(bk_app_code)')"
            label-width="160"
            property="api_config.auth_config.config.bk_app_code"
            required>
            <bk-input v-model="formData.api_config.auth_config.config.bk_app_code" />
          </bk-form-item>
          <bk-form-item
            :label="t('密钥(bk_app_secret)')"
            label-width="160"
            property="api_config.auth_config.config.bk_app_secret"
            required>
            <bk-input
              v-model="formData.api_config.auth_config.config.bk_app_secret"
              type="password" />
          </bk-form-item>
        </div>
        <div
          v-if="formData.api_config.auth_config.method === 'ieop_auth'"
          class="auth-box">
          <bk-form-item
            :label="t('应用Code(app_code)')"
            label-width="160"
            property="api_config.auth_config.config.app_code"
            required>
            <bk-input v-model="formData.api_config.auth_config.config.app_code" />
          </bk-form-item>
          <bk-form-item
            :label="t('应用密钥(app_secret)')"
            label-width="160"
            property="api_config.auth_config.config.app_secret"
            required>
            <bk-input
              v-model="formData.api_config.auth_config.config.app_secret"
              type="password" />
          </bk-form-item>
          <bk-form-item
            :label="t('密钥ID(secret_id)')"
            label-width="160"
            property="api_config.auth_config.config.secret_id"
            required>
            <bk-input v-model="formData.api_config.auth_config.config.secret_id" />
          </bk-form-item>
          <bk-form-item
            :label="t('密钥Key(secret_key)')"
            label-width="160"
            property="api_config.auth_config.config.secret_key"
            required>
            <bk-input
              v-model="formData.api_config.auth_config.config.secret_key"
              type="password" />
          </bk-form-item>
        </div>
        <div class="item-headers">
          <span>Header</span>
          <div
            v-for="(headersItem, index) in formData.api_config.headers"
            :key="index"
            class="headers-config">
            <span class="rules-header-key-span">
              <bk-input
                v-model="headersItem.key"
                class="config-input value"
                :class="(handleRulesHeadersKey(headersItem.key) &&
                  !isHeadersPass &&
                  isHeadersNoPassIndex.includes(index) )? 'rules-header-key' : '' "
                :placeholder="t('请输入 Key')"
                @change="handleHeadersKeyChange" />
              <bk-popover
                v-if="handleRulesHeadersKey(headersItem.key)
                  && !isHeadersPass &&
                  isHeadersNoPassIndex.includes(index)"
                :content="t('请输入 Key')"
                placement="top"
                theme="light">
                <audit-icon
                  class="rules-header-key-icon"
                  type="info-fill" />
              </bk-popover>
            </span>
            <bk-input
              v-model="headersItem.value"
              class="config-input key"
              :placeholder="t('请输入 Value')" />
            <bk-input
              v-model="headersItem.description"
              class="config-input description"
              :placeholder="t('请输入 Headers 说明')" />
            <audit-icon
              class="headers-reduce-fill"
              type="reduce-fill"
              @click="handleDeleteHeaders(index)" />
          </div>
          <div
            class="item-headers-add"
            @click="handleAddHeaders">
            <audit-icon
              class="headers-plus-circle"
              type="plus-circle" />
            <span class="plus-circle-text">{{ t('添加 Header') }}</span>
          </div>
        </div>
        <div class="item-params">
          <bk-checkbox
            v-model="isParams"
            class="item-params-checkbox">
            {{ t('参数设置') }}
          </bk-checkbox>
          <params-config
            v-if="isParams"
            ref="paramsConfigRef"
            :api-variable-position="apiVariablePosition"
            :input-variable="formData.input_variable" />
        </div>
      </audit-form>
    </template>
  </card-part-vue>
  <response-settings
    :config="responseConfig"
    :debug-state="{ done: isDoneDeBug, success: isSuccess, processing: isDebugging, missingExecution }"
    :get-params="readLiveParams"
    :form-error="responseFormError"
    :is-edit-mode="isEditMode"
    :debug-attempted="debugAttempted"
    :fallback-task-id="fallbackTaskId"
    :redebug-hint="redebugHint"
    :request-sample="sendSampleRequest"
    :submit-method="formData.api_config.method"
    :submit-url="formData.api_config.url"
    @debug="handlerOpenDeDugRef"
    @open-records="debugRecordShow = true" />
  <pagination-config
    v-if="showSchemaPreview && responseConfig.mode !== 'async'"
    ref="paginationConfigRef"
    :default-position="defaultPosition"
    :input-variable-names="inputVariableNames"
    :result-data="resultData" />
  <result-config
    v-if="showSchemaPreview"
    ref="resultConfigRef"
    :is-edit-mode="isEditMode"
    :result-data="resultData"
    :usage-scene="formDataConfig?.usage_scene || ''" />
  <de-dug
    ref="deDugRef"
    :api-config="formData.api_config"
    :auth-list="authList"
    :config-changed="redebugHint"
    :is-params="isParams"
    :get-draft-config="packDebugConfig"
    :poll-extras="responseConfig.extra_params"
    :response-mode="responseConfig.mode"
    :tool-uid="formDataConfig?.uid || ''"
    @de-bug-done="handleDeBugDone"
    @debug-start="handleDebugStart" />
  <history-drawer
    audience="debug"
    :is-show="debugRecordShow"
    :loading="debugRecordLoading"
    :records="debugHistoryRecords"
    :scene="debugScene"
    :business-labels="businessLabels"
    @detail="openDebugDetail"
    @refill="debugRecordShow = false"
    @update:is-show="onDebugRecordShowChange" />
  <task-detail-drawer
    audience="debug"
    :error="debugDetailError"
    :is-show="debugDetailShow"
    :loading="debugDetailLoading"
    :record="activeDebugRecord"
    :scene="debugScene"
    :show-mask="!debugRecordShow"
    :business-labels="businessLabels"
    @preview="openDebugReport"
    @update:is-show="onDebugDetailShowChange" />
  <report-preview-drawer
    :file="debugPreviewFile"
    :is-show="debugReportShow"
    :show-mask="!debugRecordShow && !debugDetailShow"
    @update:is-show="debugReportShow = $event" />
</template>
<script setup lang='tsx'>
  import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import MetaManageService from '@service/meta-manage';

  import resultDataModel from '@model/tool/api';

  import ToolManageService from '@service/tool-manage';

  import { getConcreteSceneId, getSceneSystemParams } from '@utils/assist/scene-system-params';

  import { useToolManageContext } from '@views/tool-manage-shared/context';

  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';

  import HistoryDrawer, { type HistoryRecord } from '@views/tools/api-tool/components/history-drawer.vue';
  import ReportPreviewDrawer from '@views/tools/api-tool/components/report-preview-drawer.vue';
  import ResponseSettings from '@views/tools/api-tool/components/response-settings.vue';
  import TaskDetailDrawer from '@views/tools/api-tool/components/task-detail-drawer.vue';
  import {
    createResponseConfig,
    packApiToolConfig,
    readResponseConfig,
    sanitizePaginationForDebug,
    type ResultFile,
    unpackInputVariables,
    validateDynamicFields,
    validatePollSampleConfig,
    validateResponseConfig,
  } from '@views/tools/api-tool/ui-extension';
  import { keepKnownTimes, mapExecution } from '@views/tools/api-tool/execution-map';
  import { collectGameBusinessFields, createGameBusinessLabelCache } from '@views/tools/api-tool/game-business-label';
  import { executionListOrigin, publishExecutionDetail, subscribeExecutionDetail } from '@views/tools/api-tool/execution-sync';

  import CardPartVue from '../card-part.vue';

  import paramsConfig from './params-config.vue';
  import deDug from './result.vue';
  import { buildTree } from './result/build-tree';
  import resultConfig from './result/index.vue';
  import paginationConfig from './result/pagination-config.vue';
  import useExecutionSession from './use-execution-session';


  interface Props {
    isEditMode: boolean;
    formDataConfig?: { usage_scene?: string; uid?: string };
    validatePage?: () => Promise<unknown>;
  }

  interface Exposes {
    getFields: () => void;
    setConfigs: (data: any) => void;
    canSubmit: () => boolean;
    validate: () => boolean;
  }

  interface Emits {
    (e: 'getIsDoneDeBug', passed: boolean): void;
  }

  const props = defineProps<Props>();
  const toolManageScope = useToolManageContext().scope;
  const debugHistoryScope = () => {
    if (toolManageScope !== 'scene') return { scope_type: '' };
    const sceneId = getConcreteSceneId();
    return {
      scope_type: 'scene',
      ...(sceneId ? { scope_id: String(sceneId) } : {}),
    };
  };
  const emits = defineEmits<Emits>();
  const { t } = useI18n();
  const { messageSuccess, messageWarn } = useMessage();
  const deDugRef = ref();
  const formRef = ref();
  const resultConfigRef = ref();
  const paginationConfigRef = ref();
  const paramsConfigRef = ref();
  const isParams = ref(true);
  const formData = ref({
    api_config: {
      url: '',
      method: 'GET',
      headers: [] as Array<{ key: string; value: string; description: string }>,
      auth_config: {
        config: {
          bk_app_code: '',
          bk_app_secret: '',
          app_code: '',
          app_secret: '',
          secret_id: '',
          secret_key: '',
        },
        method: 'bk_app_auth',
      },
    },
    input_variable: [
      {
        is_show: 'true',
        position: 'query',
        raw_name: '',
        required: 'true',
        description: '',
        display_name: '',
        split_config: {
          end_field: '',
          start_field: '',
        },
        default_value: null,
        field_category: 'input',
      },
    ],
    output_config: {
      groups: [
        {
          name: '',
          output_fields: [
            {
              raw_name: '',
              json_path: '',
              description: '',
              display_name: '',
              drill_config: null,
              field_config: {
                field_type: '',
                output_fields: [
                  {
                    raw_name: '',
                    json_path: '',
                    description: '',
                    display_name: '',
                    drill_config: null,
                    enum_mappings: null,
                  },
                ],
              },
              enum_mappings: null,
            },
          ],
        },
      ],
      enable_grouping: true,
      enable_pagination: false,
      pagination_config: [] as Array<Record<string, unknown>>,
      result_schema: undefined as {
        tree_data?: string | any[] | Record<string, unknown>;
        kind?: 'json' | 'files' | 'mixed';
      } | undefined,
      last_debug_execution_id: '' as string | undefined,
    },
  });

  const rules = ref({});
  const authList = ref<Array<{
    id: string,
    name: string
  }>>([]);
  const apiVariablePositionList = ref<Array<{
    id: string,
    name: string,
    lable: string
  }>>([]);
  const apiVariablePosition =  computed(() => {
    if (formData.value.api_config.method === 'GET') {
      return apiVariablePositionList.value.filter((item: any) => item.id !== 'body');
    }
    return apiVariablePositionList.value;
  });
  const configuredInputVariable = (list: any[] = []) => list.filter((item) => {
    const name = String(item?.var_name || item?.raw_name || '').trim();
    if (name) return true;
    const start = String(item?.split_config?.start_field || '').trim();
    const end = String(item?.split_config?.end_field || '').trim();
    return !!(start || end);
  });

  // 未勾选参数设置时，不使用表单初始占位行
  const readLiveParams = () => {
    if (!isParams.value) return [];
    const list = paramsConfigRef.value?.getData?.() || formData.value.input_variable || [];
    return configuredInputVariable(list);
  };

  // 获取参数名列表，供分页配置校验重名使用
  const inputVariableNames = computed(() => readLiveParams().map((item: any) => item.raw_name).filter(Boolean));

  // 获取查询输入设置中最后一条参数的传参方式，供分页设置新增行时作为 position 默认值
  const defaultPosition = computed(() => {
    const params = readLiveParams();
    if (params.length > 0) {
      const lastParam = params[params.length - 1];
      return lastParam.position || 'query';
    }
    return 'query';
  });

  // 获取字段类型
  const {
    run: fetchGlobalChoices,
  } = useRequest(MetaManageService.fetchGlobalChoices, {
    defaultValue: {},
    onSuccess(result) {
      if (result) {
        authList.value = result.api_auth_method;
        apiVariablePositionList.value = result.api_variable_position.map((item: any) => ({
          id: item.id,
          name: item.name,
          lable: item.id[0].toUpperCase() + item.id.slice(1),
        }));
      }
    },
  });

  const responseConfig = ref(createResponseConfig());
  const session = useExecutionSession(() => ({
    api: formData.value.api_config,
    params: readLiveParams(),
    response: responseConfig.value,
  }));
  const {
    changed: redebugHint,
    processing: isDebugging,
    done: isDoneDeBug,
    success: isSuccess,
    executionId: lastDebugExecutionId,
  } = session;
  const missingExecution = computed(() => isSuccess.value
    && responseConfig.value.mode === 'async' && !lastDebugExecutionId.value);
  const canSubmit = computed(() => isSuccess.value && !missingExecution.value);
  watch(canSubmit, passed => emits('getIsDoneDeBug', passed), { immediate: true });
  const responseFormError = ref('');
  const debugAttempted = ref(false);
  const fallbackTaskId = ref('');
  let fallbackTaskIdTicket = 0;
  const debugRecordShow = ref(false);
  const debugRecordLoading = ref(false);
  const debugDetailShow = ref(false);
  const debugDetailLoading = ref(false);
  const debugDetailError = ref('');
  const activeDebugRecord = ref<HistoryRecord | null>(null);
  let debugDetailTicket = 0;
  const debugRecords = ref<HistoryRecord[]>([]);
  const debugScene = computed(() => props.formDataConfig?.usage_scene || 'data_query');
  const debugHistoryRecords = computed(() => debugRecords.value);
  const debugReportShow = ref(false);
  const debugPreviewFile = ref<ResultFile | null>(null);
  const businessLabelCache = createGameBusinessLabelCache();
  const businessLabels = businessLabelCache.labels;
  const ensureBusinessLabels = () => {
    const fields = collectGameBusinessFields(readLiveParams());
    const uid = props.formDataConfig?.uid || '';
    const scope = getSceneSystemParams();
    const sceneId = toolManageScope === 'scene' ? getConcreteSceneId() : undefined;
    businessLabelCache.ensure({
      fields,
      toolUid: uid,
      locate: uid ? 'tool' : 'draft',
      scopeType: scope.scope_type,
      scopeId: scope.scope_id,
      sceneId,
    });
  };
  watch(
    [debugRecordShow, debugDetailShow],
    () => {
      if (!debugRecordShow.value && !debugDetailShow.value) return;
      ensureBusinessLabels();
    },
  );
  watch(() => props.formDataConfig?.uid, () => {
    businessLabelCache.reset();
    if (debugRecordShow.value || debugDetailShow.value) ensureBusinessLabels();
    loadFallbackTaskId();
  });
  watch(() => responseConfig.value.task_id_path, () => {
    loadFallbackTaskId();
  });
  const openDebugDetail = async (record: HistoryRecord) => {
    if (!record.id) return;
    const ticket = debugDetailTicket + 1;
    debugDetailTicket = ticket;
    debugDetailShow.value = true;
    debugDetailLoading.value = true;
    debugDetailError.value = '';
    try {
      const detail = await ToolManageService.fetchExecutionDetail(record.id);
      if (ticket !== debugDetailTicket) return;
      const same = activeDebugRecord.value?.id === record.id ? activeDebugRecord.value : null;
      activeDebugRecord.value = keepKnownTimes(mapExecution(detail), same);
    } catch (error: any) {
      if (ticket !== debugDetailTicket) return;
      debugDetailError.value = error?.message || '任务详情读取失败';
    } finally {
      if (ticket === debugDetailTicket) debugDetailLoading.value = false;
    }
  };
  const openDebugReport = (file: ResultFile) => {
    debugPreviewFile.value = file;
    debugReportShow.value = true;
  };
  watch(debugRecordShow, (show, _, onCleanup) => {
    const uid = props.formDataConfig?.uid;
    if (!show || !uid) return;
    let active = true;
    let timer = 0;
    onCleanup(() => {
      active = false;
      window.clearTimeout(timer);
    });

    // 每次打开独立轮询，静默刷新不切换骨架，也不把列表摘要写入已打开的详情。
    const load = async (silent = false) => {
      if (!silent) debugRecordLoading.value = true;
      try {
        const data = await ToolManageService.fetchExecutions({
          source: 'debug',
          tool_uid: uid,
          ...debugHistoryScope(),
          page: 1,
          page_size: 10,
        });
        if (!active) return;
        const rows: Array<Record<string, any>> = Array.isArray(data?.results) ? data.results : [];
        rows.forEach(row => publishExecutionDetail(row, executionListOrigin));
        debugRecords.value = rows.map(mapExecution);
      } catch (error: any) {
        if (!active) return;
        if (!silent) {
          debugRecords.value = [];
          if (error?.code !== 'CANCEL') messageWarn(error?.message || '调试记录读取失败');
        }
      } finally {
        if (active) debugRecordLoading.value = false;
      }
      if (active && debugRecords.value.some(record => record.status === 'running')) {
        timer = window.setTimeout(() => load(true), 5000);
      }
    };
    load();
  });
  const stopExecutionSync = subscribeExecutionDetail((detail, origin) => {
    if (origin === executionListOrigin) return;
    const id = String(detail?.execution_id || '');
    if (activeDebugRecord.value?.id === id) {
      activeDebugRecord.value = keepKnownTimes(mapExecution(detail), activeDebugRecord.value);
    }
  });
  watch(debugDetailShow, (show) => {
    if (show) return;
    debugDetailTicket += 1;
    debugDetailLoading.value = false;
    debugDetailError.value = '';
  });
  onBeforeUnmount(stopExecutionSync);
  // 只有在“触发重新调试前”才会缓存当前分页/查询结果配置
  const hasCachedOutputConfig = ref(false);
  const resultData = ref<Array<resultDataModel> | string>('');
  const debugResultKind = ref<'' | 'json' | 'files' | 'mixed'>('');
  const showSchemaPreview = computed(() => isSuccess.value && !!resultData.value
    && (debugResultKind.value === 'json' || debugResultKind.value === 'mixed'));
  const isHeadersPass = ref(true);
  const isHeadersNoPassIndex = ref<number[]>([]);
  const scrollToFirstInvalid = () => {
    const run = (attempt: number) => {
      nextTick(() => {
        const root = document.querySelector('.create-tools-page');
        if (!root) return;
        const nodes = Array.from(root.querySelectorAll(
          '.cell-error-icon, .selector-link-error, .var-name-rules, .var-split-rules, .default-value-box, .bk-form-item.is-error, .rules-header-key, .response-field.is-error, .response-form-error',
        )) as HTMLElement[];
        const first = nodes
          .filter(node => node.getClientRects().length > 0)
          .sort((left, right) => left.getBoundingClientRect().top - right.getBoundingClientRect().top)[0];
        if (!first) {
          if (attempt < 2) requestAnimationFrame(() => run(attempt + 1));
          return;
        }
        const scroller = first.closest('.render-field') as HTMLElement | null;
        if (scroller) {
          const scrollerRect = scroller.getBoundingClientRect();
          const targetRect = first.getBoundingClientRect();
          if (targetRect.left < scrollerRect.left || targetRect.right > scrollerRect.right) {
            scroller.scrollLeft += targetRect.left - scrollerRect.left - 24;
          }
        }
        first.scrollIntoView({ behavior: 'auto', block: 'center', inline: 'nearest' });
      });
    };
    run(0);
  };

  const handlerOpenDeDugRef = async () => {
    if (isDebugging.value) {
      deDugRef.value?.open(readLiveParams());
      return;
    }
    let invalid = false;
    if (props.validatePage) {
      const pageValid = await Promise.resolve(props.validatePage()).then(() => true, () => false);
      if (!pageValid) invalid = true;
    }
    isHeadersPass.value = true;
    isHeadersNoPassIndex.value = [];
    // 判断 formData.value.api_config.headers中的key是否为空 isHeadersNoPassIndex 存储不为空的数组下标index
    if (formData.value.api_config.headers.some((item: any) => item.key === '')) {
      isHeadersPass.value = false;
      formData.value.api_config.headers.forEach((item: any, index: number) => {
        if (item.key === '') {
          isHeadersNoPassIndex.value.push(index);
        }
      });
      invalid = true;
    }
    if (paramsConfigRef.value?.validatePass()) {
      invalid = true;
    }
    responseFormError.value = '';
    const responseError = validateResponseConfig(responseConfig.value);
    if (responseError) {
      responseFormError.value = responseError;
      invalid = true;
    }
    const formValid = formRef.value?.validate
      ? await formRef.value.validate().then(() => true, () => false)
      : true;
    if (formValid === false) invalid = true;
    if (invalid) {
      scrollToFirstInvalid();
      return;
    }
    deDugRef.value?.open(readLiveParams());
  };

  // 方法改变默认值
  const handleMethodChange = (value: string) => {
    paramsConfigRef.value?.changeMethod(value);
  };
  // 认证方式变更处理
  const handleAuthMethodChange = () => {
    formData.value.api_config.auth_config.config = {
      bk_app_code: '',
      bk_app_secret: '',
      app_code: '',
      app_secret: '',
      secret_id: '',
      secret_key: '',
    };
  };
  // 添加 headers
  const handleAddHeaders = () => {
    formData.value.api_config.headers.push({
      key: '',
      value: '',
      description: '',
    });
  };

  // 删除 headers
  const handleDeleteHeaders = (index: number) => {
    formData.value.api_config.headers.splice(index, 1);
  };

  /** 将当前分页/查询结果配置缓存到 formData，避免后续 diff 丢失 */
  const cacheCurrentOutputConfig = () => {
    const resultConfigFromRef = resultConfigRef.value?.handleGetResultConfig?.();
    const paginationData = paginationConfigRef.value?.getPaginationConfig?.();
    if (!resultConfigFromRef && !paginationData) {
      return;
    }
    hasCachedOutputConfig.value = true;
    formData.value.output_config = {
      ...formData.value.output_config,
      ...(resultConfigFromRef || {}),
      ...(paginationData || {}),
      result_schema: {
        ...(formData.value.output_config?.result_schema || {}),
        tree_data: formData.value.output_config?.result_schema?.tree_data,
      },
    };
  };

  /** 调试成功后按新 schema diff：结构仍存在的配置保留，消失字段清除 */
  const reapplyAndDiffOutputConfig = (prevResultConfig: any, prevPaginationConfig: any) => {
    nextTick(() => {
      if (!isSuccess.value) return;
      if (prevResultConfig) {
        resultConfigRef.value?.setConfigs(prevResultConfig);
      }
      if (prevPaginationConfig) {
        paginationConfigRef.value?.setPaginationConfig(prevPaginationConfig);
      }
      // 等待 setConfigs 内部 nextTick 完成后再做字段 diff
      nextTick(() => {
        nextTick(() => {
          if (!isSuccess.value) return;
          resultConfigRef.value?.deleteNotExistedFields?.();
          paginationConfigRef.value?.deleteNotExistedFields?.();
        });
      });
    });
  };

  type ResultKind = 'json' | 'files' | 'mixed';
  let pendingResult: { res: string; resultKind: ResultKind } | undefined;
  const handleDebugStart = () => {
    debugAttempted.value = true;
    pendingResult = undefined;
    cacheCurrentOutputConfig();
    session.start();
  };

  const onDebugRecordShowChange = (show: boolean) => {
    debugRecordShow.value = show;
    if (!show) {
      debugDetailShow.value = false;
      debugReportShow.value = false;
    }
  };

  const onDebugDetailShowChange = (show: boolean) => {
    debugDetailShow.value = show;
    if (!show) debugReportShow.value = false;
  };

  const readByPath = (payload: unknown, path: string) => path.split('.').filter(Boolean)
    .reduce<unknown>((current, key) => {
      if (!current || typeof current !== 'object') return undefined;
      return (current as Record<string, unknown>)[key];
    }, payload);

  const parseMaybeJson = (payload: unknown) => {
    if (typeof payload !== 'string') return payload;
    try {
      return JSON.parse(payload);
    } catch {
      return payload;
    }
  };

  const extractTaskId = (detail: any, path: string) => {
    const trimmed = path.trim();
    if (!trimmed) return '';
    const sources = [
      detail?.upstream_response?.submit?.response,
      detail?.submit_response,
      detail?.submit_result,
      detail?.result,
    ];
    for (const source of sources) {
      const parsed = parseMaybeJson(source);
      const value = readByPath(parsed, trimmed);
      if (value === undefined || value === null || value === '' || typeof value === 'object') continue;
      return String(value);
    }
    return '';
  };

  const loadFallbackTaskId = async () => {
    const ticket = ++fallbackTaskIdTicket;
    const path = responseConfig.value.task_id_path.trim();
    // 路径一变就丢掉上一次按旧路径取出的任务 ID，避免弹窗继续回填。
    fallbackTaskId.value = '';
    const uid = props.formDataConfig?.uid;
    if (!props.isEditMode || !uid || !path) {
      return;
    }
    try {
      const data = await ToolManageService.fetchExecutions({
        source: 'debug',
        tool_uid: uid,
        ...debugHistoryScope(),
        page: 1,
        page_size: 20,
      });
      if (ticket !== fallbackTaskIdTicket) return;
      const rows: Array<Record<string, any>> = Array.isArray(data?.results) ? data.results : [];
      const succeeded = rows.filter(row => row?.status === 'succeeded' && row?.execution_id);
      for (const row of succeeded) {
        const detail = await ToolManageService.fetchExecutionDetail(String(row.execution_id));
        if (ticket !== fallbackTaskIdTicket) return;
        // 只按当前页面的任务 ID 取值路径读取，路径对不上就不回填。
        const taskId = extractTaskId(detail, path);
        if (taskId) {
          fallbackTaskId.value = taskId;
          return;
        }
      }
    } catch {
      if (ticket !== fallbackTaskIdTicket) return;
      fallbackTaskId.value = '';
    }
  };

  const handleDeBugDone = (
    res: string,
    isSucc: boolean,
    executionId = '',
    resultKind: ResultKind = 'json',
  ) => {
    if (isSucc) pendingResult = { res, resultKind };
    session.finish(isSucc, executionId);
    if (canSubmit.value) messageSuccess('调试成功');
    if (isSucc) loadFallbackTaskId();
  };

  // 请求完成时可能已修改配置，只有回到发起调试的配置才可应用响应。
  watch(isSuccess, (passed) => {
    if (!passed || !pendingResult) return;
    const { res, resultKind } = pendingResult;
    pendingResult = undefined;
    debugResultKind.value = resultKind;
    resultData.value = resultKind === 'files' ? '' : res;
    const previous = formData.value.output_config;
    // 新响应不能继承旧树；没有 JSON 时也不存在可复用的分组或分页字段。
    formData.value.output_config = {
      ...previous,
      ...(!previous || !resultData.value ? {
        enable_grouping: false,
        groups: [],
        enable_pagination: false,
        pagination_config: [],
      } : {}),
      result_schema: { kind: resultKind },
    };

    if (hasCachedOutputConfig.value && resultData.value) {
      reapplyAndDiffOutputConfig(previous, previous);
    }
    hasCachedOutputConfig.value = false;
  });

  const initResultConfig = (data: any) => {
    if (!data.output_config?.result_schema?.tree_data) {
      return;
    }
    resultData.value = data.output_config.result_schema.tree_data;
    resultConfigRef.value?.setConfigs(data.output_config);
  };

  /** 进入编辑页时只认详情里的已保存配置，不查询历史执行。 */
  const restoreDebugStateFromConfig = (data: any) => {
    const output = data.output_config || {};
    const schema = output.result_schema || {};
    const savedKind = schema.kind === 'json' || schema.kind === 'files' || schema.kind === 'mixed' ? schema.kind : '';
    const hasSchema = !!schema.tree_data || !!output.last_debug_execution_id || !!savedKind;
    if (!hasSchema) {
      return false;
    }
    debugResultKind.value = savedKind || (schema.tree_data ? 'json' : '');
    resultData.value = debugResultKind.value === 'files' ? '' : schema.tree_data;
    return true;
  };

  const restorePaginationConfig = (data: any) => {
    if (!data.output_config) {
      return;
    }
    paginationConfigRef.value?.setPaginationConfig({
      enable_pagination: data.output_config.enable_pagination || false,
      pagination_config: data.output_config.pagination_config || [],
    });
  };

  // 检查是否为空
  const handleRulesHeadersKey = (key: string) => key === '';
  const handleHeadersKeyChange = () => {
    isHeadersPass.value = true;
    isHeadersNoPassIndex.value = [];
  };

  watch(redebugHint, (changed) => {
    responseFormError.value = '';
    if (changed) {
      cacheCurrentOutputConfig();
    } else if (isSuccess.value && hasCachedOutputConfig.value) {
      const output = formData.value.output_config;
      reapplyAndDiffOutputConfig(output, output);
      hasCachedOutputConfig.value = false;
    }
  });

  const packLiveConfig = () => {
    const live = JSON.parse(JSON.stringify(formData.value));
    live.input_variable = readLiveParams();
    live.response_config = JSON.parse(JSON.stringify(responseConfig.value));
    return packApiToolConfig(live, lastDebugExecutionId.value);
  };

  /** 调试和试发读取当前分页草稿，只把完整配置发给后端。 */
  const packDebugConfig = () => {
    const live = JSON.parse(JSON.stringify(formData.value));
    live.input_variable = readLiveParams();
    live.response_config = JSON.parse(JSON.stringify(responseConfig.value));
    const paginationData = paginationConfigRef.value?.getPaginationConfig?.();
    if (paginationData) {
      live.output_config = {
        ...(live.output_config || {}),
        ...paginationData,
      };
    }
    return sanitizePaginationForDebug(packApiToolConfig(live, lastDebugExecutionId.value));
  };

  const sendSampleRequest = async (payload?: { stage?: 'submit' | 'poll'; taskId?: string; values?: Record<string, unknown> }) => {
    if (payload?.stage === 'poll') {
      const error = validatePollSampleConfig(responseConfig.value, payload.taskId || '');
      if (error) {
        responseFormError.value = error;
        return;
      }
    }
    return deDugRef.value?.requestSample(readLiveParams(), payload);
  };

  onMounted(() => {
    fetchGlobalChoices();
  });
  defineExpose<Exposes>({
    // 提交获取字段
    getFields() {
      if (debugResultKind.value) {
        formData.value.output_config = {
          ...(formData.value.output_config || {}),
          result_schema: {
            ...(formData.value.output_config?.result_schema || {}),
            kind: debugResultKind.value,
          },
        };
      }
      const existingOutput = formData.value.output_config;
      const resultConfigFromRef = resultConfigRef.value?.handleGetResultConfig?.();
      const paginationData = paginationConfigRef.value?.getPaginationConfig?.();

      // 步骤切换后子组件尚未挂载时，保留 formData 中已缓存的 output_config
      if (!resultConfigFromRef && !paginationData && existingOutput?.result_schema?.tree_data) {
        return packLiveConfig();
      }

      let treeData = existingOutput?.result_schema?.tree_data;
      if (resultData.value) {
        const resultDataString = typeof resultData.value === 'string'
          ? resultData.value
          : JSON.stringify(resultData.value);
        if (resultDataString) {
          try {
            const parsed = JSON.parse(resultDataString);
            treeData = Array.isArray(parsed)
              ? parsed
              : JSON.stringify(buildTree(parsed));
          } catch {
            // 保留已有 tree_data
          }
        }
      }

      formData.value.output_config = {
        ...existingOutput,
        ...(resultConfigFromRef || {}),
        ...(paginationData || {
          enable_pagination: existingOutput?.enable_pagination || false,
          pagination_config: existingOutput?.pagination_config || [],
        }),
        result_schema: {
          ...(existingOutput?.result_schema || {}),
          tree_data: treeData,
        },
      };
      return packLiveConfig();
    },
    setConfigs(data: any) {
      if (!data) return;
      isParams.value = false;
      nextTick(() => {
        if (data.api_config) {
          formData.value.api_config = data.api_config;
        }
        isParams.value = data.input_variable?.length > 0;
        responseConfig.value = readResponseConfig(data);
        formData.value.input_variable = unpackInputVariables(data.input_variable || [], data);
        formData.value.output_config = data.output_config;
        if (formData.value.api_config.auth_config.method === 'none') {
          formData.value.api_config.auth_config.config = {
            bk_app_code: '',
            bk_app_secret: '',
            app_code: '',
            app_secret: '',
            secret_id: '',
            secret_key: '',
          };
        }
        // 确保所有认证字段存在
        const allAuthFields = ['bk_app_code', 'bk_app_secret', 'app_code', 'app_secret', 'secret_id', 'secret_key'];
        allAuthFields.forEach((field) => {
          const { config } = formData.value.api_config.auth_config;
          const fieldKey = field as keyof typeof config;
          if (!config[fieldKey]) {
            config[fieldKey] = '';
          }
        });

        const hasRestoredDebug = restoreDebugStateFromConfig(data);
        // 参数组件在 mounted 中归一化参数，待其就绪后再建立详情基准。
        nextTick(() => {
          session.restore(hasRestoredDebug, data.output_config?.last_debug_execution_id);
          loadFallbackTaskId();
          if (!hasRestoredDebug) return;
          nextTick(() => {
            initResultConfig(data);
            restorePaginationConfig(data);
          });
        });
      });
    },
    canSubmit: () => canSubmit.value,
    validate() {
      if (!canSubmit.value) {
        messageWarn(isDoneDeBug.value && !isSuccess.value ? t('接口调试失败') : t('请先进行接口调试'));
        return false;
      }
      responseFormError.value = '';
      const responseError = validateResponseConfig(responseConfig.value);
      if (responseError) {
        responseFormError.value = responseError;
        return false;
      }
      const dynamicError = validateDynamicFields(readLiveParams());
      if (dynamicError) {
        responseFormError.value = dynamicError;
        return false;
      }
      if (paramsConfigRef.value?.validatePass?.()) return false;
      if (paginationConfigRef.value?.validate) {
        return paginationConfigRef.value.validate();
      }
      return true;
    },
  });

</script>

<style lang="postcss" scoped>
.flex-item {
  display: flex;
  align-items: center;
  width: 100%;
}

.auth-box {
  width: 50%;
  height: 100%;
  padding: var(--bk-theme-space-12) var(--bk-theme-space-16);
  margin-top: var(--bk-theme-space-12);
  background: var(--bk-theme-surface-subtle);
  border-radius: var(--bk-theme-tag-radius);
}

.item-headers {
  padding-top: var(--bk-theme-space-24);
}

.headers-config {
  display: flex;
  width: 100%;
  margin-top: var(--bk-theme-space-8);
  align-items: center;

  .config-input {
    margin-right: var(--bk-theme-space-12);
  }

  .value {
    width: 98%;
  }

  .key {
    width: 20%;
  }

  .description {
    width: 35%;
  }

  .headers-reduce-fill {
    font-size: 16px;
    color: var(--bk-theme-border-strong);
    cursor: pointer;
  }
}

.item-headers-add {
  margin-top: var(--bk-theme-space-12);
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;

  .headers-plus-circle {
    font-size: 14px;
  }

  .plus-circle-text {
    margin-left: var(--bk-theme-space-4);
    font-size: 12px;
  }
}

.item-params {
  margin-top: var(--bk-theme-space-24);
  cursor: pointer;

  .item-params-checkbox {
    padding-bottom: var(--bk-theme-space-12);
  }

  .headers-plus-circle {
    font-size: 14px;
  }

  .plus-circle-text {
    margin-left: var(--bk-theme-space-4);
    font-size: 12px;
  }
}

.item-params-add {
  padding-bottom: var(--bk-theme-space-12);
  margin-top: var(--bk-theme-space-12);
}

.corret-fill {
  margin-left: var(--bk-theme-space-16);
  font-size: 14px;
  color: var(--bk-theme-color-success-2);
  cursor: none;
}

.delete-fill {
  margin-left: var(--bk-theme-space-16);
  font-size: 14px;
  color: red;
  cursor: none;
}

.rules-header-key-span {
  position: relative;
  display: inline-flex; /* 改为 inline-flex 以适应 flex 父容器 */
  width: 20%;
  min-width: 0;
  align-items: center; /* 与父容器的 align-items: center 保持一致 */
}

.rules-header-key {
  border: 1px solid red !important;
}

.rules-header-key-icon {
  position: absolute;
  top: 50%;
  right: 12px; /* 调整位置，避免超出边界 */
  z-index: 10;
  font-size: 16px;
  color: var(--bk-theme-color-danger-2);
  cursor: pointer;
  transform: translateY(-50%);
}
</style>

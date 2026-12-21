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
            :input-variable="formData.input_variable"
            :is-edit-mode="isEditMode"
            @config-change="handleParamsConfigChange" />
        </div>
      </audit-form>
    </template>
  </card-part-vue>
  <response-settings
    ref="responseSettingsRef"
    :config="responseConfig"
    :debug-state="{ done: isDoneDeBug, success: isSuccess, processing: isDebugging }"
    :get-params="readLiveParams"
    :form-error="responseFormError"
    :is-edit-mode="isEditMode"
    :redebug-hint="redebugHint"
    :submit-method="formData.api_config.method"
    :submit-url="formData.api_config.url"
    @debug="handlerOpenDeDugRef"
    @open-records="debugRecordShow = true"
    @request-sample="sendSampleRequest" />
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
    :is-params="isParams"
    :is-success="isSuccess"
    :get-draft-config="packLiveConfig"
    :poll-extras="responseConfig.extra_params"
    :response-mode="responseConfig.mode"
    :tool-uid="formDataConfig?.uid || ''"
    @de-bug-done="handleDeBugDone"
    @debug-start="handleDebugStart"
    @sample="onSample" />
  <history-drawer
    audience="debug"
    :is-show="debugRecordShow"
    :loading="debugRecordLoading"
    :records="debugHistoryRecords"
    :scene="debugScene"
    @detail="openDebugDetail"
    @refill="debugRecordShow = false"
    @update:is-show="debugRecordShow = $event" />
  <task-detail-drawer
    audience="debug"
    :error="debugDetailError"
    :is-show="debugDetailShow"
    :loading="debugDetailLoading"
    :record="activeDebugRecord"
    :scene="debugScene"
    :show-mask="!debugRecordShow"
    @preview="openDebugReport"
    @update:is-show="debugDetailShow = $event" />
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

  import { getConcreteSceneId } from '@utils/assist/scene-system-params';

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
    type ResultFile,
    unpackInputVariables,
    validateDynamicFields,
    validateResponseConfig,
  } from '@views/tools/api-tool/ui-extension';
  import { isRunningStatus, keepKnownTimes, mapExecution } from '@views/tools/api-tool/execution-map';
  import { executionListOrigin, publishExecutionDetail, subscribeExecutionDetail } from '@views/tools/api-tool/execution-sync';

  import CardPartVue from '../card-part.vue';

  import paramsConfig from './params-config.vue';
  import deDug from './result.vue';
  import { buildTree } from './result/build-tree';
  import resultConfig from './result/index.vue';
  import paginationConfig from './result/pagination-config.vue';


  interface Props {
    isEditMode: boolean;
    formDataConfig?: { usage_scene?: string; uid?: string };
    validatePage?: () => Promise<unknown>;
  }

  interface SetConfigsOptions {
    /** 步骤切换回填时保留「需重新调试」态，避免仅凭旧 schema 误恢复为调试成功 */
    needsRedebug?: boolean;
  }

  interface Exposes {
    getFields: () => void;
    setConfigs: (data: any, options?: SetConfigsOptions) => void;
    getDebugResult: () => void;
    validate: () => boolean;
  }

  interface Emits {
    (e: 'getIsDoneDeBug', val: boolean, isEditInfo: boolean, isSuccess: boolean, isSame: boolean): void;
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
  const { messageWarn } = useMessage();
  const deDugRef = ref();
  const isSameInitApiConfig = ref(true); // 是否与ApiConfig初始化数据相同
  const isSameInitParamsConfig = ref(true); // 是否与ParamsConfig初始化数据相同
  const formRef = ref();
  const initformData = ref();
  const isSetConfigsSuccess = ref(false);
  const editModeIseditInfo = ref(false); // 编辑模式是否编辑信息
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

  const isSuccess = ref(false);
  const isDoneDeBug = ref(false);
  const isDebugging = ref(false);
  const responseConfig = ref(createResponseConfig());
  const redebugHint = ref(false);
  const responseFormError = ref('');
  let initResponseConfig: unknown = null;
  const cleanDebug = ref({ done: false, success: false, executionId: '' });
  const responseSettingsRef = ref<InstanceType<typeof ResponseSettings>>();
  const debugRecordShow = ref(false);
  const debugRecordLoading = ref(false);
  const debugDetailShow = ref(false);
  const debugDetailLoading = ref(false);
  const debugDetailError = ref('');
  const activeDebugRecord = ref<HistoryRecord | null>(null);
  let debugDetailTicket = 0;
  const debugRecords = ref<HistoryRecord[]>([]);
  const lastDebugExecutionId = ref('');
  const debugScene = computed(() => props.formDataConfig?.usage_scene || 'data_query');
  const debugHistoryRecords = computed(() => debugRecords.value);
  const debugReportShow = ref(false);
  const debugPreviewFile = ref<ResultFile | null>(null);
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
  const loadDebugRecords = async () => {
    const uid = props.formDataConfig?.uid;
    if (!uid) return;
    debugRecordLoading.value = true;
    try {
      const data = await ToolManageService.fetchExecutions({
        source: 'debug',
        tool_uid: uid,
        ...debugHistoryScope(),
        page: 1,
        page_size: 10,
      });
      const rows: Array<Record<string, any>> = Array.isArray(data?.results) ? data.results : [];
      rows.forEach(row => publishExecutionDetail(row, executionListOrigin));
      debugRecords.value = rows.map(mapExecution);
    } catch (error: any) {
      if (error?.code === 'CANCEL') return;
      debugRecords.value = [];
      messageWarn(error?.message || '调试记录读取失败');
    } finally {
      debugRecordLoading.value = false;
    }
  };

  watch(debugRecordShow, (show) => {
    if (show) loadDebugRecords();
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
  let syncingResponse = false;
  // 编辑模式下，之前是否已设置过分页（用于回显时直接展示分页设置模块）
  const hasInitPagination = ref(false);
  // 编辑模式下，之前是否已设置过查询结果（一般编辑模式下都设置过，用于回显时直接展示查询结果设置模块）
  const hasInitResultConfig = ref(false);
  // 只有在“触发重新调试前”才会缓存当前分页/查询结果配置
  const hasCachedOutputConfig = ref(false);
  const resultData = ref<Array<resultDataModel> | string>('');
  // 新建时用本地示例响应撑开分页和查询结果，真实调试成功前不记为调试通过
  const previewReady = ref(false);
  const debugResultKind = ref<'' | 'json' | 'files' | 'mixed'>('');
  const jsonSchemaReady = computed(() => {
    if (debugResultKind.value === 'files') return false;
    if (debugResultKind.value === 'json' || debugResultKind.value === 'mixed') return true;
    return !!resultData.value;
  });
  const showSchemaPreview = computed(() => jsonSchemaReady.value && (previewReady.value
    || hasInitPagination.value
    || hasInitResultConfig.value
    || (isSuccess.value && isDoneDeBug.value)));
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
    const paramsConfig = readLiveParams();
    const runningId = await findRunningExecutionId();
    if (runningId) {
      deDugRef.value?.open(paramsConfig, runningId);
      return;
    }
    deDugRef.value?.init(paramsConfig);
  };

  const findRunningExecutionId = async () => {
    const currentId = deDugRef.value?.runningExecutionId?.() || '';
    if (currentId && deDugRef.value?.isProcessing?.()) return currentId;
    if (!props.isEditMode) return '';
    const uid = props.formDataConfig?.uid;
    if (!uid) return '';
    try {
      const data = await ToolManageService.fetchExecutions({
        source: 'debug',
        tool_uid: uid,
        ...debugHistoryScope(),
        page: 1,
        page_size: 1,
      });
      const row = Array.isArray(data?.results) ? data.results[0] : undefined;
      if (row && isRunningStatus(row.status) && row.execution_id) return String(row.execution_id);
    } catch (error: any) {
      if (error?.code === 'CANCEL') return '';
    }
    if (!lastDebugExecutionId.value) return '';
    try {
      const detail = await ToolManageService.fetchExecutionDetail(lastDebugExecutionId.value);
      if (isRunningStatus(detail?.status)) return lastDebugExecutionId.value;
    } catch {
      return '';
    }
    return '';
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
    isSuccess.value = false;
    isDoneDeBug.value = false;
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
      if (prevResultConfig) {
        resultConfigRef.value?.setConfigs(prevResultConfig);
      }
      if (prevPaginationConfig) {
        paginationConfigRef.value?.setPaginationConfig(prevPaginationConfig);
      }
      // 等待 setConfigs 内部 nextTick 完成后再做字段 diff
      nextTick(() => {
        nextTick(() => {
          resultConfigRef.value?.deleteNotExistedFields?.();
          paginationConfigRef.value?.deleteNotExistedFields?.();
        });
      });
    });
  };

  const emitDebugGate = () => {
    if (isDebugging.value) {
      emits('getIsDoneDeBug', false, true, false, false);
      return;
    }
    emits(
      'getIsDoneDeBug',
      isDoneDeBug.value,
      editModeIseditInfo.value,
      isSuccess.value,
      isSameInitApiConfig.value && isSameInitParamsConfig.value,
    );
  };

  const handleDebugStart = () => {
    isDebugging.value = true;
    emitDebugGate();
  };

  // 调试
  const handleDeBugDone = (
    res: any,
    isSucc: boolean,
    executionId = '',
    resultKind: 'json' | 'files' | 'mixed' = 'json',
    conditions: Array<{ label: string; value: string; hidden: boolean }> = [],
  ) => {
    isDebugging.value = false;
    // 调试失败：保留原调试结果与分页/查询结果配置，不清空
    if (executionId) lastDebugExecutionId.value = executionId;
    const finished = new Date();
    debugRecords.value = debugRecords.value.filter(item => item.id !== executionId);
    debugRecords.value.unshift({
      id: executionId || `${finished.getTime()}`,
      time: finished.toLocaleString(),
      conditions,
      durationText: '--',
      status: isSucc ? 'success' : 'failed',
      reason: isSucc ? '' : '调试失败',
      refill: {},
      finishedAt: finished.toLocaleString(),
      updatedAt: finished.toLocaleString(),
    });
    if (!isSucc) {
      redebugHint.value = false;
      isSuccess.value = false;
      isDoneDeBug.value = true;
      isSameInitParamsConfig.value = false;
      emits(
        'getIsDoneDeBug',
        isDoneDeBug.value,
        editModeIseditInfo.value,
        isSuccess.value,
        isSameInitApiConfig.value && isSameInitParamsConfig.value,
      );
      return;
    }

    // 重新调试成功后：把“重新调试前缓存”的配置回填（此时子组件刚挂载，需要 nextTick 后 set）
    const cachedOutputConfig = formData.value.output_config || {};
    const prevResultConfig = cachedOutputConfig.groups && Array.isArray(cachedOutputConfig.groups)
      ? {
        enable_grouping: !!cachedOutputConfig.enable_grouping,
        groups: cachedOutputConfig.groups,
      }
      : null;
    const prevPaginationConfig = (
      cachedOutputConfig.pagination_config
      && Array.isArray(cachedOutputConfig.pagination_config)
    )
      ? {
        enable_pagination: !!cachedOutputConfig.enable_pagination,
        pagination_config: cachedOutputConfig.pagination_config,
      }
      : null;
    const hadPreviousConfig = !!(prevResultConfig || prevPaginationConfig);

    debugResultKind.value = resultKind;
    resultData.value = resultKind === 'files' ? '' : res;
    redebugHint.value = false;
    isSuccess.value = true;
    isDoneDeBug.value = true;
    isSameInitParamsConfig.value = true;
    hasInitPagination.value = resultKind !== 'files';
    hasInitResultConfig.value = resultKind !== 'files';
    if (!formData.value.output_config) {
      formData.value.output_config = {
        enable_grouping: false,
        groups: [],
        enable_pagination: false,
        pagination_config: [],
        result_schema: undefined,
        last_debug_execution_id: undefined,
      };
    }
    formData.value.output_config.result_schema = {
      ...(formData.value.output_config.result_schema || {}),
      kind: resultKind,
      ...(resultKind === 'files' ? { tree_data: undefined } : {}),
    };

    emits(
      'getIsDoneDeBug',
      isDoneDeBug.value,
      editModeIseditInfo.value,
      isSuccess.value,
      isSameInitApiConfig.value && isSameInitParamsConfig.value,
    );
    captureBaseline();

    // 有历史配置时：回填后按新返回结构 diff，仅删除已不存在的字段
    if (hasCachedOutputConfig.value && hadPreviousConfig && (prevResultConfig || prevPaginationConfig)) {
      reapplyAndDiffOutputConfig(prevResultConfig, prevPaginationConfig);
      hasCachedOutputConfig.value = false;
    }
  };

  const initResultConfig = (data: any) => {
    if (!data.output_config?.result_schema?.tree_data) {
      return;
    }
    resultData.value = data.output_config.result_schema.tree_data;
    resultConfigRef.value?.setConfigs(data.output_config);
  };

  /** 从已保存的 config 恢复调试成功态（新建/编辑步骤切换回第一步） */
  const restoreDebugStateFromConfig = (data: any) => {
    const output = data.output_config || {};
    const schema = output.result_schema || {};
    const savedKind = schema.kind === 'json' || schema.kind === 'files' || schema.kind === 'mixed' ? schema.kind : '';
    lastDebugExecutionId.value = output.last_debug_execution_id || lastDebugExecutionId.value;
    const hasSchema = !!schema.tree_data || !!output.last_debug_execution_id || !!savedKind;
    if (!hasSchema) {
      return false;
    }
    debugResultKind.value = savedKind || (schema.tree_data ? 'json' : '');
    resultData.value = debugResultKind.value === 'files' ? '' : schema.tree_data;
    hasInitResultConfig.value = debugResultKind.value !== 'files';
    hasInitPagination.value = debugResultKind.value !== 'files' && !!schema.tree_data;
    isDoneDeBug.value = true;
    isSuccess.value = true;
    isSameInitParamsConfig.value = true;
    editModeIseditInfo.value = false;
    return true;
  };

  /** 标记需重新调试：保留已缓存的 output_config，隐藏结果区并通知父级禁用下一步/提交 */
  const applyNeedsRedebugState = () => {
    lastDebugExecutionId.value = '';
    debugResultKind.value = '';
    hasInitPagination.value = false;
    hasInitResultConfig.value = false;
    isSuccess.value = false;
    isDoneDeBug.value = false;
    isSameInitApiConfig.value = false;
    isSameInitParamsConfig.value = false;
    editModeIseditInfo.value = true;
    emits(
      'getIsDoneDeBug',
      false,
      true,
      false,
      false,
    );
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

  // 参数配置改变；needsRedebug 为 true 时表示接口相关参数发生实质变更，需重新调试
  const handleParamsConfigChange = (needsRedebug: boolean) => {
    isSameInitParamsConfig.value = !needsRedebug;

    if (!needsRedebug) {
      const apiSame = !initformData.value
        || sameConfig(formData.value.api_config, initformData.value.api_config)
        || isOnlyHeadersDescriptionChanged(formData.value.api_config, initformData.value.api_config);
      const responseSame = initResponseConfig === null || sameConfig(responseConfig.value, initResponseConfig);
      if (apiSame && responseSame) {
        restoreClean();
        return;
      }
      editModeIseditInfo.value = false;
      emitDebugGate();
      return;
    }

    // 需重新调试时：缓存当前配置，但先隐藏分页/查询结果区块（等待成功后再展示并 diff）
    cacheCurrentOutputConfig();
    if (isDoneDeBug.value) redebugHint.value = true;
    applyNeedsRedebugState();
  };

  // 判断是否只是改变了headers的description字段
  const isOnlyHeadersDescriptionChanged = (newValue: any, initValue: any): boolean => {
    if (!initValue) return false;

    // 比较除了headers之外的所有字段
    const newConfigWithoutHeaders = { ...newValue };
    const initConfigWithoutHeaders = { ...initValue };
    delete newConfigWithoutHeaders.headers;
    delete initConfigWithoutHeaders.headers;

    if (JSON.stringify(newConfigWithoutHeaders) !== JSON.stringify(initConfigWithoutHeaders)) {
      return false;
    }

    // 比较headers数组的长度
    if (newValue.headers?.length !== initValue.headers?.length) {
      return false;
    }

    // 比较headers数组中每一项的key和value，忽略description
    return newValue.headers.every((newHeader: any, index: number) => {
      const initHeader = initValue.headers[index];
      if (!initHeader) return false;
      return newHeader.key === initHeader.key && newHeader.value === initHeader.value;
    });
  };

  const normalizeCompare = (value: unknown): unknown => {
    if (value === null || value === undefined) return '';
    if (typeof value === 'number' || typeof value === 'boolean') return String(value);
    if (typeof value === 'string') return value.trim();
    if (Array.isArray(value)) return value.map(normalizeCompare);
    if (typeof value === 'object') {
      return Object.keys(value as Record<string, unknown>).sort()
        .reduce((acc, key) => {
          acc[key] = normalizeCompare((value as Record<string, unknown>)[key]);
          return acc;
        }, {} as Record<string, unknown>);
    }
    return value;
  };

  const sameConfig = (left: unknown, right: unknown) => (
    JSON.stringify(normalizeCompare(left)) === JSON.stringify(normalizeCompare(right))
  );

  const captureBaseline = () => {
    initResponseConfig = JSON.parse(JSON.stringify(responseConfig.value));
    cleanDebug.value = {
      done: isDoneDeBug.value,
      success: isSuccess.value,
      executionId: lastDebugExecutionId.value,
    };
    initformData.value = JSON.parse(JSON.stringify(formData.value));
  };

  const restoreClean = () => {
    redebugHint.value = false;
    responseFormError.value = '';
    isDoneDeBug.value = cleanDebug.value.done;
    isSuccess.value = cleanDebug.value.success;
    lastDebugExecutionId.value = cleanDebug.value.executionId;
    isSameInitApiConfig.value = true;
    isSameInitParamsConfig.value = true;
    editModeIseditInfo.value = false;
    emitDebugGate();
  };

  const onConfigEdited = () => {
    if (!isSetConfigsSuccess.value || syncingResponse || !initformData.value) return;
    const apiSame = sameConfig(formData.value.api_config, initformData.value.api_config)
      || isOnlyHeadersDescriptionChanged(formData.value.api_config, initformData.value.api_config);
    const responseSame = initResponseConfig === null || sameConfig(responseConfig.value, initResponseConfig);
    if (apiSame && responseSame) {
      restoreClean();
      return;
    }
    if (!redebugHint.value) cacheCurrentOutputConfig();
    if (isDoneDeBug.value) redebugHint.value = true;
    applyNeedsRedebugState();
    deDugRef.value?.clearPreview?.();
  };

  watch(() => formData.value.api_config, () => {
    onConfigEdited();
  }, {
    deep: true,
  });

  watch(responseConfig, () => {
    onConfigEdited();
  }, { deep: true });

  const packLiveConfig = () => {
    const live = JSON.parse(JSON.stringify(formData.value));
    live.input_variable = readLiveParams();
    live.response_config = JSON.parse(JSON.stringify(responseConfig.value));
    return packApiToolConfig(live, lastDebugExecutionId.value);
  };

  const sendSampleRequest = (payload?: { stage?: 'submit' | 'poll'; taskId?: string }) => {
    if (payload?.stage === 'poll') {
      const error = validateResponseConfig(responseConfig.value);
      if (error) {
        responseFormError.value = error;
        responseSettingsRef.value?.finishSampleRequest();
        return Promise.resolve();
      }
    }
    const paramsConfig = readLiveParams();
    return Promise.resolve(deDugRef.value?.requestSample(paramsConfig, payload))
      .finally(() => {
        responseSettingsRef.value?.finishSampleRequest();
      });
  };

  const onSample = (payload: unknown) => {
    responseSettingsRef.value?.setSample(payload);
  };

  onMounted(() => {
    fetchGlobalChoices();
    // 初始化调试结果
    if (!props.isEditMode) {
      emits('getIsDoneDeBug', false, false, false,  isSameInitApiConfig.value && isSameInitParamsConfig.value);
    }
  });
  defineExpose<Exposes>({
    // 提交获取字段
    getFields() {
      formData.value.input_variable = readLiveParams();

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
    setConfigs(data: any, options?: SetConfigsOptions) {
      if (!data) return;
      const needsRedebug = !!options?.needsRedebug;
      isParams.value = false;
      nextTick(() => {
        if (data.api_config) {
          formData.value.api_config = data.api_config;
        }
        isParams.value = data.input_variable?.length > 0;
        syncingResponse = true;
        responseConfig.value = readResponseConfig(data);
        formData.value.input_variable = unpackInputVariables(data.input_variable || [], data);
        nextTick(() => {
          syncingResponse = false;
        });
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

        // 需重新调试时：保留 output_config 供再次调试后 diff，但不恢复为调试成功
        if (needsRedebug) {
          hasCachedOutputConfig.value = !!data.output_config?.result_schema?.tree_data;
          if (hasCachedOutputConfig.value || data.output_config?.last_debug_execution_id) {
            redebugHint.value = true;
          }
          applyNeedsRedebugState();
          setTimeout(() => {
            captureBaseline();
            isSetConfigsSuccess.value = true;
          }, 0);
          return;
        }

        // 新建/编辑：若已有调试结果 schema，恢复调试态与结果配置区块
        const hasRestoredDebug = restoreDebugStateFromConfig(data);

        setTimeout(() => {
          emits(
            'getIsDoneDeBug',
            isDoneDeBug.value,
            editModeIseditInfo.value,
            isSuccess.value,
            isSameInitApiConfig.value && isSameInitParamsConfig.value,
          );
          captureBaseline();
          isSetConfigsSuccess.value = true;
        }, 0);

        // 等待 v-if 控制的 result-config / pagination-config 挂载后再回填
        if (hasRestoredDebug) {
          nextTick(() => {
            nextTick(() => {
              initResultConfig(data);
              restorePaginationConfig(data);
            });
          });
        }
      });
    },
    getDebugResult() {
      return {
        isDoneDeBug: isDoneDeBug.value && !isDebugging.value,
        isSuccess: isSuccess.value && !isDebugging.value,
        skipDebug: false,
        executionId: lastDebugExecutionId.value,
        asyncMode: responseConfig.value.mode === 'async',
      };
    },
    validate() {
      responseFormError.value = '';
      const responseError = validateResponseConfig(responseConfig.value);
      if (responseError) {
        responseFormError.value = responseError;
        return false;
      }
      const dynamicError = validateDynamicFields(paramsConfigRef.value?.getData?.() || formData.value.input_variable);
      if (dynamicError) {
        responseFormError.value = dynamicError;
        return false;
      }
      if (responseConfig.value.mode === 'async' && !lastDebugExecutionId.value) {
        responseFormError.value = '请先完成一次成功的完整调试';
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

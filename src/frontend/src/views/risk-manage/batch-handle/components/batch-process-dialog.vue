<template>
  <bk-dialog
    v-model:is-show="isShow"
    :esc-close="false"
    :quick-close="false"
    :title="t('批量处理')"
    :width="dialogWidth"
    @closed="handleClosed">
    <div
      class="risk-await-deal-wrap bk-theme-form--compact"
      data-testid="batch-process-dialog">
      <p class="batch-process-hint">
        {{ t('已选择') }} {{ count }} {{ t('条风险，提交后将按相同处理方法统一执行。') }}
      </p>
      <bk-form
        ref="formRef"
        form-type="vertical"
        :model="formData"
        :rules="rules">
        <bk-form-item
          class="risk-await-deal-method"
          :label="t('处理方法')"
          property="method"
          required>
          <bk-radio-group
            v-model="formData.method"
            class="risk-await-deal-method__group">
            <span
              v-for="action in actionOptions"
              :key="action.method"
              v-bk-tooltips="{ content: t(action.reason), disabled: action.enabled || !action.reason }">
              <bk-radio
                :disabled="!action.enabled"
                :label="action.method">
                {{ action.label }}
              </bk-radio>
            </span>
          </bk-radio-group>
        </bk-form-item>

        <template v-if="formData.method === 'closeOrder'">
          <bk-form-item
            :label="t('处理说明')"
            property="description"
            required>
            <rich-editor
              :key="editorKey"
              v-model:content="formData.description"
              class="await-deal-rich-editor"
              :default="formData.description"
              :event-fields="eventFields"
              :max-len="1000"
              :risk-fields="riskFields"
              support-variable />
          </bk-form-item>
        </template>

        <template v-else-if="formData.method === 'transfer'">
          <bk-form-item
            :label="t('转单人员')"
            property="new_operators"
            required>
            <audit-user-selector-tenant
              v-model="formData.new_operators"
              allow-create
              class="transfer-user-selector"
              :placeholder="t('请输入用户名，或通过输入$使用变量')"
              :user-group="memberVariables"
              :user-group-name="t('可使用变量')" />
          </bk-form-item>
          <bk-form-item
            :label="t('处理说明')"
            property="description"
            required>
            <rich-editor
              :key="`${editorKey}-transfer`"
              v-model:content="formData.description"
              class="await-deal-rich-editor"
              :default="formData.description"
              :event-fields="eventFields"
              :max-len="1000"
              :risk-fields="riskFields"
              support-variable />
          </bk-form-item>
        </template>

        <template v-else-if="formData.method === 'ProcessPackage'">
          <bk-form-item
            class="is-required process-package-select-item"
            :label="t('处理套餐')"
            property="pa_id">
            <bk-select
              v-model="formData.pa_id"
              filterable
              :loading="applicationLoading"
              :placeholder="t('请选择')"
              @change="handlePaIdChange">
              <bk-option
                v-for="item in enabledApplications"
                :key="item.id"
                :label="item.name"
                :value="item.id" />
            </bk-select>
          </bk-form-item>
          <bk-loading :loading="detailLoading">
            <bk-form-item
              v-if="hasUserInputParams"
              class="is-required pa-params-form-item"
              :label="t('套餐参数')"
              property="pa_params">
              <div class="pa-params-grid">
                <template
                  v-for="(val, index) in sortedParams"
                  :key="`${val.key}-${index}`">
                  <bk-form-item
                    v-if="isUserInput(val) && !val.is_hide"
                    class="pa-params-field"
                    :label="val.name"
                    :property="`pa_params.${val.key}`"
                    required
                    :rules="[{
                      message: t('不能为空'),
                      validator: (value: PackageParamValue) => isPackageParamFilled(value),
                    }]">
                    <application-parameter
                      v-model="formData.pa_params[val.key]"
                      clearable
                      :config="val"
                      :detail-data="{}"
                      :event-data-list="eventDataList"
                      insert-by-field-name
                      :risk-field-list="riskFields"
                      use-field-insert
                      :user-group="memberVariables"
                      :user-group-name="t('可使用变量')" />
                    <template #label>
                      <span
                        v-bk-tooltips="{ content: t(val.desc), disabled: !val.desc }"
                        :class="val.desc ? 'label-name underline' : 'label-name'">
                        {{ val.name }}
                      </span>
                    </template>
                  </bk-form-item>
                </template>
              </div>
            </bk-form-item>
          </bk-loading>
          <bk-form-item
            class="auto-close-risk-form-item"
            label="">
            <bk-checkbox v-model="formData.auto_close_risk">
              <span style="font-size: 12px;">{{ t('套餐执行成功后自动关单') }}</span>
            </bk-checkbox>
          </bk-form-item>
        </template>

        <template v-else-if="formData.method === 'misreport'">
          <bk-alert
            class="misreport-alert"
            theme="warning"
            :title="availability.allClosed
              ? t('策略方案可能采集误报数据作为优化依据，请谨慎确认是否为误报？')
              : t('标记误报后，风险单会自动关闭，请谨慎确认是否为误报？')" />
          <bk-form-item
            :label="t('误报说明')"
            property="misreport_description"
            required>
            <rich-editor
              :key="`${editorKey}-misreport`"
              v-model:content="formData.misreport_description"
              class="await-deal-rich-editor"
              :default="formData.misreport_description"
              :event-fields="eventFields"
              :max-len="1000"
              :risk-fields="riskFields"
              support-variable />
          </bk-form-item>
          <span
            v-bk-tooltips="{
              content: t('所选风险不属于同一审计策略，无法批量加白'),
              disabled: availability.strategyUnique,
            }"
            class="whitelist-together-wrap"
            :class="{ 'is-disabled': !availability.strategyUnique }">
            <bk-checkbox
              v-model="withWhitelist"
              class="whitelist-together"
              data-testid="batch-whitelist-together"
              :disabled="!availability.strategyUnique">
              {{ t(roleText.text.value.together) }}
            </bk-checkbox>
          </span>
          <risk-whitelist-form
            v-if="withWhitelist && availability.strategyUnique"
            ref="whitelistFormRef"
            data-testid="batch-whitelist-form"
            embedded
            locked-type="false_positive"
            :initial-scope="initialScope"
            locked-type="false_positive"
            :scene-id="availability.sceneId"
            show-apply-hint />
        </template>

        <template v-else-if="formData.method === 'whitelist'">
          <risk-whitelist-form
            ref="whitelistFormRef"
            data-testid="batch-whitelist-form"
            embedded
            :initial-scope="initialScope"
            :scene-id="availability.sceneId"
            show-apply-hint />
        </template>

        <template v-else-if="formData.method === 'unmisreport'">
          <bk-alert
            class="misreport-alert"
            theme="warning"
            :title="t('解除误报后，风险单会重新打开至“待处理” 请谨慎确认是否解除误报？')" />
          <bk-form-item
            :label="t('处理人')"
            property="unmisreport_operators"
            required>
            <audit-user-selector-tenant
              v-model="formData.unmisreport_operators"
              class="transfer-user-selector"
              multiple />
          </bk-form-item>
        </template>

        <template v-else-if="formData.method === 'bksecDispatch'">
          <div
            class="bksec-batch-preview"
            data-testid="batch-bksec-preview">
            <div
              v-if="!bksecPreview.error.value"
              class="bksec-batch-preview__title">
              <span class="bksec-batch-preview__title-text">
                {{ t('BKSEC工单信息') }}
              </span>
              <span class="bksec-batch-preview__title-desc">
                {{ t('共 {count} 张工单，每条风险单生成一张', { count }) }}
              </span>
            </div>
            <bk-select
              v-if="riskIds.length > 1"
              v-model="bksecPreviewRiskId"
              class="bksec-batch-preview__select"
              filterable
              :placeholder="t('请选择风险单')">
              <bk-option
                v-for="item in bksecRiskOptions"
                :id="item.id"
                :key="item.id"
                :name="item.name" />
            </bk-select>
            <bk-loading :loading="bksecPreview.loading.value">
              <ticket-preview-panel
                :error="bksecPreview.error.value"
                :rows="bksecPreview.rows.value"
                :warnings="bksecPreview.warnings.value"
                @retry="loadBksecPreview" />
            </bk-loading>
          </div>
        </template>
      </bk-form>
      <whitelist-confirm-dialog ref="confirmRef" />
      <div
        v-if="failures.length"
        class="batch-process-failures"
        data-testid="batch-handle-failures">
        <div>{{ t('部分风险处理失败') }}</div>
        <div
          v-for="item in failures"
          :key="item.risk_id">
          {{ item.risk_id }}：{{ item.reason }}
        </div>
      </div>
    </div>
    <template #footer>
      <bk-button
        data-testid="batch-process-submit"
        :loading="isSubmitting"
        theme="primary"
        @click="handleSubmit">
        {{ t('确定') }}
      </bk-button>
      <bk-button

        :disabled="isSubmitting"
        style="margin-left: var(--bk-theme-space-8)"
        @click="handleCancel">
        {{ t('取消') }}
      </bk-button>
    </template>
  </bk-dialog>
</template>

<script setup lang="ts">
  import DOMPurify from 'dompurify';
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import MetaManageService from '@service/meta-manage';
  import ProcessApplicationManageService from '@service/process-application-manage';
  import SoapManageService from '@service/soap-manage';

  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';
  import useWhitelistRoleText, { getWhitelistApplySuccess } from '@hooks/use-whitelist-role-text';

  import type { WhitelistType } from '@model/risk-whitelist/whitelist';

  import ApplicationParameter from '@components/application-parameter/index.vue';
  import RichEditor from '@components/editor/index.vue';
  import RiskWhitelistForm from '@components/risk-whitelist-form/index.vue';
  import WhitelistConfirmDialog from '@components/whitelist-confirm-dialog/index.vue';

  import { buildScopeFromRisk } from '@views/risk-manage/whitelist';

  import TicketPreviewPanel from '@views/risk-manage/bksec-dispatch/ticket-preview-panel.vue';
  import { useTicketPreview } from '@views/risk-manage/bksec-dispatch/use-ticket-preview';

  import {
    submitBatchProcess,
    submitBatchWhitelist,
    submitBksecDispatch,
    type PackageParamValue,
  } from '../adapter';
  import {
    defaultBatchAction,
    type BatchActionId,
    type BatchAvailability,
    type BatchRiskRow,
  } from '../evaluate';

  import {
    buildSubmitPaParams,
    isUserInput,
    syncPaParamVisibility,
  } from '@/utils/assist/pa-param-submit';
  import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

  interface FieldItem {
    id: string;
    name: string;
  }

  interface PackageParam {
    custom_type?: string;
    desc: string;
    index: number;
    key: string;
    name: string;
    show_type: string;
    source_type?: string;
    type?: string;
    is_hide?: boolean;
    hide_condition?: Array<{ operator: string; value: string | number; constant_key: string }>;
  }

  interface Props {
    count: number;
    riskIds: string[];
    riskOptions?: BatchRiskRow[];
    availability: BatchAvailability;
    scope?: 'scene' | 'all';
    riskFields?: FieldItem[];
    eventFields?: FieldItem[];
    username?: string;
  }

  const props = withDefaults(defineProps<Props>(), {
    scope: 'scene',
    username: '',
    riskFields: () => [],
    eventFields: () => [],
    riskOptions: () => [],
  });

  const emit = defineEmits<{(e: 'success'): void }>();

  const METHOD_BY_ACTION: Record<BatchActionId, string> = {
    close: 'closeOrder',
    transfer: 'transfer',
    package: 'ProcessPackage',
    misreport: 'misreport',
    unmisreport: 'unmisreport',
    whitelist: 'whitelist',
    bksec: 'bksecDispatch',
  };

  const ACTION_BY_METHOD: Record<string, BatchActionId> = {
    closeOrder: 'close',
    transfer: 'transfer',
    ProcessPackage: 'package',
    misreport: 'misreport',
    unmisreport: 'unmisreport',
    whitelist: 'whitelist',
    bksecDispatch: 'bksec',
  };

  const { t } = useI18n();
  const { messageSuccess, messageError } = useMessage();
  const roleText = useWhitelistRoleText(computed(() => props.availability.sceneId));
  const isShow = ref(false);
  const isSubmitting = ref(false);
  const editorKey = ref(0);
  const formRef = ref();
  const whitelistFormRef = ref<InstanceType<typeof RiskWhitelistForm>>();
  const confirmRef = ref<InstanceType<typeof WhitelistConfirmDialog>>();
  const withWhitelist = ref(false);
  const failures = ref<Array<{ risk_id: string; reason: string }>>([]);
  const hasProcessed = ref(false);
  const paramsDetailData = ref<Record<string, PackageParam>>({});
  const bksecPreview = useTicketPreview();
  const bksecPreviewRiskId = ref('');

  const createForm = () => {
    const action = defaultBatchAction(props.availability.actions);
    return {
      method: action ? METHOD_BY_ACTION[action] : '',
      description: '',
      misreport_description: '',
      new_operators: [] as string[],
      unmisreport_operators: (props.username ? [props.username] : []) as string[],
      pa_id: '',
      pa_params: {} as Record<string, PackageParamValue>,
      auto_close_risk: false,
    };
  };

  const formData = ref(createForm());

  const actionLabels: Record<Exclude<BatchActionId, 'whitelist'>, string> = {
    close: '人工关单',
    transfer: '转单',
    package: '处理套餐',
    misreport: '标记误报',
    unmisreport: '解除误报',
    bksec: 'BKSEC发单',
  };

  const actionOptions = computed(() => props.availability.actions
    .filter(action => action.visible !== false)
    .map(action => ({
      ...action,
      method: METHOD_BY_ACTION[action.id],
      label: action.id === 'whitelist' ? t(roleText.text.value.method) : t(actionLabels[action.id]),
    })));

  const bksecRiskOptions = computed(() => props.riskIds.map((id) => {
    const row = (props.riskOptions || []).find(item => String(item.risk_id) === id);
    const title = String(row?.title || '').trim();
    return {
      id,
      name: title ? `${id} | ${title}` : id,
    };
  }));

  const loadBksecPreview = () => {
    if (!bksecPreviewRiskId.value) {
      bksecPreview.reset();
      return;
    }
    bksecPreview.load(bksecPreviewRiskId.value);
  };

  const initialScope = computed(() => (
    props.availability.strategyUnique
      ? buildScopeFromRisk({ strategy_id: props.availability.strategyId })
      : null
  ));

  const dialogWidth = computed(() => (formData.value.method === 'ProcessPackage' ? 1080 : 960));

  const eventDataList = computed(() => props.eventFields.map(item => ({
    id: item.id,
    lable: item.name,
    value: '',
  })));

  const sortedParams = computed(() => Object.values(paramsDetailData.value)
    .sort((prev, next) => prev.index - next.index));

  const hasTransferOperators = (value: string | string[] | undefined) => (
    Array.isArray(value) ? value.length > 0 : Boolean(value)
  );

  const isPackageParamFilled = (value: PackageParamValue) => {
    if (!value) {
      return false;
    }
    const fieldEmpty = value.field === undefined || value.field === null || value.field === '';
    const raw = value.value;
    const valueEmpty = raw === undefined
      || raw === null
      || raw === ''
      || (Array.isArray(raw) && raw.length === 0);
    return !(fieldEmpty && valueEmpty);
  };

  const richTextLength = (html: string) => DOMPurify.sanitize(html || '', { ALLOWED_TAGS: [] }).trim().length;

  const isRichTextNotEmpty = (html: string) => richTextLength(html) > 0;

  const rules = {
    method: [{
      required: true,
      message: t('请选择处理方法'),
      trigger: 'change',
    }],
    description: [{
      validator: (value: string) => !['closeOrder', 'transfer'].includes(formData.value.method)
        || isRichTextNotEmpty(value),
      message: t('说明不能为空'),
      trigger: 'change',
    }],
    misreport_description: [{
      validator: (value: string) => formData.value.method !== 'misreport' || isRichTextNotEmpty(value),
      message: t('误报说明不能为空'),
      trigger: 'change',
    }],
    new_operators: [{
      validator: (value: string[]) => formData.value.method !== 'transfer' || hasTransferOperators(value),
      message: t('转单人不能为空'),
      trigger: 'change',
    }],
    unmisreport_operators: [{
      validator: (value: string[]) => formData.value.method !== 'unmisreport' || hasTransferOperators(value),
      message: t('处理人不能为空'),
      trigger: 'change',
    }],
    pa_id: [{
      validator: (value: string) => formData.value.method !== 'ProcessPackage' || Boolean(value),
      message: t('处理套餐不能为空'),
      trigger: 'change',
    }],
  };

  const {
    data: processApplicationList,
    loading: applicationLoading,
    run: fetchApplications,
  } = useRequest(ProcessApplicationManageService.fetchApplicationsAll, {
    defaultValue: [],
  });

  const enabledApplications = computed(() => (
    processApplicationList.value.filter(item => item.is_enabled)
  ));

  const {
    loading: detailLoading,
    run: fetchDetail,
  } = useRequest(SoapManageService.fetchDetail, {
    defaultValue: {},
    onSuccess(data: Record<string, PackageParam>) {
      const detail: Record<string, PackageParam> = {};
      Object.keys(data || {}).forEach((key) => {
        const item = data[key];
        const normalized = {
          ...item,
          key: item.key || key,
          type: 'self',
          is_hide: false,
        };
        detail[normalized.key] = normalized;
      });
      paramsDetailData.value = detail;
      formData.value.pa_params = {};
      syncPaParamVisibility(formData.value.pa_params, Object.values(paramsDetailData.value));
    },
  });

  const hasUserInputParams = computed(() => Object.values(paramsDetailData.value).some(isUserInput));

  watch(() => formData.value.method, (method) => {
    formRef.value?.clearValidate?.();
    if (method === 'bksecDispatch') {
      // 只写 riskId，由下方 watch 统一拉预览，避免切换方法时重复请求 ticket/preview
      bksecPreviewRiskId.value = props.riskIds[0] || '';
      return;
    }
    bksecPreviewRiskId.value = '';
    bksecPreview.reset();
  });

  watch(bksecPreviewRiskId, () => {
    if (formData.value.method === 'bksecDispatch') {
      loadBksecPreview();
    }
  });

  watch(
    () => formData.value.pa_params,
    paParams => syncPaParamVisibility(paParams, Object.values(paramsDetailData.value)),
    { deep: true },
  );

  const resetForm = () => {
    formData.value = createForm();
    withWhitelist.value = false;
    paramsDetailData.value = {};
    failures.value = [];
    hasProcessed.value = false;
    bksecPreviewRiskId.value = '';
    bksecPreview.reset();
    editorKey.value += 1;
    formRef.value?.clearValidate?.();
  };

  const handleClosed = () => {
    const shouldRefresh = hasProcessed.value;
    resetForm();
    if (shouldRefresh) {
      emit('success');
    }
  };

  const handleCancel = () => {
    isShow.value = false;
    handleClosed();
  };

  const loadPackages = () => {
    processApplicationList.value = [];
    const packageEnabled = props.availability.actions.some(action => action.id === 'package' && action.enabled);
    if (!packageEnabled) {
      return;
    }
    const sceneId = props.scope === 'scene'
      ? getSceneSystemParams().scope_id || props.availability.sceneId
      : props.availability.sceneId;
    if (sceneId) {
      fetchApplications({
        scene_id: sceneId,
        include_builtin: false,
      });
    }
  };

  const {
    data: memberVariableSource,
    run: fetchMemberVariables,
  } = useRequest(MetaManageService.fetchVariableList, {
    defaultValue: [],
    manual: true,
  });

  const memberVariables = computed(() => {
    const list = Array.isArray(memberVariableSource.value) ? memberVariableSource.value : [];
    return list.map((item: { value?: string; label?: string }) => ({
      id: String(item.value || ''),
      name: `${item.value}(${item.label})`,
    })).filter(item => item.id);
  });

  const open = () => {
    resetForm();
    loadPackages();
    if (!memberVariables.value.length) {
      fetchMemberVariables();
    }
    isShow.value = true;
  };

  const handlePaIdChange = (id: string) => {
    const templateId = processApplicationList.value.find(item => item.id === id)?.sops_template_id;
    if (!templateId) {
      paramsDetailData.value = {};
      formData.value.pa_params = {};
      return;
    }
    fetchDetail({ id: String(templateId) });
  };

  const handleSubmit = async () => {
    try {
      await formRef.value?.validate?.();
    } catch {
      return;
    }
    const action = ACTION_BY_METHOD[formData.value.method];
    if (!props.riskIds.length || isSubmitting.value || !action) {
      return;
    }
    const descriptionByMethod: Record<string, string> = {
      closeOrder: formData.value.description,
      transfer: formData.value.description,
      misreport: formData.value.misreport_description,
    };
    const description = descriptionByMethod[formData.value.method] || '';
    if (richTextLength(description) > 1000) {
      messageError(t('最多 1000 字'));
      return;
    }
    if (formData.value.method === 'ProcessPackage') {
      const visible = sortedParams.value.filter(item => isUserInput(item) && !item.is_hide);
      const filled = visible.every(item => isPackageParamFilled(formData.value.pa_params[item.key]));
      if (!filled) {
        messageError(t('套餐参数不能为空'));
        return;
      }
    }
    const useWhitelist = formData.value.method === 'whitelist'
      || (formData.value.method === 'misreport' && withWhitelist.value);
    if (useWhitelist) {
      if (!whitelistFormRef.value?.validate()) {
        messageError(t('请完整填写加白信息'));
        return;
      }
      const payload = whitelistFormRef.value.getPayload();
      const whitelistType = payload.whitelist_type as WhitelistType;
      const confirmed = await confirmRef.value?.open({
        scope: payload.match_scope,
        whitelistType: payload.whitelist_type,
        validityMode: payload.validity_mode || 'permanent',
        customDays: payload.custom_days,
        source: 'risk',
        sceneId: props.availability.sceneId,
      });
      if (!confirmed) {
        return;
      }
      isSubmitting.value = true;
      failures.value = [];
      try {
        const withMisreport = formData.value.method === 'misreport';
        const receipt = await submitBatchWhitelist({
          riskIds: props.riskIds,
          payload: withMisreport
            ? { ...payload, whitelist_type: 'false_positive' }
            : payload,
          withMisreport,
          misreportVia: 'bulk',
          misreportDescription: formData.value.misreport_description,
        });
        if (receipt.failed.length) {
          failures.value = receipt.failed;
          hasProcessed.value = hasProcessed.value || receipt.success_count > 0;
          return;
        }
        messageSuccess(t(formData.value.method === 'misreport'
          ? roleText.text.value.misreportSuccess
          : getWhitelistApplySuccess(whitelistType, roleText.isDirectActivate.value)));
        isShow.value = false;
        emit('success');
      } catch {
        // 请求层已提示错误，弹窗保持打开
      } finally {
        isSubmitting.value = false;
      }
      return;
    }
    if (action === 'whitelist') {
      return;
    }
    if (action === 'bksec') {
      isSubmitting.value = true;
      failures.value = [];
      try {
        const receipt = await submitBksecDispatch(props.riskIds);
        if (receipt.failed.length) {
          failures.value = receipt.failed;
          hasProcessed.value = hasProcessed.value || receipt.success_count > 0;
          if (receipt.success_count > 0) {
            messageSuccess(t('部分风险 BKSEC 发单成功'));
          }
          return;
        }
        messageSuccess(t('BKSEC发单成功'));
        isShow.value = false;
        emit('success');
      } catch {
        // 请求层已提示错误，弹窗保持打开
      } finally {
        isSubmitting.value = false;
      }
      return;
    }
    isSubmitting.value = true;
    failures.value = [];
    try {
      const receipt = await submitBatchProcess({
        action,
        riskIds: props.riskIds,
        description,
        operators: formData.value.method === 'unmisreport'
          ? formData.value.unmisreport_operators
          : formData.value.new_operators,
        paId: formData.value.pa_id,
        paParams: buildSubmitPaParams(formData.value.pa_params, Object.values(paramsDetailData.value)),
        autoCloseRisk: formData.value.auto_close_risk,
      });
      if (receipt.failed.length) {
        failures.value = receipt.failed;
        hasProcessed.value = hasProcessed.value || receipt.success_count > 0;
        return;
      }
      messageSuccess(t('操作成功'));
      isShow.value = false;
      emit('success');
    } catch {
      // 请求层已提示错误，弹窗保持打开
    } finally {
      isSubmitting.value = false;
    }
  };

  defineExpose({ open });
</script>

<style lang="postcss" scoped>
  .risk-await-deal-wrap {
    font-size: 12px;
  }

  .batch-process-hint {
    margin: 0 0 var(--bk-theme-space-16);
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-default);
  }

  .bksec-batch-preview__title {
    display: flex;
    margin-bottom: var(--bk-theme-space-12);
    gap: var(--bk-theme-space-8);
    align-items: baseline;
  }

  .bksec-batch-preview__title-text {
    font-size: var(--bk-theme-font-size-base);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-strong);
  }

  .bksec-batch-preview__title-desc {
    font-size: var(--bk-theme-font-size-sm);
    line-height: 20px;
    color: var(--bk-theme-text-default);
    font-weight: 400;
  }

  .bksec-batch-preview__select {
    width: 100%;
    margin-bottom: var(--bk-theme-space-12);
  }

  .misreport-alert {
    margin-bottom: var(--bk-theme-space-16);
  }

  .whitelist-together {
    margin-bottom: var(--bk-theme-space-12);
  }

  .whitelist-together-wrap.is-disabled :deep(.bk-checkbox) {
    pointer-events: none;
  }

  .risk-await-deal-wrap :deep(.bk-form),
  .risk-await-deal-wrap :deep(.bk-form-item),
  .risk-await-deal-wrap :deep(.bk-form-content) {
    width: 100%;
    max-width: 100%;
  }

  .risk-await-deal-wrap :deep(.bk-form-content) {
    line-height: 20px;
  }

  .risk-await-deal-wrap :deep(.bk-form-item) {
  }

  .risk-await-deal-wrap :deep(.bk-form-item:last-child) {
  }

  .risk-await-deal-wrap :deep(.bk-form-error) {
    position: static;
    display: block;
    padding-top: var(--bk-theme-space-4);
    line-height: 18px;
  }

  .risk-await-deal-wrap :deep(.bk-form-label) {
    padding-bottom: 0;
    margin-bottom: var(--bk-theme-space-6);
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-strong);
  }

  .risk-await-deal-method__group {
    display: flex;
    flex-wrap: wrap;
    gap: var(--bk-theme-space-8) var(--bk-theme-space-24);
  }

  .risk-await-deal-method__group :deep(.bk-radio),
  .risk-await-deal-method__group :deep(.bk-radio .bk-radio-label) {
    font-size: 12px;
    font-weight: 400;
    line-height: 20px;
    color: var(--bk-theme-text-default);
  }

  .risk-await-deal-method__group :deep(.bk-radio.is-disabled),
  .risk-await-deal-method__group :deep(.bk-radio.is-disabled .bk-radio-label) {
    color: var(--bk-theme-border-strong);
    cursor: not-allowed;
  }

  .risk-await-deal-method__group :deep(.bk-radio.is-disabled .bk-radio-input) {
    cursor: not-allowed;
    background-color: var(--bk-theme-table-header-bg);
    border-color: var(--bk-theme-border-default);
  }

  .risk-await-deal-wrap :deep(.bk-select),
  .risk-await-deal-wrap :deep(.bk-input),
  .risk-await-deal-wrap :deep(.transfer-user-selector),
  .risk-await-deal-wrap :deep(.pa-params-grid .bk-user-selector) {
    width: 100%;
  }

  .risk-await-deal-wrap :deep(.bk-user-selector) {
    min-width: 0;
  }

  .risk-await-deal-wrap :deep(.bk-user-selector .custom-tag) {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  :deep(.await-deal-rich-editor),
  :deep(.await-deal-rich-editor .editor-wrap),
  :deep(.await-deal-rich-editor .quill-editor) {
    width: 100%;
    max-width: 100%;
    box-sizing: border-box;
  }

  :deep(.await-deal-rich-editor .ql-container) {
    min-height: 180px;
  }

  :deep(.await-deal-rich-editor .ql-toolbar.ql-snow),
  :deep(.await-deal-rich-editor .ql-container.ql-snow) {
    border-color: var(--bk-theme-border-default);
  }

  :deep(.await-deal-rich-editor .ql-toolbar.ql-snow) {
    height: 64px;
    border-radius: var(--bk-theme-radius-8) var(--bk-theme-radius-8) 0 0;
  }

  :deep(.await-deal-rich-editor .ql-container.ql-snow) {
    border-radius: 0 0 var(--bk-theme-radius-8) var(--bk-theme-radius-8);
  }

  .process-package-select-item {
    margin-bottom: 0 !important;
  }

  .pa-params-form-item {
    margin-top: var(--bk-theme-space-24) !important;
    margin-bottom: 0 !important;
  }

  .pa-params-form-item :deep(.bk-form-content) {
    max-width: 100%;
  }

  .auto-close-risk-form-item {
    margin-top: var(--bk-theme-space-24) !important;
    margin-bottom: 0 !important;
  }

  .pa-params-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: var(--bk-theme-space-16);
    padding: var(--bk-theme-space-16) var(--bk-theme-space-12);
    background: var(--bk-theme-surface-muted);
    border: 1px solid var(--bk-theme-border-default);
    border-radius: var(--bk-theme-tag-radius);
  }

  .pa-params-grid :deep(.bk-select),
  .pa-params-grid :deep(.bk-input:not(textarea, .bk-textarea)),
  .pa-params-grid :deep(.bk-date-picker),
  .pa-params-grid :deep(.bk-date-picker-rel),
  .pa-params-grid :deep(.bk-date-picker-editor),
  .pa-params-grid :deep(.pa-user-selector.bk-user-selector),
  .pa-params-grid :deep(.pa-user-selector .user-selector-input) {
    height: 32px;
    max-height: 32px;
    min-height: 32px;
    box-sizing: border-box;
  }

  .pa-params-grid :deep(.field-insert-wrapper:not(.is-textarea).has-suffix) {
    height: 32px;
    align-items: center;
  }

  .pa-params-grid :deep(.field-insert-wrapper:not(.is-textarea) .field-insert-wrapper__main),
  .pa-params-grid :deep(.field-insert-wrapper:not(.is-textarea) .field-insert-wrapper__control),
  .pa-params-grid :deep(.field-insert-wrapper:not(.is-textarea) .field-insert-wrapper__suffix-host),
  .pa-params-grid :deep(.field-insert-wrapper:not(.is-textarea) .field-insert-wrapper__suffix) {
    height: 32px;
    max-height: 32px;
    min-height: 32px;
    box-sizing: border-box;
  }

  .pa-params-field {
    width: 100%;
    margin-bottom: 0 !important;
  }

  .pa-params-field :deep(.bk-form-item) {
    display: block;
  }

  .pa-params-field :deep(.bk-form-label) {
    width: 100% !important;
    padding-bottom: 0;
    text-align: left;
  }

  .pa-params-field :deep(.bk-form-label::after) {
    display: none;
  }

  .pa-params-field :deep(.bk-form-content) {
    max-width: 100%;
    min-width: 0;
    margin-left: 0 !important;
  }

  .label-name::after {
    margin-left: var(--bk-theme-space-4);
    color: var(--bk-theme-color-danger-2);
    content: '*';
  }

  .underline {
    border-bottom: 1px dashed var(--bk-theme-border-strong);
  }

  .batch-process-failures {
    margin-top: var(--bk-theme-space-16);
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-color-danger-2);
  }
</style>

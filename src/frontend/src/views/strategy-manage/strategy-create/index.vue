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
    class="strategy-step-bar"
    :class="{ 'is-stuck': stepBarStuck }">
    <template
      v-for="(step, index) in steps"
      :key="step.title">
      <div class="strategy-step-item">
        <span
          class="strategy-step-index"
          :class="{
            'is-current': index + 1 === currentStep,
            'is-done': index + 1 < currentStep,
          }">
          <audit-icon
            v-if="index + 1 < currentStep"
            type="check-line" />
          <template v-else>{{ index + 1 }}</template>
        </span>
        <span class="strategy-step-title">{{ step.title }}</span>
      </div>
      <span
        v-if="index < steps.length - 1"
        class="strategy-step-line"
        :class="{ 'is-done': index + 1 < currentStep }" />
    </template>
  </div>

  <step-basic-info-loading
    v-if="showInitialStepPlaceholder"
    :status="detailStatus === 'failed' ? 'failed' : 'loading'"
    @retry="loadStrategyDetail" />
  <keep-alive v-if="showStepContent">
    <component
      :is="renderCom"
      :key="currentStep"
      ref="comRef"
      :edit-data="editData"
      :form-data="formData"
      :is-edit-data-loading="isEditDataLoading"
      :select="fieldSelectOptions"
      :strategy-name="formData.strategy_name"
      :strategy-type="formData.strategy_type"
      :submit-on-next="submitBksecOnReport"
      style="margin-bottom: 24px;"
      @cancel="handleCancel"
      @next-step="(step: any, params: any) => handleNextStep(step, params)"
      @previous-step="(step: number, params: any) => handlePreviousStep(step, params)"
      @reset-hit-conditions="handleResetHitConditions"
      @save-current-step="handleSaveCurrentStep"
      @save-draft="handleSaveDraft"
      @show-preview="showPreview = true"
      @submit-data="handleSubmit" />
  </keep-alive>

  <!-- 保存中 loading：Dialog 实现，esc 不关闭、无底部按钮 -->
  <bk-dialog
    v-model:is-show="showSaveDialog"
    :close-icon="false"
    :esc-close="false"
    :quick-close="false"
    show-mask
    width="400">
    <div class="save-dialog-body">
      <bk-loading
        loading
        mode="spin"
        size="small"
        theme="primary" />
      <div class="save-dialog-text">
        {{ saveDialogText }}
      </div>
    </div>
    <template #footer />
  </bk-dialog>

  <audit-sideslider
    ref="sidesliderRef"
    v-model:isShow="showPreview"
    :show-footer="false"
    :title="t('风险单预览')"
    :width="960">
    <div>
      <preview :risk-data="formData" />
    </div>
  </audit-sideslider>
</template>

<script setup lang='ts'>
  import { openAuditConfirm } from '@utils/assist/audit-confirm';
  import _ from 'lodash';
  import {
    computed,
    onBeforeUnmount,
    onMounted,
    provide,
    ref,
    // toRaw,
    watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import BksecManageService from '@service/bksec-manage';
  import MetaManageService from '@service/meta-manage';
  import StrategyManageService from '@service/strategy-manage';

  import StrategyModel from '@model/strategy/strategy';
  import StrategyFieldEvent from '@model/strategy/strategy-field-event';

  import eventReport from './components/event-report/index.vue';
  import Preview from './components/preview/index.vue';
  import StepBasicInfo from './components/step-basic-info/index.vue';
  import StepBasicInfoLoading from './components/step-basic-info/loading.vue';
  import StepBksec from './components/step-bksec/index.vue';
  import StepRiskRules from './components/step-risk-rules/index.vue';
  import Step2 from './components/step2/index.vue';
  import Step3 from './components/step3/index.vue';

  import useMessage from '@/hooks/use-message';
  import useRequest from '@/hooks/use-request';
  import useRouterBack from '@hooks/use-router-back';
  import {
    clampStrategyStep,
    getRequestedStrategyStep,
    isBksecCapabilityVisible,
  } from '@utils/feature-toggle';
  import {
    buildStrategyCreatePayload,
    createEmptyAssignWhere,
    enrichFieldDisplayNames,
    hasFilledWhereConditions,
    parseStrategyDetailToForm,
    useRawNameAsFieldAlias,
  } from './utils/strategy-protocol';
  import {
    getStrategyBindingScope,
    getStrategyRouteNames,
    isDraftStrategyStatus,
    isPlatformStrategyRoute,
    isStrategyCloneRoute,
    isStrategyEditRoute,
  } from '../utils/strategy-routes';
  import { STRATEGY_SHOW_SAVE_DRAFT_KEY } from './composables/use-strategy-config-lock';


  interface IFormData {
    strategy_id?: number,
    strategy_name: string,
    tags: Array<string>,
    description: string,
    control_id: string,
    control_version?: number,
    configs: Record<string, any>,
    status: string,
    risk_level: string,
    risk_hazard: string,
    risk_guidance: string,
    risk_title: string,
    strategy_type: string,
    event_data_field_configs: StrategyFieldEvent['event_data_field_configs'],
    event_basic_field_configs: StrategyFieldEvent['event_basic_field_configs'],
    event_evidence_field_configs: StrategyFieldEvent['event_evidence_field_configs'],
    risk_meta_field_config: StrategyFieldEvent['risk_meta_field_config'],
    processor_groups: Array<any>,
    notice_groups: Array<any>,
    report_enabled: boolean,
    report_auto_render: boolean,
    report_config: Record<string, any>,
    rules?: Array<Record<string, any>>,
    assign_rules?: Array<Record<string, any>>,
    default_assign_rule?: Record<string, any>,
    dispatch_rules?: Array<Record<string, any>>,
    binding_type?: string,
    visibility?: Record<string, any>,
    scene_id?: string | number,
    hit_conditions_reset_seq?: number,
    bksecEnabled: boolean,
    bksecProjectId: string | null,
    bksecRiskTypeId: string | null,
    bksecRiskTypeName?: string,
    bksecFieldValues: Record<string, string>,
    bksecFieldMeta?: Array<{ key: string; name: string; required: boolean }>,
  }

  const router = useRouter();
  const route = useRoute();
  const strategyRoutes = getStrategyRouteNames(route);
  useRouterBack(() => {
    router.push({
      name: strategyRoutes.list,
    });
  });
  const { messageSuccess } = useMessage();
  const { t } = useI18n();

  // 全局策略（平台）含第 5 步「风险分派规则」；审计策略（场景）仅 4 步
  const hasAssignStep = isPlatformStrategyRoute(route.name);

  const bksecFeatureEnabled = ref(false);
  const bksecFeatureLoaded = ref(hasAssignStep);
  const showBksecStep = computed(() => (
    !hasAssignStep && isBksecCapabilityVisible(bksecFeatureLoaded.value, bksecFeatureEnabled.value)
  ));
  const submitBksecOnReport = computed(() => (
    !hasAssignStep && bksecFeatureLoaded.value && !bksecFeatureEnabled.value
  ));
  const comMap = computed(() => ({
    1: StepBasicInfo,
    2: StepRiskRules,
    3: Step2,
    4: eventReport,
    5: hasAssignStep ? Step3 : StepBksec,
  }));
  const steps = computed(() => {
    const list = [
      { title: t('基础信息') },
      { title: t('风险发现规则') },
      { title: t('单据展示') },
      { title: t('事件调查报告') },
    ];
    if (hasAssignStep) list.push({ title: t('风险分派规则') });
    else if (showBksecStep.value) list.push({ title: t('BKSEC安全工单') });
    return list;
  });
  const maxStep = computed(() => steps.value.length);
  const normalizeStep = (step: unknown): 1 | 2 | 3 | 4 | 5 => (
    clampStrategyStep(getRequestedStrategyStep(step), maxStep.value) as 1 | 2 | 3 | 4 | 5
  );

  const initialStep = getRequestedStrategyStep(route.query.step || 1);
  const targetStep = ref<1 | 2 | 3 | 4 | 5>(initialStep);
  const currentStep = ref<1 | 2 | 3 | 4 | 5>(1);
  const stepBarStuck = ref(false);
  let stepBarScroller: HTMLElement | null = null;
  const syncStepBarStuck = () => {
    stepBarStuck.value = !!stepBarScroller && stepBarScroller.scrollTop > 0;
  };
  const comRef = ref();

  const renderCom = computed(() => {
    if (!hasAssignStep && currentStep.value === 5 && !showBksecStep.value) {
      return undefined;
    }
    return comMap.value[currentStep.value as keyof typeof comMap.value];
  });

  // 预期结果为空时等价 select *，字段关联/管理字段回退为数据源全部字段
  // 未配置预期结果时不使用字段别名，入库字段名保持 raw_name
  const fieldSelectOptions = computed(() => {
    const tableFields = formData.value.configs?.table_fields || [];
    const select = formData.value.configs?.select;
    const source = Array.isArray(select) && select.length ? select : tableFields;
    const enriched = enrichFieldDisplayNames(source, tableFields);
    return Array.isArray(select) && select.length
      ? enriched
      : useRawNameAsFieldAlias(enriched);
  });

  let isSwitchSuccess = false;
  const isEditMode = isStrategyEditRoute(route.name);
  const isCloneMode = isStrategyCloneRoute(route.name);
  const waitInitialDetail = isEditMode || isCloneMode;
  const detailStatus = ref<'loading' | 'ready' | 'failed'>(
    waitInitialDetail ? 'loading' : 'ready',
  );
  const showInitialStepPlaceholder = computed(() => (
    waitInitialDetail
    && (detailStatus.value !== 'ready' || (targetStep.value === 5 && !bksecFeatureLoaded.value))
  ));
  const showStepContent = computed(() => (
    !waitInitialDetail
    || (detailStatus.value === 'ready' && !(targetStep.value === 5 && !bksecFeatureLoaded.value))
  ));
  let bksecFeaturePromise: Promise<boolean> | null = null;
  const loadBksecFeature = () => {
    if (hasAssignStep || bksecFeatureLoaded.value) {
      return Promise.resolve(bksecFeatureEnabled.value);
    }
    if (!bksecFeaturePromise) {
      const hasPendingStepFive = waitInitialDetail && targetStep.value === 5;
      bksecFeaturePromise = BksecManageService.fetchFeature()
        .then(data => !!data?.enabled)
        .catch(() => false)
        .then((enabled) => {
          bksecFeatureEnabled.value = enabled;
          bksecFeatureLoaded.value = true;
          if (!enabled && targetStep.value > steps.value.length) {
            targetStep.value = normalizeStep(steps.value.length);
          }
          if (hasPendingStepFive && waitInitialDetail && detailStatus.value === 'ready') {
            currentStep.value = normalizeStep(targetStep.value);
          }
          return enabled;
        });
    }
    return bksecFeaturePromise;
  };
  const isDraftStrategyEdit = computed(() => (
    isEditMode && isDraftStrategyStatus(formData.value.status)
  ));
  const showSaveDraftButton = computed(() => (
    !isEditMode || isDraftStrategyEdit.value
  ));
  provide(STRATEGY_SHOW_SAVE_DRAFT_KEY, showSaveDraftButton);

  const showPreview = ref(false);
  const controlTypeId = ref('');// 方案类型id
  const editData = ref(new StrategyModel());
  // 编辑态：标签 ID -> 名称，用于提交前将 tags 转为名称（接口返回的是 ID，提交需名称）
  const tagIdToNameMap = ref<Record<string, string>>({});
  let tagMapPromise: Promise<void> | null = null;
  const ensureTagMapLoaded = () => {
    if (Object.keys(tagIdToNameMap.value).length > 0) return Promise.resolve();
    if (!tagMapPromise) {
      tagMapPromise = MetaManageService.fetchTags().then((data: Array<{ tag_id: string; tag_name: string }>) => {
        data.forEach((item) => {
          if (item.tag_id !== '-1') {
            tagIdToNameMap.value[item.tag_id] = item.tag_name;
          }
        });
      });
    }
    return tagMapPromise;
  };
  const createBindingScope = getStrategyBindingScope(route);
  const formData = ref<IFormData>({
    strategy_name: '',
    tags: [],
    description: '',
    control_id: '',
    configs: {},
    status: '',
    risk_level: 'MIDDLE',
    risk_hazard: '',
    risk_guidance: '',
    risk_title: '',
    strategy_type: '',
    event_data_field_configs: [],
    event_basic_field_configs: [],
    event_evidence_field_configs: [],
    risk_meta_field_config: [],
    processor_groups: [],
    notice_groups: [],
    report_enabled: false,
    report_auto_render: false,
    report_config: {},
    bksecEnabled: false,
    bksecProjectId: null,
    bksecRiskTypeId: null,
    bksecRiskTypeName: '',
    bksecFieldValues: {},
    bksecFieldMeta: [],
    binding_type: createBindingScope.binding_type,
    visibility: createBindingScope.isPlatform ? undefined : {},
    scene_id: createBindingScope.scene_id ?? undefined,
  });
  // 进入编辑时的初始表单快照（只在编辑态使用，用于还原）
  const initialFormData = ref<IFormData | null>(null);
  const {
    run: requestStrategyInfo,
  } = useRequest(StrategyManageService.fetchStrategyInfo, {
    defaultValue: new StrategyModel(),
  });
  const isEditDataLoading = computed(() => detailStatus.value === 'loading');
  let detailRequestSeq = 0;

  const normalizeDrillConfig = (items: Array<any> = []) => items.map((item) => {
    if (item.drill_config && !Array.isArray(item.drill_config)) {
      // eslint-disable-next-line no-param-reassign
      item.drill_config = [item.drill_config];
      item.drill_config.forEach((drill: Record<string, any>) => {
        if (!drill.drill_name) {
          // eslint-disable-next-line no-param-reassign
          drill.drill_name = '';
        }
      });
    }
    return item;
  });

  const loadStrategyDetail = async () => {
    const requestSeq = ++detailRequestSeq;
    detailStatus.value = 'loading';
    try {
      const data = await requestStrategyInfo({
        strategy_id: route.params.id,
      });
      if (requestSeq !== detailRequestSeq) return;

      data.event_basic_field_configs = normalizeDrillConfig(data.event_basic_field_configs);
      data.event_data_field_configs = normalizeDrillConfig(data.event_data_field_configs);
      data.event_evidence_field_configs = normalizeDrillConfig(data.event_evidence_field_configs);
      data.risk_meta_field_config = normalizeDrillConfig(data.risk_meta_field_config);

      // 接口 tags 为 ID；详情和标签映射都就绪后，再一次性提交给页面和子步骤。
      await ensureTagMapLoaded();
      if (requestSeq !== detailRequestSeq) return;

      const d = data as any;
      const normalizedTags = (d.tags ?? []).map((item: string) => tagIdToNameMap.value[String(item)] ?? item);
      d.tags = normalizedTags;
      const protocolForm = parseStrategyDetailToForm(d);
      const nextFormData: IFormData = {
        strategy_name: d.strategy_name ?? '',
        tags: normalizedTags,
        description: d.description ?? '',
        control_id: d.control_id ?? '',
        control_version: d.control_version,
        configs: _.cloneDeep(d.configs ?? {}),
        status: d.status ?? '',
        risk_level: protocolForm.risk_level ?? '',
        risk_hazard: protocolForm.risk_hazard ?? '',
        risk_guidance: protocolForm.risk_guidance ?? '',
        risk_title: protocolForm.risk_title ?? '',
        strategy_type: d.strategy_type ?? '',
        event_data_field_configs: _.cloneDeep(d.event_data_field_configs ?? []),
        event_basic_field_configs: _.cloneDeep(d.event_basic_field_configs ?? []),
        event_evidence_field_configs: _.cloneDeep(d.event_evidence_field_configs ?? []),
        risk_meta_field_config: _.cloneDeep(d.risk_meta_field_config ?? []),
        processor_groups: Array.isArray(d.processor_groups) ? [...d.processor_groups] : [],
        notice_groups: Array.isArray(d.notice_groups) ? [...d.notice_groups] : [],
        report_enabled: d.report_enabled ?? false,
        report_auto_render: d.report_auto_render ?? false,
        report_config: _.cloneDeep(d.report_config ?? {}),
        bksecEnabled: protocolForm.bksecEnabled ?? false,
        bksecProjectId: protocolForm.bksecProjectId ?? null,
        bksecRiskTypeId: protocolForm.bksecRiskTypeId ?? null,
        bksecRiskTypeName: protocolForm.bksecRiskTypeName ?? '',
        bksecFieldValues: _.cloneDeep(protocolForm.bksecFieldValues ?? {}),
        bksecFieldMeta: _.cloneDeep(protocolForm.bksecFieldMeta ?? []),
        rules: protocolForm.rules?.length
          ? _.cloneDeep(protocolForm.rules)
          : [{
            name: '规则1',
            risk_title: protocolForm.risk_title ?? '',
            risk_level: protocolForm.risk_level ?? 'HIGH',
            risk_hazard: protocolForm.risk_hazard ?? '',
            risk_guidance: protocolForm.risk_guidance ?? '',
          }],
        assign_rules: _.cloneDeep(protocolForm.assign_rules ?? []),
        default_assign_rule: _.cloneDeep(protocolForm.default_assign_rule ?? {}),
        dispatch_rules: _.cloneDeep(protocolForm.dispatch_rules ?? []),
        binding_type: protocolForm.binding_type ?? createBindingScope.binding_type,
        visibility: _.cloneDeep(protocolForm.visibility),
        scene_id: protocolForm.scene_id ?? createBindingScope.scene_id ?? undefined,
      };
      if (d.strategy_id) {
        nextFormData.strategy_id = d.strategy_id;
      }

      formData.value = nextFormData;
      editData.value = data;
      if (isEditMode && !initialFormData.value) {
        initialFormData.value = _.cloneDeep(nextFormData);
      }
      currentStep.value = !hasAssignStep && !bksecFeatureLoaded.value && targetStep.value === 5
        ? 1
        : normalizeStep(targetStep.value);
      detailStatus.value = 'ready';
    } catch {
      if (requestSeq === detailRequestSeq) {
        detailStatus.value = 'failed';
      }
    }
  };

  // 保存中的 Dialog 显示状态，等接口请求结束后再关闭
  const showSaveDialog = ref(false);
  const saveDialogOpenedByDoSave = ref(false);
  const isSavingDraft = ref(false);
  // 新建/克隆态首次保存草稿成功后，后续走更新接口
  const hasCreatedDraft = ref(false);
  const saveDialogText = computed(() => {
    if (isSavingDraft.value) {
      return t('保存草稿中,请稍后...');
    }
    return isEditMode ? t('更新中,请稍后...') : t('创建中,请稍后...');
  });
  // 是否在保存成功后停留在当前页，仅刷新本页数据（不返回列表）
  const stayOnPageAfterSave = ref(false);
  // 从「下一步」弹窗触发保存时，保存成功后需要前往的目标步骤
  const pendingStepAfterSave = ref<1 | 2 | 3 | 4 | 5 | null>(null);

  const resolveSaveRequest = (payload: Record<string, any>) => {
    const strategyId = payload.strategy_id;
    const shouldUpdate = !!(strategyId && (isEditMode || hasCreatedDraft.value));
    if (shouldUpdate) {
      return StrategyManageService.updateStrategy(payload as StrategyModel);
    }
    const createPayload = { ...payload };
    delete createPayload.strategy_id;
    return StrategyManageService.saveStrategy(createPayload);
  };

  // 保存接口
  const {
    run: saveStrategy,
    loading: isSaveLoading,
  } = useRequest(resolveSaveRequest, {
    defaultValue: {},
    onSuccess: (data) => {
      if (isSavingDraft.value) {
        isSavingDraft.value = false;
        window.changeConfirm = false;
        if (data?.strategy_id) {
          formData.value.strategy_id = data.strategy_id;
          hasCreatedDraft.value = true;
        }
        if (initialFormData.value) {
          initialFormData.value = _.cloneDeep(formData.value);
        }
        messageSuccess(t('保存草稿成功'));
        return;
      }
      const treatAsCreate = !isEditMode;
      // 编辑态：来自「下一步」弹窗的保存，要求不返回列表，只刷新当前页数据
      if (isEditMode && !treatAsCreate && stayOnPageAfterSave.value) {
        stayOnPageAfterSave.value = false;
        window.changeConfirm = false;
        // 更新进入编辑时的快照为当前已保存的数据，后续对比以新快照为准
        if (formData.value) {
          initialFormData.value = _.cloneDeep(formData.value);
        }
        // 保存成功后再切换到目标步骤
        if (pendingStepAfterSave.value) {
          currentStep.value = pendingStepAfterSave.value;
          pendingStepAfterSave.value = null;
        }
        messageSuccess(t('保存成功'));
        return;
      }
      if (isEditMode && !treatAsCreate && formData.value.status === 'running') {
        window.changeConfirm = false;
        router.push({
          name: strategyRoutes.list,
        });
        messageSuccess(t('编辑成功'));
        return;
      }
      const SendSwitchStrategy = (toggle: boolean) => {
        messageSuccess(treatAsCreate ? t('新建成功') : t('编辑成功'));
        fetchSwitchStrategy({
          strategy_id: data.strategy_id,
          toggle,
        }).then(() => {
          if (isSwitchSuccess) return;
          window.changeConfirm = false;
          router.push({
            name: strategyRoutes.list,
          });
        });
      };
      // 常规策略
      if (controlTypeId.value === 'BKM' && (treatAsCreate || !(formData.value.status === 'running'))) {
        isSwitchSuccess = false;
        openAuditConfirm({
          kind: 'danger',
          title: t('是否启用该策略'),
          description: t('启用策略将开始按照策略进行审计并输出异常事件，请确认是否启用该策略'),
          confirmText: t('启用'),
          cancelText: t('暂不启用'),
          onConfirm() {
            SendSwitchStrategy(true);
          },
          onCancel() {
            SendSwitchStrategy(false);
          },
        });
      } else {
        messageSuccess(treatAsCreate ? t('新建成功') : t('编辑成功'));
        window.changeConfirm = false;
        router.push({
          name: strategyRoutes.list,
        });
      }
    },
    onFinally: () => {
      isSavingDraft.value = false;
    },
  });

  // 等保存接口请求完成（loading 变为 false）后再关闭 Dialog
  watch(isSaveLoading, (loading) => {
    if (!loading && saveDialogOpenedByDoSave.value) {
      showSaveDialog.value = false;
      saveDialogOpenedByDoSave.value = false;
    }
  });

  // 启用该策略
  const {
    run: fetchSwitchStrategy,
  } = useRequest(StrategyManageService.fetchSwitchStrategy, {
    defaultValue: {},
    onSuccess: () => {
      window.changeConfirm = false;
      router.push({
        name: strategyRoutes.list,
      });
      isSwitchSuccess = true;
    },
  });

  // 提交前统一把 tags 从 ID 转为名称（编辑接口返回 tags 为 ID，提交需名称；未进过第一步时 formData.tags 仍是 ID）
  const normalizeSubmitParams = (params: Record<string, any>) => {
    const next = _.cloneDeep(params);
    if (next.tags?.length && tagIdToNameMap.value && Object.keys(tagIdToNameMap.value).length > 0) {
      next.tags = next.tags.map((item: string) => tagIdToNameMap.value[String(item)] ?? item);
    }
    // 接口 select 不能为空：未配置时用数据源全字段兜底，且不使用字段别名
    if (next.configs && !next.configs.select?.length && next.configs.table_fields?.length) {
      next.configs.select = useRawNameAsFieldAlias(enrichFieldDisplayNames(
        next.configs.table_fields,
        next.configs.table_fields,
      ));
    }
    // table_fields 仅前端临时字段，不提交后端
    if (next.configs?.table_fields) {
      delete next.configs.table_fields;
    }
    return next;
  };

  // 下一步/提交共用：将当前表单与步骤回传 params 合并成"完整数据结构"（数组按整体替换，避免 merge 按索引合并）
  // const buildMergedFormData = (params: any) => {
  //   const base = _.cloneDeep(toRaw(formData.value));
  //   const patch = toRaw(params ?? {});
  //   return _.mergeWith(base, patch, (_objValue, srcValue) => (Array.isArray(srcValue) ? srcValue : undefined));
  // };

  const doSave = async ({ isDraft = false }: { isDraft?: boolean } = {}) => {
    await ensureTagMapLoaded();
    const params = normalizeSubmitParams(formData.value);
    if (isCloneMode && !hasCreatedDraft.value) {
      delete params.strategy_id;
    }
    // 克隆草稿落库后仍带着源策略 rule_id，更新时必须去掉，否则后端判定规则不属于当前策略
    if (isCloneMode) {
      const stripRuleId = (rule?: Record<string, any>) => {
        if (rule) delete rule.rule_id;
      };
      (params.rules || []).forEach(stripRuleId);
      (params.assign_rules || []).forEach(stripRuleId);
      stripRuleId(params.default_assign_rule);
      (params.dispatch_rules || []).forEach(stripRuleId);
    }
    isSavingDraft.value = isDraft;
    saveDialogOpenedByDoSave.value = true;
    showSaveDialog.value = true;
    const payload = buildStrategyCreatePayload(params, route);
    if (isDraft) {
      payload.is_draft = true;
    } else {
      payload.is_draft = false;
    }
    saveStrategy(payload);
  };

  const handleSaveDraft = (params?: Record<string, any>) => {
    if (params) {
      maybeResetHitConditionsByDataSource(params.configs);
      Object.assign(formData.value, params);
    }
    doSave({ isDraft: true });
  };

  // 提交
  const handleSubmit = () => {
    const submitAsCreate = !isEditMode;
    // ai策略
    if (controlTypeId.value !== 'BKM') {
      openAuditConfirm({
        kind: 'danger',
        title: t('策略提交确认'),
        description: submitAsCreate
          ? t('策略一旦提交，审计中心会开启策略配置的相关检测，若有风险命中策略会立即输出风险，请仔细检查策略配置是否正确以免输出错误风险。')
          : t('本次将提交所有已修改的内容'),
        confirmText: t('提交'),
        cancelText: t('取消'),
        onConfirm() {
          doSave();
        },
      });
    } else {
      doSave();
    }
  };

  // 递归移除对象/数组中的 null、undefined 字段，使快照与当前值在语义上一致（无该键 与 键值为 null/undefined 视为相同）
  // const cleanNull = (val: any): any => {
  //   if (_.isNil(val)) return val;
  //   if (Array.isArray(val)) {
  //     return val.map(item => cleanNull(item));
  //   }
  //   if (typeof val === 'object') {
  //     const next: Record<string, any> = {};
  //     Object.keys(val).forEach((k) => {
  //       const v = (val as any)[k];
  //       if (v === null || v === undefined) {
  //         return;
  //       }
  //       next[k] = cleanNull(v);
  //     });
  //     return next;
  //   }
  //   return val;
  // };

  // 对比用：先 cleanNull 再按键名排序后序列化，避免「有 having: null」与「无 having 键」或键序不同导致误判
  // const stringifyForCompare = (val: any): string => {
  //   // 深度提取原始值，确保Proxy对象被正确转换
  //   const deepToRaw = (obj: any): any => {
  //     if (obj && typeof obj === 'object') {
  //       const raw = toRaw(obj);
  //       if (Array.isArray(raw)) {
  //         return raw.map(item => deepToRaw(item));
  //       }
  //       if (raw && typeof raw === 'object') {
  //         const result: Record<string, any> = {};
  //         Object.keys(raw).forEach((key) => {
  //           result[key] = deepToRaw(raw[key]);
  //         });
  //         return result;
  //       }
  //       return raw;
  //     }
  //     return obj;
  //   };

  //   const raw = deepToRaw(val);
  //   if (_.isNil(raw)) return '';
  //   const cleaned = cleanNull(raw);
  //   if (typeof cleaned === 'string' || typeof cleaned === 'number' || typeof cleaned === 'boolean') {
  //     return String(cleaned);
  //   }

  //   const stableStringify = (v: any): string => {
  //     if (_.isNil(v)) return '';

  //     if (Array.isArray(v)) {
  //       if (v.length === 0) return '[]';

  //       const isPrimitiveArray = v.every(item => item === null
  //         || typeof item === 'string'
  //         || typeof item === 'number'
  //         || typeof item === 'boolean');

  //       const isObjectArray = v.every(item => item !== null && typeof item === 'object' && !Array.isArray(item));

  //       if (isPrimitiveArray) {
  //         const sorted = [...v].sort();
  //         return `[${sorted.map(item => JSON.stringify(item)).join(',')}]`;
  //       } if (isObjectArray) {
  //         const sortedObjects = v.map((obj) => {
  //           if (typeof obj !== 'object' || obj === null) return obj;
  //           const sortedKeys = Object.keys(obj).sort();
  //           const sortedObj: Record<string, any> = {};
  //           sortedKeys.forEach((key) => {
  //             sortedObj[key] = obj[key];
  //           });
  //           return sortedObj;
  //         });

  //         const stringifiedObjects = sortedObjects.map(obj => JSON.stringify(obj));
  //         stringifiedObjects.sort();

  //         return `[${stringifiedObjects.join(',')}]`;
  //       }
  //       const parts = v.map(item => stableStringify(item));
  //       parts.sort();
  //       return `[${parts.join(',')}]`;
  //     }

  //     if (typeof v === 'object') {
  //       const keys = Object.keys(v).sort();
  //       const parts = keys.map(k => `${JSON.stringify(k)}:${stableStringify(v[k])}`);
  //       return `{${parts.join(',')}}`;
  //     }

  //     return JSON.stringify(v);
  //   };

  //   try {
  //     return stableStringify(cleaned);
  //   } catch (e) {
  //     try {
  //       return JSON.stringify(cleaned, (key, value) => {
  //         if (Array.isArray(value)) {
  //           return [...value].sort();
  //         }
  //         return value;
  //       });
  //     } catch (fallbackError) {
  //       return String(cleaned);
  //     }
  //   }
  // };

  // 仅保留 a/b 同时存在的"公共字段"用于对比（对象递归取交集；数组按索引递归取交集）
  // - 若数组长度不同：超出对方长度的元素保留在结果里，用于检测增删
  // - 基础类型：直接返回 a
  // const pickCommonFields = (a: any, b: any): any => {
  //   if (Array.isArray(a)) {
  //     if (!Array.isArray(b)) return a;
  //     return a.map((item, idx) => (idx < b.length ? pickCommonFields(item, b[idx]) : item));
  //   }
  //   if (a && typeof a === 'object' && !Array.isArray(a)) {
  //     if (!(b && typeof b === 'object') || Array.isArray(b)) return a;
  //     const next: Record<string, any> = {};
  //     Object.keys(a).forEach((k) => {
  //       if (Object.prototype.hasOwnProperty.call(b, k)) {
  //         next[k] = pickCommonFields(a[k], b[k]);
  //       }
  //     });
  //     return next;
  //   }
  //   return a;
  // };

  // const isSameByCommonFields = (currentVal: any, snapshotVal: any): boolean => {
  //   const currentPicked = pickCommonFields(currentVal, snapshotVal);
  //   const snapshotPicked = pickCommonFields(snapshotVal, currentVal);
  //   return stringifyForCompare(currentPicked) === stringifyForCompare(snapshotPicked);
  // };

  // const hasStepChanged = (fullParams: any, params: any): boolean => {
  //   const paramsKeys = Object.keys(params ?? {});
  //   if (!(isEditMode && initialFormData.value && paramsKeys.length > 0)) return false;

  //   return paramsKeys.some((key) => {
  //     const currentVal = fullParams?.[key];
  //     const snapshotVal = (initialFormData.value as any)?.[key];

  //     if (_.isNil(currentVal) || _.isNil(snapshotVal)) return false;
  //     if (_.isNil(currentVal) || currentVal === '') return false;

  //     return !isSameByCommonFields(currentVal, snapshotVal);
  //   });
  // };
  const getDataSourceKey = (configs?: Record<string, any>) => {
    const rtId = configs?.data_source?.rt_id;
    return JSON.stringify({
      type: configs?.config_type || '',
      rt: Array.isArray(rtId) ? rtId.filter(Boolean).join('/') : (rtId || ''),
      link: configs?.data_source?.link_table?.uid || '',
      systems: [...(configs?.data_source?.system_ids || [])].map(String).sort()
        .join(','),
    });
  };

  const emptyDiscoveryWhere = () => ({ connector: 'and', conditions: [] });

  const hasExistingHitConditions = () => {
    const rulesHaveWhere = (formData.value.rules || []).some((rule: Record<string, any>) => (
      hasFilledWhereConditions(rule?.conditions?.where)
      || hasFilledWhereConditions(rule?.configs?.where)
      || hasFilledWhereConditions(rule?.formData?.configs?.where)
    ));
    const assignHaveWhere = (formData.value.assign_rules || []).some((rule: Record<string, any>) => (
      hasFilledWhereConditions(rule?.conditions)
    ));
    return rulesHaveWhere
      || hasFilledWhereConditions(formData.value.configs?.where)
      || assignHaveWhere;
  };

  const applyHitConditionsReset = () => {
    sessionStorage.removeItem('rule-tree-data');
    sessionStorage.removeItem('storage-tree-data');
    const nextForm = formData.value;
    if (Array.isArray(nextForm.rules)) {
      nextForm.rules = nextForm.rules.map((rule: Record<string, any>) => ({
        ...rule,
        conditions: {
          where: emptyDiscoveryWhere(),
          having: emptyDiscoveryWhere(),
        },
        configs: {
          ...(rule.configs || {}),
          where: emptyDiscoveryWhere(),
          having: emptyDiscoveryWhere(),
        },
      }));
    }
    if (Array.isArray(nextForm.assign_rules)) {
      nextForm.assign_rules = nextForm.assign_rules.map((rule: Record<string, any>) => ({
        ...rule,
        conditions: createEmptyAssignWhere(),
      }));
    }
    if (nextForm.configs) {
      nextForm.configs = {
        ...nextForm.configs,
        where: emptyDiscoveryWhere(),
        having: emptyDiscoveryWhere(),
      };
    }
    nextForm.hit_conditions_reset_seq = (Number(nextForm.hit_conditions_reset_seq) || 0) + 1;
  };

  // 预期结果变更时新建/编辑都清空命中条件；数据源切换仍由 maybeResetHitConditionsByDataSource 在编辑态跳过
  const handleResetHitConditions = () => {
    // keep-alive 第一步在后续步骤仍可能回写预期结果，不能在第二步之后再抬 seq
    if (currentStep.value !== 1) {
      return;
    }
    // 还没有填过命中条件时不必抬高 reset_seq，否则第二步填写后会被空值冲掉
    if (!hasExistingHitConditions()) {
      return;
    }
    applyHitConditionsReset();
  };

  const maybeResetHitConditionsByDataSource = (nextConfigs?: Record<string, any>) => {
    if (isEditMode) return;
    // 数据源只在基础信息步骤修改，后续步骤回写 configs 格式差异不能当成切换数据源
    if (currentStep.value !== 1) return;
    const prevKey = getDataSourceKey(formData.value.configs);
    const nextKey = getDataSourceKey(nextConfigs);
    if (!formData.value.configs?.config_type || prevKey === nextKey) return;
    handleResetHitConditions();
  };

  const handlePreviousStep = async (step: number, params: any) => {
    // 与下一步逻辑一致：对比"完整数据结构"中当前步骤回传字段的变化
    // await ensureTagMapLoaded();
    // const fullParams = normalizeSubmitParams(buildMergedFormData(params));
    // const hasChanged = hasStepChanged(fullParams, params);


    // if (hasChanged) {
    //   InfoBox({
    //     title: t('此步骤存在未提交的修改'),
    //     subTitle: t('本次将提交所有已修改的内容'),
    //     confirmText: t('提交'),
    //     cancelText: t('不提交'),
    //     closeIcon: false,
    //     headerAlign: 'center',
    //     contentAlign: 'center',
    //     footerAlign: 'center',
    //     onConfirm() {
    //       Object.assign(formData.value, params);
    //       if (isEditMode) {
    //         stayOnPageAfterSave.value = true;
    //         pendingStepAfterSave.value = normalizeStep(step);
    //         doSave();
    //       } else {
    //         currentStep.value = normalizeStep(step);
    //       }
    //     },
    //     onClose() {
    //       Object.assign(formData.value, params);
    //       currentStep.value = normalizeStep(step);
    //     },
    //   });
    //   return;
    // }

    maybeResetHitConditionsByDataSource(params?.configs);
    Object.assign(formData.value, params);
    currentStep.value = normalizeStep(step);
  };
  const handleNextStep = async (step: number, params: any) => {
    // await ensureTagMapLoaded();
    // const fullParams = normalizeSubmitParams(buildMergedFormData(params));
    // const hasChanged = hasStepChanged(fullParams, params);


    // if (hasChanged) {
    //   InfoBox({
    //     title: t('此步骤存在未提交的修改'),
    //     subTitle: t('本次将提交所有已修改的内容'),
    //     confirmText: t('提交'),
    //     cancelText: t('不提交'),
    //     closeIcon: false,
    //     headerAlign: 'center',
    //     contentAlign: 'center',
    //     footerAlign: 'center',
    //     onConfirm() {
    //       Object.assign(formData.value, params);
    //       if (isEditMode) {
    //         stayOnPageAfterSave.value = true;
    //         pendingStepAfterSave.value = normalizeStep(step);
    //         doSave();
    //       } else {
    //         currentStep.value = normalizeStep(step);
    //       }
    //     },
    //     onClose() {
    //       Object.assign(formData.value, params);
    //       currentStep.value = normalizeStep(step);
    //     },
    //   });
    //   return;
    // }

    if (!hasAssignStep && !bksecFeatureLoaded.value && step > steps.value.length) {
      await loadBksecFeature();
    }
    maybeResetHitConditionsByDataSource(params?.configs);
    Object.assign(formData.value, params);
    if (step > steps.value.length) {
      handleSubmit();
      return;
    }
    currentStep.value = normalizeStep(step);
  };

  // 提交：合并当前步骤数据后提交，效果与「其他配置」的提交按钮一致
  const handleSaveCurrentStep = (params: any) => {
    maybeResetHitConditionsByDataSource(params?.configs);
    Object.assign(formData.value, params);
    handleSubmit();
  };

  const handleCancel = () => {
    router.push({
      name: strategyRoutes.list,
    });
  };

  onMounted(() => {
    stepBarScroller = document.querySelector('#auditNavigationContent .scroll-faker-content');
    stepBarScroller?.addEventListener('scroll', syncStepBarStuck, { passive: true });
    syncStepBarStuck();
    if (!hasAssignStep) {
      void loadBksecFeature();
    }
    if (isEditMode || isCloneMode) {
      loadStrategyDetail();
    }
  });

  onBeforeUnmount(() => {
    stepBarScroller?.removeEventListener('scroll', syncStepBarStuck);
    detailRequestSeq += 1;
  });

</script>
<style scoped>
.strategy-step-bar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  max-width: none;
  margin: 0 -8px var(--bk-theme-space-8) -24px;
  padding: var(--bk-theme-space-16) var(--bk-theme-space-24) var(--bk-theme-space-8);
  background: var(--bk-theme-surface-page);
  align-items: center;
  justify-content: center;
  gap: var(--bk-theme-space-16);

  &.is-stuck {
    margin-right: -var(--bk-theme-space-24);
    box-shadow: var(--bk-theme-card-shadow-hover);
  }
}

.strategy-step-item {
  display: flex;
  align-items: center;
  gap: var(--bk-theme-space-8);
  flex: none;
}

.strategy-step-index {
  display: inline-flex;
  width: 24px;
  height: 24px;
  font-size: var(--bk-theme-font-size-base);
  font-weight: var(--bk-theme-font-weight-regular);
  line-height: var(--bk-theme-line-height-base);
  color: var(--bk-theme-text-default);
  background: var(--bk-theme-border-weak);
  border-radius: 50%;
  align-items: center;
  justify-content: center;
  flex: none;
}

.strategy-step-index.is-current {
  color: var(--bk-theme-text-inverse);
  background: var(--bk-theme-color-brand-2);
}

.strategy-step-index.is-done {
  color: var(--bk-theme-color-brand-2);
  background: var(--bk-theme-color-brand-6);
  font-size: var(--bk-theme-font-size-lg);
}

.strategy-step-title {
  font-size: var(--bk-theme-font-size-base);
  font-weight: var(--bk-theme-font-weight-regular);
  line-height: var(--bk-theme-line-height-base);
  color: var(--bk-theme-text-default);
  white-space: nowrap;
}

.strategy-step-line {
  width: 130px;
  height: 1px;
  background: var(--bk-theme-border-default);
  flex: none;
}

.strategy-step-line.is-done {
  background: var(--bk-theme-color-brand-2);
}

.save-dialog-body {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 80px;
  padding: var(--bk-theme-space-16) 0;
}

.save-dialog-text {
  margin-top: var(--bk-theme-space-16);
  font-size: 14px;
  color: var(--bk-theme-text-default);
  text-align: center;
}
</style>

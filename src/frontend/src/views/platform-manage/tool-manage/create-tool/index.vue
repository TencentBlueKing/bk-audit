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
  <!-- 步进条 -->
  <teleport
    v-if="isHeaderSlotActive"
    to="#teleport-nav-step">
    <div class="tool-create-step">
      <template
        v-for="(step, index) in steps"
        :key="step.title">
        <div
          class="tool-step-item"
          @click="handleStepClick(index + 1)">
          <span
            class="tool-step-index"
            :class="{
              'is-current': index + 1 === currentStep,
              'is-done': index + 1 < currentStep,
            }">
            <audit-icon
              v-if="index + 1 < currentStep"
              type="check-line" />
            <template v-else>{{ index + 1 }}</template>
          </span>
          <span class="tool-step-title">{{ step.title }}</span>
        </div>
        <span
          v-if="index < steps.length - 1"
          class="tool-step-line"
          :class="{ 'is-done': index + 1 < currentStep }" />
      </template>
    </div>
  </teleport>

  <div v-if="!isCreating && !isFailed && !isSuccessful">
    <!-- 步骤1：工具配置 -->
    <div
      v-if="currentStep === 1"
      class="step-content">
      <smart-action
        class="create-tools-page"
        :offset-target="getSmartActionOffsetTarget">
        <div class="create-tools-main">
          <audit-form
            ref="formRef"
            class="tools-form"
            form-type="vertical"
            :model="formData"
            :rules="rules">
            <!-- 基础信息 -->
            <base-info
              ref="baseInfoRef"
              v-model:form-data="formData"
              :all-tag-data="allTagData"
              :detail-loading="showDetailSkeleton"
              :tag-loading="tagLoading" />

            <!-- 工具类型 -->
            <tool-type-section
              ref="toolTypeSectionRef"
              v-model:form-data="formData"
              :com-ref="comRef"
              :detail-loading="showDetailSkeleton"
              :is-edit-mode="isEditMode"
              @apply-permission="handleApplyPermission"
              @update:bk-vision-update-time="(val: string) => bkVisionUpdateTime = val"
              @update:is-first-edit="(val: boolean) => isFirstEdit = val"
              @update:is-show-component="(val: boolean) => isShowComponent = val"
              @update:is-update="(val: boolean) => isUpdate = val"
              @update:report-lists-panels="(val: any) => reportListsPanels = val" />

            <card-part-vue
              v-if="showDetailSkeleton"
              :show-icon="false"
              title="">
              <template #title>
                <audit-skeleton
                  height="16"
                  width="72" />
              </template>
              <template #content>
                <div
                  v-for="(row, index) in detailSkeletonRows"
                  :key="index"
                  class="tool-detail-skeleton-row">
                  <audit-skeleton
                    height="14"
                    width="72" />
                  <audit-skeleton
                    custom-class="tool-field-skeleton"
                    :height="row.height"
                    :width="row.width" />
                </div>
              </template>
            </card-part-vue>
            <component
              :is="ToolTypeComMap[formData.tool_type]"
              v-else-if="isShowComponent && ToolTypeComMap[formData.tool_type]"
              ref="comRef"
              :data-search-config-type="formData.data_search_config_type"
              :form-data-config="formData"
              :is-edit-mode="isEditMode"
              :is-first-edit="isFirstEdit"
              :is-update="isUpdate"
              :report-lists-panels="reportListsPanels"
              :uid="formData.uid || ''"
              v-bind="formData.tool_type === 'api' ? { validatePage: validatePageForm } : {}"
              @change-is-update-submit="changeIsUpdateSubmit"
              @change-submit="changeSubmit"
              @get-is-done-de-bug="getIsDoneDeBug" />
          </audit-form>
        </div>
        <template #action>
          <bk-button
            v-bk-tooltips="{
              disabled: !isApiDoneDeBug,
              content: t('请完成接口成功调试后再试')
            }"
            class="w88"
            :disabled="showDetailSkeleton || isApiDoneDeBug"
            theme="primary"
            @click="handleNextStep">
            {{ t('下一步') }}
          </bk-button>
          <bk-button
           
            @click="handleCancel" style="margin-left: var(--bk-theme-space-8)">
            {{ t('取消') }}
          </bk-button>
        </template>
      </smart-action>
    </div>

    <!-- 步骤2：可见范围 -->
    <div
      v-if="currentStep === 2"
      class="step-content step2-content">
      <smart-action
        class="create-tools-page"
        :offset-target="getSmartActionOffsetTarget">
        <audit-form
          ref="visibleRangeFormRef"
          form-type="vertical"
          :model="formData"
          :rules="visibleRangeRules">
          <card-part-vue
            :is-open="false"
            :show-icon="false"
            :title="t('可见范围')">
            <template #content>
              <!-- 选择可见范围 -->
              <bk-form-item
                class="visible-range-form-item"
                :label="t('选择可见范围')"
                property="visibility_type"
                required>
                <visible-range-field
                  :form-data="formData"
                  @update:form-data="handleVisibleRangeChange" />
              </bk-form-item>

              <!-- 各场景/系统参数配置：未选可见范围、全部可见、全部场景、全部系统时不展示 -->
              <scene-param-config
                v-if="showParamOverrideConfig"
                ref="sceneParamConfigRef"
                :form-data="formData"
                :input-variables="formData.config.input_variable"
                override-select-full-width
                :selected-scenes="selectedSceneItems"
                :selected-systems="selectedSystemItems"
                :tool-uid="formData.uid || ''"
                @update:param-overrides="handleParamOverridesChange"
                @update:usage-restrictions="handleUsageRestrictionsChange" />
            </template>
          </card-part-vue>
        </audit-form>
        <template #action>
          <bk-button
            class="w88"
            @click="handlePreviousStep">
            {{ t('上一步') }}
          </bk-button>
          <bk-button
            v-bk-tooltips="{
              disabled: !isApiDoneDeBug,
              content: t('请完成接口成功调试后再试')
            }"
            class="w88"
            :disabled="showDetailSkeleton || isApiDoneDeBug"
            theme="primary"
            @click="handleSubmit" style="margin-left: var(--bk-theme-space-8)">
            {{ isEditMode ? t('提交') : t('提交') }}
          </bk-button>
          <bk-button
            class="w88"
            @click="handleCancel" style="margin-left: var(--bk-theme-space-8)">
            {{ t('取消') }}
          </bk-button>
        </template>
      </smart-action>
    </div>
  </div>
  <creating
    v-if="isCreating"
    :is-edit-mode="isEditMode" />
  <failed
    v-if="isFailed"
    :is-edit-mode="isEditMode"
    :name="formData.name"
    @modify-again="handleModifyAgain" />
  <successful
    v-if="isSuccessful"
    :is-edit-mode="isEditMode"
    :name="formData.name" />
</template>

<script setup lang='tsx'>
  import _ from 'lodash';
  import { computed, nextTick, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import MetaManageService from '@service/meta-manage';
  import RootManageService from '@service/root-manage';
  import SceneManageService from '@service/scene-manage';
  import ToolManageService from '@service/tool-manage';

  import ConfigModel from '@model/root/config';
  import ToolDetailModel from '@model/tool/tool-detail';
  import type { CreatePlatformToolPayload, UpdatePlatformToolPayload } from '@model/tool/tool-manage-types';

  import useRouterBack from '@hooks/use-router-back';

  import {
    createPlatformToolManageContext,
    provideToolManageContext,
  } from '@views/tool-manage-shared/context';
  import { purposeToScene, sceneToPurpose } from '@views/tools/api-tool/ui-extension';

  import Api from '@views/tool-manage-shared/create-tool/components/api/index.vue';
  import BaseInfo from '@views/tool-manage-shared/create-tool/components/base-info.vue';
  import BkVision from '@views/tool-manage-shared/create-tool/components/bkvision/index.vue';
  import CardPartVue from '@views/tool-manage-shared/create-tool/components/card-part.vue';
  import DataSearch from '@views/tool-manage-shared/create-tool/components/data-search/index.vue';
  import Creating from '@views/tool-manage-shared/create-tool/components/tool-status/creating.vue';
  import Failed from '@views/tool-manage-shared/create-tool/components/tool-status/failed.vue';
  import Successful from '@views/tool-manage-shared/create-tool/components/tool-status/Successful.vue';
  import ToolTypeSection from '@views/tool-manage-shared/create-tool/components/tool-type-section.vue';
  import type { FormData } from '@views/tool-manage-shared/create-tool/types';

  import SceneParamConfig from './components/scene-param-config.vue';
  import VisibleRangeField from './components/visible-range-field.vue';
  import {
    applyVisibilityToFormData,
    buildInputDefaultSnapshot,
    buildPlatformToolSubmitPayload,
    parseDefaultValueOverrides,
    reconcileSceneParamOverrides,
    shouldSubmitVisibilityPayload,
  } from './submit-payload';

  import useMessage from '@/hooks/use-message';
  import usePageHeaderSlot from '@/hooks/use-page-header-slot';
  import useRequest from '@/hooks/use-request';
  import { filterVirtualToolTags } from '@/utils/assist/filter-virtual-tags';
  import {
    pruneUsageRestrictions,
    usageLimitsToRestrictions,
    usageRestrictionsChanged,
    validateUsageRestrictions,
    type UsageRestrictions,
    type UsageScopeCard,
  } from '@/utils/tool/portrait-account-restriction';

  provideToolManageContext(createPlatformToolManageContext());

  const ToolTypeComMap: Record<string, any> = {
    data_search: DataSearch,
    bk_vision: BkVision,
    api: Api,
  };

  const route = useRoute();
  const router = useRouter();
  const { t } = useI18n();
  const { isActive: isHeaderSlotActive, refresh: refreshHeaderSlot } = usePageHeaderSlot();

  const isEditMode = route.name === 'platformToolEdit';
  const backRouteName = 'platformToolConfig';
  const isShowComponent = ref(false);

  // 步骤条配置
  const steps = [
    { title: t('工具配置') },
    { title: t('可见范围') },
  ];
  const currentStep = ref<1 | 2>(1);
  const isEditDataReady = ref(!isEditMode);
  const detailSkeletonRows = [
    { height: 32, width: 480 },
    { height: 32, width: 480 },
    { height: 96, width: 480 },
    { height: 32, width: 320 },
  ];
  const isSkippingStepValidation = ref(false);

  const formRef = ref();
  const validatePageForm = () => formRef.value?.validate?.() ?? Promise.resolve();
  const visibleRangeFormRef = ref();
  const comRef = ref();
  const baseInfoRef = ref<{ focusUsageScene: () => void }>();
  const toolTypeSectionRef = ref();
  // eslint-disable-next-line func-call-spacing
  const sceneParamConfigRef = ref<{ validate: () => boolean } | null>(null);

  const { messageWarn } = useMessage();
  const isCreating = ref(false);
  const isFailed = ref(false);
  const isSuccessful = ref(false);
  const allTagMap = ref<Record<string, string>>({});
  const isUpdate = ref(false);
  const usageRestrictionBaseline = ref('{}');
  const isFirstEdit = ref(false);
  const reportListsPanels = ref([]);
  const bkVisionUpdateTime = ref('');
  const formData = ref<FormData>({
    source: '',
    users: [],
    name: '',
    tags: [],
    description: '',
    status: 'published',
    tool_type: 'data_search',
    usage_scene: '',
    is_bkvision: false,
    data_search_config_type: 'sql',
    updated_at: '',
    updated_by: '',
    updated_time: null,
    // 可见范围（平铺字段，提交时组装为 visibility 对象）
    visibility_type: 'scenes_and_systems' as FormData['visibility_type'],
    scene_ids: [] as number[],
    system_ids: [] as string[],
    config: {
      referenced_tables: [],
      input_variable: [{
        raw_name: '',
        display_name: '',
        description: '',
        required: false,
        is_show: true,
        field_category: '',
        default_value: '',
        raw_default_value: '',
        choices: [],
      }],
      output_fields: [{
        raw_name: '',
        display_name: '',
        description: '',
        drill_config: [],
        enum_mappings: {
          collection_id: '',
          mappings: [],
        },
      }],
      output_config: {
        enable_grouping: false,
        groups: [],
        last_debug_execution_id: '' as string | undefined,
        result_schema: undefined as {
          tree_data?: string | any[] | Record<string, any>;
          kind?: 'json' | 'files' | 'mixed';
        } | undefined,
      },
      sql: '',
      uid: '',
    },
  });

  const allTagData = ref<Array<{
    tag_id: string;
    tag_name: string;
  }>>([]);

  // 场景/系统列表（用于参数配置区域显示名称）
  const allSceneList = ref<Array<{ id: number; name: string }>>([]);
  const allSystemList = ref<Array<{ id: string; name: string }>>([]);

  const getSmartActionOffsetTarget = () => document.querySelector('.create-tools-page');

  // 等待工具类型子组件挂载后再回填配置（编辑时 tool_type 会从默认值切换为接口返回值）
  const restoreToolComponentConfig = (options?: { needsRedebug?: boolean }) => {
    nextTick(() => {
      nextTick(() => {
        if (comRef.value?.setConfigs && formData.value.config) {
          comRef.value.setConfigs(_.cloneDeep(formData.value.config), options);
        }
      });
    });
  };

  const rules = {
    tags: [
      {
        validator: (value: Array<string>) => {
          const reg = /\D+/;
          if (Object.keys(allTagMap.value).length === 0) {
            return true;
          }
          return value.every(item => reg.test(allTagMap.value[item] ? allTagMap.value[item] : item));
        },
        message: t('标签不能为纯数字'),
        trigger: 'change',
      },
    ],
  };

  const visibleRangeRules = {
    visibility_type: [
      {
        validator: () => shouldSubmitVisibilityPayload(formData.value),
        message: t('可见范围不能为空'),
        trigger: 'change',
      },
    ],
  };

  // 侧边栏确认之后更新状态
  const changeSubmit = (value: boolean) => {
    isUpdate.value = value;
  };

  // 是否执行更新数据
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  const changeIsUpdateSubmit = (_value: boolean) => {
    // 预留回调
  };

  const {
    data: configData,
  } = useRequest(RootManageService.config, {
    defaultValue: new ConfigModel(),
    manual: true,
  });

  // 获取所有标签：GET /api/v1/meta/namespaces/{namespace}/tag/
  const {
    loading: tagLoading,
  } = useRequest(MetaManageService.fetchTags, {
    defaultValue: [],
    manual: true,
    onSuccess: (data) => {
      // 排除无标签(-2)与虚拟快捷标签（全部工具/我创建的/最近使用/我的收藏）
      allTagData.value = filterVirtualToolTags(data)
        .filter(item => item.tag_id !== '-2')
        .map(item => ({
          tag_id: item.tag_id,
          tag_name: item.tag_name,
        }));
      data.forEach((item) => {
        allTagMap.value[item.tag_id] = item.tag_name;
      });
    },
  });

  // 编辑状态获取数据
  const {
    run: fetchToolsDetail,
  } = useRequest(ToolManageService.fetchToolsDetail, {
    defaultValue: new ToolDetailModel(),
    onSuccess: async (data) => {
      formData.value = data as any;
      formData.value.usage_scene = purposeToScene(data.display_purpose);
      const visibilityFields = applyVisibilityToFormData((data as any).visibility);
      if (visibilityFields) {
        Object.assign(formData.value, visibilityFields);
      }
      formData.value.scene_param_overrides = parseDefaultValueOverrides(
        formData.value.config?.default_value_overrides,
        allSceneList.value,
        allSystemList.value,
      );
      if (!(data as any).visibility) {
        await loadEditVisibility(route.params.id as string);
      }
      if (formData.value.config) {
        formData.value.config.usage_restrictions = usageLimitsToRestrictions(data.config?.usage_limits);
      }
      usageRestrictionBaseline.value = JSON.stringify(formData.value.config?.usage_restrictions || {});
      restoreToolComponentConfig();
      isEditDataReady.value = true;
    },
    onFinally: () => {
      isEditDataReady.value = true;
    },
  });
  const showDetailSkeleton = computed(() => isEditMode && !isEditDataReady.value);

  const handleApplyPermission = () => {
    window.open(`${configData.value.tool.vision_share_permission_url}`);
  };

  const validateStep1 = async (): Promise<boolean> => {
    if (formData.value.tool_type === 'smart_page') {
      if (!formData.value.name?.trim() || !formData.value.description?.trim()) {
        messageWarn(t('请完善基础信息'));
        return false;
      }
      try {
        await formRef.value.validate();
        return true;
      } catch {
        return false;
      }
    }
    try {
      if (formData.value.tool_type === 'api' && !formData.value.usage_scene) {
        messageWarn('请选择数据查询或数据分析');
        baseInfoRef.value?.focusUsageScene();
        return false;
      }
      const tastQueue = [formRef.value.validate()];
      if (comRef.value && formData.value.tool_type !== 'api') {
        tastQueue.push(comRef.value.getValue());
      }
      // 新建/编辑：参数名、传参方式等变更后均需重新调试成功才能进入下一步
      if (formData.value.tool_type === 'api') {
        // 步骤条异步切换时 comRef 可能已卸载，回退到父级调试态
        if (comRef.value?.getDebugResult) {
          const debugResult = comRef.value.getDebugResult();
          const skipDebug = debugResult.skipDebug;
          if (!skipDebug) {
            if (!debugResult.isDoneDeBug) {
              messageWarn(t('请先进行接口调试'));
              return false;
            }
            if (!debugResult.isSuccess) {
              messageWarn(t('接口调试失败'));
              return false;
            }
          }
        } else if (isApiDoneDeBug.value) {
          messageWarn(t('请先进行接口调试'));
          return false;
        }
      }
      if (comRef.value && formData.value.tool_type === 'api' && comRef.value.validate) {
        if (!comRef.value.validate()) {
          return false;
        }
      }
      await Promise.all(tastQueue);
      return true;
    } catch {
      return false;
    }
  };

  const syncStep1Config = () => {
    if (!comRef.value?.getFields) {
      return;
    }
    if (formData.value.tool_type === 'bk_vision') {
      formData.value.config.input_variable = comRef.value.getFields();
      if (!isUpdate.value) {
        formData.value.updated_time = bkVisionUpdateTime.value || null;
      }
    } else if (formData.value.tool_type === 'api') {
      formData.value.config = comRef.value.getFields();
      formData.value.display_purpose = sceneToPurpose(formData.value.usage_scene);
    } else {
      formData.value.config = comRef.value.getFields();
    }
  };

  const reconcileStep2ParamOverrides = (previousInputDefaults?: Record<string, any>) => {
    formData.value.scene_param_overrides = reconcileSceneParamOverrides(
      formData.value.scene_param_overrides,
      formData.value.config?.input_variable || [],
      formData.value.visibility_type,
      formData.value.scene_ids || [],
      formData.value.system_ids || [],
      allSceneList.value,
      allSystemList.value,
      previousInputDefaults,
    );
  };

  const syncApiDebugSubmitState = () => {
    if (formData.value.tool_type === 'api') {
      const output = formData.value.config?.output_config;
      const kind = output?.result_schema?.kind;
      const hasDebug = !!output?.last_debug_execution_id
        || kind === 'json'
        || kind === 'files'
        || kind === 'mixed'
        || !!output?.result_schema?.tree_data;
      isApiDoneDeBug.value = !hasDebug;
    }
  };

  const applyStep2EntrySync = () => {
    const previousInputDefaults = buildInputDefaultSnapshot(formData.value.config?.input_variable || []);
    syncStep1Config();
    reconcileStep2ParamOverrides(previousInputDefaults);
    syncApiDebugSubmitState();
  };

  // 下一步：校验步骤1表单后进入步骤2
  const handleStepClick = (step: number) => {
    const nextStep = step as 1 | 2;
    if (nextStep === currentStep.value) {
      return;
    }
    currentStep.value = nextStep;
  };

  const handleNextStep = async () => {
    const isValid = await validateStep1();
    if (!isValid) {
      return;
    }
    applyStep2EntrySync();
    isSkippingStepValidation.value = true;
    currentStep.value = 2;
  };

  // 上一步
  const handlePreviousStep = () => {
    currentStep.value = 1;
  };

  // 可见范围数据变更
  const handleVisibleRangeChange = (val: FormData) => {
    formData.value.visibility_type = val.visibility_type;
    formData.value.scene_ids = val.scene_ids;
    formData.value.system_ids = val.system_ids;
    reconcileStep2ParamOverrides();
    if (shouldSubmitVisibilityPayload(formData.value)) {
      visibleRangeFormRef.value?.clearValidate('visibility_type');
    }
  };

  // 参数覆盖配置变更
  const handleParamOverridesChange = (value: Record<string, any>) => {
    formData.value.scene_param_overrides = value;
  };

  const handleUsageRestrictionsChange = (value: UsageRestrictions) => {
    formData.value.config.usage_restrictions = value;
  };

  const portraitScopeCards = (): UsageScopeCard[] => [
    ...selectedSceneItems.value.map(item => ({ type: 'scene' as const, id: item.id, name: item.name })),
    ...selectedSystemItems.value.map(item => ({ type: 'system' as const, id: item.id, name: item.name })),
  ];

  const nextPortraitRestrictions = () => pruneUsageRestrictions(
    formData.value.config?.usage_restrictions,
    formData.value.scene_ids || [],
    formData.value.system_ids || [],
    formData.value.visibility_type,
  );

  const submitWithUsageValidation = () => {
    if (formData.value.tool_type === 'smart_page') {
      const next = nextPortraitRestrictions();
      const baseline = JSON.parse(usageRestrictionBaseline.value || '{}') as UsageRestrictions;
      if (usageRestrictionsChanged(baseline, next)) {
        const result = validateUsageRestrictions(next, portraitScopeCards());
        if (!result.ok) {
          messageWarn(result.message);
          return;
        }
        if (result.equivalentToUnrestricted) {
          messageWarn(t('当前配置等同于不限制'));
        }
      }
    }
    doSubmit();
  };

  const handleCancel = () => {
    router.push({
      name: backRouteName,
      query: {
        scene_id: route.query?.scene_id,
        scope_id: route.query?.scope_id,
        scope_type: route.query?.scope_type,
      },
    });
  };

  const handleModifyAgain = () => {
    isCreating.value = false;
    isFailed.value = false;
    isSuccessful.value = false;
    restoreToolComponentConfig();
  };

  // 执行提交（步骤2直接使用 formData，步骤1已在「下一步」时校验并写入配置）
  const doSubmit = () => {
    const data = _.cloneDeep(formData.value);
    const groups = data.config.output_config?.groups || [];
    const enableGrouping = data.config.output_config?.enable_grouping || false;
    let hasEmptyOutputFields = false;
    if (groups.length > 0) {
      groups.forEach((item: any) => {
        if (item.output_fields.length === 0) {
          hasEmptyOutputFields = true;
          if (enableGrouping) {
            messageWarn(item.name + t(' 查询结果设置未设置'));
          } else {
            messageWarn(t('查询结果设置未设置'));
          }
        }
      });

      if (hasEmptyOutputFields) {
        return;
      }
    }

    const submitData = buildPlatformToolSubmitPayload(data, isEditMode);

    if (submitData.tags) {
      submitData.tags = submitData.tags.map((item: string) => (allTagMap.value[item] ? allTagMap.value[item] : item));
    }

    // DEBUG: 新建工具提交参数
    if (!isEditMode) {
      console.log('[新建工具] 提交传参:', submitData);
      console.log('[新建工具] 提交传参 JSON:', JSON.stringify(submitData, null, 2));
    }

    isCreating.value = true;
    const submitRequest = isEditMode
      ? ToolManageService.updatePlatformTool(submitData as UpdatePlatformToolPayload)
      : ToolManageService.createPlatformTool(submitData as CreatePlatformToolPayload);
    submitRequest
      .then((res: any) => {
        isFailed.value = false;
        // 新建/编辑成功后不再由前端变更状态，状态以后端默认返回为准
        if (!isEditMode) {
          const toolUid = res?.uid || '';
          if (toolUid) {
            // 记录新建的工具 ID，用于列表页绿底高亮（刷新后消失）
            try {
              const raw = sessionStorage.getItem('tool_manage_new_uids');
              const uids: string[] = raw ? JSON.parse(raw) : [];
              uids.push(toolUid as string);
              sessionStorage.setItem('tool_manage_new_uids', JSON.stringify(uids));
            } catch { /* ignore */ }
          }
        }
        window.changeConfirm = false;
        router.replace({
          name: backRouteName,
          query: {
            scene_id: route.query?.scene_id,
            scope_id: route.query?.scope_id,
            scope_type: route.query?.scope_type,
          },
        }).catch(() => {
          isCreating.value = false;
        });
      })
      .catch(() => {
        isSuccessful.value = false;
        isFailed.value = true;
        isCreating.value = false;
      });
  };

  // 提交
  const handleSubmit = async () => {
    // 步骤2：formRef/comRef 已卸载，校验覆盖参数后提交 formData
    if (currentStep.value === 2) {
      try {
        await visibleRangeFormRef.value?.validate('visibility_type');
      } catch {
        return;
      }
      if (showParamOverrideConfig.value && sceneParamConfigRef.value
        && !sceneParamConfigRef.value.validate()) {
        return;
      }
      submitWithUsageValidation();
      return;
    }

    const isValid = await validateStep1();
    if (!isValid) {
      return;
    }
    syncStep1Config();
    submitWithUsageValidation();
  };

  const isApiDoneDeBug = ref(false);
  /** 步骤条校验失败回退时，避免 remount 把「需重新调试」冲成调试成功 */
  const pendingRestoreNeedsRedebug = ref(false);
  // api工具获取是否调试成功
  const getIsDoneDeBug = (val: boolean, isEditInfo: boolean, isSuccess: boolean, isSame: boolean) => {
    if (!isEditMode) {
      isApiDoneDeBug.value = !val || !isSuccess;
    } else {
      if (isSame) {
        isApiDoneDeBug.value = false;
      } else if (!isEditInfo && !isSuccess) {
        isApiDoneDeBug.value = true;
      } else if (!isEditInfo) {
        isApiDoneDeBug.value = false;
      } else {
        isApiDoneDeBug.value = !val || !isSuccess;
      }
    }
  };

  watch(() => formData.value.tool_type, (val, oldVal) => {
    if (isEditDataReady.value && oldVal && val !== oldVal) {
      formData.value.scene_param_overrides = {};
    }
    if (val === 'bk_vision') {
      isApiDoneDeBug.value = false;
    }
    if (val === 'data_search') {
      isShowComponent.value = true;
      isApiDoneDeBug.value = false;
    }
    if (val === 'api') {
      isShowComponent.value = true;
      if (!isEditMode && !formData.value.usage_scene) {
        formData.value.usage_scene = 'data_query';
      }
    }
  }, {
    deep: true,
    immediate: true,
  });

  // 监听步骤变化：步骤条点击也走校验与同步；返回步骤1时恢复子组件状态
  watch(currentStep, async (val, oldVal) => {
    if (isSkippingStepValidation.value) {
      isSkippingStepValidation.value = false;
      return;
    }

    if (val === 2 && oldVal === 1) {
      // 异步校验前先记下调试态：校验失败回退 remount 时需保留「需重新调试」
      const needsRedebugOnRollback = formData.value.tool_type === 'api' && isApiDoneDeBug.value;
      // 子组件可能在 await 期间卸载，先同步当前配置，避免回退丢失参数修改
      if (comRef.value?.getFields) {
        syncStep1Config();
      }
      const isValid = await validateStep1();
      if (!isValid) {
        pendingRestoreNeedsRedebug.value = needsRedebugOnRollback;
        currentStep.value = 1;
        return;
      }
      applyStep2EntrySync();
      return;
    }

    if (val === 1 && oldVal === 2 && formData.value.tool_type !== 'bk_vision') {
      const needsRedebug = pendingRestoreNeedsRedebug.value;
      pendingRestoreNeedsRedebug.value = false;
      restoreToolComponentConfig({
        needsRedebug: needsRedebug && formData.value.tool_type === 'api',
      });
    }
  });

  // 加载场景列表（用于参数配置区域）
  const loadSceneListForParams = async () => {
    try {
      const data = await SceneManageService.fetchSceneAll({ status: 'enabled' });
      allSceneList.value = (data || []).map((item: any) => ({
        id: item.scene_id,
        name: item.name,
      }));
    } catch {
      allSceneList.value = [];
    }
  };

  // 加载系统列表（用于参数配置区域）
  const loadSystemListForParams = async () => {
    try {
      const data = await MetaManageService.fetchSystemWithAction({
        audit_status__in: 'accessed',
        namespace: 'default',
      });
      allSystemList.value = (data || []).map((item: any) => ({
        id: String(item.id),
        name: item.name,
      }));
    } catch {
      allSystemList.value = [];
    }
  };

  // 编辑模式：从工具列表获取可见范围（详情接口不返回 visibility）
  const loadEditVisibility = async (uid: string) => {
    try {
      const tools = await ToolManageService.fetchToolsList({});
      const tool = tools.find(item => item.uid === uid);
      if (tool?.visibility) {
        const visibilityFields = applyVisibilityToFormData(tool.visibility);
        if (visibilityFields) {
          Object.assign(formData.value, visibilityFields);
        }
      }
    } catch {
      // ignore
    }
  };

  // 是否已选择可见范围（未选择时不展示覆盖参数配置）
  const hasVisibleRangeSelection = computed(() => {
    const visibilityType = formData.value.visibility_type;
    if (visibilityType === 'all_visible'
      || visibilityType === 'all_scenes'
      || visibilityType === 'all_systems') {
      return false;
    }
    return (formData.value.scene_ids?.length ?? 0) > 0 || (formData.value.system_ids?.length ?? 0) > 0;
  });

  // 是否展示覆盖参数配置（全部可见、全部场景、全部系统、未选择可见范围时不展示）
  const showParamOverrideConfig = computed(() => hasVisibleRangeSelection.value);

  // 按 scene_ids / system_ids（tag 展示顺序）映射，与可见范围 tag 顺序一致
  const selectedSceneItems = computed(() => {
    if (!formData.value.scene_ids || formData.value.visibility_type === 'all_visible') return [];
    if (formData.value.visibility_type === 'all_scenes') return [];
    // 兼容 scene_id 数字/字符串不一致导致选中场景无法映射
    const sceneMap = new Map(allSceneList.value.map(scene => [String(scene.id), scene]));
    return formData.value.scene_ids
      .map(sceneId => sceneMap.get(String(sceneId)))
      .filter((scene): scene is { id: number; name: string } => Boolean(scene));
  });

  // 选中的系统项列表（含名称）
  const selectedSystemItems = computed(() => {
    if (!formData.value.system_ids || formData.value.visibility_type === 'all_visible') return [];
    if (formData.value.visibility_type === 'all_systems') return [];
    const systemMap = new Map(allSystemList.value.map(system => [String(system.id), system]));
    return formData.value.system_ids
      .map(systemId => systemMap.get(String(systemId)))
      .filter((system): system is { id: string; name: string } => Boolean(system));
  });

  onMounted(async () => {
    await Promise.all([
      loadSceneListForParams(),
      loadSystemListForParams(),
    ]);
    if (isEditMode) {
      fetchToolsDetail({
        uid: route.params.id,
      });
    }
  });

  watch(
    () => route.fullPath,
    () => {
      refreshHeaderSlot();
    },
  );

  useRouterBack(() => {
    router.push({
      name: backRouteName,
    });
  });
</script>

<style lang="postcss" scoped>
  .tool-create-step {
    position: absolute;
    top: 50%;
    left: 50%;
    display: flex;
    align-items: center;
    gap: var(--bk-theme-space-16);
    transform: translate(-50%, -50%);
  }

  .tool-step-item {
    display: flex;
    align-items: center;
    flex: none;
    gap: var(--bk-theme-space-8);
    cursor: pointer;
  }

  .tool-step-index {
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

    &.is-current {
      color: var(--bk-theme-text-inverse);
      background: var(--bk-theme-color-brand-2);
    }

    &.is-done {
      font-size: var(--bk-theme-font-size-lg);
      color: var(--bk-theme-color-brand-2);
      background: var(--bk-theme-color-brand-6);
    }
  }

  .tool-step-title {
    font-size: var(--bk-theme-font-size-base);
    font-weight: var(--bk-theme-font-weight-regular);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-default);
    white-space: nowrap;
  }

  .tool-step-line {
    width: 130px;
    height: 1px;
    background: var(--bk-theme-border-default);
    flex: none;

    &.is-done {
      background: var(--bk-theme-color-brand-2);
    }
  }

  .step2-content {
    :deep(.card-part-content) {
      margin-right: var(--bk-theme-space-16);
      margin-left: var(--bk-theme-space-16);
      background-color: var(--bk-theme-table-header-bg);
    }
  }

  .visible-range-form-item {
    max-width: 660px;
  }

  .tool-detail-skeleton-row {
    display: flex;
    align-items: center;
    gap: var(--bk-theme-space-16);

    & + & {
      margin-top: var(--bk-theme-form-item-gap);
    }
  }

  :deep(.tool-field-skeleton) {
    border-radius: var(--bk-theme-control-radius);
  }

  /* 步骤2 操作按钮间距 */
  :deep(.smart-action-action) {
    gap: var(--bk-theme-space-8) !important;
  }

  .create-tools-page {
    .flex-center {
      display: flex;
      align-items: center;
    }
  }
</style>

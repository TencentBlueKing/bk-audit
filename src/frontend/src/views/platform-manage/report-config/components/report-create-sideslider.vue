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
    ext-cls="report-create-sideslider"
    :is-show="isShow"
    :quick-close="false"
    show-mask
    :title="isEditMode ? t('编辑报表') : t('新建报表')"
    :width="680"
    :z-index="9999"
    @closed="handleSliderClosed">
    <template #default>
      <div class="report-create-content">
        <!-- 基本信息 -->
        <div class="report-card">
          <div class="report-card-title">
            {{ t('基本信息') }}
          </div>
          <div class="report-card-body">
            <bk-form
              ref="formRef"
              class="report-create-form"
              form-type="vertical"
              :model="formData"
              :rules="formRules">
              <!-- 关联 BKVision 报表 -->
              <bk-form-item
                :label="t('关联 BKVision 报表')"
                property="bkvisionReport"
                required>
                <div class="bkvision-select-wrapper">
                  <bk-select
                    v-model="formData.bkvisionReport"
                    :clearable="false"
                    filterable
                    :placeholder="t('选择项目')"
                    :popover-options="{
                      boundary: 'parent',
                      zIndex: 10050
                    }"
                    @change="handleReportChange">
                    <bk-option-group
                      v-for="group in chartGroupedLists"
                      :key="group.uid"
                      collapsible
                      :label="group.name">
                      <bk-option
                        v-for="item in group.share"
                        :id="item.uid"
                        :key="item.uid"
                        :name="`【${group.name}】${item.name}`">
                        <template #default>
                          <div class="report-option-content">
                            <span class="option-name">{{ item.name }}</span>
                            <audit-icon
                              class="preview-icon"
                              type="jump-link"
                              @click.stop="handlePreviewReport(item)" />
                          </div>
                        </template>
                      </bk-option>
                    </bk-option-group>
                  </bk-select>
                  <bk-button
                    v-if="formData.bkvisionReport"
                    class="preview-btn"
                    theme="primary"
                    outline
                    @click="handlePreview">
                    {{ t('预览') }}
                    <audit-icon
                      class="ml4"
                      type="jump-link" />
                  </bk-button>
                </div>
              </bk-form-item>

              <!-- 报表名称 -->
              <bk-form-item
                :label="t('报表名称')"
                property="name"
                required>
                <bk-input
                  v-model="formData.name"
                  :placeholder="t('请输入报表名称（选择报表后自动填充）')"
                  @change="handleNameChange" />
              </bk-form-item>

              <!-- 描述 -->
              <bk-form-item
                :label="t('描述')"
                property="description">
                <bk-input
                  v-model="formData.description"
                  :maxlength="2000"
                  :placeholder="t('请输入')"
                  :rows="3"
                  show-word-limit
                  type="textarea" />
              </bk-form-item>

              <!-- 是否启用 -->
              <bk-form-item
                :label="t('是否启用')"
                property="status">
                <div class="status-field">
                  <bk-popover
                    :is-show="enablePopoverVisible"
                    placement="bottom-start"
                    theme="light"
                    trigger="manual"
                    :z-index="10050"
                    @after-hidden="enablePopoverVisible = false">
                    <bk-switcher
                      :before-change="handleStatusBeforeChange"
                      :model-value="formData.enabled"
                      size="small"
                      theme="primary" />
                    <template #content>
                      <div class="report-enable-popover">
                        <div class="report-enable-popover-title">
                          {{ t('确认启用该报表？') }}
                        </div>
                        <div class="report-enable-popover-text">
                          {{ t('启用后，可见范围内的空间将可以查看和使用该报表，确认启用吗？') }}
                        </div>
                        <div class="report-status-popover-actions">
                          <bk-button
                           
                            size="small"
                            theme="primary"
                            @click="handleConfirmEnable" style="margin-right: var(--bk-theme-space-8)">
                            {{ t('启用') }}
                          </bk-button>
                          <bk-button
                            size="small"
                            @click="enablePopoverVisible = false">
                            {{ t('取消') }}
                          </bk-button>
                        </div>
                      </div>
                    </template>
                  </bk-popover>
                  <span class="status-label">{{ formData.enabled ? t('启用') : t('停用') }}</span>
                </div>
              </bk-form-item>
            </bk-form>
          </div>
        </div>

        <!-- 可见范围 -->
        <div class="report-card">
          <div class="report-card-title">
            {{ t('可见范围') }}
          </div>
          <div class="report-card-body report-card-body--visibility">
            <bk-form
              class="report-create-form"
              form-type="vertical"
              :model="formData">
              <bk-form-item
                :label="t('可见范围')"
                property="visibility_type">
                <visible-range-field
                  :form-data="visibilityFormData"
                  match-selector-width
                  popover-class="is-compact"
                  :popover-z-index="10080"
                  @update:form-data="handleVisibleRangeChange" />
              </bk-form-item>
            </bk-form>

            <!-- 覆盖参数配置：加载中展示 loading，避免空态闪屏 -->
            <bk-loading
              v-if="visibilityParamLoading"
              class="visibility-param-loading"
              loading
              size="small">
              <div class="visibility-param-loading-placeholder" />
            </bk-loading>
            <scene-param-config
              v-else-if="showParamOverrideConfig"
              class="visibility-param-config"
              :form-data="paramConfigFormData"
              :input-variables="sceneOverrideParamOptions"
              override-select-full-width
              :popover-z-index="10050"
              :selected-scenes="selectedSceneItems"
              :selected-systems="selectedSystemItems"
              :show-display-name="false"
              @update:param-overrides="handleParamOverridesChange" />
          </div>
        </div>

        <!-- 参数配置：选到有参数配置的报表后才展示，位置在可见范围之后 -->
        <bk-loading
          v-if="paramConfigInputVariables.length > 0"
          :loading="paramLoading"
          size="small">
          <bkvision-param-config
            ref="paramConfigRef"
            :has-report="!!formData.bkvisionReport"
            :input-variables="paramConfigInputVariables"
            :report-lists-panels="reportListsPanels"
            @change="handleParamFieldsChange" />
        </bk-loading>
      </div>
    </template>
    <template #footer>
      <div class="report-footer-actions">
        <bk-button
          class="footer-btn confirm-btn"
          :loading="submitLoading"
          theme="primary"
          @click="handleSubmit">
          {{ t('确定') }}
        </bk-button>
        <bk-button
          class="footer-btn cancel-btn"
          @click="handleClose">
          {{ t('取消') }}
        </bk-button>
      </div>
    </template>
  </bk-sideslider>
</template>

<script setup lang='ts'>
  import { computed, nextTick, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import MetaManageService from '@service/meta-manage';
  import ReportConfigService from '@service/report-config';
  import RootManageService from '@service/root-manage';
  import SceneManageService from '@service/scene-manage';
  import ToolManageService from '@service/tool-manage';

  import ConfigModel from '@model/root/config';
  import type {
    PanelDefaultValueOverrides,
    PanelVisibilityType,
  } from '@model/report-config/panel';

  import useMessage from '@/hooks/use-message';
  import useRequest from '@/hooks/use-request';
  import SceneParamConfig from '@views/platform-manage/tool-manage/create-tool/components/scene-param-config.vue';
  import VisibleRangeField from '@views/platform-manage/tool-manage/create-tool/components/visible-range-field.vue';
  import {
    applyVisibilityToFormData,
    buildDefaultValueOverrides,
    parseDefaultValueOverrides,
    reconcileSceneParamOverrides,
    shouldSubmitVisibilityPayload,
    buildVisibilityPayload,
  } from '@views/platform-manage/tool-manage/create-tool/submit-payload';
  import type {
    FormData as ToolFormData,
    SceneParamOverride,
  } from '@views/platform-manage/tool-manage/create-tool/types';
  import BkvisionParamConfig, {
    type InputVariableItem,
  } from '@views/scene-config/report-config/components/bkvision-param-config.vue';

  import { showReportDisableConfirm } from '../show-report-disable-confirm';

  export interface ReportFormData {
    id?: string;
    bkvisionReport: string;
    name: string;
    description: string;
    status?: 'published' | 'unpublished';
    enabled: boolean;
    visibility_type: PanelVisibilityType;
    scene_ids: number[];
    system_ids: string[];
    scene_param_overrides?: Record<string, SceneParamOverride>;
    /** 管理列表带回的完整覆盖配置（含 default / scenes / systems） */
    default_value_overrides?: PanelDefaultValueOverrides;
  }

  interface ChartListModel {
    uid: string;
    name: string;
    share: Array<{
      uid: string;
      name: string;
    }>;
  }

  interface Props {
    isShow: boolean;
    editData?: ReportFormData | null;
    chartLists?: ChartListModel[];
  }

  interface Emits {
    (e: 'update:isShow', value: boolean): void;
    (e: 'submit', data: ReportFormData): void;
    (e: 'cancel'): void;
    /** 新建成功：回传 id + 列表行快照，供父级临时置顶绿底（不改后端名称排序） */
    (e: 'success', payload?: string | {
      id: string;
      name: string;
      description: string;
      vision_id: string;
      status: 'published' | 'unpublished';
      visibility_type: PanelVisibilityType;
      scene_ids: number[];
      system_ids: string[];
    }): void;
  }

  const props = withDefaults(defineProps<Props>(), {
    isShow: false,
    editData: null,
    chartLists: () => [],
  });

  const emit = defineEmits<Emits>();

  const { t } = useI18n();
  const isEditMode = computed(() => !!props.editData);
  const chartLists = computed(() => props.chartLists || []);
  const chartGroupedLists = computed(() => chartLists.value);
  const { messageSuccess } = useMessage();
  const formRef = ref();
  const paramConfigRef = ref<InstanceType<typeof BkvisionParamConfig>>();
  const enablePopoverVisible = ref(false);

  const formData = ref<ReportFormData>({
    bkvisionReport: '',
    name: '',
    description: '',
    enabled: true,
    // 与工具管理一致：默认未选择，展示「请选择」占位
    visibility_type: 'scenes_and_systems',
    scene_ids: [],
    system_ids: [],
    scene_param_overrides: {},
  });

  // 参数列表：由 share_detail 填充（与 BKVision 工具第一步一致），喂给参数配置组件
  const inputVariables = ref<ToolFormData['config']['input_variable']>([]);
  /** 规范化后供 bkvision-param-config 使用（保证 is_default_value 为 boolean） */
  const paramConfigInputVariables = computed<InputVariableItem[]>(() => (
    (inputVariables.value || []).map(item => ({
      raw_name: item.raw_name,
      display_name: item.display_name,
      description: item.description || '',
      required: item.required ?? true,
      field_category: item.field_category || '',
      is_default_value: item.is_default_value ?? false,
      default_value: item.default_value ?? '',
      raw_default_value: item.raw_default_value,
      choices: item.choices || [],
    }))
  ));
  /** 参数配置编辑结果，供可见范围下场景覆盖使用（避免回写 inputVariables 触发子组件重置） */
  const sceneOverrideParamOptions = ref<ToolFormData['config']['input_variable']>([]);
  const reportListsPanels = ref<Array<Record<string, any>>>([]);
  const allSceneList = ref<Array<{ id: number; name: string }>>([]);
  const allSystemList = ref<Array<{ id: string; name: string }>>([]);
  /** 参数配置区加载中 */
  const paramLoading = ref(false);
  /** 可见范围参数区加载中（避免覆盖配置回显前空态闪屏） */
  const visibilityParamLoading = ref(false);
  let visibilityParamLoadSeq = 0;
  let paramLoadSeq = 0;

  const runVisibilityParamLoad = async (task: () => Promise<void>) => {
    visibilityParamLoadSeq += 1;
    const seq = visibilityParamLoadSeq;
    visibilityParamLoading.value = true;
    try {
      await task();
    } finally {
      if (seq === visibilityParamLoadSeq) {
        visibilityParamLoading.value = false;
      }
    }
  };

  /**
   * 解析 share_detail 响应为覆盖参数选项
   * service 已解包外层 data，结构为：
   * { data: { panels, variables, ... }, filters, constants }
   */
  const buildInputVariablesFromShareDetail = (res: any): ToolFormData['config']['input_variable'] => {
    if (!res?.data) return [];

    const panels = Array.isArray(res.data.panels) ? res.data.panels : [];
    const variables = Array.isArray(res.data.variables) ? res.data.variables : [];
    const filters = res.filters || {};
    const constants = res.constants || {};
    const filterUids = [...new Set(Object.keys(filters))];

    const getInputVariableConfig = (
      isVariables: boolean,
      com: any,
      defaultValue?: string | Array<string>,
    ) => ({
      raw_name: (isVariables ? com?.flag : com?.chartConfig?.flag) || '',
      display_name: (isVariables ? com?.description : com.title) || '',
      description: com.uid || '',
      field_category: isVariables ? (com.type || 'variable') : (com.type || ''),
      required: true,
      is_default_value: false,
      raw_default_value: defaultValue || '',
      default_value: defaultValue || '',
      choices: [] as Array<{ key: string; name: string }>,
    });

    const result: ToolFormData['config']['input_variable'] = [];
    const usedKeys = new Set<string>();

    // 1) 交互组件：filters key ↔ panels.uid，默认值取 filters
    filterUids.forEach((uid) => {
      const com = panels.find((p: any) => p.uid === uid);
      if (!com) return;
      const item = getInputVariableConfig(false, com, filters[com.uid]);
      if (!item.raw_name || usedKeys.has(item.raw_name)) return;
      usedKeys.add(item.raw_name);
      result.push(item);
    });

    // 2) 变量：data.variables（跳过 build_in），默认值取 constants[flag]
    variables.forEach((com: any) => {
      if (com.build_in) return;
      const defaultValue = constants[com.flag] ?? '';
      const item = {
        ...getInputVariableConfig(true, com, defaultValue),
        is_default_value: false,
        raw_default_value: defaultValue || '',
      };
      if (!item.raw_name || usedKeys.has(item.raw_name)) return;
      usedKeys.add(item.raw_name);
      result.push(item);
    });

    // 3) 兜底：variables 为空时从 constants 取自定义变量（跳过 bkv_ 内置）
    if (variables.length === 0) {
      Object.entries(constants).forEach(([flag, defaultValue]) => {
        if (!flag || usedKeys.has(flag) || flag.startsWith('bkv_')) return;
        usedKeys.add(flag);
        result.push({
          raw_name: flag,
          display_name: flag,
          description: '',
          field_category: 'variable',
          required: true,
          is_default_value: false,
          raw_default_value: (defaultValue as any) ?? '',
          default_value: (defaultValue as any) ?? '',
          choices: [],
        });
      });
    }

    return result;
  };

  const clearParamState = () => {
    inputVariables.value = [];
    sceneOverrideParamOptions.value = [];
    reportListsPanels.value = [];
  };

  const syncSceneOverrideParamOptions = (fields?: InputVariableItem[]) => {
    const next = fields
      || paramConfigRef.value?.getFields?.()
      || inputVariables.value;
    sceneOverrideParamOptions.value = (next || []) as ToolFormData['config']['input_variable'];
  };

  const loadShareDetailVariables = async (shareUid: string) => {
    if (!shareUid) {
      clearParamState();
      return;
    }
    paramLoadSeq += 1;
    const seq = paramLoadSeq;
    paramLoading.value = true;
    try {
      const res = await ToolManageService.fetchReportLists({ share_uid: shareUid });
      if (seq !== paramLoadSeq) return;
      reportListsPanels.value = Array.isArray(res?.data?.panels) ? res.data.panels : [];
      inputVariables.value = buildInputVariablesFromShareDetail(res);
      syncSceneOverrideParamOptions(inputVariables.value as InputVariableItem[]);
      reconcileParamOverrides();
    } catch (e) {
      console.error('获取报表参数列表失败:', e);
      if (seq === paramLoadSeq) {
        clearParamState();
      }
    } finally {
      if (seq === paramLoadSeq) {
        paramLoading.value = false;
      }
    }
  };

  const visibilityFormData = computed(() => ({
    name: formData.value.name,
    tags: [],
    description: formData.value.description,
    tool_type: '',
    updated_at: '',
    updated_by: '',
    is_bkvision: true,
    updated_time: null,
    data_search_config_type: '',
    visibility_type: formData.value.visibility_type,
    scene_ids: formData.value.scene_ids,
    system_ids: formData.value.system_ids,
    scene_param_overrides: formData.value.scene_param_overrides || {},
    config: {
      referenced_tables: [],
      input_variable: sceneOverrideParamOptions.value,
      output_fields: [],
      sql: '',
      uid: '',
      output_config: {
        enable_grouping: false,
        groups: [],
      },
    },
  } as unknown as ToolFormData));

  const paramConfigFormData = computed(() => visibilityFormData.value);

  const reconcileParamOverrides = () => {
    formData.value.scene_param_overrides = reconcileSceneParamOverrides(
      formData.value.scene_param_overrides,
      sceneOverrideParamOptions.value,
      formData.value.visibility_type,
      formData.value.scene_ids || [],
      formData.value.system_ids || [],
      allSceneList.value,
      allSystemList.value,
    );
  };

  const hasVisibleRangeSelection = computed(() => {
    const visibilityType = formData.value.visibility_type;
    if (visibilityType === 'all_visible'
      || visibilityType === 'all_scenes'
      || visibilityType === 'all_systems') {
      return false;
    }
    return (formData.value.scene_ids?.length ?? 0) > 0 || (formData.value.system_ids?.length ?? 0) > 0;
  });

  /** 参数配置变更：只同步给场景覆盖选项，不回写 inputVariables，避免子组件 deep watch 重置 */
  const handleParamFieldsChange = (fields: InputVariableItem[]) => {
    syncSceneOverrideParamOptions(fields);
    if (hasVisibleRangeSelection.value) {
      reconcileParamOverrides();
    }
  };

  // 无参数时不展示覆盖参数配置（避免「无数据」空态）
  const showParamOverrideConfig = computed(() => !visibilityParamLoading.value
    && hasVisibleRangeSelection.value
    && sceneOverrideParamOptions.value.length > 0);

  const selectedSceneItems = computed(() => {
    if (!formData.value.scene_ids || formData.value.visibility_type === 'all_visible') return [];
    if (formData.value.visibility_type === 'all_scenes') return [];
    const sceneMap = new Map(allSceneList.value.map(scene => [scene.id, scene]));
    return formData.value.scene_ids
      .map(sceneId => sceneMap.get(sceneId))
      .filter((scene): scene is { id: number; name: string } => Boolean(scene));
  });

  const selectedSystemItems = computed(() => {
    if (!formData.value.system_ids || formData.value.visibility_type === 'all_visible') return [];
    if (formData.value.visibility_type === 'all_systems') return [];
    const systemMap = new Map(allSystemList.value.map(system => [system.id, system]));
    return formData.value.system_ids
      .map(systemId => systemMap.get(systemId))
      .filter((system): system is { id: string; name: string } => Boolean(system));
  });

  const loadSceneListForParams = async () => {
    try {
      const data = await SceneManageService.fetchSceneAll({ status: 'enabled' });
      allSceneList.value = (data || []).map((item: { scene_id: number; name: string }) => ({
        id: item.scene_id,
        name: item.name,
      }));
    } catch {
      allSceneList.value = [];
    }
  };

  const loadSystemListForParams = async () => {
    try {
      const data = await MetaManageService.fetchSystemWithAction({
        audit_status__in: 'accessed',
        namespace: 'default',
      });
      allSystemList.value = (data || []).map((item: any) => ({
        id: String(item.system_id || item.id),
        name: item.name,
      }));
    } catch {
      allSystemList.value = [];
    }
  };

  const formRules = {
    bkvisionReport: [
      {
        required: true,
        message: t('请选择关联 BKVision 报表'),
        trigger: 'blur',
      },
    ],
    name: [
      {
        required: true,
        message: t('请输入报表名称'),
        trigger: 'blur',
      },
    ],
  };

  const handleNameChange = () => {
    formRef.value?.validate('name');
  };

  const handleVisibleRangeChange = (value: ToolFormData) => {
    syncSceneOverrideParamOptions();
    formData.value = {
      ...formData.value,
      visibility_type: (value.visibility_type || 'scenes_and_systems') as PanelVisibilityType,
      scene_ids: value.scene_ids || [],
      system_ids: value.system_ids || [],
    };
    reconcileParamOverrides();
  };

  const handleParamOverridesChange = (value: Record<string, SceneParamOverride>) => {
    formData.value.scene_param_overrides = value;
  };

  /**
   * 将「参数配置」转为协议中的 default 层
   * 仅提交未勾选「使用默认值」的自定义值
   */
  const buildDefaultParamValues = (): Record<string, any> => {
    const fields = paramConfigRef.value?.getFields?.()
      || sceneOverrideParamOptions.value
      || inputVariables.value;
    const overrides: Record<string, any> = {};
    (fields || []).forEach((item) => {
      if (!item.raw_name || item.is_default_value) return;
      const value = item.default_value;
      const isEmpty = value === '' || value === undefined || value === null
        || (Array.isArray(value) && value.length === 0);
      if (isEmpty) return;
      overrides[item.raw_name] = value;
    });
    return overrides;
  };

  /** 各参数「使用默认值」复选框勾选态，提交给 use_bkvision_default */
  const buildUseBkvisionDefault = (): Record<string, boolean> => {
    const fields = paramConfigRef.value?.getFields?.()
      || sceneOverrideParamOptions.value
      || inputVariables.value;
    const map: Record<string, boolean> = {};
    (fields || []).forEach((item) => {
      if (!item.raw_name) return;
      map[item.raw_name] = !!item.is_default_value;
    });
    return map;
  };

  /** 是否明确带回了 default 覆盖层（含空 {}） */
  const hasExplicitDefaultLayer = (saved?: PanelDefaultValueOverrides | null): boolean => (
    !!saved
    && typeof saved === 'object'
    && !Array.isArray(saved)
    && Object.prototype.hasOwnProperty.call(saved, 'default')
    && !!saved.default
    && typeof saved.default === 'object'
    && !Array.isArray(saved.default)
  );

  /** 用已保存的 default / use_bkvision_default 回填到参数配置（编辑态）
   * - 优先用 use_bkvision_default 决定复选框勾选态
   * - 无该字段时回退：出现在 default → 取消勾选；未出现 → 勾选并还原 BKVision 原始默认值
   * - 调用方在明确存在 default 层或 use_bkvision_default 时调用
   */
  const applyDefaultOverridesToInputVariables = (
    savedDefault: Record<string, any>,
    useBkvisionDefault?: Record<string, boolean> | null,
  ) => {
    if (!inputVariables.value.length) {
      return;
    }
    const hasUseFlag = !!useBkvisionDefault && typeof useBkvisionDefault === 'object';
    inputVariables.value = inputVariables.value.map((item) => {
      if (hasUseFlag && item.raw_name in useBkvisionDefault!) {
        const isDefault = !!useBkvisionDefault![item.raw_name];
        if (isDefault) {
          return {
            ...item,
            is_default_value: true,
            default_value: item.raw_default_value ?? '',
          };
        }
        return {
          ...item,
          is_default_value: false,
          default_value: item.raw_name in savedDefault
            ? savedDefault[item.raw_name]
            : (item.default_value ?? ''),
        };
      }
      if (item.raw_name in savedDefault) {
        return {
          ...item,
          is_default_value: false,
          default_value: savedDefault[item.raw_name],
        };
      }
      return {
        ...item,
        is_default_value: true,
        default_value: item.raw_default_value ?? '',
      };
    });
    syncSceneOverrideParamOptions(inputVariables.value as InputVariableItem[]);
  };

  /**
   * 通过报表详情接口按 scope 拉取默认值覆盖，组装为 scenes/systems 结构
   * GET /bkvision/api/v1/panel/{panel_id}/?scope_type=&scope_id=
   */
  const fetchDefaultValueOverridesByScopes = async (
    panelId: string,
    sceneIds: number[],
    systemIds: string[],
  ): Promise<PanelDefaultValueOverrides> => {
    const result: PanelDefaultValueOverrides = { scenes: {}, systems: {} };

    const sceneTasks = sceneIds.map(async (sceneId) => {
      try {
        const detail = await ReportConfigService.fetchPanelDetail({
          panel_id: panelId,
          scope_type: 'scene',
          scope_id: String(sceneId),
        });
        const override = detail?.default_value_override || {};
        if (Object.keys(override).length) {
          result.scenes![String(sceneId)] = override;
        }
      } catch (e) {
        console.error(`获取场景 ${sceneId} 默认值覆盖失败:`, e);
      }
    });

    const systemTasks = systemIds.map(async (systemId) => {
      try {
        const detail = await ReportConfigService.fetchPanelDetail({
          panel_id: panelId,
          scope_type: 'system',
          scope_id: String(systemId),
        });
        const override = detail?.default_value_override || {};
        if (Object.keys(override).length) {
          result.systems![String(systemId)] = override;
        }
      } catch (e) {
        console.error(`获取系统 ${systemId} 默认值覆盖失败:`, e);
      }
    });

    await Promise.all([...sceneTasks, ...systemTasks]);
    return result;
  };

  const loadEditParamOverrides = async (data: ReportFormData) => {
    const sceneIds = data.scene_ids || [];
    const systemIds = data.system_ids || [];
    const listOverrides = data.default_value_overrides;
    const hasListOverrides = listOverrides !== undefined && listOverrides !== null;

    let overrides: PanelDefaultValueOverrides | undefined;

    if (hasListOverrides) {
      // 管理列表返回完整 default_value_overrides（含 default / use_bkvision_default）
      overrides = listOverrides;
      const useFlag = listOverrides?.use_bkvision_default;
      const hasUseFlag = !!useFlag && typeof useFlag === 'object' && !Array.isArray(useFlag);
      // 优先用 use_bkvision_default 回填勾选态；否则回退 default 层推断
      if (hasUseFlag || hasExplicitDefaultLayer(overrides)) {
        applyDefaultOverridesToInputVariables(
          (overrides?.default || {}) as Record<string, any>,
          hasUseFlag ? useFlag : null,
        );
      }
    } else if (data.id && (sceneIds.length > 0 || systemIds.length > 0)) {
      // 列表未带回时，按 scope 调报表详情接口组装 scenes/systems
      overrides = await fetchDefaultValueOverridesByScopes(data.id, sceneIds, systemIds);
    }

    formData.value.scene_param_overrides = parseDefaultValueOverrides(
      overrides,
      allSceneList.value,
      allSystemList.value,
    );
    // 需在 inputVariables 已就绪后调用，避免覆盖参数被空列表过滤掉
    reconcileParamOverrides();
  };

  const fillEditFormData = (data: ReportFormData) => {
    const visibilityData = applyVisibilityToFormData({
      visibility_type: data.visibility_type,
      scene_ids: data.scene_ids,
      system_ids: data.system_ids,
    }) || {
      visibility_type: 'all_visible' as PanelVisibilityType,
      scene_ids: [],
      system_ids: [],
    };
    formData.value = {
      id: data.id,
      bkvisionReport: data.bkvisionReport || '',
      name: data.name,
      description: data.description === '--' ? '' : (data.description || ''),
      status: data.status || 'unpublished',
      enabled: (data.status ?? 'unpublished') === 'published',
      visibility_type: (visibilityData.visibility_type || 'all_visible') as PanelVisibilityType,
      scene_ids: visibilityData.scene_ids,
      system_ids: visibilityData.system_ids,
      scene_param_overrides: {},
      default_value_overrides: data.default_value_overrides,
    };
  };

  const resetCreateFormData = () => {
    formData.value = {
      bkvisionReport: '',
      name: '',
      description: '',
      enabled: true,
      visibility_type: 'scenes_and_systems',
      scene_ids: [],
      system_ids: [],
      scene_param_overrides: {},
    };
    clearParamState();
  };

  watch(() => props.isShow, async (val) => {
    if (val) {
      enablePopoverVisible.value = false;
      // 仅当编辑态存在具体可见范围时需要回显覆盖参数，此时展示 loading
      const needParamLoad = !!(props.editData
        && ((props.editData.scene_ids?.length || 0) > 0
          || (props.editData.system_ids?.length || 0) > 0));

      const bootstrapForm = async () => {
        await Promise.all([
          loadSceneListForParams(),
          loadSystemListForParams(),
        ]);
        if (props.editData) {
          fillEditFormData(props.editData);
        } else {
          resetCreateFormData();
        }
        // 先加载参数列表，再回显覆盖配置（reconcile 依赖 inputVariables）
        if (formData.value.bkvisionReport) {
          await loadShareDetailVariables(formData.value.bkvisionReport);
        } else {
          clearParamState();
        }
        if (props.editData) {
          await loadEditParamOverrides(props.editData);
        }
      };

      if (needParamLoad) {
        await runVisibilityParamLoad(bootstrapForm);
      } else {
        visibilityParamLoadSeq += 1;
        visibilityParamLoading.value = false;
        await bootstrapForm();
      }
      nextTick(() => {
        formRef.value?.clearValidate();
        setTimeout(() => {
          formRef.value?.clearValidate();
        }, 100);
      });
    } else {
      visibilityParamLoadSeq += 1;
      visibilityParamLoading.value = false;
      paramLoadSeq += 1;
      paramLoading.value = false;
    }
  });

  watch(() => props.editData, async (data) => {
    if (props.isShow && data) {
      const needParamLoad = (data.scene_ids?.length || 0) > 0
        || (data.system_ids?.length || 0) > 0;
      const bootstrapEdit = async () => {
        fillEditFormData(data);
        if (data.bkvisionReport) {
          await loadShareDetailVariables(data.bkvisionReport);
        } else {
          clearParamState();
        }
        await loadEditParamOverrides(data);
      };
      if (needParamLoad) {
        await runVisibilityParamLoad(bootstrapEdit);
      } else {
        visibilityParamLoadSeq += 1;
        visibilityParamLoading.value = false;
        await bootstrapEdit();
      }
    } else if (props.isShow && !data) {
      resetCreateFormData();
      visibilityParamLoadSeq += 1;
      visibilityParamLoading.value = false;
    }
  });

  const handleStatusBeforeChange = (newValue: boolean) => {
    if (newValue) {
      enablePopoverVisible.value = true;
      return false;
    }
    // 复用列表停用弹窗；侧滑内抬高层级，避免无法关闭
    showReportDisableConfirm({
      name: formData.value.name,
      t,
      aboveSideslider: true,
      onConfirm: () => {
        formData.value.enabled = false;
      },
    });
    return false;
  };

  const handleConfirmEnable = () => {
    formData.value.enabled = true;
    enablePopoverVisible.value = false;
  };

  const handleReportChange = async (value: string) => {
    if (value) {
      formData.value.bkvisionReport = value;
      for (const group of chartLists.value) {
        if (group.share) {
          const report = group.share.find(item => item.uid === value);
          if (report?.name) {
            formData.value.name = report.name;
            break;
          }
        }
      }
      // 切换报表后重置覆盖配置，再拉取新参数列表
      formData.value.scene_param_overrides = {};
      if (hasVisibleRangeSelection.value) {
        await runVisibilityParamLoad(async () => {
          await loadShareDetailVariables(value);
        });
      } else {
        await loadShareDetailVariables(value);
      }
    } else {
      formData.value.bkvisionReport = '';
      formData.value.name = '';
      formData.value.scene_param_overrides = {};
      clearParamState();
      visibilityParamLoading.value = false;
    }
    formRef.value?.validate('bkvisionReport');
    formRef.value?.validate('name');
  };

  const handlePreviewReport = async (item: { uid: string; name: string }) => {
    const baseUrl = configData.value.third_party_system?.bkvision_web_url || '';
    if (!baseUrl) return;

    try {
      const res = await fetchReportDetail({
        share_uid: item.uid,
      });
      if (res && res.data?.dashboard_uid) {
        let spaceUid = '';
        for (const group of chartLists.value) {
          if (group.share?.find(i => i.uid === item.uid)) {
            spaceUid = group.uid;
            break;
          }
        }
        window.open(`${baseUrl}#/${spaceUid}/dashboards/detail/root/${res.data.dashboard_uid}`);
      }
    } catch (e) {
      console.error('获取报表详情失败:', e);
    }
  };

  const {
    data: configData,
  } = useRequest(RootManageService.config, {
    defaultValue: new ConfigModel(),
    manual: true,
  });

  const {
    run: fetchReportDetail,
  } = useRequest(ToolManageService.fetchReportLists, {
    defaultValue: null,
  });

  const handlePreview = async () => {
    if (!formData.value.bkvisionReport) return;
    const baseUrl = configData.value.third_party_system?.bkvision_web_url || '';
    if (!baseUrl) return;

    try {
      const res = await fetchReportDetail({
        share_uid: formData.value.bkvisionReport,
      });
      if (res && res.data?.dashboard_uid) {
        let spaceUid = '';
        for (const group of chartLists.value) {
          const report = group.share?.find(item => item.uid === formData.value.bkvisionReport);
          if (report) {
            spaceUid = group.uid;
            break;
          }
        }
        window.open(`${baseUrl}#/${spaceUid}/dashboards/detail/root/${res.data.dashboard_uid}`);
      }
    } catch (e) {
      console.error('获取报表详情失败:', e);
    }
  };

  const {
    run: createPlatformPanel,
    loading: createLoading,
  } = useRequest(ReportConfigService.createPlatformPanel, {
    defaultValue: null,
    onSuccess: (res: any) => {
      messageSuccess(t('创建成功'));
      const panelId = res?.id ? String(res.id) : '';
      if (panelId) {
        emit('success', {
          id: panelId,
          name: formData.value.name,
          description: formData.value.description || '--',
          vision_id: formData.value.bkvisionReport,
          status: formData.value.enabled ? 'published' : 'unpublished',
          visibility_type: formData.value.visibility_type,
          scene_ids: [...(formData.value.scene_ids || [])],
          system_ids: [...(formData.value.system_ids || [])],
        });
      } else {
        emit('success');
      }
      handleClose();
    },
  });

  const {
    run: updatePlatformPanel,
    loading: updateLoading,
  } = useRequest(ReportConfigService.updatePlatformPanel, {
    defaultValue: null,
    onSuccess: () => {
      messageSuccess(t('更新成功'));
      emit('success');
      handleClose();
    },
  });

  const submitLoading = computed(() => createLoading.value || updateLoading.value);

  const buildSubmitPayload = () => {
    const payload: Record<string, any> = {
      vision_id: formData.value.bkvisionReport,
      name: formData.value.name,
      status: formData.value.enabled ? 'published' : 'unpublished',
      description: formData.value.description || undefined,
    };

    if (shouldSubmitVisibilityPayload(formData.value)) {
      payload.visibility = buildVisibilityPayload(formData.value);
    }

    // 协议：{ default, scenes, systems, use_bkvision_default }
    // default ← 参数配置；scenes/systems ← 可见范围下的覆盖参数配置
    // use_bkvision_default ← 「使用默认值」复选框勾选态
    const sceneSystemOverrides = hasVisibleRangeSelection.value
      ? buildDefaultValueOverrides(formData.value.scene_param_overrides)
      : { scenes: {}, systems: {} };
    payload.default_value_overrides = {
      default: buildDefaultParamValues(),
      scenes: sceneSystemOverrides.scenes || {},
      systems: sceneSystemOverrides.systems || {},
      use_bkvision_default: buildUseBkvisionDefault(),
    } as PanelDefaultValueOverrides;

    return payload;
  };

  const handleSubmit = async () => {
    formRef.value?.validate().then(() => {
      syncSceneOverrideParamOptions();
      reconcileParamOverrides();
      const payload = buildSubmitPayload();

      if (isEditMode.value && formData.value.id) {
        updatePlatformPanel({
          panel_id: formData.value.id,
          ...payload,
        });
      } else {
        createPlatformPanel(payload);
      }
    });
  };

  const handleSliderClosed = () => {
    emit('update:isShow', false);
  };

  const handleClose = () => {
    emit('update:isShow', false);
    emit('cancel');
  };
</script>

<style lang="postcss" scoped>
.report-create-content {
  min-height: 100%;
  padding: var(--bk-theme-space-16) var(--bk-theme-space-24) var(--bk-theme-space-24);
  background: var(--bk-theme-surface-muted);
}

.report-card {
  margin-bottom: var(--bk-theme-space-16);
  overflow: hidden;
  background: var(--bk-theme-surface-default);
  border-radius: var(--bk-theme-card-radius);
  box-shadow: var(--bk-theme-card-shadow);
}

.report-card-title {
  display: flex;
  height: 52px;
  padding: 0 var(--bk-theme-space-24);
  font-size: 14px;
  font-weight: 600;
  color: var(--bk-theme-text-strong);
  align-items: center;
}

.report-card-body {
  padding: 0 var(--bk-theme-space-24) var(--bk-theme-space-24);

  :deep(.bk-form > .bk-form-item:last-child) {
    margin-bottom: 0;
  }
}

.report-card-body--visibility {
  padding-bottom: var(--bk-theme-space-24);
}

.ml4 {
  margin-left: var(--bk-theme-space-4);
}

.mr8 {
  margin-right: var(--bk-theme-space-8);
}

.bkvision-select-wrapper {
  display: flex;
  align-items: center;
  gap: var(--bk-theme-space-8);

  :deep(.bk-select) {
    flex: 1;
  }

  .preview-btn {
    flex-shrink: 0;
    font-size: var(--bk-theme-font-size-sm);
  }
}

.report-option-content {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;

  .option-name {
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .preview-icon {
    margin-left: var(--bk-theme-space-8);
    color: var(--bk-theme-color-brand-2);
    cursor: pointer;

    &:hover {
      color: var(--bk-theme-color-brand-3);
    }
  }
}

.status-field {
  display: flex;
  align-items: center;
  margin-bottom: var(--bk-theme-space-8);

  .status-label {
    margin-left: var(--bk-theme-space-8);
    font-size: 12px;
    color: var(--bk-theme-text-default);
  }
}

.report-enable-popover {
  width: 280px;
  padding: var(--bk-theme-space-4) 0;

  .report-enable-popover-title {
    margin-bottom: var(--bk-theme-space-8);
    font-size: 14px;
    font-weight: 700;
    color: var(--bk-theme-text-strong);
  }

  .report-enable-popover-text {
    margin-bottom: var(--bk-theme-space-16);
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-default);
  }
}

.report-status-popover-actions {
  display: flex;
  justify-content: flex-end;
}

.report-create-form {
  :deep(.bk-form-label) {
    font-size: 12px;
  }
}

.visibility-param-loading {
  min-height: 120px;
  margin-top: var(--bk-theme-space-8);
}

.visibility-param-config {
  margin-top: var(--bk-theme-space-8);
  margin-bottom: 0;

  /* 仅侧滑可见范围内去掉场景参数块外边框，不影响工具管理等其他场景 */
  :deep(.param-config-block) {
    border: none;
    border-radius: var(--bk-theme-radius-8);
  }
}

.visibility-param-loading-placeholder {
  min-height: 120px;
}

.report-footer-actions {
  display: flex;
  gap: var(--bk-theme-space-8);
}

.footer-btn {
  min-width: 88px;
}
</style>

<style lang="postcss">
/* ext-cls 挂在 .bk-modal 根节点；非 scoped 勿用 :deep()，否则选择器无效 */
.report-create-sideslider {
  .bk-modal-body {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
    background: var(--bk-theme-surface-muted);
  }

  .bk-modal-content {
    flex: 1 1 auto;
    min-height: 0;
    overflow: auto;
    background: var(--bk-theme-surface-muted);
    scrollbar-width: thin;
    scrollbar-color: var(--bk-theme-border-strong) transparent;
  }

  .bk-modal-content::-webkit-scrollbar {
    width: 6px;
    appearance: none;
  }

  .bk-modal-content::-webkit-scrollbar-track {
    background: transparent;
  }

  .bk-modal-content::-webkit-scrollbar-thumb {
    background-color: var(--bk-theme-border-strong);
    border-radius: var(--bk-theme-tag-radius);
  }

  .bk-modal-content::-webkit-scrollbar-thumb:hover {
    background-color: var(--bk-theme-text-weak);
  }

  .bk-modal-footer {
    flex: none;
    background: var(--bk-theme-table-header-bg);
    box-shadow: 0 -1px 3px 0 rgb(0 0 0 / 4%);
  }

  /* +n hover tips：v-bk-tooltips 默认 z-index≈8000，低于侧滑 9999 */
  .bk-select-tooltips,
  .bk-popper.visible-range-overflow-tips,
  .bk-popper.scene-param-overflow-tips {
    z-index: 10060 !important;
  }

  /* 时间范围(@blueking/date-picker) / 日期(bk-date-picker) 弹出层默认低于侧滑 9999 */
  .__bk-date-picker-popover__,
  .bk-date-picker-dropdown.scene-param-date-picker-dropdown,
  body > .bk-date-picker-dropdown.scene-param-date-picker-dropdown {
    z-index: 10060 !important;
  }

  /* 补偿 date-picker 默认 alignmentAxis=-32，避免弹层相对触发器左偏 */
  .__bk-date-picker-popover__.__bk-date-picker-popover__scene-param-config {
    margin-left: var(--bk-theme-space-32) !important;
  }

  /* date-picker 内置 tip（与 BKVision 一致），侧滑内抬高层级 */
  .__date-tooltips__,
  .bk-popper:has(.__date-tooltips__),
  .bk-popover:has(.__date-tooltips__),
  .bk-pop2-content:has(.__date-tooltips__) {
    z-index: 10060 !important;
  }

  .bk-sideslider-footer {
    height: 52px;
    margin-top: 0;
    background: var(--bk-theme-table-header-bg);
  }
}

/* InfoBox 未透传 zIndex，侧滑 z-index=9999 时需用样式抬高层级，保证可关闭 */
.bk-infobox.report-disable-infobox-above-sideslider,
.bk-infobox.report-disable-infobox-above-sideslider .bk-modal-wrapper,
.bk-infobox.report-disable-infobox-above-sideslider .bk-modal-mask {
  z-index: 10060 !important;
}

/* +n hover tips：v-bk-tooltips 默认 z-index≈8000，低于侧滑 9999；弹层挂到 body，需全局选择器 */
.bk-select-tooltips,
.bk-popper.visible-range-overflow-tips,
.bk-popper.scene-param-overflow-tips {
  z-index: 10060 !important;
}

/* 时间范围(@blueking/date-picker) / 日期(bk-date-picker) 弹出层默认低于侧滑 9999 */
.__bk-date-picker-popover__,
.bk-date-picker-dropdown.scene-param-date-picker-dropdown,
body > .bk-date-picker-dropdown.scene-param-date-picker-dropdown {
  z-index: 10060 !important;
}

/* 补偿 date-picker 默认 alignmentAxis=-32，避免弹层相对触发器左偏 */
.__bk-date-picker-popover__.__bk-date-picker-popover__scene-param-config {
  margin-left: var(--bk-theme-space-32) !important;
}

/* date-picker 内置 tip（与 BKVision 一致），侧滑内抬高层级 */
.__date-tooltips__,
.bk-popper:has(.__date-tooltips__),
.bk-popover:has(.__date-tooltips__),
.bk-pop2-content:has(.__date-tooltips__) {
  z-index: 10060 !important;
}
</style>

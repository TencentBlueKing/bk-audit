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
  <card-part-vue :title="t('工具类型')">
    <template #content>
      <bk-form-item
        :label="t('工具类型')"
        label-width="160"
        property="tool_type"
        required>
        <audit-skeleton
          v-if="detailLoading"
          custom-class="tool-field-skeleton"
          height="32"
          width="420" />
        <bk-radio-group
          v-else
          v-model="formData.tool_type">
          <template
            v-for="(item, index) in toolTypeList"
            :key="index">
            <bk-radio
              :disabled="isEditMode"
              :label="item.id">
              <div style="display: flex; align-items: center; line-height: 16px;">
                <img
                  v-if="getToolTypeMark(item.id)"
                  alt=""
                  class="tool-type-icon-img"
                  :src="getToolTypeMark(item.id)">
                <audit-icon
                  v-else
                  style=" margin-right: 5px;font-size: 16px;"
                  svg
                  :type="iconMap[item.id as keyof typeof iconMap]" />
                <span
                  v-bk-tooltips="{
                    disabled: !item.tips,
                    content: item.tips || '',
                  }"
                  :style="item.tips ? { 'border-bottom': '1px dashed #979ba5' } : {}">{{ item.name }}</span>
              </div>
            </bk-radio>
          </template>
        </bk-radio-group>
      </bk-form-item>
      <bk-form-item
        v-if="isApi"
        label-width="160"
        property="usage_scene"
        required>
        <template #label>
          <span
            v-bk-tooltips="{ content: usageSceneLabelTip }"
            class="underline-dashed">
            {{ t('工具使用场景') }}
          </span>
        </template>
        <audit-skeleton
          v-if="detailLoading"
          custom-class="tool-field-skeleton"
          height="32"
          width="100%" />
        <div
          v-else
          ref="usageSceneRef"
          class="usage-scene">
          <bk-radio-group
            v-model="formData.usage_scene"
            type="card">
            <bk-radio-button label="data_query">
              {{ t('数据查询') }}
            </bk-radio-button>
            <bk-radio-button label="data_analysis">
              {{ t('数据分析') }}
            </bk-radio-button>
          </bk-radio-group>
          <span
            v-if="usageSceneHint"
            class="usage-scene-hint">
            <audit-icon
              class="usage-scene-hint-icon"
              type="tishi" />
            {{ usageSceneHint }}
          </span>
        </div>
      </bk-form-item>

      <!-- 数据查询 -->
      <template v-if="!detailLoading && formData.tool_type === 'data_search'">
        <bk-form-item
          :label="t('配置方式')"
          label-width="160"
          property="data_search_config_type"
          required>
          <bk-button-group>
            <bk-button
              v-for="item in searchTypeList"
              :key="item.value"
              :disabled="item.disabled"
              :selected="formData.data_search_config_type === item.value"
              @click="() => formData.data_search_config_type = item.value">
              {{ item.label }}
            </bk-button>
          </bk-button-group>
          <div
            class="config-type-tip">
            {{ formData.data_search_config_type === 'simple'
              ? t('用于复杂的 SQL 查询，先编写 SQL，再根据 SQL 内的结果与变量配置前端样式')
              : t('用于单一数据表，先配置的输入与输出字段，默认生成查询语句') }}
          </div>
        </bk-form-item>
        <bk-form-item
          v-if="formData.data_search_config_type === 'simple'"
          :label="t('选择数据源')"
          label-width="160"
          property="source"
          required>
          <bk-input
            v-model="formData.source"
            :placeholder="t('请输入数据源名称、表名、ID 等，或可直接按分类筛选')" />
        </bk-form-item>
      </template>

      <!-- BKVision 图表 -->
      <div v-else-if="!detailLoading && formData.tool_type === 'bk_vision'">
        <bk-form-item
          :label="t('选择报表')"
          label-width="160"
          property="config.uid"
          required>
          <div v-if="hasPermission">
            <div class="chart-cascade">
              <bk-cascader
                v-model="configUid"
                children-key="share"
                id-key="uid"
                :list="Array.isArray(chartLists) ? chartLists : []"
                :multiple="false"
                :show-complete-name="false"
                :style="spacePermission ? `width: 50%;border: 1px solid #e71818;` : `width: 50%;`"
                trigger="click"
                @change="handleSpaceChange" />
              <bk-button
                v-show="goBkVisionBtn && configUid.length > 0"
               
                @click="handleGoBkvision" style="margin-left: var(--bk-theme-space-8)">
                {{ t('跳转至 BKVision') }}
              </bk-button>
              <audit-icon
                v-bk-tooltips="t('刷新报表')"
                class="vision-refresh"
                :class="{ rotating: isRefreshing }"
                type="refresh"
                @click="handleRefreshClick" />
            </div>
            <div
              v-if="spacePermission"
              class="permission">
              {{ t('该报表无权限，请') }} <span
                class="permission-link"
                @click="$emit('apply-permission')">{{ t('申请权限') }}</span>
            </div>
          </div>
          <div v-else>
            <bk-input
              disabled
              :model-value="t('当前图表你没有权限，请申请权限后再操作')" />
          </div>
        </bk-form-item>
      </div>
    </template>
  </card-part-vue>
</template>

<script setup lang="ts">
  import _ from 'lodash';
  import { computed, nextTick, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import RootManageService from '@service/root-manage';
  import ToolManageService from '@service/tool-manage';

  import ConfigModel from '@model/root/config';

  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';

  import { usageHint } from '@views/tools/api-tool/ui-extension';

  import type { ChartListModel, FormData } from '../types';

  import CardPartVue from './card-part.vue';

  import { getToolTypeMark } from '@/views/tools/tools-square/utils/tool-type-mark';

  const props = defineProps<{
    isEditMode: boolean;
    detailLoading?: boolean;
    comRef: any;
  }>();

  // eslint-disable-next-line func-call-spacing
  const emit = defineEmits<{
    (e: 'apply-permission'): void;
    (e: 'update:is-show-component', value: boolean): void;
    (e: 'update:is-first-edit', value: boolean): void;
    (e: 'update:is-update', value: boolean): void;
    (e: 'update:report-lists-panels', value: any): void;
    (e: 'update:bk-vision-update-time', value: string): void;
  }>();

  const formData = defineModel<FormData>('formData', { required: true });

  const { t } = useI18n();
  const { messageSuccess } = useMessage();

  const searchTypeList = [{
    label: t('简易模式'),
    value: 'simple',
    disabled: true,
  }, {
    label: t('SQL模式'),
    value: 'sql',
  }];

  const isPortraitTool = computed(() => formData.value.tool_type === 'smart_page');

  const toolTypeList = computed<Array<{
    id: string;
    name: string;
    tips?: string;
  }>>(() => {
    const list: Array<{ id: string; name: string; tips?: string }> = [{
      id: 'data_search',
      name: t('数据查询'),
      tips: t('根据输入条件，使用 SQL 查询数据库以获得结果；可定义输入与输出'),
    }, {
      id: 'api',
      name: t('API接口'),
      tips: t('根据输入条件，使用 API 接口调用以获得结果。可定义输入与输出'),
    }, {
      id: 'bk_vision',
      name: t('BKVision图表'),
    }];
    if (isPortraitTool.value) {
      list.push({
        id: 'smart_page',
        name: t('智能用户画像'),
      });
    }
    return list;
  });

  const iconMap = {
    data_search: 'sqlxiao',
    api: 'apixiao',
    bk_vision: 'bkvisonxiao',
  };

  const configUid = ref<string[]>([]);
  const hasPermission = ref(true);
  const spacePermission = ref(false);
  const goBkVisionBtn = ref(false);
  const isRefreshing = ref(false);
  const dashboardUid = ref('');
  const clickSpaceChange = ref(0);

  const {
    data: configData,
  } = useRequest(RootManageService.config, {
    defaultValue: new ConfigModel(),
    manual: true,
  });

  // 跳转到BKVision
  const handleGoBkvision = () => {
    window.open(`${configData.value.third_party_system.bkvision_web_url}#/${configUid.value[0]}/dashboards/detail/root/${dashboardUid.value}`);
  };

  // 获取图表列表
  const {
    data: chartLists,
    run: fetchChartLists,
  } = useRequest(ToolManageService.fetchChartLists, {
    defaultValue: new Array<ChartListModel>(),
    onSuccess: (data) => {
      if (isRefreshing.value) {
        return;
      }
      if (data === 'error') {
        hasPermission.value = false;
        chartLists.value = [];
        return;
      }
      if (props.isEditMode) {
        if (Array.isArray(data)) {
          hasPermission.value = true;
          configUid.value = data.map((item: any) => {
            let ids = '';
            item.share.forEach((sh: any) => {
              if (sh.uid === formData.value.config.uid) {
                ids = `${item.uid},${sh.uid}`;
              }
            });
            return ids;
          }).filter(item => item !== '')[0].split(',');
        }
      }
    },
  });

  const bkVisionUpdateTime = ref('');
  const {
    run: fetchReportLists,
  } = useRequest(ToolManageService.fetchReportLists, {
    defaultValue: {},
    onSuccess: (res) => {
      if (isRefreshing.value) {
        return;
      }
      if (res) {
        dashboardUid.value = res.data.dashboard_uid;
        const configInputVariable = _.cloneDeep(formData.value.config.input_variable);
        const { panels, variables } = res.data;
        emit('update:report-lists-panels', panels);
        const filters = [...new Set(Object.keys(res.filters))];

        // eslint-disable-next-line max-len
        const getInputVariableConfig = (isVariables: boolean, com: any, isEdit: boolean, originalDefaultValue?: string | Array<string>) => ({
          raw_name: (isVariables ? com?.flag : com?.chartConfig?.flag) || '',
          display_name: (isVariables ? com?.description : com.title) || '',
          description: com.uid || '',
          field_category: com.type || '',
          required: true,
          is_default_value: false,
          raw_default_value: '',
          default_value: isEdit ? originalDefaultValue : (originalDefaultValue || ''),
          choices: [],
        });

        // 编辑模式下第一次进入检查更新
        if (props.isEditMode && clickSpaceChange.value === 1) {
          emit('update:is-first-edit', true);
          emit('update:is-update', formData.value.is_bkvision);
          formData.value.config.input_variable = formData.value.config.input_variable.map((item) => {
            if (item.field_category === 'variable') {
              let variablesDescription = '';
              variables.forEach((variable: any) => {
                if (variable.uid === item.description) {
                  variablesDescription = variable.description;
                }
              });
              return {
                ...item,
                raw_default_value: res.constants[item.raw_name],
                display_name: variablesDescription,
                default_value: item.default_value,
                choices: [],
              };
            }
            return {
              ...item,
              default_value: item.default_value,
              choices: [],
            };
          });
        } else {
          emit('update:is-first-edit', false);
          emit('update:is-update', false);
          formData.value.config.input_variable = filters
            .map((item) => {
              const com = panels.find((p: any) => p.uid === item);
              if (!com) return null;

              let originalDefaultValue: string | Array<string> = '';
              if (props.isEditMode && configInputVariable.length > 0) {
                const originalItem = configInputVariable.find((original: any) => original.description === com.uid);
                if (originalItem) originalDefaultValue = originalItem.default_value;
              } else {
                originalDefaultValue = res.filters[com.uid];
              }
              return getInputVariableConfig(false, com, props.isEditMode, originalDefaultValue);
            })
            .filter((item): item is NonNullable<typeof item> => item !== null);

          if (variables.length > 0) {
            variables.forEach((com: any) => {
              if (com.build_in) return;
              let originalDefaultValue: string | Array<string> = '';
              if (props.isEditMode && configInputVariable.length > 0) {
                const originalItem = configInputVariable.find((original: any) => original.description === com.uid);
                if (originalItem) originalDefaultValue = originalItem.default_value;
              } else {
                originalDefaultValue = res.constants[com.flag];
              }
              formData.value.config.input_variable.push({
                ...getInputVariableConfig(true, com, props.isEditMode, originalDefaultValue),
                is_default_value: false,
                raw_default_value: originalDefaultValue || '',
              });
            });
          }
        }

        bkVisionUpdateTime.value = res.data.updated_time || null;
        emit('update:bk-vision-update-time', bkVisionUpdateTime.value);

        // 设置组件配置
        nextTick(() => {
          const bkVisionCom = filters
            .map((item) => {
              const com = panels.find((p: any) => p.uid === item);
              if (!com) return null;
              return getInputVariableConfig(false, com, true, res.filters[item]);
            })
            .filter((item): item is NonNullable<typeof item> => item !== null);
          const updatedBkVisionCom = bkVisionCom.map((comItem) => {
            // eslint-disable-next-line max-len
            const formItemMatch = formData.value.config.input_variable.find(formItem => formItem.description === comItem.description);
            if (formItemMatch) {
              return {
                ...comItem,
                is_default_value: formItemMatch.is_default_value,
              };
            }
            return comItem;
          });
          props.comRef?.setConfigs(formData.value.config.input_variable);
          props.comRef?.setVariablesConfig(res.data.variables, updatedBkVisionCom, res);
        });
        goBkVisionBtn.value = true;
      } else {
        spacePermission.value = true;
        goBkVisionBtn.value = false;
      }
    },
  });

  // 刷新图标点击事件
  const handleRefreshClick = async () => {
    if (isRefreshing.value) return;
    isRefreshing.value = true;
    try {
      fetchChartLists().then(() => {
        messageSuccess(t('刷新成功'));
      });
      if (configUid.value.length > 0) {
        await fetchReportLists({
          share_uid: configUid.value[configUid.value.length - 1],
        });
      }
    } finally {
      isRefreshing.value = false;
    }
  };

  // 选择报表
  const handleSpaceChange = (val: string) => {
    isRefreshing.value = false;
    clickSpaceChange.value += 1;
    spacePermission.value = false;
    if (val.length === 0) {
      return;
    }
    fetchReportLists({
      share_uid: val[val.length - 1],
    }).then((r) => {
      if (!r) {
        emit('update:is-show-component', false);
      } else {
        emit('update:is-show-component', true);
      }
    });
  };

  // 监听 configUid 变化
  watch(() => configUid.value, (val) => {
    if (val.length === 0) {
      formData.value.config.uid = '';
      emit('update:is-show-component', false);
    } else {
      formData.value.config.uid = val[val.length - 1];
      emit('update:is-show-component', true);
    }
  }, {
    deep: true,
  });

  // 监听工具类型变化，获取图表列表
  watch(() => formData.value.tool_type, (val, oldVal) => {
    if (oldVal === 'smart_page' && val !== 'smart_page') {
      formData.value.tool_type = 'smart_page';
      return;
    }
    if (val === 'bk_vision') {
      fetchChartLists();
    }
  });

  // 组件重新挂载时（从步骤2返回步骤1），恢复之前选择的 BKVision 报表状态
  onMounted(async () => {
    if (formData.value.tool_type === 'bk_vision' && formData.value.config.uid) {
      try {
        // 先获取图表列表，再从中恢复 cascader 的选中值
        const data = await fetchChartLists();
        // 忽略权限错误或无数据的情况
        if (data === 'error' || !Array.isArray(data) || data.length === 0) return;
        // 从图表列表中查找匹配的 uid 路径，恢复 configUid
        for (const item of data) {
          for (const sh of item.share) {
            if (sh.uid === formData.value.config.uid) {
              configUid.value = [item.uid, sh.uid];
              break;
            }
          }
          if (configUid.value.length > 0) break;
        }
        // 如果找到了 configUid，恢复报表详情和组件显示状态
        if (configUid.value.length > 0) {
          emit('update:is-show-component', true);
          fetchReportLists({
            share_uid: configUid.value[configUid.value.length - 1],
          });
        }
      } catch {
        // 获取图表列表失败，无需处理，用户需要重新选择
      }
    }
  });

  const usageSceneRef = ref<HTMLElement>();
  const isApi = computed(() => formData.value.tool_type === 'api');
  const usageSceneHint = computed(() => usageHint(formData.value.usage_scene || ''));
  const usageSceneLabelTip = t('按工具的主要操作选择文案，预览会显示使用页的标题和主按钮');
  const focusUsageScene = () => {
    nextTick(() => {
      usageSceneRef.value?.scrollIntoView({ block: 'center' });
      usageSceneRef.value?.querySelector('input')?.focus();
    });
  };

  // 暴露方法供父组件调用
  defineExpose({
    configUid,
    focusUsageScene,
    getBkVisionUpdateTime: () => bkVisionUpdateTime.value,
  });
</script>

<style lang="postcss" scoped>
:deep(.tool-field-skeleton) {
  border-radius: var(--bk-theme-control-radius);
}

.usage-scene {
  display: flex;
  flex-wrap: nowrap;
  gap: var(--bk-theme-space-8);
  align-items: center;
  min-height: 32px;
}

.usage-scene :deep(.bk-radio-group) {
  flex: none;
  width: auto;
}

.usage-scene-hint {
  display: inline-flex;
  flex: none;
  gap: var(--bk-theme-space-8);
  align-items: center;
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-text-default);
  white-space: nowrap;
}

.usage-scene-hint-icon {
  flex: none;
  font-size: 16px;
  line-height: 16px;
  color: var(--bk-theme-text-default);
}

.underline-dashed {
  text-decoration: underline;
  text-decoration-style: dashed;
  text-decoration-color: var(--bk-theme-border-strong);
  text-underline-offset: 4px;
}

.config-type-tip {
  display: flex;
  align-items: center;
  width: 100%;
  height: 32px;
  margin-top: var(--bk-theme-space-8);
  padding: 0 var(--bk-theme-space-12);
  font-size: var(--bk-theme-font-size-sm);
  line-height: 20px;
  color: var(--bk-theme-text-default);
  background: var(--bk-theme-surface-muted);
  border-radius: var(--bk-theme-tag-radius);
}

  .tool-type-icon-img {
    flex-shrink: 0;
    width: 16px;
    height: 16px;
    margin-right: var(--bk-theme-space-4);
    border-radius: var(--bk-theme-tag-radius);
  }

  .chart-cascade {
    display: flex;
  }

  .vision-refresh {
    display: flex;
    margin-left: var(--bk-theme-space-12);
    font-size: 18px;color: var(--bk-theme-text-weak);
    cursor: pointer;
    transition: transform .3s ease;
    align-items: center;
    justify-content: center;

    &.rotating {
      animation: refresh 1s linear infinite;
    }
  }

  @keyframes refresh {
    from {
      transform: rotate(0deg);
    }

    to {
      transform: rotate(360deg);
    }
  }

  .permission {
    font-size: 12px;color: var(--bk-theme-color-danger-2);

    .permission-link {
      color: var(--bk-theme-color-brand-2);
      cursor: pointer;
    }
  }
</style>

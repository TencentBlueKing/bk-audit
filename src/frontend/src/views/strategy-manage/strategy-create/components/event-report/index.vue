<!-- eslint-disable max-len -->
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
  <smart-action
    class="create-strategy-page"
    :offset-target="getSmartActionOffsetTarget">
    <div
      v-if="isShowTips || isCreateeMode"
      class="event-tips">
      <audit-icon
        class="info-fill-icon"
        type="tishi" />
      <span class="info-fill-text">{{ t('当前策略尚未产生风险单，暂时无法预览报告的实际内容，您可以选择等待策略产生风险单后再启用该功能，或立即启用无需使用预览功能') }}</span>
    </div>
    <div class="event-box bk-theme-card bk-theme-card--flush">
      <div class="event-title">
        <span class="event-title-text">{{ t('事件调查报告') }}</span>
        <bk-switcher
          v-model="isEnvent"
          class="event-switcher"
          theme="primary"
          @change="handleSwitcher" />
        <div class="event-title-desc">
          <audit-icon
            class="title-fill-icon"
            type="tishi" />
          <span class="info-fill-dec">{{ t('启用后，审计策略产生的风险工单将新增事件调查报告内容，便于非技术人员理解风险详情') }}</span>
        </div>
      </div>
      <div class="is-auto-reports">
        <div class="auto-reports-content">
          <bk-checkbox
            v-model="isAutoGetReports"
            :disabled="!isEnvent || (!aiCapabilityEnabled && hasAiAgentContent)"
            size="small">
            {{ t('自动生成报告') }}
          </bk-checkbox>
          <div class="auto-reports-desc">
            <audit-icon
              class="title-fill-icon"
              type="tishi" />
            <span
              class="info-fill-text"
              style="color: #979ba5;">{{ t('开启后，策略产生风险时将自动创建调查报告，如果模版中使用了AI智能体会消耗AI额度，策略调试阶段可能会产生大量风险，建议先关闭，等稳定后再开启，关闭时可在风险单中手动使用此模板生成报告')
              }}</span>
          </div>
        </div>
      </div>
      <div class="event-editor">
        <div class="event-editor-title">
          {{ t('事件调查报告模版') }}
        </div>
        <div
          class="editor-box"
          :class="{ 'editor-box-error': editorError }">
          <ai-editor
            ref="aiEditorRef"
            :disabled="!isEnvent"
            :event-data="eventData"
            :event-info-data="eventInfoData"
            :risk-lisks="riskLisks"
            @is-has-content="handleHasContent" />
          <div
            v-if="editorError"
            class="editor-error-text">
            {{ t('请填写模板') }}
          </div>
        </div>
      </div>
      <div
        v-if="isEnvent && riskLisks.length > 0"
        class="risks-select">
        <div class="risks-select-content">
          <bk-select
            v-model="selectedValue"
            class="risks-bk-select"
            filterable
            :no-match-text="t('无匹配数据')"
            :prefix="t('审计风险工单')"
            :search-placeholder="t('请输入风险标题或风险ID')">
            <bk-option
              v-for="(item, index) in riskLisks"
              :id="item?.risk_id"
              :key="index"
              :name="`${item?.title}(${item?.risk_id})`" />
          </bk-select>
          <bk-button
            v-bk-tooltips="{
              disabled: isPreviewEnabled,
              content: previewTooltips,
            }"
            class="ml8"
            :disabled="!isPreviewEnabled"
            outline
            theme="primary"
            @click="handlePreview" style="margin-left: var(--bk-theme-space-8)">
            {{ t('报告预览') }}
          </bk-button>
          <div class="risks-select-desc">
            <audit-icon
              class="info-fill"
              type="tishi" />
            <span class="select-tip-text">{{ t('关联审计风险工单，用于预览报告渲染效果') }}</span>
          </div>
        </div>
      </div>
    </div>
    <template #action>
      <div class="action-button">
        <bk-button @click="handlePrevious">
          {{ t('上一步') }}
        </bk-button>
        <bk-button
         
          theme="primary"
          @click="handleNext" style="margin-left: var(--bk-theme-space-8)">
          {{ primaryActionText }}
        </bk-button>
        <bk-button
          v-if="showSaveDraftButton"
         
          @click="handleSaveDraft" style="margin-left: var(--bk-theme-space-8)">
          {{ t('保存草稿') }}
        </bk-button>
        <!-- <bk-button
          v-if="isEditMode"
         
          theme="primary"
          @click="handleSaveCurrentStep" style="margin-left: var(--bk-theme-space-8)">
          {{ t('提交') }}
        </bk-button> -->
        <bk-button
         
          @click="handleCancel" style="margin-left: var(--bk-theme-space-8)">
          {{ t('取消') }}
        </bk-button>
      </div>
    </template>
  </smart-action>
  <preview-report
    ref="previewReportRef"
    v-model:visible="showPreview"
    :risk-id="selectedValue" />
</template>
<script setup lang="ts">
  import dayjs from 'dayjs';
  import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import StrategyManageService from '@service/strategy-manage';

  import StrategyModel from '@model/strategy/strategy';

  import useRequest from '@hooks/use-request';
  import { isAiCapabilityEnabled, readStoredAuditConfig } from '@utils/feature-toggle';

  import AiEditor from './ai-editor/index.vue';
  import PreviewReport from './preview-report.vue';

  import { formatDate } from '@/utils/assist/timestamp-conversion';
  import {
    getStrategyRouteNames,
    isStrategyCloneRoute,
    isStrategyCreateRoute,
    isStrategyEditRoute,
  } from '../../../utils/strategy-routes';
  import { STRATEGY_SHOW_SAVE_DRAFT_KEY } from '../../composables/use-strategy-config-lock';

  interface IFormData {
    processor_groups?: Array<any>,
    notice_groups?: Array<any>,
    report_enabled: boolean,
    report_config: Record<string, any>,
    report_auto_render: boolean,
  }

  interface riskItem {
    risk_id: string,
    title: string,
    strategy_id: number,
    created_at: string,
  }
  interface aiVariables {
    name: string,
    prompt_template: string,
  }

  interface Props {
    editData: StrategyModel;
    select?: any[]; // 从父组件传递的 formData.configs.select
    formData?: any; // 从父组件传递的 step2 表格数据
    submitOnNext?: boolean;
  }
  interface Emits {
    (e: 'previousStep', step: number, params: IFormData): void;
    (e: 'nextStep', step: number, params: IFormData): void;
    (e: 'saveCurrentStep', params: Partial<IFormData>): void;
    (e: 'saveDraft', params: Partial<IFormData>): void;
    (e: 'submitData'): void;
  }

  const props = withDefaults(defineProps<Props>(), {
    select: () => [],
    formData: () => ({}),
    submitOnNext: false,
  });
  const emits = defineEmits<Emits>();
  const { t } = useI18n();
  const isEnvent = ref(false);
  const isAutoGetReports = ref(false);
  const aiCapabilityEnabled = isAiCapabilityEnabled(readStoredAuditConfig());
  const showPreview = ref(false);
  const aiEditorRef = ref();
  const hasAiAgentInTemplate = (template: unknown) => {
    if (typeof template !== 'string') return false;
    try {
      const delta = JSON.parse(template);
      return Array.isArray(delta?.ops) && delta.ops.some((item: Record<string, any>) => !!item?.insert?.aiAgent);
    } catch {
      return template.includes('ql-ai-agent');
    }
  };
  const hasAiAgentContent = ref(hasAiAgentInTemplate(props.editData?.report_config?.frontend_template));
  const route = useRoute();
  const router = useRouter();
  const strategyRoutes = getStrategyRouteNames(route);
  const isEditMode = isStrategyEditRoute(route.name);
  const isCloneMode = isStrategyCloneRoute(route.name);
  const isCreateeMode = isStrategyCreateRoute(route.name);
  const showSaveDraftButton = inject(STRATEGY_SHOW_SAVE_DRAFT_KEY, computed(() => true));
  // 场景策略与全局策略都在下一步进入第 5 步：场景是 BKSEC，全局是风险分派
  const primaryActionText = computed(() => {
    if (props.submitOnNext) return t('完成创建');
    return t(isEnvent.value ? '下一步' : '跳过');
  });

  const previewReportRef = ref();
  const getSmartActionOffsetTarget = () => document.querySelector('.create-strategy-page');
  const selectedValue = ref('');
  const riskLisks = ref<Array<riskItem>>([]);
  const editorContent = ref('');
  const reportInfo = ref({ // 报告信息
    enabled: false,
    config: {},
  });
  // 从 editData 或 select prop 中获取 expectedResultList (step1 中的 configs.select)
  // 优先使用 select prop（创建模式），否则使用 editData.configs.select（编辑模式）
  const eventInfoData = computed(() => {
    const data = props.select && props.select.length > 0
      ? props.select
      : (props.editData?.configs?.select || []);
    return data;
  });
  const eventData = computed(() => {
    if (!props.formData) {
      return [];
    }
    return [
      ...(props.formData.event_basic_field_configs || []),
      ...(props.formData.event_data_field_configs || []),
      ...(props.formData.event_evidence_field_configs || []),
    ];
  });
  const handleSwitcher = (value: boolean) => {
    isEnvent.value = value;
    if (!value) {
      isAutoGetReports.value = false;
      editorError.value = false;
    }
  };
  // 是否显示提示
  const isShowTips = ref(false);
  // 定期检查编辑器内容变化
  let contentCheckInterval: ReturnType<typeof setInterval> | null = null;

  const startContentCheck = () => {
    if (contentCheckInterval) return;
    contentCheckInterval = setInterval(() => {
      if (aiEditorRef.value) {
        try {
          const content = aiEditorRef.value.getContentVal();
          editorContent.value = content || '';
        } catch {
          editorContent.value = '';
        }
      }
    }, 300);
  };
  // 检查编辑器是否有内容
  const hasEditorContent = ref(false);
  const editorError = ref(false);
  const handleHasContent = (hasContent: boolean) => {
    hasEditorContent.value = hasContent;
    hasAiAgentContent.value = !!aiEditorRef.value?.getAiLists?.().length;
    if (hasContent) {
      editorError.value = false;
    }
  };
  const isPreviewEnabled = computed(() => (
    hasEditorContent.value
    && selectedValue.value !== ''
    && (aiCapabilityEnabled || !hasAiAgentContent.value)
  ));

  // 构建报告配置
  const buildReportConfig = () => {
    const frontendContent = aiEditorRef.value.getQuillContent();
    const template = aiEditorRef?.value.getContentVal();

    // 处理 template：将 AI Agent 块替换为模板变量
    let templateContent = template;

    // 使用 DOMParser 解析 HTML
    const parser = new DOMParser();
    const doc = parser.parseFromString(`<div>${templateContent}</div>`, 'text/html');
    const container = doc.body.firstElementChild as HTMLElement;

    if (container) {
      // 先收集所有需要替换的节点信息（避免在遍历时修改 DOM 导致的问题）
      const aiAgentNodes: Array<{ node: HTMLElement; name: string }> = [];
      const nodes = container.querySelectorAll('.ql-ai-agent');

      nodes.forEach((node) => {
        const htmlNode = node as HTMLElement;
        const name = htmlNode.getAttribute('data-name') || '';
        if (name) {
          aiAgentNodes.push({ node: htmlNode, name });
        }
      });

      // 从后往前替换，避免索引问题
      for (let i = aiAgentNodes.length - 1; i >= 0; i--) {
        const { node, name } = aiAgentNodes[i];
        // 创建模板变量文本节点
        const templateVar = doc.createTextNode(`{{ ai.${name} }}`);
        // 替换整个节点（包括所有子元素）
        if (node.parentNode) {
          node.parentNode.replaceChild(templateVar, node);
        }
      }

      // 清理可能残留的 AI Agent 相关元素（以防万一）
      const selectors = ['.ai-agent-block', '.ai-agent-content', '.ai-agent-actions', '.ai-agent-label', '.ai-agent-prompt'];
      selectors.forEach((selector) => {
        const elements = container.querySelectorAll(selector);
        elements.forEach((element) => {
          if (element.parentNode) {
            element.parentNode.removeChild(element);
          }
        });
      });

      // 获取处理后的 HTML 内容（移除包装的 div）
      templateContent = container.innerHTML;
    }

    const aiVariables = aiEditorRef.value.getAiLists().map((item: aiVariables) => ({
      name: `ai.${item.name}`,
      prompt_template: item.prompt_template,
    }));
    return {
      frontend_template: frontendContent,
      template: templateContent,
      ai_variables: aiVariables,
    };
  };
  const previewTooltips = computed(() => {
    if (!aiCapabilityEnabled && hasAiAgentContent.value) {
      return t('AI功能已关闭，包含AI智能体的报告模板无法预览');
    }
    // 当编辑器有内容且选中了风险工单时，不显示提示
    if (hasEditorContent.value && selectedValue.value !== '') {
      return '';
    }

    // 当编辑器有内容但是没有选中风险工单时，提示 请选择审计风险工单
    if (hasEditorContent.value && selectedValue.value === '') {
      return t('请选择审计风险工单');
    }

    // 当编辑器没有内容但是选中了风险工单时，提示 请填写报告内容
    if (!hasEditorContent.value && selectedValue.value !== '') {
      return t('请填写报告内容');
    }

    // 当编辑器没有内容且没有选中风险工单时，提示 请填写报告内容并选择审计风险工单
    return t('请填写报告内容并选择审计风险工单');
  });


  const stopContentCheck = () => {
    if (contentCheckInterval) {
      clearInterval(contentCheckInterval);
      contentCheckInterval = null;
    }
  };

  // 当编辑器引用可用时开始检查
  nextTick(() => {
    if (aiEditorRef.value) {
      startContentCheck();
    }
  });

  const handlePrevious = () => {
    if (isEnvent.value) {
      if (aiEditorRef.value && !aiEditorRef.value.hasContent()) {
        editorError.value = true;
        return;
      }
      reportInfo.value.enabled = true;
      reportInfo.value.config = buildReportConfig();
    } else {
      reportInfo.value.enabled = false;
      reportInfo.value.config = buildReportConfig();
    }

    emits('previousStep', 3, {
      report_enabled: reportInfo.value.enabled,
      report_config: reportInfo.value.config,
      report_auto_render: isAutoGetReports.value,
    });
  };
  const handleNext = () => {
    if (isEnvent.value) {
      if (aiEditorRef.value && !aiEditorRef.value.hasContent()) {
        editorError.value = true;
        return;
      }
      reportInfo.value.enabled = true;
      reportInfo.value.config = buildReportConfig();
    } else {
      reportInfo.value.enabled = false;
      reportInfo.value.config = buildReportConfig();
    }

    const stepParams = {
      report_enabled: reportInfo.value.enabled,
      report_config: reportInfo.value.config,
      report_auto_render: isAutoGetReports.value,
    };

    if (props.submitOnNext) {
      emits('saveCurrentStep', stepParams);
      return;
    }
    emits('nextStep', 5, stepParams);
  };

  const buildReportStepParams = () => {
    if (isEnvent.value) {
      reportInfo.value.enabled = true;
      reportInfo.value.config = buildReportConfig();
    } else {
      reportInfo.value.enabled = false;
      reportInfo.value.config = buildReportConfig();
    }
    return {
      report_enabled: reportInfo.value.enabled,
      report_config: reportInfo.value.config,
      report_auto_render: isAutoGetReports.value,
    };
  };

  const handleSaveDraft = () => {
    emits('saveDraft', buildReportStepParams());
  };

  // 提交（编辑态）：效果与「其他配置」的提交一致
  // const handleSaveCurrentStep = () => {
  //   if (isEnvent.value && aiEditorRef.value && !aiEditorRef.value.hasContent()) {
  //     editorError.value = true;
  //     return;
  //   }
  //   if (isEnvent.value) {
  //     reportInfo.value.enabled = true;
  //     reportInfo.value.config = buildReportConfig();
  //   } else {
  //     reportInfo.value.enabled = false;
  //     reportInfo.value.config = buildReportConfig();
  //   }
  //   emits('saveCurrentStep', {
  //     report_enabled: reportInfo.value.enabled,
  //     report_config: reportInfo.value.config,
  //     report_auto_render: isAutoGetReports.value,
  //   });
  // };

  const handleCancel = () => {
    router.push({
      name: strategyRoutes.list,
    });
  };

  const handlePreview = () => {
    if (!isPreviewEnabled.value) return;
    showPreview.value = true;
    nextTick(() => {
      previewReportRef.value?.setContent({
        risk_id: selectedValue.value,
        report_config: buildReportConfig(),
      });
    });
  };
  // 获取风险简要列表
  const {
    run: fetchRisksBriefList,
  } = useRequest(StrategyManageService.fetchRisksBrief, {
    defaultValue: [],
    onSuccess(data) {
      // 如果返回的数据包含 results 字段，则使用 results，否则直接使用 data
      riskLisks.value = data?.results || data || [];
      isShowTips.value = !(riskLisks.value.length > 0);
    },
  });


  onMounted(() => {
    if (isEditMode || isCloneMode) {
      isEnvent.value = props.editData.report_enabled;
      isAutoGetReports.value = props.editData.report_auto_render;
      const strategyId = route.params.id;
      // 默认当前时间往前6个月（6个月前到现在）
      const now = dayjs();
      const sixMonthsAgo = dayjs().subtract(6, 'month');
      const params = {
        strategy_id: String(strategyId),
        start_time: formatDate(sixMonthsAgo.valueOf()),
        end_time: formatDate(now.valueOf()),
      };
      fetchRisksBriefList(params);
      if (props.editData.report_config?.frontend_template) {
        // 使用 nextTick 确保编辑器已经准备好
        nextTick(() => {
          if (aiEditorRef.value) {
            aiEditorRef.value.setQuillContent(props.editData.report_config.frontend_template);
          }
        });
      }
    }
  });

  onBeforeUnmount(() => {
    stopContentCheck();
  });

</script>

<style lang="postcss" scoped>
.create-strategy-page {
  .event-tips {
    display: flex;
    align-items: center;
    height: 32px;
    background: var(--bk-theme-select-banner-bg);
    border: 1px solid var(--bk-theme-color-brand-4);
    border-radius: var(--bk-theme-tag-radius);

    .info-fill-icon {
      margin-left: var(--bk-theme-space-8);
      font-size: 14px;
      color: var(--bk-theme-color-brand-2);
    }

  }

  .event-box {
    height: auto;
    margin-top: var(--bk-theme-space-16);

    .event-title {
      display: flex;
      height: auto;padding: var(--bk-theme-space-12) var(--bk-theme-space-24) var(--bk-theme-space-16);
      font-size: var(--bk-theme-font-size-base);
      font-weight: var(--bk-theme-font-weight-bold);
      line-height: var(--bk-theme-line-height-base);
      letter-spacing: 0;
      color: var(--bk-theme-text-strong);
      border-bottom: 1px solid var(--bk-theme-border-weak);
      align-items: center;

      .event-title-text {
        margin-right: var(--bk-theme-space-12);
      }

      .event-switcher {
        margin-right: var(--bk-theme-space-12);
      }

      .event-title-desc {
        display: flex;
        align-items: center;
        flex: 1;

        .info-fill-dec {
          margin-left: var(--bk-theme-space-4);
          font-size: 12px;
          font-weight: var(--bk-theme-font-weight-regular);
          line-height: 20px;
          letter-spacing: 0;
          color: var(--bk-theme-text-default);
        }
      }
    }

    .is-auto-reports {
      padding: var(--bk-theme-space-16) var(--bk-theme-space-24) 0;

      .auto-reports-content {
        display: flex;
        align-items: flex-start;
        font-size: 12px;
        line-height: 20px;
        letter-spacing: 0;
        color: var(--bk-theme-text-default);

        :deep(.bk-checkbox) {
          font-size: var(--bk-theme-font-size-sm);
        }

        .auto-reports-desc {
          display: flex;
          align-items: center;
          margin-left: var(--bk-theme-space-16);
          flex: 1;
        }
      }
    }

    .event-editor {
      padding: var(--bk-theme-space-24);

      .event-editor-title {
        font-size: 12px;
        font-weight: var(--bk-theme-font-weight-regular);
        line-height: 20px;
        letter-spacing: 0;
        color: var(--bk-theme-text-default);
      }
    }

    .editor-box {
      margin-top: var(--bk-theme-space-8);
    }

    .editor-box-error {
      :deep(.rich-text-editor-container) {
        border-color: var(--bk-theme-color-danger-2);
      }
    }

    .editor-error-text {
      margin-top: var(--bk-theme-space-6);
      font-size: 12px;
      color: var(--bk-theme-color-danger-2);
    }

    .risks-select {padding: 0 var(--bk-theme-space-16) var(--bk-theme-space-16);

      .risks-select-content {
        display: flex;
        align-items: center;

        .risks-bk-select {
          width: 520px;
        }

        .risks-select-desc {
          display: flex;
          align-items: center;
          margin-left: var(--bk-theme-space-8);
          flex: 1;
        }
      }
    }
  }

  .info-fill {
    font-size: 14px;
    color: var(--bk-theme-border-strong);
  }

  .select-tip-text {
    font-size: 12px;
    letter-spacing: 0;
    color: var(--bk-theme-text-default);
  }

  .action-button {
    margin-top: var(--bk-theme-space-16);
  }
}

.title-fill-icon {
  margin-left: 0;
  font-size: 14px;
  color: var(--bk-theme-text-weak);
}

.info-fill-text {
  margin-left: var(--bk-theme-space-4);
  font-size: 12px;
  letter-spacing: 0;
  color: var(--bk-theme-text-default);
}
</style>

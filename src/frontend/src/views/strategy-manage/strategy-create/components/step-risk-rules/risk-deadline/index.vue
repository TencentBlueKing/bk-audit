<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<!--
  risk-deadline：风险处理时限配置块（设计稿 116:29089 / 116:29301 / 59:4439）
  默认只展示勾选框与 hover tips；勾选后展开时限、催单、升级表单与底部通知预览。
-->
<template>
  <div class="risk-deadline">
    <!-- 启用时限标题行：未勾选也支持 hover tips -->
    <div class="deadline-enable-row">
      <bk-checkbox
        :model-value="modelValue.deadlineEnabled"
        @change="(value: boolean) => update('deadlineEnabled', value)">
        <span class="deadline-enable-label">{{ t('风险处理时限') }}</span>
      </bk-checkbox>
      <audit-icon
        v-bk-tooltips="{
          content: enableTips,
          placement: 'top-start',
          extCls: 'deadline-tips',
        }"
        class="deadline-tip-icon"
        type="tishi" />
    </div>

    <!-- 勾选后展开的配置块 -->
    <div
      v-if="modelValue.deadlineEnabled"
      ref="deadlinePanelRef"
      class="deadline-panel">
      <div class="deadline-alert">
        <audit-icon
          class="deadline-alert-icon"
          type="tishi" />
        <span class="deadline-alert-text">{{ alertText }}</span>
      </div>

      <div class="deadline-line">
        <span class="deadline-text">{{ t('完成时限为') }}</span>
        <div
          class="deadline-number-field"
          :class="{ 'is-error': invalidNumberField === 'deadlineValue' }">
          <variable-number-input
            :groups="variableGroups"
            :model-value="modelValue.deadlineValue"
            :popover-width="popoverWidth"
            @update:model-value="update('deadlineValue', $event)" />
          <span
            v-if="invalidNumberField === 'deadlineValue'"
            class="deadline-field-error"
            role="alert">
            {{ t('请输入大于 0 的整数，或引用事件字段') }}
          </span>
        </div>
        <bk-select
          class="deadline-unit-select"
          :clearable="false"
          :model-value="modelValue.deadlineUnit"
          @change="(value: string) => update('deadlineUnit', value)">
          <bk-option
            v-for="unit in timeUnits"
            :id="unit.value"
            :key="unit.value"
            :name="unit.label" />
        </bk-select>
      </div>

      <div class="deadline-line">
        <span class="deadline-text">{{ t('超时催单为每') }}</span>
        <div
          class="deadline-number-field"
          :class="{ 'is-error': invalidNumberField === 'remindInterval' }">
          <variable-number-input
            :groups="variableGroups"
            :model-value="modelValue.remindInterval"
            :popover-width="popoverWidth"
            @update:model-value="update('remindInterval', $event)" />
          <span
            v-if="invalidNumberField === 'remindInterval'"
            class="deadline-field-error"
            role="alert">
            {{ t('请输入大于 0 的整数，或引用事件字段') }}
          </span>
        </div>
        <bk-select
          class="deadline-unit-select"
          :clearable="false"
          :model-value="modelValue.remindUnit"
          @change="(value: string) => update('remindUnit', value)">
          <bk-option
            v-for="unit in timeUnits"
            :id="unit.value"
            :key="unit.value"
            :name="unit.label" />
        </bk-select>
        <template v-if="!modelValue.remindUnlimited">
          <span class="deadline-text">{{ t('提醒一次，最多提醒') }}</span>
          <div
            class="deadline-number-field"
            :class="{ 'is-error': invalidNumberField === 'remindCount' }">
            <variable-number-input
              :groups="variableGroups"
              :model-value="modelValue.remindCount"
              :popover-width="popoverWidth"
              @update:model-value="update('remindCount', $event)" />
            <span
              v-if="invalidNumberField === 'remindCount'"
              class="deadline-field-error"
              role="alert">
              {{ t('请输入大于 0 的整数，或引用事件字段') }}
            </span>
          </div>
          <span class="deadline-text">{{ t('次。更改为') }}</span>
          <button
            class="deadline-link"
            type="button"
            @click="update('remindUnlimited', true)">
            {{ t('不限次数') }}
          </button>
        </template>
        <template v-else>
          <span class="deadline-text">{{ t('提醒一次，不限提醒次数。更改为') }}</span>
          <button
            class="deadline-link"
            type="button"
            @click="update('remindUnlimited', false)">
            {{ t('指定次数') }}
          </button>
        </template>
      </div>

      <div class="deadline-divider" />

      <!-- 风险升级通知：与时限一致，勾选后展开表单 -->
      <div class="deadline-upgrade">
        <div class="deadline-enable-row">
          <bk-checkbox
            :model-value="modelValue.upgradeEnabled"
            @change="(value: boolean) => update('upgradeEnabled', value)">
            <span class="deadline-enable-label">{{ t('风险升级通知') }}</span>
          </bk-checkbox>
          <audit-icon
            v-bk-tooltips="{
              content: upgradeTips,
              placement: 'top-start',
              extCls: 'deadline-tips',
            }"
            class="deadline-tip-icon"
            type="tishi" />
        </div>

        <div
          v-if="modelValue.upgradeEnabled"
          class="deadline-line deadline-upgrade-line">
          <span class="deadline-text">{{ t('超过处理时限') }}</span>
          <div
            class="deadline-number-field"
            :class="{ 'is-error': invalidNumberField === 'upgradeDelay' }">
            <variable-number-input
              :groups="variableGroups"
              :model-value="modelValue.upgradeDelay"
              :popover-width="popoverWidth"
              @update:model-value="update('upgradeDelay', $event)" />
            <span
              v-if="invalidNumberField === 'upgradeDelay'"
              class="deadline-field-error"
              role="alert">
              {{ t('请输入大于 0 的整数，或引用事件字段') }}
            </span>
          </div>
          <bk-select
            class="deadline-unit-select"
            :clearable="false"
            :model-value="modelValue.upgradeUnit"
            @change="(value: string) => update('upgradeUnit', value)">
            <bk-option
              v-for="unit in timeUnits"
              :id="unit.value"
              :key="unit.value"
              :name="unit.label" />
          </bk-select>
          <span class="deadline-text">{{ t('后，通知') }}</span>
          <div
            ref="upgradeGroupRef"
            class="deadline-group-select"
            :class="{ 'is-error': upgradeGroupError }"
            data-testid="deadline-upgrade-group">
            <notice-group-select
              :check-result-map="checkResultMap"
              :disabled="groupDisabled"
              :group-list="groupList"
              :loading="loading"
              :model-value="modelValue.upgradeGroupIds"
              :multiple="false"
              :scene-id="sceneId"
              @refresh="emits('refresh')"
              @update:model-value="update('upgradeGroupIds', $event)" />
            <span
              v-if="upgradeGroupError"
              class="deadline-group-error"
              role="alert">
              {{ t('升级用户组不能为空') }}
            </span>
          </div>
        </div>
      </div>

      <!-- 底部浅蓝色通知预览条：上方表单值的实时转化文案 -->
      <div class="deadline-preview">
        <span class="deadline-preview-label">{{ t('通知预览：') }}</span>
        <template
          v-for="(part, index) in previewParts"
          :key="index">
          <strong
            v-if="part.emphasis"
            class="deadline-preview-value">{{ part.text }}</strong>
          <span
            v-else
            class="deadline-preview-text">{{ part.text }}</span>
        </template>
      </div>
    </div>

    <div class="deadline-template-row">
      <span class="deadline-template-text">{{ t(templateRowText) }}</span>
      <button
        class="deadline-link deadline-template-action"
        type="button"
        @click="openTemplate">
        {{ t(isCustom ? '查看' : '查看通知模版') }}
      </button>
    </div>

    <audit-sideslider
      v-model:isShow="templateVisible"
      :before-close="confirmTemplateLeave"
      ext-cls="notice-template-sideslider"
      :show-footer="false"
      show-header-slot
      title=""
      :width="960">
      <template #header>
        <div class="deadline-template-header">
          <div class="deadline-template-heading">
            <span class="deadline-template-title">{{ t(drawerTitle) }}</span>
            <span class="deadline-template-divider" />
            <span class="deadline-template-subtitle">{{ t(isCustom ? '已自定义' : '平台默认模板') }}</span>
          </div>
          <bk-button
            v-if="templateMode === 'preview'"
            theme="primary"
            @click="templateMode = 'edit'">
            {{ t('编辑') }}
          </bk-button>
        </div>
      </template>
      <div class="deadline-template-preview">
        <notification-template
          v-if="templateVisible"
          ref="templateRef"
          :builtin-templates="platformTemplates"
          channel-tabs
          :cite-basic-event-fields="citeBasicEventFields"
          :cite-other-event-fields="citeOtherEventFields"
          :cite-risk-fields="citeRiskFields"
          :event-fields="eventFields"
          :mode="templateMode"
          :model-value="currentTemplates"
          notice-type="risk_handle"
          :preview-ready="templatesReady"
          :scene-id="citeSceneId || sceneId"
          :show-restore-default="platformTemplatesLoaded"
          :strategy-id="strategyId"
          @request-preview="templateMode = 'preview'"
          @update:dirty="templateDirty = $event"
          @update:model-value="saveTemplates" />
      </div>
    </audit-sideslider>
  </div>
</template>
<script setup lang="ts">
  import { computed, nextTick, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import NotificationService from '@service/notification';

  import {
    cloneTemplates,
    createBuiltinTemplates,
    noticeChannels,
    type NoticeTemplateMap,
  } from '@/components/notification-template/catalog';
  import { templatesFromApi } from '@/components/notification-template/protocol-map';
  import type { NoticeCiteField } from '@/components/notification-template/cite-fields';
  import NotificationTemplate from '@/components/notification-template/index.vue';

  import NoticeGroupSelect from '../../step3/components/notice-group-select.vue';
  import type { VariableGroup } from '../../step-bksec/variable-groups';
  import { findInvalidDeadlineNumber } from '../../../utils/deadline-protocol';
  import { isCustomTemplate, type TemplateMode } from './validate-template';
  import VariableNumberInput from './variable-number-input.vue';

  interface DeadlineValue {
    deadlineEnabled: boolean;
    deadlineValue: string | number;
    deadlineUnit: string;
    remindInterval: string | number;
    remindUnit: string;
    remindCount: string | number;
    remindUnlimited: boolean;
    upgradeEnabled: boolean;
    upgradeDelay: string | number;
    upgradeUnit: string;
    upgradeGroupIds: Array<string | number>;
    templateMode?: TemplateMode;
    noticeTemplates?: NoticeTemplateMap;
  }

  interface Props {
    modelValue: DeadlineValue;
    variableGroups: VariableGroup[];
    groupList?: Array<{ id: string | number; name: string }>;
    checkResultMap?: Record<string, boolean>;
    loading?: boolean;
    upgradeGroupName?: string;
    sceneId?: string | number | '';
    citeSceneId?: string | number | '';
    /** 分派场景未选时禁用升级通知组 */
    groupDisabled?: boolean;
    /** 字段引用面板宽度，字段名与表达式同一行 */
    popoverWidth?: number | string;
    citeRiskFields?: NoticeCiteField[];
    citeBasicEventFields?: NoticeCiteField[];
    citeOtherEventFields?: NoticeCiteField[];
    strategyId?: string | number;
    eventFields?: string[];
  }

  interface Emits {
    (e: 'update:modelValue', value: DeadlineValue): void;
    (e: 'refresh'): void;
  }

  interface PreviewPart {
    text: string;
    emphasis?: boolean;
  }

  const props = withDefaults(defineProps<Props>(), {
    groupList: () => [],
    checkResultMap: () => ({}),
    loading: false,
    upgradeGroupName: '',
    sceneId: '',
    citeSceneId: '',
    groupDisabled: false,
    popoverWidth: 640,
    citeRiskFields: () => [],
    citeBasicEventFields: () => [],
    citeOtherEventFields: () => [],
    strategyId: '',
    eventFields: () => [],
  });
  const emits = defineEmits<Emits>();
  const { t } = useI18n();

  const templateVisible = ref(false);
  const templateMode = ref<'preview' | 'edit'>('preview');
  const templateDirty = ref(false);
  const templateRef = ref<{
    confirmIfDirty: () => Promise<boolean>;
    isDirty: () => boolean;
    revert: () => void;
  } | null>(null);
  const platformTemplates = ref(createBuiltinTemplates());
  const templatesReady = ref(false);
  const platformTemplatesLoaded = ref(false);
  onMounted(async () => {
    try {
      const list = await NotificationService.fetchTemplates();
      platformTemplates.value = templatesFromApi(list);
      platformTemplatesLoaded.value = true;
    } catch {
      platformTemplates.value = createBuiltinTemplates();
    } finally {
      templatesReady.value = true;
    }
  });
  const isCustom = computed(() => isCustomTemplate(props.modelValue.templateMode));
  const templateRowText = computed(() => (
    isCustom.value
      ? '通知模板【已自定义】仅用于当前规则'
      : '通知模板【平台默认模版】由平台管理员维护'
  ));
  const drawerTitle = computed(() => {
    if (templateMode.value === 'preview') return '查看通知模板';
    return isCustom.value ? '自定义通知模板' : '编辑通知模板';
  });
  const currentTemplates = computed(() => (
    isCustom.value && props.modelValue.noticeTemplates
      ? props.modelValue.noticeTemplates
      : platformTemplates.value
  ));

  const alertText = computed(() => t(
    '{x} 以下数值支持输入正整数，或点击输入框内的 {x} 引用事件字段；运行时字段为空、非数字或非正整数时，将使用默认值。',
    { x: '{x}' },
  ));
  const enableTips = computed(() => t('勾选后，风险进入待处理状态时开始计时；待确认阶段不计时，转单不重新计时，关单或标记误报后停止计时。'));
  const upgradeTips = computed(() => t('这里的时间从超过处理时限起算，到点后通知所选用户组。只升一级，通知对象和渠道沿用该用户组。'));

  const timeUnits = computed(() => [
    { label: t('天'), value: 'day' },
    { label: t('小时'), value: 'hour' },
  ]);

  const FALLBACK = { deadlineValue: 7, remindInterval: 1, remindCount: 7, upgradeDelay: 14 };

  const unitWord = (unit: string) => (unit === 'hour' ? t('小时') : t('天'));

  // 表达式（含 {{ }}）原样展示；非法或空值回落到默认值，与运行时口径一致。
  const displayToken = (value: string | number, fallback: number) => {
    const raw = String(value ?? '').trim();
    if (raw.includes('{{')) return raw;
    const num = Number(raw);
    return Number.isInteger(num) && num > 0 ? String(num) : String(fallback);
  };

  const EMPHASIS_START = '\u0001';
  const EMPHASIS_END = '\u0002';
  // 用占位符标记需要加粗的数值，最后再拆回 segments 渲染。
  const mark = (text: string) => `${EMPHASIS_START}${text}${EMPHASIS_END}`;

  const previewParts = computed<PreviewPart[]>(() => {
    const deadlineText = displayToken(props.modelValue.deadlineValue, FALLBACK.deadlineValue);
    const remindText = displayToken(props.modelValue.remindInterval, FALLBACK.remindInterval);
    const remindSchedule = props.modelValue.remindUnit === 'hour'
      ? t('，按小时间隔发送')
      : t('，每天上午 10 点发送');
    const remindTail = props.modelValue.remindUnlimited
      ? t('，不限次数。')
      : t('，最多 {count} 次。', {
        count: mark(displayToken(props.modelValue.remindCount, FALLBACK.remindCount)),
      });

    let sentence = t(
      '风险单在 {deadline} {deadlineUnit}后超过处理时限。超过处理时限 {remind} {remindUnit}后开始催单{remindSchedule}{remindTail}',
      {
        deadline: mark(deadlineText),
        deadlineUnit: unitWord(props.modelValue.deadlineUnit),
        remind: mark(remindText),
        remindUnit: unitWord(props.modelValue.remindUnit),
        remindSchedule,
        remindTail,
      },
    );

    if (props.modelValue.upgradeEnabled) {
      sentence += t('超过处理时限 {delay} {delayUnit}后开始升级，工作日上午 10 点通知「{group}」。', {
        delay: mark(displayToken(props.modelValue.upgradeDelay, FALLBACK.upgradeDelay)),
        delayUnit: unitWord(props.modelValue.upgradeUnit),
        group: mark(props.upgradeGroupName || t('风险升级用户组')),
      });
    }

    return sentence
      .split(new RegExp(`${EMPHASIS_START}([^${EMPHASIS_END}]*)${EMPHASIS_END}`))
      .filter(segment => segment !== '')
      .map((segment, index) => (index % 2 === 1
        ? { text: segment, emphasis: true }
        : { text: segment }));
  });

  const update = <K extends keyof DeadlineValue>(key: K, value: DeadlineValue[K]) => {
    emits('update:modelValue', { ...props.modelValue, [key]: value });
  };

  const syncTemplateLeaveFlag = () => {
    if (!templateVisible.value) {
      return;
    }
    window.changeConfirm = templateDirty.value ? true : 'popover';
  };

  watch([templateVisible, templateDirty], syncTemplateLeaveFlag, { flush: 'post' });

  const confirmTemplateLeave = async () => {
    if (!templateDirty.value) {
      return true;
    }
    const editor = templateRef.value;
    if (!editor) {
      return false;
    }
    const allowed = await editor.confirmIfDirty();
    if (allowed) {
      editor.revert();
      templateDirty.value = false;
    }
    return allowed;
  };

  const confirmIfTemplateDirty = async () => {
    if (!templateVisible.value || !templateDirty.value) {
      return true;
    }
    const allowed = await confirmTemplateLeave();
    if (allowed) {
      templateVisible.value = false;
    }
    return allowed;
  };

  const openTemplate = () => {
    templateMode.value = 'preview';
    templateDirty.value = false;
    templateVisible.value = true;
  };

  const isSameAsPlatform = (templates: NoticeTemplateMap) => (
    platformTemplatesLoaded.value && noticeChannels.every(({ id }) => {
      const current = templates.risk_handle[id];
      const platform = platformTemplates.value.risk_handle[id];
      return current.subject === platform.subject && current.body === platform.body;
    })
  );

  // 全部通知方式与平台一致时存为 default，规则才会继续跟随平台模板更新
  const saveTemplates = (templates: NoticeTemplateMap) => {
    const isDefault = isSameAsPlatform(templates);
    emits('update:modelValue', {
      ...props.modelValue,
      templateMode: isDefault ? 'default' : 'custom',
      noticeTemplates: isDefault ? undefined : cloneTemplates(templates),
    });
  };

  const upgradeGroupRef = ref<HTMLElement | null>(null);
  const upgradeGroupError = ref(false);
  const isUpgradeGroupMissing = computed(() => {
    const { deadlineEnabled, upgradeEnabled, upgradeGroupIds } = props.modelValue;
    if (!deadlineEnabled || !upgradeEnabled) return false;
    return !(upgradeGroupIds || []).some(id => id !== '' && id !== null && id !== undefined);
  });
  watch(isUpgradeGroupMissing, (missing) => {
    if (!missing) {
      upgradeGroupError.value = false;
    }
  });
  const validateUpgradeGroup = () => {
    upgradeGroupError.value = isUpgradeGroupMissing.value;
    if (upgradeGroupError.value) {
      nextTick(() => upgradeGroupRef.value?.scrollIntoView({ block: 'center', behavior: 'smooth' }));
    }
    return !upgradeGroupError.value;
  };

  const deadlinePanelRef = ref<HTMLElement | null>(null);
  const invalidNumberField = ref('');
  const validateDeadlineNumbers = () => {
    invalidNumberField.value = findInvalidDeadlineNumber(props.modelValue);
    if (invalidNumberField.value) {
      nextTick(() => {
        deadlinePanelRef.value?.querySelector('.deadline-number-field.is-error')
          ?.scrollIntoView({ block: 'center', behavior: 'smooth' });
      });
    }
    return !invalidNumberField.value;
  };
  watch(() => [
    props.modelValue.deadlineEnabled,
    props.modelValue.deadlineValue,
    props.modelValue.remindInterval,
    props.modelValue.remindCount,
    props.modelValue.remindUnlimited,
    props.modelValue.upgradeEnabled,
    props.modelValue.upgradeDelay,
  ], () => {
    if (invalidNumberField.value) {
      validateDeadlineNumbers();
    }
  });

  defineExpose({
    confirmIfTemplateDirty,
    validateUpgradeGroup,
    validateDeadlineNumbers,
  });
</script>
<style scoped lang="postcss">
.risk-deadline {
  display: flex;
  flex-direction: column;
  width: 100%;
  gap: var(--bk-theme-space-8);
}

.deadline-enable-row {
  display: flex;
  align-items: center;
  gap: var(--bk-theme-space-4);
  min-height: 20px;

  .deadline-enable-label {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .deadline-tip-icon {
    font-size: 14px;
    color: var(--bk-theme-text-weak);
    cursor: pointer;

    &:hover {
      color: var(--bk-theme-color-brand-1);
    }
  }
}

.deadline-panel {
  display: flex;
  width: 100%;
  max-width: 100%;
  padding: var(--bk-theme-space-16);
  overflow: visible;
  background: var(--bk-theme-surface-default);
  border-radius: var(--bk-theme-radius-8);
  box-sizing: border-box;
  flex-direction: column;
  gap: var(--bk-theme-space-24);
}

.deadline-alert {
  display: flex;
  align-items: flex-start;
  gap: var(--bk-theme-space-8);
  width: 100%;

  .deadline-alert-icon {
    margin-top: 2px;
    font-size: 14px;
    color: var(--bk-theme-color-brand-2);
    flex-shrink: 0;
  }

  .deadline-alert-text {
    min-width: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    flex: 1 1 auto;
  }
}

.deadline-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  width: 100%;
  gap: var(--bk-theme-space-8);

  .deadline-text {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    white-space: nowrap;
    flex: none;
  }

  .deadline-unit-select {
    width: 64px;
    flex: none;

    :deep(.bk-input--text) {
      font-size: var(--bk-theme-font-size-sm);
      color: var(--bk-theme-text-default);
    }
  }

  .deadline-group-select {
    position: relative;
    width: 280px;
    min-width: 0;
    flex: 0 0 280px;

    &.is-error :deep(.bk-input) {
      border-color: var(--bk-theme-color-danger-2);
    }
  }

  .deadline-number-field {
    position: relative;
    display: flex;
    flex: none;

    &.is-error :deep(.variable-number-input) {
      border-color: var(--bk-theme-color-danger-2);
    }
  }

  .deadline-field-error {
    position: absolute;
    top: 100%;
    left: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-color-danger-2);
    white-space: nowrap;
  }

  .deadline-group-error {
    position: absolute;
    top: 100%;
    left: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-color-danger-2);
    white-space: nowrap;
  }
}

.deadline-divider {
  width: 100%;
  height: 1px;
  background: var(--bk-theme-border-weak);
}

.deadline-upgrade {
  display: flex;
  flex-direction: column;
  width: 100%;
  gap: var(--bk-theme-space-8);
}

.deadline-link {
  padding: 0;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;
  background: transparent;
  border: none;
  flex: none;

  &:hover {
    color: var(--bk-theme-color-brand-1);
    text-decoration: underline;
  }
}

.deadline-template-action:hover {
  color: var(--bk-theme-color-brand-3);
  text-decoration: none;
}

.deadline-preview {
  display: block;
  width: 100%;
  min-height: 40px;
  padding: var(--bk-theme-space-8) var(--bk-theme-space-12);
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-default);
  background: var(--bk-theme-fill-info);
  border-radius: var(--bk-theme-radius-8);
  box-sizing: border-box;

  .deadline-preview-label,
  .deadline-preview-text,
  .deadline-preview-value {
    display: inline;
  }

  .deadline-preview-label,
  .deadline-preview-value {
    font-weight: var(--bk-theme-font-weight-bold);
  }

  .deadline-preview-value {
    color: var(--bk-theme-text-strong);
  }
}

.deadline-template-row {
  display: flex;
  align-items: center;
  gap: var(--bk-theme-space-8);

  .deadline-template-text {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-weak);
  }
}

.deadline-template-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding-right: var(--bk-theme-space-40);
}

.deadline-template-heading {
  display: flex;
  align-items: center;
  gap: var(--bk-theme-space-8);
  min-width: 0;
}

.deadline-template-title {
  font-size: var(--bk-theme-font-size-lg);
  line-height: var(--bk-theme-line-height-lg);
  color: var(--bk-theme-text-strong);
}

.deadline-template-divider {
  flex-shrink: 0;
  width: 1px;
  height: 12px;
  background: var(--bk-theme-border-strong);
}

.deadline-template-subtitle {
  font-size: var(--bk-theme-font-size-base);
  line-height: var(--bk-theme-line-height-base);
  color: var(--bk-theme-text-weak);
}

.deadline-template-preview {
  display: flex;
  flex: 1;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  background: var(--bk-theme-surface-default);
}
</style>
<style lang="postcss">
  .deadline-tips.bk-popper {
    max-width: 420px;
    word-break: break-all;
    white-space: normal;
  }

  .deadline-var-popover.bk-pop2-content {
    width: auto;
    max-width: none;
    padding: 0;
    overflow: visible;
  }

  .notice-template-sideslider .bk-modal-content {
    display: flex;
    flex-direction: column;
    height: calc(100vh - 52px);
  }

  .bk-sideslider.notice-template-sideslider .bk-modal-content > div {
    display: flex !important;
    flex-direction: column;
    height: 100%;
    min-height: 0;
  }

  .notice-template-sideslider .bk-sideslider-content,
  .notice-template-sideslider .audit-sideslider-content,
  .notice-template-sideslider .deadline-template-preview {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-height: 0;
    padding: 0;
    overflow: hidden;
    background: var(--bk-theme-surface-default);
  }
</style>

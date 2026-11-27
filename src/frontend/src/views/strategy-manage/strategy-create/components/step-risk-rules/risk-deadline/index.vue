<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<!-- risk-deadline：风险处理时限配置块（设计稿 116:29089 / 116:29301） -->
<template>
  <div class="risk-deadline">
    <!-- 启用时限标题行：未勾选也支持 hover tips -->
    <div class="deadline-enable-row">
      <bk-checkbox
        :model-value="modelValue.deadlineEnabled"
        @change="update('deadlineEnabled', $event)">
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

    <!-- 勾选后展开的嵌套配置块 -->
    <div
      v-if="modelValue.deadlineEnabled"
      class="deadline-panel">
      <!-- 说明 Alert -->
      <div class="deadline-alert">
        <audit-icon
          class="deadline-alert-icon"
          type="tishi" />
        <span class="deadline-alert-text">{{ t('{x} 以下数值支持输入正整数，或点击输入框内的 {x} 引用事件字段；运行时字段为空、非数字或非正整数时，将使用默认值。') }}</span>
      </div>

      <!-- 完成时限行 -->
      <div class="deadline-line">
        <span class="deadline-text">{{ t('完成时限为') }}</span>
        <div class="deadline-control">
          <input
            v-model="modelValue.deadlineValue"
            class="deadline-number-input"
            inputmode="numeric"
            type="text"
            @input="onNumberInput('deadlineValue')">
          <bk-popover
            :arrow="false"
            ext-cls="deadline-var-popover"
            placement="bottom-start"
            theme="light"
            trigger="click"
            width="350">
            <button
              class="deadline-var-btn"
              type="button">
              <audit-icon type="bianliang" />
            </button>
            <template #content>
              <variable-popover
                :groups="variableGroups"
                @insert="(text) => insertVariable('deadlineValue', text)" />
            </template>
          </bk-popover>
        </div>
        <bk-select
          v-model="modelValue.deadlineUnit"
          class="deadline-unit-select"
          :clearable="false">
          <bk-option
            v-for="unit in timeUnits"
            :id="unit.value"
            :key="unit.value"
            :name="unit.label" />
        </bk-select>
      </div>

      <!-- 超时催单行 -->
      <div class="deadline-line deadline-remind-line">
        <span class="deadline-text">{{ t('超时催单为每') }}</span>
        <div class="deadline-control">
          <input
            v-model="modelValue.remindInterval"
            class="deadline-number-input"
            inputmode="numeric"
            type="text"
            @input="onNumberInput('remindInterval')">
          <bk-popover
            :arrow="false"
            ext-cls="deadline-var-popover"
            placement="bottom-start"
            theme="light"
            trigger="click"
            width="350">
            <button
              class="deadline-var-btn"
              type="button">
              <audit-icon type="bianliang" />
            </button>
            <template #content>
              <variable-popover
                :groups="variableGroups"
                @insert="(text) => insertVariable('remindInterval', text)" />
            </template>
          </bk-popover>
        </div>
        <bk-select
          v-model="modelValue.remindUnit"
          class="deadline-unit-select"
          :clearable="false">
          <bk-option
            v-for="unit in timeUnits"
            :id="unit.value"
            :key="unit.value"
            :name="unit.label" />
        </bk-select>
        <template v-if="!modelValue.remindUnlimited">
          <span class="deadline-text">{{ t('提醒一次，最多提醒') }}</span>
          <div class="deadline-control">
            <input
              v-model="modelValue.remindCount"
              class="deadline-number-input"
              inputmode="numeric"
              type="text"
              @input="onNumberInput('remindCount')">
            <bk-popover
              :arrow="false"
              ext-cls="deadline-var-popover"
              placement="bottom-start"
              theme="light"
              trigger="click"
              width="350">
              <button
                class="deadline-var-btn"
                type="button">
                <audit-icon type="bianliang" />
              </button>
              <template #content>
                <variable-popover
                  :groups="variableGroups"
                  @insert="(text) => insertVariable('remindCount', text)" />
              </template>
            </bk-popover>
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

      <!-- 分割线 -->
      <div class="deadline-divider" />

      <!-- 风险升级通知：未勾选只留标题，勾选后 8px 下展开表单 -->
      <div class="deadline-upgrade">
        <div class="deadline-enable-row">
          <bk-checkbox
            :model-value="modelValue.upgradeEnabled"
            @change="update('upgradeEnabled', $event)">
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
          <div class="deadline-control">
            <input
              v-model="modelValue.upgradeDelay"
              class="deadline-number-input"
              inputmode="numeric"
              type="text"
              @input="onNumberInput('upgradeDelay')">
            <bk-popover
              :arrow="false"
              ext-cls="deadline-var-popover"
              placement="bottom-start"
              theme="light"
              trigger="click"
              width="350">
              <button
                class="deadline-var-btn"
                type="button">
                <audit-icon type="bianliang" />
              </button>
              <template #content>
                <variable-popover
                  :groups="variableGroups"
                  @insert="(text) => insertVariable('upgradeDelay', text)" />
              </template>
            </bk-popover>
          </div>
          <bk-select
            v-model="modelValue.upgradeUnit"
            class="deadline-unit-select"
            :clearable="false">
            <bk-option
              v-for="unit in timeUnits"
              :id="unit.value"
              :key="unit.value"
              :name="unit.label" />
          </bk-select>
          <span class="deadline-text">{{ t('后，通知') }}</span>
          <div class="deadline-group-select">
            <notice-group-select
              v-model="modelValue.upgradeGroupIds"
              :check-result-map="checkResultMap"
              :group-list="groupList"
              :loading="loading" />
          </div>
        </div>
      </div>

      <!-- 底部蓝色通知预览条：上方表单值的实时转化 -->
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
      <span class="deadline-template-text">{{ t('通知模板【平台默认模版】由平台管理员维护') }}</span>
      <button
        class="deadline-template-link"
        type="button"
        @click="openTemplate">
        {{ t('查看通知模版') }}
      </button>
    </div>

    <audit-sideslider
      v-model:isShow="templateVisible"
      ext-cls="notice-template-sideslider"
      :show-footer="false"
      show-header-slot
      title=""
      :width="960">
      <template #header>
        <div class="deadline-template-header">
          <div class="deadline-template-heading">
            <span class="deadline-template-title">{{ t(templateMode === 'edit' ? '编辑通知模板' : '查看通知模板') }}</span>
            <span class="deadline-template-divider" />
            <span class="deadline-template-subtitle">{{ t('平台默认模版') }}</span>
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
          channel-tabs
          :mode="templateMode"
          :model-value="builtinTemplates"
          notice-type="risk_handle"
          preview-empty
          @request-preview="templateMode = 'preview'"
          @update:model-value="builtinTemplates = $event" />
      </div>
    </audit-sideslider>
  </div>
</template>
<script setup lang="ts">
  import { computed, ref } from 'vue';
  import { useI18n } from 'vue-i18n';

  import NotificationTemplate from '@/components/notification-template/index.vue';
  import { createBuiltinTemplates } from '@/components/notification-template/catalog';

  import VariablePopover from '../../step-bksec/variable-popover.vue';
  import NoticeGroupSelect from '../../step3/components/notice-group-select.vue';
  import type { VariableGroup } from '../../step-bksec/variable-groups';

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
  }

  interface Props {
    modelValue: DeadlineValue;
    variableGroups: VariableGroup[];
    groupList?: Array<{ id: string | number; name: string }>;
    checkResultMap?: Record<string, boolean>;
    loading?: boolean;
    upgradeGroupName?: string;
  }

  interface Emits {
    (e: 'update:modelValue', value: DeadlineValue): void;
  }

  const props = withDefaults(defineProps<Props>(), {
    groupList: () => [],
    checkResultMap: () => ({}),
    loading: false,
    upgradeGroupName: '',
  });
  const emits = defineEmits<Emits>();
  const { t } = useI18n();
  const templateVisible = ref(false);
  const templateMode = ref<'preview' | 'edit'>('preview');
  const builtinTemplates = ref(createBuiltinTemplates());

  const openTemplate = () => {
    templateMode.value = 'preview';
    templateVisible.value = true;
  };

  const timeUnits = computed(() => [
    { label: t('天'), value: 'day' },
    { label: t('小时'), value: 'hour' },
  ]);

  const enableTips = computed(() => t('勾选后，风险进入待处理状态时开始计时；待确认阶段不计时，转单不重新计时，关单或标记误报后停止计时。'));
  const upgradeTips = computed(() => t('这里的时间从超过处理时限起算，到点后通知所选用户组。只升一级，通知对象和渠道沿用该用户组。'));

  const FALLBACK = { deadlineValue: 7, remindInterval: 1, remindCount: 7, upgradeDelay: 14 };

  interface PreviewPart {
    text: string;
    emphasis?: boolean;
  }

  const unitWord = (unit: string) => (unit === 'hour' ? t('小时') : t('天'));

  const displayToken = (value: string | number, fallback: number) => {
    const raw = String(value ?? '').trim();
    if (raw.includes('{{')) return raw;
    const num = Number(raw);
    return Number.isInteger(num) && num > 0 ? String(num) : String(fallback);
  };

  const previewParts = computed<PreviewPart[]>(() => {
    const deadlineText = displayToken(props.modelValue.deadlineValue, FALLBACK.deadlineValue);
    const remindText = displayToken(props.modelValue.remindInterval, FALLBACK.remindInterval);
    const deadlineUnit = unitWord(props.modelValue.deadlineUnit);
    const remindUnit = unitWord(props.modelValue.remindUnit);
    const remindSchedule = props.modelValue.remindUnit === 'hour'
      ? t('按小时间隔发送')
      : t('每天上午 10 点发送');
    const parts: PreviewPart[] = [
      { text: `${t('风险单在')} ` },
      { text: deadlineText, emphasis: true },
      { text: ` ${deadlineUnit}${t('后超过处理时限。超过处理时限')} ` },
      { text: remindText, emphasis: true },
      { text: ` ${remindUnit}${t('后开始催单，')}${remindSchedule}${t('，')}` },
    ];
    if (props.modelValue.remindUnlimited) {
      parts.push({ text: t('不限次数'), emphasis: true });
      parts.push({ text: t('。') });
    } else {
      parts.push({ text: `${t('最多')} ` });
      parts.push({
        text: displayToken(props.modelValue.remindCount, FALLBACK.remindCount),
        emphasis: true,
      });
      parts.push({ text: ` ${t('次。')}` });
    }
    if (props.modelValue.upgradeEnabled) {
      const groupName = props.upgradeGroupName || t('风险升级用户组');
      parts.push({ text: `${t('超过处理时限')} ` });
      parts.push({
        text: displayToken(props.modelValue.upgradeDelay, FALLBACK.upgradeDelay),
        emphasis: true,
      });
      parts.push({
        text: ` ${unitWord(props.modelValue.upgradeUnit)}${t('后开始升级，工作日上午 10 点通知')}`,
      });
      parts.push({ text: `「${groupName}」`, emphasis: true });
      parts.push({ text: t('。') });
    }
    return parts;
  });

  const update = (key: keyof DeadlineValue, value: unknown) => {
    emits('update:modelValue', { ...props.modelValue, [key]: value });
  };

  const onNumberInput = (key: 'deadlineValue' | 'remindInterval' | 'remindCount' | 'upgradeDelay') => {
    const raw = props.modelValue[key];
    const cleaned = String(raw ?? '').replace(/[^\d{}.\w\[\]"\s]/g, '');
    if (cleaned !== raw) {
      update(key, cleaned);
    }
  };

  const insertVariable = (key: 'deadlineValue' | 'remindInterval' | 'remindCount' | 'upgradeDelay', text: string) => {
    const current = String(props.modelValue[key] ?? '').trim();
    update(key, current ? `${current}${text}` : text);
  };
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
    }
  }

  .deadline-panel {
    display: flex;
    flex-direction: column;
    width: 100%;
    max-width: 100%;
    padding: var(--bk-theme-space-16) var(--bk-theme-space-16) var(--bk-theme-space-24);
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-radius-8);
    box-sizing: border-box;
    gap: var(--bk-theme-space-24);
    overflow: visible;
  }

  .deadline-alert {
    display: flex;
    align-items: flex-start;
    gap: var(--bk-theme-space-8);

    .deadline-alert-icon {
      margin-top: 2px;
      font-size: 16px;
      color: var(--bk-theme-color-brand-2);
      flex-shrink: 0;
    }

    .deadline-alert-text {
      font-size: var(--bk-theme-font-size-sm);
      line-height: var(--bk-theme-line-height-sm);
      color: var(--bk-theme-text-default);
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
    }

    .deadline-control {
      position: relative;
      display: flex;
      align-items: center;
      box-sizing: border-box;
      flex-shrink: 0;

      .deadline-number-input {
        box-sizing: border-box;
        width: 350px;
        height: 32px;
        padding: 0 30px 0 var(--bk-theme-space-8);
        font-size: var(--bk-theme-font-size-sm);
        line-height: var(--bk-theme-line-height-sm);
        color: var(--bk-theme-text-default);
        background: var(--bk-theme-surface-default);
        border: 1px solid var(--bk-theme-border-strong);
        border-radius: var(--bk-theme-control-radius);
        outline: none;

        &:focus {
          border-color: var(--bk-theme-color-brand-2);
        }
      }

      .deadline-var-btn {
        position: absolute;
        top: 0;
        right: 0;
        z-index: 1;
        display: flex;
        width: 30px;
        height: 32px;
        padding: 0;
        color: var(--bk-theme-text-weak);
        cursor: pointer;
        background: var(--bk-theme-surface-default);
        border: 1px solid var(--bk-theme-border-strong);
        border-radius: 0 var(--bk-theme-control-radius) var(--bk-theme-control-radius) 0;
        align-items: center;
        justify-content: center;

        :deep(.audit-icon) {
          font-size: 16px;
        }

        &:hover {
          color: var(--bk-theme-color-brand-2);
        }
      }

      &:focus-within {
        .deadline-number-input,
        .deadline-var-btn {
          border-color: var(--bk-theme-color-brand-2);
        }
      }
    }

    .deadline-unit-select {
      width: 64px;
      flex-shrink: 0;

      :deep(.bk-input--text) {
        font-size: var(--bk-theme-font-size-sm);
        color: var(--bk-theme-text-default);
      }
    }

    .deadline-group-select {
      width: 350px;
      min-width: 0;
      max-width: 350px;
      flex: 0 0 350px;
    }

    .deadline-link {
      padding: 0;
      font-size: var(--bk-theme-font-size-sm);
      line-height: var(--bk-theme-line-height-sm);
      color: var(--bk-theme-color-brand-2);
      cursor: pointer;
      background: transparent;
      border: none;

      &:hover {
        text-decoration: underline;
      }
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

  .deadline-preview {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    width: 100%;
    min-height: 40px;
    padding: 0 var(--bk-theme-space-12);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    background: var(--bk-theme-fill-info);
    border-radius: var(--bk-theme-radius-8);
    box-sizing: border-box;
    row-gap: 0;

    .deadline-preview-label {
      font-weight: var(--bk-theme-font-weight-bold);
    }

    .deadline-preview-value {
      font-weight: var(--bk-theme-font-weight-bold);
      color: var(--bk-theme-text-default);
    }
  }

  .deadline-template-row {
    display: flex;
    align-items: center;
    margin-top: var(--bk-theme-space-16);
    gap: var(--bk-theme-space-8);

    .deadline-template-text {
      font-size: var(--bk-theme-font-size-sm);
      line-height: var(--bk-theme-line-height-sm);
      color: var(--bk-theme-text-default);
    }

    .deadline-template-link {
      padding: 0;
      font-size: var(--bk-theme-font-size-sm);
      line-height: var(--bk-theme-line-height-sm);
      color: var(--bk-theme-color-brand-2);
      cursor: pointer;
      background: transparent;
      border: none;

      &:hover {
        text-decoration: underline;
      }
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
    width: 350px;
    max-width: 350px;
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
  }

  .notice-template-sideslider .bk-sideslider-content,
  .notice-template-sideslider .audit-sideslider-content,
  .notice-template-sideslider .deadline-template-preview {
    padding: 0;
    overflow: hidden;
    background: var(--bk-theme-surface-default);
  }
</style>

<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<!--
  variable-number-input：数字输入 + 变量引用按钮组合（风险处理时限内多处复用）。
  带引用变量的输入框宽 180、高 32，变量按钮 28 内嵌在右侧。
  引用面板宽度由 popoverWidth 配置，字段名与表达式同一行。
-->
<template>
  <div class="variable-number-input">
    <input
      class="variable-number-input-field"
      inputmode="numeric"
      :value="modelValue"
      @input="handleInput">
    <bk-popover
      :arrow="false"
      class="variable-number-input-popover"
      ext-cls="deadline-var-popover"
      placement="bottom-start"
      theme="light"
      trigger="click"
      :width="popoverWidth">
      <button
        class="variable-number-input-btn"
        type="button">
        <audit-icon type="bianliang" />
      </button>
      <template #content>
        <variable-popover
          :groups="groups"
          single-line
          :width="popoverWidth"
          @insert="handleInsert" />
      </template>
    </bk-popover>
  </div>
</template>
<script setup lang="ts">
  import VariablePopover from '../../step-bksec/variable-popover.vue';
  import type { VariableGroup } from '../../step-bksec/variable-groups';

  interface Props {
    modelValue: string | number;
    groups: VariableGroup[];
    /** 字段引用面板宽度 */
    popoverWidth?: number | string;
  }
  interface Emits {
    (e: 'update:modelValue', value: string): void;
  }

  const props = withDefaults(defineProps<Props>(), {
    popoverWidth: 640,
  });
  const emits = defineEmits<Emits>();

  // 只允许正整数与事件字段表达式字符，其余字符不落库。
  const handleInput = (event: Event) => {
    const target = event.target as HTMLInputElement;
    const cleaned = String(target.value ?? '').replace(/[^\d{}.\w[\]"\s]/g, '');
    if (cleaned !== target.value) {
      target.value = cleaned;
    }
    emits('update:modelValue', cleaned);
  };

  const handleInsert = (text: string) => {
    const current = String(props.modelValue ?? '').trim();
    emits('update:modelValue', current ? `${current}${text}` : text);
  };
</script>
<style scoped lang="postcss">
  .variable-number-input {
    display: flex;
    width: 180px;
    height: 32px;
    box-sizing: border-box;
    align-items: stretch;
    flex: none;
    overflow: hidden;
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-border-strong);
    border-radius: var(--bk-theme-control-radius);

    &:focus-within {
      border-color: var(--bk-theme-color-brand-2);

      .variable-number-input-btn {
        border-left-color: var(--bk-theme-color-brand-2);
      }
    }

    .variable-number-input-field {
      width: 0;
      height: auto;
      align-self: stretch;
      padding: 0 8px;
      font-size: var(--bk-theme-font-size-sm);
      line-height: var(--bk-theme-line-height-sm);
      color: var(--bk-theme-text-default);
      background: transparent;
      border: 0;
      border-radius: 0;
      outline: none;
      box-sizing: border-box;
      flex: 1 1 auto;
      min-width: 0;
    }

    .variable-number-input-popover {
      display: flex;
      flex: none;
      align-self: stretch;
    }

    .variable-number-input-btn {
      display: flex;
      width: 28px;
      height: auto;
      align-self: stretch;
      padding: 0;
      color: var(--bk-theme-text-weak);
      cursor: pointer;
      background: transparent;
      border: 0;
      border-left: 1px solid var(--bk-theme-border-strong);
      border-radius: 0;
      box-sizing: border-box;
      align-items: center;
      justify-content: center;

      :deep(.audit-icon) {
        font-size: 16px;
      }

      &:hover {
        color: var(--bk-theme-color-brand-2);
      }
    }
  }
</style>

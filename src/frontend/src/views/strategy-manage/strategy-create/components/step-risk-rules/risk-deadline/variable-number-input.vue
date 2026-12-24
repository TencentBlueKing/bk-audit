<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<!--
  variable-number-input：数字输入 + 变量引用按钮组合（风险处理时限内多处复用）。
  带引用变量的输入框宽 180、高 32，变量按钮 28 内嵌在右侧。
  引用面板宽度由 popoverWidth 配置，字段名与表达式同一行。
  输入内容横向溢出且未聚焦时，悬停展示完整当前值。
-->
<template>
  <div class="variable-number-input">
    <input
      ref="fieldRef"
      v-bk-tooltips="overflowTips"
      class="variable-number-input-field"
      inputmode="text"
      :value="modelValue"
      @input="handleInput">
    <bk-popover
      ref="popoverRef"
      :arrow="false"
      class="variable-number-input-popover"
      ext-cls="deadline-var-popover"
      placement="bottom-start"
      theme="light"
      trigger="click"
      :width="popoverWidth">
      <button
        :aria-label="t('引用事件字段')"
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
  import {
    computed,
    nextTick,
    onBeforeUnmount,
    onMounted,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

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
  const { t } = useI18n();
  const popoverRef = ref<{ hide?:() => void } | null>(null);
  const fieldRef = ref<HTMLInputElement | null>(null);
  const fieldFocused = ref(false);
  const fieldOverflow = ref(false);
  let fieldObserver: ResizeObserver | null = null;

  const overflowContent = computed(() => String(props.modelValue ?? '').trim());
  const overflowTips = computed(() => ({
    content: overflowContent.value,
    placement: 'top',
    theme: 'dark',
    disabled: !overflowContent.value || !fieldOverflow.value || fieldFocused.value,
    extCls: 'deadline-input-overflow-tips',
  }));

  const measureOverflow = () => {
    const el = fieldRef.value;
    fieldOverflow.value = !!el && el.scrollWidth > el.clientWidth + 1;
  };

  const handleFocus = () => {
    fieldFocused.value = true;
  };

  const handleBlur = () => {
    fieldFocused.value = false;
    nextTick(measureOverflow);
  };

  // 只允许正整数与事件字段表达式字符，其余字符不落库。
  const handleInput = (event: Event) => {
    const target = event.target as HTMLInputElement;
    const cleaned = String(target.value ?? '').replace(/[^\d{}.\w[\]"\s]/g, '');
    if (cleaned !== target.value) {
      target.value = cleaned;
    }
    emits('update:modelValue', cleaned);
    nextTick(measureOverflow);
  };

  const handleInsert = (text: string) => {
    emits('update:modelValue', text);
    popoverRef.value?.hide?.();
    nextTick(measureOverflow);
  };

  watch(() => props.modelValue, () => {
    nextTick(measureOverflow);
  });

  onMounted(() => {
    nextTick(() => {
      measureOverflow();
      const el = fieldRef.value;
      if (el && typeof ResizeObserver !== 'undefined') {
        fieldObserver = new ResizeObserver(measureOverflow);
        fieldObserver.observe(el);
      }
    });
  });

  onBeforeUnmount(() => {
    fieldObserver?.disconnect();
  });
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
<style lang="postcss">
  .deadline-input-overflow-tips.bk-popper {
    max-width: 420px;
    word-break: break-all;
    white-space: normal;
  }
</style>

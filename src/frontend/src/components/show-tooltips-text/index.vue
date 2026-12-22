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
    ref="rootRef"
    class="show-tooltips-text"
    :class="{ 'single-line': line === 1 }"
    :style="line !== 1 ? {
      '-webkit-line-clamp': line,
      'line-clamp': line,
    } : {}">
    <span>
      {{ displayText }}
    </span>
    <div
      ref="templateRef"
      style="display: none;">
      <div
        class="show-tooltips-text-template"
        :class="tooltipContentClass"
        :style="tooltipContentStyle">
        {{ props.tip || data }}
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
  import tippy, {
    type Instance,
    type Placement,
    type SingleTarget,
  } from 'tippy.js';
  import {
    computed,
    onBeforeUnmount,
    onMounted,
    ref,
    type CSSProperties,
  } from 'vue';

  interface Props {
    data: string | number,
    theme?: string,
    placement?: Placement,
    isShow?: boolean,
    maxWidth?: string | number,
    /** tooltip 内容区最大高度，超出滚动 */
    tooltipMaxHeight?: string,
    /** tooltip 内容区额外 class，用于定制滚动条等样式 */
    tooltipContentClass?: string,
    line?: number,  // 行数控制属性
    tip?: string,   // 自定义 tooltip 提示内容（有值时 tooltip 显示此内容，不影响文本溢出判断）
    /** 空间不足时是否自动翻转到对侧，默认 true */
    flip?: boolean,
    /** 定位参考选择器：从触发元素向上查找该祖先作为 tippy 定位参考，气泡贴该容器边缘展示 */
    referenceSelector?: string,
  }

  const props = withDefaults(defineProps<Props>(), {
    theme: 'dark',
    placement: 'top',
    isShow: true,
    maxWidth: 350,
    tooltipMaxHeight: '90vh',
    tooltipContentClass: '',
    line: 1,
    tip: '',
    flip: true,
    referenceSelector: '',
  });

  const resolvedMaxWidth = computed(() => {
    if (props.maxWidth === 'none' || props.maxWidth === undefined || props.maxWidth === null) {
      return 'none';
    }
    if (typeof props.maxWidth === 'number') {
      return props.maxWidth;
    }
    const raw = String(props.maxWidth).trim();
    if (/^\d+$/.test(raw)) {
      return Number(raw);
    }
    return raw;
  });

  const tooltipContentStyle = computed((): CSSProperties => {
    const maxWidth = resolvedMaxWidth.value;
    return {
      maxHeight: props.tooltipMaxHeight,
      ...(maxWidth !== 'none'
        ? { maxWidth: typeof maxWidth === 'number' ? `${maxWidth}px` : maxWidth }
        : {}),
      overflow: 'auto',
      fontSize: 'var(--bk-theme-font-size-sm)',
      lineHeight: 'var(--bk-theme-line-height-sm)',
      wordBreak: 'break-all',
      whiteSpace: 'pre-wrap',
    };
  });

  const rootRef = ref();
  const templateRef = ref<HTMLElement | null>(null);
  const displayText = computed(() => {
    if (props.data === undefined || props.data === null || props.data === '') {
      return '--';
    }
    return props.data;
  });

  let tippyIns: Instance | undefined;

  const measureTextWidth = (span: Element) => {
    const source = span as HTMLElement;
    const computed = window.getComputedStyle(source);
    const clone = source.cloneNode(true) as HTMLElement;
    clone.style.position = 'fixed';
    clone.style.left = '-9999px';
    clone.style.top = '0';
    clone.style.visibility = 'hidden';
    clone.style.display = 'inline-block';
    clone.style.width = 'auto';
    clone.style.maxWidth = 'none';
    clone.style.whiteSpace = 'nowrap';
    // 克隆挂到 body 后会丢掉原节点字体，短文本会被量宽，误判成溢出。
    clone.style.font = computed.font;
    clone.style.fontSize = computed.fontSize;
    clone.style.fontFamily = computed.fontFamily;
    clone.style.fontWeight = computed.fontWeight;
    clone.style.letterSpacing = computed.letterSpacing;
    document.body.appendChild(clone);
    const width = clone.getBoundingClientRect().width;
    clone.remove();
    return width;
  };

  const visibleText = () => {
    const root = rootRef.value as HTMLElement | undefined;
    return root?.querySelector(':scope > span')?.textContent || String(displayText.value ?? '');
  };

  // 按当前画面上的文字宽度判断，悬停时再算，避免只在数据变化时量一次
  const handleIsShowTippy = () => {
    if (props.tip) {
      return true;
    }
    const root = rootRef.value as HTMLElement | undefined;
    if (!root || root.clientWidth < 1) {
      return false;
    }
    const span = root.querySelector(':scope > span');
    if (span) {
      const style = window.getComputedStyle(root);
      const pad = (value: string) => Number.parseFloat(value) || 0;
      const contentWidth = root.clientWidth - pad(style.paddingLeft) - pad(style.paddingRight);
      const contentHeight = root.clientHeight - pad(style.paddingTop) - pad(style.paddingBottom);
      const textWidth = measureTextWidth(span);
      if (props.line === 1) {
        return textWidth > contentWidth + 1;
      }
      const range = document.createRange();
      range.selectNodeContents(span);
      const textRect = range.getBoundingClientRect();
      return textWidth > contentWidth + 1 || textRect.height > contentHeight + 1;
    }
    return root.scrollWidth > root.clientWidth || root.scrollHeight > root.clientHeight;
  };

  const syncTippyContent = () => {
    const template = templateRef.value;
    const contentEl = template?.querySelector('.show-tooltips-text-template');
    if (contentEl) {
      contentEl.textContent = props.tip || visibleText();
    }
    return template?.innerHTML || props.tip || visibleText();
  };

  onMounted(() => {
    const root = rootRef.value as HTMLElement | undefined;
    if (!root || !props.isShow) {
      return;
    }
    // 指定定位参考时，用虚拟矩形定位：垂直跟随 hover 行，水平贴该容器（侧栏）右边缘，
    // 气泡既在 hover 项右侧、又不遮挡侧栏内的任何区域
    const referenceEl = props.referenceSelector
      ? (root.closest(props.referenceSelector) as HTMLElement | null)
      : null;
    const getReferenceClientRect = referenceEl
      ? () => {
        const row = root.getBoundingClientRect();
        const side = referenceEl.getBoundingClientRect();
        return new DOMRect(side.right, row.top, 0, row.height);
      }
      : null;
    tippyIns = tippy(root as SingleTarget, {
      content: syncTippyContent(),
      getReferenceClientRect,
      placement: props.placement as Placement || 'top',
      allowHTML: true,
      appendTo: () => document.body,
      theme: props.theme || 'dark',
      maxWidth: resolvedMaxWidth.value,
      interactive: true,
      interactiveBorder: 12,
      arrow: true,
      offset: [0, 8],
      zIndex: 999999,
      delay: [0, 200],
      hideOnClick: false,
      onShow(instance) {
        instance.setContent(syncTippyContent());
        if (!handleIsShowTippy()) {
          return false;
        }
        return undefined;
      },
      popperOptions: {
        modifiers: [
          {
            name: 'flip',
            enabled: props.flip,
          },
          {
            name: 'preventOverflow',
            options: {
              padding: 8,
              boundary: 'viewport',
              altAxis: true,
            },
          },
        ],
      },
    });
  });

  onBeforeUnmount(() => {
    if (tippyIns) {
      tippyIns.hide();
      tippyIns.unmount();
      tippyIns.destroy();
    }
  });
</script>
<style lang="postcss">
  .show-tooltips-text {
    display: -webkit-box;
    overflow: hidden;
    word-break: break-all;
    -webkit-box-orient: vertical;

    &.single-line {
      display: block;
      max-width: 100%;
      text-overflow: ellipsis;
      word-break: normal;
      white-space: nowrap;
    }
  }

  .show-tooltips-text-template {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    word-break: break-all;
    white-space: pre-wrap;
    user-select: text;
  }

  .text-content {
    word-break: break-all;
    white-space: pre-wrap;
  }

  /* tooltip 弹出层：窄滚动条 + 透明轨道（tippy append 到 body，需全局样式） */
  .show-tooltips-text-popup {
    scrollbar-width: thin;
    scrollbar-color: rgb(255 255 255 / 35%) transparent;

    &::-webkit-scrollbar {
      width: 4px;
      height: 4px;
    }

    &::-webkit-scrollbar-track {
      background: transparent;
    }

    &::-webkit-scrollbar-thumb {
      background: rgb(255 255 255 / 35%);border-radius: var(--bk-theme-tag-radius);
    }

    &::-webkit-scrollbar-thumb:hover {
      background: rgb(255 255 255 / 55%);
    }
  }
</style>

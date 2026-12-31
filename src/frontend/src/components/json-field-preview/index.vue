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
  <div class="json-field-preview">
    <div
      v-if="jsonObject"
      class="json-field-preview-popover-host">
      <bk-popover
        arrow
        boundary="body"
        ext-cls="json-field-preview-popover"
        hide-ignore-reference
        :is-show="popoverVisible"
        placement="bottom-start"
        reference-cls="json-field-preview-reference"
        render-type="shown"
        theme="light"
        trigger="manual"
        @clickoutside="onPopoverClickOutside"
        @update:is-show="onPopoverShowChange">
        <div
          class="json-field-preview-trigger"
          @click.stop="togglePopover"
          @mousedown.stop="preparePopoverToggle">
          <span
            v-bk-tooltips="{
              content: clickTip,
              disabled: !clickTip || popoverVisible,
              placement: 'top',
              // 事件详情等 dialog 内也要压在遮罩之上
              zIndex: 100060,
            }"
            class="json-field-preview-value">
            {{ previewText }}
          </span>
        </div>
        <template #content>
          <div
            class="json-field-preview-panel"
            :class="{ 'is-tree': previewMode === 'tree' }"
            @click.stop>
            <button
              v-if="previewMode !== 'tree'"
              class="json-copy-btn"
              v-bk-tooltips="{
                content: '复制',
                // 默认 tip≈8000，低于 JSON 气泡(100050)，会穿到气泡后面
                zIndex: 100060,
                placement: 'top',
              }"
              type="button"
              @click="handleCopy">
              <audit-icon type="copy" />
            </button>
            <div class="json-field-preview-scroll">
              <!-- tree：与 API 工具调试一致的 json-viewer；highlight：AI 助手高亮文本 -->
              <json-viewer
                v-if="previewMode === 'tree'"
                copyable
                expand-depth="99"
                theme="jv-light"
                :value="jsonObject" />
              <!-- eslint-disable vue/no-v-html -->
              <!-- highlightHtml 由 getJsonHighlightHtml 生成，内容已 escapeHtml 转义 -->
              <pre
                v-else
                class="json-field-preview-code"
                v-html="highlightHtml" />
              <!-- eslint-enable vue/no-v-html -->
            </div>
          </div>
        </template>
      </bk-popover>
    </div>
    <show-tooltips-text
      v-else
      class="json-field-preview-fallback"
      :data="fallbackText"
      :max-width="tooltipMaxWidth"
      :tooltip-content-class="tooltipContentClass"
      :tooltip-max-height="tooltipMaxHeight" />
  </div>
</template>

<script lang="ts" setup>
  import { computed, onBeforeUnmount, ref, watch } from 'vue';

  import ShowTooltipsText from '@components/show-tooltips-text/index.vue';
  import useMessage from '@hooks/use-message';

  import {
    expandNestedJson,
    getJsonCompactPreview,
    getJsonHighlightHtml,
    getJsonPrettyText,
    tryParseJsonObject,
  } from './utils';

  interface Emits {
    (e: 'visible-change', visible: boolean): void;
  }

  const props = withDefaults(defineProps<{
    /** 原始值（对象优先） */
    value?: unknown;
    /** 非对象时的展示文案 */
    text?: string;
    /** 可点击预览时的 hover 提示 */
    clickTip?: string;
    /**
     * 弹层内容形态：
     * - highlight：高亮文本（AI 助手默认）
     * - tree：vue-json-viewer 树（与 API 工具调试一致）
     */
    previewMode?: 'highlight' | 'tree';
    /** 是否展开字符串里的 JSON，开启后复制的也是展开后的内容 */
    expandNested?: boolean;
    tooltipMaxWidth?: string | number;
    tooltipMaxHeight?: string;
    tooltipContentClass?: string;
  }>(), {
    value: undefined,
    text: '',
    clickTip: '',
    previewMode: 'highlight',
    expandNested: false,
    tooltipMaxWidth: 480,
    tooltipMaxHeight: '400px',
    tooltipContentClass: 'show-tooltips-text-popup',
  });
  const emit = defineEmits<Emits>();

  const { messageSuccess, messageError } = useMessage();
  const popoverVisible = ref(false);

  let ignorePopoverClickOutside = false;

  const jsonObject = computed(() => {
    const parsed = tryParseJsonObject(props.value) || tryParseJsonObject(props.text);
    if (!parsed || !props.expandNested) return parsed;
    return expandNestedJson(parsed) as Record<string, unknown>;
  });

  const previewText = computed(() => {
    if (!jsonObject.value) return '';
    return getJsonCompactPreview(jsonObject.value);
  });

  const highlightHtml = computed(() => (
    jsonObject.value ? getJsonHighlightHtml(jsonObject.value) : ''
  ));

  const prettyText = computed(() => (
    jsonObject.value ? getJsonPrettyText(jsonObject.value) : ''
  ));

  const fallbackText = computed(() => {
    if (props.text !== undefined && props.text !== null && String(props.text) !== '') {
      return String(props.text);
    }
    if (props.value === undefined || props.value === null || props.value === '') {
      return '';
    }
    return String(props.value);
  });

  const closePopover = () => {
    popoverVisible.value = false;
    ignorePopoverClickOutside = false;
  };

  watch(jsonObject, () => {
    closePopover();
  });

  watch(popoverVisible, visible => emit('visible-change', visible));
  onBeforeUnmount(() => {
    if (popoverVisible.value) emit('visible-change', false);
  });

  // mousedown 早于 document 捕获阶段的 clickoutside，先标记避免同一次点击误关
  const preparePopoverToggle = () => {
    if (!popoverVisible.value) {
      ignorePopoverClickOutside = true;
    }
  };

  const togglePopover = () => {
    if (popoverVisible.value) {
      closePopover();
      return;
    }
    popoverVisible.value = true;
    window.setTimeout(() => {
      ignorePopoverClickOutside = false;
    }, 0);
  };

  const onPopoverShowChange = (visible: boolean) => {
    popoverVisible.value = visible;
    if (!visible) {
      ignorePopoverClickOutside = false;
    }
  };

  const onPopoverClickOutside = () => {
    if (ignorePopoverClickOutside) return;
    closePopover();
  };

  const handleCopy = async () => {
    if (!prettyText.value) return;
    try {
      await navigator.clipboard.writeText(prettyText.value);
      messageSuccess('复制成功');
    } catch {
      messageError('复制失败');
    }
  };
</script>

<style lang="postcss" scoped>
  .json-field-preview {
    display: block;
    width: 100%;
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
    /* 避免继承表格 42px line-height，与 bk-popover 的 inline-block reference 叠加产生基线空隙 */
    line-height: 20px;
    box-sizing: border-box;
  }

  .json-field-preview-popover-host {
    display: block;
    width: 100%;
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
    line-height: 20px;
    /* 消除 inline-block 基线空隙：父级字号归零，子级再恢复 */
    font-size: 0;
  }

  /*
   * bk-popover reference 默认是带 inline style 的 span(display:inline-block)。
   * 在 line-height 较大的表格单元格内会因基线对齐撑高行高，部署环境若 deep 选择器未命中更明显。
   * 通过 reference-cls + :deep 强制改为 block，并恢复字号。
   */
  .json-field-preview-popover-host :deep(.json-field-preview-reference),
  .json-field-preview-popover-host :deep(> .bk-popover-reference),
  .json-field-preview-popover-host :deep(> .bk-popover-trigger),
  .json-field-preview-popover-host :deep(> span) {
    display: block !important;
    width: 100% !important;
    max-width: 100% !important;
    min-width: 0 !important;
    overflow: hidden;
    font-size: 12px;
    line-height: 20px;
    vertical-align: top;
    box-sizing: border-box;
  }

  .json-field-preview-trigger {
    display: block;
    width: 100%;
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
    font-size: 12px;
    line-height: 20px;
    color: inherit;
    cursor: pointer;
    box-sizing: border-box;
  }

  .json-field-preview-value {
    display: block;
    max-width: 100%;
    overflow: hidden;
    font-size: 12px;
    line-height: 20px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .json-field-preview-fallback {
    display: block;
    width: 100%;
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
    font-size: 12px;
    line-height: 20px;
  }
</style>

<style lang="postcss">
  /* 非 scoped：覆盖 bk-popover 写在 style 上的 display:inline-block，避免表格行被基线空隙撑高 */
  .json-field-preview-popover-host .json-field-preview-reference {
    display: block !important;
    width: 100% !important;
    max-width: 100% !important;
    min-width: 0 !important;
    overflow: hidden;
    font-size: 12px;
    line-height: 20px;
    vertical-align: top;
    box-sizing: border-box;
  }

  /* z-index 需高于 bk-dialog，事件详情等弹窗内也能正常浮出 */
  .json-field-preview-popover {
    z-index: 100050 !important;
  }

  /* ext-cls 与 bk-pop2-content 在同一元素上，不能写成后代选择器 */
  .bk-popover.bk-pop2-content.json-field-preview-popover[data-theme^='light'] {
    padding: 0;
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-border-default);
    border-radius: var(--bk-theme-overlay-radius);
    box-shadow: var(--bk-theme-shadow-popover);
  }

  .json-field-preview-panel {
    position: relative;
    box-sizing: border-box;
    width: max-content;
    max-width: 600px;
    overflow: hidden;
  }

  .json-field-preview-scroll {
    max-height: min(400px, 70vh);
    padding: var(--bk-theme-space-16) var(--bk-theme-space-32) var(--bk-theme-space-16) var(--bk-theme-space-16);
    overflow-x: hidden;
    overflow-y: auto;
    box-sizing: border-box;
    scrollbar-width: thin;
    scrollbar-color: var(--bk-theme-border-default) transparent;

    &::-webkit-scrollbar {
      width: 4px;
      height: 4px;
    }

    &::-webkit-scrollbar-thumb {
      background: var(--bk-theme-border-default);
      border-radius: var(--bk-theme-tag-radius);
    }
  }

  .json-field-preview-panel.is-tree .json-field-preview-scroll {
    /* json-viewer 自带 copy，右侧不必再留复制按钮位 */
    padding-right: var(--bk-theme-space-16);
    min-width: 280px;
  }

  .json-field-preview-panel.is-tree .jv-container {
    background: transparent;
  }

  .json-field-preview-panel.is-tree .jv-code {
    padding: 0;
  }

  .json-copy-btn {
    position: absolute;
    top: 10px;
    /* 滚动条约 4px 在最右侧，图标在其内侧 */
    right: 14px;
    z-index: 1;
    display: inline-flex;
    width: 24px;
    height: 24px;
    padding: 0;
    color: var(--bk-theme-color-brand-2);
    cursor: pointer;
    background: var(--bk-theme-surface-default);
    border: none;
    border-radius: var(--bk-theme-tag-radius);
    align-items: center;
    justify-content: center;

    &:hover {
      background: var(--bk-theme-select-banner-bg);
    }

    .audit-icon {
      font-size: 16px;
    }
  }

  .json-field-preview-code {
    margin: 0;
    font-family: Consolas, Menlo, Monaco, 'Courier New', monospace;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-strong);
    word-break: break-all;
    white-space: pre-wrap;

    .json-key {
      color: var(--bk-theme-color-brand-2);
    }

    .json-string,
    .json-literal {
      color: var(--bk-theme-text-strong);
    }
  }
</style>

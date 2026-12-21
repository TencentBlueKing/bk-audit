<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on an "AS IS" BASIS,
  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
  See the License for the specific language governing permissions and limitations under the License.
-->
<template>
  <audit-sideslider
    :is-show="isShow"
    :show-footer="false"
    show-header-slot
    title=""
    :quick-close="false"
    :show-mask="showMask"
    :width="960"
    :z-index="100020"
    @update:is-show="emit('update:isShow', $event)">
    <template #header>
      <div class="report-header">
        <span class="report-title">{{ file?.name || '报告' }}</span>
        <div class="report-actions">
          <div
            ref="exportMenuRef"
            class="report-export-menu">
            <bk-dropdown
              :is-show="exportMenuOpen"
              :popover-options="exportPopoverOptions"
              trigger="manual"
              @show-change="onExportMenuChange">
            <bk-button
              class="report-export"
              @click.stop="toggleExportMenu">
              <span class="report-export-inner">
                <audit-icon type="download" />
                <span>导出</span>
              </span>
            </bk-button>
            <template #content>
              <bk-dropdown-menu>
                <bk-dropdown-item
                  v-if="canExportPdf"
                  :ext-cls="exportingPdf ? 'report-export-pdf-item is-busy' : 'report-export-pdf-item'"
                  @click="exportPdf">
                  <span class="report-export-pdf">
                    <audit-icon
                      v-if="exportingPdf"
                      class="rotate-loading"
                      type="loading" />
                    <span>{{ exportingPdf ? '导出中' : '导出 PDF' }}</span>
                  </span>
                </bk-dropdown-item>
                <bk-dropdown-item @click="downloadOriginal">
                  导出源文件
                </bk-dropdown-item>
              </bk-dropdown-menu>
            </template>
            </bk-dropdown>
          </div>
          <bk-button
            class="report-icon-btn"
            @click="toggleFullscreen">
            <audit-icon :type="fullscreen ? 'un-full-screen-2' : 'full-screen'" />
          </bk-button>
        </div>
      </div>
    </template>
    <div class="report-body">
      <div
        v-if="exportMenuOpen"
        class="report-preview-mask"
        @pointerdown.stop="closeExportMenu" />
      <div
        v-if="loading"
        class="report-state">
        <audit-icon
          class="report-spinner"
          type="loading" />
        <div>加载中</div>
      </div>
      <div
        v-else-if="!canPreview"
        class="report-state">
        <img
          alt=""
          class="report-state-image"
          src="@images/error-search.svg">
        <div>文件较大或无法预览，请下载原文件。</div>
      </div>
      <div
        v-else
        ref="stageRef"
        class="report-paper"
        :class="{ 'is-html': file?.kind === 'html' }">
        <iframe
          v-if="file?.kind === 'html' && htmlFrameUrl"
          class="report-frame"
          referrerpolicy="no-referrer"
          sandbox="allow-same-origin"
          :src="htmlFrameUrl" />
        <img
          v-else-if="file?.kind === 'image' && imageSrc"
          class="report-image"
          :alt="file?.name || ''"
          :src="imageSrc">
        <!-- eslint-disable vue/no-v-html -->
        <div
          v-else-if="file?.kind === 'markdown'"
          class="report-markdown"
          v-html="markdownHtml" />
        <!-- eslint-enable vue/no-v-html -->
        <pre
          v-else>{{ textContent }}</pre>
      </div>
    </div>
  </audit-sideslider>
</template>
<script setup lang="ts">
  import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';

  import useMessage from '@hooks/use-message';

  import { toPreviewHtml } from '@views/risk-manage/list/components/ai-analyzes-tip/report-content-utils';

  import { pdfAttachmentUrl, saveAttachment } from '../execution-map';
  import type { ResultFile } from '../ui-extension';

  const props = withDefaults(defineProps<{
    isShow: boolean;
    file: ResultFile | null;
    showMask?: boolean;
  }>(), {
    showMask: true,
  });
  const emit = defineEmits<{(e: 'update:isShow', value: boolean): void }>();

  const fullscreen = ref(false);
  const stageRef = ref<HTMLElement | null>(null);
  const exportMenuOpen = ref(false);
  const exportingPdf = ref(false);
  const exportMenuRef = ref<HTMLElement | null>(null);
  const exportPopoverOptions = computed(() => ({
    boundary: 'body',
    clickContentAutoHide: false,
    extCls: 'report-export-popover',
    zIndex: 100050,
  }));
  const loadedText = ref('');
  const tooLarge = ref(false);
  const loading = ref(false);
  const { messageError } = useMessage();

  const textContent = computed(() => props.file?.content || loadedText.value);
  const imageSrc = computed(() => {
    if (props.file?.kind !== 'image') return '';
    const content = props.file.content || '';
    if (content.startsWith('data:image/')) return content;
    return props.file.url || '';
  });
  const markdownHtml = computed(() => (
    props.file?.kind === 'markdown' ? toPreviewHtml(textContent.value) : ''
  ));
  const htmlSrc = computed(() => {
    if (props.file?.kind !== 'html') return '';
    const body = textContent.value;
    if (/<html[\s>]/i.test(body)) return body;
    return `<!doctype html><html><head><meta charset="utf-8"></head><body>${body}</body></html>`;
  });
  // srcdoc 里的页内锚点会把预览导航成空白页。blob 地址留在当前文档里滚动。
  // 不开放脚本。allow-same-origin 只让锚点滚动生效。
  const htmlFrameUrl = ref('');
  let htmlFrameObjectUrl = '';
  const setHtmlFrame = (html: string) => {
    const previous = htmlFrameObjectUrl;
    if (!html) {
      htmlFrameObjectUrl = '';
      htmlFrameUrl.value = '';
    } else {
      htmlFrameObjectUrl = URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' }));
      htmlFrameUrl.value = htmlFrameObjectUrl;
    }
    if (previous && previous !== htmlFrameObjectUrl) URL.revokeObjectURL(previous);
  };
  watch(htmlSrc, html => setHtmlFrame(html), { immediate: true });
  const canPreview = computed(() => {
    if (!props.file?.previewable || tooLarge.value) return false;
    if (props.file.kind === 'image') return !!imageSrc.value;
    return !!textContent.value;
  });
  const canExportPdf = computed(() => (props.file?.exportFormats || []).includes('pdf'));
  const sourceUrl = computed(() => props.file?.downloadUrl || props.file?.url || '');

  let previewTicket = 0;
  watch(() => props.file, async (file) => {
    const ticket = previewTicket + 1;
    previewTicket = ticket;
    loadedText.value = '';
    tooLarge.value = false;
    fullscreen.value = false;
    const needsFetch = Boolean(file?.previewable && file.url && !file.content && file.kind !== 'image');
    loading.value = needsFetch;
    if (!needsFetch) return;
    try {
      const response = await fetch(file?.url || '', { credentials: 'include' });
      const text = await response.text();
      if (ticket !== previewTicket) return;
      if (text.length > 1_500_000) {
        tooLarge.value = true;
        return;
      }
      loadedText.value = text;
    } catch {
      if (ticket !== previewTicket) return;
      tooLarge.value = true;
    } finally {
      if (ticket === previewTicket) loading.value = false;
    }
  }, { immediate: true });

  const syncFullscreen = () => {
    fullscreen.value = document.fullscreenElement === stageRef.value;
  };

  const toggleFullscreen = async () => {
    const stage = stageRef.value;
    if (!stage) return;
    if (document.fullscreenElement === stage) {
      await document.exitFullscreen();
      return;
    }
    await stage.requestFullscreen();
  };

  const onEscape = (event: KeyboardEvent) => {
    if (event.key !== 'Escape' || document.fullscreenElement !== stageRef.value) return;
    event.stopPropagation();
    document.exitFullscreen();
  };

  onMounted(() => {
    document.addEventListener('fullscreenchange', syncFullscreen);
    document.addEventListener('keydown', onEscape, true);
    document.addEventListener('pointerdown', onExportPointerDown, true);
  });

  onBeforeUnmount(() => {
    setHtmlFrame('');
    document.removeEventListener('fullscreenchange', syncFullscreen);
    document.removeEventListener('keydown', onEscape, true);
    document.removeEventListener('pointerdown', onExportPointerDown, true);
    closeExportMenu();
    if (document.fullscreenElement === stageRef.value) {
      document.exitFullscreen();
    }
  });

  const closeExportMenu = () => {
    exportMenuOpen.value = false;
  };

  const isExportMenuTarget = (target: EventTarget | null) => {
    if (!(target instanceof Node)) return false;
    if (exportMenuRef.value?.contains(target)) return true;
    return target instanceof Element && !!target.closest('.report-export-popover');
  };

  const onExportPointerDown = (event: Event) => {
    if (!exportMenuOpen.value || isExportMenuTarget(event.target)) return;
    closeExportMenu();
  };

  const toggleExportMenu = () => {
    exportMenuOpen.value = !exportMenuOpen.value;
  };

  const onExportMenuChange = (show: boolean) => {
    exportMenuOpen.value = show;
  };

  watch(() => props.isShow, (show) => {
    if (!show) closeExportMenu();
  });

  const downloadOriginal = async () => {
    if (exportingPdf.value || !props.file) return;
    exportMenuOpen.value = false;
    if (sourceUrl.value) {
      try {
        await saveAttachment(sourceUrl.value, props.file.name);
      } catch (error) {
        messageError(error instanceof Error ? error.message : '下载失败，请重试');
      }
      return;
    }
    if (props.file.content) {
      const blob = new Blob([props.file.content], { type: 'text/plain;charset=utf-8' });
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = props.file.name;
      link.click();
      URL.revokeObjectURL(link.href);
    }
  };

  const exportPdf = async (event?: Event) => {
    event?.stopPropagation();
    if (exportingPdf.value) return;
    const url = pdfAttachmentUrl(props.file?.downloadUrl || props.file?.url);
    if (!url) {
      messageError('当前内容无法导出 PDF');
      return;
    }
    exportingPdf.value = true;
    exportMenuOpen.value = true;
    try {
      const fallback = props.file?.name.replace(/\.[^.]+$/, '') || '导出';
      await saveAttachment(url, `${fallback}.pdf`);
    } catch (error) {
      messageError(error instanceof Error ? error.message : '导出 PDF 失败');
    } finally {
      exportingPdf.value = false;
      exportMenuOpen.value = false;
    }
  };
</script>
<style lang="postcss" scoped>
  .report-header {
    display: flex;
    width: 100%;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
  }

  .report-title {
    font-size: 16px;
    line-height: 24px;
    color: var(--bk-theme-text-strong);
  }

  .report-export-menu {
    display: inline-flex;
  }

  .report-actions {
    display: flex;
    flex: none;
    gap: var(--bk-theme-space-8);
    align-items: center;
    margin-right: var(--bk-theme-space-24);
  }

  .report-export-inner {
    display: inline-flex;
    gap: var(--bk-theme-space-4);
    align-items: center;
    line-height: 20px;
  }

  .report-export-inner :deep(.audit-icon),
  .report-icon-btn :deep(.audit-icon) {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    font-size: 16px;
    line-height: 1;
  }

  .report-icon-btn {
    width: 32px;
    min-width: 32px;
    height: 32px;
    padding: 0;
  }

  .report-icon-btn :deep(.bk-button-text) {
    justify-content: center;
    width: 100%;
  }

  .report-body {
    position: relative;
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    padding: var(--bk-theme-space-24);
    overflow: hidden;
    background: var(--bk-theme-color-neutral-10);
  }

  .report-preview-mask {
    position: absolute;
    z-index: 2;
    inset: 0;
  }

  .report-paper {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    min-height: 0;
    padding: 0 var(--bk-theme-space-24);
    overflow: auto;
    background: var(--bk-theme-color-neutral-11);
    border-radius: var(--bk-theme-radius-8);
    box-shadow: var(--bk-theme-shadow-card);
  }

  .report-paper.is-html {
    padding: 0;
    overflow: hidden;
  }

  .report-paper pre,
  .report-frame {
    width: 100%;
    margin: 0;
    color: var(--bk-theme-text-strong);
    white-space: pre-wrap;
    background: transparent;
    border: 0;
  }

  .report-frame {
    display: block;
    flex: 1 1 auto;
    width: 100%;
    height: 100%;
    min-height: 0;
    border: 0;
  }

  .report-paper:fullscreen {
    display: flex;
    flex-direction: column;
    width: 100%;
    height: 100%;
    padding: 24px;
    overflow: auto;
    background: #f5f7fa;
    border-radius: 0;
  }

  .report-paper.is-html:fullscreen {
    padding: 0;
    overflow: hidden;
    background: #fff;
  }

  .report-image {
    display: block;
    max-width: 100%;
    height: auto;
  }

  .report-markdown {
    font-size: 13px;
    line-height: 1.8;
    color: var(--bk-theme-text-strong);
    word-break: break-word;
  }

  .report-markdown :deep(img) {
    display: block;
    max-width: 100%;
    height: auto;
  }

  .report-markdown :deep(p),
  .report-markdown :deep(h1),
  .report-markdown :deep(h2),
  .report-markdown :deep(h3),
  .report-markdown :deep(h4),
  .report-markdown :deep(ul),
  .report-markdown :deep(ol) {
    margin: 0 0 var(--bk-theme-space-12);
  }

  .report-markdown :deep(ul),
  .report-markdown :deep(ol) {
    padding-left: var(--bk-theme-space-16);
  }

  .report-markdown :deep(table) {
    width: 100%;
    margin: var(--bk-theme-space-16) 0;
    border-collapse: collapse;
  }

  .report-markdown :deep(th),
  .report-markdown :deep(td) {
    padding: var(--bk-theme-space-8) var(--bk-theme-space-12);
    text-align: left;
    border: 1px solid var(--bk-theme-border-default);
  }

  .report-state {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    gap: var(--bk-theme-space-12);
    align-items: center;
    justify-content: center;
    min-height: 0;
    color: var(--bk-theme-text-weak);
    text-align: center;
  }

  .report-state-image {
    width: 48px;
    height: 48px;
  }

  .report-spinner {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 48px;
    height: 48px;
    font-size: 28px;
  }
</style>
<style lang="postcss">
  .bk-sideslider-title:has(.report-header) {
    flex: 1;
    width: auto;
  }

  .bk-sideslider-content:has(.report-body),
  .bk-modal-content:has(.report-body) {
    display: flex;
    flex-direction: column;
    height: calc(100vh - 52px);
    padding: 0;
  }

  .audit-sideslider-content:has(.report-body) {
    flex: 1 1 auto;
    height: 100%;
    min-height: 0;
  }

  .bk-popover.bk-pop2-content.report-export-popover {
    z-index: 100050 !important;
  }

  .bk-popover.bk-pop2-content.report-export-popover .report-export-pdf {
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }

  .bk-popover.bk-pop2-content.report-export-popover .report-export-pdf-item.is-busy {
    pointer-events: none;
    cursor: default;
  }
</style>

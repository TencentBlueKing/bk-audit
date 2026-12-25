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
  <div
    v-if="files.length"
    class="file-result-list">
    <div
      v-if="title || files.length > 1"
      class="file-result-head">
      <div
        v-if="title"
        class="file-result-title">
        {{ title }}
      </div>
      <button
        v-if="files.length > 1"
        class="file-download"
        :disabled="packing"
        type="button"
        @click.stop="downloadAll">
        <audit-icon
          class="file-download-icon"
          type="download" />
        批量下载
      </button>
    </div>
    <div
      v-for="file in files"
      :key="file.id"
      class="file-card"
      :class="{ 'is-download-only': !file.previewable }"
      :role="file.previewable ? 'button' : undefined"
      :tabindex="file.previewable ? 0 : undefined"
      @click="file.previewable ? emit('preview', file) : undefined"
      @keydown.enter="file.previewable ? emit('preview', file) : undefined">
      <div class="file-card-main">
        <div class="file-card-name">
          <show-tooltips-text :data="file.name" />
        </div>
        <div
          v-if="file.description"
          class="file-card-desc">
          <show-tooltips-text :data="file.description" />
        </div>
      </div>
      <audit-icon
        v-if="file.previewable"
        class="file-card-arrow"
        type="angle-line-up" />
      <bk-dropdown
        v-if="!file.previewable && canExportPdf(file)"
        @click.stop>
        <button
          class="file-download"
          :disabled="downloadingId === file.id"
          type="button">
          <audit-icon
            class="file-download-icon"
            type="download" />
          导出
        </button>
        <template #content>
          <bk-dropdown-menu>
            <bk-dropdown-item @click="download(file, 'pdf')">
              导出 PDF
            </bk-dropdown-item>
            <bk-dropdown-item @click="download(file)">
              导出源文件
            </bk-dropdown-item>
          </bk-dropdown-menu>
        </template>
      </bk-dropdown>
      <button
        v-else-if="!file.previewable"
        class="file-download"
        :disabled="downloadingId === file.id"
        type="button"
        @click.stop="download(file)">
        <audit-icon
          class="file-download-icon"
          type="download" />
        下载
      </button>
    </div>
  </div>
</template>
<script setup lang="ts">
  import { ref } from 'vue';

  import useMessage from '@hooks/use-message';

  import ShowTooltipsText from '@components/show-tooltips-text/index.vue';

  import { pdfAttachmentUrl, readAttachmentBytes, saveAttachment } from '../execution-map';
  import type { ResultFile } from '../ui-extension';
  import { buildStoreZip, downloadBlob } from '../zip-store';

  const props = defineProps<{
    files: ResultFile[];
    title?: string;
  }>();

  const emit = defineEmits<{(e: 'preview', file: ResultFile): void }>();
  const { messageError } = useMessage();
  const downloadingId = ref('');
  const packing = ref(false);

  const canExportPdf = (file: ResultFile) => (file.exportFormats || []).includes('pdf');

  const download = async (file: ResultFile, format?: 'pdf') => {
    downloadingId.value = file.id;
    try {
      const source = file.downloadUrl || file.url;
      const url = format === 'pdf' ? pdfAttachmentUrl(source) : source;
      if (url) {
        const fallback = format === 'pdf'
          ? `${file.name.replace(/\.[^.]+$/, '') || file.name}.pdf`
          : file.name;
        await saveAttachment(url, fallback);
        return;
      }
      if (format !== 'pdf' && file.content) {
        const blob = new Blob([file.content], { type: 'text/plain;charset=utf-8' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = file.name;
        link.click();
        URL.revokeObjectURL(link.href);
        return;
      }
      messageError('下载失败，请重试');
    } catch (error) {
      messageError(error instanceof Error ? error.message : '下载失败，请重试');
    } finally {
      downloadingId.value = '';
    }
  };

  const downloadAll = async () => {
    if (packing.value) return;
    packing.value = true;
    try {
      const packed = [];
      for (const file of props.files) {
        const source = file.downloadUrl || file.url;
        if (source) {
          packed.push(await readAttachmentBytes(source, file.name));
          continue;
        }
        if (file.content) {
          packed.push({
            name: file.name,
            data: new TextEncoder().encode(file.content),
          });
          continue;
        }
        throw new Error('下载失败，请重试');
      }
      downloadBlob(buildStoreZip(packed), '结果文件.zip');
    } catch (error) {
      messageError(error instanceof Error ? error.message : '下载失败，请重试');
    } finally {
      packing.value = false;
    }
  };
</script>
<style lang="postcss" scoped>
  .file-result-list {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-12);
  }

  .file-result-head {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    justify-content: space-between;
  }

  .file-result-title {
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    color: var(--bk-theme-color-neutral-3);
  }

  .file-card {
    display: flex;
    gap: 4px;
    align-items: center;
    width: 100%;
    padding: 12px 16px;
    text-align: left;
    cursor: pointer;
    background: linear-gradient(90deg, var(--bk-theme-color-brand-6), var(--bk-theme-color-brand-7));
    border: 1px solid var(--bk-theme-color-brand-4);
    border-radius: var(--bk-theme-radius-8);
  }

  .file-card-main {
    flex: 1;
    min-width: 0;
    overflow: hidden;
  }

  .file-card-arrow {
    flex: none;
    width: 16px;
    height: 16px;
    font-size: 16px;
    line-height: 16px;
    color: var(--bk-theme-color-neutral-3);
    transform: rotate(90deg);
  }

  .file-card-arrow :deep(svg),
  .file-download-icon :deep(svg) {
    width: 16px;
    height: 16px;
  }

  .file-download {
    display: inline-flex;
    flex: none;
    gap: 6px;
    align-items: center;
    justify-content: center;
    height: 32px;
    min-width: 64px;
    padding: 3px 16px;
    font-size: 14px;
    line-height: 22px;
    color: var(--bk-theme-color-neutral-3);
    cursor: pointer;
    background: var(--bk-theme-color-neutral-11);
    border: 1px solid var(--bk-theme-color-neutral-6);
    border-radius: var(--bk-theme-control-radius);
  }

  .file-download-icon {
    width: 16px;
    height: 16px;
    font-size: 16px;
    line-height: 16px;
  }

  .file-card.is-download-only {
    position: relative;
    cursor: default;
    background: linear-gradient(90deg, var(--bk-theme-color-neutral-9), var(--bk-theme-color-neutral-11));
    border-color: var(--bk-theme-color-neutral-7);
  }

  .file-card-name {
    min-width: 0;
    overflow: hidden;
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    color: var(--bk-theme-text-strong);
  }

  .file-card-desc {
    min-width: 0;
    margin-top: 4px;
    overflow: hidden;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-weak);
  }
</style>

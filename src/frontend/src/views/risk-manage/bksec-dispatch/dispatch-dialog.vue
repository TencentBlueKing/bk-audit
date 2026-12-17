<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
    20|  software distributed under the License is distributed on
  an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
  either express or implied. See the License for the
  specific language governing permissions and limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
-->
<template>
  <bk-dialog
    v-model:is-show="isShow"
    :esc-close="false"
    :quick-close="false"
    :title="t('BKSEC发单')"
    :width="720"
    @closed="handleClosed">
    <div
      class="bksec-dispatch-dialog"
      :class="{ 'is-preview-error': preview.error.value }"
      data-testid="bksec-dispatch-dialog">
      <div
        v-if="!preview.error.value"
        class="bksec-dispatch-section-title">
        {{ t('BKSEC工单信息') }}
      </div>
      <ticket-preview-panel
        :error="preview.error.value"
        :loading="preview.loading.value"
        :rows="preview.rows.value"
        :warnings="preview.warnings.value"
        @retry="loadPreview" />
      <div
        v-if="failureReason"
        class="bksec-dispatch-failure"
        data-testid="bksec-dispatch-failure">
        {{ failureReason }}
      </div>
    </div>
    <template #footer>
      <bk-button
        data-testid="bksec-dispatch-confirm"
        :loading="submitting"
        theme="primary"
        @click="handleConfirm">
        {{ t('确认') }}
      </bk-button>
      <bk-button
       
        :disabled="submitting"
        @click="handleCancel" style="margin-left: var(--bk-theme-space-8)">
        {{ t('取消') }}
      </bk-button>
    </template>
  </bk-dialog>
</template>

<script setup lang="ts">
  import { ref } from 'vue';
  import { useI18n } from 'vue-i18n';

  import RiskManageService from '@service/risk-manage';

  import useMessage from '@hooks/use-message';

  import TicketPreviewPanel from './ticket-preview-panel.vue';
  import { useTicketPreview } from './use-ticket-preview';

  const emit = defineEmits<{(e: 'success'): void }>();

  const { t } = useI18n();
  const { messageSuccess, messageError } = useMessage();
  const preview = useTicketPreview();
  const isShow = ref(false);
  const submitting = ref(false);
  const riskId = ref('');
  const failureReason = ref('');

  const loadPreview = () => {
    if (!riskId.value) return;
    preview.load(riskId.value);
  };

  const open = (id: string) => {
    riskId.value = String(id || '');
    failureReason.value = '';
    preview.reset();
    isShow.value = true;
    loadPreview();
  };

  const handleClosed = () => {
    riskId.value = '';
    failureReason.value = '';
    preview.reset();
  };

  const handleCancel = () => {
    isShow.value = false;
    handleClosed();
  };

  const handleConfirm = async () => {
    if (!riskId.value || submitting.value) {
      return;
    }
    submitting.value = true;
    failureReason.value = '';
    try {
      const data = await RiskManageService.bksecDispatch({ risk_ids: [riskId.value] });
      const failed = Array.isArray(data?.failed) ? data.failed : [];
      const successCount = Number(data?.success_count ?? 0);
      if (failed.length) {
        failureReason.value = String(failed[0]?.reason || t('BKSEC发单失败'));
        if (successCount > 0) {
          emit('success');
        }
        return;
      }
      messageSuccess(t('BKSEC发单成功'));
      isShow.value = false;
      emit('success');
    } catch (error: any) {
      const reason = error?.message || error?.data?.message;
      if (reason) {
        messageError(String(reason));
      }
    } finally {
      submitting.value = false;
    }
  };

  defineExpose({ open });
</script>

<style lang="postcss" scoped>
.bksec-dispatch-dialog {
  min-height: 240px;
}

.bksec-dispatch-dialog.is-preview-error {
  display: flex;
  flex-direction: column;
}

.bksec-dispatch-dialog.is-preview-error :deep(.bksec-ticket-preview-panel) {
  flex: 1;
}

.bksec-dispatch-section-title {
  margin-bottom: var(--bk-theme-space-12);
  font-size: var(--bk-theme-font-size-base);
  font-weight: var(--bk-theme-font-weight-bold);
  line-height: var(--bk-theme-line-height-base);
  color: var(--bk-theme-text-strong);
}

.bksec-dispatch-failure {
  margin-top: var(--bk-theme-space-12);
  font-size: var(--bk-theme-font-size-sm);
  line-height: 20px;
  color: var(--bk-theme-color-danger-2);
}
</style>

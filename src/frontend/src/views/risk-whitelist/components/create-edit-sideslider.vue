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
  <audit-sideslider
    v-model:isShow="isShow"
    ext-cls="risk-whitelist-create-sideslider"
    :before-close="handleBeforeClose"
    quick-close
    show-footer-slot
    :title="isEdit ? '编辑风险白名单' : '新建风险白名单'"
    :width="960">
    <risk-whitelist-form
      ref="formRef"
      class="whitelist-form-in-slider"
      :record="record" />
    <template #footer>
      <bk-button
        class="footer-action"
        data-testid="risk-whitelist-submit"
        :loading="submitting"
        theme="primary"
        @click="handleSubmit">
        {{ t('提交') }}
      </bk-button>
      <bk-button
        class="footer-action"
        style="margin-left: var(--bk-theme-space-8)"
        @click="handleCancel">
        {{ t('取消') }}
      </bk-button>
    </template>
  </audit-sideslider>
  <whitelist-confirm-dialog ref="confirmRef" />
</template>
<script setup lang="ts">
  import {
    computed,
    ref,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import RiskWhitelistService from '@service/risk-whitelist';

  import type RiskWhitelist from '@model/risk-whitelist/whitelist';

  import useMessage from '@hooks/use-message';
  import useWhitelistRoleText from '@hooks/use-whitelist-role-text';

  import RiskWhitelistForm from '@components/risk-whitelist-form/index.vue';
  import WhitelistConfirmDialog from '@components/whitelist-confirm-dialog/index.vue';

  import { changeConfirm } from '@utils/assist';
  import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

  const emit = defineEmits<{(e: 'success', created?: RiskWhitelist | null): void}>();
  const { t } = useI18n();
  const { messageSuccess } = useMessage();
  const isShow = ref(false);
  const submitting = ref(false);
  const isEdit = ref(false);
  const record = ref<RiskWhitelist | null>(null);
  const formRef = ref<InstanceType<typeof RiskWhitelistForm>>();
  const confirmRef = ref<InstanceType<typeof WhitelistConfirmDialog>>();
  const sceneIdForRole = computed(() => record.value?.scene_id ?? getSceneSystemParams().scope_id);
  const roleText = useWhitelistRoleText(sceneIdForRole);

  const open = (row?: RiskWhitelist) => {
    record.value = row || null;
    isEdit.value = Boolean(row?.id);
    isShow.value = true;
  };

  /** 编辑类抽屉：有改动时点遮罩 / 取消需二次确认 */
  const handleBeforeClose = (): boolean | Promise<boolean> => {
    if (!formRef.value?.isDirty()) {
      window.changeConfirm = false;
      return true;
    }
    window.changeConfirm = true;
    return changeConfirm().catch(() => false);
  };

  const handleCancel = () => {
    Promise.resolve(handleBeforeClose()).then((ok) => {
      if (ok) isShow.value = false;
    });
  };

  const handleSubmit = async () => {
    if (!formRef.value?.validate()) return;
    const payload = formRef.value.getPayload();
    const preview = formRef.value.getValidityPreview();
    const confirmed = await confirmRef.value?.open({
      scope: payload.match_scope,
      whitelistType: payload.whitelist_type,
      validityMode: payload.validity_mode,
      customDays: payload.custom_days,
      expireAt: payload.validity_mode === 'custom'
        ? preview.expireAt
        : (preview.editable ? undefined : preview.expireAt),
      source: 'menu',
      sceneId: sceneIdForRole.value,
      mode: isEdit.value ? 'edit' : 'create',
    });
    if (!confirmed) return;
    submitting.value = true;
    const current = isEdit.value ? record.value : null;
    const request = current
      ? RiskWhitelistService.update({
        ...payload,
        id: current.id,
        renew: preview.editable && !(current.is_permanent && payload.validity_mode === 'permanent'),
      })
      : RiskWhitelistService.create(payload);
    request.then((data) => {
      messageSuccess(t(isEdit.value ? '白名单已更新' : roleText.text.value.applySuccess));
      window.changeConfirm = false;
      isShow.value = false;
      // 仅新建回传记录，供列表绿底高亮
      emit('success', isEdit.value ? null : data);
    })
      .finally(() => {
        submitting.value = false;
      });
  };

  defineExpose({ open });
</script>
<style lang="postcss" scoped>
  .footer-action {
    min-width: 88px;
  }

  .whitelist-form-in-slider.risk-whitelist-form {
    padding-right: var(--bk-theme-space-40);
    padding-left: var(--bk-theme-space-40);
  }
</style>

<style lang="postcss">
/* ext-cls 挂在 .bk-modal 根节点；sideslider 默认 Teleport 到 body，底栏样式须用非 scoped 全局选择器 */
.risk-whitelist-create-sideslider .bk-sideslider-footer {
  padding-left: var(--bk-theme-space-40);
}
</style>

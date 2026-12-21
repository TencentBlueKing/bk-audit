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
  <span hidden />
</template>

<script lang="ts" setup>
  import { watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';

  interface Props {
    visible: boolean;
    agentName: string;
  }

  interface Emits {
    (e: 'update:visible', value: boolean): void;
    (e: 'confirm'): void;
    (e: 'cancel'): void;
  }

  const props = defineProps<Props>();
  const emit = defineEmits<Emits>();
  const { t } = useI18n();

  watch(() => props.visible, (show) => {
    if (!show) return;
    openAuditConfirm({
      kind: 'delete',
      title: t('是否删除该智能体?'),
      metas: [{ label: t('智能体名称'), value: props.agentName }],
      description: t('删除该智能体后将无法恢复,请谨慎操作'),
      confirmText: t('删除'),
      cancelText: t('取消'),
      onConfirm() {
        emit('confirm');
        emit('update:visible', false);
      },
      onCancel() {
        emit('cancel');
        emit('update:visible', false);
      },
    });
  });
</script>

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

<script setup lang="ts">
  import { watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import ToolManageService from '@service/tool-manage';

  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';
  import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

  interface ToolItem {
    uid: string;
    name: string;
  }

  interface Props {
    deleteTarget: ToolItem | null;
  }

  interface Emits {
    (e: 'deleted'): void;
  }

  const props = defineProps<Props>();
  const emit = defineEmits<Emits>();

  const { t } = useI18n();
  const { messageSuccess } = useMessage();

  const isShow = defineModel<boolean>('isShow', { default: false });

  const {
    run: runDeleteSceneTool,
  } = useRequest(ToolManageService.fetchDeleteSceneTool, {
    defaultValue: null,
    manual: true,
    onSuccess: () => {
      messageSuccess(t('删除成功'));
      isShow.value = false;
      emit('deleted');
    },
  });

  watch(isShow, (show) => {
    if (!show || !props.deleteTarget) return;
    const target = props.deleteTarget;
    openAuditConfirm({
      kind: 'delete-input',
      title: t('确定删除该工具？'),
      description: [
        t('此操作将'),
        { text: t('永久删除该工具'), tone: 'danger' },
        t('，且不可恢复，请谨慎操作！'),
      ],
      inputHint: [
        `${t('请输入工具名称')}「`,
        {
          text: target.name,
          tone: 'link',
          onClick: () => {
            navigator.clipboard.writeText(target.name)
              .then(() => {
                messageSuccess(t('复制成功'));
              })
              .catch((err) => {
                console.error('复制失败:', err);
              });
          },
        },
        `」${t('以确认删除')}`,
      ],
      inputPlaceholder: t('请输入工具名称'),
      expectedInput: target.name,
      confirmText: t('删除'),
      cancelText: t('取消'),
      onConfirm: () => {
        const scopeParams = getSceneSystemParams();
        return runDeleteSceneTool({
          uid: target.uid,
          scene_id: Number(scopeParams.scope_id) || 0,
        });
      },
      onCancel: () => {
        isShow.value = false;
      },
    });
  });
</script>

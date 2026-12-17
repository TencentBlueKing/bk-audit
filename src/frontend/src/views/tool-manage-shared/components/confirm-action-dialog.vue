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
<script setup lang="ts">
  import { useI18n } from 'vue-i18n';

  import { buildDeleteInputHint, openAuditConfirm } from '@utils/assist/audit-confirm';

  import useMessage from '@hooks/use-message';

  import { useToolManageContext } from '@views/tool-manage-shared/context';

  type ActionType = 'delete' | 'enable' | 'disable';

  interface ToolItem {
    uid: string;
    name: string;
    status?: 'published' | 'unpublished' | '';
  }

  interface Props {
    target: ToolItem | null;
    actionType: ActionType;
  }

  interface Emits {
    (e: 'success'): void;
  }

  const props = defineProps<Props>();
  const emit = defineEmits<Emits>();

  const { t } = useI18n();
  const { messageSuccess } = useMessage();
  const toolManageCtx = useToolManageContext();
  const { statusActionLabels } = toolManageCtx;

  // 删除 — 使用全局 InfoBox
  const showDeleteInfoBox = (target?: ToolItem | null) => {
    const currentTarget = target || props.target;
    if (!currentTarget) return;
    openAuditConfirm({
      kind: 'delete-input',
      title: t('确定删除该工具？'),
      description: [
        t('此操作将'),
        { text: t('永久删除该工具'), tone: 'danger' },
        t('，且不可恢复，请谨慎操作！'),
      ],
      inputHint: buildDeleteInputHint({
        label: t('请输入工具名称'),
        name: currentTarget.name,
        suffix: t('以确认删除'),
        onCopy: () => handleCopyToolName(currentTarget.name),
      }),
      inputPlaceholder: t('请输入工具名称'),
      expectedInput: currentTarget.name,
      confirmText: t('删除'),
      cancelText: t('取消'),
      onConfirm: () => toolManageCtx.deleteTool(currentTarget.uid).then(() => {
        messageSuccess(t('删除成功'));
        emit('success');
      }),
    });
  };

  const showToggleStatusInfoBox = (target?: ToolItem | null, actionType?: ActionType) => {
    const currentTarget = target || props.target;
    const currentActionType = actionType || props.actionType;
    if (!currentTarget) return;
    const isEnabling = currentActionType === 'enable';
    openAuditConfirm({
      kind: 'danger',
      title: t(isEnabling ? statusActionLabels.enableTitle : statusActionLabels.disableTitle),
      description: t(isEnabling ? statusActionLabels.enableSubTitle : statusActionLabels.disableSubTitle),
      confirmText: t(isEnabling ? statusActionLabels.enableConfirm : statusActionLabels.disableConfirm),
      cancelText: t('取消'),
      onConfirm() {
        return toolManageCtx.toggleToolStatus({
          uid: currentTarget.uid,
          enable: isEnabling,
        }).then(() => {
          messageSuccess(t(isEnabling
            ? statusActionLabels.enableSuccess
            : statusActionLabels.disableSuccess));
          emit('success');
        });
      },
    });
  };

  defineExpose({
    showToggleStatusInfoBox,
    showDeleteInfoBox,
  });

  // 复制工具名称到剪贴板
  const handleCopyToolName = (name: string) => {
    if (name) {
      navigator.clipboard.writeText(name)
        .then(() => {
          messageSuccess(t('复制成功'));
        })
        .catch((err) => {
          console.error('复制失败:', err);
        });
    }
  };
</script>

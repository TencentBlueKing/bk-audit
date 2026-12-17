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

<script setup lang='ts'>
  import { ref } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRouter } from 'vue-router';

  import IamManageService from '@service/iam-manage';

  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';
  import { permissionDialog } from '@utils/assist';

  import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

  interface Exposes{
    show():void,
  }
  const router = useRouter();
  const { t } = useI18n();
  const { messageSuccess } = useMessage();

  const permissionCheckData = ref<Record<string, boolean>>({
    edit_rule_v2: false,
  });

  useRequest(IamManageService.check, {
    defaultParams: {
      action_ids: 'edit_rule_v2',
      resources: getSceneSystemParams().scope_id,
    },
    defaultValue: {},
    manual: true,
    onSuccess: (data) => {
      permissionCheckData.value = data;
    },
  });

  const goAdjustPriority = () => {
    router.push({
      name: 'ruleManageList',
      query: {
        batchPriorityIndex: 'true',
      },
    });
    messageSuccess(t('新建成功'));
  };

  const goList = () => {
    router.push({
      name: 'ruleManageList',
    });
    messageSuccess(t('新建成功'));
  };

  const show = () => {
    openAuditConfirm({
      kind: 'success',
      title: t('处理规则新建成功'),
      description: [
        t('规则新建后默认'),
        { text: t('不启用'), tone: 'strong' },
        t(',可在调整'),
        { text: t('优先级'), tone: 'strong' },
        t('后手动启用'),
      ],
      confirmText: t('去调整规则优先级'),
      cancelText: t('返回规则列表'),
      onConfirm: () => {
        if (!permissionCheckData.value.edit_rule_v2) {
          permissionDialog(undefined, {
            action_ids: 'edit_rule_v2',
            resources: getSceneSystemParams().scope_id,
          });
          return Promise.reject();
        }
        goAdjustPriority();
      },
      onCancel: goList,
    });
  };

  defineExpose<Exposes>({ show });
</script>

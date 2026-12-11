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
  import { useI18n } from 'vue-i18n';

  import RiskWhitelistService from '@service/risk-whitelist';

  import type RiskWhitelist from '@model/risk-whitelist/whitelist';

  import useMessage from '@hooks/use-message';

  import { formatMatchScopeText } from '@components/risk-whitelist/constants';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';

  const DELETE_ALERT = {
    rejected: '删除后，这条已驳回的加白申请会被移除，申请人需要重新提交。',
    expired: '删除后，这条已到期的规则会被移除，历史命中记录一并删除且不可恢复。',
    disabled: '删除后，这条已停用的规则会被移除，历史命中记录一并删除且不可恢复。',
  };

  const emit = defineEmits<{(e: 'success'): void}>();
  const { t } = useI18n();
  const { messageSuccess } = useMessage();

  const open = (row: RiskWhitelist) => {
    const status = row.status;
    const alertText = status === 'rejected' || status === 'expired' || status === 'disabled'
      ? DELETE_ALERT[status]
      : DELETE_ALERT.disabled;
    openAuditConfirm({
      kind: 'delete',
      title: t('确定删除白名单？'),
      metas: [
        { label: t('规则ID'), value: row.rule_code || '--' },
        { label: t('匹配范围'), value: formatMatchScopeText(row.match_scope) },
      ],
      description: t(alertText),
      confirmText: t('删除'),
      cancelText: t('取消'),
      confirmTestId: 'risk-whitelist-delete',
      onConfirm: () => RiskWhitelistService.remove({ id: row.id }).then(() => {
        messageSuccess(t('已删除'));
        emit('success');
      }),
    });
  };

  defineExpose({ open });
</script>

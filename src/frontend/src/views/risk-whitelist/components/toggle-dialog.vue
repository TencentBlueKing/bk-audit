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
  import dayjs from 'dayjs';
  import { useI18n } from 'vue-i18n';

  import RiskWhitelistService from '@service/risk-whitelist';

  import type RiskWhitelist from '@model/risk-whitelist/whitelist';

  import useMessage from '@hooks/use-message';

  import { formatMatchScopeText } from '@components/risk-whitelist/constants';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';

  const emit = defineEmits<{(e: 'success'): void}>();
  const { t } = useI18n();
  const { messageSuccess } = useMessage();

  const open = (row: RiskWhitelist, enable: boolean) => {
    const expireText = row.is_permanent ? t('永久') : (row.expire_at || '--');
    const expiredOnEnable = !row.is_permanent && !!row.expire_at && dayjs(row.expire_at).isBefore(dayjs());
    let description = t('停用后该规则立即停止拦截，后续命中匹配范围的风险将恢复产生。已有命中记录会保留，可随时再次启用。');
    if (enable && expiredOnEnable) {
      description = t('当前已过期，启用后状态变为「已到期」，不会恢复拦截，须续期后才拦截。');
    } else if (enable) {
      description = `${t('启用后规则恢复生效，后续命中该匹配范围的风险将被抑制。启用后状态为「生效中」，到期时间：{time}', { time: expireText })}。`;
    }
    openAuditConfirm({
      kind: 'danger',
      title: t(enable ? '确定启用白名单？' : '确定停用白名单？'),
      metas: [
        { label: t('规则ID'), value: row.rule_code || '--' },
        { label: t('匹配范围'), value: formatMatchScopeText(row.match_scope) },
        { label: t('到期时间'), value: expireText },
      ],
      description,
      confirmText: t(enable ? '启用' : '停用'),
      cancelText: t('取消'),
      confirmTestId: enable ? 'risk-whitelist-enable' : 'risk-whitelist-disable',
      onConfirm: () => {
        const request = enable
          ? RiskWhitelistService.enable({ id: row.id })
          : RiskWhitelistService.disable({ id: row.id });
        return request.then(() => {
          if (!enable) {
            messageSuccess(t('已停用'));
          } else if (row.expire_at && dayjs(row.expire_at).isBefore(dayjs())) {
            messageSuccess(t('已启用，当前已到期'));
          } else {
            messageSuccess(t('已启用'));
          }
          emit('success');
        });
      },
    });
  };

  defineExpose({ open });
</script>

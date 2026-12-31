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
  <span
    class="platform-admin-contact"
    data-testid="platform-admin-contact">
    {{ t('请联系平台管理员') }}<template v-if="admins.length">{{ ' ' }}</template><template
      v-for="(user, index) in admins"
      :key="user">
      <span
        class="platform-admin-contact__name"
        data-testid="platform-admin-name"
        @click.stop="openWx(user)">
        <audit-user-display :user-id="user" />
      </span><span
        v-if="index !== admins.length - 1"
        class="platform-admin-contact__sep">、</span>
    </template>{{ t('平台管理员联系处理') }}
  </span>
</template>
<script setup lang="ts">
  import { computed } from 'vue';
  import { useI18n } from 'vue-i18n';

  import RootManageService from '@service/root-manage';

  import ConfigModel from '@model/root/config';

  import useRequest from '@hooks/use-request';

  const { t } = useI18n();

  const {
    data: configData,
  } = useRequest(RootManageService.config, {
    defaultValue: new ConfigModel(),
    manual: true,
  });

  const admins = computed(() => (configData.value.platform_admin_users || [])
    .map(user => String(user).trim())
    .filter(Boolean));

  const openWx = (username: string) => {
    const link = document.createElement('a');
    link.href = `wxwork://message/?username=${username}`;
    link.click();
  };
</script>
<style scoped lang="postcss">
.platform-admin-contact {
  color: inherit;
  cursor: default;
  white-space: normal;
}

.platform-admin-contact__name {
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;
}

.platform-admin-contact__sep {
  color: inherit;
  cursor: default;
}
</style>

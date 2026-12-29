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
  <div class="system-basic-info">
    <h3>{{ t('系统信息') }}</h3>
    <div style="display: flex; flex-direction: column;">
      <div class="item">
        <div class="item-title">
          {{ t('应用ID') }}:
        </div>
        <div>{{ data.system_id }}</div>
      </div>
      <div class="item">
        <div class="item-title">
          {{ t('系统名称') }}:
        </div>
        <div class="item-value">
          <template v-if="!edits.name">
            <span>{{ data.name || '--' }}</span>
            <auth-component
              v-if="canEditSystem && systemId"
              action-id="edit_system"
              :permission="hasEditSystemPermission"
              :resource="systemId">
              <audit-icon
                class="edit-icon"
                type="edit-fill"
                @click="toggleEdit('name')" />
            </auth-component>
          </template>
          <bk-input
            v-else
            v-model="formData.name"
            autofocus
            @blur="handleBlur('name')" />
        </div>
      </div>
      <div class="item">
        <div class="item-title">
          {{ t('管理员') }}:
        </div>
        <div class="item-value">
          <template v-if="!edits.managers">
            <edit-tag
              :data="data.managers"
              is-user
              :max="5" />
            <auth-component
              v-if="canEditSystem && systemId"
              action-id="edit_system"
              :permission="hasEditSystemPermission"
              :resource="systemId">
              <audit-icon
                class="edit-icon"
                type="edit-fill"
                @click="toggleEdit('managers')" />
            </auth-component>
          </template>
          <audit-user-selector-tenant
            v-else
            v-model="formData.managers"
            allow-create
            auto-focus
            multiple
            @blur="handleBlur('managers')" />
        </div>
      </div>
      <div class="item">
        <div class="item-title">
          {{ t('系统域名') }}:
        </div>
        <div class="item-value">
          <template v-if="!edits.system_url">
            <span>{{ data.system_url || '--' }}</span>
            <auth-component
              v-if="canEditSystem && systemId"
              action-id="edit_system"
              :permission="hasEditSystemPermission"
              :resource="systemId">
              <audit-icon
                class="edit-icon"
                type="edit-fill"
                @click="toggleEdit('system_url')" />
            </auth-component>
          </template>
          <bk-input
            v-else
            v-model="formData.system_url"
            autofocus
            @blur="handleBlur('system_url')" />
        </div>
      </div>
    </div>
    <div class="item">
      <div class="item-title">
        {{ t('描述') }}:
      </div>
      <div class="item-value">
        <template v-if="!edits.description">
          <tool-tip-text :data="data.description || '--' " />
          <auth-component
            v-if="canEditSystem && systemId"
            action-id="edit_system"
            :permission="hasEditSystemPermission"
            :resource="systemId">
            <audit-icon
              class="edit-icon"
              type="edit-fill"
              @click="toggleEdit('description')" />
          </auth-component>
        </template>
        <bk-input
          v-else
          v-model="formData.description"
          autofocus
          :maxlength="2000"
          type="textarea"
          @blur="handleBlur('description')" />
      </div>
    </div>
    <h3>{{ t('调用信息') }}</h3>
    <div class="item">
      <div class="item-title">
        {{ t('可访问客户端') }}:
      </div>
      <div class="item-value">
        <template v-if="!edits.clients">
          <edit-tag
            :data="data.clients || []"
            :max="5" />
          <auth-component
            v-if="canEditSystem && systemId"
            action-id="edit_system"
            :permission="hasEditSystemPermission"
            :resource="systemId">
            <audit-icon
              class="edit-icon"
              type="edit-fill"
              @click="toggleEdit('clients')" />
          </auth-component>
        </template>
        <bk-tag-input
          v-else
          v-model="formData.clients"
          allow-create
          autofocus
          :clearable="false"
          collapse-tags
          :has-delete-icon="formData.clients.length > 0"
          :list="[]"
          @blur="handleBlur('clients')" />
      </div>
    </div>
    <div class="item">
      <div class="item-title">
        {{ t('资源实例回调地址') }}:
      </div>
      <div class="item-value">
        <template v-if="!edits.callback_url">
          <span>{{ data.callback_url || '--' }}</span>
          <auth-component
            v-if="canEditSystem && systemId"
            action-id="edit_system"
            :permission="hasEditSystemPermission"
            :resource="systemId">
            <audit-icon
              class="edit-icon"
              type="edit-fill"
              @click="toggleEdit('callback_url')" />
          </auth-component>
        </template>
        <bk-input
          v-else
          v-model="formData.callback_url"
          autofocus
          @blur="handleBlur('callback_url')" />
      </div>
    </div>
    <div class="item">
      <div class="item-title">
        {{ t('鉴权token') }}:
      </div>
      <div class="item-value">
        <template v-if="!viewAuthToken">
          <span>******</span>
          <auth-component
            v-if="systemId"
            action-id="edit_system"
            :permission="hasEditSystemPermission"
            :resource="systemId">
            <audit-icon
              style="margin-left: 5px; cursor: pointer;"
              type="view"
              @click="() => viewAuthToken = !viewAuthToken" />
          </auth-component>
        </template>
        <span v-else>
          {{ data.auth_token || '--' }}
          <auth-component
            v-if="systemId"
            action-id="edit_system"
            :permission="hasEditSystemPermission"
            :resource="systemId">
            <audit-icon
              style="margin-left: 5px; cursor: pointer;"
              type="unview"
              @click="() => viewAuthToken = !viewAuthToken" />
          </auth-component>
        </span>
        <auth-component
          v-if="systemId"
          action-id="edit_system"
          :permission="hasEditSystemPermission"
          :resource="systemId">
          <span
            v-bk-tooltips="t('复制')"
            style="margin-left: 5px; cursor: pointer;"
            @click.stop="()=>handleCopy(data.auth_token)">
            <audit-icon type="copy" />
          </span>
        </auth-component>
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute } from 'vue-router';

  import MetaManageService from '@service/meta-manage';
  import IamManageService from '@service/iam-manage';

  import SystemModel from '@model/meta/system';

  import EditTag from '@components/edit-box/tag.vue';

  import { execCopy } from '@utils/assist';

  import ToolTipText from '@/components/show-tooltips-text/index.vue';
  import useRequest from '@/hooks/use-request';

  interface Emits {
    (e: 'updateSystemDetail'): void;
  }

  interface Props {
    data: SystemModel
    canEditSystem: boolean;
  }

  type FormFieldType = {
    name: string;
    managers: string[];
    description: string;
    clients: string[];
    callback_url: string;
    system_url: string;
  };

  const props = defineProps<Props>();
  const emits = defineEmits<Emits>();

  const { t } = useI18n();
  const route = useRoute();
  /** 与 Token 操作一致，优先用路由 id，避免详情未返回时 resources 为空 */
  const systemId = computed(() => (
    (route.params.id as string) || props.data.system_id || ''
  ));

  const {
    data: checkResultMap,
    run: checkEditSystemPermission,
  } = useRequest(IamManageService.check, {
    defaultValue: {},
  });

  const hasEditSystemPermission = computed(() => Boolean(checkResultMap.value.edit_system));

  watch(systemId, (id) => {
    if (!id) return;
    checkEditSystemPermission({
      action_ids: 'edit_system',
      resources: id,
    });
  }, {
    immediate: true,
  });

  const edits = ref({
    name: false,
    managers: false,
    description: false,
    clients: false,
    callback_url: false,
    system_url: false,
  });
  const viewAuthToken = ref(false);

  const formData = ref<FormFieldType>({
    name: '',
    managers: [],
    description: '',
    clients: [],
    callback_url: '',
    system_url: '',
  });

  watch(props.data, (val) => {
    formData.value.clients = val.clients;
  }, {
    immediate: true,
  });

  // 更新系统
  const {
    run: fetchSystemUpdate,
  } = useRequest(MetaManageService.fetchSystemUpdate, {
    defaultValue: [],
    onSuccess: () => {
      resetFormData();
      emits('updateSystemDetail');
    },
  });

  const handleCopy = (val: any) => {
    execCopy(val, t('复制成功'));
  };

  const resetFormData = () => {
    formData.value = {
      name: '',
      managers: [],
      description: '',
      clients: [],
      callback_url: '',
      system_url: '',
    };
  };

  const toggleEdit = (key: keyof typeof edits.value) => {
    // 当前key为编辑态，其他取消
    Object.keys(edits.value).forEach((k) => {
      if (k !== key) {
        edits.value[k as keyof typeof edits.value] = false;
      } else {
        edits.value[k as keyof typeof edits.value] = !edits.value[k as keyof typeof edits.value];
      }
    });
    if (edits.value[key]) {
      formData.value[key] = props.data[key] as any;
    }
  };

  // 更新系统字段
  const handleBlur = (key: keyof typeof edits.value) => {
    toggleEdit(key);
    const value = key === 'clients'
      ? (formData.value.clients || []).map(item => String(item).trim()).filter(Boolean)
      : formData.value[key];
    fetchSystemUpdate({
      system_id: props.data.system_id,
      [key]: value,
    });
  };

</script>
<style scoped lang="postcss">
.system-basic-info {
  padding: var(--bk-theme-space-24);

  h3 {
    margin: 0 0 var(--bk-theme-space-12);
    font-size: var(--bk-theme-font-size-base);

    &:not(:first-child) {
      margin-top: var(--bk-theme-space-24);
    }
  }

  .item {
    display: flex;
    margin: 0 0 var(--bk-theme-space-8);
    font-size: 12px;
    line-height: 26px;
    color: var(--bk-theme-text-default);

    .item-title {
      width: 120px;
      margin-right: var(--bk-theme-space-12);
      color: var(--bk-theme-text-weak);
      text-align: right;
    }

    :deep(.item-value) {
      display: flex;
      align-items: center;
      flex: 1;

      .edit-icon {
        margin-left: var(--bk-theme-space-12);
        color: var(--bk-theme-text-default);
        cursor: pointer;

        &:hover {
          color: var(--bk-theme-color-brand-2);
        }
      }

      .tag-list {
        padding-right: var(--bk-theme-space-32);
      }

      .bk-select-tag--default {
        padding-right: var(--bk-theme-space-32);
      }
    }
  }
}
</style>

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
  <div
    class="step2"
    :class="{ 'with-sidebar': route.params?.isShowSideBar === 'true' }">
    <div class="step2-header">
      <div class="step2-header-box">
        <span class="step2-header-title"> {{ t('当前权限模型') }}</span>
        <bk-dropdown
          :disabled="isDropdown"
          :is-show="isTypeDropdownShow"
          :popover-options="{ width: dropdownWidth, extCls: 'step2-type-dropdown-popover', placement: 'bottom-start', target: '.step2-popover', forceClickoutside: true }"
          trigger="manual"
          @show-change="handleShowChange">
          <div
            ref="popoverTagRef"
            class="step2-popover"
            :style="isDropdown ? 'background-color: #eaebf0;color: #4D4F56;' : ''"
            @click.stop="handleToggleDropdown">
            {{ popoverBtn }}
            <audit-icon
              class="angle-line-down"
              :style="isDropdown ? 'color: #C4C6CC;' : ''"
              type="angle-line-down" />
          </div>
          <template #content>
            <bk-dropdown-menu>
              <bk-dropdown-item
                v-for="item in dropdownList"
                :key="item.id"
                @click="handleDropdown(item)">
                {{ item.title }}
              </bk-dropdown-item>
            </bk-dropdown-menu>
          </template>
        </bk-dropdown>
        <audit-icon
          class="info-fill"
          type="info-fill" />
        <span class="step2-header-right"> {{ t('添加的资源和操作将会实时保存并注册，后续可随时在审计中心修改') }}</span>
      </div>
    </div>

    <div :class="route.params?.isShowSideBar === 'true' ? 'step2-list-with-sidebar' : 'step2-list'">
      <step2
        ref="step2Ref"
        :can-edit-system="canEditSystem"
        @get-is-disabled-btn="getIsDisabledBtn" />
    </div>
  </div>
</template>
<script setup lang="ts">
  import { computed, onMounted, ref } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import MetaManageService from '@service/meta-manage';

  import Step2 from '@views/system-manage/detail/components/access-model/index.vue';

  import useMessage from '@/hooks/use-message';
  import useRequest from '@/hooks/use-request';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';
  import { readRouteSystemId } from '@utils/assist';

  interface Props {
    canEditSystem: boolean;
  }
  interface Exposes {
    handlerSubmit: () => void,
    previousStep: () => void,

  }
  interface Emits {
    (e: 'getIsDisabledBtn', val: boolean): void;
  }

  defineProps<Props>();
  const emits = defineEmits<Emits>();

  const { messageSuccess } = useMessage();

  const { t } = useI18n();
  const route = useRoute();
  const router = useRouter();

  const dropdownList = ref([
    {
      title: t('复杂权限类型'),
      id: 'complex',
    },
    {
      title: t('简单权限类型'),
      id: 'simple',
    },
  ]);
  const isDisabledBtn = ref(false);
  const isDropdown = ref(false);
  const systemDetail = ref();
  const step2Ref = ref();

  const popoverBtn = computed(() => (route.query.type === 'simple' ? t('简单权限类型') : t('复杂权限类型')));
  const isTypeDropdownShow = ref(false);
  const popoverTagRef = ref<HTMLElement>();
  const dropdownWidth = ref<number | string>('auto');
  const handleToggleDropdown = () => {
    if (!isTypeDropdownShow.value) {
      dropdownWidth.value = popoverTagRef.value?.offsetWidth ?? 'auto';
    }
    isTypeDropdownShow.value = !isTypeDropdownShow.value;
  };
  const handleShowChange = (val: boolean) => {
    isTypeDropdownShow.value = val;
  };

  const getIsDisabledBtn = (val: Record<string, any>) => {
    if (val.actionListListLength > 0 || val.resourceTypeListLength > 0) {
      isDisabledBtn.value = false;
      isDropdown.value = true;
    } else {
      isDisabledBtn.value = true;
      isDropdown.value = false;
    }
    emits('getIsDisabledBtn', isDisabledBtn.value);
  };

  const handleDropdown = (item: Record<string, any>) => {
    isTypeDropdownShow.value = false;
    router.replace({
      query: {
        ...route.query,
        type: item.id,
      },
      params: {
        ...route.params,
      },
    });
  };

  const {
    run: fetchSystemDetail,
  } = useRequest(MetaManageService.fetchSystemDetail, {
    defaultParams: [],
    defaultValue: null,
    onSuccess: (result) => {
      systemDetail.value = result;
      if (result) {
        isDropdown.value = (result.collector_count === 0 || result.resource_type_count === 0)
          && result.system_stage !== 'permission_model';
      } else {
        isDropdown.value = false;
      }
    },
  });
  // 更新系统
  const {
    run: fetchSystemUpdate,
  } = useRequest(MetaManageService.fetchSystemUpdate, {
    defaultValue: [],
    onSuccess: () => {
      messageSuccess(t('权限模型设置成功'));
      router.push({
        query: {
          ...route.query,
          step: 3,
        },
      });
    },
  });

  onMounted(() => {
    dropdownWidth.value = popoverTagRef.value?.offsetWidth ?? 'auto';
    fetchSystemDetail({
      id: readRouteSystemId(route),
    });
  });

  defineExpose<Exposes>({
    handlerSubmit() {
      openAuditConfirm({
        kind: 'danger',
        title: t('确认设置权限模型?'),
        metas: [{
          label: t('系统名称'),
          value: `${systemDetail.value.name}(${systemDetail.value.system_id})`,
        }],
        cancelText: t('取消'),
        confirmText: t('确定'),
        onConfirm() {
          window.changeConfirm = false;
          fetchSystemUpdate({
            ...systemDetail.value,
            permission_type: route.query.type === 'complex' ? 'complex' : 'simple',
          });
        },
      });
    },
    previousStep() {
      router.push({
        query: {
          ...route.query,
          step: 1,
          fromStep: 2,
        },
      });
    },
  });
</script>
<style scoped lang="postcss">
.step2 {
  max-height: 90vh;
  padding-bottom: var(--bk-theme-space-32);
  overflow: auto;

  &.with-sidebar {
    max-height: none;
    padding-bottom: 0;
    overflow: visible;

  }

  .step2-header {
    position: sticky;
    top: 0;
    z-index: 999;
    width: 100%;
    height: 48px;
    background: var(--bk-theme-surface-default);border-top: 1px solid var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-card-radius);
    box-shadow: var(--bk-theme-card-shadow);

    .step2-header-box {
      /* height: 22px; */
      top: 20px;
      padding-top: var(--bk-theme-space-12);
      padding-left: var(--bk-theme-space-24);

      .step2-header-title {
        font-size: 14px;
        font-weight: 700;
        letter-spacing: 0;
        color: var(--bk-theme-text-default);
      }

      .step2-header-right {
        margin-left: var(--bk-theme-space-8);
        font-size: 12px;
        letter-spacing: 0;
        color: var(--bk-theme-text-default);
      }
    }

    .info-fill {
      color: var(--bk-theme-text-weak);
    }

    .step2-popover {
      padding: var(--bk-theme-space-4) var(--bk-theme-space-8);
      margin-right: var(--bk-theme-space-24);
      margin-left: var(--bk-theme-space-4);
      color: var(--bk-theme-color-brand-1);
      background-color: var(--bk-theme-fill-selected);
      border-radius: var(--bk-theme-radius-6);
      font-size: var(--bk-theme-font-size-sm);
      cursor: pointer;
    }
  }

  .step2-list {padding: var(--bk-theme-space-16) var(--bk-theme-space-24);
    margin-top: var(--bk-theme-space-32);
  }

  .step2-list-with-sidebar {
    margin-top: var(--bk-theme-space-16);
  }

  .angle-line-down {
    color: var(--bk-theme-color-brand-1);
  }
}

/* 下拉弹层挂在 body，scoped 样式作用不到；强制菜单撑满与 tag 等宽的弹层 */
:global(.step2-type-dropdown-popover .bk-dropdown-content),
:global(.step2-type-dropdown-popover .bk-dropdown-menu) {
  width: 100%;
}
</style>

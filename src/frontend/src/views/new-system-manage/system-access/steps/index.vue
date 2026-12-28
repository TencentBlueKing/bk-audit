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
    class="step"
    :class="{ 'with-sidebar': withSidebar }">
    <div
      v-if="route.params?.isShowSideBar !== 'true'"
      class="step-head">
      <div class="head-left">
        <span class="back-icon-text">{{ t("接入新系统") }}</span>
      </div>

      <div class="cur-step">
        <header-steps
          :cur-step="Number(curStep)"
          :steps-title="stepsTitle" />
      </div>
    </div>
    <teleport
      v-else-if="isHeaderSlotActive"
      to="#teleport-nav-step">
      <div class="cur-step-with-sidebar">
        <header-steps
          :cur-step="Number(curStep)"
          :steps-title="stepsTitle" />
      </div>
    </teleport>

    <div :class="route.params?.isShowSideBar !== 'true' ? 'step-content' : 'step-content-with-sidebar'">
      <component
        :is="stepComponents(curStep)"
        ref="stepRef"
        :can-edit-system="canEditSystem"
        :system-detail="systemDetail"
        @get-is-disabled-btn="getIsDisabledBtn"
        @handler-validates="handlerValidates"
        @is-data-enabled="isDataEnabled" />
    </div>

    <div :class="route.params?.isShowSideBar !== 'true' ? 'step-footer' : 'step-footer-with-sidebar'">
      <div
        v-if="Number(curStep) === 1"
        class="footer-btn">
        <bk-button
          :loading="creatingSystem"
          theme="primary"
          @click="handlerStep1Submit">
          {{ t("提交并下一步") }}
        </bk-button>
        <bk-button
          class="ml10"
          @click="handlerCancel">
          {{ t("取消") }}
        </bk-button>
      </div>
      <div
        v-if="Number(curStep) === 1.5"
        class="footer-btn1-1">
        <bk-button @click="handlerStepSubmit">
          {{ t("上一步") }}
        </bk-button>
        <bk-button
          v-bk-tooltips="t('请先配置权限模型')"
          class="ml10"
          disabled
          theme="primary"
          @click="handlerStep2Submit">
          {{ t("提交并下一步") }}
        </bk-button>
        <bk-button
          class="ml10"
          @click="handlerCancel">
          {{ t("取消") }}
        </bk-button>
      </div>
      <div
        v-if="Number(curStep) === 2"
        class="footer-btn2">
        <bk-button @click="handlerStep2Cancel">
          {{ t("上一步") }}
        </bk-button>
        <bk-button
          v-bk-tooltips="{
            disabled: !isStep2Disabled,
            content: t('请先配置权限模型')
          }"
          class="ml10"
          :disabled="isStep2Disabled"
          theme="primary"
          @click="handlerStep2Submit">
          {{ t("提交并下一步") }}
        </bk-button>
        <bk-button
          class="ml10"
          @click="handlerCancel">
          {{ t("取消") }}
        </bk-button>
      </div>
      <div
        v-if="Number(curStep) === 3"
        class="footer-btn2">
        <bk-button @click="handlerStep3Cancel">
          {{ t("上一步") }}
        </bk-button>
        <bk-button
          class="ml10"
          :disabled="isStep3Disabled"
          theme="primary"
          @click="handlerStep3Finish">
          {{ t("完成并接入系统") }}
        </bk-button>
        <bk-button
          class="ml10"
          @click="handlerCancel">
          {{ t("取消") }}
        </bk-button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
  import { computed, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import MetaManageService from '@service/meta-manage';
  import RootManageService from '@service/root-manage';

  import SystemModel from '@model/meta/system';

  import HeaderSteps from './components/header-steps.vue';
  import Step1 from './step1/index.vue';
  import Step2 from './step2/index.vue';
  import Step3 from './step3/index.vue';
  import Step4 from './step4/index.vue';

  import useEventBus from '@/hooks/use-event-bus';
  import useMessage from '@/hooks/use-message';
  import usePageHeaderSlot from '@/hooks/use-page-header-slot';
  import useRequest from '@/hooks/use-request';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';
  import { readRouteSystemId } from '@utils/assist';

  interface FormData {
    name: string;
    instance_id: string;
    [key: string]: any;
  }

  const { t } = useI18n();
  const route = useRoute();
  const router = useRouter();
  const { on: onEvent } = useEventBus();
  const { isActive: isHeaderSlotActive } = usePageHeaderSlot();

  // 是否在带侧边栏模式
  const withSidebar = computed(() => route.params?.isShowSideBar === 'true');
  // 侧边栏是否折叠
  const isSideFolded = ref(false);
  const { messageSuccess } = useMessage();

  const isStep3Disabled = ref(true);
  const isStep2Disabled = ref(false);
  const stepRef = ref();
  const stepsTitle = ref([
    {
      title: t('注册系统信息'),
    },
    {
      title: t('注册权限模型'),
    },
    {
      title: t('上报日志数据'),
    },
  ]);

  // 将 curStep 定义为计算属性，确保始终返回数字类型
  const curStep = computed<number>(() => {
    const step = Number(route.query.step);
    return isNaN(step) ? 1 : step;
  });

  // 是否可以编辑系统
  const canEditSystem = computed(() => systemDetail.value.source_type === 'audit');

  // 创建系统
  const {
    run: fetchSystemCreated,
    loading: creatingSystem,
  } = useRequest(async (params) => {
    const system = await MetaManageService.fetchSystemCreated(params);
    // 首次自助注册后，路由守卫需要读取创建者新获得的系统管理员角色。
    if (route.query.fromLanding === 'true') {
      try {
        await RootManageService.getUserPermission();
      } catch (error) {
        // 注册已成功，角色刷新失败不能触发重复创建。
        console.error(error);
      }
    }
    return system;
  }, {
    defaultValue: [],
    onSuccess: (data) => {
      messageSuccess(t('系统新建成功'));
      router.push({
        query: {
          ...route.query,
          step: 1.5,
        },
        params: {
          id: data.system_id,
        },
      });
    },
  });

  // 更新系统
  const {
    run: fetchSystemUpdate,
  } = useRequest(MetaManageService.fetchSystemUpdate, {
    defaultValue: [],
    onSuccess: () => {
      messageSuccess(t('已更新系统信息'));
      stepRef.value.previousStep();
    },
  });

  // 更新系统审计状态
  const {
    run: fetchSystemAuditStatusUpdate,
  } = useRequest(MetaManageService.fetchSystemAuditStatusUpdate, {
    defaultValue: [],
    onSuccess: () => {
      messageSuccess(t('系统新建成功'));
      router.push({
        query: {
          ...route.query,
          step: 2,
        },
        params: {
          id: readRouteSystemId(route),
        },
      });
    },
  });

  const {
    data: systemDetail,
    run: fetchSystemDetail,
  } = useRequest(MetaManageService.fetchSystemDetail, {
    defaultParams: [],
    defaultValue: new SystemModel(),
  });

  const stepComponents = (step: number | string) => {
    const steps = [Step1, Step2, Step3, Step4];
    // 确保step在1-4范围内，超出则返回最后一个组件
    const numStep = typeof step === 'string' ? Number(step) : step;
    const index = Math.min(Math.max(Math.floor(numStep), 1), steps.length) - 1;
    return steps[index];
  };

  // step 提交
  const handlerStep1Submit = () => {
    stepRef.value.handlerFormData();
  };

  const handlerValidates: (...args: unknown[]) => void = (data: unknown) => {
    if (typeof data !== 'object' || data === null) return;
    const formData = data as FormData;
    if (route.query.isNewSystem === 'true') {
      window.changeConfirm = false;
      if ('fromStep' in route.query) {
        fetchSystemUpdate({
          ...formData,
          system_id: route.params.id,
        });
      } else {
        fetchSystemCreated(formData);
      }
    } else {
      openAuditConfirm({
        kind: 'danger',
        title: t('确认接入该系统?'),
        metas: [{
          label: t('系统名称'),
          value: `${formData.name}(${formData.instance_id})`,
        }],
        description: t('当前系统为从“审计中心”接入，在审计中心所做的变更将会完全同步至权限中心，请确认后操作'),
        cancelText: t('取消'),
        confirmText: t('确定接入'),
        onConfirm() {
          window.changeConfirm = false;
          if ('systemId' in route.query) {
            fetchSystemAuditStatusUpdate({
              ...formData,
              system_id: readRouteSystemId(route),
            });
          } else {
            if ('fromStep' in route.query) {
              fetchSystemUpdate({
                ...formData,
                system_id: route.params.id,
              });
            } else {
              fetchSystemCreated(formData);
            }
          }
        },
      });
    }
  };

  const handlerStepSubmit = () => {
    router.push({
      query: {
        ...route.query,
        step: 1,
        fromStep: 1.5,
      },
    });
  };

  const handlerStep2Cancel = () => {
    stepRef.value.previousStep();
  };

  const handlerStep2Submit = () => {
    window.changeConfirm = false;
    if ('systemId' in route.query) {
      router.push({
        query: {
          ...route.query,
          step: 3,
        },
        params: {
          ...route.params,
        },
      });
    } else {
      stepRef.value.handlerSubmit();
    }
  };

  const handlerStep3Cancel = () => {
    router.push({
      query: {
        ...route.query,
        step: 2,
      },
    });
  };

  const handlerStep3Finish = () => {
    window.changeConfirm = false;
    router.push({
      query: {
        ...route.query,
        step: 4,
      },
    });
  };

  // 取消 - 从引导页返回引导页，从列表进入返回列表，其他返回 systemAccess
  const handlerCancel = () => {
    window.changeConfirm = false;
    openAuditConfirm({
      kind: 'leave',
      title: t('确认取消当前操作?'),
      description: t('已填写的内容将会丢失，请谨慎操作！'),
      cancelText: t('留在当前页'),
      confirmText: t('确认取消'),
      onConfirm() {
        if (route.query.fromLanding === 'true') {
          router.push({
            name: 'systemLandingPage',
            params: withSidebar.value ? { isShowSideBar: 'true', ...(route.params.id ? { id: route.params.id } : { id: sessionStorage.getItem('systemProjectId') }) } : {
              id: route.params.id || sessionStorage.getItem('systemProjectId'),
            },
          });
        } else if (route.query.fromList === 'true') {
          router.push({
            name: 'systemList',
          });
        } else {
          router.push({
            name: 'systemAccess',
            params: withSidebar.value ? { isShowSideBar: 'true' } : undefined,
          });
        }
      },
    });
  };

  const getIsDisabledBtn: (...args: unknown[]) => void = (val: unknown) => {
    if (typeof val === 'boolean') {
      isStep2Disabled.value = val;
    }
  };
  // 确定日志提交
  const isDataEnabled: (...args: unknown[]) => void = (val: unknown) => {
    if (typeof val === 'boolean') {
      isStep3Disabled.value = !val;
    }
  };

  window.changeConfirm = true;
  watch(() => route, () => {
    window.changeConfirm = true;

    const systemId = readRouteSystemId(route);
    if (systemId) {
      fetchSystemDetail({
        id: systemId,
      });
    }
  }, {
    deep: true,
    immediate: true,
  });
  // 监听侧边栏折叠/展开事件
  onMounted(() => {
    (onEvent as (type: string, handler: (...args: any[]) => void) => void)('menu-flod', (folded: boolean) => {
      isSideFolded.value = folded;
    });
  });
</script>

<style scoped lang="postcss">
.step {
  position: relative;
  width: 100vw;
  height: 100vh;

  /* max-height: 85vh; */

  /* overflow: auto; */
  background-color: var(--bk-theme-surface-subtle);
  transition: width .3s;

  &.with-sidebar {
    width: 100%;
    height: auto;
    background-color: transparent;
  }

  .step-head {
    position: relative;
    width: 100%;
    height: 52px;
    background-color: var(--bk-theme-surface-default);
    box-shadow: 0 3px 4px 0 #0000000a;

    .head-left {
      position: absolute;
      display: flex;
      height: 100%;
      margin-left: var(--bk-theme-space-24);
      align-items: center;

      .back-icon {
        font-size: 16px;
        color: var(--bk-theme-color-brand-2);
        cursor: pointer;
      }

      .back-icon-text {
        margin-left: var(--bk-theme-space-4);
        font-size: 16px;
        letter-spacing: 0;
        color: var(--bk-theme-text-strong);
      }
    }

    .cur-step {
      position: absolute;
      top: 50%;
      left: 50%;
      width: 40%;
      transform: translate(-50%, -50%);
    }


    .head-right {
      position: absolute;
      top: 50%;
      right: 30px;
      cursor: pointer;
      transform: translateY(-50%);

      .help-fill-icon {
        font-size: 16px;
        color: var(--bk-theme-color-brand-2);
      }

      .head-right-text {
        margin-left: var(--bk-theme-space-4);
        font-size: 14px;
        color: var(--bk-theme-color-brand-2);
      }
    }
  }

  .step-footer {
    position: fixed;
    right: 0;
    bottom: 0;
    width: 100vw;
    height: 48px;
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-border-default);

    .footer-btn {
      position: absolute;
      top: 50%;
      left: 20%;
      transform: translateY(-50%);

    }

    .footer-btn1-1 {
      position: absolute;
      top: 50%;
      left: 50%;
      transform: translate(-50%, -50%);
    }

    .footer-btn2 {
      position: absolute;
      top: 50%;
      left: 50%;
      transform: translate(-50%, -50%);
    }
  }

  .step-footer-with-sidebar {
    position: absolute;
    width: 100%;
  }
}

.ml10 {
  margin-left: var(--bk-theme-space-12);
}

.cur-step-with-sidebar {
  display: flex;
  width: 100%;
  height: 100%;
  align-items: center;
  justify-content: center;
}
</style>

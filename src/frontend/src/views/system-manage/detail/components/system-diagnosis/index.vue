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
  <bk-loading :loading="pageLoading">
    <!-- 有诊断报表时渲染面板 -->
    <div
      v-if="showPanel"
      class="system-diagnosis-panel-wrap">
      <div id="panel" />
    </div>
    <!-- 无报表时展示引导说明 -->
    <div
      v-else-if="!pageLoading"
      class="system-diagnosis-container">
      <div class="main-title">
        {{ t('系统诊断，向救火式风险修复说拜拜！') }}
        <span class="main-sub-title">
          {{ t('完成审计数据接入，一键体验系统诊断功能') }}
        </span>
      </div>
      <ul class="diagnostic-list">
        <li style="margin-bottom: 24px;">
          <div class="qa">
            <div class="q">
              {{ t('一、问：接入审计后不确定接入效果？') }}
            </div>
            <div class="a">
              {{ t('答：') }}
              <span class="blue">
                {{ t('系统诊断提供审计接入数据质量诊断，多维度诊断系统接入效果。') }}
              </span>
            </div>
          </div>
          <ol class="item-list">
            <li class="item">
              <div class="item-index">
                <span>1</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">{{ t('权限中心未纳管操作操作：') }} </span>
                {{ t('权限中心未纳管操作数 >0 表示该类 action_id 未在权限中心注册，请前往') }}
                <a
                  :href="configData.system_diagnosis?.iam_web_url"
                  target="_blank">
                  {{ configData.system_diagnosis?.iam_web_url }}
                </a>
                {{ t('调整相关系统接入配置；如符合系统设计，无需处理。') }}
              </div>
            </li>
            <li class="item">
              <div class="item-index">
                <span>2</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">{{ t('权限中心未纳管资源类型操作：') }}</span>
                {{ t('权限中心未纳管资源类型操作：权限中心未纳管操作数 >0 表示该类 action_id 未在权限中心注册，请前往') }}
                <a
                  :href="configData.system_diagnosis?.iam_web_url"
                  target="_blank">
                  {{ configData.system_diagnosis?.iam_web_url }}
                </a>
                {{ t('调整相关系统接入配置；如符合系统设计，无需处理。') }}
              </div>
            </li>
            <li class="item">
              <div class="item-index">
                <span>3</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">
                  {{ t('操作上报次数清单操作：') }}
                </span>
                {{ t('无上报操作代表本周期内没有该类操作的操作日志上报，请检查相关操作的日志落地上报功能，如为低频次操作，无需处理。') }}
              </div>
            </li>
            <li style="text-indent: 4em;">
              <img
                :src="index1Png"
                style="width: calc(100% - 4em)">
            </li>
          </ol>
        </li>

        <li>
          <div class="qa">
            <div class="qa-q">
              {{ t('二、问：系统日志分散，缺乏依赖平台数据对账，审计风险响应滞后怎么办？') }}
            </div>
            <div class="qa-a">
              {{ t('答：') }}
              <span class="blue">
                {{ t('系统诊断自动关联权限中心和用户管理等基础平台，专业安全人员提供安全审计策略，提前诊断自检，拒绝救火式安全风险修复。') }}
              </span>
            </div>
          </div>
          <ol class="item-list">
            <li class="item">
              <div class="item-index">
                <span>1</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">{{ t('资源类型上报次数清单操作：') }}</span>
                {{ t('无上报资源类型代表本周期内没有该类型资源的操作日志上报。请检查相关资源类型的日志落地上报功能，入围低频次操作，无需处理。') }}
              </div>
            </li>
            <li class="item">
              <div class="item-index">
                <span>2</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">{{ t('越权操作（含系统账号）操作：') }}</span>
                {{ t('通过操作日志与 IAM 权限数据对账，用户操作成功但权限不在 IAM 的权限记录中会统计为越权操作。可能原因如下：') }}
                <ul>
                  <li class="item-info-list-item">
                    {{ t('实际存在越权操作，请排查操作链路进行安全加固。') }}
                  </li>
                  <li class="item-info-list-item">
                    {{ t('操作日志上报错误，用户实际未成功操作，请排查相关问题进行修复。') }}
                  </li>
                  <li class="item-info-list-item">
                    {{ t('该用户为系统管理员角色，导致权限未在 IAM 记录，请忽略。') }}
                  </li>
                  <li class="item-info-list-item">
                    {{ t('系统账号未在 IAM 记录权限，暂时无需处理。') }}
                  </li>
                </ul>
              </div>
            </li>
            <li class="item">
              <div class="item-index">
                <span>3</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">{{ t('未识别用户操作次数操作：') }}</span>
                {{ t('未识别用户包括：') }}
                <ul>
                  <li class="item-info-list-item">
                    {{ t('已离职用户，请重点关注该类型操作，检查权限未过期原因。') }}
                  </li>
                  <li class="item-info-list-item">
                    {{ t('HR 数据中未记录的太湖账号、游梯账号等，') }}
                    <strong>{{ t('请注意避免跨环境透传引发安全风险。') }}</strong>
                  </li>
                  <li class="item-info-list-item">
                    {{ t('系统账号，如符合业务场景，请忽略。') }}
                  </li>
                </ul>
              </div>
            </li>
            <li class="item">
              <div class="item-index">
                <span>4</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">{{ t('外包用户操作次数操作：') }}</span>
                {{ t('外包用户操作次数仅统计，请结合业务使用场景和敏感等级关注该信息。') }}
                <div style="margin-top: 8px;">
                  {{ t('规范参考：互娱应用系统和敏感操作安全管理规范（文本）') }}
                  <a
                    :href="configData.system_diagnosis?.ieg_std_op_doc_url"
                    target="_blank">
                    {{ configData.system_diagnosis?.ieg_std_op_doc_url }}
                  </a>
                </div>
              </div>
            </li>
            <li class="item">
              <div class="item-index">
                <span>5</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">{{ t('子公司操作次数操作：') }}</span>
                {{ t('子公司操作次数仅统计，请结合业务使用场景和敏感等级关注该信息。') }}
                <div style="margin-top: 8px;">
                  {{ t('规范参考：互娱应用系统和敏感操作安全管理规范（文本）') }}
                  <a
                    :href="configData.system_diagnosis?.ieg_std_op_doc_url"
                    target="_blank">
                    {{ configData.system_diagnosis?.ieg_std_op_doc_url }}
                  </a>
                </div>
              </div>
            </li>
            <li class="item">
              <div class="item-index">
                <span>6</span>
              </div>
              <div class="item-info">
                <span class="item-info-title">{{ t('正式员工（非外包子公司）操作次数 TOP20 操作：') }}</span>
                {{ t('正式员工操作次数仅统计，请结合业务使用场景和敏感等级关注该信息。') }}
                <div style="margin-top: 8px;">
                  {{ t('规范参考：互娱应用系统和敏感操作安全管理规范（文本）') }}
                  <a
                    :href="configData.system_diagnosis?.ieg_std_op_doc_url"
                    target="_blank">
                    {{ configData.system_diagnosis?.ieg_std_op_doc_url }}
                  </a>
                </div>
              </div>
            </li>
            <li style="text-indent: 4em;">
              <img
                :src="index2Png"
                style="width: calc(100% - 4em)">
            </li>
            <li style="text-indent: 4em;">
              <img
                :src="index3Png"
                style="width: calc(100% - 4em)">
            </li>
          </ol>
        </li>
      </ul>
    </div>
  </bk-loading>
</template>
<script setup lang="ts">
  import { computed, nextTick, onMounted, onUnmounted, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute } from 'vue-router';

  import RootManageService from '@service/root-manage';
  import StatementManageService from '@service/statement-manage';

  import IamApplyDataModel from '@model/iam/apply-data';
  import SystemModel from '@model/meta/system';
  import ConfigModel from '@model/root/config';

  import index1Png from '@images/index-1.png?inline';
  import index2Png from '@images/index-2.png?inline';
  import index3Png from '@images/index-3.png?inline';

  import useEventBus from '@/hooks/use-event-bus';
  import useMessage from '@/hooks/use-message';
  import useRequest from '@/hooks/use-request';

  interface Error {
    data: Record<string, any>,
    message: string,
    status: number
  }

  interface Props {
    data: SystemModel;
  }

  const props = defineProps<Props>();

  const { t } = useI18n();
  const route = useRoute();
  const { messageError } = useMessage();
  const {  emit } = useEventBus();

  const systemId = computed(() => (
    (route.params.id as string) || props.data?.system_id || ''
  ));

  const loadScript = (src: string) => new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = src;
    script.onload = () => resolve(script);
    script.onerror = () => reject(new Error(`Failed to load script: ${src}`));
    document.head.appendChild(script);
  });
  let app: any;

  const handleError = (_type: 'dashboard' | 'chart' | 'action' | 'others', err: Error) => {
    if (err.data.code === '9900403') {
      const iamResult = new IamApplyDataModel(err.data.data || {});
      // 页面展示没权限提示
      emit('permission-page', iamResult);
    } else {
      messageError(err.message);
    }
  };

  const destroyApp = () => {
    if (app) {
      app.unmount?.();
      app = null;
    }
  };

  const init = async () => {
    const panelId = menuData.value?.[0]?.id;
    const panelEl = document.querySelector('#panel');
    if (!panelId || !panelEl || !systemId.value) {
      return;
    }
    try {
      if (!window.BkVisionSDK) {
        await loadScript('https://staticfile.qq.com/bkvision/pbb9b207ba200407982a9bd3d3f2895d4/latest/main.js');
      }
      destroyApp();
      app = await window.BkVisionSDK.init(
        '#panel',
        panelId,
        {
          apiPrefix: `${window.PROJECT_CONFIG.AJAX_URL_PREFIX}/bkvision/`,
          chartToolMenu: [
            { type: 'tool', id: 'fullscreen', build_in: true },
            { type: 'tool', id: 'refresh', build_in: true },
            { type: 'menu', id: 'excel', build_in: true },
          ],
          constants: {
            system_id: systemId.value,
            scope_type: 'system',
            scope_id: systemId.value,
          },
          handleError,
        },
      );
    } catch (error) {
      console.error(error);
    }
  };

  const {
    data: menuData,
    loading: menuLoading,
    run: fetchMenuList,
  } = useRequest(StatementManageService.fetchMenuList, {
    defaultValue: [],
  });

  const {
    data: configData,
    run: fetchConfig,
  } = useRequest(RootManageService.config, {
    defaultValue: new ConfigModel(),
  });

  /** 有系统 ID 且已拉到诊断报表时展示面板 */
  const showPanel = computed(() => (
    Boolean(systemId.value) && !menuLoading.value && (menuData.value?.length > 0)
  ));

  const pageLoading = computed(() => (
    !systemId.value || menuLoading.value
  ));

  const loadDiagnosisPanel = () => {
    if (!systemId.value) return;
    fetchMenuList({
      scenario: 'per_app',
      scope_id: systemId.value,
      scope_type: 'system',
    });
  };

  // 系统就绪后拉取诊断报表
  watch(systemId, (id) => {
    if (id) {
      loadDiagnosisPanel();
    }
  }, {
    immediate: true,
  });

  // 面板 DOM 就绪后再初始化 SDK，避免竞态导致空白
  watch(showPanel, (visible) => {
    if (!visible) {
      destroyApp();
      return;
    }
    nextTick(() => {
      init();
    });
  });

  onMounted(() => {
    fetchConfig();
  });

  onUnmounted(() => {
    destroyApp();
  });
</script>
<style scoped lang="postcss">
  .system-diagnosis-panel-wrap {
    width: 100%;
    min-height: calc(100vh - 280px);
  }

  .system-diagnosis-container {
    padding: var(--bk-theme-space-24);
    background: var(--bk-theme-surface-default);
    border-radius: 0 var(--bk-theme-card-radius) var(--bk-theme-card-radius) var(--bk-theme-card-radius);

    .main-title {
      font-size: 24px;
      font-weight: 700;
      letter-spacing: 0;
      color: var(--bk-theme-text-strong);

      .main-sub-title {
        margin-left: var(--bk-theme-space-16);
        font-size: 18px;
        font-weight: normal;
        letter-spacing: 0;
        color: var(--bk-theme-text-strong);
      }
    }

    .diagnostic-list {
      margin-top: var(--bk-theme-space-32);

      .qa {
        font-size: 18px;
        font-weight: 700;
        line-height: 26px;

        .qa-a {
          text-indent: 2em;

          .blue {
            color: var(--bk-theme-color-brand-2);
          }
        }
      }

      .item-list {
        margin-top: var(--bk-theme-space-12);
        font-size: 16px;

        .item {
          display: flex;
          margin: var(--bk-theme-space-16) 0;
          line-height: 24px;

          .item-index {
            text-indent: 4em;

            span {
              padding: 0 5.2px;
              margin-right: var(--bk-theme-space-8);
              font-size: 14px;
              color: var(--bk-theme-surface-default);
              background: var(--bk-theme-color-brand-2);
              border-radius: 50%;
            }
          }

          .item-info-title {
            font-weight: 700;
          }

          .item-info-list-item {
            margin: var(--bk-theme-space-8) 0;

            &::before {
              display: inline-block;
              width: 8px;
              height: 8px;background-color: var(--bk-theme-border-default); /* 设置项目符号的颜色 */
              border-radius: 50%;
              content: ''; /* 使用项目符号 */
            }
          }
        }
      }
    }
  }
</style>

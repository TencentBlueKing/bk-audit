/*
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
*/

// eslint-disable-next-line simple-import-sort/imports
import { createApp } from 'vue';
import Aegis from 'aegis-web-sdk';
import BkuiVue from 'bkui-vue';
import { bkTooltips } from 'bkui-vue/lib/directives';
import JsonViewer from 'vue-json-viewer';
import RootManageService from '@service/root-manage';
import EntryManageService from '@service/entry-manage';

import ApplyPermissionCatch from '@components/apply-permission/catch.vue';
import AuditForm from '@components/audit-form/index.vue';
import AuditIcon from '@components/audit-icon';
import AuditPopconfirm from '@components/audit-popconfirm/index.vue';
import AuditRouterView from '@components/audit-router-view/index.vue';
import AuditSideslider from '@components/audit-sideslider/index.vue';
import AuditUserDisplay from '@components/audit-user-display/index.vue';
import AuditUserNames from '@components/audit-user-display/names.vue';
import AuditUserSelectorTenant from '@components/audit-user-selector-tenant/index.vue';
import AuthButton from '@components/auth/button.vue';
import AuthComponent from '@components/auth/component';
import AuthOption from '@components/auth/option.vue';
import AuthRouterLink from '@components/auth/router-link.vue';
import AuthSwitch from '@components/auth/switch.vue';
import AuthCollapsePanel from '@components/audit-collapse-panel/index.vue';
import DatePicker from '@blueking/date-picker';
import RelationShip from '@components/relation-ship/index.vue';
import RenderList from '@components/render-list/index.vue';
import TdesignList from '@components/tdesign-list/index.vue';
import RenderSensitivityLevel from '@components/render-sensitivity-level/index.vue';
import ScrollFaker from '@components/scroll-faker/index.vue';
import Skeleton from '@components/skeleton/index.vue';
import SkeletonLoading from '@components/skeleton-loading/index.vue';
import TableSkeleton from '@components/table-skeleton/index.vue';
import SmartAction from '@components/smart-action/index.vue';
import SelectVerify from '@components/select-verify/index.vue';
import SearchBox from '@components/search-box/index.vue';

import { useCheckVersion } from '@utils/assist/check-version';
import { warmAgents } from '@utils/assist/ping-agent';
import { installTagOverflowTips } from '@utils/assist/tag-overflow-tips';
import { configureTenantDisplayName } from '@utils/assist/tenant-display-name';
import WaterMark from '@utils/assist/water-mark';
import { configWithoutRumToken, initRum, readRumStartup } from '@utils/rum';

import cursor from '@directives/cursor';

import createRouter from '@router/index';

import i18n from '@language/index.js';

import App from './app.vue';
import Exception from './exception.vue';

import BkTrace from '@blueking/bk-trace-core';

import 'tippy.js/dist/tippy.css';
import 'tippy.js/themes/light.css';
import 'bkui-vue/dist/style.variable.css';
import '@lib/bk-icon/style.css';
import '@lib/bk-icon/iconcool.js';
import '@blueking/notice-component/dist/style.css';
import '@blueking/date-picker/vue3/vue3.css';
import 'tdesign-vue-next/es/table/style/index.css';
import 'tdesign-vue-next/es/pagination/style/index.css';
import '@blueking/tdesign-ui/vue3/index.css';
import '@/css/tokens.css';
import '@/css/reset.css';
import '@/css/common.css';
import '@/css/theme/index.css';

window.changeConfirm = false;

RootManageService.config()
  .then(async (config) => {
    // Establish the login session before starting other requests that also use it.
    const [data] = await Promise.all([EntryManageService.watermark(), RootManageService.getUserPermission()]);
    // 后台非阻塞初始化多租户用户名组件，避免弱网下动态分包延迟拖慢首屏挂载
    void configureTenantDisplayName(config.tenant_config);
    const BKApp = createApp(App);
    const rumStartup = readRumStartup(config.rum);
    sessionStorage.setItem('BK_AUDIT_CONFIG', JSON.stringify(configWithoutRumToken(config)));
    BKApp.use(BkuiVue);
    BKApp.use(i18n);
    BKApp.use(JsonViewer);
    const router = createRouter(config);
    BKApp.use(router);

    BKApp.component('ApplyPermissionCatch', ApplyPermissionCatch);
    BKApp.component('AuditForm', AuditForm);
    BKApp.component('AuditIcon', AuditIcon);
    BKApp.component('AuditPopconfirm', AuditPopconfirm);
    BKApp.component('AuditRouterView', AuditRouterView);
    BKApp.component('AuditSideslider', AuditSideslider);
    BKApp.component('AuditUserDisplay', AuditUserDisplay);
    BKApp.component('AuditUserNames', AuditUserNames);
    BKApp.component('AuditUserSelectorTenant', AuditUserSelectorTenant);
    BKApp.component('AuthButton', AuthButton);
    BKApp.component('AuthComponent', AuthComponent);
    BKApp.component('AuthOption', AuthOption);
    BKApp.component('AuthSwitch', AuthSwitch);
    BKApp.component('AuthRouterLink', AuthRouterLink);
    BKApp.component('AuthCollapsePanel', AuthCollapsePanel);
    BKApp.component('RelationShip', RelationShip);
    BKApp.component('RenderList', RenderList);
    BKApp.component('TdesignList', TdesignList);
    BKApp.component('RenderSensitivityLevel', RenderSensitivityLevel);
    BKApp.component('ScrollFaker', ScrollFaker);
    BKApp.component('AuditSkeleton', Skeleton);
    BKApp.component('SkeletonLoading', SkeletonLoading);
    BKApp.component('TableSkeleton', TableSkeleton);
    BKApp.component('SmartAction', SmartAction);
    BKApp.component('DatePicker', DatePicker);
    BKApp.component('SelectVerify', SelectVerify);
    BKApp.component('SearchBox', SearchBox);

    BKApp.directive('bk-tooltips', bkTooltips);
    BKApp.directive('cursor', cursor);
    installTagOverflowTips();

    // TAM前端监控
    setTimeout(() => {
      if (config.aegis_id) {
        new Aegis({
          id: config.aegis_id, // 项目ID，即上报id
          uin: '', // 用户唯一 ID（可选）
          reportApiSpeed: true, // 接口测速
          reportAssetSpeed: true, // 静态资源测速
        });
      }
      // 登录后预热 agents（地址来自 Entry.agent_auth，失败不阻断业务）
      if (config.feature_toggle?.ai_capability !== false && config.agent_auth?.agents?.length) {
        warmAgents(config.agent_auth.agents);
      }
    });

    // 水印
    if (data.enabled) {
      WaterMark(data.watermark.items[0].data);
    }
    if (config.metric?.metric_report_trace_url) {
      BKApp.use(BkTrace, {
        url: config.metric.metric_report_trace_url,
        appCode: config.app_code,
        appVersion: config.static_version,
        spaceID: '',
        spaceType: '',
      });
    }

    let rum: ReturnType<typeof initRum> | undefined;
    if (rumStartup) {
      try {
        rum = initRum(router, rumStartup, config.username);
        await rum.start();
      } catch (error) {
        console.warn('[bk-rum-web] start failed', error);
      }
    }

    BKApp.mount('#app');

    if (rum) {
      try {
        await router.isReady();
        await rum.flush();
      } catch (error) {
        console.warn('[bk-rum-web] flush failed', error);
      }
    }
    if (import.meta.env.PROD) {
      useCheckVersion();
    }
  })
  .catch((e) => {
    // 如果是未登录，直接跳去登录；避免页面出现一闪错误组件的情况
    if (e.code === 401) {
      return;
    }
    const BKApp = createApp(Exception);

    BKApp.use(BkuiVue);
    BKApp.use(i18n);

    BKApp.mount('#app');
  });

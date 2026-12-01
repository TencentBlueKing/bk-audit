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
import {
  computed,
  type MaybeRefOrGetter,
  ref,
  toValue,
  watch,
} from 'vue';

import RiskWhitelistService from '@service/risk-whitelist';

import type { WhitelistType } from '@model/risk-whitelist/whitelist';

import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

type SceneListItem = {
  id?: string | number;
  scene_id?: string | number;
  permission?: {
    manage_scene?: boolean;
  };
};

const readManagePlatform = () => {
  try {
    const permission = JSON.parse(sessionStorage.getItem('userScenePermission') || '{}');
    return permission.manage_platform === true;
  } catch {
    return false;
  }
};

const readCachedSceneList = (): SceneListItem[] => {
  try {
    const list = JSON.parse(localStorage.getItem('scene-system-selector:sceneList') || '[]');
    return Array.isArray(list) ? list : [];
  } catch {
    return [];
  }
};

const normalizeSceneId = (sceneId?: string | number | null) => {
  const value = String(sceneId ?? '').trim();
  return value || '';
};

const resolveSceneId = (sceneId?: string | number | null) => {
  const explicit = normalizeSceneId(sceneId);
  if (explicit) return explicit;
  return normalizeSceneId(getSceneSystemParams().scope_id);
};

/**
 * 与白名单菜单一致：平台管理员，或「指定场景」具备 manage_scene。
 * 不再用全局 userRole.scene_admin（任意场景管理权都会误判）。
 */
const canManageTargetScene = (sceneId?: string | number | null) => {
  if (readManagePlatform()) return true;
  const targetId = normalizeSceneId(sceneId);
  if (!targetId) return false;
  const current = readCachedSceneList().find(item => (
    String(item.id ?? '') === targetId || String(item.scene_id ?? '') === targetId
  ));
  return current?.permission?.manage_scene === true;
};

/**
 * 后端口径：
 * - 纯误报加白：任何权限都不再标记误报；场景管理员关单，非场景管理员不关单
 * - 标记误报并同时加白（withMisreport）：仍会按误报关单
 * - 冒险加白：非直接生效时审批通过后再关单
 */
export const getWhitelistApplyHint = (
  type: WhitelistType,
  directActivate: boolean,
  withMisreport = false,
) => {
  // directActivate 由调用方按预检 can_auto_approve 传入
  if (directActivate) return '';
  // 标记误报 + 同时加白：仍会误报关单
  if (withMisreport) {
    return '提交后将按误报关闭当前风险单，加白规则待场景管理员审批通过后生效。';
  }
  // 纯误报加白：不误报；非场景管理员不关单，只提示待审批生效
  if (type === 'false_positive') {
    return '提交后工单进入加白审批中，加白规则待场景管理员审批通过后生效。';
  }
  return '提交后工单进入加白审批中，场景管理员通过后生效并关单。';
};

export const getWhitelistApplySuccess = (type: WhitelistType, directActivate: boolean) => {
  if (directActivate) {
    return type === 'false_positive'
      ? '已关单，白名单已生效'
      : '白名单已生效';
  }
  // 误报加白非场景管理员：不关单、不误报
  return '加白申请已提交';
};

export const getWhitelistRiskCloseImpact = (type: WhitelistType, directActivate: boolean) => {
  // 误报加白：有场景管理权才关单（不标误报）；无权限不关单，确认框不展示本条
  if (type === 'false_positive') {
    return directActivate ? '当前风险单将关闭。' : '';
  }
  if (directActivate) {
    return '确认后当前风险单将立即关闭。';
  }
  return '审批通过后当前风险单将关闭。';
};

export const getWhitelistEffectImpact = (type: WhitelistType, directActivate: boolean) => {
  if (directActivate) {
    return '确认后立即生效。后续命中该匹配范围的风险将不再生成新单，已有风险单不再追加事件。';
  }
  if (type === 'false_positive') {
    return '加白规则待审批通过后生效。后续命中该匹配范围的风险将不再生成新单，已有风险单不再追加事件。';
  }
  return '审批通过后白名单生效。后续命中该匹配范围的风险将不再生成新单，已有风险单不再追加事件。';
};

/** 风险单冒险加白 + 场景管理员直接生效：合并关单与生效说明 */
export const getWhitelistAdventureAdminImpact = () => (
  '确认后立即关单并生效。后续命中该匹配范围的风险将不再生成新单，已有风险单不再追加事件。'
);

/**
 * 后端预检接口发布且 path 确认后改为 true，才会真正请求。
 * 关闭时不打接口，can_auto_approve 固定 false（确认文案走「审批后生效」）。
 */
const USE_AUTO_APPROVE_PRECHECK = false;

/**
 * isAdmin：菜单/能力相关，仍按 manage_platform / manage_scene。
 * isDirectActivate：二次确认文案，以后端预检 can_auto_approve 为准（与自动过单一致）。
 * sceneId 优先用调用方传入（风险所属场景）；未传时回落到当前场景选择器。
 */
export default function useWhitelistRoleText(
  sceneId?: MaybeRefOrGetter<string | number | null | undefined>,
) {
  const resolvedSceneId = computed(() => resolveSceneId(toValue(sceneId)));
  const isAdmin = computed(() => canManageTargetScene(resolvedSceneId.value));
  const canAutoApprove = ref(false);
  let fetchSeq = 0;
  let inflight: Promise<void> = Promise.resolve();

  const fetchAutoApprove = (sceneIdValue: string) => {
    const seq = ++fetchSeq;
    canAutoApprove.value = false;
    if (!USE_AUTO_APPROVE_PRECHECK || !/^\d+$/.test(sceneIdValue)) {
      inflight = Promise.resolve();
      return inflight;
    }
    inflight = RiskWhitelistService.checkAutoApprove(sceneIdValue)
      .then((data) => {
        if (seq !== fetchSeq) return;
        canAutoApprove.value = data.can_auto_approve === true;
      })
      .catch(() => {
        if (seq !== fetchSeq) return;
        canAutoApprove.value = false;
      });
    return inflight;
  };

  watch(resolvedSceneId, (id) => {
    fetchAutoApprove(id);
  }, { immediate: true });

  /** 确认框打开前调用，避免文案先按 false 闪一下或误判 */
  const whenAutoApproveReady = () => {
    fetchAutoApprove(resolvedSceneId.value);
    return inflight;
  };

  const isDirectActivate = computed(() => canAutoApprove.value);
  const text = computed(() => (isDirectActivate.value
    ? {
      method: '加入白名单',
      together: '同时加入白名单',
      confirmTitle: '确定加入白名单？',
      confirmOk: '确定加白',
      misreportAlertTail: '请同时加入白名单',
      misreportSuccess: '已标记误报，白名单已生效',
      applySuccess: '白名单已生效',
      applyHint: getWhitelistApplyHint('risk_acceptance', true),
    }
    : {
      method: '申请加白',
      together: '同时申请加白',
      confirmTitle: '确认提交加白申请？',
      confirmOk: '提交申请',
      misreportAlertTail: '请同时申请加白',
      misreportSuccess: '已标记误报，加白申请已提交',
      applySuccess: '加白申请已提交',
      applyHint: getWhitelistApplyHint('risk_acceptance', false),
    }));
  return {
    isAdmin,
    isDirectActivate,
    text,
    whenAutoApproveReady,
  };
}

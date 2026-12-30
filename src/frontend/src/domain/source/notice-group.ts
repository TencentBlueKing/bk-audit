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
import type NoticeGroupsModel from '@model/notice/notice-group';
import type { NoticeMember, WecomGroupBinding } from '@model/notice/notice-protocol';

import Request, {
  type IRequestPayload,
  type IRequestResponsePaginationData,
} from '@utils/request';

import ModuleBase from './module-base';

import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

class NoticeGroup extends ModuleBase {
  constructor() {
    super();
    this.module = '/api/v1/notice_groups';
  }
  // 消息类型
  getMsgType() {
    return Request.get('/api/v1/notice/msg_type/');
  }

  // 获取通知组列表
  getGroupList(params: {
    page?: number,
    page_size?: number
    /** 传 null/空字符串表示不传 scene_id（全局策略等） */
    scene_id?: string | number | null;
    keyword?: string;
    group_id?: string | number;
    group_name?: string;
    description?: string;
    member?: string;
    notice_config?: string;
    strategy_id?: string | number;
    updated_by?: string;
    order_field?: string;
    order_type?: string;
  }, payload = {} as IRequestPayload) {
    const paramsInfo: Record<string, any> = {
      ...params,
    };
    if (params.scene_id === null || params.scene_id === '') {
      // 显式不传场景
      delete paramsInfo.scene_id;
    } else if (params.scene_id === undefined) {
      // 未传时回退当前场景
      paramsInfo.scene_id = getSceneSystemParams().scope_id;
    }
    return Request.get<IRequestResponsePaginationData<NoticeGroupsModel>>(`${this.module}/`, {
      params: paramsInfo,
      payload,
    });
  }
  // 新建通知组
  addGroup(params: {
    group_name: string;
    group_member: Array<string | NoticeMember>,
    notice_config: Array<{
      msg_type: string;
    }>;
    description: string;
    scene_id: string | number;
    wecom_groups?: WecomGroupBinding[];
  }) {
    return Request.post(`${this.module}/`, {
      params,
    });
  }

  // 获取通知组下拉列表
  getGroupSelectList(params?: { scene_id?: string | number; exclude_email_only?: boolean }) {
    const query: Record<string, string | number | boolean> = {};
    const sceneId = params?.scene_id ?? getSceneSystemParams().scope_id;
    if (sceneId !== undefined && sceneId !== null && sceneId !== '') {
      query.scene_id = sceneId;
    }
    if (params?.exclude_email_only) {
      query.exclude_email_only = true;
    }
    return Request.get<Array<{
      id: string;
      name: string;
      is_system?: boolean;
      notice_config?: Array<{ msg_type: string }>;
    }>>(`${this.module}/all/`, {
      params: query,
    });
  }

  // 获取通知组引用策略候选
  getReferencedStrategies(params?: { scene_id?: string | number }) {
    const query: Record<string, string | number> = {};
    const sceneId = params?.scene_id ?? getSceneSystemParams().scope_id;
    if (sceneId !== undefined && sceneId !== null && sceneId !== '') {
      query.scene_id = sceneId;
    }
    return Request.get<Array<{
      id: string | number;
      name: string;
    }>>(`${this.module}/referenced_strategies/`, {
      params: query,
    });
  }

  // 获取通知组详情
  getGroupDetail(params: {
    group_id: string
  }) {
    return Request.get<NoticeGroupsModel>(`${this.module}/${params.group_id}/`, {
      params,
    });
  }

  // 更新通知组
  updateGroup(params: {
    group_id: number | string;
    group_name: string;
    group_member: Array<string | NoticeMember>;
    notice_config: Array<{ msg_type: string }>;
    description: string;
    wecom_groups?: WecomGroupBinding[];
  }) {
    return Request.put(`${this.module}/${params.group_id}/`, {
      params,
    });
  }

  // 更新通知组
  deleteGroup(params: {
    group_id: number
  }) {
    return Request.delete(`${this.module}/${params.group_id}/`, {
      params,
    });
  }
}
export default new NoticeGroup();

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


import NoticeGroupsModel from '@model/notice/notice-group';
import {
  toNoticeMember,
  type NoticeMember,
  type WecomGroupBinding,
} from '@model/notice/notice-protocol';

import NoticeGroupSource from '../source/notice-group';

import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

export default {

  /**
   * @desc 获取消息类型
   */
  fetchMsgType() {
    return NoticeGroupSource.getMsgType()
      .then(({ data }) => data);
  },
  /**
   * @desc 获取通知组列表
   */
  fetchGroupList(params: {
    page?: number,
    page_size?: number,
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
  }) {
    return NoticeGroupSource.getGroupList(
      params,
      {
        permission: 'page',
      },
    )
      .then(({ data }) =>  ({
        ...data,
        total: data.total ?? (data as { count?: number }).count ?? 0,
        results: data.results.map(item => new NoticeGroupsModel(item)),
      }));
  },
  /**
   * @desc 新建通知组
   */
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
    return NoticeGroupSource.addGroup({
      ...params,
      group_member: (params.group_member || []).map(item => toNoticeMember(item)),
      scene_id: getSceneSystemParams().scope_id,
    })
      .then(({ data }) => data);
  },
  /**
   * @desc 获取通知组下拉列表
   */
  fetchGroupSelectList(params?: { scene_id?: string | number; exclude_email_only?: boolean }) {
    return NoticeGroupSource.getGroupSelectList(params)
      .then(({ data }) => (data || []).map(item => ({
        id: item.id,
        name: item.name,
      })));
  },
  /**
   * @desc 获取通知组引用策略候选
   */
  fetchReferencedStrategies(params?: { scene_id?: string | number }) {
    return NoticeGroupSource.getReferencedStrategies(params)
      .then(({ data }) => (data || []).map(item => ({
        id: String(item.id),
        name: item.name,
      })));
  },

  /**
   * @desc 获取通知组下拉列表
   */
  getGroupDetail(params: {
    group_id :string
  }) {
    return NoticeGroupSource.getGroupDetail(params)
      .then(({ data }) => new NoticeGroupsModel(data));
  },
  /**
   * @desc 获取通知组下拉列表
   */
  updateGroup(params: {
    group_id: number | string;
    group_name: string;
    group_member: Array<string | NoticeMember>;
    notice_config: Array<{ msg_type: string }>;
    description: string;
    wecom_groups?: WecomGroupBinding[];
  }) {
    return NoticeGroupSource.updateGroup({
      ...params,
      group_member: (params.group_member || []).map(item => toNoticeMember(item)),
    })
      .then(({ data }) => data);
  },

  /**
   * @desc 获取通知组下拉列表
   */
  deleteGroup(params: {
    group_id:number
  }) {
    return NoticeGroupSource.deleteGroup(params)
      .then(({ data }) => data);
  },
};

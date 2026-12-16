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
import AppInfoModel from '@model/meta/app-info';
import RetrieveUserModel from '@model/meta/retrieve-user';
import SystemModel from '@model/meta/system';
import SystemActionModel from '@model/meta/system-action';
import SystemResourceTypeModel from '@model/meta/system-resource-type';
import SystemResourceTypeTree from '@model/meta/system-resource-type-tree';
import UserModel from '@model/meta/user';

import { readStoredAuditConfig } from '@utils/feature-toggle';

import MetaManageSource, { type SystemSearchParams } from '../source/meta-manage';

export default {
  /**
   * @desc 获取全局配置
   */
  fetchGlobals() {
    return MetaManageSource.getGlobals({}, {
      cache: true,
    })
      .then(({ data }) => data);
  },
  /**
   * @desc 获取全局字典
   */
  fetchGlobalChoices() {
    return MetaManageSource.getGlobalChoices({}, {
      cache: true,
    })
      .then(({ data }) => data);
  },
  /**
   * @desc 根据特性id获取特性开关
   * @param { String } feature_id
   */
  fetchFeature(params: {feature_id: string}) {
    return MetaManageSource.getFeature(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取 Namespace 列表
   */
  fetchNamespaceList() {
    return MetaManageSource.getAllNamespace()
      .then(({ data }) => data);
  },
  /**
   * @desc 创建系统
   * @param { String } action_ids
   */
  fetchSystemCreated(params:{
      instance_id: string;
      name: string;
      name_en?: string;
      clients: string[];
      description?: string;
      callback_url?: string;
      managers: string[]
    }) {
    return MetaManageSource.createdSysetem(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 更新系统
   * @param { String } action_ids
   */
  fetchSystemUpdate(params:{
      system_id: string;
      name: string;
      name_en?: string;
      clients: string[];
      description?: string;
      callback_url?: string;
      managers: string[]
    }) {
    return MetaManageSource.updateSysetem(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取系统列表
   * @param { Object } params
   */
  fetchSystemList(params:
    {
      page:number,
      page_size: number,
      keyword?: string,
      audit_status: string,
      filter_actions?: string,
    }) {
    const finalParams = { ...params };
    if (!finalParams.filter_actions) {
      try {
        const permissionStr = sessionStorage.getItem('userScenePermission');
        if (permissionStr) {
          const permission = JSON.parse(permissionStr);
          if (permission.manage_platform) {
            finalParams.filter_actions = 'view_system,edit_system';
          } else {
            const actions: string[] = [];
            if (permission.view_system) {
              actions.push('view_system');
            }
            if (permission.edit_system) {
              actions.push('edit_system');
            }
            if (actions.length > 0) {
              finalParams.filter_actions = actions.join(',');
            }
          }
        }
      } catch (e) {
        // 解析失败，不传 filter_actions
      }
    }
    return MetaManageSource.getAllSysetem(finalParams, {
      permission: 'page',
    }).then(({ data }) => ({
      ...data,
      results: data.results.map(result => new SystemModel(result)),
    }));
  },
  /**
   * @desc 获取系统列表(All)
   * @param { String } action_ids
   */
  fetchSystemWithAction(params: {
    action_ids?: string;
    audit_status__in?: string;
    namespace?: string;
    order_type?: string;
    sort_keys?: string;
    with_favorite?: boolean;
    with_system_status?: boolean;
    scope_id?: string;
    scope_type?: string;
  }) {
    return MetaManageSource.getAllSysetemByActionId(params, {
      permission: 'page',
    })
      .then(({ data }) => data);
  },
  /**
   * @desc 获取系统详情
   * @param { String } id
   */
  fetchSystemDetail(params: Record<'id', string>) {
    return MetaManageSource.getSysetemById(params, {
      permission: 'page',
    })
      .then(({ data }) => new SystemModel(data));
  },
  /**
   * @desc 操作列表
   * @param { String } id
   */
  fetchSystemActionList(params: Record<'id', string>) {
    return MetaManageSource.getAllActionBySysetemId(params, {
      permission: 'page',
    })
      .then(({ data }) => data.map(item => new SystemActionModel(item)));
  },
  /**
   * @desc 操作列表(搜索)
   * @param { String } system_ids
   */
  fetchBatchSystemActionList(params: SystemSearchParams = {}) {
    return MetaManageSource.getBatchActionBySystemIds(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 删除操作
   * @param { String } unique_id
   */
  deleteAction(params: Record<'unique_id', string>) {
    return MetaManageSource.deleteAction(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取操作
   * @param { String } unique_id
   */
  fetchActionByUniqueId(params: Record<'unique_id', string>) {
    return MetaManageSource.getActionByUniqueId(params)
      .then(({ data }) => new SystemActionModel(data));
  },
  /**
   * @desc 新建操作
   * @param { Object } params
   */
  createAction(params: Record<string, any>) {
    return MetaManageSource.createAction(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 批量新建操作
   * @param { Object } params
   */
  batchCreateAction(params: Record<string, any>) {
    return MetaManageSource.batchCreateAction(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 更新操作
   * @param { Object } params
   */
  updateAction(params: Record<string, any>) {
    return MetaManageSource.updateAction(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 资源类型列表
   * @param { String } id
   */
  fetchSysetemResourceTypeList(params: Record<'id', string>) {
    return MetaManageSource.getAllResourceTypeBySysetemId(params, {
      permission: 'page',
    })
      .then(({ data }) => data.map(item => new SystemResourceTypeModel(item)));
  },
  /**
   * @desc 资源类型列表(搜索)
   * @param { String } system_ids
   */
  fetchBatchSystemResourceTypeList(params: SystemSearchParams = {}) {
    return MetaManageSource.getBatchResourceTypeBySysetemIds(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 删除资源类型
   * @param { String } unique_id
   */
  deleteResourceType(params: Record<'unique_id', string>) {
    return MetaManageSource.deleteResourceType(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取资源类型
   * @param { String } unique_id
   */
  fetchResourceTypeByUniqueId(params: Record<'unique_id', string>) {
    return MetaManageSource.getResourceTypeByUniqueId(params)
      .then(({ data }) => new SystemResourceTypeModel(data));
  },
  /**
   * @desc 获取父级资源
   * @param { String } system_ids
   */
  fetchParentResourceType(params: Record<'system_id', string>) {
    return MetaManageSource.getParentResourceType(params)
      .then(({ data }) => data.map(item => new SystemResourceTypeTree(item)));
  },
  /**
   * @desc 新建资源
   * @param { Object } params
   */
  createResourceType(params: Record<string, any>) {
    return MetaManageSource.createResourceType(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 批量新建资源
   * @param { Object } params
   */
  batchCreateResourceType(params: Record<string, any>) {
    return MetaManageSource.batchCreateResourceType(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 更新资源
   * @param { Object } params
   */
  updateResourceType(params: Record<string, any>) {
    return MetaManageSource.updateResourceType(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取用户列表
   * @param { Object } params
   */
  fetchUserList(params: { fuzzy_lookups?: string; page?: number; page_size?: number } = {}) {
    const config = readStoredAuditConfig().tenant_config;
    const keyword = params.fuzzy_lookups?.trim();
    if (config?.BKPAAS_MULTI_TENANT_MODE === true) {
      if (!keyword) {
        return Promise.resolve({ count: 0, results: [] as UserModel[] });
      }
      return MetaManageSource.searchTenantUsers(config, keyword)
        .then(users => ({
          count: users.length,
          results: users.map(UserModel.fromTenantUser),
        }));
    }
    return MetaManageSource.getAllUser(params)
      .then(({ data }) => ({
        count: data.count,
        results: data.results.map(item => new UserModel(item)),
      }));
  },
  /**
   * @desc 获取通知组变量列表
   * @param { Object } params
   */
  fetchVariableList() {
    return MetaManageSource.getVariableList()
      .then(({ data }) => data.member_variable);
  },
  /**
   * @desc 获取标准字段
   * @param { Boolean } is_etl
   */
  fetchStandardField(params?: Record<'is_etl', boolean>) {
    return MetaManageSource.getStandardField(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取敏感信息对象列表
   */
  fetchSensitiveList(params: {
    system_id: string;
    resource_type: string;
    resource_id: string;
  }) {
    return MetaManageSource.getSensitiveList(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取用户字段
   * @param { String } route_path
   */
  fetchCustomFields(params: Record<'route_path', string>) {
    return MetaManageSource.getCustomFields(params)
      .then(({ data }) => data || []);
  },
  /**
   * @desc 更新用户字段
   * @param { Object } params
   */
  fetchUpdateCustomFields(params: {route_path: string, fields: []}) {
    return MetaManageSource.updateCustomField(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取单个用户信息
   * @param { Object } params
   */
  fetchRetrieveUser(params: {
    id: string,
    lookup_field?: string,
    fields?:string
  }) {
    const config = readStoredAuditConfig().tenant_config;
    if (config?.BKPAAS_MULTI_TENANT_MODE === true) {
      // 展示信息和上级独立读取，任一缺失不影响另一项。
      return Promise.all([
        MetaManageSource.lookupTenantUser(config, params.id).catch(() => undefined),
        MetaManageSource.getRetrieveUser({ id: params.id, fields: 'leader' }).catch(() => undefined),
      ]).then(([user, response]) => new RetrieveUserModel(response?.data, {
        name: user?.display_name || user?.login_name || params.id,
        department: user?.organization_paths?.[0],
      }));
    }
    return MetaManageSource.getRetrieveUser(params)
      .then(({ data }) => new RetrieveUserModel(data));
  },
  /**
   * @desc 获取资源类型结构
   * @param { Object } params
   */
  fetchResourceTypeSchema(params:
    {
      system_id: string,
      resource_type_id: string,
      id: string
    }) {
    return MetaManageSource.getResourceTypeSchema(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取多平台应用信息
   * @param { String } app_code
   */
  fetchAppInfo(params: Record<'app_code', string>) {
    return MetaManageSource.getAppInfo(params)
      .then(({ data }) => new AppInfoModel(data));
  },
  /**
   * @desc 获取系统详情
   * @param { String } id
   */
  fetchSystemInfo(params: Record<'id', string>, payload: Record<string, any> = {}) {
    return MetaManageSource.getSystemInfo(params, payload)
      .then(({ data }) => new SystemModel(data));
  },
  /**
   * @desc 获取资源类型结构
   * @param { Object } params
   */
  /**
   * @desc 获取资源类型结构
   * @param { Object } params
   */
  fetchResourceTypeSchemaSearch(params:
    {
      system_id: string,
      resource_type_id: string,
      id: string
    }) {
    return MetaManageSource.getResourceTypeSchemaSearch(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取集群列表
   * @param { Number } bk_biz_id
   */
  fetchListBcsClusters(params: Record<'bk_biz_id', number>) {
    return MetaManageSource.getListBcsClusters(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取标签（策略和联表合并标签）
   */
  fetchTags() {
    return MetaManageSource.getTags()
      .then(({ data }) => data);
  },
  /**
   * @desc 保存策略/联表/工具的标签绑定，tags 传标签名称，不存在的标签由后端创建
   * @param { String } resource_type strategy / tool / link_table
   * @param { String } resource_id 策略 ID 或工具、联表的 uid
   * @param { Array } tags
   */
  saveTagBindings(params: {
    resource_type: 'strategy' | 'tool' | 'link_table',
    resource_id: string,
    tags: Array<string>,
  }) {
    return MetaManageSource.saveTagBindings(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 收藏的查询条件列表
   * @param { Object } params
   */
  fetchFavouriteQueryList(params: Record<string, any>) {
    return MetaManageSource.getFavouriteQueryList(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 收藏查询条件
   * @param { Object } params
   */
  favouriteQueryCreate(params: Record<string, any>) {
    return MetaManageSource.favouriteQueryCreate(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 更新收藏查询条件
   * @param { Object } params
   */
  favouriteQueryUpdate(params: Record<string, any>) {
    return MetaManageSource.favouriteQueryUpdate(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 删除收藏查询条件
   * @param { Object } params
   */
  favouriteQueryDelete(params: {
    id: number
  }) {
    return MetaManageSource.favouriteQueryDelete(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 更新系统审计状态
   * @param { String } action_ids
   */
  fetchSystemAuditStatusUpdate(params:{
      system_id: string;
      name: string;
      name_en?: string;
      clients: string[];
      description?: string;
      callback_url?: string;
      managers: string[]
    }) {
    return MetaManageSource.updateSystemAuditStatus(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 更新系统收藏
   * @param { String } action_ids
   */
  fetchSystemAuditFavoriteUpdate(params:{
        system_id: string;
        favorite: boolean
      }) {
    return MetaManageSource.updateSystemAuditFavorite(params)
      .then(({ data }) => data);
  },
};

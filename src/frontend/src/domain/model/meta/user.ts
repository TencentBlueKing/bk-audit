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
export interface TenantUser {
  bk_username: string;
  login_name: string;
  display_name: string;
  organization_paths?: string[];
}

export default class User {
  display_name: string;
  id: number | string;
  username: string;
  label: string;
  constructor(payload: Pick<User, 'display_name' | 'id' | 'username'>, label?: string) {
    this.display_name = payload.display_name;
    this.id = payload.id;
    this.username = payload.username;
    this.label = label ?? `${payload.username}(${payload.display_name})`;
  }

  static fromTenantUser(user: TenantUser) {
    const label = user.display_name || user.login_name || user.bk_username;
    return new User({ id: user.bk_username, username: user.bk_username, display_name: label }, label);
  }
}

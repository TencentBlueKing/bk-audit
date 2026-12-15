# -*- coding: utf-8 -*-
"""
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
"""
import json
import string
import traceback

from bk_resource import BkApiResource
from blueapps.utils.logger import logger
from django.conf import settings

from core.tenant import TENANT_ID_HEADER, get_admin_username, use_multi_tenant_mode


class AuditBkApiResource(BkApiResource):
    """审计中心 API 基类：多租户 Header + 应用态 bk_admin 身份

    所有 api/* 模块的资源类由继承 BkApiResource 改为继承 AuditBkApiResource。

    多租户开关 BKPAAS_MULTI_TENANT_MODE = true 时：
      - 所有出站请求携带 X-Bk-Tenant-Id: {BK_TENANT_ID}
      - application_only=True 的资源只使用应用凭据
      - use_admin_username=True 的资源：移除 access_token，bk_username → bk_admin

    关闭时行为与改造前完全一致。
    """

    use_admin_username = False
    application_only = False

    @staticmethod
    def resolve_admin_username(tenant_id):
        """允许只读检查在独立资源实例复用本轮查询结果，避免隐式二次出站。"""
        return get_admin_username(tenant_id)

    def add_esb_info_before_request(self, params: dict) -> dict:
        # 纯应用接口不依赖登录态、旧平台凭据或租户管理员解析。
        if self.application_only and self.use_multi_tenant_mode():
            return {"bk_app_code": settings.APP_CODE, "bk_app_secret": settings.SECRET_KEY}
        return super().add_esb_info_before_request(params)

    def before_request(self, kwargs: dict) -> dict:
        """多租户 GET 移除已用于路径的参数；单租户沿用原 SDK 的 query。

        背景：SDK 的 build_url 只按 url_keys 从请求数据取值填 action 占位符，
        并不移除这些键；随后 GET 分支又把整份 validated_request_data 塞进
        kwargs["params"]。若不处理，同一参数会同时出现在路径和 query 里，例如
        /get_task_node_data/2/3/?bk_biz_id=2&task_id=3&node_id=n1。
        """
        params = kwargs.get("params")
        if self.use_multi_tenant_mode() and isinstance(params, dict) and self.url_keys:
            consumed = {name for _, name, _, _ in string.Formatter().parse(self.action) if name}
            drop = set(self.url_keys) & consumed
            if drop:
                kwargs["params"] = {key: value for key, value in params.items() if key not in drop}
        return super().before_request(kwargs)

    @staticmethod
    def use_multi_tenant_mode() -> bool:
        """多租户模式开关检测"""
        return use_multi_tenant_mode()

    def set_headers(self, headers: dict, validated_request_data: dict) -> dict:
        """子类扩展点：补充业务侧 Header。

        基类实现为空操作，子类按需覆盖：
            def set_headers(self, headers, validated_request_data):
                headers["X-Custom"] = "value"
                return headers
        """
        return headers

    def build_header(self, validated_request_data: dict) -> dict:
        """构造请求头：多租户 Header + 应用态 bk_admin 身份

        1. super().build_header() 走原生的 x-bkapi-authorization 构造逻辑
        2. 多租户模式下追加 X-Bk-Tenant-Id Header
        3. use_admin_username=True 时，应用态只发送接口契约要求的凭据：
           - 以白名单重建鉴权信息，不继承登录用户的 bk_token、access_token 等身份字段
           - bk_username 只使用租户管理员；解析失败时不携带任何用户账号
           - 移除 SDK 透传的 cookie 头，避免复用当前登录用户的认证 Cookie
        4. 调用 set_headers() 供子类补充业务侧 Header
        """
        headers = super().build_header(validated_request_data)

        if self.use_multi_tenant_mode():
            tenant_id = getattr(settings, "BK_TENANT_ID", "")
            headers[TENANT_ID_HEADER] = tenant_id

            if self.application_only:
                headers.pop("cookie", None)
            elif self.use_admin_username:
                raw_auth = headers.get("x-bkapi-authorization", "{}")
                auth = json.loads(raw_auth) if isinstance(raw_auth, str) else raw_auth
                admin_username = self.resolve_admin_username(tenant_id)
                # 应用态仅保留接口契约要求的凭据，不复用当前登录用户的 Token 或认证 Cookie
                auth = {key: auth[key] for key in ("bk_app_code", "bk_app_secret") if key in auth}
                if admin_username:
                    auth["bk_username"] = admin_username
                headers["x-bkapi-authorization"] = json.dumps(auth)
                headers.pop("cookie", None)

        # 打印最终生效的鉴权身份，便于部署时确认使用的是哪个虚拟用户
        _auth = headers.get("x-bkapi-authorization", "{}")
        _auth = json.loads(_auth) if isinstance(_auth, str) else _auth
        logger.info(
            "[AuditBkApiResource] 出站请求鉴权身份: module=%s action=%s use_admin_username=%s "
            "multi_tenant=%s bk_username=%s has_access_token=%s",
            getattr(self, "module_name", ""),
            getattr(self, "action", ""),
            self.use_admin_username,
            self.use_multi_tenant_mode(),
            _auth.get("bk_username"),
            "access_token" in _auth,
        )

        return self.set_headers(headers, validated_request_data)

    def perform_request(self, validated_request_data: dict):
        """统一捕获出站请求的真实异常并打印完整 traceback。

        bk_resource 在捕获底层异常（如 requests 抛出的 TypeError）后，
        仅用 err.__doc__（例如 "Inappropriate argument type."）构造 APIRequestError，
        导致真实错误原因和堆栈丢失，难以排查。

        此处在不改变原有调用链的前提下，先执行原生请求逻辑，
        若发生异常则打印 module/action/url 上下文、真实错误信息及完整堆栈，再原样抛出，
        从而让部署/初始化（如 bk-audit-system-init）场景能看到具体失败原因。
        """
        try:
            return super().perform_request(validated_request_data)
        except Exception as err:
            # 已关闭原始请求日志的资源由脱敏 mixin 记录，不再输出异常原文和 traceback。
            if not self.support_data_collect:
                raise
            logger.error(
                "[AuditBkApiResource] 出站请求失败: module=%s action=%s url=%s error_type=%s error=%s\n%s",
                getattr(self, "module_name", ""),
                getattr(self, "action", ""),
                getattr(self, "url", ""),
                err.__class__.__name__,
                err,
                traceback.format_exc(),
            )
            raise

from __future__ import annotations

from django.db import models
from django.utils.translation import gettext_lazy

from services.web.scene.constants import ResourceVisibilityType

# ---------------------------------------------------------------------------
# Scope 相关常量
# ---------------------------------------------------------------------------


class ScopeType(models.TextChoices):
    """scope 粒度类型（场景选择器四种粒度）"""

    CROSS_SCENE = "cross_scene", gettext_lazy("跨场景")
    CROSS_SYSTEM = "cross_system", gettext_lazy("跨系统")
    SCENE = "scene", gettext_lazy("单场景")
    SYSTEM = "system", gettext_lazy("单系统")


class ScopeQueryField(models.TextChoices):
    """scope 请求协议中的 query / body 参数名"""

    SCOPE_TYPE = "scope_type", gettext_lazy("scope 粒度类型")
    SCOPE_ID = "scope_id", gettext_lazy("scope 实例 ID")


class BindingResourceType(models.TextChoices):
    """通过 ResourceBinding 管控 scope 可见性的资源类型。"""

    PANEL = ResourceVisibilityType.PANEL.value, ResourceVisibilityType.PANEL.label
    TOOL = ResourceVisibilityType.TOOL.value, ResourceVisibilityType.TOOL.label
    TOOL_DATA_SOURCE = ResourceVisibilityType.TOOL_DATA_SOURCE.value, ResourceVisibilityType.TOOL_DATA_SOURCE.label


# ---------------------------------------------------------------------------
# 其他业务常量
# ---------------------------------------------------------------------------


class CallerResourceType(models.TextChoices):
    RISK = "risk"

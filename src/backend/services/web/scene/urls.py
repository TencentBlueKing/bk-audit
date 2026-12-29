# -*- coding: utf-8 -*-
from bk_resource.routers import ResourceRouter

from services.web.scene import mcp_views, views

router = ResourceRouter()
router.register_module(views)
router.register("mcp_user/meta", mcp_views.MCPUserSceneViewSet)

urlpatterns = router.urls

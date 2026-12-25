from __future__ import annotations

from docxtool.web.routing import (
    RouteMatch,
    match_delete_route,
    match_get_route,
    match_post_route,
    match_put_route,
)


def test_match_get_route_keeps_public_pages_and_service_endpoints() -> None:
    """GET 路由匹配应保留首页、健康检查、认证和管理页动作。"""
    assert match_get_route("/") == RouteMatch("frontend_resource", "index.html")
    assert match_get_route("/index.html") == RouteMatch("frontend_resource", "index.html")
    assert match_get_route("/admin/login") == RouteMatch("admin_login")
    assert match_get_route("/admin/session") == RouteMatch("admin_session")
    assert match_get_route("/admin/system") == RouteMatch("admin_system")
    assert match_get_route("/admin/system-extra") == RouteMatch("not_found")
    assert match_get_route("/health") == RouteMatch("health")
    assert match_get_route("/ready") == RouteMatch("ready")
    assert match_get_route("/version") == RouteMatch("version")
    assert match_get_route("/wps-api/v1/client/version") == RouteMatch("wps_client_version")
    assert match_get_route("/auth/me") == RouteMatch("auth_me")
    assert match_get_route("/stats") == RouteMatch("stats")
    assert match_get_route("/monitor") == RouteMatch("monitor")
    assert match_get_route("/ip") == RouteMatch("ip_detail")
    assert match_get_route("/__dev/reload") == RouteMatch("dev_reload")


def test_match_get_route_maps_frontend_pages_and_static_resources() -> None:
    """官网多页面、公共静态资源和数据文件都应进入 frontend_resource 动作。"""
    assert match_get_route("/download") == RouteMatch("frontend_resource", "download.html")
    assert match_get_route("/download.html") == RouteMatch("frontend_resource", "download.html")
    assert match_get_route("/format") == RouteMatch("frontend_resource", "format.html")
    assert match_get_route("/format.html") == RouteMatch("frontend_resource", "format.html")
    assert match_get_route("/changelog") == RouteMatch("frontend_resource", "changelog.html")
    assert match_get_route("/changelog.html") == RouteMatch("frontend_resource", "changelog.html")
    assert match_get_route("/help") == RouteMatch("frontend_resource", "help.html")
    assert match_get_route("/help.html") == RouteMatch("frontend_resource", "help.html")
    assert match_get_route("/assets/site.css") == RouteMatch("frontend_resource", "assets/site.css")
    assert match_get_route("/assets/landing.css") == RouteMatch("frontend_resource", "assets/landing.css")
    assert match_get_route("/assets/format.css") == RouteMatch("frontend_resource", "assets/format.css")
    assert match_get_route("/assets/images/wps-ribbon-open.png") == RouteMatch("frontend_resource", "assets/images/wps-ribbon-open.png")
    assert match_get_route("/assets/site.js") == RouteMatch("frontend_resource", "assets/site.js")
    assert match_get_route("/assets/format.js") == RouteMatch("frontend_resource", "assets/format.js")
    assert match_get_route("/data/changelog.json") == RouteMatch("frontend_resource", "data/changelog.json")
    assert match_get_route("/data/format-types.json") == RouteMatch("frontend_resource", "data/format-types.json")


def test_match_get_route_rejects_frontend_traversal_and_unknown_assets() -> None:
    """路径穿越请求不得进入 frontend_resource；未知文件在发送阶段返回 404。"""
    for path in (
        "/assets/../index.html",
        "/assets/../../pyproject.toml",
        "/data/../../pyproject.toml",
        "/assets/%2e%2e/site.css",
    ):
        assert match_get_route(path) == RouteMatch("not_found")
    assert match_get_route("/assets/not-found.css") == RouteMatch("frontend_resource", "assets/not-found.css")


def test_match_get_route_extracts_resource_ids_and_method_errors() -> None:
    """GET 路由匹配应返回资源 ID，并把管理 POST-only 路径标记为 405。"""
    assert match_get_route("/ban") == RouteMatch("method_not_allowed")
    assert match_get_route("/presets") == RouteMatch("presets_list")
    assert match_get_route("/presets/sync") == RouteMatch("presets_sync")
    assert match_get_route("/presets/user-template") == RouteMatch("preset_detail", "user-template")
    assert match_get_route("/paper/overlays/sync") == RouteMatch("paper_overlays_sync")
    assert match_get_route("/status/task-id") == RouteMatch("status", "task-id")
    assert match_get_route("/api/status/task-id") == RouteMatch("status", "task-id")
    assert match_get_route("/download/file-id") == RouteMatch("download", "file-id")
    assert match_get_route("/api/download/file-id") == RouteMatch("download", "file-id")
    assert match_get_route("/log/task-id") == RouteMatch("log", "task-id")
    assert match_get_route("/downloads/DocxToolWps.exe").action == "not_found"
    assert match_get_route("/missing") == RouteMatch("not_found")


def test_match_post_route_keeps_mutation_actions() -> None:
    """POST 路由匹配应区分上传、认证、管理动作和 preset 变更。"""
    assert match_post_route("/upload") == RouteMatch("upload")
    assert match_post_route("/auth/register") == RouteMatch("auth_register")
    assert match_post_route("/auth/login") == RouteMatch("auth_login")
    assert match_post_route("/auth/logout") == RouteMatch("auth_logout")
    assert match_post_route("/admin/login") == RouteMatch("admin_login")
    assert match_post_route("/admin/logout") == RouteMatch("admin_logout")
    assert match_post_route("/ban") == RouteMatch("ban")
    assert match_post_route("/unban") == RouteMatch("unban")
    assert match_post_route("/limit") == RouteMatch("limit")
    assert match_post_route("/cleanup") == RouteMatch("cleanup")
    assert match_post_route("/presets") == RouteMatch("preset_create")
    assert match_post_route("/presets/user-template") == RouteMatch("preset_update", "user-template")
    assert match_post_route("/missing") == RouteMatch("not_found")


def test_match_put_and_delete_route_extract_preset_ids() -> None:
    """PUT/DELETE 路由匹配应返回上传或 preset 修改删除动作。"""
    assert match_put_route("/upload") == RouteMatch("upload")
    assert match_put_route("/presets/user-template") == RouteMatch("preset_update", "user-template")
    assert match_put_route("/paper/overlays/xizheng") == RouteMatch("paper_overlay_update", "xizheng")
    assert match_put_route("/missing") == RouteMatch("not_found")
    assert match_delete_route("/presets/user-template") == RouteMatch("preset_delete", "user-template")
    assert match_delete_route("/paper/overlays/xizheng") == RouteMatch("paper_overlay_delete", "xizheng")
    assert match_delete_route("/upload") == RouteMatch("not_found")

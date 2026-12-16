"""
列出 app 註冊的所有 (HTTP method, path)，只用 FastAPI 的公開介面。

FastAPI 新版（0.16x 起）的 include_router 不再把子路由攤平放進 app.routes，
而是放一個內部的 _IncludedRouter，所以不能再直接走訪 app.routes 找 .path。
OpenAPI schema 是公開且穩定的路由清單；/docs、/openapi.json 這類不進 schema
的內建路由則仍直接掛在 app.routes 上。
"""
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


def registered_routes(app) -> set[tuple[str, str]]:
    found = set()
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            if method.upper() in HTTP_METHODS:
                found.add((method.upper(), path))
    for route in app.routes:
        path = getattr(route, "path", None)
        for method in getattr(route, "methods", None) or ():
            if path:
                found.add((method, path))
    return found

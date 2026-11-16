"""064：React/Vue 路由扫描单测。"""

from __future__ import annotations

import json
from pathlib import Path

from core.ui_scan.route_scanner import scan_repository


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_scan_react_object_routes(tmp_path: Path) -> None:
    _write(tmp_path / "package.json", json.dumps({"dependencies": {"react-router-dom": "^6"}}))
    _write(
        tmp_path / "src/App.tsx",
        """
        import Users from './pages/Users'
        const router = createBrowserRouter([
          { path: '/', element: <Home /> },
          { path: '/users', name: '用户管理', element: <Users /> },
          { path: '/users/:id', element: <UserDetail /> },
        ])
        """,
    )
    result = scan_repository(tmp_path)
    assert result.framework == "react"
    routes = {r.route: r for r in result.routes}
    assert routes["/users"].name == "用户管理"
    assert routes["/users"].component_path == "./pages/Users"
    assert routes["/users/:id"].status == "dynamic"
    assert any("dynamic" in w for w in result.warnings)


def test_scan_react_jsx_routes(tmp_path: Path) -> None:
    _write(tmp_path / "src/router.jsx", """
      import Orders from './Orders'
      export const App = () => (
        <Routes>
          <Route path="/orders" element={<Orders />} />
          <Route path="/" element={<Home />} />
        </Routes>
      )
    """)
    result = scan_repository(tmp_path)
    routes = {r.route: r for r in result.routes}
    assert set(routes) == {"/orders", "/"}
    assert routes["/orders"].component_path == "./Orders"


def test_scan_vue_routes(tmp_path: Path) -> None:
    _write(tmp_path / "package.json", json.dumps({"dependencies": {"vue-router": "^4"}}))
    _write(tmp_path / "src/router.js", """
      const routes = [
        { path: '/', name: 'Home', component: () => import('@/views/Home.vue') },
        { path: '/users', name: '用户管理', component: () => import('../views/Users.vue') },
      ]
      export default createRouter({ routes })
    """)
    result = scan_repository(tmp_path)
    assert result.framework == "vue"
    routes = {r.route: r for r in result.routes}
    assert routes["/users"].name == "用户管理"
    assert routes["/users"].component_path == "../views/Users.vue"


def test_scan_empty_repo_warns(tmp_path: Path) -> None:
    result = scan_repository(tmp_path)
    assert result.routes == []
    assert result.warnings

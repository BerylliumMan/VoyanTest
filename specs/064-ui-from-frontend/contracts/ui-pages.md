# 064 API 契约

前缀 `/api`，全部需要登录。

## 前端仓库

### GET `/ui-pages/repos/{project_id}`

200：`{binding: null}` 或

```json
{"binding": {"project_id":47,"repo_url":"git@...","branch":"main","auth_type":"ssh_key","has_secret":true,"source_root":"frontend","last_sync_at":"...","last_commit":"...","last_error":null}}
```

### POST `/ui-pages/repos`

```json
{"project_id":47,"repo_url":"https://...","branch":"main","auth_type":"https_token","auth_secret":"...","source_root":"frontend"}
```

201：binding；409 已存在；400 source_root 含 `..`；403 无权。

### PUT `/ui-pages/repos/{project_id}`

可选字段同 POST（不含 project_id）；200 binding；404 未绑定。

### POST `/ui-pages/repos/{project_id}/test`

200：`{ok:true, branches?:...}`；400 认证/网络失败。

### POST `/ui-pages/repos/{project_id}/sync?wait=true`

同步克隆并扫描路由：

```json
{"status":"success","framework":"react","routes_found":12,"added":10,"updated":2,"offline":0,"commit":"...","warnings":[]}
```

500：克隆/扫描失败，`{detail}` 含原因。

## 页面

### GET `/ui-pages?project_id=47`

```json
{"total":12,"items":[{"id":1,"route":"/users","name":"用户管理","component_path":"src/pages/Users.tsx","page_title":"用户管理","status":"active","elements":[{"role":"button","name":"新建"}],"screenshot_path":"data/ui_pages/47/page_1.png","last_crawled_at":"..."}]}
```

### POST `/ui-pages/capture`

```json
{"project_id":47,"environment_id":3,"page_ids":[1,2],"force":false}
```

200：

```json
{"captured":2,"failed":0,"warnings":[],"items":[{"page_id":1,"ok":true,"title":"用户管理","elements_count":12,"screenshot_path":"..."}]}
```

400 无环境/base_url；404 页面不属于项目；仅处理 `status=active`，dynamic 默认跳过。

### GET `/ui-pages/{page_id}`

200 page detail；404。

## 生成

### POST `/ui-pages/generate`

```json
{"project_id":47,"environment_id":3,"page_ids":[1,2],"requirement":"","max_per_page":2}
```

200：

```json
{"session_id":"uuid","cases":[{"gen_case_id":"TC-001","page_id":1,"title":"用户管理-打开页面","test_steps":"...","expected_result":"...","structured_steps":[...]}],"warnings":[]}
```

400 页面未采集/无 active 页面；502 LLM 不可用。

### POST `/ui-pages/generate/{session_id}/import`

```json
{"selected_ids":["TC-001"],"module_id":null}
```

200：`{"imported_count":1,"skipped_count":0,"test_case_ids":[790]}`；404 session/权限；400 非 completed。

### GET `/ui-pages/coverage?project_id=47`

200：`{"pages":12,"crawled":10,"linked_cases":8,"uncovered_pages":2}`。

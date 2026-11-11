# 录制断言 API

## POST /api/recordings/{session_id}/assertions

请求：
```json
{"assertion_type":"text","expected":"status ok","selector":".status","description":"健康检查"}
```

响应 200：
```json
{"recorded":true,"events_count":3,"assertion_type":"text","expected":"status ok"}
```

错误：
- 400 期望值为空/超过 200 字/类型非法
- 404 会话不存在或不属于当前用户
- 409 录制已结束或会话未激活

事件落点：`event_type=assertion`、`tag=<assertion_type>`、`value=<expected>`、`text=<description or expected>`、`role=assertion`。
转换：text → `assert_text`；visible → `assert_visible`。

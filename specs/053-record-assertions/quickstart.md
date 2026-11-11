# Quickstart: 录制即断言

1. 打开「录制回放」，输入 URL 开始录制，在目标页面完成操作。
2. 点击「添加断言」，选择「文本包含」或「元素可见」，填写期望值（如 `欢迎，admin`），可选选择器与备注。
3. 停止录制，点击「转换为测试步骤」；断言事件会生成 `assert_text` / `assert_visible` 步骤。
4. 「保存为用例」后到用例详情执行，断言步骤出现在步骤结果中。

接口示例：

```bash
curl -X POST http://127.0.0.1:8002/api/recordings/<sid>/assertions \
  -H 'Content-Type: application/json' -b cookies.txt \
  -d '{"assertion_type":"text","expected":"status ok","selector":".status"}'
```

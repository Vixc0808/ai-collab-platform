# Claude Code 只读联调记录

日期：2026-12-15

## 环境

- Claude Code：`2.1.312`
- 登录状态：`loggedIn=true`，`authMethod=oauth_token`，`apiProvider=firstParty`
- 测试目录：`smoke-tests/claude-readonly/`
- 测试文件：`input.txt`，其中测试口令为“青松-7319”

## 调用约束

- 只允许 `Read` 工具，不允许改文件、跑命令或联网搜索。
- `--permission-mode plan`
- `--permission-prompts none`：需要弹窗授权的一律拒绝。
- `--output-format json`
- `--no-session-persistence`

## 第一次尝试（未通过）

- 参数：默认模型（`claude-opus-4-5`），`--max-budget-usd 0.20`
- 结果：`exit=1`，`terminal_reason=budget_exhausted`，`is_error=true`
- 实际消耗：约 $0.20742
- 说明：模型已开始工作，但预算上限太低，没返回最终句子。这是预算配置问题，不是权限或登录问题。

## 第二次尝试（通过）

- 参数：`--model sonnet`，`--max-budget-usd 0.30`，其余只读限制不变
- 结果：`exit=0`，`is_error=false`，`terminal_reason=completed`
- 耗时：6.38 秒（API 用时约 1.23 秒，2 轮）
- 实际消耗：约 $0.094071
- 权限拒绝：`permission_denials=[]`
- 模型回答：`读到的测试口令是“青松-7319”。`

## 结论

1. Claude Code 可以在后台被程序直接调用，不需要老板每次手动打开终端。
2. 只开放 `Read` 工具时，它成功读取了本地测试文件，没有改文件、跑命令或联网。
3. 后续适配器必须显式指定模型和预算上限，并检查退出码、`is_error` 和预算耗尽状态。
4. 首版自动适配器默认用 Sonnet 级别模型和只读权限；写文件型任务要另做受控沙盒测试后再放开。

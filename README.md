# OpsSwarm

OpsSwarm 是一个用来演练订单服务故障的本地多 Agent 事故响应台。它把告警、证据、人工审批、回滚回执和恢复采样串在同一条事故记录上，方便从工作台追到每一步的原始依据。

![跨事故工作台，显示周期统计和待办](docs/screenshots/workbench.png)

## 一次事故如何处理

1. **调查。** 告警进入作战室后，工程师发起调查。Agent 按轮次查阅日志、指标和变更，独立审查证据，必要时补查或交给工程师补充。
2. **核对。** 可以展开原始证据、查看调查预算，也可以在事故内向 Agent 追问。回答引用可跳回对应调查、轮次和专业任务。
3. **处置。** 工程师提交方案和核验结果，审批者审阅并确认，执行者派发。演练中的自动执行范围为一次获批的订单服务版本回滚。
4. **验证与复盘。** 系统用连续业务采样判断订单是否恢复，页面可读回执行回执、各次采样和最终状态。明确未恢复时，只能在原预算内发起一次回流调查，再交由人工接管。关闭事故后可以冻结复盘、跟踪改进行动并确认供后续调查引用的经验。

<details>
<summary>查看处置与恢复验证截图</summary>

**正常恢复**。页面展示回滚回执、三个有效的订单样本及已释放的调查槽位。

![正常恢复案例的回滚和采样证据](docs/screenshots/recovery.png)

**失败回流**。页面展示三个 HTTP 500、调查槽位保留和人工接管状态。

![失败回流案例的处置与验证](docs/screenshots/reflow.png)

</details>

以上截图来自本地演练，使用脚本模型和模拟订单服务。

## 快速启动

需要 Git、Python 3.12、`uv`、PowerShell，以及已启动 Linux 引擎的 Docker Desktop。Docker Compose v2 需要支持 `!reset` 和 `!override`。默认演练自动生成临时角色凭据，并使用容器内的固定模型。

在 PowerShell 中运行以下命令。

```powershell
git clone https://github.com/kill-t/ops-swarm.git
cd ops-swarm
uv sync --locked --no-dev

$demo = '.pytest_cache/local-demo/quickstart'
.\scripts\local-demo.ps1 -DemoDirectory $demo -Action Start
.\scripts\local-demo.ps1 -DemoDirectory $demo -Action Check
.\scripts\local-demo.ps1 -DemoDirectory $demo -Action Run -Scenario recovery
```

首次启动会构建镜像、运行 PostgreSQL 迁移并等待服务就绪。预检会核对健康状态、身份、构建版本和时钟连续性。若预检失败，报告保存在演练目录的 `runs/<case-id>/report.json`。

运行场景后，打开[跨事故工作台](http://127.0.0.1:35173/workbench)，用 `.pytest_cache/local-demo/quickstart/config.json` 内的 `tokens.engineer` 登录。在主导航进入「事故作战室」，选择新创建的订单事故，就能查看证据、处置与验证结果。测试审批和派发视图时分别使用 `tokens.approver` 和 `tokens.executor`，告警源凭据仅用于摄取告警。生成的凭据有效期为八小时，请在本机保存。

`-Scenario` 支持三个场景。每次运行创建一条新事故。

| 场景 | 打开页面后可看到 |
| --- | --- |
| `handoff` | 动态补查、人工补充、重评和候选 |
| `recovery` | 独立审批、一次回滚、三次业务采样及恢复结果 |
| `reflow` | 未恢复后的重新取证、独立复查和人工接管 |

按顺序运行场景。结束时执行以下命令，停机后数据卷和演练报告仍可读回。

```powershell
.\scripts\local-demo.ps1 -DemoDirectory $demo -Action Stop
```

## 环境配置

| 服务 | 本机地址 |
| --- | --- |
| Web 工作台 | [127.0.0.1:35173/workbench](http://127.0.0.1:35173/workbench) |
| 控制 API 健康检查 | [127.0.0.1:38080/health](http://127.0.0.1:38080/health) |
| 模拟订单服务 | [127.0.0.1:38001](http://127.0.0.1:38001) |
| 模拟变更服务 | [127.0.0.1:38002](http://127.0.0.1:38002) |

PostgreSQL、Redis 和遥测组件通过 Compose 内部网络连接。项目的回滚和故障注入面向本地模拟订单服务。

<details>
<summary>可选：配置自己的模型</summary>

先停止脚本模型演练。两种模式使用不同数据卷，共用同一组本机端口。

```powershell
Copy-Item .env.example .env.local-release
.\scripts\local-demo.ps1 -DemoDirectory .pytest_cache/local-demo/model-auth -Action Prepare
```

在 `.env.local-release` 中设置 `OPSSWARM_OPERATOR_AUTH_MODE=bearer`，并从 `.pytest_cache/local-demo/model-auth/demo.env` 复制 `OPSSWARM_OPERATOR_AUTH_CREDENTIALS`。浏览器登录用同目录 `config.json` 里的令牌。其余必填字段见下表和 [环境变量示例](.env.example)。

| 变量 | 用途 |
| --- | --- |
| `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` | 模型认证、容器可访问的 OpenAI 兼容端点和模型名 |
| `LLM_BUDGET_PROFILE_ID`、`LLM_CONTEXT_WINDOW_TOKENS` | 预算配置标识和模型上下文窗口 |
| `LLM_INPUT_COST_PER_MILLION_USD`、`LLM_OUTPUT_COST_PER_MILLION_USD` | 每百万输入、输出 Token 的美元价格 |

模型需要支持工具调用。真实模型请求可能产生费用。

```powershell
.\scripts\local-release.ps1 -EnvFile .env.local-release -Action Start
.\scripts\local-release.ps1 -EnvFile .env.local-release -Action Stop
```

</details>

## 仓库结构

| 目录 | 内容 |
| --- | --- |
| [`web/`](web/) | Vue 3、TypeScript 作战室、工作台、问答和复盘页面 |
| [`src/opsswarm/`](src/opsswarm/) | FastAPI 控制面、LangGraph 调查、独立 Worker、审批及恢复验证 |
| [`alembic/`](alembic/) | PostgreSQL 迁移 |
| [`docker/`](docker/) | 前后端镜像、Nginx 代理、数据库初始化及遥测配置 |
| [`scripts/`](scripts/) | 本地演练、启动和停机入口 |
| [`docs/screenshots/`](docs/screenshots/) | 演练界面截图 |

业务事实、审计和审批写入 PostgreSQL，LangGraph 使用独立 checkpoint 保存恢复位置。模型负责调查建议与解释，服务端按固定的角色、预算和状态规则决定命令能否执行。

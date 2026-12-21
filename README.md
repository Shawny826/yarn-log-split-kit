# yarn-log-split-kit

`yarn logs -applicationId <appId>` 拉回来的是一份聚合日志，Driver 和各 Executor 的日志混在同一个 `yarn.log` 里。本仓库要做的事：把它在本地拆分成按角色组织的目录，再配合 lnav 按时间合并查看。

这是一个**独立的开发包**，从内部源项目中抽出了这个需求需要的输入，用于在远端机器上离线开发。开发完成后，产物要带回源项目，在 Windows 上接入提交脚本，并实际运行验证。

- 当前任务：[BRIEF.md](BRIEF.md)
- agent 工作规则：[AGENTS.md](AGENTS.md)

## 目录

| 路径 | 内容 |
|---|---|
| `src/Split-YarnLog.ps1` | PowerShell 5.1 兼容的正式字节级拆分器和高亮流式读取函数 |
| `tests/Split-YarnLog.Tests.ps1` | Pester 测试，涵盖样本、格式异常、路径安全、字节保留、索引和高亮 |
| `INTEGRATION.md` | 回流到 Windows 提交脚本第 7 步的接入片段、失败策略和未验证边界 |
| `docs/2026-12-16-yarn-aggregated-log-viewer-research.md` | 调研报告：开源方案盘点、横向对比、实测记录、落地建议（已脱敏的副本） |
| `samples/run-20261216-145322-6345c0/yarn.log` | **脱敏样本**。3 个容器，每个容器 6 个 LogType，共 18 段、89,575 字节，纯 LF。**只读测试夹具** |
| `proto/yarnlog_split_proto.py` | 87 行 Python 拆分原型，用法：`python -I proto/yarnlog_split_proto.py <yarn.log> <out>` |
| `lnav/yarn_app_log4j2.json` | lnav 自定义格式，匹配业务日志格式 `%d{yyyy-MM-dd HH:mm:ss,SSS} [%t] [%c] [%p] - %m%n` |
| `web/index.html` | 浏览器端日志查看器。选择拆分器输出目录后，可按角色、LogType、级别和关键词查看日志 |
| `ref/`（**不在 git 中**） | 源项目的提交脚本和测试主类，只留在本地作参考，已被 `.gitignore` 排除。原因是其中含内网地址和路径 |

报告里的路径仍按源项目书写，对应关系如下：

| 报告中的写法 | 对应位置 |
|---|---|
| `.docs/testing/yarn-spark-runner/*` | 本地的 `ref/yarn-spark-runner/*` |
| `runs/.../yarn.log` | `samples/...`（已脱敏） |
| “会话 scratch” 中的原型和格式文件 | `proto/`、`lnav/` |

## 样本是怎么脱敏的

原始样本来自一次真实的 Spark-on-YARN 测试运行，大小 932,672 字节。为了能公开，做了以下处理：

- **业务日志**（`stdout`、`stderr`、`prelaunch.*`）：保留原文，只替换敏感词。主机名改为 `node-N`，集群路径改为 `/data`、`/opt`，公司名和产品名改为 `example`、`app`（保留大小写）。替换后已逐行人工审阅。
- **元数据**（`launch_container.sh`、`directory.info`）：保留真实的结构和角色识别依据（`exec` 行）。原来约 700 条内部 jar 清单，只留下几条公开的 Spark/Hadoop/Scala jar。所以原始样本中“元数据占 95%”的比例，在这份样本里**已经不成立**；大文件和性能测试要用合成数据。
- **重建**：按 YARN 格式重新生成整个文件，重新计算 `LogLength`，`=` 和 `*` 分隔行的长度规则保持不变。重建后已用拆分原型验证：18 段，角色识别正确，跨容器时间线与原样本一致。
- 脱敏脚本里写着敏感词替换表，所以**不放进本仓库**。

## 行尾约束

拆分要读取每段头部的 `LogLength`，按字节切分。行尾一旦被改写（LF → CRLF），解析就会失败。

- `.gitattributes` 设置了 `* -text`，禁止 git 做任何行尾转换。Windows 上常见 `core.autocrlf=true`，这个设置能防止它改写样本。
- 不要用会改写行尾的编辑器保存 `samples/` 下的文件。

## 远端开发环境（deploy-sanjose）

2026-12-17 只读探测结果：

- 系统：Ubuntu 24.04、aarch64。
- 已有：git、Python 3.12、Java。
- 没有：pwsh、lnav。安装方法见 BRIEF 第 6 节。
- **连不上**内网 GitLab 和测试集群。所以远端只能离线开发、用样本测试，不能提交作业，也不能拉取日志。

## 回流到源项目

1. 在本仓库完成 BRIEF 中的交付物，所有测试通过。
2. 把 `src/Split-YarnLog.ps1` 复制到源项目的 `.docs/testing/yarn-spark-runner/`。
3. 在 Windows 上按 `INTEGRATION.md` 修改提交脚本的第 7 步。Linux PowerShell 7 测试和静态 5.1 语法检查通过，但 Windows PowerShell 5.1 与源项目 SSH 字节边界仍待复验。
4. 对测试集群实际提交一次，验证端到端。

源项目里的提交脚本如果有改动，需要重新复制到本地 `ref/`，以源项目为准。

## Web 预览

仓库的 GitHub Pages 会自动部署 `web/index.html`。打开页面后可以先点击“加载内置脱敏样例”，也可以选择 `Split-YarnLog` 生成的输出目录。选择的文件只在浏览器本地读取，不会上传。查看本地输出时可以运行：

```bash
pwsh -NoProfile -Command "Set-StrictMode -Version Latest; . ./src/Split-YarnLog.ps1; Split-YarnLog -LiteralPath ./samples/run-20261216-145322-6345c0/yarn.log -OutDir ./out/sample-view"
python3 -m http.server 8000 --directory .
```

然后访问 `http://localhost:8000/web/`，选择 `out/sample-view`。查看器加载正式拆分器约定的 `containers` 数组索引。

## PowerShell 测试

在仓库根目录运行非性能测试。性能夹具默认跳过。

```powershell
Invoke-Pester -Path ./tests -Output Detailed
```

需要单独采集性能基线时显式设置环境变量，再选择 `Perf` 标签。

```powershell
$env:YARN_LOG_SPLIT_RUN_PERF = '1'
try {
    Invoke-Pester -Path ./tests -Output Detailed -Tag Perf
}
finally {
    Remove-Item Env:YARN_LOG_SPLIT_RUN_PERF -ErrorAction SilentlyContinue
}
```

## lnav 合并查看

下面把格式放在 `out/` 下的独立配置目录，不安装到用户配置。先按前面的命令生成 `out/sample-view`，再从三个容器打开 stdout。lnav 会按日志时间合并显示。

```powershell
New-Item -ItemType Directory -Force -Path out/lnav-config/formats/installed | Out-Null
Copy-Item -LiteralPath lnav/yarn_app_log4j2.json -Destination out/lnav-config/formats/installed/
lnav -I out/lnav-config out/sample-view/driver/stdout out/sample-view/executor-1/stdout out/sample-view/executor-2/stdout
```

查看其他日志类型时，把相同的 LogType 文件路径替换到命令中。

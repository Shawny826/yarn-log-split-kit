# YARN 聚合日志（yarn logs）拆分与可视化开源方案调研

> 日期：2026-12-16 ｜ 状态：`completed`（只读调研） ｜ 范围：Windows 本机读取已拉回的 `yarn.log`，以及不修改集群的读取方式
> 边界：没有修改目标集群的任何进程或配置，没有访问集群（包括 RM REST），没有修改仓库跟踪文件。所有试验都在会话 scratch 目录中完成，lnav 的 APPDATA/HOME 已重定向到 scratch。
>
> **本副本说明（2026-12-17）**：
> - 主机名已脱敏。
> - 第 1 节的字节数、第 4 节的实测数据、文中引用的 `yarn.log` 行号，都对应**脱敏前的原始样本**（932,672 字节）。
> - 本仓库 `samples/` 里放的是脱敏重建后的样本，数字不同，以 `BRIEF.md` 第 5 节为准。

## 0. 结论速览

1. **没有现成的开源工具能一站式完成全部需求。** 需求包括：原生识别 YARN 的 `Container:/LogType:/LogContents:/End of LogType:` 分段、标注 Driver/Executor 角色、可视化。本次没有找到能同时做到这三点的项目。最接近的做法是组合：先用一个拆分器，再接一个支持多文件时间合并的通用日志查看器。
2. **推荐组合（已用本仓库真实样本实测通过）：**
   - 拉取：继续拉回完整的 `yarn.log`，不改集群。
   - 拆分：先用 `splitlog` 按 `host/container/LogType` 拆成目录（零代码）。中期在 `submit-yarn-test.ps1` 的第 7 步集成约 100 行的自研拆分，补上角色标注、`index.json` 和合并时间线。
   - 查看：用 **lnav 0.14.1 官方 Windows 版**，加 1 个自定义格式文件。可以按时间合并多个容器，按级别、文件过滤，并支持 SQL 查询。
3. **`yarn logs -log_files` / `-log_files_pattern` 在客户端过滤（不改集群），可以去掉约 95% 的元数据。** 但同时会丢掉两样东西：角色识别依据（`launch_container.sh` 的 exec 行）和 classpath 排障信息（`directory.info`）。目前单次日志不到 1MB，**不建议默认开启**，只在日志很大时按需使用。
4. **静态 HTML 查看器**：预计投入 0.5–1 人日，主要收益是让没装工具的人也能直接看。lnav 已经覆盖了排障需求，所以**暂不建议做**，除非确有分享需求。

## 1. 样本实测：痛点量化

样本：`.docs/testing/yarn-spark-runner/runs/run-20261216-145322-6345c0/yarn.log`，共 7144 行、932,672 字节、3 个容器，每个容器 6 个 LogType。

| 容器 | 节点 | 角色（依据） | directory.info | launch_container.sh | prelaunch.out/err | stderr | stdout |
|---|---|---|---:|---:|---:|---:|---:|
| `..._000001` | node-2_8041 | Driver（`exec` 行含 `org.apache.spark.deploy.yarn.ApplicationMaster`） | 173,593 | 120,968 | 100 / 0 | 95 | 15,024 |
| `..._000002` | node-4_38064 | Executor 1（`YarnCoarseGrainedExecutorBackend --executor-id 1`） | 173,716 | 120,578 | 100 / 0 | 95 | 13,689 |
| `..._000003` | node-6_41167 | Executor 2（`--executor-id 2`） | 173,598 | 120,578 | 100 / 0 | 95 | 13,689 |

- 表中数字是各 LogType 的 `LogLength` 字节数。directory.info 与 launch_container.sh 合计约 **885KB，占全文件 95%**。业务日志（stdout + stderr）合计只有约 **43KB**。
- 业务日志格式来自 `log4j2-test.xml`：`%d{yyyy-MM-dd HH:mm:ss,SSS} [%t] [%c] [%p] - %m%n`。级别写在方括号里，毫秒用逗号分隔。主流查看器的内置 log4j 格式都匹配不上，需要自定义格式。
- **混合文件会掩盖问题的例子**：3 个容器的 `stderr` 都有 `java.lang.UnsatisfiedLinkError: no gdalalljni in java.library.path`（第 2315、4706、7081 行），每处前后都夹着上千行元数据。本次测试结果是 PASS，随后日志显示 GDAL v3.6.4 已从 jar 内资源加载，所以这条报错**推测**是先尝试系统库失败后回退到 jar 内库。这一点没有核实。`submit-yarn-test.ps1` 的高亮正则 `Exception|Error:` 能命中这一行，但输出里不带容器和角色信息，看不出是哪个容器报的。

## 2. 开源项目盘点

### 2.1 YARN 专用：拆分与解析

| 项目 | 协议 | 版本 / 活跃度 | 作用 | 实测 |
|---|---|---|---|---|
| **splitlog**（PyPI `splitlog`，repo `splitlog/splitlog`） | MIT | 5.0.2（2026-05-10）。2022 年起有 24 个版本，最近一次推送 2026-12-12。GitHub 星数为 0，属于单人维护的小众项目 | 把 `yarn logs` 输出（stdin 或 `-i` 文件）拆成 `out/<host>/<container>/<LogType>`。用 `LogLength` 按字节精确复制，格式不符时抛出带偏移量的 `ParseError` | ✅ 在 Windows + Python 3.15 隔离 venv 中跑通样本，用时 2.4s，18 个文件的字节数与 `LogLength` 完全一致。源码约 300 行，已审阅，只做本地文件读写 |
| `yarn logs -out <dir>`（Hadoop 自带） | Apache-2.0 | Hadoop 3.x 自带 | 输出 `<dir>/<host>_<port>/<containerId>`，**每个容器一个文件，文件内仍保留 LogType 分段**，也没有角色标注 | 本地 Hadoop 3.3.6 的 `LogsCLI -help` 输出，以及 `LogToolUtils.createPrintStream` 的字节码都已核对。**没有在集群上运行** |
| TarunParimi/yarn-log-splitter | 无 license | 4★，最后提交 2019-11 | 按行前缀解析，`hosts/` 目录下用 symlink（Windows 上需要 symlink 权限） | 未实测。因为没有 license，不建议引入 |
| hammerlab/yarn-logs-helpers | Apache-2.0 | 51★，最后提交 2016-08 | 核心是一行 awk，按 `^Container: container_` 切分，基于旧格式。Windows 上需要 Git Bash | 未实测，已停更 |
| cloudera/yarn-log-processor、darule0/yarndiff | Apache-2.0 | 1★，2022 / 2024 | 前者分析诊断 bundle 的 zip，不处理 `yarn logs` 文本；后者用 bash 对比两次运行的差异 | 与本场景不匹配 |
| 直接读 HDFS 的 TFile/IFile：rkanter/ALFExploder、shanyu/hadooplogparser | Apache-2.0 / 无 license | 8★ 和 23★，最后提交分别是 2019、2018 | 都依赖 Hadoop jar。**没有找到 Python/Go/Rust 写的独立读取器** | 未实测，不推荐 |

### 2.2 Hadoop / Spark 生态自带的查看路径

以下内容来自 3.3.2 源码和 Spark v3.5.2 文档的整理。**按边界要求没有探测集群**，所以这些入口在测试集群上是否可用未知。

| 入口 | 能力 | 前提（是否需要改集群） |
|---|---|---|
| RM YARN UI2（`rm:8088/ui2`） | 有 `yarn-app/logs` 和 `yarn-container-log` 路由，可以按容器浏览日志 | `yarn.webapp.ui2.enable` 默认 **false**；日志数据依赖 ATSv2 或 JHS。如果没开就需要改配置 |
| JobHistory 日志页 `/jobhistory/logs/{nm}/{cid}/{cid}/{user}/{logType}` | 按容器和 LogType 单独查看已聚合的日志。**默认只显示最后 4KB**，加 `start=0` 才能看全文 | 需要 JHS 在运行，并且配置了 `yarn.log.server.url`（默认为空） |
| JHS REST `/ws/v1/history/aggregatedlogs` 等（3.2.2+ / 3.3.0+） | 用程序拉取单个容器、单个文件 | 需要 JHS 在运行 |
| AHS REST `/ws/v1/applicationhistory/containers/{id}/logs[/{file}]` | 读取已聚合的日志 | `yarn.timeline-service.enabled` 默认 false |
| NM REST `/ws/v1/node/containers/{id}/logs` | 主要面向运行中的容器，结束后重定向到 log server | 需要配置 `yarn.log.server.web-service.url` |
| Spark History Server | 只链接 executor 的 stdout/stderr（指向 NM 并带 `start=-4096`），应用结束后依赖 `yarn.log.server.url`；`spark.history.custom.executor.log.url` 是 **SHS 服务端配置** | 需要 SHS 在运行，并改服务端配置。另外这个脚本默认不开 event log |
| Dr. Elephant / Sparklens | 性能启发式分析和 event log 分析，**不看容器日志** | 已停更：Dr. Elephant 最后提交 2020，Sparklens 最后提交 2021 |
| sparkMeasure | 采集指标（活跃，v0.28），不涉及日志 | — |
| Ambari Log Search / Hue Job Browser | 集中检索，或从作业跳转到日志 | 需要部署 Log Feeder + Solr，或部署 Hue 服务，属于集群改动 |

- **为什么会有 directory.info 和 launch_container.sh**：它们由 `yarn.nodemanager.log-container-debug-info.enabled` 控制，3.3.2 默认 **true**（已核对 3.3.2 的 `yarn-default.xml` 第 1564-1565 行）。YARN-4309 引入这个开关，YARN-7381 在 3.0.0 把默认值改为开启。关掉它属于集群改动，超出本次边界，所以只能在客户端过滤或在本地拆分。
- **聚合日志在 HDFS 上的格式**：默认 TFile，路径是 `/tmp/logs/{user}/bucket-logs-tfile/{nnnn}/{appId}/{host}_{port}`（3.3 起分桶，见 YARN-6929）。

### 2.3 通用日志查看器（Windows 本机）

均未发现原生识别 YARN 分段的格式或插件。

| 工具 | 协议 | 最新版本（日期） / 活跃度 | Windows 安装 | 大文件 | 多文件时间合并 | 自定义格式 | 评价 |
|---|---|---|---|---|---|---|---|
| **lnav** | BSD-2-Clause | **0.14.1（2026-09-05）**，最近一次推送 2026-12-13，约 1.08 万星 | 官方 `lnav-0.14.1-windows-x86_64.zip`（19.7MB，msys2 构建），另有 `winget install tstack.lnav` 和 scoop。**0.15.0-beta1 暂时没有 Windows 包** | 官方基准：3.3GB / 1000 万行，后台建索引 | **支持，核心功能** | 正则格式 JSON，支持 SQLite SQL | **首选**。已实测，见第 4 节 |
| klogg | GPL-3.0 | 22.06（2022-06）。continuous 构建停在 2024-11 | 安装包，`winget variar.klogg` | 官方称 10GB 以上也能打开，多线程 + SIMD | 不支持 | 只有正则搜索和高亮 | 适合直接打开超大原始文件做 grep 式检索，不支持时间线 |
| glogg | GPL-3.0 | 1.1.4（2017），已停更 | — | — | 不支持 | 不支持 | 不推荐，klogg 是它的后续分支 |
| LogExpert | MIT | 1.50.0（2026-10-03），活跃 | zip、setup，`winget zarunbal.LogExpert`，需要 .NET 10 | 按需加载 | **不支持合并**（Time sync 只对齐多个标签页的时间） | Columnizer（正则 columnizer 不支持 Time sync，issue #151） | 纯 Windows GUI，备选 |
| Toolong | MIT | 1.5.0（2024-04），停滞 | `pipx install toolong` | 官方称 GB 级文件也很快 | 支持（`tl --merge`） | 不支持，只能自动识别 | 时间戳正则含逗号毫秒，**未实测** |
| logmerger | MIT | 0.14.0（2026-12-15），活跃 | `pip install logmerger` | 官方未说明 | 支持（多列并排显示） | 内置时间戳模式 | 适合把 Driver 和 Executor 并排对照，**未实测** |
| hl | MIT | 0.36.8（2026-12-15） | scoop、zip | 2.3GiB 约 1.1s | 支持（`--sort`） | **只支持 JSON / logfmt** | 不适合当前的纯文本日志 |
| Logdy | Apache-2.0 | 0.20.2（2026-12-11） | 单个 exe | 内存缓冲，默认 10 万条 | 能共用一个缓冲区，是否按时间排序未核实 | 在 UI 里写 TypeScript 解析器 | 浏览器 UI，几百 MB 的文件需要调大缓冲 |
| tailspin / angle-grinder | MIT | 活跃 / 较低 | scoop / 只能源码构建 | 流式处理 | 不支持 | 有限 | 只能当高亮或查询辅助 |
| VS Code：Log File Highlighter（emilast） | MIT | 4.1.0（2026-12） | Marketplace | 大文件需要关闭 `largeFileOptimizations` | 不支持 | `customPatterns` | 适合在 IDE 里直接看拆分后的单个文件 |
| VS Code：Log Viewer（berublan） | MIT | 0.14.1，更新时间未核实 | Marketplace | 默认只读最后 64KB | 不支持 | 不支持 | 不推荐 |

### 2.4 重型平台

ELK/OpenSearch 需要多个 JVM 服务、数 GB 内存。Loki 还需要 Grafana 和采集端，而且 Promtail 已于 2026-03-02 停止维护（EOL），要改用 Alloy。OpenObserve 虽然是单二进制，也有 Windows 包，但需要导入流程。这些方案对“本地读取单个文件排障”来说都**过重，不推荐**。

## 3. 横向对比（按本场景权重）

| 维度 | splitlog + lnav | 自研拆分 + lnav | klogg 直接打开原始文件 | LogExpert | `yarn logs -out` |
|---|---|---|---|---|---|
| 识别 YARN 分段 | ✅（splitlog） | ✅ | ❌ | ❌ | 部分支持：按容器分文件，文件内仍混合 LogType |
| Driver/Executor 角色标注 | ❌（只能靠 `_000001` 约定或看 launch_container.sh） | ✅（读 launch_container.sh 的 exec 行） | ❌ | ❌ | ❌ |
| 跨容器时间线 | ✅（lnav） | ✅（lnav，外加静态 `timeline.log`） | ❌ | ❌ | ❌ |
| 级别 / 容器 / LogType 过滤 | ✅（lnav：级别、文件、SQL） | ✅ | 只能靠正则 | 部分支持 | ❌ |
| Windows 门槛 | 需要 Python ≥ 3.11 + pipx，加上 lnav 的 zip | 只需要 lnav 的 zip（拆分可以用 PowerShell 实现，不依赖 Python） | 一个安装包 | 需要 .NET 10 | 需要在边缘节点写目录并 scp 回来 |
| 大文件 | splitlog 流式处理，lnav 能处理 GB 级 | 取决于实现方式 | 能处理 10GB 以上 | 可以 | 取决于传输 |
| 依赖风险 | splitlog 是单人维护、0 星 | 自己维护约 100 行代码 | 停更 | 活跃 | 无 |

## 4. 实测记录（2026-12-16，Windows 10 本机）

1. **`yarn logs` 参数**：在本地 Hadoop 3.3.6 jar 上运行 `java -cp ... LogsCLI -help`，确认以下行为：
   - `-log_files`：逗号分隔，精确匹配，`ALL` 或 `*` 表示全部。
   - `-log_files_pattern`：逗号分隔的 Java 正则。
   - `-out <dir>`：按节点存放各容器的日志。
   - `-am`、`-containerId`、`-nodeAddress`、`-show_container_log_info`、`-size`、`-size_limit_mb` 均可用（`-size_limit_mb` 默认 10240MB）。

   用 `javap` 反汇编 `LogToolUtils.createPrintStream`，确认 `-out` 的布局是 `Path(localDir, getNodeString(nodeId)) / containerId`。

   集群上是 3.3.2。调研 agent 逐个 diff 了 3.3.2 和 3.3.6 的 LogsCLI、LogToolUtils，结论是相同。我另外抽查了 `rel/release-3.3.2` 源码的三处：
   - LogsCLI 第 943、957 行的 `setValueSeparator(',')`；
   - 第 1287-1288 行 `-log_files_pattern` 用的是 `Pattern.compile(..).matcher(..).find()`，即**子串匹配**，精确匹配要自己写 `^stdout$`；
   - `LogToolUtils.outputContainerLog` 在 `-size` 截断时，**头部 `LogLength` 仍写完整的 fileLength，实际只输出截断后的字节**。
2. **splitlog 5.0.2**：wheel 下载到独立目录，先审阅源码，再装进隔离 venv 运行。退出码 0，用时 2416ms，产出 18 个文件，字节数与 `LogLength` 一致。
3. **lnav 0.14.1 Windows 版**：
   - 官方 zip 的 SHA256 是 `6eacbc1c…f521a1`，与 GitHub release 的 digest 一致。
   - 用 `lnav -i` 安装自定义格式（见附录 A）到重定向后的 APPDATA。实测中 `-I <dir>` 没有生效，文件被识别成了 `generic_log`。
   - 打开 splitlog 产出的 3 个 `stdout`：`lnav_file.format` 全部是 `yarn_app_log4j2`，行数分别为 64、48、48。
   - 按容器统计级别：000001 为 info 51、warning 1；000002 为 info 47、warning 1；000003 为 info 47、warning 1。
   - `ORDER BY log_time` 的结果按 driver 14:54:10 → executor-1 14:54:29 → executor-2 14:54:38 → driver 14:54:42 交错排列，跨容器时间合并正确。
   - 没有时间戳的 `[IsolatedYarnTestMain] ...` 行被折叠为上一条消息的续行。
   - **直接打开原始 `yarn.log`** 时被识别为 `generic_log`，7144 行里只识别出 22 条消息。这说明**不先拆分就无法有效使用**。
   - 只测了 headless 模式（`-n -c ";SQL"`），**交互式 TUI 在 Windows Terminal 下的体验没有测试**。
4. **自研拆分原型**（87 行 Python，放在会话 scratch 目录，没有进仓库）：
   - 按 `LogLength` 字节切分，并校验每段结尾的 `End of LogType:` 标记，用时约 0.4s。
   - 产出 `driver/`、`executor-1/`、`executor-2/`（元数据放入 `_meta/`），以及 `index.json`（角色 → 容器、节点、各 LogType 字节数）和 `timeline.log` / `timeline.jsonl`（166 条记录）。
   - 暴露出两个设计点：① 没有时间戳的行不应继承上一行的级别，应单独标为 `RAW`；② stderr 里没有时间戳的 JVM 输出无法放到时间线的正确位置。后者是所有工具都有的固有限制。

## 5. 落地建议

### 5.1 推荐组合（按投入分级）

**第 0 级：零代码，现在就能用**

```powershell
# 一次性准备：Python ≥ 3.11 + pipx；lnav 解压到任意目录，或者 winget install tstack.lnav
pipx install splitlog
lnav -i .\yarn_app_log4j2.json          # 附录 A 的格式文件，只需安装一次

# 每次运行后
$run = ".docs\testing\yarn-spark-runner\runs\<RunId>"
splitlog -i "$run\yarn.log" "$run\split"      # 输出目录必须不存在
lnav (Get-ChildItem "$run\split" -Recurse -File -Include stdout, stderr).FullName
```

- 在 lnav 里：`:set-min-log-level warning` 只看 WARN 及以上；`:hide-file` / `:show-only-this-file` 按容器筛选；`;SELECT ... FROM yarn_app_log4j2 WHERE log_level='error'` 做统计。
- 角色约定：cluster 模式下 `maxAppAttempts=1`，`_000001` 就是 Driver。Executor 编号可以在对应容器的 `launch_container.sh` 里搜 `--executor-id` 得到。

**第 1 级：集成进 `submit-yarn-test.ps1`（推荐的中期方案，约 0.5 人日）**

- 在第 7 步“拉日志”成功后，加一个本地拆分函数。用 PowerShell 实现，不引入 Python 依赖，逻辑与第 4 节的原型相同：按 `LogLength` 字节切分并做强校验，格式漂移时直接报错，不静默回退。
- 产出 `runs/<RunId>/split/{driver,executor-N}/{stdout,stderr,prelaunch.*}` 和 `_meta/`，外加 `index.json` 与 `timeline.log`。**原始 `yarn.log` 保留**，作为完整证据。
- 把现在的高亮输出（`Exception|Error:`）改为带角色前缀的摘要，例如 `[executor-2/stderr] java.lang.UnsatisfiedLinkError ...`，并打印各角色的 WARN/ERROR 计数。
- 交互排障仍然用 lnav：`lnav runs/<RunId>/split/*/stdout runs/<RunId>/split/*/stderr`。
- 选自研而不选 splitlog 的理由：splitlog 只有一个维护者、0 星，而且需要 Python ≥ 3.11；还缺角色标注和时间线。自研逻辑大约 100 行，与脚本同一种语言，便于审计。

**第 2 级：静态 HTML 查看器（暂不建议）**

- 可以做成单个 HTML 文件，内嵌 `timeline.jsonl`，提供角色、级别、LogType 过滤，关键词搜索，以及按角色着色的时间线。预计 300–500 行，投入 0.5–1 人日，还需要处理转义和大文件分页。
- 收益是不装工具、双击就能看、方便分享。但 lnav 已经覆盖了过滤、合并和 SQL，现阶段单次日志不到 1MB，边际收益低。只有出现“给不装工具的人分享结果”这类明确需求时再做。

### 5.2 拉取阶段要不要用 `-log_files` 过滤

- **默认不过滤**：目前每次约 1MB，传输成本可以忽略。`directory.info` 是排查 jar 冲突和 classpath 的关键证据，`launch_container.sh` 是识别角色的依据。
- **日志很大时**（例如单个 executor 的 stdout 有几百 MB），可以分两次拉：
  1. `yarn logs -applicationId <id> -log_files stdout,stderr,prelaunch.err` 拉业务日志；
  2. `yarn logs -applicationId <id> -show_container_log_info` 拉元数据和大小清单。

  需要排查 classpath 时，再用 `-containerId <cid> -log_files directory.info` 单独拉。

  `-log_files` 是精确匹配。如果用 `-log_files_pattern`，注意它是 `find()` 子串匹配，要写成 `^stdout$` 这样的锚定形式。
- **慎用 `-size`**：截断后分段头里的 `LogLength` 仍是完整长度，splitlog 和按字节切分的自研拆分都会解析失败。如果确实要用，拆分器必须识别这种情况并明确报错或降级为按行切分，不能静默产出错误文件。
- **行尾必须保持 LF**：按字节切分依赖原始字节。目前脚本用 `WriteAllText(StdOut)` 直接写入，没有转换行尾，所以样本能解析成功。如果以后改成 `Out-File` 或让 git 做 CRLF 转换，就会破坏解析。
- 以上都是客户端读取参数，不修改集群配置。日志是否在边缘节点落盘取决于是否用 `-out`，而第 1 级方案不需要 `-out`。

### 5.3 不推荐的方向

- 在 Windows 上直接解析 HDFS 上的 TFile/IFile：需要配置 Hadoop 客户端，并且网络能直通 NameNode/DataNode；也没有成熟的独立读取库（见 2.2 节）。投入产出比低。
- 为“看一个文件”部署 ELK、Loki 等平台。
- `yarn logs -out` 在边缘节点落盘后再 tar 和 scp 回来：只按容器拆分，文件内仍混合各 LogType，与本地拆分相比没有优势，反而增加远端写操作和清理工作。

## 6. 未验证 / 风险

- lnav 交互式 TUI 在 Windows Terminal 下的体验，以及 `-I` 为何没有加载格式（实测改用 `-i` 后正常）。
- Toolong、logmerger、Logdy 都没有实测。Logdy 是否按时间排序多个源未核实。berublan Log Viewer 的更新时间未核实。
- splitlog 的已知限制（来自源码审阅，未逐一实测）：host 的正则是 `[^_]+`，主机名含下划线时会失败；严格要求 `LogAggregationType: AGGREGATED`，所以运行中应用的 `LOCAL` 段很可能会报错；遇到 `-size` 截断或 CRLF 转换过的文件也会失败。
- stderr 中 `UnsatisfiedLinkError: no gdalalljni` 的根因是推测，未核实。
- 集群侧 Web 查看路径（YARN UI2、JobHistory 日志页、AHS/JHS REST）是否可用没有探测，按边界要求未访问集群。需要的话可以由人工用浏览器打开 `http://<RM>:8088/ui2`，或在 RM 的 `/conf` 页面查看 `yarn.webapp.ui2.enable` 和 `yarn.log.server.url`。这两个都是只读操作。
- 以下几点来自调研 agent，没有逐条复核：AHS 日志端点由哪个 JIRA 引入、UI2 日志页在 3.3.2 上能否实际使用、Dr. Elephant 是否读容器日志。星数是近似值。

## 附录 A：lnav 自定义格式（已实测可用）

文件名 `yarn_app_log4j2.json`，用 `lnav -i yarn_app_log4j2.json` 安装：

```json
{
  "$schema": "https://lnav.org/schemas/format-v1.schema.json",
  "yarn_app_log4j2": {
    "title": "YARN app log4j2 (bracketed level)",
    "description": "%d{yyyy-MM-dd HH:mm:ss,SSS} [%t] [%c] [%p] - %m%n",
    "regex": {
      "std": {
        "pattern": "^(?<timestamp>\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2},\\d{3}) \\[(?<thread>[^\\]]*)\\] \\[(?<logger>[^\\]]*)\\] \\[(?<level>[A-Z]+)\\s*\\] - (?<body>.*)$"
      }
    },
    "level-field": "level",
    "body-field": "body",
    "value": {
      "thread": { "kind": "string", "identifier": true },
      "logger": { "kind": "string", "identifier": true },
      "level": { "kind": "string" }
    },
    "sample": [
      { "line": "2026-12-16 14:54:47,016 [Driver] [com.example.SomeClass] [INFO] - message text" }
    ]
  }
}
```

## 附录 B：主要来源

- lnav：https://github.com/tstack/lnav ，Release v0.14.1（Windows 资产和 digest 通过 `gh api repos/tstack/lnav/releases/tags/v0.14.1` 核对），https://docs.lnav.org/en/latest/formats.html ，https://docs.lnav.org/en/latest/performance.html
- splitlog：https://pypi.org/pypi/splitlog/json ，https://github.com/splitlog/splitlog
- klogg：https://github.com/variar/klogg ；LogExpert：https://github.com/LogExperts/LogExpert （Time sync 与 issue #151）；Toolong：https://github.com/Textualize/toolong ；logmerger：https://github.com/ptmcg/logmerger ；hl：https://github.com/pamburus/hl ；Logdy：https://github.com/logdyhq/logdy-core
- VS Code：https://marketplace.visualstudio.com/items?itemName=emilast.LogFileHighlighter
- Loki Promtail EOL：https://grafana.com/docs/loki/latest/send-data/promtail/
- Hadoop `yarn logs`：本地 `hadoop-yarn-client-3.3.6.jar` 中 `LogsCLI -help` 的输出，以及 `hadoop-yarn-common-3.3.6.jar` 中 `LogToolUtils` 的字节码
- Hadoop 3.3.2 源码：https://github.com/apache/hadoop/tree/rel/release-3.3.2/hadoop-yarn-project/hadoop-yarn （包括 `LogsCLI.java`、`LogToolUtils.java`、`yarn-default.xml`、`NMWebServices.java`、`HsWebApp`），以及 YARN-4309、YARN-7381、YARN-6929、YARN-6875
- YARN UI2：https://hadoop.apache.org/docs/r3.3.2/hadoop-yarn/hadoop-yarn-site/YarnUI2.html ；Spark v3.5.2 `docs/running-on-yarn.md`、`docs/monitoring.md`
- 其他项目：https://github.com/hammerlab/yarn-logs-helpers 、https://github.com/TarunParimi/yarn-log-splitter 、https://github.com/rkanter/ALFExploder 、https://github.com/linkedin/dr-elephant 、https://github.com/qubole/sparklens 、https://github.com/LucaCanali/sparkMeasure 、https://github.com/apache/ambari-logsearch 、https://github.com/cloudera/hue

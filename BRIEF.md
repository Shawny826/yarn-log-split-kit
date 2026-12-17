# BRIEF：YARN 聚合日志拆分器（第 1 级）

> 背景与选型依据：`docs/2026-12-16-yarn-aggregated-log-viewer-research.md`，第 5.1 节“第 1 级”。
> 工作规则：`AGENTS.md`（不访问集群；`samples/` 只读；不提交敏感信息）。
> `ref/`（源项目的提交脚本）只在所有者本机，不在 git 中。文中引用的脚本行号以那份脚本为准，第 7 步的脱敏摘录见附录 A。

## 1. 目标

用 PowerShell 实现一个本地拆分器，把 `yarn logs -applicationId <appId>` 的输出（参考样本 `samples/run-20261216-145322-6345c0/yarn.log`）拆成：

```
<OutDir>/
├── driver/
│   ├── stdout  stderr  prelaunch.out  prelaunch.err
│   └── _meta/  directory.info  launch_container.sh
├── executor-1/ ...（结构同上）
├── executor-2/ ...
├── index.json      # 角色 → 容器 ID、节点、来源依据、各 LogType 字节数、级别计数
└── timeline.log    # 所有容器 stdout/stderr 按时间合并，行首带角色和 LogType
```

完成后，这个拆分器要在 Windows 上接入源项目提交脚本 `submit-yarn-test.ps1` 的第 7 步（见附录 A）。接入本身不在本仓库做，本仓库只交付接入方案文档 `INTEGRATION.md`。

## 2. 交付物

| 文件 | 说明 |
|---|---|
| `src/Split-YarnLog.ps1` | 可以 dot-source 的函数文件，不依赖 `submit-yarn-test.ps1` 的任何辅助函数 |
| `tests/Split-YarnLog.Tests.ps1` | Pester 5 测试。人造的异常样本在测试运行时生成到 `$TestDrive`，不提交，也不写入 `samples/` |
| `INTEGRATION.md` | 第 7 步的接入方案：在哪里调用、失败怎么处理、高亮输出改成什么样，附可以直接套用的代码片段 |
| `README.md` 追加一节 | 使用方法：拆分命令，以及 lnav 查看命令 |

## 3. 输入格式（以样本为准，已核对全部 18 段；脱敏前后都成立）

每个容器的每个 LogType 是一段，每段都会重复容器头：

```
Container: <containerId> on <host>_<port>\n
LogAggregationType: AGGREGATED\n
<'=' × len(Container 行)>\n
LogType:<type>\n
LogLastModifiedTime:<date>\n
LogLength:<n>\n
LogContents:\n
<恰好 n 个字节的内容>                       ← 可以为 0 字节（如 prelaunch.err）
\nEnd of LogType:<type>\n
<'*' × (len("End of LogType:<type>") + 50)>\n
\n
```

- 全文件都是 LF，没有 BOM。上面两条分隔行的长度规则，在样本的 18 段里全部成立。
- 分段按字节切分：拿 `LogLength` 去取内容，不能按行去找结束标记。原因是内容里本身可能出现 `End of LogType:` 这样的文本。

## 4. 行为规格

### 4.1 拆分与校验（严格失败）

以下任一情况都必须抛出终止错误，错误信息里要带上**字节偏移、容器 ID、LogType 和原因**：

1. 头部行与第 3 节的格式不符。字段缺失、顺序错乱、`LogLength` 不是非负整数，都算不符。
2. 取完 `n` 个字节之后，后面不是 `\nEnd of LogType:<同一个 type>\n`。`-size` 截断（头部写的是完整长度，实际内容更短）和内容被改动，都会落到这一条。
3. 行尾被转换过（头部行以 `\r\n` 结尾）。要单独给出明确提示：“行尾被转换为 CRLF，请重新拉取原始输出”。
4. `LogAggregationType` 不是 `AGGREGATED`。当前场景只处理已经结束的应用。
5. LogType 或容器 ID 没通过白名单校验。LogType 只允许 `^[A-Za-z0-9._-]+$`，并且不能是 `.` 或 `..`；容器 ID 必须符合 `^container_(e\d+_)?\d+_\d+_\d+_\d+$`。
6. 同一个（容器，LogType）出现两次。
7. 两个容器被识别成同一个角色。
8. 输入文件为空，或者一段都没有找到。
9. `OutDir` 已经存在而且不为空。不覆盖，也不合并。

不准跳过坏段继续处理，也不准输出部分结果后返回成功。

### 4.2 角色识别

| 依据 | 角色 | `roleSource` |
|---|---|---|
| 该容器的 `launch_container.sh` 内容包含 `org.apache.spark.deploy.yarn.ApplicationMaster` | `driver` | `launch_container.sh` |
| 该容器的 `launch_container.sh` 内容匹配 `--executor-id (\d+)` | `executor-<N>` | `launch_container.sh` |
| 没有 `launch_container.sh`（例如拉取时用了 `-log_files` 过滤），且容器 ID 以 `_000001` 结尾 | `driver` | `container-suffix` |
| 其他情况 | `container-<末段 6 位>` | `container-suffix` |

说明：cluster 模式下 `maxAppAttempts=1`，`_000001` 就是 AM，也就是 Driver。

### 4.3 输出

- 内容文件写出的字节必须与原文对应片段**完全一致**。`directory.info` 和 `launch_container.sh` 放进 `<role>/_meta/`，其他 LogType 放进 `<role>/`。
- `index.json` 中每个角色至少包含以下字段：
  - `role`、`roleSource`、`containerId`、`node`；
  - `logTypes`：`{ <type>: <字节数> }`；
  - `levelCounts`：stdout 和 stderr 中带时间戳的行，按级别计数。
- `timeline.log`：
  - 来源：每个容器的 `stdout` 和 `stderr`。
  - 匹配带时间戳行的正则，与 `lnav/yarn_app_log4j2.json` 保持一致：`^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) \[([^\]]*)\] \[([^\]]*)\] \[([A-Z]+)\s*\] - (.*)$`。
  - 不匹配的非空行：级别标为 `RAW`（**不继承**上一行的级别），时间戳沿用同一文件里上一条记录的时间戳；如果前面还没有记录，时间戳为空，排在最前面。
  - 按时间戳字符串做稳定排序，相同时间戳保持原文件内的顺序。
  - 每行格式：`<ts 或 '-'，左对齐 23 宽> <role 左对齐 11> <logtype 左对齐 6> <level 左对齐 5> <原文>`。
- 函数返回一个对象，至少包含 `OutDir`、`IndexPath`、`TimelinePath`，以及与 `index.json` 内容相同的 `Containers` 数组。

### 4.4 高亮辅助

提供 `Get-YarnLogHighlight -OutDir <dir> -Pattern <regex>`。它只在各角色的 `stdout`、`stderr` 中查找匹配行，输出格式为 `[<role>/<logtype>] <行>`。接入时，`Pattern` 沿用脚本现有的 `'\[IsolatedYarnTestMain\]|ISOLATED_YARN_TEST_RESULT|Exception|Error:'`。

### 4.5 实现约束

- **兼容性**：在 `Set-StrictMode -Version Latest` 下必须能运行，因为 `submit-yarn-test.ps1` 第 167 行开启了 StrictMode。所有者还没确认本地用 Windows PowerShell 5.1 还是 pwsh 7，所以语法要同时兼容两者：不用 `??`、`?.`、三元运算符、`&&`/`||` 管道链、`ForEach-Object -Parallel`。可以用 PSScriptAnalyzer 的 `PSUseCompatibleSyntax` 规则（TargetVersions 包含 5.1）做静态检查。这条规则是否可用，以实际运行结果为准。
- **流式处理**：不得把整个输入一次性读入内存，禁止对输入用 `ReadAllBytes`、`Get-Content -Raw`。头部按字节逐行读取，内容按 `LogLength` 分块复制。
- **跨平台**：路径一律用 `Join-Path` 或 `[IO.Path]::Combine` 拼接。在 Linux 上开发，在 Windows 上使用。
- 函数参数不超过 3 个，单个函数尽量不超过 50 行。

## 5. 测试要求（Pester 5）

**样本正例**（`samples/` 只读）：

- 产出 18 个内容文件，每个文件的字节与原文片段一致（逐个比对 SHA256）。
- 角色和字节数等于下表：

| 角色 | 容器 | 节点 | directory.info | launch_container.sh | prelaunch.out | prelaunch.err | stderr | stdout |
|---|---|---|---:|---:|---:|---:|---:|---:|
| driver | `container_1777344560371_0024_01_000001` | `node-2_8041` | 7846 | 6393 | 100 | 0 | 95 | 14228 |
| executor-1 | `..._000002` | `node-4_38064` | 7903 | 6014 | 100 | 0 | 95 | 13045 |
| executor-2 | `..._000003` | `node-6_41167` | 7856 | 6018 | 100 | 0 | 95 | 13045 |

（以上是脱敏样本的实测值。2026-12-17 用 `proto/` 原型拆分核对过。）

- `timeline.log` 按时间非递减排列；时间线中能看到 driver、executor-1、executor-2 交错出现。参考数据：调研时 driver 14:54:10 → executor-1 14:54:29 → executor-2 14:54:38 → driver 14:54:42。
- 三个容器的 stderr 中都有 `UnsatisfiedLinkError`，`Get-YarnLogHighlight` 必须以 `[<role>/stderr]` 前缀输出这三处。

**异常样本**：在 `$TestDrive` 中由样本派生，每一种都要断言“抛错，并且错误信息包含原因”：

1. 整个文件 LF → CRLF。
2. 某段内容少掉若干字节，但 `LogLength` 不变（模拟 `-size` 截断）。
3. `End of LogType:` 行里的 type 与头部不一致。
4. `LogAggregationType: LOCAL`。
5. LogType 为 `../evil`。同时断言 `OutDir` 之外没有产生任何文件。
6. 删除所有 `launch_container.sh` 段，这种情况不应抛错：断言角色是 `driver`、`container-000002`、`container-000003`，`roleSource` 为 `container-suffix`。
7. 把某个 executor 的 `--executor-id 2` 等长替换为 `--executor-id 1`，使两个容器识别成同一角色。
8. 空文件；`OutDir` 已存在且不为空。

**性能**（打上 `Perf` 标签，默认不运行）：用样本分段拼出一个约 200MB、容器 ID 互不重复的合成文件，记录耗时。产物写到 `out/`。

## 6. 远端环境准备（deploy-sanjose：Ubuntu 24.04 aarch64）

- **pwsh**：从 GitHub Release `PowerShell/PowerShell` 下载 `linux-arm64` 的 tar.gz，解压到 `~/.local/opt/`。下载后核对官方给出的 SHA256。
- **Pester 5**：`Install-Module Pester -MinimumVersion 5.0 -Scope CurrentUser`。
- **lnav**：`lnav-0.14.1-linux-musl-arm64.zip`，Release 中有这个资产（2026-12-17 已确认）。下载后核对 Release 的 digest，然后 `lnav -i lnav/yarn_app_log4j2.json`。
- **Python 3.12**：系统已自带，只用于运行 `proto/` 做结果对照，可选。

## 7. 验收标准

1. 在远端执行 `pwsh -NoProfile -c 'Invoke-Pester ./tests -Output Detailed'`，除 `Perf` 外全部通过，并贴出真实输出。
2. 在样本上运行拆分器，然后用 lnav headless 模式检查：拆分出的 3 个 `stdout` 被识别为 `yarn_app_log4j2` 格式，`SELECT ... ORDER BY log_time` 的结果能跨容器交错。
3. `git diff --stat -- samples` 为空。
4. `INTEGRATION.md` 写明以下内容：
   - 调用点位于第 1770 行 `if ($logFetched)` 分支内，在保存 `yarn.log` 之后。
   - **拆分失败不能中断后面的远端清理**（第 1783 行起的 prune）：要明确打印失败原因，原始 `yarn.log` 照常保留。
   - 拆分失败是否影响最终退出码：给出建议方案，由所有者决定。
   - 高亮输出从全文件扫描改为 `Get-YarnLogHighlight`，并打印各角色的 WARN/ERROR 计数。
5. 写明哪些内容只在 Linux pwsh 7 上验证过，需要回到 Windows 复验。至少包括：5.1 兼容性、Windows 路径、lnav Windows 版。

## 8. 不在本次范围

- 静态 HTML 查看器（报告中的第 2 级）。
- 修改拉取方式（`-log_files` 过滤、分两次拉取）。
- 引入 splitlog 依赖。
- 修改 `ref/` 下的任何文件，或者访问任何集群。
- 把 `ref/` 或任何未脱敏内容加进 git。

## 附录 A：提交脚本第 7 步原文摘录（第 1740–1781 行，路径已脱敏）

接入点在 `if ($logFetched)` 分支里（原文第 1770 行起）。第 7 步结束后，紧接着是第 1783 行起的远端清理（prune），拆分失败不能跳过这一步。另外，脚本第 167 行开启了 `Set-StrictMode -Version Latest`。

```powershell
# 7. Best-effort diagnostic YARN log fetch & detached post-run pruning
# ------------------------------------------------------------------------------
if (-not [string]::IsNullOrWhiteSpace($submittedAppId) -and $reachedTerminal) {
    $localRunDir = Join-Path $LocalRunsRoot $RunId
    New-Item -ItemType Directory -Path $localRunDir -Force | Out-Null
    $localLogPath = Join-Path $localRunDir "yarn.log"

    Write-Info "Waiting for YARN log aggregation and fetching logs for $submittedAppId..."
    $logFetched = $false
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        Start-Sleep -Seconds 3
        $logScript = @"
set -euo pipefail
export HADOOP_HOME=/opt/hadoop3
export HADOOP_CONF_DIR=/opt/hadoop3/etc/hadoop
export PATH="`$HADOOP_HOME/bin:`$PATH"
yarn logs -applicationId $submittedAppId
"@
        try {
            $logRes = Invoke-RemoteBash $logScript 60
            if ($logRes.ExitCode -eq 0 -and -not [string]::IsNullOrWhiteSpace($logRes.StdOut)) {
                [System.IO.File]::WriteAllText($localLogPath, $logRes.StdOut, $Utf8NoBom)
                $logFetched = $true
                break
            }
        } catch {
            Write-WarnMsg "Log fetch attempt $attempt failed: $_"
        }
    }

    if ($logFetched) {
        Write-Info "Full YARN log saved to: $localLogPath"
        $logLines = Get-Content -LiteralPath $localLogPath
        $highlights = @($logLines | Where-Object { $_ -match '\[IsolatedYarnTestMain\]|ISOLATED_YARN_TEST_RESULT|Exception|Error:' })
        if ($highlights.Count -gt 0) {
            Write-Info "=== Key Driver/Test Output ==="
            $highlights | Select-Object -First 80 | ForEach-Object { Write-Host $_ }
        }
    } else {
        Write-WarnMsg "Aggregated logs not yet available. Run manually: ssh $SshHost 'bash -lc \"yarn logs -applicationId $submittedAppId\"'"
    }
}
```

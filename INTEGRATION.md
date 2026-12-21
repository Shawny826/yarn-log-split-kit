# PowerShell 拆分器接入方案

本文说明如何在源项目的 `submit-yarn-test.ps1` 第 7 步接入本仓库的 `src/Split-YarnLog.ps1`。这里只提供接入片段，不修改本仓库之外的提交脚本，也不连接任何集群。

## 调用位置与失败处理

调用点放在原脚本第 1770 行附近的 `if ($logFetched)` 分支内，并且必须在 `yarn.log` 保存完成后执行。拆分输出目录应使用该次运行目录中的固定子目录，例如 `split-yarn`。拆分器拒绝已存在的 `OutDir`，因此不能传入已经存在的目录。函数在 `OutDir` 的同一父目录下建立暂存目录，并在输入校验、文件生成和索引/时间线生成全部完成后再重命名发布。

拆分和高亮读取应各自放在 `try/catch` 中或置于同一 best-effort 保护块。拆分失败时明确打印错误并保留原始 `yarn.log`，不能 `throw` 出第 7 步，也不能跳过第 1783 行起的远端清理（prune）。本地输出目录不存在时，不会留下部分结果。暂存目录清理在函数内完成。拆分成功后，角色级别计数来自 `index.json`，高亮通过 `Get-YarnLogHighlight` 从各角色的 stdout、stderr 流式读取，最多展示 80 条。

```powershell
# 放在 if ($logFetched) 分支中，并确认 yarn.log 已经写入完成。
$splitOutDir = Join-Path $localRunDir 'split-yarn'
$splitResult = $null
try {
    . (Join-Path $PSScriptRoot 'Split-YarnLog.ps1')
    $splitResult = Split-YarnLog -LiteralPath $localLogPath -OutDir $splitOutDir

    foreach ($container in $splitResult.Containers) {
        Write-Info ("YARN log {0}: WARN={1}, ERROR={2}" -f `
            $container.role, $container.levelCounts.WARN, $container.levelCounts.ERROR)
    }

    Get-YarnLogHighlight -OutDir $splitResult.OutDir `
        -Pattern '\[IsolatedYarnTestMain\]|ISOLATED_YARN_TEST_RESULT|Exception|Error:' |
        Select-Object -First 80 |
        ForEach-Object { Write-Info $_ }
}
catch {
    Write-Warning ("YARN 日志拆分或高亮失败，原始 yarn.log 已保留，继续远端清理：{0}" -f $_.Exception.Message)
}

# 保持原脚本紧接着执行的第 1783 行起 prune 逻辑，不要在上面的 catch 中退出。
```

### 最终退出码建议

建议拆分失败只影响诊断信息，不覆盖提交脚本根据远端测试结果确定的最终退出码。第 7 步已经是 best-effort 日志拉取，而且保留了原始日志，拆分失败可通过告警和未生成的 `split-yarn` 目录辨识。是否采用该策略由源项目所有者决定。本接入片段只捕获并告警，不对最终退出码作决定，也不应在 prune 之前调用 `exit`。

## 字节与文本编码边界

拆分器对 `yarn.log` 按字节解析，输出的每个容器 LogType 都按 `LogLength` 原样复制。时间线和高亮使用 UTF-8 解码，非法 UTF-8 字节在派生文本中显示为 U+FFFD。原始分拆文件不经过文本解码和重编码。

附录 A 的 `Invoke-RemoteBash` 把远端标准输出保存在 `StdOut` 字符串中，再以 UTF-8 写入 `yarn.log`。这条链路存在尚未验证的字节保真假设。字符串只能保留 SSH 层解码后仍存在的信息，不能恢复此前已经被解码或重编码改变的源字节。本仓库的字节级测试只验证拆分器收到文件后的行为，不能验证 SSH 层。

接入源项目之前至少需要验证以下事项：

- 有效 UTF-8 的非 ASCII 日志经过 `StdOut` 字符串和 UTF-8 写文件后，字节与远端原始输出一致。
- 远端 LF 经 SSH、PowerShell 字符串和写文件流程后没有变成 CRLF。
- Windows PowerShell 5.1 通过 SSH 捕获标准输出时使用的解码方式是否为 OEM 代码页，以及非 ASCII 字节是否因此变化。
- 如果任一验证失败，应由所有者决定是否调整远端拉取/保存接口。不得把拆分器描述为能够恢复进入 `yarn.log` 前已变化的字节。

## 已验证范围与 Windows 复验项

当前交付在 Linux ARM64 的 PowerShell 7.7.1 和 Pester 5.7.1 下运行了非性能测试。PSScriptAnalyzer 的 `PSUseCompatibleSyntax` 规则以 Windows PowerShell 5.1 为目标通过。静态语法兼容检查不等于 Windows PowerShell 5.1 运行验证。

2026-12-21 的一次真实性能用例生成了 200,014,950 字节输入，使用 25 个容器、2000 条长日志行。构造耗时 0.130 秒，拆分耗时 10.946 秒，进程峰值工作集 316.6 MiB，初始时间线排序块 12 个，拆分输出共 400,008,040 字节。度量来自 Linux ARM64 PowerShell 7.7.1，供基线参考，不构成 Windows 性能承诺。夹具需先设置 `$env:YARN_LOG_SPLIT_RUN_PERF = '1'`，再运行 `Invoke-Pester -Path ./tests -Output Detailed -Tag Perf`。

同次复核中，Pester 5.7.1 默认运行有 18 项非性能测试通过、性能项跳过；Pester 6.3.0 默认运行结果相同。PSScriptAnalyzer 对拆分器和测试运行 `PSUseCompatibleSyntax`，目标版本为 5.1，没有报告问题。lnav 0.14.1 的隔离格式配置加载了样本 148 行，全部识别为 `yarn_app_log4j2`，时间范围为 14:54:10.001 至 14:54:54.457，输出按时间跨容器交错。

回到 Windows 后应复验以下内容：

- Windows PowerShell 5.1 下的 StrictMode、Pester 5 测试和文件系统 API 行为。
- Windows 路径规范化、保留设备名及大小写冲突行为。
- 路径过长情况下的暂存目录创建、发布、错误上下文和失败清理。Windows 路径长度策略可能受系统配置影响。
- `Get-YarnLogHighlight` 在 `Select-Object -First 80` 提前停止后是否立即释放文件句柄。
- lnav Windows 版能否通过正常安装路径加载 `lnav/yarn_app_log4j2.json`，并识别 UTF-8 日志及跨角色排序。当前在 lnav 0.14.1 ARM64 Linux 上将格式置于隔离配置目录，并以 `-I` 加载该目录，脱敏样本的 148 行均由 `yarn_app_log4j2` 识别，解析时间范围为 2026-12-16 14:54:10.001 至 14:54:54.457。Windows 的安装和查看流程仍待复验。
- 附录 A SSH 标准输出到 `yarn.log` 的字节保真检查。

拆分器假设运行期间没有其他进程创建目标 `OutDir` 或修改其父目录。暂存目录和目标目录在同一父目录，以同文件系统目录重命名发布。该单写入者假设也适用于源项目的调用方式。

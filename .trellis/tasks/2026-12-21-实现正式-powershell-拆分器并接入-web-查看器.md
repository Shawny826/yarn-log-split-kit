# 实现正式 PowerShell 拆分器并接入 Web 查看器
- Status: closed
- Goal: 实现符合 BRIEF 严格字节解析、角色识别、索引和时间线要求的 PowerShell 拆分器，并让 Web 查看器可以加载正式拆分器输出和内置脱敏样例。
- Acceptance criteria:
  - `src/Split-YarnLog.ps1` 提供 `Split-YarnLog` 和 `Get-YarnLogHighlight`，在 PowerShell StrictMode 下可加载。
  - 脱敏样本成功拆分为 3 个角色、18 个内容文件，内容字节与样本一致，生成 `index.json`、`timeline.log`。
  - 格式错误、路径穿越、CRLF、长度截断、重复段、角色冲突和失败发布会终止并清理暂存目录。
  - `tests/Split-YarnLog.Tests.ps1` 覆盖成功路径和主要异常路径，默认测试不包含性能夹具。
  - Web 查看器可加载正式 `containers` 数组索引、选择本地输出目录，并在 Pages 内置样例中显示拆分日志。
  - 真实可执行测试通过，样本目录保持无差异，提交并推送远端。

## Done
- Implemented `src/Split-YarnLog.ps1` with byte-oriented framing validation, staged output publication, role detection, stable external timeline sorting, index generation, and streaming highlight reads.
- Added 19 Pester tests. A plain `Invoke-Pester -Path ./tests` passed 18 non-performance tests and skipped the performance test under both Pester 5.7.1 and 6.3.0 with PowerShell 7.7.1 ARM64.
- Ran the opt-in performance test with a 200,014,950-byte input. It reported 0.130 seconds to construct the input, 10.946 seconds to split, 316.6 MiB process peak working set, 12 initial timeline sort blocks, and 400,008,040 output bytes.
- PSScriptAnalyzer `PSUseCompatibleSyntax` found no issues in source or tests for a PowerShell 5.1 target.
- Verified lnav 0.14.1 parses 148 sample stdout lines under the custom format and orders records across roles.
- Rebuilt the Pages demo using the PowerShell splitter and verified the HTML, index, timeline, and three stdout files through local HTTP.
- Ran a local DOM interaction smoke test against the built Pages artifact. The built-in sample loaded with 3 roles, 18 log files, and 166 timeline records, and an executor stdout view rendered.
- Tightened malformed end-framing errors to report the `LogLength` boundary and added an exact-offset regression test.
- Independent review found an empty `LogLastModifiedTime` value could pass due to an off-by-one substring boundary. Fixed it and added exact-offset tests for empty and space-only values.
- Made the Perf test skip unless `YARN_LOG_SPLIT_RUN_PERF=1` is explicitly set. Added the local Pester and lnav usage commands to README.
- Added comment-based `Split-YarnLog` help that states the documented single-writer publish assumption.
- Added `INTEGRATION.md` with integration guidance and explicit Windows/SSH byte-boundary follow-up checks. Updated README and the Pages workflow.

## Next
1. Re-run the Pages build and UI interaction smoke test on the final source, then check `git diff` and `samples/`. (Done.)
2. Close and record this task with the independent review findings addressed. (Done.)
3. Commit and push only the approved source changes, then verify the Pages workflow deployment. (Done: commit `8e3263a`, Pages run `50778510831` succeeded.)

## Decisions
- Preserve raw LogType file bodies byte-for-byte and derive timeline/highlight text from UTF-8 decoding.
- Publish output through a sibling staging directory after validating the entire input.
- Leave the source project's remote-submit script untouched. Its SSH/string/UTF-8 path needs owner-side validation.
- Keep the performance test opt-in with the `Perf` tag. Its Linux ARM64 measurements are reference data rather than Windows performance guarantees.
- Require `YARN_LOG_SPLIT_RUN_PERF=1` before the tagged performance test runs, so an unconfigured full Pester run cannot generate the 200 MB fixture.
- Do not treat the PowerShell 5.1 syntax analyzer result as a Windows runtime test.

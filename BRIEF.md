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
└── timeline.log    # 所有容器 stdout/stderr 按时间合并，每行含时间戳、角色、LogType 和级别
```

完成后，这个拆分器要在 Windows 上接入源项目提交脚本 `submit-yarn-test.ps1` 的第 7 步（见附录 A）。接入本身不在本仓库做，本仓库只交付接入方案文档 `INTEGRATION.md`。

## 2. 交付物

| 文件 | 说明 |
|---|---|
| `src/Split-YarnLog.ps1` | 可以 dot-source 的函数文件，不依赖 `submit-yarn-test.ps1` 的任何辅助函数 |
| `tests/Split-YarnLog.Tests.ps1` | Pester 5 测试。人造的异常样本在测试运行时生成到 `$TestDrive`，不提交，也不写入 `samples/`；性能夹具及输出写到 `out/` |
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

- 样本的外层 framing 行均为 LF，文件头没有 BOM；上面两条分隔行的长度规则，在样本的 18 段里全部成立。`LogContents` 是不透明字节区间，允许出现任意内容字节并原样复制；不能因为内容中出现 CR 字节就把它当作外层 CRLF。
- 分段按字节切分：拿 `LogLength` 去取内容，不能按行去找结束标记。原因是内容里本身可能出现 `End of LogType:` 这样的文本。
- 解析器按字节验证外层 framing。除 LF 结束符外，外层 framing 行只允许可打印 ASCII 字节 `0x20–0x7E`，行内容最多 8192 字节（不含结尾 LF）。字段必须按上面顺序各出现一次，不接受缺失、重复或额外字段；`Container` 行、分隔行、`LogContents` 头和结束标记行均以单个 LF 结束。`=` 的字节数等于 `Container` 行不含 LF 的字节数；`*` 的字节数等于结束标记文本的 ASCII 字节数加 50。文件开头不接受 BOM，最后一个段结束后必须正好到 EOF，不跳过前置或尾随垃圾。
- 字段的大小写、顺序和冒号空格按代码块逐字匹配：`LogAggregationType: ` 后接值，`LogType:`、`LogLastModifiedTime:`、`LogLength:` 和 `LogContents:` 后不加空格。`LogLastModifiedTime` 的值只能包含可打印 ASCII 字节，且至少含一个非空格字符，保留但不解释其日期语义。`Container` 行中的最后一个下划线之后必须是十进制 port，范围为 1 到 65535；之前为非空且不含空白的可打印 ASCII host，host 可含下划线。
- `LogContents` 是不透明字节区间，严格读取 `LogLength` 个字节并原样复制。解析器不得在内容中搜索结束标记；CRLF 检查针对外层 framing 行，内容字节由长度边界确定并保持原样。
- 每段结束标记的 LF 后必须紧接恰好 `len(End of LogType:<type>)+50` 个 `*` 和两个 LF；除文件最后一个段外，下一字节必须开始下一条 `Container:` 行。

## 4. 行为规格

### 4.1 拆分与校验（严格失败）

公开拆分函数为 `Split-YarnLog -LiteralPath <string> -OutDir <string>`，两个参数都必填并按字面路径处理。输入路径必须指向可读文件，输出目录的父目录必须已存在且可写。对缺失输入、目录输入、路径无效和文件系统访问失败，都抛出终止错误。

以下任一情况都必须抛出终止错误。解析错误统一带零起始字节偏移、容器 ID、LogType 和原因；在相应字段尚未解析出来时用 `未知`。行级 framing 错误报告该行首字节偏移；长度后标记错误报告 `LogLength` 指向的下一字节偏移；提前 EOF 报告输入文件长度；空文件报告偏移 `0`；重复段或节点身份冲突报告第二次出现的对应字段行首偏移；角色冲突报告后出现容器的首个 `Container` 行偏移，并将 LogType 标为 `不适用`。文件系统错误统一使用 `字节偏移=不适用; 容器 ID=不适用; LogType=不适用`，并写明路径和原因。

1. 头部、分隔线或段尾与第 3 节的字节格式不符。字段缺失、重复、顺序错乱、存在未知字段，或 `LogLength` 不是仅含 ASCII `[0-9]` 的非负十进制整数、超出 `Int64` 范围、与当前偏移相加会溢出，都算不符。
2. 声明长度大于剩余输入时，报“内容提前 EOF”；恰好读取 `n` 个字节后，后面不是 `\nEnd of LogType:<同一个 type>\n` 时，报“LogLength 与结束标记不匹配”。两类错误都覆盖 `-size` 截断和内容被改动，不能尝试重新同步到后一个 `Container:`。
3. 任一外层 framing 行尾被转换为 CRLF（例如头部行或分隔行以 `\r\n` 结尾）。此检查优先于该行的字段语法、字符集检查和结束标记检查，并单独给出明确提示：“行尾被转换为 CRLF，请重新拉取原始输出”。`LogContents` 内的 CR 或 CRLF 属于内容，不触发此错误。
4. `LogAggregationType` 不是 `AGGREGATED`。当前场景只处理已经结束的应用。
5. LogType 或容器 ID 没通过白名单校验。LogType 只允许最多 255 个 ASCII 字节且符合 `^[A-Za-z0-9._-]+$`，并且不能是 `.` 或 `..`；容器 ID 必须符合 ASCII `^container_(e[0-9]+_)?[0-9]+_[0-9]+_[0-9]+_[0-9]+$`。在打开该段的暂存文件前完成校验。还要拒绝 Windows 保留设备名（`CON`、`PRN`、`AUX`、`NUL`、`COM1`–`COM9`、`LPT1`–`LPT9`，忽略大小写并按第一个点前的名称判断，包括带扩展名的保留名）、末尾为点的 LogType，以及与角色目录保留名 `_meta` 大小写不敏感冲突的 LogType，并在同一个角色目录内拒绝会映射到同一 Windows 文件名的不同 LogType（例如只在大小写上不同）。
6. 同一个（容器，LogType）出现两次，按 Windows 不区分大小写的文件名语义检查冲突。
7. 两个容器被识别成同一个角色，角色名按 Windows 不区分大小写语义检查冲突。
8. 同一个容器 ID 在不同段中对应不同 host/port 时失败；同一段集合中同一容器的节点身份必须一致。
9. 输入文件为空，或者一段都没有找到。
10. `OutDir` 已经存在，无论为空目录、非空目录还是文件，都以终止错误拒绝。不覆盖，也不合并。若路径无法规范化，或其父目录不存在/不可写，也以终止错误报告。

不准跳过坏段继续处理，也不准输出部分结果后返回成功。

#### 输出暂存和失败清理

- 在解析和全部校验完成前，不在最终 `OutDir` 中创建可见结果。先在 `OutDir` 同一父目录、同一文件系统中创建唯一暂存目录，所有中间文件和最终文件都写入该目录。
- 解析阶段把每段正文流式写入以段序号命名的暂存文件（例如 `segment-00000001.bin`）；禁止把未经白名单验证的容器 ID、LogType 或识别结果用于暂存路径。只有整个输入文件通过校验并到达 EOF 后，才统一完成所有容器的角色映射和冲突检查，再把段文件放到角色目录下。
- 完成解析、角色冲突检查、内容文件、索引和时间线后，才用一次同文件系统目录重命名发布暂存目录。若目标路径已被其他进程创建，发布必须失败且不得触碰该路径。发生可捕获错误时，删除本次创建的暂存目录；不得删除、覆盖或合并其他路径。
- 实现假设本次运行期间没有其他进程修改 `OutDir` 的父目录；该单写入者假设须在函数帮助和集成文档中说明。
- 路径穿越测试在失败返回后检查最终 `OutDir` 和本次暂存目录均无残留文件；“OutDir 之外无文件”指失败返回后的状态，不约束运行期间的同父目录暂存目录。

### 4.2 角色识别

| 依据 | 角色 | `roleSource` |
|---|---|---|
| 该容器的 `launch_container.sh` 内容包含 `org.apache.spark.deploy.yarn.ApplicationMaster` | `driver` | `launch_container.sh` |
| 该容器的 `launch_container.sh` 内容匹配 ASCII `--executor-id ([0-9]+)` | `executor-<N>` | `launch_container.sh` |
| 没有 `launch_container.sh`（例如拉取时用了 `-log_files` 过滤），且容器 ID 以 `_000001` 结尾 | `driver` | `container-suffix` |
| 其他情况 | `container-<末段 6 位>` | `container-suffix` |

说明：cluster 模式下 `maxAppAttempts=1`，`_000001` 就是 AM，也就是 Driver。

- 先收集一个容器的所有段，再统一识别角色；不能假定 `launch_container.sh` 一定先于 stdout/stderr 出现。若启动脚本存在但没有匹配到上述特征，按最后一行“其他情况”回退。若启动脚本同时包含 AM 与 executor 特征，AM 规则优先；存在多个 executor 匹配时使用第一个。
- `launch_container.sh` 按 ASCII 字节以最多 64 KiB 的块分批扫描角色标识，扫描窗口需保留跨块匹配状态，并确保完整读取 executor 编号，不能在块边界截断数字；不得为了角色判断把整个脚本载入内存。识别到 executor 后仍需扫描到段尾，以便确认是否有优先级更高的 AM 特征。
- “末段 6 位”指容器 ID 最后一个下划线分隔字段的末尾至多 6 个 ASCII 数字，不足 6 位时保留实际位数，不补零。

### 4.3 输出

- 内容文件写出的字节必须与原文对应片段**完全一致**。LogType 精确匹配 `directory.info` 和 `launch_container.sh` 时放进 `<role>/_meta/`，其他 LogType 放进 `<role>/`。
- `index.json` 使用 UTF-8 无 BOM 和 LF，根对象固定包含 `containers` 数组。数组每项代表一个角色，并至少包含以下字段：
  - `role`、`roleSource`、`containerId`、`node`；
  - `logTypes`：`{ <type>: <字节数> }`；
  - `levelCounts`：stdout 和 stderr 中完整匹配时间戳正则的行，按提取到的级别字符串计数；`RAW` 行不计入。`WARN` 和 `ERROR` 键始终存在，没有匹配项时为 `0`，其他级别只在出现时列出。
- `Containers` 是由 `PSCustomObject` 组成的数组，即使只有一个元素也保留数组形状；每项的字段、嵌套对象和数值与 `index.json` 的 `containers` 经 `ConvertFrom-Json` 读取后的对应项一致。数组按输入中该角色首次出现的段序排列；同一个容器的段顺序不影响角色顺序。
- `timeline.log`：
  - 来源：每个容器的 `stdout` 和 `stderr`。
  - 匹配带时间戳行的正则，与 `lnav/yarn_app_log4j2.json` 保持字段结构一致，数字限定为 ASCII `[0-9]`：`^([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3}) \[([^\]]*)\] \[([^\]]*)\] \[([A-Z]+)\s*\] - (.*)$`。
  - 不匹配的非空行：级别标为 `RAW`（**不继承**上一行的级别），时间戳沿用同一 LogType 文件里上一条带时间戳的记录；如果此前没有记录，时间戳为空。空行忽略，含空格或制表符的行属于非空行，保留为 `RAW`。
  - 空时间戳排在所有有时间戳的记录之前。有时间戳的记录按固定格式时间戳字符串升序。相同时间戳按原聚合输入中的段序号、再按段内行序号稳定排序；空时间戳记录也按同一序号规则排序。
  - 时间戳比较使用序数字符串比较（`Ordinal`），不得受当前区域设置影响。
  - 时间线不得把所有记录累积在内存中。排序记录按序列化大小不超过 16 MiB 切块写入暂存目录；超出单块预算的单条记录独立成块。多路合并每趟最多 32 路，成功或失败时清理临时排序文件。排序阶段内存不随总记录数增长，但匹配和输出一条记录时会处理完整日志行，额外内存随最长单行长度增长。
  - stdout/stderr 的时间线解析和高亮读取统一按 UTF-8 解码，非法字节替换为 U+FFFD；原始分拆文件仍按字节精确保存。输入内容按 CRLF、LF 或 CR 分行并去除行结束符，末尾行结束符不额外产生一条记录。用 UTF-8 无 BOM 和 LF 写出时间线；字段宽度是最小宽度，过长字段不截断。
  - 每行格式：`<ts 或 '-'，左对齐 23 宽> <role 左对齐 11> <logtype 左对齐 6> <level 左对齐 5> <message>`。匹配时间戳的行，其 `message` 是匹配分隔符 ` - ` 之后的消息体；RAW 行的 `message` 是去掉行结束符后的完整原始行。这样避免重复显示已单独输出的时间戳和级别。
- 函数返回一个 `PSCustomObject`，至少包含规范化绝对路径 `OutDir`、`IndexPath`、`TimelinePath`，与 `index.json` 内容相同的 `Containers` 数组，以及 `TimelineSortBlockCount`（写入暂存区的初始有序块数，不计归并产生的中间块；无记录时为 `0`）。

### 4.4 高亮辅助

提供 `Get-YarnLogHighlight -OutDir <dir> -Pattern <regex>`。`OutDir` 按字面路径处理。函数按 `index.json` 中 `containers` 的顺序处理角色，每个角色先读 `stdout` 再读 `stderr`，以 UTF-8（非法字节替换为 U+FFFD）逐行流式读取，输出格式为 `[<role>/<logtype>] <行>`，单行作为完整字符串匹配 Pattern 并输出。文件不存在时跳过该 LogType；文件存在但不可读或目标为目录时抛出终止错误。读取索引后须检查根对象、`containers` 数组和每项 `role` 字段，角色名必须大小写敏感地匹配 `\A(?:driver|executor-[0-9]+|container-[0-9]{1,6})\z`，之后才能用于拼接路径。缺少或无法解析 `index.json`、索引结构无效、非法正则和文件读取失败时抛出终止错误。正则大小写行为与现有 PowerShell `-match` 一致（不区分大小写）。结果逐条写入成功输出流，不先聚合全部命中项，以支持调用端使用 `Select-Object -First 80`。接入时，`Pattern` 沿用脚本现有的 `'\[IsolatedYarnTestMain\]|ISOLATED_YARN_TEST_RESULT|Exception|Error:'`；接入端最多显示前 80 条高亮，避免大量输出。

### 4.5 实现约束

- **兼容性**：在 `Set-StrictMode -Version Latest` 下必须能运行，因为 `submit-yarn-test.ps1` 第 167 行开启了 StrictMode。所有者还没确认本地用 Windows PowerShell 5.1 还是 pwsh 7，所以语法要同时兼容两者：不用 `??`、`?.`、三元运算符、`&&`/`||` 管道链、`ForEach-Object -Parallel`。可以用 PSScriptAnalyzer 的 `PSUseCompatibleSyntax` 规则（TargetVersions 包含 5.1）做静态检查。这条规则是否可用，以实际运行结果为准。
- **PowerShell 5.1 API 兼容**：`ConvertTo-Json` 显式使用 `-Depth 10`；输出 JSON 时规范化为 LF 并使用 UTF-8 无 BOM。不得依赖 pwsh 7 才支持的 `Join-Path` 多段参数或 `-Encoding utf8NoBOM`，多段路径使用嵌套 `Join-Path` 或 `[IO.Path]::Combine`。支持 `-LiteralPath` 的文件系统 cmdlet 必须使用该参数；没有字面路径参数的操作使用 `[IO]` 文件系统 API，避免把外部路径交给会展开通配符的 `-Path`。
- **流式处理**：不得把整个输入一次性读入内存，禁止对输入用 `ReadAllBytes`、`Get-Content -Raw`。头部按字节逐行读取，内容按 `LogLength` 分块复制。
- **时间线内存**：禁止将全量时间线记录收集到单个无界数组后排序。排序块按序列化大小最多 16 MiB，超预算的单条记录独立成块，多路归并每趟最多 32 路。时间戳匹配和时间线消息输出会处理完整单行，额外工作内存随最长单行长度增长，见第 9 节待确认项。
- **元数据内存**：为等待可能后置的 `launch_container.sh` 并完成角色校验，允许保留每个容器的必要元数据，但不得保留全部日志正文；必须流式处理输入，正文按固定大小块复制，角色识别所需启动脚本内容分块扫描。
- **编码边界**：拆分输出的业务内容按原始字节复制。用于识别时间戳、级别和高亮的文本编码及无效字节处理策略必须显式写在实现/集成文档中，不得借文本读取器重新写回原始拆分文件。
- **跨平台**：路径一律用 `Join-Path` 或 `[IO.Path]::Combine` 拼接。在 Linux 上开发，在 Windows 上使用。
- 函数职责保持单一，参数应使用具名参数并避免不必要的状态传递。核心解析和归并热路径不为满足行数限制而拆成高频 PowerShell 函数调用。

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
5. LogType 为 `../evil`。同时断言错误上下文包含 LogType 白名单原因，`OutDir` 没有部分结果，本次调用创建的暂存目录已清理。检查点是失败返回后，不存在本次调用遗留的 `OutDir` 或暂存文件。
6. 删除所有 `launch_container.sh` 段，这种情况不应抛错：断言角色是 `driver`、`container-000002`、`container-000003`，`roleSource` 为 `container-suffix`。
7. 把某个 executor 的 `--executor-id 2` 等长替换为 `--executor-id 1`，使两个容器识别成同一角色。
8. 空文件；非空文件但找不到任何段；`OutDir` 已存在且为空、已存在且非空、或目标为文件。OutDir 拒绝时断言原有路径内容未改变。
9. 字段缺失或顺序错误、负数/带空格/非 ASCII `LogLength`、超出 `Int64` 的长度、等号/星号分隔线长度错误、段尾后有垃圾字节、重复（容器，LogType）、无效容器 ID，以及大小写不同但会映射到同一 Windows 文件名的 LogType。每项都断言错误原因和统一错误上下文。
10. 一个 LogContents 内含字面文本 `End of LogType:`、有效 UTF-8 非 ASCII 文本、非法 UTF-8 字节，以及一个零字节内容段；断言拆分器严格按长度切分，输出文件字节与源片段 SHA256 一致。非法 UTF-8 只允许在派生时间线/高亮文本中替换为 U+FFFD，不能改动分拆文件。
11. 在一个有效段之后追加坏段，失败返回后断言最终 `OutDir` 没有部分内容，且本次运行新建的暂存目录已清理。
12. 同一个 container ID 出现不一致的 host/port 时失败；主机名和 port 的提取正确支持 host 中含下划线。
13. 角色识别测试覆盖 AM 与 executor 特征同时出现时 AM 优先，AM 标识本身跨越 64 KiB 扫描块时仍能识别；executor 前缀/分隔符与编号、编号内部跨块时仍完整识别，跨块后续数字必须并入完整编号；全角数字不得匹配 ASCII executor 编号。
14. 边界测试覆盖文件头 BOM、超过 8192 字节的外层 framing 行、256 字节 LogType、Windows 保留设备名（如 `CON`、`nul.txt`、`COM1.log`）、末尾为点的 LogType（`foo.`）以及与 `_meta` 冲突的 `_META`。
15. 序列化测试断言 `index.json` 与 `timeline.log` 无 BOM 且只含 LF 行尾，单角色时 `containers` 仍为 JSON 数组；`levelCounts.WARN` 和 `levelCounts.ERROR` 缺少匹配时为 `0`。
16. 高亮测试覆盖缺失或无效 `index.json`、包含尾部换行或大小写不同的索引角色、缺少 stdout/stderr 文件时跳过、目录冒充日志文件时报错、大小写不敏感匹配，以及经 `Select-Object -First 1` 提前结束后输出文件可立即删除。

所有解析失败用例均检查上下文格式：已知信息必须匹配输入段，未知容器/LogType 使用 `未知`，位置为零起始字节偏移或 EOF 偏移。对每个通过字节替换构造的异常样本，断言准确的预期偏移；提前 EOF 的偏移等于输入文件长度。文件系统错误使用 `不适用` 字段并包含相关路径。CRLF 用例还须断言明确提示“行尾被转换为 CRLF，请重新拉取原始输出”，且故意放入 LogContents 的 CRLF 不会误报。

**性能**（打上 `Perf` 标签）：按样本格式生成约 200,000,000 字节的合成文件，使用 20–50 个唯一容器和角色，重复放大 `stdout`/`stderr` 正文，避免通过数千个容器和数万份小文件达到目标体积。记录拆分耗时、峰值工作集内存和 `TimelineSortBlockCount`（写入暂存区的初始有序块数，不计归并产生的中间块）。输入及输出产物写到 `out/`。单独记录合成输入的构造耗时。Perf 用例当前只报告度量值，硬性内存通过阈值待所有者决定；默认测试命令显式排除 `Perf`，需要性能验证时单独选择该标签运行。

## 6. 远端环境准备（deploy-sanjose：Ubuntu 24.04 aarch64）

- **pwsh**：从 GitHub Release `PowerShell/PowerShell` 下载 `linux-arm64` 的 tar.gz，解压到 `~/.local/opt/`。下载后核对官方给出的 SHA256。
- **Pester 5**：`Install-Module Pester -MinimumVersion 5.0 -Scope CurrentUser`。
- **lnav**：`lnav-0.14.1-linux-musl-arm64.zip`，Release 中有这个资产（2026-12-17 已确认）。下载后核对 Release 的 digest，然后 `lnav -i lnav/yarn_app_log4j2.json`。
- **Python 3.12**：系统已自带，只用于运行 `proto/` 做结果对照，可选。

## 7. 验收标准

1. 在远端执行 `pwsh -NoProfile -c 'Invoke-Pester -Path ./tests -Output Detailed -ExcludeTagFilter Perf'`，全部非性能测试通过，并贴出真实输出。性能测试仅在单独指定 `Perf` 标签时运行。
2. 在样本上运行拆分器，然后用 lnav headless 模式检查：拆分出的 3 个 `stdout` 被识别为 `yarn_app_log4j2` 格式，`SELECT ... ORDER BY log_time` 的结果能跨容器交错。
3. `git diff --stat -- samples` 为空。
4. `INTEGRATION.md` 写明以下内容：
   - 调用点位于第 1770 行 `if ($logFetched)` 分支内，在保存 `yarn.log` 之后。
   - **拆分失败不能中断后面的远端清理**（第 1783 行起的 prune）：要明确打印失败原因，原始 `yarn.log` 照常保留。
   - 拆分失败是否影响最终退出码：给出建议方案，由所有者决定。
   - 高亮输出从全文件扫描改为 `Get-YarnLogHighlight`，并打印各角色的 WARN/ERROR 计数。
5. 写明哪些内容只在 Linux pwsh 7 上验证过，需要回到 Windows 复验。至少包括：5.1 兼容性、Windows 路径（包含路径过长时的清理和错误信息）、lnav Windows 版。
6. `INTEGRATION.md` 明确记录附录 A 的 `StdOut` 字符串经 UTF-8 写入 `yarn.log` 的字节保真假设及尚未验证的边界；可验证项至少包含有效 UTF-8 非 ASCII 日志的字节往返、远端 LF 是否转换为 CRLF，以及 Windows PowerShell 5.1 是否使用 OEM 代码页解码 SSH 标准输出。不得声称拆分器能恢复在进入文件前已由字符串解码/重编码改变的字节。
7. Pester 断言 `index.json` 的 `containers` 与函数返回对象 `Containers` 结构和值相同，并覆盖时间戳并列、空时间戳、RAW 连续行及纯空格行的排序规则。
8. Pester 在 dot-source 拆分器前启用 `Set-StrictMode -Version Latest`，确认所有公开函数和异常路径在 StrictMode 下工作。

## 8. 不在本次范围

- 静态 HTML 查看器（报告中的第 2 级）。
- 修改拉取方式（`-log_files` 过滤、分两次拉取）。
- 引入 splitlog 依赖。
- 修改 `ref/` 下的任何文件，或者访问任何集群。
- 把 `ref/` 或任何未脱敏内容加进 git。

## 9. 实现/集成前置确认

- **退出码策略**：拆分失败是否影响提交脚本最终退出码仍由所有者决定。`INTEGRATION.md` 给出建议和影响说明，不在本 BRIEF 中替所有者作决定。
- **输入字节保真**：附录 A 中 `Invoke-RemoteBash` 的 `StdOut` 是字符串，当前仓库无法验证源项目 SSH 层的解码过程。回到源项目接入前，必须确认有效 UTF-8（含非 ASCII 字符）经该链路写入 `yarn.log` 后能保留原字节，并确认远端 LF 未被转换为 CRLF、Windows PowerShell 5.1 未用 OEM 代码页解码 SSH 标准输出；若任一条件不成立，先由所有者决定如何调整拉取/保存接口。本仓库不修改 `ref/`。
- **时间线字段**：现有原型的 `timeline.log` 省略线程名和 logger 名，只输出时间戳、角色、LogType、级别和消息。是否保留 `[thread] [logger]` 属于排障信息密度选择，当前 BRIEF 延续原型行为。
- **性能预算**：排序块和归并路数有固定上限，但峰值工作集仍受最长单行长度影响。时间戳匹配和高亮使用完整行字符串。编码前由所有者结合目标机器决定是否设定单行长度上限及超限策略，并决定是否设定整体工作集验收阈值。
- **纯空白行**：当前 BRIEF 将只含空格或制表符的行保留为 `RAW`，而 `proto/` 原型忽略这类行。是否保持兼容原型的忽略行为，或保留更完整的日志行记录，留待所有者决定。
- **发布并发**：发布采用同父目录的单次目录重命名，假设运行期间没有其他进程创建目标目录或修改父目录。若无法保证单写入者，需要再设计带锁或备份恢复的发布协议。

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

Set-StrictMode -Version Latest

BeforeAll {
    $repoRoot = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
    . (Join-Path $repoRoot 'src/Split-YarnLog.ps1')
    $samplePath = Join-Path $repoRoot 'samples/run-20261216-145322-6345c0/yarn.log'

    function Convert-TestAsciiBytes {
        param([Parameter(Mandatory = $true)][string]$Text)
        return [Text.Encoding]::ASCII.GetBytes($Text)
    }

    function New-TestSegmentBytes {
        param(
            [Parameter(Mandatory = $true)][string]$ContainerId,
            [Parameter(Mandatory = $true)][string]$Node,
            [Parameter(Mandatory = $true)][string]$LogType,
            [Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]]$Body,
            [string]$LaunchMarker = '',
            [string]$AggregationType = 'AGGREGATED',
            [string]$LastModifiedTime = '0',
            [Nullable[int]]$DeclaredLength = $null
        )
        $stream = New-Object IO.MemoryStream
        try {
            $containerLine = "Container: $ContainerId on $Node`n"
            $markerBody = $Body
            if ($LaunchMarker.Length -gt 0) { $markerBody = [Text.Encoding]::ASCII.GetBytes($LaunchMarker) }
            $lines = @(
                $containerLine,
                "LogAggregationType: $AggregationType`n",
                ([string]::new([char]61, $containerLine.Length - 1) + "`n"),
                "LogType:$LogType`n",
                "LogLastModifiedTime:$LastModifiedTime`n",
                $(if ($null -eq $DeclaredLength) { "LogLength:$($markerBody.Length)`n" } else { "LogLength:$([int]$DeclaredLength)`n" }),
                "LogContents:`n"
            )
            foreach ($line in $lines) { $bytes = Convert-TestAsciiBytes -Text $line; $stream.Write($bytes, 0, $bytes.Length) }
            if ($markerBody.Length -gt 0) { $stream.Write($markerBody, 0, $markerBody.Length) }
            $endMarker = "End of LogType:$LogType"
            $tail = "`n$endMarker`n" + ('*' * ($endMarker.Length + 50)) + "`n`n"
            $tailBytes = Convert-TestAsciiBytes -Text $tail
            $stream.Write($tailBytes, 0, $tailBytes.Length)
            return $stream.ToArray()
        }
        finally { $stream.Dispose() }
    }

    function Write-TestBytes {
        param([Parameter(Mandatory = $true)][string]$Path, [Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]]$Bytes)
        [IO.File]::WriteAllBytes($Path, $Bytes)
    }

    function Invoke-SplitForTest {
        param([Parameter(Mandatory = $true)][string]$InputPath, [Parameter(Mandatory = $true)][string]$OutputPath)
        return Split-YarnLog -LiteralPath $InputPath -OutDir $OutputPath
    }

    function Write-PerfSegment {
        param(
            [Parameter(Mandatory = $true)][string]$Path,
            [Parameter(Mandatory = $true)][string]$ContainerId,
            [Parameter(Mandatory = $true)][string]$LogType,
            [Parameter(Mandatory = $true)][byte[]]$LineBytes,
            [Parameter(Mandatory = $true)][int]$LineCount
        )
        $containerLine = "Container: $ContainerId on perf-node_1234`n"
        $endMarker = "End of LogType:$LogType"
        $header = $containerLine + "LogAggregationType: AGGREGATED`n" + ([string]::new([char]61, $containerLine.Length - 1) + "`n") + "LogType:$LogType`nLogLastModifiedTime:0`nLogLength:$($LineBytes.Length * $LineCount)`nLogContents:`n"
        $tail = "`n$endMarker`n" + ('*' * ($endMarker.Length + 50)) + "`n`n"
        $stream = New-Object IO.FileStream($Path, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $headerBytes = [Text.Encoding]::ASCII.GetBytes($header)
            $tailBytes = [Text.Encoding]::ASCII.GetBytes($tail)
            $stream.Write($headerBytes, 0, $headerBytes.Length)
            for ($lineIndex = 0; $lineIndex -lt $LineCount; $lineIndex++) { $stream.Write($LineBytes, 0, $LineBytes.Length) }
            $stream.Write($tailBytes, 0, $tailBytes.Length)
        }
        finally { $stream.Dispose() }
    }
}

Describe 'Split-YarnLog' {
    It '按字节拆分脱敏样本并保留正式索引数组' {
        $out = Join-Path $TestDrive 'sample-output'
        $result = Invoke-SplitForTest -InputPath $samplePath -OutputPath $out

        $result.OutDir | Should -Be ([IO.Path]::GetFullPath($out))
        (Get-ChildItem -LiteralPath $out -File -Recurse).Count | Should -Be 20
        $index = Get-Content -LiteralPath (Join-Path $out 'index.json') -Raw | ConvertFrom-Json
        @($index.containers).Count | Should -Be 3
        @($result.Containers).Count | Should -Be 3
        $index.containers[0].role | Should -Be 'driver'
        $index.containers[1].role | Should -Be 'executor-1'
        $index.containers[2].role | Should -Be 'executor-2'
        $index.containers[0].logTypes.stdout | Should -Be 14228
        $index.containers[1].logTypes.stdout | Should -Be 13045
        $index.containers[2].logTypes.stdout | Should -Be 13045
        $indexBytes = [IO.File]::ReadAllBytes((Join-Path $out 'index.json'))
        $timelineBytes = [IO.File]::ReadAllBytes((Join-Path $out 'timeline.log'))
        ($indexBytes.Length -ge 3 -and $indexBytes[0] -eq 239 -and $indexBytes[1] -eq 187 -and $indexBytes[2] -eq 191) | Should -BeFalse
        ($timelineBytes.Length -ge 3 -and $timelineBytes[0] -eq 239 -and $timelineBytes[1] -eq 187 -and $timelineBytes[2] -eq 191) | Should -BeFalse
        [Array]::IndexOf($indexBytes, [byte]13) | Should -Be -1
        [Array]::IndexOf($timelineBytes, [byte]13) | Should -Be -1
        $expectedHashes = @{
            'driver/_meta/directory.info' = 'e5124f17585a7693bd0f2da5e5337dcb48edd4ae1de7d1ae9269cd0eabae0561'
            'driver/_meta/launch_container.sh' = '870ecf8f7fae550e029ad75792781ecc5108b71d21affa84bc1e2f2649c7ac24'
            'driver/prelaunch.err' = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
            'driver/prelaunch.out' = '3044464c5afc5aa253922d3e6d35b00a5b434590e26c501ddd7040df6aa010c2'
            'driver/stderr' = 'd5efd9a58b493394320eed78682421247a4203116da08f65cc7c14fe1b771c72'
            'driver/stdout' = 'e001426e702fb91e6efb90820b644c25f1b17dcf6f0641e6eb456d4ce15e683d'
            'executor-1/_meta/directory.info' = 'f9449312eaec9a768482ba9f3f328d16e78b888e9c4a1c5e736ad3f6913e0aea'
            'executor-1/_meta/launch_container.sh' = 'dd67cee9dd0fe2f670f1ee5515dcda89938726c401bf4459fa405bb25e2b7463'
            'executor-1/prelaunch.err' = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
            'executor-1/prelaunch.out' = '3044464c5afc5aa253922d3e6d35b00a5b434590e26c501ddd7040df6aa010c2'
            'executor-1/stderr' = 'd5efd9a58b493394320eed78682421247a4203116da08f65cc7c14fe1b771c72'
            'executor-1/stdout' = '1edf4cc796eb97125f631ea94703713f3cd2bcc968d5273b2a95c08d17f36b6c'
            'executor-2/_meta/directory.info' = 'cc688eae287179ba7643a4c2a62846bbc740d388a4589def2a8224695c727ab2'
            'executor-2/_meta/launch_container.sh' = 'ba5aebd8172de86faaff2a464d5f68149ca48de57d058eb8c3d106e0b436cdc1'
            'executor-2/prelaunch.err' = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
            'executor-2/prelaunch.out' = '3044464c5afc5aa253922d3e6d35b00a5b434590e26c501ddd7040df6aa010c2'
            'executor-2/stderr' = 'd5efd9a58b493394320eed78682421247a4203116da08f65cc7c14fe1b771c72'
            'executor-2/stdout' = 'c635c8b6044aeb190a0eff256913cd3cc071cfcc7a20a0bf4688842c3a1ce05e'
        }
        foreach ($relative in $expectedHashes.Keys) {
            $hash = (Get-FileHash -LiteralPath (Join-Path $out $relative) -Algorithm SHA256).Hash.ToLowerInvariant()
            $hash | Should -Be $expectedHashes[$relative]
        }
        (ConvertTo-Json -InputObject @($index.containers) -Depth 10 -Compress) | Should -Be (ConvertTo-Json -InputObject @($result.Containers) -Depth 10 -Compress)
        (Get-Content -LiteralPath (Join-Path $out 'timeline.log') -Raw) | Should -Not -Match "`r"
        (Get-Content -LiteralPath (Join-Path $out 'timeline.log') -Raw) | Should -Match 'driver'
        Get-ChildItem -LiteralPath $out -Filter 'segment-*' | Should -BeNullOrEmpty
    }

    It '在没有 launch_container.sh 时使用容器后缀角色' {
        $inputPath = Join-Path $TestDrive 'fallback.log'
        $out = Join-Path $TestDrive 'fallback-output'
        $ids = @(
            'container_1777344560371_0024_01_000001',
            'container_1777344560371_0024_01_000002',
            'container_1777344560371_0024_01_000003'
        )
        $stream = New-Object IO.MemoryStream
        try {
            foreach ($id in $ids) {
                $bytes = New-TestSegmentBytes -ContainerId $id -Node 'node_with_underscore_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'hello`n')
                $stream.Write($bytes, 0, $bytes.Length)
            }
            Write-TestBytes -Path $inputPath -Bytes $stream.ToArray()
        }
        finally { $stream.Dispose() }
        $result = Invoke-SplitForTest -InputPath $inputPath -OutputPath $out
        @($result.Containers).role | Should -Be @('driver', 'container-000002', 'container-000003')
        @($result.Containers).roleSource | Should -Be @('container-suffix', 'container-suffix', 'container-suffix')
    }

    It '拒绝 CRLF framing 并报告明确原因' {
        $inputPath = Join-Path $TestDrive 'crlf.log'
        $source = [IO.File]::ReadAllBytes($samplePath)
        $converted = New-Object IO.MemoryStream
        try {
            foreach ($byte in $source) {
                if ($byte -eq 10) { $converted.WriteByte(13) }
                $converted.WriteByte($byte)
            }
            Write-TestBytes -Path $inputPath -Bytes $converted.ToArray()
        }
        finally { $converted.Dispose() }
        $errorMessage = ''
        $out = Join-Path $TestDrive 'crlf-output'
        try { Split-YarnLog -LiteralPath $inputPath -OutDir $out | Out-Null } catch { $errorMessage = $_.Exception.Message }
        $errorMessage | Should -Match '字节偏移=0; 容器 ID=未知; LogType=未知; 原因=行尾被转换为 CRLF，请重新拉取原始输出'
        [IO.Directory]::Exists($out) | Should -BeFalse
        @(Get-ChildItem -LiteralPath $TestDrive -Directory -Filter '.yarn-log-split-*') | Should -BeNullOrEmpty
    }

    It '拒绝路径穿越 LogType 并清理输出' {
        $inputPath = Join-Path $TestDrive 'evil.log'
        $out = Join-Path $TestDrive 'evil-output'
        $bytes = New-TestSegmentBytes -ContainerId 'container_1_2_3_4' -Node 'node-1_123' -LogType '../evil' -Body (Convert-TestAsciiBytes -Text 'x')
        Write-TestBytes -Path $inputPath -Bytes $bytes
        { Split-YarnLog -LiteralPath $inputPath -OutDir $out } | Should -Throw '*LogType 未通过白名单校验*'
        [IO.Directory]::Exists($out) | Should -BeFalse
        @(Get-ChildItem -LiteralPath $TestDrive -Directory -Filter '.yarn-log-split-*') | Should -BeNullOrEmpty
    }

    It '拒绝已存在的 OutDir 且保留原有内容' {
        $out = Join-Path $TestDrive 'existing-output'
        [IO.Directory]::CreateDirectory($out) | Out-Null
        $sentinel = Join-Path $out 'sentinel.txt'
        [IO.File]::WriteAllText($sentinel, 'keep')
        { Split-YarnLog -LiteralPath $samplePath -OutDir $out } | Should -Throw '*OutDir 已存在*'
        [IO.File]::ReadAllText($sentinel) | Should -Be 'keep'
    }

    It '拒绝 LogLength 截断、LOCAL 聚合类型和重复段' {
        $id = 'container_1_2_3_000001'
        $truncatedInput = Join-Path $TestDrive 'truncated.log'
        Write-TestBytes -Path $truncatedInput -Bytes (New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x') -DeclaredLength 100)
        { Split-YarnLog -LiteralPath $truncatedInput -OutDir (Join-Path $TestDrive 'truncated-output') } | Should -Throw '*内容提前 EOF*'

        $localInput = Join-Path $TestDrive 'local.log'
        Write-TestBytes -Path $localInput -Bytes (New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x') -AggregationType 'LOCAL')
        { Split-YarnLog -LiteralPath $localInput -OutDir (Join-Path $TestDrive 'local-output') } | Should -Throw '*LogAggregationType 不是 AGGREGATED*'

        $duplicateInput = Join-Path $TestDrive 'duplicate.log'
        $one = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x')
        Write-TestBytes -Path $duplicateInput -Bytes (@($one + $one))
        { Split-YarnLog -LiteralPath $duplicateInput -OutDir (Join-Path $TestDrive 'duplicate-output') } | Should -Throw '*同一个容器和 LogType 重复*'

        $sampleTruncated = Join-Path $TestDrive 'sample-size-truncated.log'
        $sampleBytes = [IO.File]::ReadAllBytes($samplePath)
        $shortSample = New-Object byte[] ($sampleBytes.Length - 120)
        [Array]::Copy($sampleBytes, 0, $shortSample, 0, $shortSample.Length)
        Write-TestBytes -Path $sampleTruncated -Bytes $shortSample
        $sampleError = ''
        try { Split-YarnLog -LiteralPath $sampleTruncated -OutDir (Join-Path $TestDrive 'sample-size-output') | Out-Null } catch { $sampleError = $_.Exception.Message }
        $sampleError | Should -Match (('字节偏移={0}; 容器 ID=container_1777344560371_0024_01_000003; LogType=stdout; 原因=内容提前 EOF' -f $shortSample.Length))
    }

    It '拒绝空白 LogLastModifiedTime 并报告字段偏移' {
        $id = 'container_1_2_3_000001'
        $caseNumber = 0
        foreach ($value in @('', '   ')) {
            $caseNumber++
            $inputPath = Join-Path $TestDrive ('empty-last-modified-' + $caseNumber + '.log')
            $bytes = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x') -LastModifiedTime $value
            $fieldOffset = [Text.Encoding]::ASCII.GetString($bytes).IndexOf('LogLastModifiedTime:', [System.StringComparison]::Ordinal)
            Write-TestBytes -Path $inputPath -Bytes $bytes
            $message = ''
            try { Split-YarnLog -LiteralPath $inputPath -OutDir ($inputPath + '.out') | Out-Null } catch { $message = $_.Exception.Message }
            $message | Should -Match (('字节偏移={0}; 容器 ID={1}; LogType=stdout; 原因=LogLastModifiedTime 值为空' -f $fieldOffset, $id))
        }
    }

    It '在有效段后追加坏段时不发布部分结果' {
        $inputPath = Join-Path $TestDrive 'valid-then-bad.log'
        $id = 'container_1_2_3_4'
        $valid = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x')
        $bad = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stderr' -Body (Convert-TestAsciiBytes -Text 'x')
        $bad[$bad.Length - 2] = 88
        Write-TestBytes -Path $inputPath -Bytes (@($valid + $bad))
        $out = Join-Path $TestDrive 'valid-then-bad-output'
        { Split-YarnLog -LiteralPath $inputPath -OutDir $out } | Should -Throw '*LogType=stderr*'
        [IO.Directory]::Exists($out) | Should -BeFalse
        @(Get-ChildItem -LiteralPath $TestDrive -Directory -Filter '.yarn-log-split-*') | Should -BeNullOrEmpty
    }

    It '按序数时间戳稳定排序空时间戳、连续 RAW 和纯空格行' {
        $inputPath = Join-Path $TestDrive 'timeline-order.log'
        $out = Join-Path $TestDrive 'timeline-order-output'
        $id = 'container_1_2_3_000001'
        $line1 = '2026-12-17 14:54:10,001 [thread] [logger] [INFO ] - first'
        $line2 = '2026-12-17 14:54:10,001 [thread] [logger] [ERROR] - tied'
        $line3 = '2026-12-17 14:54:10,002 [thread] [logger] [WARN ] - later'
        $stdout = Convert-TestAsciiBytes -Text ($line1 + "`nraw-one`n `t`nraw-two`n" + $line2 + "`n")
        $stderr = Convert-TestAsciiBytes -Text ("raw-before`n" + $line3 + "`n")
        $first = New-TestSegmentBytes -ContainerId $id -Node 'node_with_under_123' -LogType 'stdout' -Body $stdout
        $second = New-TestSegmentBytes -ContainerId $id -Node 'node_with_under_123' -LogType 'stderr' -Body $stderr
        Write-TestBytes -Path $inputPath -Bytes (@($first + $second))

        $result = Invoke-SplitForTest -InputPath $inputPath -OutputPath $out
        $result.TimelineSortBlockCount | Should -Be 1
        $lines = [IO.File]::ReadAllLines((Join-Path $out 'timeline.log'), [Text.Encoding]::UTF8)
        $lines.Count | Should -Be 7
        $lines[0] | Should -Match '^\- +driver +stderr +RAW +raw-before$'
        $lines[1] | Should -Match '^2026-12-17 14:54:10,001 driver +stdout +INFO +first$'
        $lines[2] | Should -Match '^2026-12-17 14:54:10,001 driver +stdout +RAW +raw-one$'
        $lines[3] | Should -Match '^2026-12-17 14:54:10,001 driver +stdout +RAW + \t$'
        $lines[4] | Should -Match '^2026-12-17 14:54:10,001 driver +stdout +RAW +raw-two$'
        $lines[5] | Should -Match '^2026-12-17 14:54:10,001 driver +stdout +ERROR +tied$'
        $lines[6] | Should -Match '^2026-12-17 14:54:10,002 driver +stderr +WARN +later$'
        $result.Containers[0].levelCounts.INFO | Should -Be 1
        $result.Containers[0].levelCounts.ERROR | Should -Be 1
        $result.Containers[0].levelCounts.WARN | Should -Be 1
        @($result.Containers).Count | Should -Be 1
        (Get-Content -LiteralPath (Join-Path $out 'index.json') -Raw) | Should -Match '"containers": \['
    }

    It '保留不透明内容字节，并仅在派生文本中替换非法 UTF-8' {
        $inputPath = Join-Path $TestDrive 'opaque-content.log'
        $out = Join-Path $TestDrive 'opaque-content-output'
        $id = 'container_1_2_3_000001'
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        $text = '2026-12-17 14:54:10,001 [线程] [记录器] [INFO ] - 非 ASCII 字符' + "`r`n" + 'literal End of LogType:stdout'
        $textBytes = $utf8.GetBytes($text)
        $body = New-Object byte[] ($textBytes.Length + 3)
        [Array]::Copy($textBytes, 0, $body, 0, $textBytes.Length)
        $body[$textBytes.Length] = 13
        $body[$textBytes.Length + 1] = 10
        $body[$textBytes.Length + 2] = 255
        $stdout = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body $body
        $empty = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'prelaunch.err' -Body (New-Object byte[] 0)
        Write-TestBytes -Path $inputPath -Bytes (@($stdout + $empty))

        $null = Invoke-SplitForTest -InputPath $inputPath -OutputPath $out
        $actual = [IO.File]::ReadAllBytes((Join-Path $out 'driver/stdout'))
        [Convert]::ToBase64String($actual) | Should -Be ([Convert]::ToBase64String($body))
        (Get-Item -LiteralPath (Join-Path $out 'driver/prelaunch.err')).Length | Should -Be 0
        $timeline = [IO.File]::ReadAllText((Join-Path $out 'timeline.log'), $utf8)
        $timeline | Should -Match '非 ASCII 字符'
        $timeline | Should -Match '�'
        $timeline | Should -Not -Match '行尾被转换为 CRLF'
        @(Get-YarnLogHighlight -OutDir $out -Pattern '�').Count | Should -Be 1
    }

    It '在 launch_container.sh 中跨 64 KiB 边界识别 AM 和完整 executor 编号' {
        $inputPath = Join-Path $TestDrive 'launch-boundary.log'
        $out = Join-Path $TestDrive 'launch-boundary-output'
        $firstId = 'container_1_2_3_000001'
        $secondId = 'container_1_2_3_000002'
        $amMarker = 'org.apache.spark.deploy.yarn.ApplicationMaster'
        $amPrefix = New-Object string([char]120, 65530)
        $amBody = [Text.Encoding]::ASCII.GetBytes($amPrefix + $amMarker + ' --executor-id 9')
        $executorPrefix = New-Object string([char]120, 65520)
        $executorDigits = '1234567890' * 10
        $executorBody = [Text.Encoding]::ASCII.GetBytes($executorPrefix + '--executor-id ' + $executorDigits + ' x')
        $first = New-TestSegmentBytes -ContainerId $firstId -Node 'node-1_123' -LogType 'launch_container.sh' -Body $amBody
        $second = New-TestSegmentBytes -ContainerId $secondId -Node 'node-2_123' -LogType 'launch_container.sh' -Body $executorBody
        Write-TestBytes -Path $inputPath -Bytes (@($first + $second))

        $result = Invoke-SplitForTest -InputPath $inputPath -OutputPath $out
        $result.Containers[0].role | Should -Be 'driver'
        $result.Containers[0].roleSource | Should -Be 'launch_container.sh'
        $result.Containers[1].role | Should -Be ('executor-' + $executorDigits)
        $result.Containers[1].roleSource | Should -Be 'launch_container.sh'
    }

    It '拒绝非 ASCII executor 编号并以容器后缀回退' {
        $inputPath = Join-Path $TestDrive 'unicode-executor.log'
        $out = Join-Path $TestDrive 'unicode-executor-output'
        $id = 'container_1_2_3_000002'
        $launch = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'launch_container.sh' -Body ([Text.Encoding]::UTF8.GetBytes('--executor-id １２'))
        Write-TestBytes -Path $inputPath -Bytes $launch
        $result = Invoke-SplitForTest -InputPath $inputPath -OutputPath $out
        $result.Containers[0].role | Should -Be 'container-000002'
        $result.Containers[0].roleSource | Should -Be 'container-suffix'
    }

    It '拒绝非法 framing、结束标记、BOM、超长行和空输入' {
        $outRoot = Join-Path $TestDrive 'framing-cases'
        [IO.Directory]::CreateDirectory($outRoot) | Out-Null
        $id = 'container_1_2_3_4'

        $negativePath = Join-Path $outRoot 'negative-length.log'
        Write-TestBytes -Path $negativePath -Bytes (New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x') -DeclaredLength -1)
        { Split-YarnLog -LiteralPath $negativePath -OutDir (Join-Path $outRoot 'negative-output') } | Should -Throw '*LogLength 不是 ASCII 非负十进制整数*'

        $overflowPath = Join-Path $outRoot 'overflow-length.log'
        $overflow = [Text.Encoding]::ASCII.GetString((New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x'))).Replace('LogLength:1', 'LogLength:9223372036854775808')
        Write-TestBytes -Path $overflowPath -Bytes ([Text.Encoding]::ASCII.GetBytes($overflow))
        { Split-YarnLog -LiteralPath $overflowPath -OutDir (Join-Path $outRoot 'overflow-output') } | Should -Throw '*LogLength 超出 Int64 范围*'

        $markerPath = Join-Path $outRoot 'wrong-marker.log'
        $wrongMarker = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x')
        $markerBytes = [Text.Encoding]::ASCII.GetBytes('End of LogType:stdout')
        $found = $false
        for ($i = 0; $i -le $wrongMarker.Length - $markerBytes.Length; $i++) {
            $same = $true
            for ($j = 0; $j -lt $markerBytes.Length; $j++) { if ($wrongMarker[$i + $j] -ne $markerBytes[$j]) { $same = $false; break } }
            if ($same) { $wrongMarker[$i + $markerBytes.Length - 1] = [byte][char]'x'; $found = $true; break }
        }
        $found | Should -BeTrue
        Write-TestBytes -Path $markerPath -Bytes $wrongMarker
        { Split-YarnLog -LiteralPath $markerPath -OutDir (Join-Path $outRoot 'marker-output') } | Should -Throw '*LogLength 与结束标记不匹配*'

        $missingTailPath = Join-Path $outRoot 'missing-tail.log'
        $tailBytes = [Text.Encoding]::ASCII.GetBytes(("`nEnd of LogType:stdout`n" + ('*' * ('End of LogType:stdout'.Length + 50)) + "`n`n"))
        $validTail = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x')
        $tailOffset = $validTail.Length - $tailBytes.Length
        $withoutLastLf = New-Object byte[] ($validTail.Length - 1)
        [Array]::Copy($validTail, 0, $withoutLastLf, 0, $withoutLastLf.Length)
        Write-TestBytes -Path $missingTailPath -Bytes $withoutLastLf
        $missingTailError = ''
        try { Split-YarnLog -LiteralPath $missingTailPath -OutDir (Join-Path $outRoot 'missing-tail-output') | Out-Null } catch { $missingTailError = $_.Exception.Message }
        $missingTailError | Should -Match (('字节偏移={0}; 容器 ID={1}; LogType=stdout; 原因=LogLength 与结束标记不匹配或段尾格式错误' -f $tailOffset, $id))

        $bomPath = Join-Path $outRoot 'bom.log'
        $valid = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x')
        $withBom = New-Object byte[] ($valid.Length + 3)
        $withBom[0] = 239; $withBom[1] = 187; $withBom[2] = 191
        [Array]::Copy($valid, 0, $withBom, 3, $valid.Length)
        Write-TestBytes -Path $bomPath -Bytes $withBom
        { Split-YarnLog -LiteralPath $bomPath -OutDir (Join-Path $outRoot 'bom-output') } | Should -Throw '*文件开头不允许 BOM*'

        $longPath = Join-Path $outRoot 'long-line.log'
        Write-TestBytes -Path $longPath -Bytes ([Text.Encoding]::ASCII.GetBytes(('x' * 8193) + "`n"))
        { Split-YarnLog -LiteralPath $longPath -OutDir (Join-Path $outRoot 'long-output') } | Should -Throw '*外层 framing 行超过 8192 字节*'

        $emptyPath = Join-Path $outRoot 'empty.log'
        Write-TestBytes -Path $emptyPath -Bytes (New-Object byte[] 0)
        { Split-YarnLog -LiteralPath $emptyPath -OutDir (Join-Path $outRoot 'empty-output') } | Should -Throw '*字节偏移=0; 容器 ID=未知; LogType=未知; 原因=输入文件为空*'

        $noSegmentPath = Join-Path $outRoot 'no-segment.log'
        Write-TestBytes -Path $noSegmentPath -Bytes (Convert-TestAsciiBytes -Text ('not a container' + "`n"))
        { Split-YarnLog -LiteralPath $noSegmentPath -OutDir (Join-Path $outRoot 'no-segment-output') } | Should -Throw '*字节偏移=0; 容器 ID=未知; LogType=未知; 原因=Container 行格式不符*'
    }

    It '拒绝保留 LogType 名称、过长 LogType、非法容器和大小写文件名冲突' {
        $outRoot = Join-Path $TestDrive 'path-cases'
        [IO.Directory]::CreateDirectory($outRoot) | Out-Null
        $cases = @(
            @{ Type = '../evil'; Reason = 'LogType 未通过白名单校验' },
            @{ Type = 'CON'; Reason = 'LogType 会映射到受保护的 Windows 路径名' },
            @{ Type = 'nul.txt'; Reason = 'LogType 会映射到受保护的 Windows 路径名' },
            @{ Type = 'COM1.log'; Reason = 'LogType 会映射到受保护的 Windows 路径名' },
            @{ Type = 'foo.'; Reason = 'LogType 会映射到受保护的 Windows 路径名' },
            @{ Type = '_META'; Reason = 'LogType 会映射到受保护的 Windows 路径名' },
            @{ Type = 'a' * 256; Reason = 'LogType 未通过白名单校验' }
        )
        $caseNumber = 0
        foreach ($case in $cases) {
            $caseNumber++
            $type = $case.Type
            $inputPath = Join-Path $outRoot ('type-' + [Math]::Abs($type.GetHashCode()).ToString() + '.log')
            $bytes = New-TestSegmentBytes -ContainerId 'container_1_2_3_4' -Node 'node-1_123' -LogType $type -Body (Convert-TestAsciiBytes -Text 'x')
            Write-TestBytes -Path $inputPath -Bytes $bytes
            $pathError = ''
            try { Split-YarnLog -LiteralPath $inputPath -OutDir (Join-Path $outRoot ('out-' + $caseNumber)) | Out-Null } catch { $pathError = $_.Exception.Message }
            $pathError | Should -Match ('字节偏移=[0-9]+; 容器 ID=container_1_2_3_4; LogType=' + [regex]::Escape($type) + '; 原因=' + [regex]::Escape($case.Reason))
        }

        $duplicatePath = Join-Path $outRoot 'case-duplicate.log'
        $first = New-TestSegmentBytes -ContainerId 'container_1_2_3_4' -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x')
        $second = New-TestSegmentBytes -ContainerId 'container_1_2_3_4' -Node 'node-1_123' -LogType 'STDOUT' -Body (Convert-TestAsciiBytes -Text 'y')
        Write-TestBytes -Path $duplicatePath -Bytes (@($first + $second))
        { Split-YarnLog -LiteralPath $duplicatePath -OutDir (Join-Path $outRoot 'case-duplicate-output') } | Should -Throw '*同一个容器和 LogType 重复*'

        $badIdPath = Join-Path $outRoot 'bad-id.log'
        Write-TestBytes -Path $badIdPath -Bytes (New-TestSegmentBytes -ContainerId 'container_1_2_../4' -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x'))
        { Split-YarnLog -LiteralPath $badIdPath -OutDir (Join-Path $outRoot 'bad-id-output') } | Should -Throw '*容器 ID 未通过白名单校验*'
    }

    It '拒绝节点身份变化和同一角色冲突并保留错误上下文' {
        $outRoot = Join-Path $TestDrive 'identity-cases'
        [IO.Directory]::CreateDirectory($outRoot) | Out-Null
        $nodePath = Join-Path $outRoot 'node-conflict.log'
        $id = 'container_1_2_3_4'
        $nodeBytes = New-TestSegmentBytes -ContainerId $id -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x')
        $otherNode = New-TestSegmentBytes -ContainerId $id -Node 'node-2_123' -LogType 'stderr' -Body (Convert-TestAsciiBytes -Text 'y')
        Write-TestBytes -Path $nodePath -Bytes (@($nodeBytes + $otherNode))
        $nodeError = ''
        try { Split-YarnLog -LiteralPath $nodePath -OutDir (Join-Path $outRoot 'node-output') | Out-Null } catch { $nodeError = $_.Exception.Message }
        $nodeError | Should -Match '字节偏移=[0-9]+; 容器 ID=container_1_2_3_4; LogType=stderr; 原因=同一个容器的 host/port 身份不一致'

        $rolePath = Join-Path $outRoot 'role-conflict.log'
        $first = New-TestSegmentBytes -ContainerId 'container_1_2_3_1234567' -Node 'node-1_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'x')
        $second = New-TestSegmentBytes -ContainerId 'container_1_2_3_2234567' -Node 'node-2_123' -LogType 'stdout' -Body (Convert-TestAsciiBytes -Text 'y')
        Write-TestBytes -Path $rolePath -Bytes (@($first + $second))
        $roleError = ''
        try { Split-YarnLog -LiteralPath $rolePath -OutDir (Join-Path $outRoot 'role-output') | Out-Null } catch { $roleError = $_.Exception.Message }
        $roleError | Should -Match '字节偏移=[0-9]+; 容器 ID=container_1_2_3_2234567; LogType=不适用; 原因=角色冲突'
    }

    It '拒绝所有已存在的 OutDir 类型，且不改动原路径' {
        $outRoot = Join-Path $TestDrive 'outdir-cases'
        [IO.Directory]::CreateDirectory($outRoot) | Out-Null
        $emptyDir = Join-Path $outRoot 'empty'
        [IO.Directory]::CreateDirectory($emptyDir) | Out-Null
        $filledDir = Join-Path $outRoot 'filled'
        [IO.Directory]::CreateDirectory($filledDir) | Out-Null
        [IO.File]::WriteAllText((Join-Path $filledDir 'keep.txt'), 'keep')
        $filePath = Join-Path $outRoot 'target-file'
        [IO.File]::WriteAllText($filePath, 'keep-file')
        foreach ($target in @($emptyDir, $filledDir, $filePath)) {
            { Split-YarnLog -LiteralPath $samplePath -OutDir $target } | Should -Throw '*OutDir 已存在*'
        }
        [IO.File]::ReadAllText((Join-Path $filledDir 'keep.txt')) | Should -Be 'keep'
        [IO.File]::ReadAllText($filePath) | Should -Be 'keep-file'
    }

    It '验证高亮索引结构、角色白名单、正则、缺失文件和提前终止清理' {
        $root = Join-Path $TestDrive 'highlight-contract'
        [IO.Directory]::CreateDirectory($root) | Out-Null
        $index = Join-Path $root 'index.json'

        { Get-YarnLogHighlight -OutDir $root -Pattern 'x' } | Should -Throw '*缺少 index.json*'
        [IO.File]::WriteAllText($index, '{not json', (New-Object System.Text.UTF8Encoding($false)))
        { Get-YarnLogHighlight -OutDir $root -Pattern 'x' } | Should -Throw '*index.json 无法解析*'

        [IO.File]::WriteAllText($index, '{"containers":{"role":"driver"}}', (New-Object System.Text.UTF8Encoding($false)))
        { Get-YarnLogHighlight -OutDir $root -Pattern 'x' } | Should -Throw '*containers 必须是数组*'

        [IO.File]::WriteAllText($index, '{"containers":[{"role":"Driver"}]}', (New-Object System.Text.UTF8Encoding($false)))
        { Get-YarnLogHighlight -OutDir $root -Pattern 'x' } | Should -Throw '*索引中的 role 非法*'
        [IO.File]::WriteAllText($index, '{"containers":[{"role":"driver\n"}]}', (New-Object System.Text.UTF8Encoding($false)))
        { Get-YarnLogHighlight -OutDir $root -Pattern 'x' } | Should -Throw '*索引中的 role 非法*'
        [IO.File]::WriteAllText($index, '{"containers":[{"role":"driver"}]}', (New-Object System.Text.UTF8Encoding($false)))
        { Get-YarnLogHighlight -OutDir $root -Pattern '[' } | Should -Throw '*Pattern 不是有效正则*'

        $missing = @(Get-YarnLogHighlight -OutDir $root -Pattern 'x')
        $missing.Count | Should -Be 0
        $driver = Join-Path $root 'driver'
        [IO.Directory]::CreateDirectory($driver) | Out-Null
        [IO.Directory]::CreateDirectory((Join-Path $driver 'stdout')) | Out-Null
        { Get-YarnLogHighlight -OutDir $root -Pattern 'x' } | Should -Throw '*日志路径是目录*'

        $ready = Join-Path $TestDrive 'highlight-ready'
        Split-YarnLog -LiteralPath $samplePath -OutDir $ready | Out-Null
        @(Get-YarnLogHighlight -OutDir $ready -Pattern 'unsatisfiedlinkerror').Count | Should -Be 3
        $first = @(Get-YarnLogHighlight -OutDir $ready -Pattern 'UnsatisfiedLinkError' | Select-Object -First 1)
        $first.Count | Should -Be 1
        $first[0] | Should -Match '^\[driver/stderr\]'
        $stderrPath = Join-Path $ready 'driver/stderr'
        [IO.File]::Move($stderrPath, ($stderrPath + '.moved'))
        [IO.File]::Delete($stderrPath + '.moved')
    }

    It '按 stdout 和 stderr 流式输出高亮' {
        $out = Join-Path $TestDrive 'highlight-output'
        Split-YarnLog -LiteralPath $samplePath -OutDir $out | Out-Null
        $lines = @(Get-YarnLogHighlight -OutDir $out -Pattern 'UnsatisfiedLinkError')
        $lines.Count | Should -Be 3
        $lines[0] | Should -Match '^\[driver/stderr\]'
        $lines[1] | Should -Match '^\[executor-1/stderr\]'
        $lines[2] | Should -Match '^\[executor-2/stderr\]'
    }

    It '性能夹具约 200 MB，并记录构造、拆分、峰值工作集和排序块数' -Tag Perf -Skip:($env:YARN_LOG_SPLIT_RUN_PERF -ne '1') {
        $outRoot = Join-Path $repoRoot 'out'
        $runRoot = Join-Path $outRoot ('ps-perf-' + (Get-Date -Format 'yyyyMMddHHmmssfff'))
        [IO.Directory]::CreateDirectory($runRoot) | Out-Null
        $inputPath = Join-Path $runRoot 'synthetic-yarn.log'
        $outputPath = Join-Path $runRoot 'split'
        [IO.File]::WriteAllBytes($inputPath, (New-Object byte[] 0))

        $linePrefix = '2026-12-17 14:54:10,001 [perf] [PerfLogger] [INFO ] - '
        $lineText = $linePrefix + ('x' * (100000 - $linePrefix.Length - 1)) + "`n"
        $lineBytes = [Text.Encoding]::ASCII.GetBytes($lineText)
        $lineBytes.Length | Should -Be 100000
        $lineCount = 40
        $containerCount = 25
        $buildWatch = [Diagnostics.Stopwatch]::StartNew()
        for ($containerNumber = 1; $containerNumber -le $containerCount; $containerNumber++) {
            $containerId = 'container_1_2_3_{0:D6}' -f $containerNumber
            Write-PerfSegment -Path $inputPath -ContainerId $containerId -LogType 'stdout' -LineBytes $lineBytes -LineCount $lineCount
            Write-PerfSegment -Path $inputPath -ContainerId $containerId -LogType 'stderr' -LineBytes $lineBytes -LineCount $lineCount
        }
        $buildWatch.Stop()
        (Get-Item -LiteralPath $inputPath).Length | Should -BeGreaterThan 190000000

        $splitWatch = [Diagnostics.Stopwatch]::StartNew()
        $splitResult = Split-YarnLog -LiteralPath $inputPath -OutDir $outputPath
        $splitWatch.Stop()
        $process = [Diagnostics.Process]::GetCurrentProcess()
        $peakWorkingSetBytes = $process.PeakWorkingSet64
        $metrics = [pscustomobject]@{
            inputBytes = (Get-Item -LiteralPath $inputPath).Length
            containerCount = $containerCount
            logLines = $containerCount * 2 * $lineCount
            inputBuildSeconds = [Math]::Round($buildWatch.Elapsed.TotalSeconds, 3)
            splitSeconds = [Math]::Round($splitWatch.Elapsed.TotalSeconds, 3)
            peakWorkingSetMiB = [Math]::Round($peakWorkingSetBytes / 1MB, 1)
            timelineSortBlockCount = $splitResult.TimelineSortBlockCount
            outputBytes = ((Get-ChildItem -LiteralPath $outputPath -File -Recurse | Measure-Object -Property Length -Sum).Sum)
        }
        [IO.File]::WriteAllText((Join-Path $runRoot 'metrics.json'), (ConvertTo-Json -InputObject $metrics -Depth 4) + "`n", (New-Object System.Text.UTF8Encoding($false)))
        Write-Host ('Perf metrics: {0}' -f (ConvertTo-Json -InputObject $metrics -Compress -Depth 4))
        $splitResult.TimelineSortBlockCount | Should -BeGreaterThan 1
    }
}

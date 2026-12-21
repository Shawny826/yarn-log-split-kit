Set-StrictMode -Version Latest

$script:YarnUtf8NoBom = New-Object System.Text.UTF8Encoding($false)
$script:YarnAscii = New-Object System.Text.ASCIIEncoding
$script:YarnTimelineBlockBytes = 16MB
$script:YarnTimelineRegex = New-Object System.Text.RegularExpressions.Regex(
    '^([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3}) \[([^\]]*)\] \[([^\]]*)\] \[([A-Z]+)\s*\] - (.*)$',
    [System.Text.RegularExpressions.RegexOptions]::CultureInvariant)

function New-YarnErrorMessage {
    param(
        [Parameter(Mandatory = $true)][object]$Offset,
        [Parameter(Mandatory = $true)][string]$ContainerId,
        [Parameter(Mandatory = $true)][string]$LogType,
        [Parameter(Mandatory = $true)][string]$Reason
    )
    return "字节偏移=$Offset; 容器 ID=$ContainerId; LogType=$LogType; 原因=$Reason"
}

function Throw-YarnError {
    param(
        [Parameter(Mandatory = $true)][object]$Offset,
        [Parameter(Mandatory = $true)][string]$ContainerId,
        [Parameter(Mandatory = $true)][string]$LogType,
        [Parameter(Mandatory = $true)][string]$Reason
    )
    throw (New-Object System.InvalidOperationException (New-YarnErrorMessage -Offset $Offset -ContainerId $ContainerId -LogType $LogType -Reason $Reason))
}

function Throw-YarnFileError {
    param([Parameter(Mandatory = $true)][string]$Path, [Parameter(Mandatory = $true)][string]$Reason)
    Throw-YarnError -Offset '不适用' -ContainerId '不适用' -LogType '不适用' -Reason ("路径=$Path; $Reason")
}

function New-YarnRepeatedString {
    param([Parameter(Mandatory = $true)][char]$Character, [Parameter(Mandatory = $true)][int]$Count)
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append($Character, $Count)
    return $builder.ToString()
}

function Read-YarnFramingLine {
    param(
        [Parameter(Mandatory = $true)][System.IO.Stream]$Stream,
        [Parameter(Mandatory = $true)][string]$ContainerId,
        [Parameter(Mandatory = $true)][string]$LogType
    )
    $start = $Stream.Position
    $buffer = New-Object System.IO.MemoryStream
    try {
        while ($true) {
            $value = $Stream.ReadByte()
            if ($value -lt 0) {
                Throw-YarnError -Offset $Stream.Length -ContainerId $ContainerId -LogType $LogType -Reason '外层 framing 行提前 EOF'
            }
            if ($value -eq 13) {
                $next = $Stream.ReadByte()
                if ($next -eq 10) {
                    Throw-YarnError -Offset $start -ContainerId $ContainerId -LogType $LogType -Reason '行尾被转换为 CRLF，请重新拉取原始输出'
                }
                Throw-YarnError -Offset $start -ContainerId $ContainerId -LogType $LogType -Reason '外层 framing 行包含非法 CR 字节'
            }
            if ($value -eq 10) {
                return $script:YarnAscii.GetString($buffer.ToArray())
            }
            if ($value -lt 0x20 -or $value -gt 0x7e) {
                Throw-YarnError -Offset $start -ContainerId $ContainerId -LogType $LogType -Reason '外层 framing 行包含非可打印 ASCII 字节'
            }
            if ($buffer.Length -ge 8192) {
                Throw-YarnError -Offset $start -ContainerId $ContainerId -LogType $LogType -Reason '外层 framing 行超过 8192 字节'
            }
            $buffer.WriteByte([byte]$value)
        }
    }
    finally {
        $buffer.Dispose()
    }
}

function Test-YarnWindowsReservedName {
    param([Parameter(Mandatory = $true)][string]$Name)
    $dot = $Name.IndexOf('.')
    if ($dot -ge 0) { $baseName = $Name.Substring(0, $dot) } else { $baseName = $Name }
    $baseName = $baseName.ToUpperInvariant()
    return $baseName -match '\A(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])\z'
}

function Test-YarnLogType {
    param(
        [Parameter(Mandatory = $true)][string]$LogType,
        [Parameter(Mandatory = $true)][long]$Offset,
        [Parameter(Mandatory = $true)][string]$ContainerId
    )
    $byteLength = $script:YarnAscii.GetByteCount($LogType)
    if ($byteLength -gt 255 -or -not [regex]::IsMatch($LogType, '\A[A-Za-z0-9._-]+\z', [System.Text.RegularExpressions.RegexOptions]::CultureInvariant)) {
        Throw-YarnError -Offset $Offset -ContainerId $ContainerId -LogType $LogType -Reason 'LogType 未通过白名单校验'
    }
    if ($LogType -eq '.' -or $LogType -eq '..' -or $LogType.EndsWith('.') -or $LogType.Equals('_meta', [System.StringComparison]::OrdinalIgnoreCase) -or (Test-YarnWindowsReservedName -Name $LogType)) {
        Throw-YarnError -Offset $Offset -ContainerId $ContainerId -LogType $LogType -Reason 'LogType 会映射到受保护的 Windows 路径名'
    }
}

function Parse-YarnContainerLine {
    param(
        [Parameter(Mandatory = $true)][string]$Line,
        [Parameter(Mandatory = $true)][long]$Offset,
        [Parameter(Mandatory = $true)][string]$KnownContainerId,
        [Parameter(Mandatory = $true)][string]$KnownLogType
    )
    if (-not $Line.StartsWith('Container: ', [System.StringComparison]::Ordinal)) {
        Throw-YarnError -Offset $Offset -ContainerId $KnownContainerId -LogType $KnownLogType -Reason 'Container 行格式不符'
    }
    $rest = $Line.Substring(11)
    $separator = $rest.IndexOf(' on ', [System.StringComparison]::Ordinal)
    if ($separator -le 0 -or $separator -ge ($rest.Length - 4)) {
        Throw-YarnError -Offset $Offset -ContainerId $KnownContainerId -LogType $KnownLogType -Reason 'Container 行缺少节点身份'
    }
    $containerId = $rest.Substring(0, $separator)
    $node = $rest.Substring($separator + 4)
    if (-not [regex]::IsMatch($containerId, '\Acontainer_(?:e[0-9]+_)?[0-9]+_[0-9]+_[0-9]+_[0-9]+\z', [System.Text.RegularExpressions.RegexOptions]::CultureInvariant)) {
        Throw-YarnError -Offset $Offset -ContainerId $containerId -LogType $KnownLogType -Reason '容器 ID 未通过白名单校验'
    }
    $lastUnderscore = $node.LastIndexOf('_')
    if ($lastUnderscore -le 0 -or $lastUnderscore -ge ($node.Length - 1)) {
        Throw-YarnError -Offset $Offset -ContainerId $containerId -LogType $KnownLogType -Reason '节点 host/port 格式不符'
    }
    $hostName = $node.Substring(0, $lastUnderscore)
    $portText = $node.Substring($lastUnderscore + 1)
    if (-not [regex]::IsMatch($hostName, '\A[ -~]+\z', [System.Text.RegularExpressions.RegexOptions]::CultureInvariant) -or $hostName -match '\s' -or $portText -notmatch '\A[0-9]+\z') {
        Throw-YarnError -Offset $Offset -ContainerId $containerId -LogType $KnownLogType -Reason '节点 host/port 格式不符'
    }
    try { $port = [int]::Parse($portText, [Globalization.CultureInfo]::InvariantCulture) } catch { Throw-YarnError -Offset $Offset -ContainerId $containerId -LogType $KnownLogType -Reason '节点 port 不是有效十进制数' }
    if ($port -lt 1 -or $port -gt 65535) {
        Throw-YarnError -Offset $Offset -ContainerId $containerId -LogType $KnownLogType -Reason '节点 port 超出 1 到 65535 范围'
    }
    return [pscustomobject]@{ ContainerId = $containerId; Node = $node }
}

function Update-YarnLaunchScan {
    param(
        [Parameter(Mandatory = $true)][object]$Scan,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][byte[]]$Buffer,
        [Parameter(Mandatory = $true)][int]$Count,
        [Parameter(Mandatory = $true)][bool]$Final
    )
    if ($Count -gt 0) { $text = $script:YarnAscii.GetString($Buffer, 0, $Count) } else { $text = '' }
    if (-not $Scan.AmFound) {
        $amWindow = $Scan.AmTail + $text
        if ($amWindow.IndexOf('org.apache.spark.deploy.yarn.ApplicationMaster', [System.StringComparison]::Ordinal) -ge 0) { $Scan.AmFound = $true }
        $amKeep = 48
        if ($amWindow.Length -gt $amKeep) { $Scan.AmTail = $amWindow.Substring($amWindow.Length - $amKeep) } else { $Scan.AmTail = $amWindow }
    }
    if ($null -eq $Scan.ExecutorId) {
        if ($Scan.ExecutorPending) {
            $digitIndex = 0
            while ($digitIndex -lt $text.Length -and $text[$digitIndex] -ge '0' -and $text[$digitIndex] -le '9') {
                $Scan.ExecutorPendingId += [string]$text[$digitIndex]
                $digitIndex++
            }
            if ($digitIndex -lt $text.Length) {
                $Scan.ExecutorId = $Scan.ExecutorPendingId
                $Scan.ExecutorPending = $false
                $Scan.ExecutorPendingId = ''
            }
            elseif ($Final) {
                $Scan.ExecutorId = $Scan.ExecutorPendingId
                $Scan.ExecutorPending = $false
                $Scan.ExecutorPendingId = ''
            }
            if ($Scan.ExecutorPending) { $Scan.Tail = ''; return }
            if ($digitIndex -lt $text.Length) { $text = $text.Substring($digitIndex) } else { $text = '' }
        }
        if ($null -eq $Scan.ExecutorId) {
            $window = $Scan.Tail + $text
            $match = [regex]::Match($window, '--executor-id ([0-9]+)', [System.Text.RegularExpressions.RegexOptions]::CultureInvariant)
            if ($match.Success) {
                $digits = $match.Groups[1].Value
                $end = $match.Index + $match.Length
                if ($end -lt $window.Length) { $Scan.ExecutorId = $digits }
                elseif ($Final) { $Scan.ExecutorId = $digits }
                else { $Scan.ExecutorPending = $true; $Scan.ExecutorPendingId = $digits }
            }
            $keep = 32
            if ($window.Length -gt $keep) { $Scan.Tail = $window.Substring($window.Length - $keep) } else { $Scan.Tail = $window }
        }
    }
}

function Copy-YarnContent {
    param(
        [Parameter(Mandatory = $true)][System.IO.Stream]$InputStream,
        [Parameter(Mandatory = $true)][System.IO.Stream]$OutputStream,
        [Parameter(Mandatory = $true)][long]$Length,
        [Parameter(Mandatory = $true)][long]$ContentOffset,
        [Parameter(Mandatory = $true)][string]$ContainerId,
        [Parameter(Mandatory = $true)][string]$LogType,
        [Parameter(Mandatory = $true)][object]$LaunchScan
    )
    $buffer = New-Object byte[] 65536
    $remaining = $Length
    while ($remaining -gt 0) {
        $wanted = [int][Math]::Min($buffer.Length, $remaining)
        $read = $InputStream.Read($buffer, 0, $wanted)
        if ($read -le 0) {
            Throw-YarnError -Offset $InputStream.Length -ContainerId $ContainerId -LogType $LogType -Reason '内容提前 EOF'
        }
        $OutputStream.Write($buffer, 0, $read)
        if ($LogType -eq 'launch_container.sh') { Update-YarnLaunchScan -Scan $LaunchScan -Buffer $buffer -Count $read -Final $false }
        $remaining -= $read
    }
    if ($LogType -eq 'launch_container.sh') { Update-YarnLaunchScan -Scan $LaunchScan -Buffer (New-Object byte[] 0) -Count 0 -Final $true }
}

function Compare-YarnTimelineRecords {
    param([Parameter(Mandatory = $true)][object]$Left, [Parameter(Mandatory = $true)][object]$Right)
    $leftTs = [string]$Left.ts
    $rightTs = [string]$Right.ts
    if ($leftTs.Length -eq 0 -and $rightTs.Length -gt 0) { return -1 }
    if ($leftTs.Length -gt 0 -and $rightTs.Length -eq 0) { return 1 }
    $comparison = [StringComparer]::Ordinal.Compare($leftTs, $rightTs)
    if ($comparison -ne 0) { return $comparison }
    $comparison = ([long]$Left.seq).CompareTo([long]$Right.seq)
    if ($comparison -ne 0) { return $comparison }
    return ([long]$Left.line).CompareTo([long]$Right.line)
}

function Write-YarnSortedBlock {
    param(
        [Parameter(Mandatory = $true)][System.Collections.ArrayList]$Records,
        [Parameter(Mandatory = $true)][string]$Path
    )
    $items = @($Records.ToArray())
    $comparison = [System.Comparison[object]]{
        param($left, $right)
        return (Compare-YarnTimelineRecords -Left $left -Right $right)
    }
    [System.Array]::Sort([object[]]$items, $comparison)
    $writer = New-Object System.IO.StreamWriter($Path, $false, $script:YarnUtf8NoBom, 65536)
    try {
        $writer.NewLine = "`n"
        foreach ($item in $items) { $writer.WriteLine((ConvertTo-Json -InputObject $item -Compress -Depth 5)) }
    }
    finally { $writer.Dispose() }
}

function Read-YarnJsonRecord {
    param([Parameter(Mandatory = $true)][System.IO.StreamReader]$Reader)
    $line = $Reader.ReadLine()
    if ($null -eq $line) { return $null }
    return ($line | ConvertFrom-Json)
}

function Merge-YarnBlockFiles {
    param(
        [Parameter(Mandatory = $true)][string[]]$Paths,
        [Parameter(Mandatory = $true)][string]$OutputPath,
        [Parameter(Mandatory = $true)][bool]$WriteTimeline
    )
    $readers = New-Object System.Collections.ArrayList
    $current = New-Object System.Collections.ArrayList
    $writer = New-Object System.IO.StreamWriter($OutputPath, $false, $script:YarnUtf8NoBom, 65536)
    try {
        $writer.NewLine = "`n"
        foreach ($path in $Paths) {
            $reader = New-Object System.IO.StreamReader($path, $script:YarnUtf8NoBom, $false, 65536)
            [void]$readers.Add($reader)
            [void]$current.Add((Read-YarnJsonRecord -Reader $reader))
        }
        while ($true) {
            $best = -1
            for ($i = 0; $i -lt $current.Count; $i++) {
                if ($null -eq $current[$i]) { continue }
                if ($best -lt 0 -or (Compare-YarnTimelineRecords -Left $current[$i] -Right $current[$best]) -lt 0) { $best = $i }
            }
            if ($best -lt 0) { break }
            $record = $current[$best]
            if ($WriteTimeline) {
                $timestamp = if ([string]$record.ts) { [string]$record.ts } else { '-' }
                $writer.WriteLine(('{0,-23} {1,-11} {2,-6} {3,-5} {4}' -f $timestamp, [string]$record.role, [string]$record.logtype, [string]$record.level, [string]$record.message))
            }
            else { $writer.WriteLine((ConvertTo-Json -InputObject $record -Compress -Depth 5)) }
            $current[$best] = Read-YarnJsonRecord -Reader $readers[$best]
        }
    }
    finally {
        foreach ($reader in $readers) { $reader.Dispose() }
        $writer.Dispose()
    }
}

function New-YarnTimeline {
    param(
        [Parameter(Mandatory = $true)][object[]]$Segments,
        [Parameter(Mandatory = $true)][string]$TempDirectory,
        [Parameter(Mandatory = $true)][hashtable]$Containers
    )
    $blocks = New-Object System.Collections.Generic.List[string]
    $records = New-Object System.Collections.ArrayList
    [long]$blockBytes = 0
    [int]$blockNumber = 0
    foreach ($segment in $Segments) {
        if ($segment.LogType -ne 'stdout' -and $segment.LogType -ne 'stderr') { continue }
        $container = $Containers[$segment.ContainerId]
        $reader = New-Object System.IO.StreamReader($segment.TempPath, $script:YarnUtf8NoBom, $false, 65536)
        try {
            $lastTimestamp = ''
            [long]$lineNumber = 0
            while ($true) {
                $line = $reader.ReadLine()
                if ($null -eq $line) { break }
                $lineNumber++
                $match = $script:YarnTimelineRegex.Match($line)
                if ($match.Success) {
                    $timestamp = $match.Groups[1].Value
                    $level = $match.Groups[4].Value
                    $message = $match.Groups[5].Value
                    $lastTimestamp = $timestamp
                    if (-not $container.LevelCounts.ContainsKey($level)) { $container.LevelCounts[$level] = 0 }
                    $container.LevelCounts[$level] = [int]$container.LevelCounts[$level] + 1
                }
                elseif ($line.Length -gt 0) {
                    $timestamp = $lastTimestamp
                    $level = 'RAW'
                    $message = $line
                }
                else { continue }
                $record = [pscustomobject]@{ ts = $timestamp; role = $container.Role; logtype = $segment.LogType; level = $level; message = $message; seq = [long]$segment.Sequence; line = $lineNumber }
                $serializedBytes = $script:YarnUtf8NoBom.GetByteCount((ConvertTo-Json -InputObject $record -Compress -Depth 5)) + 1
                if ($records.Count -gt 0 -and ($blockBytes + $serializedBytes) -gt $script:YarnTimelineBlockBytes) {
                    $blockNumber++
                    $blockPath = [IO.Path]::Combine($TempDirectory, ('timeline-block-{0:D6}.jsonl' -f $blockNumber))
                    Write-YarnSortedBlock -Records $records -Path $blockPath
                    [void]$blocks.Add($blockPath)
                    $records.Clear(); $blockBytes = 0
                }
                [void]$records.Add($record)
                $blockBytes += $serializedBytes
            }
        }
        finally { $reader.Dispose() }
    }
    if ($records.Count -gt 0) {
        $blockNumber++
        $blockPath = [IO.Path]::Combine($TempDirectory, ('timeline-block-{0:D6}.jsonl' -f $blockNumber))
        Write-YarnSortedBlock -Records $records -Path $blockPath
        [void]$blocks.Add($blockPath)
    }
    return [pscustomobject]@{ Paths = @($blocks.ToArray()); Count = $blockNumber }
}

function Convert-YarnSegmentsToOutput {
    param(
        [Parameter(Mandatory = $true)][object[]]$Segments,
        [Parameter(Mandatory = $true)][object[]]$ContainerList,
        [Parameter(Mandatory = $true)][string]$TempDirectory
    )
    $roleOwners = New-Object System.Collections.Hashtable ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($container in $ContainerList) {
        $role = $null
        $source = $null
        if ($container.HasLaunch -and $container.LaunchScan.AmFound) { $role = 'driver'; $source = 'launch_container.sh' }
        elseif ($container.HasLaunch -and $null -ne $container.LaunchScan.ExecutorId) { $role = 'executor-' + $container.LaunchScan.ExecutorId; $source = 'launch_container.sh' }
        elseif (-not $container.HasLaunch -and $container.ContainerId.EndsWith('_000001', [System.StringComparison]::Ordinal)) { $role = 'driver'; $source = 'container-suffix' }
        else { $role = 'container-' + $container.ContainerId.Substring($container.ContainerId.LastIndexOf('_') + 1).Substring([Math]::Max(0, $container.ContainerId.Substring($container.ContainerId.LastIndexOf('_') + 1).Length - 6)); $source = 'container-suffix' }
        if ($roleOwners.ContainsKey($role) -and $roleOwners[$role].ContainerId -ne $container.ContainerId) {
            Throw-YarnError -Offset $container.FirstOffset -ContainerId $container.ContainerId -LogType '不适用' -Reason ("角色冲突：角色=$role 已由另一个容器占用")
        }
        $container.Role = $role
        $container.RoleSource = $source
        if (-not $roleOwners.ContainsKey($role)) { $roleOwners[$role] = $container }
        $roleDirectory = [IO.Path]::Combine($TempDirectory, $role)
        [IO.Directory]::CreateDirectory($roleDirectory) | Out-Null
        [IO.Directory]::CreateDirectory([IO.Path]::Combine($roleDirectory, '_meta')) | Out-Null
    }
    foreach ($segment in $Segments) {
        $container = $roleOwners.Values | Where-Object { $_.ContainerId -eq $segment.ContainerId } | Select-Object -First 1
        $directory = if ($segment.LogType -eq 'directory.info' -or $segment.LogType -eq 'launch_container.sh') { [IO.Path]::Combine($TempDirectory, $container.Role, '_meta') } else { [IO.Path]::Combine($TempDirectory, $container.Role) }
        $target = [IO.Path]::Combine($directory, $segment.LogType)
        [IO.File]::Copy($segment.TempPath, $target, $false)
    }
    return $roleOwners
}

function Write-YarnIndex {
    param([Parameter(Mandatory = $true)][object[]]$ContainerList, [Parameter(Mandatory = $true)][string]$Path)
    $entries = New-Object System.Collections.ArrayList
    foreach ($container in ($ContainerList | Sort-Object -Property FirstSequence)) {
        $logTypes = [ordered]@{}
        foreach ($segment in ($container.Segments | Sort-Object -Property Sequence)) { $logTypes[$segment.LogType] = [long]$segment.Length }
        $levelCounts = [ordered]@{}
        foreach ($key in $container.LevelCounts.Keys) { $levelCounts[$key] = [int]$container.LevelCounts[$key] }
        if (-not $levelCounts.Contains('WARN')) { $levelCounts['WARN'] = 0 }
        if (-not $levelCounts.Contains('ERROR')) { $levelCounts['ERROR'] = 0 }
        [void]$entries.Add([pscustomobject]@{
            role = $container.Role
            roleSource = $container.RoleSource
            containerId = $container.ContainerId
            node = $container.Node
            logTypes = [pscustomobject]$logTypes
            levelCounts = [pscustomobject]$levelCounts
        })
    }
    $root = [pscustomobject]@{ containers = @($entries.ToArray()) }
    $json = ConvertTo-Json -InputObject $root -Depth 10
    $json = $json.Replace("`r`n", "`n").Replace("`r", "`n")
    [IO.File]::WriteAllText($Path, $json + "`n", $script:YarnUtf8NoBom)
    return @($entries.ToArray())
}

<#
.SYNOPSIS
按 YARN 聚合日志的字节 framing 严格拆分容器日志。

.DESCRIPTION
验证完整输入后在 OutDir 同父目录暂存输出，并一次性发布拆分目录。

.PARAMETER LiteralPath
输入的 YARN 聚合日志路径，按字面路径处理。

.PARAMETER OutDir
尚不存在的目标目录，其父目录必须已存在。

.NOTES
发布假设运行期间只有本次调用写入目标，且没有其他进程创建目标目录或修改其父目录。
#>
function Split-YarnLog {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$LiteralPath,
        [Parameter(Mandatory = $true)][string]$OutDir
    )
    $tempDirectory = $null
    $inputFull = $null
    $outputFull = $null
    $stream = $null
    try {
        try { $inputFull = [IO.Path]::GetFullPath($LiteralPath) } catch { Throw-YarnFileError -Path $LiteralPath -Reason '输入路径无法规范化' }
        try { $outputFull = [IO.Path]::GetFullPath($OutDir) } catch { Throw-YarnFileError -Path $OutDir -Reason '输出路径无法规范化' }
        if (-not [IO.File]::Exists($inputFull)) {
            if ([IO.Directory]::Exists($inputFull)) { Throw-YarnFileError -Path $inputFull -Reason '输入路径是目录' }
            Throw-YarnFileError -Path $inputFull -Reason '输入文件不存在或不可读'
        }
        if ([IO.File]::Exists($outputFull) -or [IO.Directory]::Exists($outputFull)) { Throw-YarnFileError -Path $outputFull -Reason 'OutDir 已存在，拒绝覆盖或合并' }
        $parent = [IO.Directory]::GetParent($outputFull)
        if ($null -eq $parent -or -not [IO.Directory]::Exists($parent.FullName)) { Throw-YarnFileError -Path $outputFull -Reason 'OutDir 父目录不存在' }
        $tempDirectory = $null
        for ($try = 0; $try -lt 20 -and $null -eq $tempDirectory; $try++) {
            $candidate = [IO.Path]::Combine($parent.FullName, ('.yarn-log-split-' + [guid]::NewGuid().ToString('N')))
            try { [IO.Directory]::CreateDirectory($candidate) | Out-Null; $tempDirectory = $candidate } catch { if ($try -eq 19) { throw } }
        }
        $stream = New-Object IO.FileStream($inputFull, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
        try {
            if ($stream.Length -eq 0) { Throw-YarnError -Offset 0 -ContainerId '未知' -LogType '未知' -Reason '输入文件为空' }
            if ($stream.Length -ge 3) {
                $bom = New-Object byte[] 3
                [void]$stream.Read($bom, 0, 3)
                $stream.Position = 0
                if ($bom[0] -eq 0xef -and $bom[1] -eq 0xbb -and $bom[2] -eq 0xbf) { Throw-YarnError -Offset 0 -ContainerId '未知' -LogType '未知' -Reason '文件开头不允许 BOM' }
            }
            $segments = New-Object System.Collections.Generic.List[object]
            $containers = New-Object System.Collections.Hashtable ([System.StringComparer]::OrdinalIgnoreCase)
            $containerList = New-Object System.Collections.Generic.List[object]
            [int]$sequence = 0
            while ($stream.Position -lt $stream.Length) {
                $containerOffset = $stream.Position
                $containerLine = Read-YarnFramingLine -Stream $stream -ContainerId '未知' -LogType '未知'
                $parsed = Parse-YarnContainerLine -Line $containerLine -Offset $containerOffset -KnownContainerId '未知' -KnownLogType '未知'
                $containerId = $parsed.ContainerId
                $aggregation = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType '未知'
                if ($aggregation -ne 'LogAggregationType: AGGREGATED') { Throw-YarnError -Offset ($stream.Position - $aggregation.Length - 1) -ContainerId $containerId -LogType '未知' -Reason 'LogAggregationType 不是 AGGREGATED' }
                $separatorOffset = $stream.Position
                $separator = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType '未知'
                $expectedSeparator = New-YarnRepeatedString -Character ([char]61) -Count $containerLine.Length
                if ($separator -ne $expectedSeparator) { Throw-YarnError -Offset $separatorOffset -ContainerId $containerId -LogType '未知' -Reason 'Container 分隔线长度或内容错误' }
                $logTypeOffset = $stream.Position
                $logTypeLine = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType '未知'
                if (-not $logTypeLine.StartsWith('LogType:', [System.StringComparison]::Ordinal)) { Throw-YarnError -Offset $logTypeOffset -ContainerId $containerId -LogType '未知' -Reason 'LogType 字段缺失或顺序错误' }
                $logType = $logTypeLine.Substring(8)
                Test-YarnLogType -LogType $logType -Offset $logTypeOffset -ContainerId $containerId
                $metadata = $null
                if (-not $containers.ContainsKey($containerId)) {
                    $metadata = [pscustomobject]@{ ContainerId = $containerId; Node = $parsed.Node; FirstOffset = $containerOffset; FirstSequence = $sequence + 1; Segments = (New-Object System.Collections.ArrayList); HasLaunch = $false; LaunchScan = [pscustomobject]@{ AmFound = $false; AmTail = ''; ExecutorId = $null; ExecutorPending = $false; ExecutorPendingId = ''; Tail = '' }; LevelCounts = (New-Object System.Collections.Hashtable ([System.StringComparer]::Ordinal)); Role = $null; RoleSource = $null }
                    $metadata.LevelCounts['WARN'] = 0; $metadata.LevelCounts['ERROR'] = 0
                    $containers[$containerId] = $metadata
                    [void]$containerList.Add($metadata)
                }
                else {
                    $metadata = $containers[$containerId]
                    if ($metadata.Node -cne $parsed.Node) { Throw-YarnError -Offset $containerOffset -ContainerId $containerId -LogType $logType -Reason '同一个容器的 host/port 身份不一致' }
                }
                $logTypeKey = $logType.ToLowerInvariant()
                foreach ($existing in $metadata.Segments) { if ($existing.LogType.ToLowerInvariant() -eq $logTypeKey) { Throw-YarnError -Offset $logTypeOffset -ContainerId $containerId -LogType $logType -Reason '同一个容器和 LogType 重复' } }
                $lastModifiedOffset = $stream.Position
                $lastModified = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType $logType
                if (-not $lastModified.StartsWith('LogLastModifiedTime:', [System.StringComparison]::Ordinal)) { Throw-YarnError -Offset $lastModifiedOffset -ContainerId $containerId -LogType $logType -Reason 'LogLastModifiedTime 字段缺失或顺序错误' }
                $lastModifiedValue = $lastModified.Substring(20)
                if ($lastModifiedValue.Trim().Length -eq 0) { Throw-YarnError -Offset $lastModifiedOffset -ContainerId $containerId -LogType $logType -Reason 'LogLastModifiedTime 值为空' }
                $lengthOffset = $stream.Position
                $lengthLine = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType $logType
                if (-not $lengthLine.StartsWith('LogLength:', [System.StringComparison]::Ordinal)) { Throw-YarnError -Offset $lengthOffset -ContainerId $containerId -LogType $logType -Reason 'LogLength 字段缺失或顺序错误' }
                $lengthText = $lengthLine.Substring(10)
                if ($lengthText -notmatch '\A[0-9]+\z') { Throw-YarnError -Offset $lengthOffset -ContainerId $containerId -LogType $logType -Reason 'LogLength 不是 ASCII 非负十进制整数' }
                try { $length = [long]::Parse($lengthText, [Globalization.CultureInfo]::InvariantCulture) } catch { Throw-YarnError -Offset $lengthOffset -ContainerId $containerId -LogType $logType -Reason 'LogLength 超出 Int64 范围' }
                $contentsOffset = $stream.Position
                $contentsLine = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType $logType
                if ($contentsLine -ne 'LogContents:') { Throw-YarnError -Offset ($contentsOffset) -ContainerId $containerId -LogType $logType -Reason 'LogContents 字段缺失或顺序错误' }
                if ($length -gt ([long]::MaxValue - $stream.Position)) { Throw-YarnError -Offset $lengthOffset -ContainerId $containerId -LogType $logType -Reason 'LogLength 与当前偏移相加会溢出 Int64' }
                $remaining = $stream.Length - $stream.Position
                if ($length -gt $remaining) { Throw-YarnError -Offset $stream.Length -ContainerId $containerId -LogType $logType -Reason '内容提前 EOF' }
                $sequence++
                $segmentTemp = [IO.Path]::Combine($tempDirectory, ('segment-{0:D8}.bin' -f $sequence))
                $segmentWriter = New-Object IO.FileStream($segmentTemp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
                try { Copy-YarnContent -InputStream $stream -OutputStream $segmentWriter -Length $length -ContentOffset $stream.Position -ContainerId $containerId -LogType $logType -LaunchScan $metadata.LaunchScan } finally { $segmentWriter.Dispose() }
                if ($logType -eq 'launch_container.sh') { $metadata.HasLaunch = $true }
                $tailOffset = $stream.Position
                try {
                    $blank = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType $logType
                    $marker = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType $logType
                    $expectedMarker = 'End of LogType:' + $logType
                    $stars = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType $logType
                    $afterStars = Read-YarnFramingLine -Stream $stream -ContainerId $containerId -LogType $logType
                    $expectedStars = New-YarnRepeatedString -Character ([char]42) -Count ($expectedMarker.Length + 50)
                    if ($blank -ne '' -or $marker -ne $expectedMarker -or $stars -ne $expectedStars -or $afterStars -ne '') { Throw-YarnError -Offset $tailOffset -ContainerId $containerId -LogType $logType -Reason 'LogLength 与结束标记不匹配或段尾格式错误' }
                }
                catch {
                    $tailError = $_.Exception.Message
                    if ($tailError -match '行尾被转换为 CRLF，请重新拉取原始输出') { throw }
                    if ($tailError.StartsWith('字节偏移=', [System.StringComparison]::Ordinal)) {
                        Throw-YarnError -Offset $tailOffset -ContainerId $containerId -LogType $logType -Reason 'LogLength 与结束标记不匹配或段尾格式错误'
                    }
                    throw
                }
                $segment = [pscustomobject]@{ Sequence = $sequence; ContainerId = $containerId; LogType = $logType; Length = $length; TempPath = $segmentTemp }
                [void]$segments.Add($segment); [void]$metadata.Segments.Add($segment)
            }
            if ($segments.Count -eq 0) { Throw-YarnError -Offset 0 -ContainerId '未知' -LogType '未知' -Reason '找不到任何日志段' }
            $roleOwners = Convert-YarnSegmentsToOutput -Segments @($segments.ToArray()) -ContainerList @($containerList.ToArray()) -TempDirectory $tempDirectory
            $timelineInfo = New-YarnTimeline -Segments @($segments.ToArray()) -TempDirectory $tempDirectory -Containers $containers
            $blockPaths = @($timelineInfo.Paths)
            $timelinePath = [IO.Path]::Combine($tempDirectory, 'timeline.log')
            if ($blockPaths.Count -eq 0) { [IO.File]::WriteAllText($timelinePath, '', $script:YarnUtf8NoBom) }
            else {
                while ($blockPaths.Count -gt 32) {
                    $next = New-Object System.Collections.Generic.List[string]
                    for ($start = 0; $start -lt $blockPaths.Count; $start += 32) {
                        $count = [Math]::Min(32, $blockPaths.Count - $start)
                        $group = $blockPaths[$start..($start + $count - 1)]
                        $mergedPath = [IO.Path]::Combine($tempDirectory, ('timeline-merge-{0:D6}.jsonl' -f $next.Count))
                        Merge-YarnBlockFiles -Paths $group -OutputPath $mergedPath -WriteTimeline $false
                        foreach ($old in $group) { [IO.File]::Delete($old) }
                        [void]$next.Add($mergedPath)
                    }
                    $blockPaths = @($next.ToArray())
                }
                Merge-YarnBlockFiles -Paths $blockPaths -OutputPath $timelinePath -WriteTimeline $true
                foreach ($block in $blockPaths) { [IO.File]::Delete($block) }
            }
            foreach ($segment in $segments) {
                if ([IO.File]::Exists($segment.TempPath)) { [IO.File]::Delete($segment.TempPath) }
            }
            $indexPath = [IO.Path]::Combine($tempDirectory, 'index.json')
            $outputContainers = Write-YarnIndex -ContainerList @($containerList.ToArray()) -Path $indexPath
        }
        finally { if ($null -ne $stream) { $stream.Dispose() } }
        [IO.Directory]::Move($tempDirectory, $outputFull)
        $tempDirectory = $null
        return [pscustomobject]@{ OutDir = $outputFull; IndexPath = [IO.Path]::Combine($outputFull, 'index.json'); TimelinePath = [IO.Path]::Combine($outputFull, 'timeline.log'); Containers = @($outputContainers); TimelineSortBlockCount = [int]$timelineInfo.Count }
    }
    catch {
        if ($null -ne $tempDirectory -and [IO.Directory]::Exists($tempDirectory)) { try { [IO.Directory]::Delete($tempDirectory, $true) } catch {} }
        if ($_.Exception.Message.StartsWith('字节偏移=', [System.StringComparison]::Ordinal)) { throw }
        Throw-YarnFileError -Path $(if ($null -ne $inputFull) { $inputFull } else { $LiteralPath }) -Reason $_.Exception.Message
    }
}

function Get-YarnLogHighlight {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$OutDir,
        [Parameter(Mandatory = $true)][string]$Pattern
    )
    try {
        try { $outFull = [IO.Path]::GetFullPath($OutDir) } catch { Throw-YarnFileError -Path $OutDir -Reason '输出路径无法规范化' }
        if (-not [IO.Directory]::Exists($outFull)) { Throw-YarnFileError -Path $outFull -Reason 'OutDir 不存在或不是目录' }
        try { $regex = New-Object System.Text.RegularExpressions.Regex($Pattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase) } catch { Throw-YarnFileError -Path $outFull -Reason ('Pattern 不是有效正则：' + $_.Exception.Message) }
        $indexPath = [IO.Path]::Combine($outFull, 'index.json')
        if (-not [IO.File]::Exists($indexPath)) { Throw-YarnFileError -Path $indexPath -Reason '缺少 index.json' }
        try { $root = [IO.File]::ReadAllText($indexPath, $script:YarnUtf8NoBom) | ConvertFrom-Json } catch { Throw-YarnFileError -Path $indexPath -Reason ('index.json 无法解析：' + $_.Exception.Message) }
        if ($null -eq $root -or $null -eq $root.PSObject.Properties['containers']) { Throw-YarnFileError -Path $indexPath -Reason '索引根对象缺少 containers' }
        $containerProperty = $root.PSObject.Properties['containers']
        if ($null -eq $containerProperty.Value -or -not ($containerProperty.Value -is [array])) { Throw-YarnFileError -Path $indexPath -Reason 'containers 必须是数组' }
        $items = $containerProperty.Value
        foreach ($item in $items) {
            if ($null -eq $item -or $null -eq $item.PSObject.Properties['role'] -or $item.role -cnotmatch '\A(?:driver|executor-[0-9]+|container-[0-9]{1,6})\z') { Throw-YarnFileError -Path $indexPath -Reason '索引中的 role 非法' }
            foreach ($logType in @('stdout', 'stderr')) {
                $path = [IO.Path]::Combine($outFull, $item.role, $logType)
                if (-not [IO.File]::Exists($path)) { if ([IO.Directory]::Exists($path)) { Throw-YarnFileError -Path $path -Reason '日志路径是目录' }; continue }
                $reader = New-Object System.IO.StreamReader($path, $script:YarnUtf8NoBom, $false, 65536)
                try {
                    while ($true) {
                        $line = $reader.ReadLine()
                        if ($null -eq $line) { break }
                        if ($regex.IsMatch($line)) { Write-Output (('[{0}/{1}] {2}' -f $item.role, $logType, $line)) }
                    }
                }
                finally { $reader.Dispose() }
            }
        }
    }
    catch {
        if ($_.Exception.Message.StartsWith('字节偏移=', [System.StringComparison]::Ordinal)) { throw }
        Throw-YarnFileError -Path $OutDir -Reason $_.Exception.Message
    }
}

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$DataDir,
    [Parameter(Position = 1)]
    [ValidateRange(1, 65535)]
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$Root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))

function Resolve-DataDirectory {
    $Raw = $DataDir
    if ([string]::IsNullOrWhiteSpace($Raw)) {
        $Raw = $env:TRAVEL_DATA_DIR
    }
    if ([string]::IsNullOrWhiteSpace($Raw)) {
        $Config = Join-Path $Root ".env"
        if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) {
            throw "未指定 -DataDir，且项目 .env 不存在；请传入与启动时相同的数据目录。"
        }
        foreach ($Line in (Get-Content -LiteralPath $Config -Encoding UTF8)) {
            if ($Line -match '^\s*TRAVEL_DATA_DIR\s*=\s*(.*?)\s*$') {
                $Raw = $Matches[1].Trim().Trim('"').Trim("'")
                break
            }
        }
    }
    if ([string]::IsNullOrWhiteSpace($Raw)) {
        throw "未配置 TRAVEL_DATA_DIR；请传入与启动时相同的 -DataDir。"
    }
    if ($Raw.StartsWith("\\") -or $Raw.StartsWith("//")) {
        throw "拒绝使用 UNC 数据目录。"
    }
    if ([IO.Path]::IsPathRooted($Raw)) {
        $FullPath = [IO.Path]::GetFullPath($Raw)
    }
    else {
        $FullPath = [IO.Path]::GetFullPath((Join-Path $Root $Raw))
    }
    if (-not (Test-Path -LiteralPath $FullPath -PathType Container)) {
        throw "数据目录不存在或不是目录；不会为停止操作创建新目录。"
    }
    return (Resolve-Path -LiteralPath $FullPath).Path
}

try {
    $ResolvedDataDir = Resolve-DataDirectory
    $RuntimeDir = Join-Path $ResolvedDataDir "run"
    $StatePath = Join-Path $RuntimeDir "local-service.json"
    $StopPath = Join-Path $RuntimeDir "local-service.stop"
    if (-not (Test-Path -LiteralPath $StatePath -PathType Leaf)) {
        Write-Host "未发现该数据目录和端口的运行实例，无需停止。"
        exit 0
    }
    $Record = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($StatePath, [Text.Encoding]::UTF8))
    if ($Record.schema_version -ne 1 -or $Record.port -ne $Port) {
        throw "管理状态与请求的数据目录或端口不匹配；未发送停止信号。"
    }
    if ($Record.stop_file -cne "local-service.stop" -or -not [Text.RegularExpressions.Regex]::IsMatch([string]$Record.instance_id, '^[0-9a-f]{32}$')) {
        throw "管理状态缺少有效唯一实例标识；未按 PID 或进程名强制停止。"
    }
    $RecordedDir = [IO.Path]::GetFullPath([string]$Record.data_dir)
    if (-not [string]::Equals($RecordedDir, $ResolvedDataDir, [StringComparison]::OrdinalIgnoreCase)) {
        throw "管理状态属于其他数据目录；未触碰该服务。"
    }
    $ServicePid = [int]$Record.pid
    $CreatedTicks = [long]$Record.created_ticks
    $Process = Get-Process -Id $ServicePid -ErrorAction SilentlyContinue
    if ($null -eq $Process) {
        Write-Host "对应实例已经退出，无需停止。"
        exit 0
    }
    if (($Process.StartTime.ToUniversalTime().ToFileTimeUtc() - 116444736000000000) -ne $CreatedTicks) {
        throw "PID 创建时间与记录不符，可能已复用；未向其他进程发送停止信号。"
    }

    [IO.File]::WriteAllText($StopPath, [string]$Record.instance_id, [Text.UTF8Encoding]::new($false))
    $Deadline = [DateTime]::UtcNow.AddSeconds(20)
    while ([DateTime]::UtcNow -lt $Deadline) {
        Start-Sleep -Milliseconds 200
        $Current = Get-Process -Id $ServicePid -ErrorAction SilentlyContinue
        if ($null -eq $Current) {
            Write-Host "服务已按唯一实例受控停止。"
            exit 0
        }
        if (($Current.StartTime.ToUniversalTime().ToFileTimeUtc() - 116444736000000000) -ne $CreatedTicks) {
            throw "等待期间 PID 被其他进程复用；已停止等待且未强制结束任何进程。"
        }
    }
    throw "受控停止等待超过 20 秒；服务可能仍有问题，未强制杀进程，请检查服务窗口日志。"
}
catch {
    [Console]::Error.WriteLine("停止失败：$($_.Exception.Message)")
    exit 1
}

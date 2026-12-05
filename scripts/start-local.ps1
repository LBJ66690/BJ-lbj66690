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
$Python = Join-Path $Root ".venv-flight\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    [Console]::Error.WriteLine("启动失败：未找到现有 .venv-flight 解释器；本入口不会安装或升级依赖。")
    exit 1
}
if (-not (Test-Path -LiteralPath (Join-Path $Root "frontend/react-app/dist/index.html") -PathType Leaf)) {
    [Console]::Error.WriteLine("启动失败：React 产物未构建。请在项目目录执行 npm --prefix frontend/react-app run build。")
    exit 1
}

$listener = $null
try {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
    $listener.Start()
}
catch {
    [Console]::Error.WriteLine("启动失败：回环端口 $Port 已被占用或无法绑定；未触碰现有服务，请更换 -Port 或停止对应实例。")
    exit 1
}
finally {
    if ($null -ne $listener) {
        $listener.Stop()
    }
}

$Arguments = @("-B", "-m", "backend.app", "--port", [string]$Port)
if (-not [string]::IsNullOrWhiteSpace($DataDir)) {
    $Arguments += @("--data-dir", $DataDir)
}

Write-Host "服务将前台运行于 http://127.0.0.1:$Port/ 。"
Write-Host "从另一窗口运行 scripts\stop-local.ps1，并传入相同的 -DataDir 和 -Port，可安全停止。"
$env:PYTHONPATH = $Root
$env:PYTHONUTF8 = "1"
Push-Location $Root
try {
    & $Python @Arguments
    $Code = $LASTEXITCODE
}
catch {
    [Console]::Error.WriteLine("启动失败：无法执行现有 Python 解释器；未安装依赖，也未启动第二服务。")
    $Code = 1
}
finally {
    Pop-Location
}
if ($Code -ne 0) {
    [Console]::Error.WriteLine("服务退出码为 $Code；请根据上方原因检查端口、数据目录权限、同库并发锁或迁移备份。")
}
exit $Code

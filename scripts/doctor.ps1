[CmdletBinding()]
param(
    [string]$Config
)

$ErrorActionPreference = "Stop"
$Root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$Python = Join-Path $Root ".venv-flight\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    [Console]::Error.WriteLine("静态检查失败：未找到现有 .venv-flight 解释器；本入口不会安装依赖。")
    exit 1
}
$Arguments = @("-B", "-m", "scripts.phase2.doctor")
if ($PSBoundParameters.ContainsKey("Config")) {
    $Arguments += @("--config", $Config)
}
$env:PYTHONPATH = $Root
$env:PYTHONUTF8 = "1"
[Console]::Error.WriteLine("doctor 仅检查静态配置与依赖，不代表 HTTP 运行健康、浏览器或业务工具已验收。")
Push-Location $Root
try {
    & $Python @Arguments
    $Code = $LASTEXITCODE
}
catch {
    [Console]::Error.WriteLine("静态检查未能执行：无法调用现有 Python 解释器。")
    $Code = 1
}
finally {
    Pop-Location
}
exit $Code

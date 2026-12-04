[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$BenchmarkArgs
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = if ($env:BENCH_PYTHON) { $env:BENCH_PYTHON } else { Join-Path $project '.venv-flight/Scripts/python.exe' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    [Console]::Error.WriteLine('未找到项目现有 Python，请用 BENCH_PYTHON 指向已有环境。')
    exit 2
}
Push-Location $project
try {
    & $python -B -X utf8 -m benchmark.cli @BenchmarkArgs
    $code = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $code

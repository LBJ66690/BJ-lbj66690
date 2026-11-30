[CmdletBinding()]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8760,
    [string]$DataDir = ".phase2-local/demo",
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$url = "http://127.0.0.1:$Port"
$env:TRAVEL_MODEL_PROVIDER = "modelarts"
$env:TRAVEL_M19_QUOTES = "1"
$env:TRAVEL_M10_NETWORK = "1"
$env:TRAVEL_M10_NOTICES = "1"

$mcp = (Get-Content -LiteralPath (Join-Path $root ".mcp.json") -Raw -Encoding UTF8 | ConvertFrom-Json).mcpServers
if (-not $env:TRAVEL_M07_WEATHER_ENTRY) {
    $env:TRAVEL_M07_WEATHER_ENTRY = $mcp.'open-meteo'.args | Select-Object -First 1
}
if (-not $env:TRAVEL_12306_MCP_ENTRY -and -not $mcp.'12306') {
    $relativeEntry = "node_modules\12306-mcp\build\index.js"
    $candidates = @((Join-Path $root $relativeEntry))
    $candidates += Get-ChildItem -LiteralPath $env:TEMP -Filter "ict-mcp-probe-*" -Directory |
        Sort-Object LastWriteTime -Descending |
        ForEach-Object { Join-Path $_.FullName $relativeEntry }
    $env:TRAVEL_12306_MCP_ENTRY = $candidates |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
        Select-Object -First 1
    if (-not $env:TRAVEL_12306_MCP_ENTRY) {
        Write-Warning "12306 MCP entry not found. Rail queries may be unavailable."
    }
}
if (-not $env:TRAVEL_M11_PDF_BROWSER) {
    $env:TRAVEL_M11_PDF_BROWSER = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA) |
        Where-Object { $_ } |
        ForEach-Object { Join-Path $_ "Google\Chrome\Application\chrome.exe" } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
        Select-Object -First 1
}

$opener = $null
$code = 1
try {
    if (-not $NoBrowser) {
        $opener = Start-Job -ArgumentList $url -ScriptBlock {
            param($Address)
            for ($attempt = 0; $attempt -lt 40; $attempt++) {
                try {
                    Invoke-WebRequest -Uri "$Address/api/v2/health/live" -UseBasicParsing -TimeoutSec 1 -ErrorAction Stop | Out-Null
                    Start-Process "$Address/"
                    return
                }
                catch {
                    Start-Sleep -Milliseconds 500
                }
            }
        }
    }
    & (Join-Path $PSScriptRoot "start-local.ps1") -Port $Port -DataDir $DataDir
    $code = $LASTEXITCODE
}
finally {
    if ($opener) {
        Remove-Job -Job $opener -Force
    }
}
exit $code

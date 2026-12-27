<#
.SYNOPSIS
Removes Tender Reader for the current Windows user. The Tenders folder is never touched.
.PARAMETER DeleteIndex
Also delete the search index and the summaries Claude saved, without asking.
.PARAMETER KeepIndex
Keep them, without asking.
#>
[CmdletBinding()]
param([switch]$DeleteIndex, [switch]$KeepIndex)

Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$Root = Join-Path $env:LOCALAPPDATA 'Programs\TenderReader'
$App = Join-Path $Root 'app'
$Data = Join-Path $env:LOCALAPPDATA 'TenderReader'
$Exe = Join-Path $App '.venv\Scripts\tender-reader.exe'
$Notes = Join-Path $Root 'installed.json'

function Remove-Own($Path) { if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Recurse -Force } }

function Stop-App {
    if (Test-Path $Exe) { & $Exe stop | Out-Host }
    $own = { Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($App + [IO.Path]::DirectorySeparatorChar, 'OrdinalIgnoreCase') } }
    for ($i = 0; $i -lt 30 -and (& $own); $i++) { Start-Sleep -Seconds 1 }
    & $own | Stop-Process -Force
}

try {
    if (-not (Test-Path $Root) -and -not (Test-Path $Data)) { Write-Host 'Tender Reader is not installed.'; exit 0 }
    $added = $null
    if (Test-Path $Notes) { $added = Get-Content $Notes -Raw | ConvertFrom-Json }
    if (-not $DeleteIndex -and -not $KeepIndex) {
        Write-Host 'Your tender files stay where they are.'
        $answer = Read-Host 'Also delete the search index and the summaries Claude saved? [y/N]'
        $DeleteIndex = $answer -match '^\s*(y|yes)\s*$'
    }
    Set-Location ([IO.Path]::GetTempPath())  # Windows does not delete the folder it stands in
    Stop-App
    if ($added -and $added.tesseract) {
        $remover = Join-Path $Data 'tesseract\tesseract-uninstall.exe'
        if (Test-Path $remover) {
            $layer = $env:__COMPAT_LAYER
            try {
                $env:__COMPAT_LAYER = 'RunAsInvoker'
                Start-Process -FilePath $remover -ArgumentList '/S' -Wait
            } finally { $env:__COMPAT_LAYER = $layer }
        }
        # Its uninstaller goes on in a copy of itself, so give it a moment.
        for ($i = 0; $i -lt 20 -and (Test-Path (Join-Path $Data 'tesseract\tesseract.exe')); $i++) { Start-Sleep -Seconds 1 }
        Remove-Own (Join-Path $Data 'tesseract')
    }
    foreach ($name in 'models', 'tessdata', 'service.json', 'service.log', 'logs', 'window-hidden-once', 'speeds.json', 'service.lock', 'window.lock') { Remove-Own (Join-Path $Data $name) }
    if ($DeleteIndex) { foreach ($name in 'index', 'settings.json') { Remove-Own (Join-Path $Data $name) } }
    if ((Test-Path $Data) -and -not (Get-ChildItem $Data -Force)) { Remove-Item $Data }
    $run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    if (Test-Path $run) { Remove-ItemProperty -Path $run -Name 'TenderReader' -ErrorAction SilentlyContinue }
    Remove-Own (Join-Path ([Environment]::GetFolderPath('Programs')) 'Tender Reader.lnk')
    foreach ($name in 'app', 'installed.json', 'uninstall.ps1') { Remove-Own (Join-Path $Root $name) }
    if ((Test-Path $Root) -and -not (Get-ChildItem $Root -Force)) { Remove-Item $Root }

    Write-Host ''
    Write-Host 'Tender Reader is removed.' -ForegroundColor Green
    if (-not $DeleteIndex -and (Test-Path $Data)) { Write-Host "Kept, for a later installation: $Data" }
    Write-Host 'Still to do by hand, if you used them:'
    Write-Host '  Claude Desktop: Settings > Extensions > Tender Reader > Uninstall'
    Write-Host '  Claude Code:    claude mcp remove --scope user tender-reader'
    if ($added -and $added.ollama) { Write-Host '  Ollama:         Windows Settings > Apps > Ollama (also removes its models)' }
    if ($added -and $added.uv) { Write-Host '  uv:             kept, because other programs may use it by now' }
} catch {
    Write-Host "Not finished: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Close Tender Reader and Claude, then run this again.'
    exit 1
}

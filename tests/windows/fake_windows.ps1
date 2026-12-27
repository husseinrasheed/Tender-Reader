<# Runs install.ps1 or uninstall.ps1 on Linux. What only Windows has is faked and written
   to a log; the files, uv, the Python packages, the models and the self-check are real.
   Usage: pwsh fake_windows.ps1 HOME SCRIPT ANSWER [script parameters] #>
param([string]$Home_, [string]$Script, [string]$Answer, [string[]]$More = @())

$env:LOCALAPPDATA = "$Home_/AppData/Local"; $env:USERPROFILE = $Home_; $env:PUBLIC = "$Home_/Public"
$env:SystemRoot = "$Home_/Windows"; $env:ProgramFiles = "$Home_/Program Files"
$env:TENDER_READER_DATA = "$env:LOCALAPPDATA/TenderReader"  # paths.py looks elsewhere on Linux
$null = New-Item -ItemType Directory -Force $env:LOCALAPPDATA, $env:PUBLIC
$global:Log = "$Home_/log.txt"; $global:Reply = $Answer; $global:Script = $Script; $global:Memory = if ($env:FAKE_MEMORY_GB) { [int]$env:FAKE_MEMORY_GB } else { 16 }
function global:Note($Text) { Add-Content $global:Log $Text }

function global:Read-Host($Prompt) { Note "ASKED $Prompt"; $global:Reply }
function global:Get-CimInstance { [pscustomobject]@{ TotalPhysicalMemory = $global:Memory * 1GB - 200MB } }
function global:Invoke-WebRequest($Uri, $OutFile, [switch]$UseBasicParsing) {
    Note "DOWNLOAD $Uri"
    if ($Uri -match 'Ollama') { return Set-Content $OutFile 'fake' }  # 2 GB
    if ($env:FAKE_BAD_DOWNLOAD) { Set-Content $OutFile 'an error page' } else { & curl -sfL -o $OutFile $Uri }
}
function global:Get-FileHash($Path, $Algorithm) {
    if ($Path -match 'Ollama') { return [pscustomobject]@{ Hash = [regex]::Match((Get-Content $global:Script -Raw), "OllamaHash = '(\w+)'").Groups[1].Value } }
    Microsoft.PowerShell.Utility\Get-FileHash -Path $Path -Algorithm $Algorithm
}
function global:Start-Process($FilePath, $ArgumentList, [switch]$Wait, [switch]$PassThru) {
    Note "RUN $(Split-Path $FilePath -Leaf) $ArgumentList [$env:__COMPAT_LAYER]"
    if ($ArgumentList -match '/D=(.+)$') {
        $folder = $Matches[1]
        $null = New-Item -ItemType Directory -Force $folder
        foreach ($n in 'tesseract.exe', 'tesseract-uninstall.exe') {
            Set-Content "$folder/$n" "#!/bin/sh`nexec $env:REAL_TESSERACT `"`$@`""; chmod +x "$folder/$n"
        }
    }
    if ($FilePath -match 'Ollama') {
        $null = New-Item -ItemType Directory -Force "$env:LOCALAPPDATA/Programs/Ollama"
        Set-Content "$env:LOCALAPPDATA/Programs/Ollama/ollama.exe" "#!/bin/sh`necho OLLAMA `$@ >> '$global:Log'"
        chmod +x "$env:LOCALAPPDATA/Programs/Ollama/ollama.exe"
    }
    if ($PassThru) { [pscustomobject]@{ ExitCode = 0 } }
}
function global:New-Object($TypeName, $ArgumentList, $ComObject) {
    if (-not $ComObject) { return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName -ArgumentList $ArgumentList }
    $shell = [pscustomobject]@{}
    $shell | Add-Member -MemberType ScriptMethod -Name CreateShortcut -Value {
        param($Path)
        $link = [pscustomobject]@{ TargetPath = ''; Arguments = ''; Description = ''; WindowStyle = 0; IconLocation = ''; Path = $Path }
        $link | Add-Member -MemberType ScriptMethod -Name Save -Value { Set-Content $this.Path "$($this.TargetPath) $($this.Arguments)" } -PassThru
    }
    $shell
}
$parameters = @{}
foreach ($name in $More) { $parameters[$name] = $true }
$global:LASTEXITCODE = 0
& $Script @parameters
exit $LASTEXITCODE

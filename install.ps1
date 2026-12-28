<#
.SYNOPSIS
Installs Tender Reader for the current Windows user. No administrator rights needed.
.DESCRIPTION
Run it again to update or repair. Your tender files, index and saved summaries are never touched.
.PARAMETER Ollama
Also install Ollama and its model for the summary card, without asking.
.PARAMETER NoOllama
Leave Ollama out, without asking.
.EXAMPLE
powershell -ExecutionPolicy Bypass -File install.ps1
#>
[CmdletBinding()]
param([switch]$Ollama, [switch]$NoOllama)

# Written for Windows PowerShell 5.1, which every Windows 11 has. Plain ASCII, or 5.1 misreads it.
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads many times slower

# Pinned, with checksums from each project's own release.
$UvVersion = '0.11.32'
$UvUrl = "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip"
$UvHash = 'acfde570451cfdb8689fa159a138ee805ba4e241c466432750302c86254b0984'
$TesseractUrl = 'https://github.com/tesseract-ocr/tesseract/releases/download/5.5.3/tesseract-ocr-w64-setup-5.5.3.20260724.exe'
$TesseractHash = 'bee9e3434bd94fd65387d9be28cd467a41f61b1275383b55b0f59a1331270ae4'
$OllamaUrl = 'https://github.com/ollama/ollama/releases/download/v0.40.25/OllamaSetup.exe'
$OllamaHash = '60604424688d1f4faf091db6fc83b7c995124f2f5880ef49385108cd8fad2489'

$Source = $PSScriptRoot
$Root = Join-Path $env:LOCALAPPDATA 'Programs\TenderReader'
$App = Join-Path $Root 'app'
$Data = Join-Path $env:LOCALAPPDATA 'TenderReader'
$Exe = Join-Path $App '.venv\Scripts\tender-reader.exe'
$Notes = Join-Path $Root 'installed.json'  # what this script added, for uninstall.ps1
$Temp = Join-Path ([IO.Path]::GetTempPath()) ('TenderReader-' + [guid]::NewGuid().ToString('N'))

function Write-Step($Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }

function Get-Verified($Url, $Hash, $Name) {
    $target = Join-Path $Temp $Name
    Write-Host "Downloading $Name ..."
    Invoke-WebRequest -Uri $Url -OutFile $target -UseBasicParsing
    if ((Get-FileHash -Path $target -Algorithm SHA256).Hash -ne $Hash) {
        throw "$Name is not the expected file. The download was changed or cut off on the way. Nothing from it was run."
    }
    return $target
}

function Invoke-Program($File, [string[]]$Arguments, $Problem) {
    & $File @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$Problem (exit code $LASTEXITCODE)" }
}

function Find-First([string[]]$Paths) {
    foreach ($path in $Paths) { if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) { return $path } }
    return $null
}

function Find-Program($Name) {
    $found = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Path }
    return $null
}

function Use-CompanyNetwork {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $env:UV_SYSTEM_CERTS = '1'  # trust the company's own certificate, as Windows does
    $proxy = [Net.WebRequest]::DefaultWebProxy
    if ($proxy) {
        $proxy.Credentials = [Net.CredentialCache]::DefaultNetworkCredentials
        $site = [Uri]'https://pypi.org/'
        $address = $proxy.GetProxy($site)
        # uv does not read the Windows proxy settings.
        if (-not $env:HTTPS_PROXY -and $address -and $address.AbsoluteUri -ne $site.AbsoluteUri) {
            $env:HTTPS_PROXY = $address.AbsoluteUri
        }
    }
}

function Test-Computer {
    if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
        throw 'Tender Reader needs a 64-bit Intel or AMD computer.'
    }
    foreach ($name in 'pyproject.toml', 'uv.lock', 'src', 'connector') {
        if (-not (Test-Path (Join-Path $Source $name))) {
            throw "$name is missing next to install.ps1. If you downloaded a zip file, extract all of it first."
        }
    }
    $free = (Get-Item $env:LOCALAPPDATA).PSDrive.Free
    if ($free -and $free -lt 6GB) { throw ('Not enough disk space: {0:N1} GB free, 6 GB needed.' -f ($free / 1GB)) }
    if ($env:LOCALAPPDATA -match '[^\x00-\x7F]') {
        Write-Warning 'Your Windows user folder has letters that are not English. Tesseract may not work with it. The check at the end will tell.'
    }
}

function Stop-App {
    if (-not (Test-Path $App)) { return }
    if (Test-Path $Exe) { & $Exe stop | Out-Host }
    # Windows does not replace files that are in use. Only this app's own programs are looked at.
    $own = { Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($App + [IO.Path]::DirectorySeparatorChar, 'OrdinalIgnoreCase') } }
    for ($i = 0; $i -lt 30 -and (& $own); $i++) { Start-Sleep -Seconds 1 }
    & $own | Stop-Process -Force
}

function Add-ToPath($Folder) {
    # Straight from the registry: the usual .NET call would replace entries such as
    # %USERPROFILE%\... in the user's PATH with fixed text.
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    try {
        $path = [string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        if (($path -split ';') -contains $Folder) { return }
        $new = (@($path.TrimEnd(';'), $Folder) | Where-Object { $_ }) -join ';'
        $key.SetValue('Path', $new, [Microsoft.Win32.RegistryValueKind]::ExpandString)
    } finally { $key.Close() }
    # Setting any variable tells Windows to pass the new PATH to programs started from now on.
    [Environment]::SetEnvironmentVariable('TenderReaderSetup', 'x', 'User')
    [Environment]::SetEnvironmentVariable('TenderReaderSetup', $null, 'User')
}

function Install-Uv {
    $uv = Find-First @((Find-Program 'uv'), (Join-Path $env:USERPROFILE '.local\bin\uv.exe'))
    if ($uv) {
        $version = [version]((& $uv --version) -replace '^uv (\d+\.\d+\.\d+).*$', '$1')
        if ($version -ge [version]'0.11.0') { Write-Host "uv $version is already installed."; return $uv }
    }
    $zip = Get-Verified $UvUrl $UvHash 'uv.zip'
    # The usual place for uv. Claude Desktop starts the connector with it.
    $bin = Join-Path $env:USERPROFILE '.local\bin'
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    Expand-Archive -Path $zip -DestinationPath (Join-Path $Temp 'uv') -Force
    Get-ChildItem (Join-Path $Temp 'uv') -Recurse -Filter 'uv*.exe' | Copy-Item -Destination $bin -Force
    Add-ToPath $bin
    $script:Added.uv = $true
    return (Join-Path $bin 'uv.exe')
}

function Install-App($Uv) {
    New-Item -ItemType Directory -Force -Path $App | Out-Null
    foreach ($name in 'src', 'scripts', 'connector', 'dist') {
        # Only code is replaced. The two .venv folders stay, which makes an update quick.
        $old = Join-Path $App $name
        if (Test-Path $old) { Get-ChildItem $old -Force | Where-Object { $_.Name -ne '.venv' } | Remove-Item -Recurse -Force }
        New-Item -ItemType Directory -Force -Path $old | Out-Null
        $new = Join-Path $Source $name
        if (Test-Path $new) {
            Get-ChildItem $new -Force | Where-Object { $_.Name -notin '.venv', '__pycache__' } | Copy-Item -Destination $old -Recurse -Force
        }
    }
    foreach ($name in 'pyproject.toml', 'uv.lock', 'README.md', 'LICENSE') { Copy-Item (Join-Path $Source $name) $App -Force }
    Copy-Item (Join-Path $Source 'uninstall.ps1') $Root -Force
    # uv brings its own Python 3.12, so nothing depends on one the user may remove.
    $common = @('sync', '--frozen', '--no-dev', '--managed-python')
    Invoke-Program $Uv ($common + @('--no-editable', '--reinstall-package', 'tender-reader', '--directory', $App)) 'The Python packages could not be installed'
    Invoke-Program $Uv ($common + @('--directory', (Join-Path $App 'connector'))) 'The connector could not be installed'
}

function Install-Tesseract {
    $found = Find-First @(
        (Join-Path $Data 'tesseract\tesseract.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Tesseract-OCR\tesseract.exe'),
        $(if ($env:ProgramFiles) { Join-Path $env:ProgramFiles 'Tesseract-OCR\tesseract.exe' }),
        (Find-Program 'tesseract'))
    # Never run its installer over an existing one: silently, it would remove that one first.
    if ($found) { Write-Host "Tesseract is already installed: $found"; return }
    $setup = Get-Verified $TesseractUrl $TesseractHash 'tesseract-setup.exe'
    $target = Join-Path $Data 'tesseract'
    $layer = $env:__COMPAT_LAYER
    try {
        $env:__COMPAT_LAYER = 'RunAsInvoker'  # do not ask for administrator rights
        # /D must come last and without quotes, even with spaces in it.
        $run = Start-Process -FilePath $setup -ArgumentList "/S /CurrentUser /D=$target" -Wait -PassThru
    } finally { $env:__COMPAT_LAYER = $layer }
    if ($run.ExitCode -ne 0 -or -not (Test-Path (Join-Path $target 'tesseract.exe'))) {
        throw "Tesseract could not be installed (exit code $($run.ExitCode)). Your company may block it. Ask IT for Tesseract 5, then run this again."
    }
    $script:Added.tesseract = $true
}

function Install-Shortcut {
    # The link is made in ASCII only and then moved, because the old Windows tool that
    # makes links fails on user names in Arabic. cmd fills in the real folder.
    $shell = New-Object -ComObject WScript.Shell
    $draft = Join-Path $env:PUBLIC ('tr-' + [guid]::NewGuid().ToString('N') + '.lnk')
    $link = $shell.CreateShortcut($draft)
    $link.TargetPath = Join-Path $env:SystemRoot 'System32\cmd.exe'
    $link.Arguments = '/c start "" "%LOCALAPPDATA%\Programs\TenderReader\app\.venv\Scripts\tender-reader-window.exe"'
    $link.IconLocation = '%LOCALAPPDATA%\Programs\TenderReader\app\src\tender_reader\icon.ico,0'
    $link.Description = 'Prepares tenders and answers Claude'
    $link.WindowStyle = 7  # minimised
    $link.Save()
    Move-Item -LiteralPath $draft -Destination (Join-Path ([Environment]::GetFolderPath('Programs')) 'Tender Reader.lnk') -Force
}

function Install-Ollama {
    $memory = (Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory
    # Windows reports a little less than what is built in.
    $model = if ($memory -lt 9GB) { 'qwen3.5:2b' } else { 'qwen3.5:4b' }
    $found = Find-First @((Find-Program 'ollama'), (Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'))
    if (-not $Ollama) {
        if ($NoOllama) { return }
        $size = if ($found) { 'The model is a download of 2 to 3.5 GB.' } else { 'Ollama and its model are a download of about 4 to 5.5 GB.' }
        Write-Host 'Optional: a small AI model on this laptop can write a first summary card for each tender.'
        Write-Host "Everything else works without it. $size"
        if ((Read-Host 'Install it? [y/N]') -notmatch '^\s*(y|yes)\s*$') { return }
    }
    try {
        if (-not $found) {
            $setup = Get-Verified $OllamaUrl $OllamaHash 'OllamaSetup.exe'
            $run = Start-Process -FilePath $setup -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru
            if ($run.ExitCode -ne 0) { throw "its installer stopped with exit code $($run.ExitCode)" }
            $found = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
            $script:Added.ollama = $true
        }
        Invoke-Program $found @('pull', $model) "the model $model could not be downloaded"
        Invoke-Program $Exe @('card-model', $model) 'the setting could not be saved'
    } catch {
        Write-Warning "Ollama is not ready: $($_.Exception.Message). Tender Reader works without it. Run install.ps1 -Ollama to try again."
    }
}

function Save-Note {
    New-Item -ItemType Directory -Force -Path $Root | Out-Null
    ConvertTo-Json $script:Added | Set-Content -Path $Notes -Encoding ASCII
}

$script:Added = @{ uv = $false; tesseract = $false; ollama = $false; login = $false }
if (Test-Path $Notes) {
    $before = Get-Content $Notes -Raw | ConvertFrom-Json
    foreach ($name in 'uv', 'tesseract', 'ollama', 'login') {
        $script:Added[$name] = ($before.PSObject.Properties.Name -contains $name) -and [bool]$before.$name
    }
}
try {
    Write-Step 'Checking this computer'
    Test-Computer
    Use-CompanyNetwork
    New-Item -ItemType Directory -Force -Path $Temp, $Data | Out-Null
    Stop-App
    Write-Step 'uv, which installs the Python parts'
    $uv = Install-Uv
    Save-Note
    Write-Step 'Tender Reader (the first time takes some minutes)'
    Install-App $uv
    Write-Step 'Tesseract, which reads scanned pages'
    Install-Tesseract
    Save-Note
    Write-Step 'Models, about 1.3 GB the first time'
    Invoke-Program $Exe @('download-models') 'The models could not be downloaded'
    Invoke-Program (Join-Path $App '.venv\Scripts\python.exe') @((Join-Path $App 'scripts\pack_connector.py')) 'The Claude Desktop extension could not be made'
    Install-Shortcut
    if (-not $script:Added.login) {
        # Only the first time. After that the choice in the window counts.
        Invoke-Program $Exe @('start-at-login', 'on') 'Starting with Windows could not be set'
        $script:Added.login = $true
    }
    Write-Step 'Ollama, optional'
    Install-Ollama
    Save-Note
    Write-Step 'Trying it out'
    & $Exe check
    $works = $LASTEXITCODE -eq 0

    $connector = Join-Path $App 'connector'
    Write-Host ''
    if ($works) { Write-Host 'Tender Reader is installed.' -ForegroundColor Green }
    else { Write-Warning 'Tender Reader is installed, but a check above failed. Fix that first, then run install.ps1 again.' }
    Write-Host ''
    Write-Host '1. Open "Tender Reader" from the Start menu. It stays next to the clock when you close the window,'
    Write-Host '   and it starts with Windows. You can switch that off at the bottom of the window.'
    Write-Host '2. Put each tender in its own folder, inside the Tenders folder on your Desktop.'
    Write-Host '3. Claude Desktop: close it fully, start it again, then open this file with it:'
    Write-Host "     $(Join-Path $App 'dist\tender-reader.mcpb')"
    Write-Host '   Claude Code: run this once:'
    Write-Host "     claude mcp add --scope user tender-reader -- `"$uv`" run --directory `"$connector`" --frozen server.py"
    Write-Host ''
    Write-Host "User guide, in English and Arabic: $(Join-Path $App 'src\tender_reader\guide.pdf')"
    Write-Host "To remove it: powershell -ExecutionPolicy Bypass -File `"$(Join-Path $Root 'uninstall.ps1')`""
    if (-not $works) { exit 1 }
} catch {
    Write-Host ''
    Write-Host "Not installed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'It is safe to run install.ps1 again. It goes on from where it stopped.'
    exit 1
} finally {
    if (Test-Path $Temp) { Remove-Item $Temp -Recurse -Force -ErrorAction SilentlyContinue }
}

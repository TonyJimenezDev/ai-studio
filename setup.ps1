# AI Studio installer. Double-click setup.bat, which runs this. Everything is installed inside this folder:
# a private Python (no Python needs to be installed on the PC), the packages, ffmpeg and the voice models.
# Chat models go into Ollama's own model folder (setup never changes where Ollama keeps them).
# Safe to run again: finished steps are skipped, a broken .venv is rebuilt.
#
#   setup.bat               normal install (asks before installing Ollama, offers a desktop shortcut)
#   setup.bat -Unattended   no questions, no shortcut, never installs Ollama (used by the tests)
#   setup.bat -SkipTest     skip the final voice test (it needs the graphics card)
param([switch]$Unattended, [switch]$SkipTest)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is very slow with its progress bar on
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.IO.Compression.FileSystem

$Root = $PSScriptRoot
Set-Location -LiteralPath $Root

# --- pinned downloads (checked before use) ---------------------------------------------------------------------
# Python: the official python.org build, published by the Python Software Foundation as the NuGet package "python".
# SHA-512 = nuget.org's catalog packageHash for python 3.10.11.
$PY_VERSION = '3.10.11'
$PY_URL     = "https://api.nuget.org/v3-flatcontainer/python/$PY_VERSION/python.$PY_VERSION.nupkg"
$PY_SHA512  = '23A600C0BB647698802DA679200FF44C08F4D82B939E109933681A59F9F5DD30D2CAF3EE09118A97598019B6E4D07BD79FFDEA2139405A379BC0AB259178F950'
# ffmpeg 9.1 "essentials" by gyan.dev (GPL v3), for the Football page. SHA-256 = the digest GitHub lists for the asset.
$FF_URL     = 'https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip'
$FF_SHA256  = 'B9BBBB3ACECE000CBEEC994F856649354E52C773807841E78908374B24D658FD'
$TORCH      = @('torch==2.11.0+cu128', 'torchaudio==2.11.0+cu128')
$TORCH_INDEX = 'https://download.pytorch.org/whl/cu128'
$VOICE_MODELS = @('1.7B-Base', '1.7B-VoiceDesign', '0.6B-Base')
$CHAT_MODELS  = @('qwen3:14b', 'qwen3:8b', 'nomic-embed-text')
# Ollama's installer changes with every release, so it is checked by its code signature (Ollama Inc.) instead.
$OLLAMA_SETUP_URL = 'https://ollama.com/download/OllamaSetup.exe'

$Venv        = Join-Path $Root '.venv\Scripts\python.exe'
$PrivatePy   = Join-Path $Root 'runtime\python\python.exe'
$Constraints = Join-Path $Root 'constraints.txt'
$Downloads   = Join-Path $Root 'cache\downloads'
$Tmp         = Join-Path $Root 'cache\tmp'
$OllamaDir   = Join-Path $env:LOCALAPPDATA 'Programs\Ollama'
$Steps       = 8

# --- helpers ---------------------------------------------------------------------------------------------------
function Step([int]$n, [string]$text) { Write-Host ''; Write-Host "[$n/$Steps] $text" -ForegroundColor Cyan }
function Say([string]$text) { Write-Host "    $text" }
function Warn([string]$text) { Write-Host "    $text" -ForegroundColor Yellow }

function Ask([string]$question, [bool]$default = $true) {
    if ($Unattended) { return $default }
    $hint = if ($default) { '[Y/n]' } else { '[y/N]' }
    $a = Read-Host "    $question $hint"
    if ([string]::IsNullOrWhiteSpace($a)) { return $default }
    return $a.Trim().ToLower().StartsWith('y')
}

function Join-Args([string[]]$list) {
    ($list | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }) -join ' '
}

# Runs a program in this window (so pip's progress bars show) and stops setup if it fails.
function Run([string]$exe, [string[]]$argv, [string]$what) {
    $p = Start-Process -FilePath $exe -ArgumentList (Join-Args $argv) -NoNewWindow -PassThru
    $null = $p.Handle          # keeps the exit code readable after the process ends
    $p.WaitForExit()
    if ($p.ExitCode -ne 0) { throw "$what failed (exit code $($p.ExitCode))." }
}

# True if the program runs and exits with 0 (all output hidden).
function Test-Runs([string]$exe, [string[]]$argv) {
    if (-not (Test-Path -LiteralPath $exe)) { return $false }
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & $exe @argv *> $null; return ($LASTEXITCODE -eq 0) } catch { return $false } finally { $ErrorActionPreference = $old }
}

# Downloads into cache\downloads. With a hash: reuses a good earlier download and refuses a file that doesn't match.
function Get-Download([string]$url, [string]$name, [string]$algo, [string]$hash) {
    New-Item -ItemType Directory -Force -Path $Downloads | Out-Null
    $dest = Join-Path $Downloads $name
    if ((Test-Path -LiteralPath $dest) -and $hash -and (Get-FileHash -LiteralPath $dest -Algorithm $algo).Hash -eq $hash) {
        return $dest
    }
    Remove-Item -LiteralPath $dest, "$dest.part" -Force -ErrorAction SilentlyContinue
    Say "downloading $url"
    $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
    if (Test-Path -LiteralPath $curl) {
        Run $curl @('-L', '--fail', '--retry', '3', '--progress-bar', '-o', "$dest.part", $url) "Downloading $name"
    } else {
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile "$dest.part"
    }
    if ($hash -and (Get-FileHash -LiteralPath "$dest.part" -Algorithm $algo).Hash -ne $hash) {
        Remove-Item -LiteralPath "$dest.part" -Force
        throw "The download of $name is damaged or not the expected file (checksum mismatch). Run setup.bat again."
    }
    Move-Item -LiteralPath "$dest.part" -Destination $dest -Force
    return $dest
}

function Expand-Fresh([string]$zip, [string]$dest) {
    if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $dest)
}

function Find-Ollama {
    $exe = Join-Path $OllamaDir 'ollama.exe'
    if (Test-Path -LiteralPath $exe) { return $exe }
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Test-OllamaUp {
    try { Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -TimeoutSec 3 | Out-Null; return $true } catch { return $false }
}

# Starts Ollama like start.bat does: its tray app, with Windows' normal temp folder (not AI Studio's).
function Start-Ollama([string]$cli) {
    $savedTemp = $env:TEMP; $savedTmp = $env:TMP
    if ($env:AIS_SYS_TEMP) { $env:TEMP = $env:AIS_SYS_TEMP; $env:TMP = $env:AIS_SYS_TMP }
    try {
        $app = Join-Path $OllamaDir 'ollama app.exe'
        if (Test-Path -LiteralPath $app) { Start-Process -FilePath $app }
        else { Start-Process -FilePath $cli -ArgumentList 'serve' -WindowStyle Minimized }
    } finally { $env:TEMP = $savedTemp; $env:TMP = $savedTmp }
    for ($i = 0; $i -lt 40; $i++) { if (Test-OllamaUp) { return $true }; Start-Sleep -Seconds 1 }
    return $false
}

# --- the install -----------------------------------------------------------------------------------------------
New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
try { Start-Transcript -Path (Join-Path $Root 'cache\setup_log.txt') | Out-Null } catch { }

Write-Host '=============================================================='
Write-Host "  AI Studio setup  -  installs into: $Root"
Write-Host '  Downloads about 30 GB: Python, packages, voice models and chat models.'
Write-Host '  Safe to run again: finished steps are skipped.'
Write-Host '=============================================================='

$exitCode = 0
try {
    # Files from a downloaded zip carry Windows' "came from the internet" mark, which makes every start ask first.
    Get-ChildItem -LiteralPath $Root -File | Where-Object { $_.Extension -in '.bat', '.ps1' } |
        Unblock-File -ErrorAction SilentlyContinue

    Step 1 'Checking this PC'
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'AI Studio needs 64-bit Windows 10 or 11.' }
    if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
        throw ('No NVIDIA graphics driver found. AI Studio needs an NVIDIA graphics card (12 GB recommended) ' +
               'with a recent driver: https://www.nvidia.com/Download/index.aspx')
    }
    $gpu = @(& nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits)[0]
    if (-not $gpu -or $LASTEXITCODE -ne 0) { throw 'nvidia-smi could not read the graphics card. Update or reinstall the NVIDIA driver.' }
    $gpuName, $gpuMiB = $gpu -split ',\s*'
    Say ("graphics card: {0} ({1:N0} GB)" -f $gpuName, ([double]$gpuMiB / 1024))
    if ([double]$gpuMiB -lt 11000) {
        Warn 'Less than 12 GB of graphics memory: AI Studio is tested on 12 GB. Fast voice mode needs the least.'
    }
    $freeGB = $null
    try { $freeGB = [math]::Floor((Get-PSDrive -Name (Get-Item -LiteralPath $Root).PSDrive.Name).Free / 1GB) } catch { }
    if ($null -ne $freeGB) {
        Say "free disk space here: $freeGB GB"
        if ($freeGB -lt 30 -and -not (Test-Path -LiteralPath $Venv)) {
            Warn 'A new install needs about 30 GB (an SSD makes loading models much faster).'
            if (-not (Ask 'Continue anyway?' $false)) { throw 'Not enough free space. Free some up or move this folder, then run setup.bat again.' }
        }
    }

    Step 2 'Python (a private copy inside this folder; nothing is installed on the PC)'
    if (Test-Runs $Venv @('-c', 'import sys')) {
        Say 'the Python environment (.venv) is already there'
    } else {
        if (Test-Runs $PrivatePy @('-c', 'import venv, ensurepip')) {
            Say "Python $PY_VERSION is already there (runtime\python)"
        } else {
            $pkg = Get-Download $PY_URL "python.$PY_VERSION.nupkg" 'SHA512' $PY_SHA512
            $unpacked = Join-Path $Tmp 'python_package'
            Expand-Fresh $pkg $unpacked
            New-Item -ItemType Directory -Force -Path (Join-Path $Root 'runtime') | Out-Null
            $target = Join-Path $Root 'runtime\python'
            if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
            Move-Item -LiteralPath (Join-Path $unpacked 'tools') -Destination $target
            Remove-Item -LiteralPath $unpacked -Recurse -Force
            if (-not (Test-Runs $PrivatePy @('-c', 'import venv, ensurepip'))) { throw "The downloaded Python doesn't start." }
            Say "Python $PY_VERSION ready (runtime\python)"
        }
        if (Test-Path -LiteralPath (Join-Path $Root '.venv')) {
            Warn ".venv doesn't work any more (its Python was moved or removed): making a new one."
            Remove-Item -LiteralPath (Join-Path $Root '.venv') -Recurse -Force
        }
        Run $PrivatePy @('-m', 'venv', (Join-Path $Root '.venv')) 'Making the Python environment'
    }
    Run $Venv @('-m', 'pip', 'install', '--upgrade', 'pip') 'Updating pip'

    Step 3 'PyTorch with CUDA (about 3 GB)'
    # pinned +cu128 builds exist only on PyTorch's index; their other requirements come from PyPI
    Run $Venv (@('-m', 'pip', 'install') + $TORCH + @('--index-url', $TORCH_INDEX, '--extra-index-url',
        'https://pypi.org/simple', '-c', $Constraints)) 'Installing PyTorch'

    Step 4 "AI Studio's packages"
    Run $Venv @('-m', 'pip', 'install', '-r', (Join-Path $Root 'requirements.txt'), '-c', $Constraints) 'Installing the packages'
    Run $Venv @('-c', "import torch,sys; ok=torch.cuda.is_available(); print('    torch', torch.__version__, '- GPU OK' if ok else '- GPU NOT AVAILABLE'); sys.exit(0 if ok else 1)") `
        'The graphics card check (PyTorch cannot use the GPU; update the NVIDIA driver)'

    Step 5 'ffmpeg (video tools for the Football page)'
    $ffmpeg = Join-Path $Root 'tools\ffmpeg\bin\ffmpeg.exe'
    if ((Test-Runs $ffmpeg @('-version')) -and (Test-Path -LiteralPath (Join-Path $Root 'tools\ffmpeg\bin\ffprobe.exe'))) {
        Say 'already there (tools\ffmpeg)'
    } else {
        $zip = Get-Download $FF_URL 'ffmpeg-9.1-essentials_build.zip' 'SHA256' $FF_SHA256
        $unpacked = Join-Path $Tmp 'ffmpeg_package'
        Expand-Fresh $zip $unpacked
        $inner = Get-ChildItem -LiteralPath $unpacked -Directory | Select-Object -First 1
        New-Item -ItemType Directory -Force -Path (Join-Path $Root 'tools') | Out-Null
        $target = Join-Path $Root 'tools\ffmpeg'
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
        Move-Item -LiteralPath $inner.FullName -Destination $target
        Remove-Item -LiteralPath $unpacked -Recurse -Force
        if (-not (Test-Runs $ffmpeg @('-version'))) { throw "ffmpeg doesn't start after unpacking." }
        Say 'ffmpeg 9.1 ready (tools\ffmpeg)'
    }

    Step 6 'Voice models (Qwen3-TTS, about 9 GB) into models\tts'
    foreach ($m in $VOICE_MODELS) {
        $dir = "models\tts\Qwen3-TTS-12Hz-$m"
        if (Test-Path -LiteralPath (Join-Path $Root "$dir\model.safetensors")) { Say "Qwen3-TTS-12Hz-$m already downloaded"; continue }
        Say "Qwen3-TTS-12Hz-$m"
        Run $Venv @('-c', 'import sys; from huggingface_hub import snapshot_download; snapshot_download(sys.argv[1], local_dir=sys.argv[2])',
            "Qwen/Qwen3-TTS-12Hz-$m", $dir) "Downloading Qwen3-TTS-12Hz-$m"
    }

    Step 7 'Chat models (Ollama)'
    $ollama = Find-Ollama
    if (-not $ollama -and -not (Test-OllamaUp)) {
        Warn 'Ollama (the program that runs the chat models) is not installed. Voices work without it; chat needs it.'
        if (-not $Unattended -and (Ask 'Download and install Ollama now from ollama.com (about 1 GB)?')) {
            $exe = Get-Download $OLLAMA_SETUP_URL 'OllamaSetup.exe' '' ''
            $sig = Get-AuthenticodeSignature -LiteralPath $exe
            if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch '(^|,\s*)O=Ollama Inc\.') {
                Remove-Item -LiteralPath $exe -Force
                throw 'The Ollama installer is not signed by Ollama Inc., so it was not run. Install Ollama from https://ollama.com/download yourself.'
            }
            Say 'signed by Ollama Inc. - starting the Ollama installer: follow its window'
            $p = Start-Process -FilePath $exe -PassThru
            $null = $p.Handle
            $p.WaitForExit()
            $ollama = Find-Ollama
            if (-not $ollama) { Warn 'Ollama is still not installed. Chat will not work until it is: https://ollama.com/download' }
        } else {
            Say 'skipped. Install it later from https://ollama.com/download and run setup.bat again for the chat models.'
        }
    }
    if ($ollama) {
        # Ollama's tray app finds its server through PATH. Right after installing Ollama, this window's PATH is
        # still the old one (no Ollama), so the server would never start - also for start.bat opened at the end.
        $ollamaDir = Split-Path -Parent $ollama
        if (-not (($env:PATH -split ';') -contains $ollamaDir)) { $env:PATH = "$ollamaDir;$env:PATH" }
    }
    if ($ollama -or (Test-OllamaUp)) {
        $startedHere = $false; $triedStart = $false
        if (-not (Test-OllamaUp)) {
            Say 'starting Ollama...'
            $triedStart = $true
            $startedHere = Start-Ollama $ollama
            if (-not $startedHere) { Warn 'Ollama did not answer within 40 seconds; chat models were not checked. Run setup.bat again later.' }
        }
        if (Test-OllamaUp) {
            $have = @((Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 10).models | ForEach-Object { $_.name })
            foreach ($m in $CHAT_MODELS) {
                $full = if ($m -match ':') { $m } else { "${m}:latest" }
                if ($have -contains $full) { Say "$m already there"; continue }
                if (-not $ollama) { Warn "Ollama's command line was not found: run  ollama pull $m  yourself."; continue }
                Say "ollama pull $m"
                Run $ollama @('pull', $m) "ollama pull $m"
            }
        }
        if ($triedStart) {
            # close only what setup started (programs inside Ollama's own folder), also when it never answered;
            # start.bat opens it when needed
            Run $Venv @('-m', 'app.ollama_watch', '--close') 'Closing Ollama'
            Say 'Ollama closed again (start.bat opens it when needed)'
        }
    }

    Step 8 'Test'
    if ($SkipTest) {
        Say 'skipped (-SkipTest)'
    } else {
        Run $Venv @((Join-Path $Root 'tests\selftest.py')) 'The voice test'
    }

    if (-not $Unattended) {
        $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'AI Studio.lnk'
        if (-not (Test-Path -LiteralPath $lnk) -and (Ask 'Put an "AI Studio" shortcut on the desktop?')) {
            $shell = New-Object -ComObject WScript.Shell
            $s = $shell.CreateShortcut($lnk)
            $s.TargetPath = Join-Path $Root 'start.bat'
            $s.WorkingDirectory = $Root
            $s.Description = 'Start AI Studio'
            $s.Save()
            Say 'shortcut made'
        }
    }

    Write-Host ''
    Write-Host '==============================================================' -ForegroundColor Green
    Write-Host '  Setup complete!  Start AI Studio with start.bat (or the desktop shortcut).' -ForegroundColor Green
    Write-Host '==============================================================' -ForegroundColor Green
    if (-not $Unattended -and (Ask 'Start AI Studio now?')) {
        Start-Process -FilePath (Join-Path $Root 'start.bat') -WorkingDirectory $Root
    }
} catch {
    $exitCode = 1
    Write-Host ''
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Setup did not finish. Fix the problem above and run setup.bat again: finished steps are skipped.' -ForegroundColor Red
    Write-Host 'A log of this run is in cache\setup_log.txt.'
} finally {
    try { Stop-Transcript | Out-Null } catch { }
}
exit $exitCode

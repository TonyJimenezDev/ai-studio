param([string]$Test = 'api_test.py', [string]$Python = '')
# Starts AI Studio on port 8799 with a scratch copy of the personas and an empty data folder,
# runs a test (default tests\api_test.py) against it, then stops the server. Nothing touches your real data:
# chats, personas, voices, outputs, speech and documents all go to cache\test_scratch.
# UI test: $env:PLAYWRIGHT_BROWSERS_PATH="<root>\cache\ms-playwright"; .\tests\run_api_test.ps1 -Test ui_test.py -Python cache\pw_venv\Scripts\python.exe
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$scratch = Join-Path $root 'cache\test_scratch'
function Stop-TestServers {   # any earlier test server (launcher + real python) still holding the scratch files
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "CONFIG\['port'\]=8799" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
Stop-TestServers
for ($i = 0; (Test-Path $scratch) -and $i -lt 15; $i++) {   # Windows releases file handles a moment after the process ends
    try { Remove-Item $scratch -Recurse -Force -ErrorAction Stop } catch { Start-Sleep 1 }
}
if (Test-Path $scratch) { throw "can't clear $scratch (still in use)" }
New-Item -ItemType Directory -Force "$scratch\data", "$scratch\personas", "$scratch\voices", "$scratch\outputs", "$scratch\speech", "$scratch\documents" | Out-Null
Copy-Item "$root\app\default_personas\*.yaml" "$scratch\personas\"
$env:AI_STUDIO_DATA_DIR = "$scratch\data"; $env:AI_STUDIO_PERSONA_DIR = "$scratch\personas"
$env:AI_STUDIO_VOICES_DIR = "$scratch\voices"; $env:AI_STUDIO_OUTPUTS_DIR = "$scratch\outputs"; $env:AI_STUDIO_SPEECH_DIR = "$scratch\speech"
$env:AI_STUDIO_DOCS_DIR = "$scratch\documents"
$env:HF_HOME = "$root\cache\hf"; $env:TEMP = "$root\cache\tmp"; $env:TMP = $env:TEMP; $env:PYTHONIOENCODING = 'utf-8'
$py = "$root\.venv\Scripts\python.exe"
$code = "import runpy; from app.config import CONFIG; CONFIG['open_browser']=False; CONFIG['port']=8799; CONFIG['comfy_port']=8191; runpy.run_module('app', run_name='__main__')"
$srv = Start-Process $py -ArgumentList '-c', "`"$code`"" -WorkingDirectory $root -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput "$scratch\server.out" -RedirectStandardError "$scratch\server.err"
try {
    $ok = $false
    for ($i = 0; $i -lt 60 -and -not $ok; $i++) { Start-Sleep 1; try { $null = Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8799/ -TimeoutSec 5; $ok = $true } catch {} }
    if (-not $ok) { Get-Content "$scratch\server.err" -Tail 30; throw "server did not start" }
    $runner = if ($Python) { $Python } else { $py }; & $runner "$root\tests\$Test" http://127.0.0.1:8799
} finally {
    $l = Get-NetTCPConnection -LocalPort 8799 -State Listen -ErrorAction SilentlyContinue
    if ($l) { Stop-Process -Id $l.OwningProcess -Force }
    Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue
    Stop-TestServers
    "--- server errors (filtered):"
    Get-Content "$scratch\server.err" -ErrorAction SilentlyContinue | Select-String -Pattern 'Error|Traceback|Exception' | Select-Object -First 15
}

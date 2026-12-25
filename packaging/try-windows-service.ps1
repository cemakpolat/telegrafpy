# Installs the program as a service as described in docs/GETTING_STARTED.md, checks that it
# collects metrics and stops cleanly, and removes it. Changes the system: for test machines only.
param([string]$Program)
$ErrorActionPreference = "Stop"
$folder = "C:\Program Files\TelegrafPy"
$data = "$env:ProgramData\TelegrafPy"
New-Item -ItemType Directory -Force $folder, $data | Out-Null
Copy-Item $Program "$folder\telegrafpy.exe"
Copy-Item packaging\telegrafpy-service.xml $folder
Copy-Item packaging\try.toml "$data\telegrafpy.toml"
Invoke-WebRequest "https://github.com/winsw/winsw/releases/download/v2.12.0/WinSW-x64.exe" -OutFile "$folder\telegrafpy-service.exe"

function Service($command) {
    & "$folder\telegrafpy-service.exe" $command
    if ($LASTEXITCODE) { throw "$command failed: $LASTEXITCODE" }
}
Service install
Service start
Start-Sleep 30
if ((Get-Service telegrafpy).Status -ne "Running") { Get-Content "$data\telegrafpy.log"; throw "not running" }
$metrics = Get-Content "$data\metrics.jsonl" -Raw
Service stopwait  # stop returns before the agent has stopped
$log = Get-Content "$data\telegrafpy.log" -Raw
Service uninstall
Write-Output $log
if ($metrics -notmatch '"cpu') { throw "no cpu metrics" }
if ($metrics -notmatch '"packets_received": 1') { throw "ping got no answer" }
if ($log -notmatch "TelegrafPy V2 stopped") { throw "did not stop cleanly" }

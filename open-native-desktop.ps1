param(
    [ValidateRange(1,3)][int]$Account = 1,
    [ValidateSet('view','start','stop','status')][string]$Action = 'view',
    [switch]$NoBrowser
)
$ErrorActionPreference = 'Stop'
$sshPath = (Get-Command ssh.exe -CommandType Application).Source
$stateDir = Join-Path $PSScriptRoot 'remote-client\native'
New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
$log = Join-Path $stateDir "account-$Account-command.log"
$tunnelLog = Join-Path $stateDir "account-$Account-tunnel.log"
$remote = "/opt/wechat-moments-native/native/manage.sh $Action $Account"
& {
    $ErrorActionPreference = 'Continue'
    & $sshPath -T -o BatchMode=yes -o ConnectTimeout=12 -o ConnectionAttempts=1 wechat-moments $remote 2>> $log
    $script:NativeRemoteExit = $LASTEXITCODE
}
if ($script:NativeRemoteExit -ne 0) {
    throw "Server command failed. See $log"
}
if ($Action -ne 'view') { exit 0 }
$localPort = 17679 + $Account
$remotePort = 6079 + $Account
$pidFile = Join-Path $stateDir "account-$Account-tunnel.pid"
$tunnel = $null
if (Test-Path -LiteralPath $pidFile) {
    $savedId = 0
    if ([int]::TryParse((Get-Content -LiteralPath $pidFile -Raw).Trim(), [ref]$savedId)) {
        $candidate = Get-CimInstance Win32_Process -Filter "ProcessId=$savedId" -ErrorAction SilentlyContinue
        if ($candidate -and $candidate.Name -eq 'ssh.exe' -and
            $candidate.CommandLine.Contains("127.0.0.1:${localPort}:127.0.0.1:$remotePort") -and
            $candidate.CommandLine.Contains('wechat-moments')) {
            $tunnel = Get-Process -Id $savedId -ErrorAction SilentlyContinue
        }
    }
}
if (-not $tunnel) {
    $tunnel = Start-Process -FilePath $sshPath -ArgumentList @(
        '-N','-T','-o','BatchMode=yes','-o','ConnectTimeout=12','-o','ExitOnForwardFailure=yes',
        '-o','ServerAliveInterval=30','-o','ServerAliveCountMax=3',
        '-L',"127.0.0.1:${localPort}:127.0.0.1:$remotePort",'wechat-moments'
    ) -WindowStyle Hidden -RedirectStandardError $tunnelLog -PassThru
    $tunnel.Id | Set-Content -LiteralPath $pidFile
}
$url = "http://127.0.0.1:$localPort/vnc.html?autoconnect=true&resize=scale"
$ready = $false
for ($attempt = 0; $attempt -lt 10; $attempt++) {
    $tunnel.Refresh()
    if ($tunnel.HasExited) { throw "SSH tunnel exited. See $tunnelLog" }
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 2
        if ($response.StatusCode -eq 200 -and $response.Content -match 'noVNC') { $ready = $true; break }
    } catch { Start-Sleep -Milliseconds 500 }
}
if (-not $ready) { throw "Native desktop did not become reachable. See $log" }
if (-not $NoBrowser) { Start-Process $url }
Write-Output "Account $Account desktop: $url"
Write-Output 'Automatic likes are paused while you control this account. Use start-native-likes.cmd to resume account 1.'

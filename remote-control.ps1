$ErrorActionPreference = 'Stop'
$clientDirectory = Join-Path $PSScriptRoot 'remote-client'
$scrcpyDirectory = Join-Path $clientDirectory 'scrcpy-win64-v5.0.1'
$adb = Join-Path $scrcpyDirectory 'adb.exe'
$viewerExecutable = Join-Path $scrcpyDirectory 'scrcpy.exe'
$sshExecutable = Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'
$sshLog = Join-Path $clientDirectory 'ssh-error.log'

if (!(Test-Path -LiteralPath $viewerExecutable)) {
    throw 'Missing scrcpy client in remote-client/scrcpy-win64-v5.0.1.'
}

Set-Content -LiteralPath $sshLog -Value '' -Encoding utf8
function Invoke-ServerCommand([string] $Command) {
    $ErrorActionPreference = 'Continue'
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        Write-Host "Connecting to the server ($attempt/2)..."
        & $sshExecutable -T -o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=15 `
            -o ServerAliveCountMax=2 wechat-moments $Command 2>> $sshLog
        if ($LASTEXITCODE -eq 0) { return }
        if ($attempt -lt 2) { Start-Sleep -Seconds 2 }
    }
    $detail = (Get-Content -LiteralPath $sshLog -Tail 5) -join [Environment]::NewLine
    throw "SSH connection or server command failed. See $sshLog$([Environment]::NewLine)$detail"
}

Invoke-ServerCommand 'systemctl stop wechat-moments.service && docker start wechat-moments-android >/dev/null'

$listener = Get-NetTCPConnection -LocalPort 15555 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    $tunnelProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($listener[0].OwningProcess)"
    if ($tunnelProcess.Name -ne 'ssh.exe' -or
        $tunnelProcess.CommandLine -notlike '*127.0.0.1:15555:127.0.0.1:5555*' -or
        $tunnelProcess.CommandLine -notlike '*wechat-moments*') {
        throw 'Local port 15555 is occupied by another application.'
    }
} else {
    $tunnelProcess = Start-Process -FilePath $sshExecutable -WindowStyle Hidden -PassThru `
        -ArgumentList @('-N', '-T', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes',
                        '-L', '127.0.0.1:15555:127.0.0.1:5555', 'wechat-moments') `
        -RedirectStandardOutput (Join-Path $clientDirectory 'tunnel-output.log') `
        -RedirectStandardError (Join-Path $clientDirectory 'tunnel-error.log')
    $tunnelProcess.Id | Set-Content (Join-Path $clientDirectory 'tunnel.pid')
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        if (Get-NetTCPConnection -LocalPort 15555 -State Listen -ErrorAction SilentlyContinue) { break }
        if ($tunnelProcess.HasExited) { throw 'SSH tunnel failed. See remote-client/tunnel-error.log.' }
        Start-Sleep -Milliseconds 250
    }
    if (!(Get-NetTCPConnection -LocalPort 15555 -State Listen -ErrorAction SilentlyContinue)) {
        throw 'SSH tunnel did not start within 15 seconds. See remote-client/tunnel-error.log.'
    }
}

$deviceReady = $false
for ($attempt = 0; $attempt -lt 10; $attempt++) {
    $deviceState = & {
        $ErrorActionPreference = 'Continue'
        & $adb connect 127.0.0.1:15555 2>> $sshLog | Out-Host
        & $adb -s 127.0.0.1:15555 get-state 2>> $sshLog
    }
    if ($deviceState -eq 'device') {
        $deviceReady = $true
        break
    }
    Start-Sleep -Seconds 1
}
if (!$deviceReady) { throw 'Android is unavailable through the SSH tunnel. See remote-client/ssh-error.log.' }
Invoke-ServerCommand '/opt/wechat-moments/manage.sh open'

$existingViewer = Get-Process -Name scrcpy -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq $viewerExecutable -and $_.MainWindowTitle -eq 'WeChat-Cloud-Android' }
if (!$existingViewer) {
    $viewerProcess = Start-Process -FilePath $viewerExecutable -WindowStyle Hidden -PassThru `
        -ArgumentList @('--serial=127.0.0.1:15555', '--no-audio', '--max-fps=15',
                        '--video-bit-rate=2M', '--window-title=WeChat-Cloud-Android', '--window-height=880') `
        -RedirectStandardOutput (Join-Path $clientDirectory 'viewer-output.log') `
        -RedirectStandardError (Join-Path $clientDirectory 'viewer-error.log')
    $viewerProcess.Id | Set-Content (Join-Path $clientDirectory 'viewer.pid')
}

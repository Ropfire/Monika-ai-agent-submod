# Launch manually after pairing the server and creating a user-private token file.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$TokenFile,
    [string]$GamePath = 'C:\games\Monya 12.18\DDLC.exe',
    [string]$IdentityFile = "$env:USERPROFILE\.ssh\id_antigravity_ed25519",
    [string]$SshTarget = 'floracec@192.168.0.40',
    [ValidateRange(1024, 65535)][int]$LocalPort = 23336,
    [ValidateRange(1024, 65535)][int]$RemotePort = 23334
)
$ErrorActionPreference = 'Stop'
$ssh = "$env:WINDIR\System32\OpenSSH\ssh.exe"
foreach ($file in @($TokenFile, $GamePath, $IdentityFile, $ssh)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw 'A required game, key, token, or OpenSSH file is missing.'
    }
}
$tokenPath = (Resolve-Path -LiteralPath $TokenFile).Path
$game = (Resolve-Path -LiteralPath $GamePath).Path
$key = (Resolve-Path -LiteralPath $IdentityFile).Path
if ($SshTarget -notmatch '^[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+$') {
    throw 'SSH target must be user@host without additional arguments.'
}
$listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $LocalPort)
try { $listener.Start() } finally { $listener.Stop() }
# ExitOnForwardFailure prevents silently reusing another application's listener.
$sshArgs = '-i "{0}" -o BatchMode=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -N -L 127.0.0.1:{1}:127.0.0.1:{2} {3}' -f $key, $LocalPort, $RemotePort, $SshTarget
$tunnel = $null
$names = @('MONIKA_BACKEND_URL', 'MONIKA_TELEMETRY_TOKEN_FILE', 'MONIKA_TELEMETRY_TOKEN', 'MONIKA_TELEMETRY_ALLOW_LAN_HTTP')
$previous = @{}
foreach ($name in $names) { $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
try {
    $tunnel = Start-Process -FilePath $ssh -ArgumentList $sshArgs -PassThru -NoNewWindow
    $ready = $false
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        if ($tunnel.HasExited) { throw 'SSH tunnel exited before becoming ready.' }
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$LocalPort/" -TimeoutSec 2 -MaximumRedirection 0 -Proxy $null
            if ($response.StatusCode -eq 200) { $ready = $true; break }
        } catch { }
        Start-Sleep -Milliseconds 250
    }
    if (-not $ready) { throw 'Backend did not become reachable through the SSH tunnel.' }
    [Environment]::SetEnvironmentVariable('MONIKA_BACKEND_URL', "http://127.0.0.1:$LocalPort", 'Process')
    [Environment]::SetEnvironmentVariable('MONIKA_TELEMETRY_TOKEN_FILE', $tokenPath, 'Process')
    [Environment]::SetEnvironmentVariable('MONIKA_TELEMETRY_TOKEN', $null, 'Process')
    [Environment]::SetEnvironmentVariable('MONIKA_TELEMETRY_ALLOW_LAN_HTTP', $null, 'Process')
    $child = Start-Process -FilePath $game -WorkingDirectory (Split-Path -LiteralPath $game) -PassThru
    # Restore the invoking shell immediately; only the child inherits pairing settings.
    foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process') }
    $child.WaitForExit()
} finally {
    foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process') }
    if ($null -ne $tunnel -and -not $tunnel.HasExited) {
        Stop-Process -Id $tunnel.Id
    }
}

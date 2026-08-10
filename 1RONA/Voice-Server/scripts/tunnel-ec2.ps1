<#
.SYNOPSIS
    EC2 로 역 SSH 터널을 걸고, 끊기면 자동 재접속한다 (Windows용 autossh 대체).

.DESCRIPTION
    Orin 이 외부 네트워크에서 이 노트북의 음성 서버에 붙을 수 있게 하는 터널이다.

        Orin → wss://i15a403.p.ssafy.io:8989/ws/voice-stream
             → EC2 아파치(8989, TLS) → 127.0.0.1:8988 → [이 터널] → 노트북 127.0.0.1:8000

    Windows 에는 autossh 가 없어서 PowerShell 루프로 같은 효과를 낸다.
    Windows 10/11 기본 OpenSSH 만 쓰므로 추가 설치가 없다.

    ⚠ -R 목적지는 반드시 127.0.0.1 이다. localhost 로 쓰면 Windows 가 ::1(IPv6) 로
      먼저 해석하는데 FastAPI 는 IPv4 만 리스닝해서 실패한다. 그런데 **정상처럼 보인다** —
      EC2 에서 8988 은 LISTENING 으로 뜨고 ExitOnForwardFailure 도 안 걸리고 SSH 도 붙어 있다.
      증상은 curl 이 000, 아파치가 502 뿐이다 (2026-08-05 실측, EC2 access_log 로 재현 확인).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\tunnel-ec2.ps1

.EXAMPLE
    # 작업 스케줄러에 등록 (로그온 시 자동 시작)
    powershell -ExecutionPolicy Bypass -File scripts\tunnel-ec2.ps1 -Install
#>
[CmdletBinding()]
param(
    [string]$KeyPath     = "$env:USERPROFILE\.ssh\i15a403t.pem",
    [string]$RemoteUser  = "ubuntu",
    [string]$RemoteHost  = "13.124.158.105",
    [int]   $RemotePort  = 8988,
    [int]   $LocalPort   = 8000,
    [int]   $RetrySec    = 5,
    [string]$LogPath,
    [switch]$Install,
    [switch]$Uninstall
)

$TaskName = "ILONA-S2S-Tunnel"

# $PSScriptRoot 는 param() 기본값 평가 시점에 비어 있다(PS 5.1 에서 -File 로 실행할 때).
# 그대로 두면 로그 경로가 "\..\logs\tunnel.log" 가 되어 기록이 통째로 사라진다.
# 본문에서 $PSCommandPath 로 확실하게 잡는다.
if (-not $LogPath) {
    $scriptDir = Split-Path -Parent $PSCommandPath
    $LogPath = Join-Path (Split-Path -Parent $scriptDir) 'logs\tunnel.log'
}

function Write-Log {
    param([string]$Message)
    $line = "{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Write-Host $line
    try {
        $dir = Split-Path $LogPath -Parent
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
        Add-Content -Path $LogPath -Value $line -Encoding utf8
    } catch { }
}

# ---------------------------------------------------------------- 설치/해제
if ($Install) {
    $me = $MyInvocation.MyCommand.Path
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$me`""
    # 트리거 둘: 로그온 + 5분마다 반복.
    # 반복 트리거는 **루프 프로세스 자체가 죽었을 때** 되살리는 장치다
    # (2026-08-07 에 감시 작업이 STATUS_CONTROL_C_EXIT 로 조용히 종료된 사례가 있었다).
    # 이미 돌고 있으면 MultipleInstances=IgnoreNew 가 중복 실행을 막는다 —
    # 중복이 뜨면 서로 8988 을 뺏어 exit 255 가 반복된다.
    $tLogon  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $tRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date `
        -RepetitionInterval (New-TimeSpan -Minutes 5)
    # ExecutionTimeLimit 기본값이 72시간이라 안 넣으면 스케줄러가 알아서 죽인다.
    $settings = New-ScheduledTaskSettingsSet `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -MultipleInstances IgnoreNew `
        -RestartInterval (New-TimeSpan -Minutes 1) -RestartCount 999 `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($tLogon, $tRepeat) `
        -Settings $settings -Description "ILONA 음성서버 → EC2 역 SSH 터널 (자동 재접속)" -Force | Out-Null
    Write-Log "작업 스케줄러 등록 완료: $TaskName (로그온 + 5분마다 자가복구)"
    Write-Log "지금 바로 시작하려면: Start-ScheduledTask -TaskName $TaskName"
    return
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Log "작업 스케줄러 해제 완료: $TaskName"
    return
}

# ---------------------------------------------------------------- 중복 인스턴스 가드
# 작업 스케줄러의 MultipleInstances=IgnoreNew 만으로는 못 막는다. 작업이 powershell 을
# 띄운 뒤 스케줄러 상태가 Ready 로 돌아가는 순간이 있어서, 5분 반복 트리거가 새 인스턴스를
# 또 띄운다. 그러면 둘이 같은 8988 을 잡으려 다투며 다음이 무한 반복된다:
#
#     Error: remote port forwarding failed for listen port 8988
#     연결 종료 (exit=255) - 5s 뒤 재시도
#
# 2026-08-08 실측: 22:01~22:02 에 13회 연속 실패. 그동안 EC2 는 503 을 냈다.
# 먼저 뜬 인스턴스를 살리고 나중 것이 물러난다 (반대로 하면 둘 다 죽을 수 있다).
$others = @(Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match 'tunnel-ec2' })
if ($others.Count -gt 0) {
    $mine = (Get-CimInstance Win32_Process -Filter "ProcessId = $PID").CreationDate
    $older = @($others | Where-Object { $_.CreationDate -lt $mine })
    if ($older.Count -gt 0) {
        Write-Log "[중단] 이미 실행 중인 인스턴스가 있다 (PID $($older.ProcessId -join ', ')) — 중복 방지로 종료한다."
        exit 0
    }
}

# ---------------------------------------------------------------- 사전 점검
$ssh = (Get-Command ssh -ErrorAction SilentlyContinue).Source
if (-not $ssh) { Write-Log "[중단] ssh.exe 를 찾을 수 없다. Windows OpenSSH 클라이언트를 설치할 것."; exit 1 }
if (-not (Test-Path $KeyPath)) { Write-Log "[중단] 키 파일이 없다: $KeyPath"; exit 1 }

# OpenSSH 는 키 파일이 다른 사용자에게 열려 있으면 UNPROTECTED PRIVATE KEY FILE 로 거부한다.
$acl = (icacls $KeyPath) -join ' '
if ($acl -notmatch [regex]::Escape($env:USERNAME)) {
    Write-Log "[경고] 키 ACL 에 현재 사용자가 없다. 다음을 실행할 것:"
    Write-Log "  icacls `"$KeyPath`" /inheritance:r /grant:r `"$($env:USERNAME):R`""
}

Write-Log "터널 시작 - $RemoteUser@$RemoteHost  -R ${RemotePort}:127.0.0.1:$LocalPort"
Write-Log "  키   : $KeyPath"
Write-Log "  로그 : $LogPath"

# ---------------------------------------------------------------- 재접속 루프
$attempt = 0
while ($true) {
    $attempt++

    # 로컬 서버가 떠 있는지 참고용으로만 기록한다 — 안 떠 있어도 터널은 걸린다
    # (그 경우 EC2 에서 curl 하면 502 가 온다. 터널 문제와 구분하려고 남긴다).
    $up = $false
    try {
        $null = Invoke-WebRequest "http://127.0.0.1:$LocalPort/health" -TimeoutSec 3 -UseBasicParsing
        $up = $true
    } catch { }
    if (-not $up) { Write-Log "[참고] 로컬 :$LocalPort 응답 없음 - 터널은 걸지만 EC2 에선 502 가 보인다" }

    Write-Log "연결 시도 #$attempt"
    & $ssh -N `
        -i $KeyPath `
        -o "ServerAliveInterval=30" `
        -o "ServerAliveCountMax=3" `
        -o "ExitOnForwardFailure=yes" `
        -o "StrictHostKeyChecking=accept-new" `
        -o "BatchMode=yes" `
        -R "${RemotePort}:127.0.0.1:$LocalPort" `
        "$RemoteUser@$RemoteHost"

    $code = $LASTEXITCODE
    Write-Log "연결 종료 (exit=$code) - ${RetrySec}s 뒤 재시도"
    Start-Sleep -Seconds $RetrySec
}

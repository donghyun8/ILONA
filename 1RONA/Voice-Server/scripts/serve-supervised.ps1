<#
.SYNOPSIS
    음성 서버를 감시하며 죽으면 다시 띄운다 (터널 자동화의 짝).

.DESCRIPTION
    터널만 자동화하면 부족하다. 터널이 살아 있어도 서버가 없으면 EC2 에서 502 가 보이고,
    그건 터널 문제처럼 보인다.

    2026-08-06~07 에 서버가 두 번 흔적 없이 사라졌다. 원인은 절전이었고(배터리 상태에서
    4분 유휴 → 모던 스탠바이 → CUDA 프로세스 종료), AC 를 꽂으면 해소된다.
    다만 남는 경로가 하나 더 있다 — **Windows Update 자동 재시작**이다.
    활성 시간이 08~19시라 그 밖에는 재부팅될 수 있고, 그러면 터널은 AtLogOn 으로 살아나지만
    서버는 아무도 안 띄운다.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\serve-supervised.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\serve-supervised.ps1 -Install
#>
[CmdletBinding()]
param(
    [int]   $Port          = 8000,
    [int]   $PollSec       = 15,
    [int]   $StartupGrace  = 240,   # 모델 로드에 약 60초. 여유를 크게 준다
    [int]   $FailThreshold = 3,     # 연속 실패 N회에서만 재시작 (플래핑 방지)
    [string]$LogPath,
    [switch]$Install,
    [switch]$Uninstall
)

$TaskName = "ILONA-Voice-Server"

$scriptDir = Split-Path -Parent $PSCommandPath
$root      = Split-Path -Parent $scriptDir
if (-not $LogPath) { $LogPath = Join-Path $root 'logs\supervisor.log' }
$starter   = Join-Path $scriptDir 'start-server.ps1'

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
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`""

    # 트리거를 둘 둔다.
    #   ① AtLogOn        — 로그인하면 시작
    #   ② 5분마다 반복    — **감시자 자신이 죽었을 때 되살리는 장치**
    #
    # ②가 필요한 이유: 2026-08-07 에 이 작업이 STATUS_CONTROL_C_EXIT(0xC000013A) 로
    # 조용히 종료된 적이 있다. 그러면 서버가 죽어도 아무도 살리지 못한다.
    # "감시자를 감시할 것"이 없다는 게 이 구조의 약점이라, 스케줄러가 주기적으로
    # 다시 띄우게 해서 메운다. 이미 돌고 있으면 MultipleInstances=IgnoreNew 로 무시된다.
    $tLogon  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $tRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date `
        -RepetitionInterval (New-TimeSpan -Minutes 5)

    $settings = New-ScheduledTaskSettingsSet `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -MultipleInstances IgnoreNew `
        -RestartInterval (New-TimeSpan -Minutes 1) -RestartCount 999 `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($tLogon, $tRepeat) `
        -Settings $settings -Description "ILONA 음성 서버 감시/자동 재시작" -Force | Out-Null
    Write-Log "작업 스케줄러 등록 완료: $TaskName (로그온 + 5분마다 자가복구)"
    return
}
if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Log "작업 스케줄러 해제 완료: $TaskName"
    return
}

# ---------------------------------------------------------------- 헬퍼
function Test-ServerHealthy {
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$Port/ready" -TimeoutSec 5 -UseBasicParsing
        return ($r.Content | ConvertFrom-Json).ready -eq $true
    } catch { return $false }
}

function Stop-StaleProcesses {
    # python 을 통째로 죽이면 안 된다 — 다른 작업이 돌고 있을 수 있다.
    # 우리 서버(uvicorn) 와 그 자식(GPT-SoVITS api_v2) 만 명령줄로 골라 죽인다.
    # 남겨두면 VRAM(약 6.2GB/8GB)을 잡고 있어 재기동이 OOM 으로 실패한다.
    $killed = 0
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'uvicorn\s+server\.main|api_v2\.py' } |
        ForEach-Object {
            try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $killed++ } catch { }
        }
    if ($killed) { Write-Log "잔여 서버 프로세스 $killed 개 정리 (VRAM 회수)" }
    Start-Sleep -Seconds 3
}

function Start-Server {
    Stop-StaleProcesses
    Write-Log "서버 기동: $starter"
    Start-Process -FilePath "powershell.exe" `
        -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-File","`"$starter`"" `
        -WindowStyle Hidden
    # 모델 로드가 끝날 때까지 기다린다. 이 구간에서는 실패로 세지 않는다.
    $deadline = (Get-Date).AddSeconds($StartupGrace)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        if (Test-ServerHealthy) {
            Write-Log "기동 완료 (ready:true)"
            return $true
        }
    }
    Write-Log "[경고] ${StartupGrace}초 안에 ready 가 되지 않았다 — 다음 주기에 재시도"
    return $false
}

# ---------------------------------------------------------------- 감시 루프
Write-Log "감시 시작 — 포트 $Port / 주기 ${PollSec}s / 연속 실패 ${FailThreshold}회에서 재시작"
Write-Log "  로그: $LogPath"

if (-not (Test-Path $starter)) { Write-Log "[중단] 기동 스크립트가 없다: $starter"; exit 1 }

$fails = 0
$wasHealthy = $null

while ($true) {
    if (Test-ServerHealthy) {
        if ($wasHealthy -ne $true) { Write-Log "정상 (ready:true)" }
        $wasHealthy = $true
        $fails = 0
    } else {
        $fails++
        $wasHealthy = $false
        Write-Log "응답 없음 ($fails/$FailThreshold)"
        if ($fails -ge $FailThreshold) {
            Write-Log "재시작 트리거"
            [void](Start-Server)
            $fails = 0
        }
    }
    Start-Sleep -Seconds $PollSec
}

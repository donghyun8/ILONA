# 로컬(Windows) 서버 기동 스크립트.
#
# 왜 필요한가 — uvicorn을 직접 띄우면 안 되는 이유 2가지:
#   1. server/config.py는 python-dotenv를 쓰지 않고 os.getenv만 읽는다. .env는
#      Docker compose의 env_file에서만 자동 적용되므로, 로컬에서는 누군가 .env를
#      읽어 환경변수로 주입해줘야 한다. 안 하면 LoRA/bf16/딸 페르소나/child_6849가
#      전부 무시되고 config.py 기본값(베이스 4bit, default.txt, minjae)으로 뜬다.
#   2. ffmpeg는 winget 설치 후 PATH가 기존 셸에 반영되지 않는다. GPT-SoVITS의
#      load_audio()가 ffmpeg CLI를 subprocess로 호출하므로 PATH에 없으면 조용히
#      실패한다(SETUP-LOCAL.md 함정 1).
#
# 사용: powershell -ExecutionPolicy Bypass -File scripts\start-server.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

# --- PATH 갱신 (ffmpeg) ---
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + `
            [System.Environment]::GetEnvironmentVariable("Path", "User")
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    throw "ffmpeg를 PATH에서 찾을 수 없습니다. winget install Gyan.FFmpeg 후 다시 시도하세요."
}

# --- .env 주입 ---
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile -Encoding UTF8) {
        $t = $line.Trim()
        if ($t -eq "" -or $t.StartsWith("#")) { continue }
        $i = $t.IndexOf("=")
        if ($i -lt 1) { continue }
        $name = $t.Substring(0, $i).Trim()
        $value = $t.Substring($i + 1).Trim()
        Set-Item -Path "Env:$name" -Value $value
    }
    Write-Host ".env 적용됨: $envFile" -ForegroundColor Green
} else {
    Write-Host "[경고] .env가 없습니다 — config.py 기본값(베이스 4bit / default.txt / minjae)으로 뜹니다." -ForegroundColor Yellow
}

$env:PYTHONIOENCODING = "utf-8"

# --- 중복 실행 가드 (9880을 쥔 고아 프로세스가 있으면 서버가 이상하게 뜬다) ---
foreach ($port in 8000, 9880) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conn) {
        throw "포트 $port 가 이미 사용 중입니다 (PID $($conn[0].OwningProcess)). 기존 서버를 먼저 종료하세요."
    }
}

Write-Host ""
Write-Host "LLM      : $($env:ILONA_LLM_MODEL_DIR) ($($env:ILONA_LLM_PRECISION))"
Write-Host "페르소나 : $($env:ILONA_LLM_PERSONA_PATH)"
Write-Host "화자     : $($env:ILONA_VOICE_PROFILE_ID)"
Write-Host "모델 로드에 60~90초 걸립니다. /ready 가 200이 될 때까지 기다리세요."
Write-Host ""

Set-Location $root
& "$root\.venv\Scripts\python.exe" -W ignore -m uvicorn server.main:app `
    --host $(if ($env:ILONA_WS_HOST) { $env:ILONA_WS_HOST } else { "0.0.0.0" }) `
    --port $(if ($env:ILONA_WS_PORT) { $env:ILONA_WS_PORT } else { "8000" }) `
    --workers 1

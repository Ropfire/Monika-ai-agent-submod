$ErrorActionPreference = "Stop"

if (-not $env:MONIKA_WHISPER_MODEL) {
    if (Test-Path "E:\ai_models\whisper-large-v3-turbo\model.bin") {
        $env:MONIKA_WHISPER_MODEL = "E:\ai_models\whisper-large-v3-turbo"
    } else {
        $env:MONIKA_WHISPER_MODEL = "Systran/faster-whisper-medium"
    }
}
if (-not $env:MONIKA_WHISPER_DEVICE) { $env:MONIKA_WHISPER_DEVICE = "cuda" }
if (-not $env:MONIKA_WHISPER_COMPUTE) { $env:MONIKA_WHISPER_COMPUTE = "float16" }
if (-not $env:MONIKA_PC_STT_HOST) { $env:MONIKA_PC_STT_HOST = "0.0.0.0" }
if (-not $env:MONIKA_PC_STT_PORT) { $env:MONIKA_PC_STT_PORT = "7870" }

$scriptPath = Join-Path $PSScriptRoot "pc_whisper_stt_server.py"
Write-Host "[Whisper STT PC] Starting $($env:MONIKA_WHISPER_MODEL) on http://$($env:MONIKA_PC_STT_HOST):$($env:MONIKA_PC_STT_PORT) ($($env:MONIKA_WHISPER_DEVICE)/$($env:MONIKA_WHISPER_COMPUTE))..."
& "C:\Users\Negr\miniconda3\python.exe" $scriptPath

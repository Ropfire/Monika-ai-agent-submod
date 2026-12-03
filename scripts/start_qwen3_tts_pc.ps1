$ErrorActionPreference = "Stop"

$env:HF_HOME = "E:\ai_models\tts_bench\hf_cache"
$env:PYTHONPATH = "E:\ai_models\tts_bench\py_libs"
$env:QWEN3_MODEL_DIR = "E:\ai_models\tts_bench\models\qwen3-tts-1.7b-base"
$env:QWEN3_VOICES_DIRS = "E:\ai_models\tts_bench\voices"
$env:QWEN3_DEFAULT_VOICE = "monika"
$env:QWEN3_DEFAULT_LANGUAGE = "Russian"
$env:QWEN3_DTYPE = "bfloat16"
$env:QWEN3_DEVICE = "cuda:0"
$env:QWEN3_HOST = "0.0.0.0"
$env:QWEN3_PORT = "7865"
$env:QWEN3_XVEC_VOICES = "monika,ref_yt_monika_en,azura"

$scriptPath = Join-Path $PSScriptRoot "qwen3_tts_server.py"
Write-Host "[Qwen3-TTS 1.7B PC] Starting on http://0.0.0.0:7865 (RTX 3060, default=monika)..."
& "C:\Users\Negr\miniconda3\python.exe" $scriptPath

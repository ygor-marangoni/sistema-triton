Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$apiPort = 8013
$webPort = 5173

if (!(Test-Path $python)) {
    throw "Ambiente virtual Python não encontrado em $python."
}

Write-Output "Iniciando API FastAPI na porta $apiPort..."
Start-Process -FilePath $python -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port $apiPort --reload" -WorkingDirectory $backend

Write-Output "Iniciando interface React/Vite na porta $webPort..."
Start-Process -FilePath 'cmd.exe' -ArgumentList "/c npm run dev -- --port $webPort" -WorkingDirectory $frontend

Start-Sleep -Seconds 3
Start-Process "http://localhost:$webPort"
Write-Output "Sistema Triton iniciado em http://localhost:$webPort (API: http://127.0.0.1:$apiPort)"

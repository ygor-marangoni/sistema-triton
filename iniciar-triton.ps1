Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$logDir = Join-Path $env:TEMP 'sistema-triton'
$apiPort = 8013
$webPort = 5173

if (!(Test-Path $python)) {
    throw "Ambiente virtual Python não encontrado em $python."
}

function Wait-Port {
    param([int]$Port, [int]$TimeoutSeconds = 15)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $client = New-Object System.Net.Sockets.TcpClient
        try {
            $client.Connect('127.0.0.1', $Port)
            return $true
        } catch {
            Start-Sleep -Milliseconds 300
        } finally {
            $client.Dispose()
        }
    }
    return $false
}

function Stop-PortProcess {
    param([int]$Port)
    $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($conns) {
        $conns | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
            Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 300
    }
}

# 1. Garante que o container PostgreSQL está rodando
$runningPg = docker ps --filter 'name=^triton-postgres$' --format '{{.Names}}' 2>$null
if ($LASTEXITCODE -ne 0) {
    throw 'Docker não está acessível. Inicie o Docker Desktop antes de rodar o Sistema Triton.'
}
if (-not ($runningPg -match 'triton-postgres')) {
    Write-Output 'Iniciando container triton-postgres...'
    docker start triton-postgres | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw 'Não foi possível iniciar o container triton-postgres.'
    }
}

# 2. Encerra instâncias anteriores nas portas do Triton (evita conflito de porta)
Stop-PortProcess -Port $apiPort
Stop-PortProcess -Port $webPort

New-Item -ItemType Directory -Path $logDir -Force | Out-Null

# 3. Inicia backend e frontend ocultos (sem janelas visíveis)
Write-Output "Iniciando API FastAPI (porta $apiPort) e Frontend Vite (porta $webPort) em segundo plano..."
Start-Process -FilePath $python `
    -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port $apiPort --reload" `
    -WorkingDirectory $backend `
    -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir 'api.out.log') `
    -RedirectStandardError (Join-Path $logDir 'api.err.log') | Out-Null

Start-Process -FilePath 'cmd.exe' `
    -ArgumentList "/c npm run dev -- --port $webPort" `
    -WorkingDirectory $frontend `
    -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir 'web.out.log') `
    -RedirectStandardError (Join-Path $logDir 'web.err.log') | Out-Null

$apiReady = Wait-Port -Port $apiPort -TimeoutSeconds 15
$webReady = Wait-Port -Port $webPort -TimeoutSeconds 15

if (-not $apiReady -or -not $webReady) {
    Write-Warning "Um dos serviços demorou para responder (API: $apiReady | Web: $webReady). Verifique os logs em $logDir."
}

Start-Process "http://localhost:$webPort"
Write-Output "Sistema Triton rodando em segundo plano: http://localhost:$webPort (API: http://127.0.0.1:$apiPort)"
Write-Output "Logs: $logDir"
Write-Output 'Para encerrar os servidores, execute: .\parar-triton.ps1'

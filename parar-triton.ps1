Set-StrictMode -Version Latest
$ErrorActionPreference = 'SilentlyContinue'

$ports = @(8013, 5173)
$stoppedAny = $false

foreach ($port in $ports) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conns) {
        $pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($procId in $pids) {
            $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
            if ($proc) {
                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                Write-Output "Encerrado processo $($proc.ProcessName) (PID $procId) na porta $port."
                $stoppedAny = $true
            }
        }
    }
}

if (-not $stoppedAny) {
    Write-Output 'Nenhum servidor do Sistema Triton estava em execução nas portas 8013 ou 5173.'
} else {
    Write-Output 'Sistema Triton encerrado.'
}

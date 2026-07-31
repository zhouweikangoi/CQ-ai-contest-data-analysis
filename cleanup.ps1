# ============================================================
# cleanup.ps1 - Kill stale processes before startup
#
# Terminates any process listening on backend(8000)/frontend(5173)
# ports, plus leftover "python main.py" process trees. uvicorn reload
# mode forks child processes that are NOT killed by simply closing the
# console window, so we must kill the whole process tree (/T).
#
# NOTE: This file is intentionally ASCII-only. Windows PowerShell 5.1
# reads .ps1 as system ANSI (GBK on Chinese Windows) unless a UTF-8 BOM
# is present; non-ASCII chars would break parsing.
# ============================================================

$ports = @(8000, 5173)
$targetPids = @()

# 1) Listeners on the target ports
foreach ($port in $ports) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conns) { $targetPids += $conns.OwningProcess }
}

# 2) Leftover "python main.py" processes (uvicorn reload parent, may not hold a port)
$pyProcs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*main.py*' }
if ($pyProcs) { $targetPids += $pyProcs.ProcessId }

# De-duplicate and drop invalid values (0 / empty)
$uniquePids = $targetPids | Where-Object { $_ -and $_ -ne 0 } | Sort-Object -Unique

if ($uniquePids) {
    foreach ($procId in $uniquePids) {
        # /T kills the entire process tree (including multiprocessing children)
        & taskkill /F /T /PID $procId 2>&1 | Out-Null
    }
    Write-Host "  Cleaned stale PIDs: $($uniquePids -join ', ')" -ForegroundColor Yellow
    Start-Sleep -Seconds 1
} else {
    Write-Host "  No stale processes. Ports are clean." -ForegroundColor Green
}

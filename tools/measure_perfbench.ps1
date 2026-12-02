param([Parameter(Mandatory)][string]$PerfBench, [string]$Lab = '.test-perfbench')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$PerfBench = (Resolve-Path -LiteralPath $PerfBench).Path
$Lab = (Resolve-Path -LiteralPath $Lab).Path
$old = Join-Path $Lab 'bin\workload-v1.exe'
$new = Join-Path $Lab 'bin\workload-v2.exe'
foreach ($count in 1000,10000) {
    $runs = if ($count -eq 1000) { 10 } else { 2 }
    $corpus = (Resolve-Path -LiteralPath ".bench-data\$count").Path
    $state = Join-Path $Lab "workload-$count"
    if (Test-Path -LiteralPath $state) { throw 'Use a fresh workload state directory' }
    New-Item -ItemType Directory -Path $state | Out-Null
    foreach ($phase in 'first','warm') {
        if ($phase -eq 'warm') {
            $seed = Get-ChildItem -LiteralPath $state -Filter 'first-*.db' | Select-Object -First 1
            if (-not $seed) { throw 'No verified first scan cache' }
            Copy-Item -LiteralPath $seed.FullName -Destination (Join-Path $state 'warm.db')
        }
        & $PerfBench compare $old $new --mode exit --runs $runs --warmup 1 --duration 120 --sample-ms 100 --cooldown-ms 250 --allow-terminate --old-arg $phase --old-arg $corpus --old-arg $state --new-arg $phase --new-arg $corpus --new-arg $state --output "reports\perfbench_raw_${count}_${phase}"
        if ($LASTEXITCODE -ne 0) { throw "PerfBench $count $phase failed with exit code $LASTEXITCODE" }
    }
}

$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
Set-Location -LiteralPath $workspace
$manifest = Get-Content -LiteralPath 'reports\original_integrity.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$protected = $manifest | ForEach-Object { ($_.path -split '[\\/]')[0] } | Sort-Object -Unique
$names = @('.bench-data','.bench-micro','.bench-staged','.bench-profile','.pytest_cache',
    '.test-exe','.test-gui-bench','.test-perfbench','.test-pytest','.test-pytest-2',
    '.test-pytest-3','.test-pytest-4','.test-pytest-5','.test-pytest-6','.test-pytest-7',
    '.test-pytest-com','.test-pytest-final','.test-pytest-release','.test-pytest-resume',
    '.test-recycle','.test-smoke','.test-smoke-2','.test-smoke-final',
    'build-v1-benchmark','build-v2','__pycache__')

foreach ($name in $names) {
    if ($name -in $protected) { throw "Protected original path: $name" }
    $expected = Join-Path $workspace $name
    if (-not (Test-Path -LiteralPath $expected)) { continue }
    $target = (Resolve-Path -LiteralPath $expected).Path
    $item = Get-Item -LiteralPath $target -Force
    if ($target -ne $expected -or $item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Unexpected path or reparse point: $name"
    }
    if ($item.PSIsContainer) {
        # Reject nested directory junctions without following them.
        $pending = [System.Collections.Generic.Stack[string]]::new()
        $pending.Push($target)
        while ($pending.Count -gt 0) {
            Get-ChildItem -LiteralPath ($pending.Pop()) -Force -Directory | ForEach-Object {
                if ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                    throw "Unexpected nested reparse point in $name"
                }
                $pending.Push($_.FullName)
            }
        }
        Remove-Item -LiteralPath $target -Recurse -Force
    } else {
        Remove-Item -LiteralPath $target -Force
    }
    Write-Output "Removed generated output: $name"
}

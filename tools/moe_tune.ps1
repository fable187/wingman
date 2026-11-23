# Try different splits of the 30B model's expert weights between GPU and system RAM; report speed.
param([double[]]$Ratios = @(0.4, 0.6))
$cfgDir = "$env:USERPROFILE\.lmstudio\.internal\user-concrete-model-default-config\lmstudio-community\Qwen3-VL-30B-A3B-Instruct-GGUF"
New-Item -ItemType Directory -Force $cfgDir | Out-Null
$cfg = Join-Path $cfgDir "Qwen3-VL-30B-A3B-Instruct-Q4_K_M.gguf.json"
$env:VIRTUAL_ENV = $null
foreach ($r in $Ratios) {
    @{
        preset = ""; operation = @{ fields = @() }
        load = @{ fields = @(
            @{ key = "llm.load.llama.acceleration.offloadRatio"; value = 1 },
            @{ key = "llm.load.numCpuExpertLayersRatio"; value = $r },
            @{ key = "llm.load.contextLength"; value = 16384 }
        ) }
    } | ConvertTo-Json -Depth 6 | Set-Content -Encoding utf8 $cfg
    lms unload --all 2>$null | Out-Null
    lms load qwen/qwen3-vl-30b --context-length 16384 --parallel 1 -y 2>&1 | Out-Null
    $vram = (nvidia-smi --query-gpu=memory.used --format=csv,noheader)
    Write-Output "=== cpu expert ratio $r  | VRAM used $vram"
    Push-Location (Split-Path $PSScriptRoot)
    uv run python tools\ttft.py 2>&1 | Where-Object { $_ -match '^(text|image)' }
    Pop-Location
    $log = Get-ChildItem "$env:USERPROFILE\.lmstudio\server-logs" -Recurse -File | Sort-Object LastWriteTime | Select-Object -Last 1
    # one longer generation to measure words/sec
    $body = @{ model = "qwen/qwen3-vl-30b"; max_tokens = 120; messages = @(@{ role = "user"; content = "Explain in about 80 words how to change display scaling in Windows 11." }) } | ConvertTo-Json -Depth 5
    Invoke-RestMethod -Uri http://127.0.0.1:1234/v1/chat/completions -Method Post -ContentType application/json -Body $body | Out-Null
    Select-String -Path $log.FullName -Pattern '^\s*eval time' | Select-Object -Last 1 | ForEach-Object { "gen: " + $_.Line.Trim() }
}

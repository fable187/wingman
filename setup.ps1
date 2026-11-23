# One-time setup: installs Python packages (via uv) and downloads the voice model (~350 MB).
# Run from the Wingman folder:  powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv (the Python package manager) isn't installed. Install it with:"
    Write-Host '  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
    Write-Host "then open a new terminal and run this script again."
    exit 1
}

Write-Host "Installing Python packages..."
$env:VIRTUAL_ENV = $null   # don't reuse some other project's virtual environment
uv sync
if ($LASTEXITCODE) { exit $LASTEXITCODE }

# Kokoro text-to-speech model files (https://github.com/thewh1teagle/kokoro-onnx).
$base = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
New-Item -ItemType Directory -Force models | Out-Null
foreach ($f in @(@{ Name = "kokoro-v1.0.onnx"; Size = 325532387 }, @{ Name = "voices-v1.0.bin"; Size = 28214398 })) {
    $path = Join-Path "models" $f.Name
    if ((Test-Path $path) -and (Get-Item $path).Length -eq $f.Size) {
        Write-Host "Already have $($f.Name)"
        continue
    }
    Write-Host "Downloading $($f.Name) ($([math]::Round($f.Size / 1MB)) MB)..."
    curl.exe -L --fail --progress-bar -o "$path.part" "$base/$($f.Name)"
    if ($LASTEXITCODE -or (Get-Item "$path.part").Length -ne $f.Size) {
        Remove-Item "$path.part" -ErrorAction SilentlyContinue
        throw "Download of $($f.Name) failed. Check your connection and run setup.ps1 again."
    }
    Move-Item -Force "$path.part" $path
}

Write-Host ""
Write-Host "Done. The speech recognition model (~250 MB) downloads automatically the first time Wingman starts."
if (-not $env:ANTHROPIC_API_KEY -and -not [Environment]::GetEnvironmentVariable("ANTHROPIC_API_KEY", "User")) {
    Write-Host "No ANTHROPIC_API_KEY set: Wingman will use a local model in LM Studio. See README.md to use Claude."
}
Write-Host "Start it with start.bat."

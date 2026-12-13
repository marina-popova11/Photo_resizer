param(
    [switch]$Console
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Invoke-Python {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    & python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "python $($Arguments -join ' ') failed with code $LASTEXITCODE"
    }
}

Write-Host "[1/3] Installing dependencies (Pillow, PyInstaller)..."
Invoke-Python -m pip install --upgrade pillow pyinstaller

Write-Host "[2/3] Generating application icon..."
Invoke-Python make_icon.py

Write-Host "[3/3] Building PhotoResizer.exe..."
$mode = if ($Console) { "console" } else { "windowed" }

# Промежуточные файлы держим вне OneDrive: синхронизация иногда блокирует их.
$workPath = Join-Path $env:TEMP "PhotoResizer_pyinstaller"
if (Test-Path $workPath) {
    Remove-Item $workPath -Recurse -Force -ErrorAction SilentlyContinue
}

Invoke-Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --$mode `
    --name PhotoResizer `
    --icon "assets\photo_resizer.ico" `
    --distpath dist `
    --workpath $workPath `
    main.py

$exe = Join-Path $PSScriptRoot "dist\PhotoResizer.exe"
if (-not (Test-Path $exe)) {
    throw "Build finished but the exe was not found."
}

$sizeMb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host ""
Write-Host "DONE: $exe ($sizeMb MB)"
Write-Host "Copy PhotoResizer.exe to any Windows PC - Python is not required there."
Write-Host "If Windows SmartScreen warns, click 'More info' -> 'Run anyway'."


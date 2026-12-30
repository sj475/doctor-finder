$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$Python = Get-Command py -ErrorAction SilentlyContinue
if ($Python) {
    Write-Host 'Starting Doctor Finder at http://127.0.0.1:8000/' -ForegroundColor Green
    Write-Host 'Keep this window open. Press Ctrl+C to stop.'
    py -3 -m http.server 8000 --bind 127.0.0.1
} else {
    $Python = Get-Command python -ErrorAction SilentlyContinue
    if (-not $Python) {
        throw 'Python 3 was not found. Install Python 3, then run this script again.'
    }
    Write-Host 'Starting Doctor Finder at http://127.0.0.1:8000/' -ForegroundColor Green
    Write-Host 'Keep this window open. Press Ctrl+C to stop.'
    python -m http.server 8000 --bind 127.0.0.1
}

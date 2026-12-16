$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Virtual environment not found: $python"
}
Set-Location -LiteralPath $root
& $python -m uvicorn app.main:app --host 127.0.0.1 --port 8787

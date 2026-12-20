# Run without Docker on Windows (PowerShell): creates .venv, installs the dependencies and starts the service.
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3 -m venv .venv
}
& .venv\Scripts\python.exe -m pip install --quiet --upgrade pip
& .venv\Scripts\python.exe -m pip install --quiet -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Warning "Created .env from .env.example: set NIGHTSHIFT_PASSWORD in it and start again."
}

if (-not (Get-Command claude -ErrorAction SilentlyContinue) -and -not (Test-Path "$env:USERPROFILE\.local\bin\claude.exe")) {
    Write-Warning "Claude Code not found. Install it: irm https://claude.ai/install.ps1 | iex"
}

& .venv\Scripts\python.exe -m app

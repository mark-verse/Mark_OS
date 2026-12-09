# Starts the core daemon and the Tauri app in development mode (Windows PowerShell).
# Usage: powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

Write-Host "Starting Jarvis core on 127.0.0.1:8765 ..."
Start-Process -FilePath "uv" -ArgumentList "run", "jarvis-core" -WorkingDirectory (Join-Path $root "core")

Write-Host "Starting Jarvis app ..."
Set-Location (Join-Path $root "app")
if (-not (Test-Path "node_modules")) { npm install }
npm run tauri dev

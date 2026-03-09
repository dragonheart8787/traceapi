# TraceAPI - Push to GitHub and Create Release
# 請先到 https://github.com/new 建立新 repo（例如 traceapi），然後執行此腳本

param(
    [Parameter(Mandatory=$true)]
    [string]$RepoUrl  # 例如: https://github.com/YOUR_USERNAME/traceapi.git
)

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

Write-Host "Adding remote origin..." -ForegroundColor Cyan
git remote add origin $RepoUrl 2>$null; if ($LASTEXITCODE -ne 0) { git remote set-url origin $RepoUrl }

Write-Host "Pushing to GitHub..." -ForegroundColor Cyan
git branch -M main
git push -u origin main

Write-Host "Done! Repo pushed to $RepoUrl" -ForegroundColor Green
Write-Host ""
Write-Host "Create Release:" -ForegroundColor Yellow
Write-Host "  1. Go to: $RepoUrl/releases/new"
Write-Host "  2. Tag: v0.1.0"
Write-Host "  3. Title: TraceAPI v0.1.0"
Write-Host "  4. Publish release"

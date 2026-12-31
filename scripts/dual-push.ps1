<#
.SYNOPSIS
  Dual-push D4Tools to both GitHub (origin) and Gitee (gitee), and optionally
  build and upload the local dist\D4Tools.exe to the corresponding Gitee Release.

.EXAMPLES
  # Push current branch to GitHub + Gitee (GitHub CI builds automatically)
  .\scripts\dual-push.ps1

  # Release: build fresh local EXE, push main + tag to GitHub + Gitee, upload EXE to Gitee Release
  .\scripts\dual-push.ps1 -Branch main -Tag v0.7.16 -BuildExe

  # Update/replace EXE attachment on an existing Gitee release tag
  .\scripts\dual-push.ps1 -Branch main -Tag v0.7.16 -BuildExe -ReplaceExe
#>
[CmdletBinding()]
param(
    [string]$Branch = "",
    [string]$Tag = "",
    [switch]$FollowTags,
    [switch]$BuildExe,
    [switch]$UploadRelease,
    [switch]$ReplaceExe,
    [switch]$ForceGitee,
    [switch]$SkipGitHub,
    [switch]$SkipGitee,
    [string]$GitHubRemote = "origin",
    [string]$GiteeRemote = "gitee",
    [string]$GiteeOwner = "basjava",
    [string]$GiteeRepo = "D4Tools",
    [string]$GiteeUser = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

if (-not $Branch) {
    $Branch = (git rev-parse --abbrev-ref HEAD).Trim()
    if (-not $Branch -or $Branch -eq "HEAD") {
        throw "Could not determine current branch (detached HEAD?). Pass -Branch explicitly."
    }
}
if (-not $GiteeUser) {
    $GiteeUser = if ($env:GITEE_USER) { $env:GITEE_USER } else { $GiteeOwner }
}
$GiteeUrl = "https://gitee.com/$GiteeOwner/$GiteeRepo.git"
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = "python"
}
$ExePath = Join-Path $RepoRoot "dist\D4Tools.exe"
$ShouldUpload = $UploadRelease.IsPresent -or [bool]$Tag

# Check dirty tree so uncommitted edits are not silently missed.
$Dirty = git status --porcelain
if ($Dirty) {
    Write-Warning "Working tree has uncommitted changes; only committed refs will be pushed."
}

# Build fresh local D4Tools.exe when requested (or when uploading a release and EXE is missing).
if ($BuildExe -or ($ShouldUpload -and -not (Test-Path $ExePath))) {
    $Running = Get-Process -Name D4Tools -ErrorAction SilentlyContinue
    if ($Running) {
        throw "D4Tools.exe is currently running (PID: $($Running.Id -join ', ')). Close it before packaging."
    }
    Write-Host "=== [1/4] Building local dist\D4Tools.exe ===" -ForegroundColor Cyan
    if (Test-Path (Join-Path $RepoRoot "dist")) {
        Remove-Item -Recurse -Force (Join-Path $RepoRoot "dist")
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $RepoRoot "dist") | Out-Null
    & $PythonExe -m PyInstaller --noconfirm --distpath "dist" "D4Tools.spec"
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $ExePath)) {
        throw "PyInstaller failed to build dist\D4Tools.exe"
    }
    $Info = Get-Item $ExePath
    Write-Host ("Built OK: {0} ({1:N2} MB)" -f $Info.FullName, ($Info.Length / 1MB)) -ForegroundColor Green
}

# Pick up User-level GITEE_TOKEN if the current shell started before it was set.
if (-not $env:GITEE_TOKEN) {
    $UserToken = [Environment]::GetEnvironmentVariable("GITEE_TOKEN", "User")
    if ($UserToken) { $env:GITEE_TOKEN = $UserToken }
}

# Ensure Gitee remote exists (without embedding any token into .git/config).
if (-not $SkipGitee) {
    $Remotes = @(git remote)
    if ($Remotes -notcontains $GiteeRemote) {
        git remote add $GiteeRemote $GiteeUrl
        Write-Host "Added git remote '$GiteeRemote' -> $GiteeUrl"
    }
}

# 1. Push GitHub (let GitHub Actions CI handle cloud build & GitHub Release).
if (-not $SkipGitHub) {
    Write-Host "=== [2/4] Pushing to GitHub ($GitHubRemote/$Branch) ===" -ForegroundColor Cyan
    $GhArgs = @("push", $GitHubRemote, $Branch)
    if ($FollowTags) { $GhArgs += "--follow-tags" }
    & git @GhArgs
    if ($LASTEXITCODE -ne 0) {
        throw "GitHub push failed."
    }
    if ($Tag) {
        & git push $GitHubRemote $Tag
        if ($LASTEXITCODE -ne 0) {
            throw "GitHub tag push failed for $Tag."
        }
    }
    Write-Host "GitHub push done (CI will run automatically)." -ForegroundColor Green
}

# 2. Push Gitee (code + tags).
if (-not $SkipGitee) {
    Write-Host "=== [3/4] Pushing to Gitee ($GiteeRemote/$Branch) ===" -ForegroundColor Cyan
    $GiteeTarget = $GiteeRemote
    if ($env:GITEE_TOKEN) {
        $GiteeTarget = "https://${GiteeUser}:$($env:GITEE_TOKEN)@gitee.com/$GiteeOwner/$GiteeRepo.git"
    }
    $GtArgs = @("push", $GiteeTarget, $Branch)
    if ($ForceGitee) { $GtArgs += "--force" }
    if ($FollowTags) { $GtArgs += "--follow-tags" }
    & git @GtArgs
    if ($LASTEXITCODE -ne 0) {
        if (-not $env:GITEE_TOKEN) {
            Write-Host "Tip: Set GITEE_TOKEN once in PowerShell:" -ForegroundColor Yellow
            Write-Host '  [Environment]::SetEnvironmentVariable("GITEE_TOKEN", "<your_gitee_token>", "User")' -ForegroundColor Yellow
        }
        throw "Gitee push failed."
    }
    if ($Tag) {
        $GtTagArgs = @("push", $GiteeTarget, $Tag)
        if ($ForceGitee) { $GtTagArgs += "--force" }
        & git @GtTagArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Gitee tag push failed for $Tag."
        }
    }
    Write-Host "Gitee code push done." -ForegroundColor Green
}

# 3. Upload local dist\D4Tools.exe to Gitee Release.
if (-not $SkipGitee -and $ShouldUpload) {
    Write-Host "=== [4/4] Uploading dist\D4Tools.exe to Gitee Release ===" -ForegroundColor Cyan
    if (-not $env:GITEE_TOKEN) {
        Write-Host "Missing GITEE_TOKEN environment variable. Set it once with:" -ForegroundColor Yellow
        Write-Host '  [Environment]::SetEnvironmentVariable("GITEE_TOKEN", "<your_gitee_token>", "User")' -ForegroundColor Yellow
        throw "Cannot upload Gitee Release attachment without GITEE_TOKEN."
    }
    if (-not $Tag) {
        $Tag = (git tag --points-at HEAD --sort=-v:refname | Select-Object -First 1)
        if (-not $Tag) {
            throw "No -Tag specified and HEAD has no git tag. Pass -Tag vX.Y.Z to upload a Gitee Release."
        }
    }
    $PyArgs = @(
        (Join-Path $PSScriptRoot "upload_gitee_release.py"),
        "--tag", $Tag,
        "--target", $Branch,
        "--file", $ExePath,
        "--owner", $GiteeOwner,
        "--repo", $GiteeRepo
    )
    if ($ReplaceExe) {
        $PyArgs += "--replace"
    }
    & $PythonExe @PyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Gitee Release upload failed."
    }
    Write-Host "Gitee Release updated with $ExePath" -ForegroundColor Green
}

Write-Host "All requested dual-push steps completed." -ForegroundColor Green

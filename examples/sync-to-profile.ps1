#requires -Version 5.1

<#
.SYNOPSIS
Copies an OpenCode Wrapped JPG into a GitHub profile repository and publishes it.

.DESCRIPTION
The script validates the clone's origin remote, requires a clean working tree,
updates the current branch with a rebase pull, copies only the generated JPG,
stages only assets/opencode-wrapped.jpg, commits with your existing Git identity,
and pushes the current branch. It never force-pushes and never stores credentials.

Set your own Git user.name and user.email before running.

Authentication guidance:
- Prefer GitHub CLI (gh) or SSH authentication over storing a PAT in a file.
- The script uses your existing Git credential helper or SSH agent.

GitHub Actions alone cannot regenerate this card because the OpenCode database is
local to your machine.

.EXAMPLE
$Username = "YOUR_USERNAME"
$ClonePath = "YOUR_CLONE_PATH"
.\examples\sync-to-profile.ps1 -Username $Username -ClonePath $ClonePath

.EXAMPLE
.\examples\sync-to-profile.ps1 -Username "YOUR_USERNAME" -ClonePath "YOUR_CLONE_PATH" -Generate -CardName "YOUR_USERNAME"
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$Username,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$ClonePath,

    [switch]$Generate,

    [string]$CardName
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ($Username -eq "YOUR_USERNAME" -or $Username -notmatch "^[A-Za-z0-9-]+$") {
    throw "Set Username to your GitHub login before running this script."
}

if ($ClonePath -eq "YOUR_CLONE_PATH") {
    throw "Set ClonePath to the path of your cloned <username>/<username> repository."
}

$gitCommand = Get-Command git -ErrorAction Stop
$resolvedProfilePath = (Resolve-Path -LiteralPath $ClonePath).Path
$gitMetadataPath = Join-Path $resolvedProfilePath ".git"

if (-not (Test-Path -LiteralPath $gitMetadataPath)) {
    throw "ClonePath does not look like a Git clone: $resolvedProfilePath"
}

function Invoke-Git {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$GitArguments,

        [switch]$AllowFailure
    )

    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $commandOutput = & $gitCommand.Source @GitArguments 2>&1
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorAction
    }

    $outputText = (($commandOutput | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine)

    if ($exitCode -ne 0 -and -not $AllowFailure) {
        throw "git $($GitArguments -join ' ') failed with exit code $exitCode.`n$outputText"
    }

    [PSCustomObject]@{
        ExitCode = $exitCode
        Output   = $outputText
    }
}

$remoteResult = Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "remote", "get-url", "origin") -AllowFailure
if ($remoteResult.ExitCode -ne 0) {
    throw "The profile clone does not have an accessible origin remote."
}

$escapedUsername = [regex]::Escape($Username)
$remotePattern = "(?i)^(?:https://github\.com/$escapedUsername/$escapedUsername(?:\.git)?|git@github\.com:$escapedUsername/$escapedUsername(?:\.git)?|ssh://git@github\.com/$escapedUsername/$escapedUsername(?:\.git)?)$"
$remoteUrl = $remoteResult.Output.Trim()

if ($remoteUrl -notmatch $remotePattern) {
    throw "Origin must point to the $Username/$Username GitHub repository. Found: $remoteUrl"
}

$identityNameResult = Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "config", "--get", "user.name") -AllowFailure
$identityEmailResult = Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "config", "--get", "user.email") -AllowFailure

if ($identityNameResult.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($identityNameResult.Output)) {
    throw "Set your own Git user.name in this repository or your global Git config before running."
}

if ($identityEmailResult.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($identityEmailResult.Output)) {
    throw "Set your own Git user.email in this repository or your global Git config before running."
}

$branchResult = Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "rev-parse", "--abbrev-ref", "HEAD") -AllowFailure
if ($branchResult.ExitCode -ne 0) {
    throw "Could not determine the current branch in the profile clone."
}
$currentBranch = $branchResult.Output.Trim()
if ([string]::IsNullOrWhiteSpace($currentBranch) -or $currentBranch -eq "HEAD") {
    throw "The profile clone must be on a named branch before publishing."
}

$statusResult = Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "status", "--porcelain") -AllowFailure
if ($statusResult.ExitCode -ne 0) {
    throw "Could not determine whether the profile clone has uncommitted changes."
}
if (-not [string]::IsNullOrWhiteSpace($statusResult.Output)) {
    throw "The profile clone has uncommitted changes. Commit, stash, or discard them before running this script."
}

Write-Host "Updating the profile clone from origin/$currentBranch..."
Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "pull", "--rebase", "origin", $currentBranch) | Out-Null

$generatorRoot = Split-Path -Parent $PSScriptRoot
$generatorPath = Join-Path $generatorRoot "refresh_wrapped.py"
$generatedJpgPath = Join-Path $generatorRoot "opencode-wrapped.jpg"

if ($Generate) {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $pythonCommand) {
        throw "Python was not found on PATH. Install Python 3.10 or newer before using -Generate."
    }

    if (-not (Test-Path -LiteralPath $generatorPath -PathType Leaf)) {
        throw "The generator was not found next to this script: $generatorPath"
    }

    $effectiveCardName = $CardName
    if ([string]::IsNullOrWhiteSpace($effectiveCardName)) {
        $effectiveCardName = $Username
    }

    Write-Host "Generating a fresh OpenCode Wrapped card..."
    Push-Location $generatorRoot
    try {
        & $pythonCommand.Source $generatorPath "--name" $effectiveCardName "--non-interactive"
        if ($LASTEXITCODE -ne 0) {
            throw "refresh_wrapped.py failed with exit code $LASTEXITCODE."
        }
    }
    finally {
        Pop-Location
    }
}

if (-not (Test-Path -LiteralPath $generatedJpgPath -PathType Leaf)) {
    throw "The generated JPG was not found. Run refresh_wrapped.py first or add the -Generate switch."
}

$assetsPath = Join-Path $resolvedProfilePath "assets"
$destinationJpgPath = Join-Path $assetsPath "opencode-wrapped.jpg"
New-Item -ItemType Directory -Force -Path $assetsPath | Out-Null
Copy-Item -LiteralPath $generatedJpgPath -Destination $destinationJpgPath -Force

Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "add", "--", "assets/opencode-wrapped.jpg") | Out-Null

$stagedResult = Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "diff", "--cached", "--quiet") -AllowFailure
if ($stagedResult.ExitCode -eq 0) {
    Write-Host "The profile card is already up to date. Nothing to commit."
    return
}
if ($stagedResult.ExitCode -ne 1) {
    throw "Could not determine whether the profile card changed. Exit code: $($stagedResult.ExitCode)"
}

$commitResult = Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "commit", "-m", "Update OpenCode Wrapped card")
if (-not [string]::IsNullOrWhiteSpace($commitResult.Output)) {
    Write-Host $commitResult.Output
}

$pushResult = Invoke-Git -GitArguments @("-C", $resolvedProfilePath, "push", "origin", "HEAD")
if (-not [string]::IsNullOrWhiteSpace($pushResult.Output)) {
    Write-Host $pushResult.Output
}

Write-Host "Published assets/opencode-wrapped.jpg to $Username/$Username."

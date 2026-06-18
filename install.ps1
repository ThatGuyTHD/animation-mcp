<#
.SYNOPSIS
  One-command installer for animation-mcp.

.DESCRIPTION
  Sets up the Python environment, verifies the project, and registers MCP config
  for Claude Code, Codex, Cursor, OpenCode, ZCode, and project-local clients.

  Local use:
    powershell -ExecutionPolicy Bypass -File .\install.ps1

  Remote bootstrap:
    $env:ANIMMCP_REPO_ZIP="https://github.com/ThatGuyTHD/animation-mcp/archive/refs/heads/main.zip"
    irm https://raw.githubusercontent.com/ThatGuyTHD/animation-mcp/main/install.ps1 | iex

  If running remotely from outside the repo, set ANIMMCP_REPO_ZIP first:
    $env:ANIMMCP_REPO_ZIP="https://github.com/ThatGuyTHD/animation-mcp/archive/refs/heads/main.zip"
    irm https://raw.githubusercontent.com/ThatGuyTHD/animation-mcp/main/install.ps1 | iex
#>
[CmdletBinding()]
param(
    [string]$RepoPath = "",
    [string[]]$Clients = @("All"),
    [string]$ConfigHome = $HOME,
    [ValidateSet("auto", "blender", "fallback")]
    [string]$Engine = "auto",
    [string]$RepoZipUrl = $env:ANIMMCP_REPO_ZIP,
    [string]$InstallDir = (Join-Path $HOME "animation-mcp"),
    [switch]$DryRun,
    [switch]$SkipUvInstall,
    [switch]$SkipUvSync,
    [switch]$SkipDoctor,
    [switch]$Smoke
)

$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "== $Message ==" -ForegroundColor Cyan
}

function Write-Action {
    param([string]$Message)
    if ($DryRun) {
        Write-Host "[DRY RUN] $Message" -ForegroundColor Yellow
    } else {
        Write-Host "[do] $Message" -ForegroundColor Green
    }
}

function ConvertTo-ConfigPath {
    param([string]$Path)
    return ([System.IO.Path]::GetFullPath($Path)).Replace("\", "/")
}

function Test-AnimmcpRoot {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        return $false
    }
    $full = [System.IO.Path]::GetFullPath($Path)
    return (
        (Test-Path -LiteralPath (Join-Path $full "pyproject.toml")) -and
        (Test-Path -LiteralPath (Join-Path $full "server\animation_mcp\server.py")) -and
        (Test-Path -LiteralPath (Join-Path $full "assets"))
    )
}

function Get-AnimmcpRoot {
    if (-not [string]::IsNullOrWhiteSpace($RepoPath)) {
        if (-not (Test-AnimmcpRoot $RepoPath)) {
            throw "RepoPath is not an animation-mcp checkout: $RepoPath"
        }
        return [System.IO.Path]::GetFullPath($RepoPath)
    }

    if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot) -and (Test-AnimmcpRoot $PSScriptRoot)) {
        return [System.IO.Path]::GetFullPath($PSScriptRoot)
    }

    $cwd = (Get-Location).Path
    if (Test-AnimmcpRoot $cwd) {
        return [System.IO.Path]::GetFullPath($cwd)
    }

    if (-not [string]::IsNullOrWhiteSpace($RepoZipUrl)) {
        return Install-RepoZip -Url $RepoZipUrl -TargetDir $InstallDir
    }

    throw @"
Could not find the animation-mcp checkout.

Run this from inside the repo:
  powershell -ExecutionPolicy Bypass -File .\install.ps1

Or pass the path explicitly:
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -RepoPath "C:\path\to\Animation MCP"

For remote irm installs, set ANIMMCP_REPO_ZIP before piping the installer.
"@
}

function Install-RepoZip {
    param(
        [string]$Url,
        [string]$TargetDir
    )

    Write-Step "Downloading animation-mcp"
    if (Test-AnimmcpRoot $TargetDir) {
        Write-Host "Using existing install at $TargetDir"
        return [System.IO.Path]::GetFullPath($TargetDir)
    }
    if ((Test-Path -LiteralPath $TargetDir) -and
        ((Get-ChildItem -LiteralPath $TargetDir -Force | Select-Object -First 1) -ne $null)) {
        throw "InstallDir exists but is not an animation-mcp checkout: $TargetDir"
    }

    if ($DryRun) {
        Write-Action "Download $Url and expand into $TargetDir"
        return [System.IO.Path]::GetFullPath($TargetDir)
    }

    $tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("animmcp-install-" + [Guid]::NewGuid().ToString("N"))
    $zipPath = Join-Path $tempRoot "repo.zip"
    New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null
    Invoke-WebRequest -Uri $Url -OutFile $zipPath
    Expand-Archive -LiteralPath $zipPath -DestinationPath $tempRoot -Force
    $source = Get-ChildItem -LiteralPath $tempRoot -Directory |
        Where-Object { Test-AnimmcpRoot $_.FullName } |
        Select-Object -First 1
    if ($null -eq $source) {
        throw "Downloaded archive did not contain an animation-mcp checkout."
    }
    New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
    Get-ChildItem -LiteralPath $source.FullName -Force |
        Copy-Item -Destination $TargetDir -Recurse -Force
    return [System.IO.Path]::GetFullPath($TargetDir)
}

function Get-ClientList {
    $expanded = @()
    foreach ($client in $Clients) {
        if ([string]::IsNullOrWhiteSpace($client)) {
            continue
        }
        $expanded += ($client -split ",")
    }
    $normalized = @()
    foreach ($client in $expanded) {
        $name = $client.Trim().ToLowerInvariant()
        if ($name.Length -eq 0) {
            continue
        }
        switch ($name) {
            "all" {
                $normalized += @("project", "codex", "cursor", "claudecode", "opencode", "zcode")
            }
            "project" { $normalized += "project" }
            "local" { $normalized += "project" }
            "codex" { $normalized += "codex" }
            "cursor" { $normalized += "cursor" }
            "claude" { $normalized += "claudecode" }
            "claude-code" { $normalized += "claudecode" }
            "claudecode" { $normalized += "claudecode" }
            "open-code" { $normalized += "opencode" }
            "opencode" { $normalized += "opencode" }
            "z-code" { $normalized += @("opencode", "zcode") }
            "zcode" { $normalized += @("opencode", "zcode") }
            default { throw "Unknown client '$client'. Use All, Project, Codex, Cursor, ClaudeCode, OpenCode, or ZCode." }
        }
    }
    return $normalized | Select-Object -Unique
}

function Ensure-Directory {
    param([string]$Path)
    if ($DryRun) {
        Write-Action "Ensure directory $Path"
    } else {
        New-Item -ItemType Directory -Force -Path $Path | Out-Null
    }
}

function Backup-File {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $backup = "$Path.bak-$stamp"
    if ($DryRun) {
        Write-Action "Back up $Path to $backup"
    } else {
        Copy-Item -LiteralPath $Path -Destination $backup -Force
    }
}

function Write-TextFile {
    param(
        [string]$Path,
        [string]$Content
    )
    Ensure-Directory ([System.IO.Path]::GetDirectoryName($Path))
    Backup-File $Path
    if ($DryRun) {
        Write-Action "Write $Path"
        return
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, ($Content + [Environment]::NewLine), $utf8NoBom)
}

function Get-JsonConfig {
    param(
        [string]$Path,
        [string]$RootProperty
    )
    if (Test-Path -LiteralPath $Path) {
        $root = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
    } else {
        $root = [pscustomobject]@{}
    }
    if ($null -eq $root.PSObject.Properties[$RootProperty]) {
        $root | Add-Member -MemberType NoteProperty -Name $RootProperty -Value ([pscustomobject]@{})
    }
    return $root
}

function Test-JsonServerConfigured {
    param(
        [object]$Root,
        [string]$RootProperty
    )
    $property = $Root.PSObject.Properties[$RootProperty]
    if ($null -eq $property -or $null -eq $property.Value) {
        return $false
    }
    return $property.Value.PSObject.Properties.Name -contains "animation-mcp"
}

function Test-CodexServerConfigured {
    param([string]$Text)
    return $Text -match '(?m)^\[mcp_servers\.animation-mcp(?:\.|\])'
}

function Write-AlreadyConfigured {
    Write-Host "Already configured - skipped" -ForegroundColor Yellow
}

function New-McpJsonText {
    param([string]$RootPath)
    $server = [ordered]@{
        command = "uv"
        args = @("--directory", (ConvertTo-ConfigPath $RootPath), "run", "animation-mcp")
        env = [ordered]@{
            ANIMMCP_ENGINE = $Engine
        }
    }
    $root = [ordered]@{
        mcpServers = [ordered]@{
            "animation-mcp" = $server
        }
    }
    return ($root | ConvertTo-Json -Depth 10)
}

function New-ProjectMcpJsonText {
    $server = [ordered]@{
        command = "uv"
        args = @("--directory", ".", "run", "animation-mcp")
        env = [ordered]@{
            ANIMMCP_ENGINE = $Engine
        }
    }
    $root = [ordered]@{
        mcpServers = [ordered]@{
            "animation-mcp" = $server
        }
    }
    return ($root | ConvertTo-Json -Depth 10)
}

function New-CodexTomlBlock {
    param([string]$RootPath)
    $path = ConvertTo-ConfigPath $RootPath
    return @"
[mcp_servers.animation-mcp]
command = "uv"
args = ["--directory", "$path", "run", "animation-mcp"]
startup_timeout_sec = 30
tool_timeout_sec = 300

[mcp_servers.animation-mcp.env]
ANIMMCP_ENGINE = "$Engine"
"@
}

function New-ProjectCodexTomlText {
    return @"
[mcp_servers.animation-mcp]
command = "uv"
args = [
    "--directory",
    ".",
    "run",
    "animation-mcp",
]
startup_timeout_sec = 30
tool_timeout_sec = 300

[mcp_servers.animation-mcp.env]
ANIMMCP_ENGINE = "$Engine"
"@
}

function Remove-CodexServerBlock {
    param([string]$Text)
    $lines = $Text -split "\r?\n"
    $output = New-Object System.Collections.Generic.List[string]
    $skip = $false
    foreach ($line in $lines) {
        if ($line -match '^\[mcp_servers\.animation-mcp(\.|\])') {
            $skip = $true
            continue
        }
        if ($skip -and $line -match '^\[') {
            $skip = $false
        }
        if (-not $skip) {
            $output.Add($line)
        }
    }
    return (($output -join [Environment]::NewLine).Trim())
}

function Install-CodexConfig {
    param(
        [string]$RootPath,
        [string]$HomePath
    )
    Write-Step "Codex"
    $target = Join-Path $HomePath ".codex\config.toml"
    $existing = ""
    if (Test-Path -LiteralPath $target) {
        $existing = Get-Content -LiteralPath $target -Raw
    }
    if (Test-CodexServerConfigured $existing) {
        Write-AlreadyConfigured
        Write-Host "Codex config: $target"
        return
    }
    $clean = Remove-CodexServerBlock $existing
    $block = New-CodexTomlBlock $RootPath
    if ([string]::IsNullOrWhiteSpace($clean)) {
        $next = $block
    } else {
        $next = $clean.TrimEnd() + [Environment]::NewLine + [Environment]::NewLine + $block
    }
    Write-TextFile -Path $target -Content $next
    Write-Host "Codex config: $target"
}

function Install-CursorConfig {
    param(
        [string]$RootPath,
        [string]$HomePath
    )
    Write-Step "Cursor"
    $target = Join-Path $HomePath ".cursor\mcp.json"
    $server = [pscustomobject]@{
        command = "uv"
        args = @("--directory", (ConvertTo-ConfigPath $RootPath), "run", "animation-mcp")
        env = [pscustomobject]@{
            ANIMMCP_ENGINE = $Engine
        }
    }

    $root = Get-JsonConfig -Path $target -RootProperty "mcpServers"
    if (Test-JsonServerConfigured -Root $root -RootProperty "mcpServers") {
        Write-AlreadyConfigured
        Write-Host "Cursor config: $target"
        return
    }

    $root.mcpServers | Add-Member -MemberType NoteProperty -Name "animation-mcp" -Value $server -Force
    $json = $root | ConvertTo-Json -Depth 10
    Write-TextFile -Path $target -Content $json
    Write-Host "Cursor config: $target"
}

function Install-ProjectConfigs {
    param([string]$RootPath)
    Write-Step "Project-local configs"
    $jsonTargets = @(
        (Join-Path $RootPath ".mcp.json"),
        (Join-Path $RootPath ".cursor\mcp.json")
    )
    foreach ($target in $jsonTargets) {
        $root = Get-JsonConfig -Path $target -RootProperty "mcpServers"
        if (Test-JsonServerConfigured -Root $root -RootProperty "mcpServers") {
            Write-AlreadyConfigured
            continue
        }
        $server = [pscustomobject]@{
            command = "uv"
            args = @("--directory", ".", "run", "animation-mcp")
            env = [pscustomobject]@{
                ANIMMCP_ENGINE = $Engine
            }
        }
        $root.mcpServers | Add-Member -MemberType NoteProperty -Name "animation-mcp" -Value $server -Force
        Write-TextFile -Path $target -Content ($root | ConvertTo-Json -Depth 10)
    }

    $codexTarget = Join-Path $RootPath ".codex\config.toml"
    $existing = ""
    if (Test-Path -LiteralPath $codexTarget) {
        $existing = Get-Content -LiteralPath $codexTarget -Raw
    }
    if (Test-CodexServerConfigured $existing) {
        Write-AlreadyConfigured
    } else {
        $block = New-ProjectCodexTomlText
        if ([string]::IsNullOrWhiteSpace($existing)) {
            $next = $block
        } else {
            $next = $existing.TrimEnd() + [Environment]::NewLine + [Environment]::NewLine + $block
        }
        Write-TextFile -Path $codexTarget -Content $next
    }
    Write-Host "Project configs refreshed in $RootPath"
}

function Install-OpenCodeConfig {
    param(
        [string]$RootPath,
        [string]$HomePath
    )
    Write-Step "OpenCode"
    $target = Join-Path $HomePath ".config\opencode\opencode.json"
    $root = Get-JsonConfig -Path $target -RootProperty "mcp"
    if (Test-JsonServerConfigured -Root $root -RootProperty "mcp") {
        Write-AlreadyConfigured
        Write-Host "OpenCode config: $target"
        return
    }

    $server = [pscustomobject]@{
        type = "local"
        command = @("uv", "--directory", (ConvertTo-ConfigPath $RootPath), "run", "animation-mcp")
        enabled = $true
        environment = [pscustomobject]@{
            ANIMMCP_ENGINE = $Engine
        }
    }
    $root.mcp | Add-Member -MemberType NoteProperty -Name "animation-mcp" -Value $server -Force
    Write-TextFile -Path $target -Content ($root | ConvertTo-Json -Depth 10)
    Write-Host "OpenCode config: $target"
}

function Install-ZCodeConfig {
    Write-Step "ZCode"
    Write-Host "Open ZCode, then choose Settings > MCP Servers > Import."
    Write-Host "Select animation-mcp from the OpenCode source and click Import."
}

function Install-ClaudeCodeConfig {
    param([string]$RootPath)
    Write-Step "Claude Code"
    $claude = Get-Command "claude" -ErrorAction SilentlyContinue
    if ($null -eq $claude) {
        Write-Warning "Claude Code CLI was not found on PATH. Skipping user-level Claude registration."
        Write-Host "Claude can still use the project .mcp.json when opened from this repo."
        return
    }
    & $claude.Source mcp get animation-mcp *> $null
    if ($LASTEXITCODE -eq 0) {
        Write-AlreadyConfigured
        return
    }
    $args = @("mcp", "add", "animation-mcp", "--scope", "user", "--", "uv", "--directory", $RootPath, "run", "animation-mcp")
    if ($DryRun) {
        Write-Action "claude $($args -join ' ')"
        return
    }
    & $claude.Source @args
    if ($LASTEXITCODE -ne 0) {
        throw "claude mcp add failed with exit code $LASTEXITCODE"
    }
}

function Ensure-Uv {
    $uv = Get-Command "uv" -ErrorAction SilentlyContinue
    if ($null -ne $uv) {
        Write-Host "uv found: $($uv.Source)"
        return
    }

    if ($SkipUvInstall) {
        Write-Warning "uv was not found and -SkipUvInstall was passed."
        return
    }

    Write-Step "Installing uv"
    if ($DryRun) {
        Write-Action "irm https://astral.sh/uv/install.ps1 | iex"
        return
    }
    Invoke-Expression ((Invoke-WebRequest -UseBasicParsing https://astral.sh/uv/install.ps1).Content)
    $candidateDirs = @(
        Join-Path $HOME ".local\bin",
        Join-Path $HOME ".cargo\bin"
    )
    foreach ($dir in $candidateDirs) {
        if ((Test-Path -LiteralPath $dir) -and ($env:PATH -notlike "*$dir*")) {
            $env:PATH = "$dir;$env:PATH"
        }
    }
    $uv = Get-Command "uv" -ErrorAction SilentlyContinue
    if ($null -eq $uv) {
        throw "uv installation finished, but uv is still not on PATH. Reopen the terminal and rerun install.ps1."
    }
}

function Run-UvSync {
    param([string]$RootPath)
    if ($SkipUvSync) {
        Write-Host "Skipping uv sync."
        return
    }
    Write-Step "Python environment"
    if ($DryRun) {
        Write-Action "uv --directory `"$RootPath`" sync"
        return
    }
    & uv --directory $RootPath sync
    if ($LASTEXITCODE -ne 0) {
        throw "uv sync failed with exit code $LASTEXITCODE"
    }
}

function Run-Doctor {
    param([string]$RootPath)
    if ($SkipDoctor) {
        Write-Host "Skipping doctor."
        return
    }
    Write-Step "Verification"
    $doctorArgs = @("--directory", $RootPath, "run", "python", "scripts/doctor.py")
    if ($Smoke) {
        $doctorArgs += "--smoke"
    }
    if ($DryRun) {
        Write-Action "uv $($doctorArgs -join ' ')"
        return
    }
    & uv @doctorArgs
    if ($LASTEXITCODE -ne 0) {
        throw "doctor failed with exit code $LASTEXITCODE"
    }
}

Write-Host "Animation MCP installer" -ForegroundColor Magenta
if ($DryRun) {
    Write-Host "DRY RUN: no files or global config will be changed." -ForegroundColor Yellow
}

$rootPath = Get-AnimmcpRoot
$clientList = Get-ClientList

Write-Host "Repo: $rootPath"
Write-Host "Clients: $($clientList -join ', ')"
Write-Host "Config home: $ConfigHome"

Ensure-Uv
Run-UvSync $rootPath

foreach ($client in $clientList) {
    switch ($client) {
        "project" { Install-ProjectConfigs $rootPath }
        "codex" { Install-CodexConfig -RootPath $rootPath -HomePath $ConfigHome }
        "cursor" { Install-CursorConfig -RootPath $rootPath -HomePath $ConfigHome }
        "claudecode" { Install-ClaudeCodeConfig $rootPath }
        "opencode" { Install-OpenCodeConfig -RootPath $rootPath -HomePath $ConfigHome }
        "zcode" { Install-ZCodeConfig }
    }
}

Run-Doctor $rootPath

Write-Step "Next"
Write-Host "Restart your AI app, then ask it: List the tools available from animation-mcp."
Write-Host "Try: Use animation-mcp to create a fast anime 4-hit Roblox M1 combo."

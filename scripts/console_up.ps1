<#
START OR REBUILD THE CONSOLE (11 Dec 2026, the user: the database string lives in the PowerShell WINDOW, never on
disk; it is asked once per window, and every restart / rebuild from that window reuses it).

  scripts\console_up.ps1                 rebuild + start (asks for the database string if this window has none)
  scripts\console_up.ps1 -NoBuild        start without rebuilding the image
  scripts\console_up.ps1 -NewDatabase    ask for the database string again (a changed password, another database)

The schema and AWS_DIR come from `.env` beside docker-compose.yml (no secret there). The string is typed hidden and
kept in this window's environment only ($env:CONSOLE_DATABASE_URL): close the window and it is gone. The web page
then asks only for the MFA code at sign-in.
#>
param(
    [switch]$NoBuild,
    [switch]$NewDatabase
)
$ErrorActionPreference = "Stop"
$compose = Join-Path (Split-Path $PSScriptRoot -Parent) "docker-compose.yml"

if ($NewDatabase -or -not $env:CONSOLE_DATABASE_URL) {
    $sec = Read-Host "Database connection string (postgresql://user:password@host:5432/db), kept in this window only" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    if (-not $plain -or -not $plain.Trim()) { throw "no connection string given" }
    $env:CONSOLE_DATABASE_URL = $plain.Trim()
} else {
    Write-Host "database string: already set in this window"
}

$cmd = @("compose", "-f", $compose, "up", "-d")
if (-not $NoBuild) { $cmd += "--build" }
& docker @cmd
if ($LASTEXITCODE -ne 0) { throw "docker compose up failed (exit $LASTEXITCODE)" }
& docker compose -f $compose ps
Write-Host "The Console: http://localhost:8080 (sign in with your MFA code)"

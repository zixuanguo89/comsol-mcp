# COMSOL MCP server — Windows installer / verifier.
#
# What it does:
#   1. finds a suitable Python (3.10+; 3.13 recommended),
#   2. installs the package (editable) either into the existing Python when all
#      runtime dependencies are already importable, or into a fresh .venv,
#   3. runs the built-in self-check (python -m comsol_mcp --check),
#   4. verifies the `comsol-mcp` console script,
#   5. prints the stdio launch command and MCP client configuration snippet.
#
# Typical use (from the repository root):
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Venv        # force a .venv
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -CheckOnly   # verify only
#
# Nothing here needs COMSOL to be running. COMSOL is only required when the
# server actually drives a simulation.

[CmdletBinding()]
param(
    [string]$Python = "",
    [switch]$Venv,
    [string]$VenvPath = "",
    [switch]$SystemSite,
    [switch]$Offline,
    [string]$IndexUrl = "https://mirrors.aliyun.com/pypi/simple/",
    [switch]$NoFallbackMirror,
    [switch]$CheckOnly,
    [switch]$SkipDeps,
    [int]$TimeoutSec = 900
)

$ErrorActionPreference = "Stop"
$script:Failed = $false
$RepoRoot = $PSScriptRoot

function Write-Step([string]$Text) { Write-Host ""; Write-Host ("== " + $Text) -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host ("   OK  " + $Text) -ForegroundColor Green }
function Write-Warn2([string]$Text) { Write-Host ("   !   " + $Text) -ForegroundColor Yellow }
function Write-Err([string]$Text) { Write-Host ("   X   " + $Text) -ForegroundColor Red; $script:Failed = $true }

function Invoke-Capture([string]$Exe, [string[]]$Arguments) {
    # Native stderr must not abort the script under ErrorActionPreference=Stop;
    # the COMSOL MCP server logs to stderr and still exits 0.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & $Exe @Arguments 2>&1
        $code = $LASTEXITCODE
        $text = ($out | ForEach-Object { $_.ToString() }) -join "`n"
        return @{ Code = $code; Output = $text.Trim() }
    } finally {
        $ErrorActionPreference = $previous
    }
}

function ConvertFrom-EmbeddedJson([string]$Text) {
    $start = $Text.IndexOf("{")
    $end = $Text.LastIndexOf("}")
    if ($start -lt 0 -or $end -le $start) { return $null }
    try { return ($Text.Substring($start, $end - $start + 1) | ConvertFrom-Json) }
    catch { return $null }
}

function Test-PythonDeps([string]$Exe) {
    $probe = "import importlib.util as u;mods=['mcp','mph','jpype','numpy','PIL'];missing=[m for m in mods if u.find_spec(m) is None];print('OK' if not missing else 'MISSING:'+','.join(missing))"
    $result = Invoke-Capture $Exe @("-c", $probe)
    if ($result.Code -ne 0) { return @{ Ok = $false; Missing = "python probe failed" } }
    $text = $result.Output.Trim()
    if ($text -eq "OK") { return @{ Ok = $true; Missing = "" } }
    return @{ Ok = $false; Missing = $text }
}

function Resolve-BasePython {
    if ($Python) {
        if (-not (Test-Path $Python)) { throw "Python not found: $Python" }
        return (Resolve-Path $Python).Path
    }
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($ver in @("-3.13", "-3.12", "-3.11", "-3.10", "-3")) {
            $candidates += @{ Exe = "py"; Args = @($ver) }
        }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $candidates += @{ Exe = $cmd.Source; Args = @() } }
    $candidates += @{ Exe = "python"; Args = @() }
    foreach ($candidate in $candidates) {
        try {
            $probe = @($candidate.Args) + @("-c", "import sys;print(sys.version_info[0]*100+sys.version_info[1]);print(sys.executable)")
            $result = Invoke-Capture $candidate.Exe $probe
            if ($result.Code -ne 0) { continue }
            $lines = @($result.Output -split "`r?`n" | Where-Object { $_.Trim() -ne "" })
            if ($lines.Count -lt 2) { continue }
            $ver = [int]$lines[0].Trim()
            $exe = $lines[1].Trim()
            if ($ver -ge 310) { return $exe }
        } catch { continue }
    }
    throw "No Python >= 3.10 found. Install Python 3.13 from python.org or pass -Python <path>."
}

function Invoke-Pip([string]$PyExe, [string[]]$PipArgs) {
    $result = Invoke-Capture $PyExe (@("-m", "pip") + $PipArgs)
    return $result
}

function Install-Package([string]$PyExe) {
    $installArgs = @("install", "-e", $RepoRoot)
    if ($SkipDeps) { $installArgs += "--no-deps" }
    if ($Offline) { $installArgs += @("--no-index") }
    # Avoid build isolation unless pip needs it: the local env already has
    # setuptools/wheel, and offline / mirror-restricted networks cannot fetch
    # build requirements reliably.
    $hasBuildTools = (Invoke-Capture $PyExe @("-c", "import setuptools, wheel;print('ok')")).Output.Trim()
    if ($hasBuildTools -eq "ok") { $installArgs += "--no-build-isolation" }

    $first = Invoke-Pip $PyExe $installArgs
    if ($first.Code -eq 0) { return @{ Ok = $true; Output = $first.Output; Mirror = $false } }
    Write-Warn2 "install with the default index failed; retrying with the Aliyun mirror"
    if ($NoFallbackMirror -or -not $IndexUrl) {
        return @{ Ok = $false; Output = $first.Output; Mirror = $false }
    }
    $mirrorArgs = $installArgs + @("--index-url", $IndexUrl, "--trusted-host", "mirrors.aliyun.com")
    $second = Invoke-Pip $PyExe $mirrorArgs
    return @{ Ok = ($second.Code -eq 0); Output = $second.Output; Mirror = $true }
}

function Run-Check([string]$PyExe) {
    $env:PYTHONIOENCODING = "utf-8"
    $env:COMSOL_MCP_AUTOSTART = "0"
    # From a source checkout the package may not be installed yet; the editable
    # install and this PYTHONPATH both point at the same src directory.
    $env:PYTHONPATH = (Join-Path $RepoRoot "src")
    $result = Invoke-Capture $PyExe @("-m", "comsol_mcp", "--check")
    if ($result.Code -ne 0) { return @{ Ok = $false; Raw = $result.Output; Tools = 0 } }
    $json = ConvertFrom-EmbeddedJson $result.Output
    if ($null -eq $json) { return @{ Ok = $false; Raw = $result.Output; Tools = 0 } }
    $tools = 0
    if ($null -ne $json.tool_count) { $tools = [int]$json.tool_count }
    $root = $null
    if ($null -ne $json.settings) { $root = $json.settings.comsol_root }
    return @{ Ok = [bool]$json.ok; Raw = $result.Output; Tools = $tools; Root = $root }
}

# ---------------------------------------------------------------------------
Write-Host "COMSOL Multiphysics MCP server installer" -ForegroundColor White
Write-Host "repository: $RepoRoot"

Write-Step "Checking repository layout"
if (-not (Test-Path (Join-Path $RepoRoot "pyproject.toml"))) { throw "pyproject.toml not found in $RepoRoot" }
if (-not (Test-Path (Join-Path $RepoRoot "src\comsol_mcp\__main__.py"))) { throw "src\comsol_mcp not found in $RepoRoot" }
Write-Ok "pyproject.toml and src\comsol_mcp found"

Write-Step "Resolving Python"
$BasePy = Resolve-BasePython
$verLine = (Invoke-Capture $BasePy @("-c", "import sys;print(sys.version.split()[0])")).Output.Trim()
Write-Ok "python $verLine ($BasePy)"

$TargetPy = $BasePy
$UsingVenv = $false
$VenvDir = if ($VenvPath) { $VenvPath } else { Join-Path $RepoRoot ".venv" }

if (-not $CheckOnly) {
    $deps = Test-PythonDeps $BasePy
    if ($Venv -or (-not $deps.Ok)) {
        Write-Step ("Creating virtual environment: " + $VenvDir)
        if (-not (Test-Path $VenvDir)) {
            $venvArgs = @("-m", "venv")
            if ($SystemSite) { $venvArgs += "--system-site-packages" }
            $venvArgs += $VenvDir
            $result = Invoke-Capture $BasePy $venvArgs
            if ($result.Code -ne 0) { Write-Err ("venv creation failed: " + $result.Output); exit 1 }
            Write-Ok "venv created"
        } else {
            Write-Ok "reusing existing venv"
        }
        $TargetPy = Join-Path $VenvDir "Scripts\python.exe"
        if (-not (Test-Path $TargetPy)) { Write-Err "venv python not found: $TargetPy"; exit 1 }
        $UsingVenv = $true
        $deps = Test-PythonDeps $TargetPy
    }
    if (-not $deps.Ok) {
        Write-Warn2 ("missing runtime dependencies: " + $deps.Missing)
        Write-Warn2 "pip will download them (this can take a few minutes)"
    } else {
        Write-Ok "runtime dependencies already importable"
    }

    Write-Step "Installing comsol-mcp (editable)"
    $install = Install-Package $TargetPy
    if (-not $install.Ok) {
        Write-Err "installation failed:"
        Write-Host $install.Output
        exit 1
    }
    if ($install.Mirror) { Write-Ok "installed from the Aliyun PyPI mirror (--index-url $IndexUrl)" }
    else { Write-Ok "installed (editable)" }
}

Write-Step "Running the server self-check (no COMSOL session required)"
$check = Run-Check $TargetPy
if (-not $check.Ok) {
    Write-Err "comsol_mcp --check failed:"
    Write-Host $check.Raw
    exit 1
}
Write-Ok ("comsol_mcp --check passed: " + $check.Tools + " tools registered")
if ($check.Root) { Write-Ok ("COMSOL installation detected: " + $check.Root) }
else { Write-Warn2 "COMSOL installation not detected; set COMSOL_MCP_COMSOL_ROOT or install COMSOL 6.4" }
$mediaProbe = "import importlib.util as u;print('imageio-ffmpeg' if u.find_spec('imageio_ffmpeg') else ('imageio' if u.find_spec('imageio') else 'MISSING'))"
$media = (Invoke-Capture $TargetPy @("-c", $mediaProbe)).Output.Trim()
if ($media -eq "imageio-ffmpeg") {
    Write-Ok "MP4 animation ready: imageio + imageio-ffmpeg (bundled ffmpeg; system ffmpeg not required)"
} elseif ($media -eq "imageio") {
    Write-Warn2 "imageio found but imageio-ffmpeg missing: run 'pip install imageio-ffmpeg' for MP4 (GIF works with Pillow)"
} else {
    $ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($ffmpeg) { Write-Ok ("ffmpeg found: " + $ffmpeg.Source) }
    else { Write-Warn2 "MP4 animation unavailable (no imageio-ffmpeg / ffmpeg); GIF animation still works with Pillow" }
}

Write-Step "Verifying the comsol-mcp console script"
$scriptDirs = @()
$defaultScripts = (Invoke-Capture $TargetPy @("-c", "import sysconfig;print(sysconfig.get_path('scripts') or '')")).Output.Trim()
if ($defaultScripts) { $scriptDirs += $defaultScripts }
$userScripts = (Invoke-Capture $TargetPy @("-c", "import sysconfig;print(sysconfig.get_path('scripts', 'nt_user') or '')")).Output.Trim()
if ($userScripts -and ($scriptDirs -notcontains $userScripts)) { $scriptDirs += $userScripts }
$console = $null
foreach ($dir in $scriptDirs) {
    foreach ($name in @("comsol-mcp.exe", "comsol-mcp")) {
        $candidate = Join-Path $dir $name
        if (Test-Path $candidate) { $console = $candidate; break }
    }
    if ($console) { break }
}
if ($console) {
    $result = Invoke-Capture $console @("--check")
    $payload = ConvertFrom-EmbeddedJson $result.Output
    if ($result.Code -eq 0 -and $null -ne $payload -and $payload.ok) {
        Write-Ok ("console script works: " + $console + " (" + $payload.tool_count + " tools)")
    } else {
        Write-Err ("console script failed: " + $console)
        Write-Host $result.Output
        exit 1
    }
} else {
    Write-Warn2 ("console script not found in: " + ($scriptDirs -join "; ") + "; use 'python -m comsol_mcp' instead")
}

# ---------------------------------------------------------------------------
Write-Step "Launch command (stdio)"
if ($UsingVenv) { $LaunchExe = Join-Path $VenvDir "Scripts\comsol-mcp.exe" } else { $LaunchExe = "python" }
Write-Host ""
Write-Host "  MCP stdio command:" -ForegroundColor White
if ($UsingVenv) {
    Write-Host ("    " + $LaunchExe)
} else {
    Write-Host ("    " + $TargetPy + " -m comsol_mcp --transport stdio")
}
Write-Host ""
Write-Host "  MCP client JSON (Claude Desktop / Cursor / Cline, merge into existing file):" -ForegroundColor White
$workspaceJson = (Join-Path $RepoRoot "comsol_workspace").Replace('\', '\\')
$pythonJson = $TargetPy.Replace('\', '\\')
$mcpJson = '{"mcpServers":{"comsol":{"command":"' + $pythonJson + '","args":["-m","comsol_mcp","--transport","stdio"],"env":{"COMSOL_MCP_WORKDIR":"' + $workspaceJson + '"}}}}'
Write-Host ("    " + $mcpJson)
Write-Host ""
Write-Host "  Ready-made examples: config\ (Claude, Codex, opencode, generic)." -ForegroundColor White
Write-Host ""

if ($script:Failed) { exit 1 }
Write-Host "Installation complete." -ForegroundColor Green
exit 0

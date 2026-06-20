# install.ps1 — set up deepseek-worker-mcp and register it with Claude Code.
$ErrorActionPreference = "Stop"
$proj = $PSScriptRoot
$venv = Join-Path $proj ".venv"
$cfgDir = Join-Path $HOME ".deepseek-mcp"
$cfg = Join-Path $cfgDir "config.json"
$skillsDir = Join-Path $HOME ".claude\skills\delegate-to-deepseek"

Write-Host "deepseek-worker-mcp installer"

if (-not (Test-Path $venv)) {
    if (Get-Command uv -ErrorAction SilentlyContinue) { uv venv $venv }
    else {
        & python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
        if ($LASTEXITCODE -ne 0) { throw "Python 3.10+ required (pyproject requires-python >=3.10)" }
        python -m venv $venv
    }
}
$py = Join-Path $venv "Scripts\python.exe"
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv pip install --python $py -e $proj
} else {
    & $py -m pip install --quiet --upgrade pip
    & $py -m pip install --quiet -e $proj
}
$cli = Join-Path $venv "Scripts\deepseek-mcp.exe"

New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
if (-not (Test-Path $cfg)) {
    $key = Read-Host "Paste DeepSeek API key (Enter to skip)"
    if (-not $key) { $key = "PASTE_YOUR_DEEPSEEK_KEY_HERE" }
    @{ api_key = $key; model = "deepseek-v4-pro"; max_turns = 50; workspace = "";
       allowed_tools = @("Read", "Write", "Edit", "Glob", "Grep"); denylist = @();
       base_url = "https://api.deepseek.com"; thinking = $true; reasoning_effort = "max" } |
        ConvertTo-Json | Set-Content -Encoding utf8 $cfg
    Write-Host "wrote $cfg"
}

if (Get-Command claude -ErrorAction SilentlyContinue) {
    $listed = claude mcp list 2>$null
    if ($listed -notmatch "deepseek") { claude mcp add deepseek -s user -- $cli }
    else { Write-Host "already registered" }
} else {
    Write-Host "claude CLI not found; register manually: claude mcp add deepseek -- $cli"
}

New-Item -ItemType Directory -Force -Path (Split-Path $skillsDir) | Out-Null
Copy-Item -Recurse -Force (Join-Path $proj "skills\delegate-to-deepseek") $skillsDir
Write-Host "deployed skill to $skillsDir"
Write-Host "Done. Restart Claude Code to load the new MCP server."

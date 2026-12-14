<#
  proxai.ps1  -  one entry point for setting up and running PROXAI on Windows.

  Usage (from the repo root, or via proxai.cmd):
    .\proxai setup              one-time: venv, packages, KEY.py stub, submodule, Ollama model
    .\proxai up                 start Neo4j (Docker) and Ollama, wait until both answer
    .\proxai gui                up + launch the Streamlit GUI
    .\proxai demo               up + run the Census pipeline (pre-standardized, stable)
    .\proxai demo --llm         up + run it through LLM_formatter.standardize() instead
    .\proxai run <args>         up + prolit_run.py with your own args
    .\proxai status             show what is running
    .\proxai down               stop Neo4j (keeps the graph data)
    .\proxai reset              stop Neo4j and DELETE the graph data volume

  Settings come from .env if present (see .env.example), otherwise defaults.
#>

param(
    [Parameter(Position = 0)][string]$Command = "help",
    [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Rest
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

# ---------- settings ----------
if (Test-Path "$Root\.env") {
    Get-Content "$Root\.env" | ForEach-Object {
        if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$' -and $_ -notmatch '^\s*#') {
            [Environment]::SetEnvironmentVariable($matches[1], $matches[2].Trim('"'), "Process")
        }
    }
}
function Get-Setting($name, $default) {
    $v = [Environment]::GetEnvironmentVariable($name, "Process")
    if ([string]::IsNullOrWhiteSpace($v)) { $default } else { $v }
}
$OllamaModel = Get-Setting "OLLAMA_MODEL" "qwen2.5:7b"
$OllamaUrl   = Get-Setting "OLLAMA_BASE_URL" "http://localhost:11434"
$Neo4jHttp   = "http://localhost:7474"
$Py          = "$Root\venv\Scripts\python.exe"

function Say($msg)  { Write-Host "[proxai] $msg" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "[proxai] $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "[proxai] $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host "[proxai] $msg" -ForegroundColor Red; exit 1 }

function Test-Url($url) {
    try { Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3 | Out-Null; $true } catch { $false }
}
function Wait-Url($url, $label, $seconds) {
    Say "Waiting for $label ..."
    for ($i = 0; $i -lt $seconds; $i += 2) {
        if (Test-Url $url) { Ok "$label is up"; return }
        Start-Sleep -Seconds 2
    }
    Fail "$label did not answer at $url within $seconds s"
}

# ---------- checks ----------
function Test-VenvWorks {
    if (-not (Test-Path $Py)) { return $false }
    try { & $Py -m pip --version *> $null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}

function Start-DockerIfNeeded {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Fail "Docker is not installed. Install Docker Desktop, then rerun."
    }
    docker info *> $null
    if ($LASTEXITCODE -eq 0) { return }
    $dd = "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $dd) {
        Say "Starting Docker Desktop ..."
        Start-Process $dd
        for ($i = 0; $i -lt 120; $i += 3) {
            Start-Sleep -Seconds 3
            docker info *> $null
            if ($LASTEXITCODE -eq 0) { Ok "Docker is up"; return }
        }
    }
    Fail "Docker is not running. Open Docker Desktop and rerun."
}

function Start-OllamaIfNeeded {
    if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
        Fail "Ollama is not installed. Get it from ollama.com, then rerun."
    }
    if (-not (Test-Url "$OllamaUrl/api/tags")) {
        Say "Starting Ollama ..."
        Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden
        Wait-Url "$OllamaUrl/api/tags" "Ollama" 40
    }
    $models = (Invoke-RestMethod "$OllamaUrl/api/tags").models.name
    if ($models -notcontains $OllamaModel -and $models -notcontains "$OllamaModel`:latest") {
        Say "Pulling $OllamaModel (first time only, a few GB) ..."
        ollama pull $OllamaModel
        if ($LASTEXITCODE -ne 0) { Fail "ollama pull $OllamaModel failed" }
    }
}

function Start-Neo4j {
    Start-DockerIfNeeded
    if (-not (Test-Url $Neo4jHttp)) {
        Say "Starting Neo4j ..."
        docker compose -f "$Root\neo4j\docker-compose.yml" up -d
        if ($LASTEXITCODE -ne 0) { Fail "docker compose up failed" }
        Wait-Url $Neo4jHttp "Neo4j" 120
    } else { Ok "Neo4j already running" }
}

function Assert-Setup {
    if (-not (Test-VenvWorks)) { Fail "Environment not set up. Run: .\proxai setup" }
}

# ---------- commands ----------
function Invoke-Setup {
    if (Get-Command py -ErrorAction SilentlyContinue) { $pyExe = "py"; $pyArgs = @("-3.11") }
    else { $pyExe = "python"; $pyArgs = @() }

    if (-not (Test-VenvWorks)) {
        if (Test-Path "$Root\venv") {
            Warn "Existing venv is broken (it was created in another folder). Rebuilding it."
            Remove-Item -Recurse -Force "$Root\venv"
        }
        Say "Creating venv with $pyExe $pyArgs ..."
        & $pyExe @pyArgs -m venv venv
        if ($LASTEXITCODE -ne 0) { Fail "Could not create venv. Install Python 3.11." }
    }

    Say "Installing packages (first time takes a while) ..."
    & $Py -m pip install --upgrade pip -q
    & $Py -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed. See the error above." }

    if (-not (Test-Path "$Root\KEY.py")) {
        'MY_KEY = ""  # Groq key, only needed if PROXAI_LLM_BACKEND=groq' | Set-Content "$Root\KEY.py" -Encoding ascii
        Ok "Created KEY.py stub (Ollama is the default, so no key needed)"
    }
    if (-not (Test-Path "$Root\.env") -and (Test-Path "$Root\.env.example")) {
        Copy-Item "$Root\.env.example" "$Root\.env"
        Ok "Created .env from .env.example"
    }

    if ((Test-Path "$Root\.gitmodules") -and -not (Test-Path "$Root\external\SSG-LUGIA\codes")) {
        Say "Fetching SSG-LUGIA submodule ..."
        git submodule update --init --recursive
        $patch = "$Root\stress_test\ssg-lugia-biopython-compat.patch"
        if (Test-Path $patch) { git -C external/SSG-LUGIA apply $patch 2>$null }
    }

    Start-OllamaIfNeeded
    Start-DockerIfNeeded
    Say "Pulling the Neo4j image ..."
    docker compose -f "$Root\neo4j\docker-compose.yml" pull
    Ok "Setup done. Try: .\proxai demo   or   .\proxai gui"
}

function Invoke-Up { Assert-Setup; Start-Neo4j; Start-OllamaIfNeeded; Ok "Ready. Neo4j browser: $Neo4jHttp  (neo4j / adminadmin)" }

function Invoke-Status {
    $venv  = if (Test-VenvWorks) { "ok" } else { "missing or broken (run setup)" }
    $neo   = if (Test-Url $Neo4jHttp) { "running at $Neo4jHttp" } else { "stopped" }
    $oll   = if (Test-Url "$OllamaUrl/api/tags") { "running at $OllamaUrl" } else { "stopped" }
    Write-Host "venv    : $venv"
    Write-Host "Neo4j   : $neo"
    Write-Host "Ollama  : $oll  (model $OllamaModel)"
    Write-Host "LLM     : $(Get-Setting 'PROXAI_LLM_BACKEND' 'ollama')"
}

switch ($Command.ToLower()) {
    "setup"  { Invoke-Setup }
    "up"     { Invoke-Up }
    "gui"    { Invoke-Up; Say "Launching Streamlit at http://localhost:8501 ..."; & $Py -m streamlit run streamlit_app.py }
    "demo"   {
        Invoke-Up
        if ($Rest -contains "--llm") {
            Say "Running Census pipeline (10% sample, full granularity, LLM-standardized) ..."
            & $Py prolit_run.py --dataset datasets/census.csv --pipeline pipelines/census_pipeline.py --frac 0.1 --granularity_level 3
            if ($LASTEXITCODE -eq 0) { Ok "Done. Open $Neo4jHttp and run: MATCH (n) RETURN n LIMIT 200" }
        } else {
            # census_pipeline.py's own LLM_formatter.standardize() path is
            # unreliable against the local Ollama model (see
            # docs/upstream-issues.md) -- use the pre-standardized version
            # with --use_manual_code instead. extracted_code.py is backed up
            # to a timestamped file first and restored afterwards either
            # way (never git stash -- see CLAUDE.md).
            $extracted = "$Root\extracted_code.py"
            $standardized = "$Root\pipelines\census_pipeline_standardized.py"
            $hadExisting = Test-Path $extracted
            if ($hadExisting) {
                $backup = "$Root\extracted_code.py.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
                Copy-Item $extracted $backup
                Say "Backed up existing extracted_code.py to $(Split-Path $backup -Leaf)"
            }
            try {
                Copy-Item $standardized $extracted -Force
                Say "Running Census pipeline (10% sample, full granularity, pre-standardized, --use_manual_code) ..."
                & $Py prolit_run.py --dataset datasets/census.csv --pipeline pipelines/census_pipeline.py --frac 0.1 --granularity_level 3 --use_manual_code
                if ($LASTEXITCODE -eq 0) { Ok "Done. Open $Neo4jHttp and run: MATCH (n) RETURN n LIMIT 200" }
            } finally {
                if ($hadExisting) {
                    Copy-Item $backup $extracted -Force
                    Remove-Item $backup -Force
                    Say "Restored extracted_code.py from backup"
                } else {
                    Remove-Item $extracted -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
    "run"    { Invoke-Up; & $Py prolit_run.py @Rest }
    "status" { Invoke-Status }
    "down"   { docker compose -f "$Root\neo4j\docker-compose.yml" down; Ok "Neo4j stopped (data kept)" }
    "reset"  {
        $a = Read-Host "This deletes the Neo4j graph data volume. Type yes to continue"
        if ($a -eq "yes") { docker compose -f "$Root\neo4j\docker-compose.yml" down -v; Ok "Neo4j stopped and data deleted" }
    }
    default  { Get-Content $PSCommandPath -TotalCount 15 | Select-Object -Skip 1 }
}

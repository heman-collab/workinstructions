param(
    [Parameter(Mandatory=$true)][string]$InputFile,
    [string]$OutputFile = (Join-Path $PSScriptRoot 'outputs\process-engineering\engineering.json')
)
$ErrorActionPreference = 'Stop'
$config = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'ollama_config.json') -Raw | ConvertFrom-Json
$localUrl = $config.base_url
if ($env:STONAIR_OLLAMA_URL) { $localUrl = $env:STONAIR_OLLAMA_URL }
$uri = [Uri]$localUrl
if (-not $uri.IsLoopback -or $uri.Scheme -ne 'http') { throw 'Use a local loopback Ollama URL.' }
try { $tags = Invoke-RestMethod "$localUrl/api/tags" -TimeoutSec 5 }
catch { throw 'Open the installed Ollama app, then run this launcher again.' }
$model = $config.model
if ($env:STONAIR_PROCESS_MODEL) { $model = $env:STONAIR_PROCESS_MODEL }
if ($model -notin $tags.models.name) { throw "Model $model is not installed. Run ollama pull $model." }
$runtime = Join-Path (Split-Path $PSScriptRoot) 'stoneAir-feat-step4-brochure-pipeline\stoneAir-feat-step4-brochure-pipeline\.venv\Scripts\python.exe'
if ($env:STONAIR_PYTHON) { $runtime = $env:STONAIR_PYTHON }
if (-not (Test-Path -LiteralPath $runtime)) { throw 'Set STONAIR_PYTHON to Python with requirements.txt installed.' }
& $runtime (Join-Path $PSScriptRoot 'process_engineering_agent.py') $InputFile --output $OutputFile
exit $LASTEXITCODE

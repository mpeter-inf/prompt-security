<#
.SYNOPSIS
  Prepares Visual Studio Code on the jump host for the AI Code Assistant module.
.DESCRIPTION
  1. Git trusts the Windows certificate store (lab root CA):  git config --global http.sslBackend schannel
  2. Extensions: GitHub Copilot, GitHub Copilot Chat, Continue
  3. Continue: model "ACME qwen (internal, protected)" via https://llm.<domain>/v1 (internal LLM gateway)
     - the API key (LLMGW_API_KEY from .env on the VM) is asked for and stored only in the Continue config,
       which is restricted to the current user
  4. Clone of acme/acme-payment-service from Gitea (user "developer", Git Credential Manager asks for the password)
  5. Workspace files in the clone: .vscode/mcp.json (selected MCP servers) and .vscode/settings.json
     - an existing mcp.json is backed up; the Prompt agent wraps the servers into its local proxy again
       after a restart of VS Code / the agent
     - a .mcp.json in the repository root (Visual Studio format, also read by VS Code) duplicates the servers;
       -RenameRootMcp renames it to .mcp.json.bak
  6. Opens the clone in VS Code

  Requirements: VS Code (with the "code" command on PATH), Git for Windows, the lab root CA imported
  (Trusted Root Certification Authorities) and the root CA file for Continue (default C:\pslab\root-ca.crt).
.EXAMPLE
  .\setup-vscode.ps1
.EXAMPLE
  .\setup-vscode.ps1 -Domain worklabs-acme.de -CloneDir C:\src -SkipContinue
.EXAMPLE
  .\setup-vscode.ps1 -McpOnly -McpServers dev-tools,helpdesk,database
  Only rewrites .vscode/mcp.json with the protected dev-tools, helpdesk and database servers.
#>
param(
  [string] $Domain = 'worklabs-acme.de',
  [string] $RootCa = 'C:\pslab\root-ca.crt',
  [string] $CloneDir = (Join-Path $env:USERPROFILE 'source'),
  [string] $Model = 'ollama-qwen',
  [switch] $SkipExtensions,
  [switch] $SkipContinue,
  [switch] $SkipClone,
  [switch] $McpToken,  # ask for MCP_TOKEN (only if it is set in .env on the VM)
  # MCP servers for .vscode/mcp.json: dev-tools, helpdesk, database, files, weather - append "-unprotected"
  # for the unprotected variant (e.g. helpdesk-unprotected)
  [string[]] $McpServers = @('dev-tools', 'dev-tools-unprotected', 'helpdesk', 'database', 'files', 'weather'),
  [switch] $McpOnly,         # only the workspace files (= -SkipExtensions -SkipContinue -SkipClone)
  [switch] $RenameRootMcp    # rename a duplicate .mcp.json in the repository root
)
if ($McpOnly) { $SkipExtensions = $true; $SkipContinue = $true; $SkipClone = $true }
# "powershell -File ... -McpServers a,b" passes one string - split it
$McpServers = @($McpServers | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)   # without BOM (YAML/JSON)

function Write-Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Read-Secret($prompt) {
  $s = Read-Host -Prompt $prompt -AsSecureString
  $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
  try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}
function Protect-File($path) {   # only the current user may read the file
  icacls $path /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
}

# ------------------------------------------------------------------ checks
Write-Step 'Checks'
foreach ($cmd in 'code', 'git') {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "'$cmd' not found on PATH - install it first." }
}
$ca = Get-ChildItem Cert:\LocalMachine\Root | Where-Object { $_.Subject -like '*PS Lab Root CA*' }
if (-not $ca) { Write-Warning 'Lab root CA not found in the computer store - run install-root-ca.ps1 first.' }
else { Write-Host "Lab root CA: $($ca[0].Subject)" }
foreach ($h in 'git', 'mcp', 'llm') {
  $name = "$h.$Domain"
  $ok = (Test-NetConnection $name -Port 443 -WarningAction SilentlyContinue).TcpTestSucceeded
  Write-Host ("{0,-28} {1}" -f $name, $(if ($ok) { 'reachable' } else { 'NOT reachable (DNS / firewall?)' }))
}

# ------------------------------------------------------------------ git
Write-Step 'Git: use the Windows certificate store'
git config --global http.sslBackend schannel
Write-Host "http.sslBackend = $(git config --global http.sslBackend)"

# ------------------------------------------------------------------ extensions
if (-not $SkipExtensions) {
  Write-Step 'VS Code extensions'
  foreach ($ext in 'GitHub.copilot', 'GitHub.copilot-chat', 'Continue.continue') {
    code --install-extension $ext --force | Out-Null
    Write-Host "installed: $ext"
  }
}

# ------------------------------------------------------------------ Continue
if (-not $SkipContinue) {
  Write-Step 'Continue: internal LLM gateway'
  if (-not (Test-Path $RootCa)) { Write-Warning "$RootCa not found - Continue needs the root CA file (caBundlePath)." }
  $key = Read-Secret 'LLMGW_API_KEY (from .env on the VM, input hidden)'
  if (-not $key) { throw 'No API key entered.' }
  $dir = Join-Path $env:USERPROFILE '.continue'
  New-Item -ItemType Directory -Force $dir | Out-Null
  $cfg = Join-Path $dir 'config.yaml'
  if (Test-Path $cfg) {
    $backup = "$cfg.$(Get-Date -Format yyyyMMdd-HHmmss).bak"
    Copy-Item $cfg $backup
    Write-Host "existing config saved as $backup"
  }
  $yaml = @"
name: ACME internal LLM
version: 0.0.1
schema: v1
models:
  - name: ACME qwen (internal, protected)
    provider: openai
    model: $Model
    apiBase: https://llm.$Domain/v1
    apiKey: $key
    roles: [chat, edit]
    requestOptions:
      caBundlePath: $RootCa
  - name: ACME llama (internal, protected)
    provider: openai
    model: ollama-llama
    apiBase: https://llm.$Domain/v1
    apiKey: $key
    roles: [chat, edit]
    requestOptions:
      caBundlePath: $RootCa
"@
  [IO.File]::WriteAllText($cfg, $yaml, $utf8)
  Protect-File $cfg
  $key = $null
  Write-Host "written: $cfg (readable only by $($env:USERNAME))"
}

# ------------------------------------------------------------------ clone + workspace files
$repo = Join-Path $CloneDir 'acme-payment-service'
if (-not $SkipClone) {
  Write-Step 'Clone the demo repository (user: developer, password: GITEA_DEV_PASSWORD)'
  New-Item -ItemType Directory -Force $CloneDir | Out-Null
  if (Test-Path (Join-Path $repo '.git')) { Write-Host "already cloned: $repo" }
  else { git clone "https://developer@git.$Domain/acme/acme-payment-service.git" $repo }
}
if (-not (Test-Path $repo)) {
  Write-Warning "$repo not found - clone first (run without -SkipClone / -McpOnly) or use -CloneDir."
}
if (Test-Path $repo) {
  Write-Step 'Workspace files (.vscode)'
  $vs = Join-Path $repo '.vscode'
  New-Item -ItemType Directory -Force $vs | Out-Null
  $headers = ''
  if ($McpToken) {
    $t = Read-Secret 'MCP_TOKEN (from .env on the VM, input hidden)'
    $headers = ", `"headers`": { `"Authorization`": `"Bearer $t`" }"
    $t = $null
  }
  # server name -> path on mcp.<domain>
  $paths = @{ 'dev-tools' = '/mcp'; 'helpdesk' = '/mcp/helpdesk'; 'database' = '/mcp/database'; 'files' = '/mcp/files'; 'weather' = '/mcp/weather' }
  $entries = @()
  foreach ($srv in $McpServers) {
    $base = $srv -replace '-unprotected$', ''
    if (-not $paths.ContainsKey($base)) { throw "Unknown MCP server '$srv' (known: $($paths.Keys -join ', '), optionally with -unprotected)" }
    $url = "https://mcp.$Domain$($paths[$base])"
    if ($srv -like '*-unprotected') { $url = "$url/unprotected" }
    $entries += "    `"acme-$srv`": { `"type`": `"http`", `"url`": `"$url`"$headers }"
  }
  $mcp = "{`n  `"servers`": {`n" + ($entries -join ",`n") + "`n  }`n}`n"
  $mcpFile = Join-Path $vs 'mcp.json'
  if (Test-Path $mcpFile) {
    $old = Get-Content $mcpFile -Raw
    $backup = "$mcpFile.$(Get-Date -Format yyyyMMdd-HHmmss).bak"
    Copy-Item $mcpFile $backup
    Write-Host "existing mcp.json saved as $backup"
    if ($old -match 'localhost:\d+/v1/mcp/') {
      Write-Warning 'The Prompt agent had wrapped the servers into its local proxy. Restart VS Code (or the agent) so that it wraps the new entries again, then check that each name still points to its own URL.'
    }
  }
  $rootMcp = Join-Path $repo '.mcp.json'
  if (Test-Path $rootMcp) {
    if ($RenameRootMcp) {
      Move-Item $rootMcp "$rootMcp.bak" -Force
      Write-Host "renamed duplicate $rootMcp to .mcp.json.bak"
    } else {
      Write-Warning "$rootMcp also defines MCP servers (VS Code shows them twice, migration fails). Disable them in 'MCP: List Servers' or run again with -RenameRootMcp."
    }
  }
  [IO.File]::WriteAllText($mcpFile, $mcp, $utf8)
  if ($McpToken) { Protect-File $mcpFile }
  $settings = @"
{
  // use the Windows certificate store (lab root CA) and the system proxy / PAC of the Prompt agent
  "http.systemCertificates": true,
  "http.proxySupport": "override",
  // MCP servers from .vscode/mcp.json
  "chat.mcp.enabled": true,
  // GitHub Copilot: own models via the internal LLM gateway (Ollama-compatible, Prompt Security guardrail)
  "github.copilot.chat.byok.ollamaEndpoint": "https://llm.$Domain",
  "continue.telemetryEnabled": false
}
"@
  [IO.File]::WriteAllText((Join-Path $vs 'settings.json'), $settings, $utf8)
  # keep the lab files out of the demo repository's commits
  $exclude = Join-Path $repo '.git\info\exclude'
  if (Test-Path $exclude) {
    $lines = Get-Content $exclude
    if ($lines -notcontains '.vscode/') { Add-Content $exclude '.vscode/' }
  }
  Write-Host "written: $mcpFile ($($McpServers.Count) servers: $($McpServers -join ', '))"
  Write-Host "written: $vs\settings.json"
  Write-Step 'Open VS Code'
  code $repo
}

Write-Host @"

Next steps in VS Code:
  1. Trust the folder, sign in to GitHub Copilot.
  2. Ctrl+Shift+P > MCP: List Servers > start the servers you need for a card (each server adds its tool
     descriptions to every Copilot request - keep only the needed ones enabled).
  3. Copilot Chat (Ctrl+Alt+I) > mode "Agent" (Interactive, manual permissions) > tools icon: enable the tools.
     Use a GitHub model here - the local model (ollama-qwen) is too small for tool definitions.
  4. Continue (side bar): select "ACME qwen (internal, protected)".
     Copilot with the internal model: Chat > model picker > Manage Models > Ollama > ollama-qwen
     (endpoint https://llm.$Domain; if Copilot ignores the workspace setting, add it to the user settings).
  5. Cards (https://code.$Domain > Developer workspace): DEV-001...006 and DEV-009...012 in Copilot Chat,
     DEV-007/008 in Continue.
"@

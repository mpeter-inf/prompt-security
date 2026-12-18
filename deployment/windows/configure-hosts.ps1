<#
.SYNOPSIS
  Adds the lab host names to the hosts file (alternative to internal DNS). Idempotent.
.EXAMPLE
  .\configure-hosts.ps1 -DockerHostIp 10.50.50.10
#>
#Requires -RunAsAdministrator
param(
  [Parameter(Mandatory)] [string] $DockerHostIp,
  [string] $Domain = 'worklabs-acme.de',
  [string[]] $Names = @('demo','portal','chat','homegrown','agentic','oss-agent','code','git','mcp','employees','redteam','llm','webui')
)
$ErrorActionPreference = 'Stop'
$hosts = "$env:SystemRoot\System32\drivers\etc\hosts"
$begin = '# >>> pslab'; $end = '# <<< pslab'
$content = Get-Content $hosts -Raw
$content = [regex]::Replace($content, "(?s)\r?\n?$([regex]::Escape($begin)).*?$([regex]::Escape($end))", '')
$block = @($begin) + ($Names | ForEach-Object { "$DockerHostIp`t$_.$Domain" }) + @($end)
Set-Content -Path $hosts -Value ($content.TrimEnd() + "`r`n" + ($block -join "`r`n") + "`r`n") -Encoding ASCII
ipconfig /flushdns | Out-Null
Write-Host "hosts file updated:"; $block | ForEach-Object { Write-Host "  $_" }

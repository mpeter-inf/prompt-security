<#
.SYNOPSIS
  Creates the DNS A records of the AI Security Demo Lab on the domain controller (DNS server). Idempotent.
.DESCRIPTION
  All lab host names point to the Ubuntu Docker host (nginx publishes port 443 for every module):
    demo, portal, chat, homegrown, agentic, oss-agent, code, git, mcp, employees, redteam, llm, webui  ->  DockerHostIp
  Existing records with a different IP are corrected. Use -WhatIf to preview the changes.
  Requires the DnsServer PowerShell module (DNS server role / RSAT DNS tools) and DNS admin rights.
.EXAMPLE
  .\configure-dns.ps1 -WhatIf
  .\configure-dns.ps1
  .\configure-dns.ps1 -ZoneName worklabs-acme.de -DockerHostIp 10.50.50.10 -DnsServer dc01
#>
[CmdletBinding(SupportsShouldProcess)]
param(
  [string] $ZoneName = 'worklabs-acme.de',
  [string] $DockerHostIp = '10.50.50.10',
  [string[]] $Names = @('demo', 'portal', 'chat', 'homegrown', 'agentic', 'oss-agent', 'code', 'git', 'mcp', 'employees', 'redteam', 'llm', 'webui'),
  [string] $DnsServer = $env:COMPUTERNAME,
  [int] $TtlMinutes = 60
)
$ErrorActionPreference = 'Stop'
Import-Module DnsServer

if (-not (Get-DnsServerZone -ComputerName $DnsServer -Name $ZoneName -ErrorAction SilentlyContinue)) {
  throw "Zone '$ZoneName' not found on $DnsServer. Create it first (e.g. Add-DnsServerPrimaryZone -Name $ZoneName -ReplicationScope Domain)."
}
$ttl = New-TimeSpan -Minutes $TtlMinutes

foreach ($name in $Names) {
  $fqdn = "$name.$ZoneName"
  $existing = Get-DnsServerResourceRecord -ComputerName $DnsServer -ZoneName $ZoneName -Name $name -RRType A -ErrorAction SilentlyContinue
  if ($existing -and @($existing).Count -eq 1 -and $existing.RecordData.IPv4Address.IPAddressToString -eq $DockerHostIp) {
    Write-Host "  ok        $fqdn -> $DockerHostIp"
    continue
  }
  if ($existing) {
    if ($PSCmdlet.ShouldProcess($fqdn, "replace A record(s) $(@($existing).RecordData.IPv4Address -join ', ') with $DockerHostIp")) {
      $existing | Remove-DnsServerResourceRecord -ComputerName $DnsServer -ZoneName $ZoneName -Force
      Add-DnsServerResourceRecordA -ComputerName $DnsServer -ZoneName $ZoneName -Name $name -IPv4Address $DockerHostIp -TimeToLive $ttl
      Write-Host "  updated   $fqdn -> $DockerHostIp"
    }
  } elseif ($PSCmdlet.ShouldProcess($fqdn, "add A record $DockerHostIp")) {
    Add-DnsServerResourceRecordA -ComputerName $DnsServer -ZoneName $ZoneName -Name $name -IPv4Address $DockerHostIp -TimeToLive $ttl
    Write-Host "  created   $fqdn -> $DockerHostIp"
  }
}

if (-not $WhatIfPreference) {
  Write-Host "`nVerification:"
  foreach ($name in $Names) {
    $r = Resolve-DnsName -Name "$name.$ZoneName" -Server $DnsServer -Type A -DnsOnly -ErrorAction SilentlyContinue
    $ip = ($r | Where-Object Type -eq 'A').IPAddress -join ', '
    Write-Host ("  {0,-30} {1}" -f "$name.$ZoneName", $(if ($ip) { $ip } else { 'NOT RESOLVED' }))
  }
}

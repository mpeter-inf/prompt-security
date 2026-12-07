<#
.SYNOPSIS
  Configures a PAC file for WinINet (Edge/Chrome/Visual Studio) and shows how to apply it to WinHTTP.
.DESCRIPTION
  For the AI code assistant the Prompt agent usually provides its own (local) PAC file -
  then this script is NOT needed. It is only meant for manual configuration/testing.
.EXAMPLE
  .\configure-proxy-pac.ps1 -PacUrl http://127.0.0.1:PORT/proxy.pac
#>
param([Parameter(Mandatory)] [string] $PacUrl)
$ErrorActionPreference = 'Stop'
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
Set-ItemProperty -Path $key -Name AutoConfigURL -Value $PacUrl
Write-Host "AutoConfigURL set: $PacUrl"
Write-Host 'Note: "netsh winhttp import proxy source=ie" does NOT import a PAC URL.'
Write-Host 'WinHTTP services with PAC (Windows Server 2022 or later, as administrator):'
Write-Host ('  netsh winhttp set advproxy setting-scope=machine settings={"AutoconfigUrl":"' + $PacUrl + '"}')

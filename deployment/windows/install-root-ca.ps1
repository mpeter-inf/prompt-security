<#
.SYNOPSIS
  Imports the PS Lab Root CA into the computer certificate store "Trusted Root Certification Authorities".
.EXAMPLE
  .\install-root-ca.ps1 -Path C:\pslab\root-ca.crt -ExpectedThumbprint 1A2B...
#>
#Requires -RunAsAdministrator
param(
  [Parameter(Mandatory)] [string] $Path,
  [string] $ExpectedThumbprint
)
$ErrorActionPreference = 'Stop'
$cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($Path)
Write-Host "Subject:    $($cert.Subject)"
Write-Host "Thumbprint: $($cert.Thumbprint)"
Write-Host "Valid until: $($cert.NotAfter)"
if ($cert.Subject -ne $cert.Issuer) { throw 'Not a self-signed root certificate.' }
if ($ExpectedThumbprint -and ($cert.Thumbprint -ne $ExpectedThumbprint.Replace(':','').ToUpper())) {
  throw 'Thumbprint does not match the expected value – import aborted.'
}
Import-Certificate -FilePath $Path -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Write-Host 'Root CA imported (LocalMachine\Root). Edge/Chrome use the Windows certificate store.'

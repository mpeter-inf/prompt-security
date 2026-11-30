<#
.SYNOPSIS
  RDP certificate for the jump host via CSR (the key stays on the Windows server).
.DESCRIPTION
  Step 1:    .\new-rdp-certificate.ps1 -Step Request
              -> creates C:\pslab\jump.csr (key in the machine store, not exportable)
              -> copy jump.csr to the Ubuntu host and sign it there:
                 ./pki/scripts/03-sign-csr.sh jump.csr 365
  Step 2:    .\new-rdp-certificate.ps1 -Step Install -CertificatePath C:\pslab\jump.crt
              -> binds the certificate to the key and assigns it to RDP
#>
#Requires -RunAsAdministrator
param(
  [Parameter(Mandatory)] [ValidateSet('Request','Install')] [string] $Step,
  [string] $HostName = 'jump.worklabs-acme.de',
  [string] $IpAddress = '10.30.50.10',
  [string] $WorkDir = 'C:\pslab',
  [string] $CertificatePath
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null

if ($Step -eq 'Request') {
  $inf = @"
[Version]
Signature="`$Windows NT`$"
[NewRequest]
Subject = "CN=$HostName, OU=Lab Infrastructure, O=AI Security Demo Lab, C=DE"
KeyAlgorithm = RSA
KeyLength = 3072
HashAlgorithm = SHA256
MachineKeySet = TRUE
Exportable = FALSE
KeyUsage = 0xa0
RequestType = PKCS10
[Extensions]
2.5.29.17 = "{text}"
_continue_ = "dns=$HostName&"
_continue_ = "ipaddress=$IpAddress&"
2.5.29.37 = "{text}1.3.6.1.5.5.7.3.1"
"@
  $infPath = Join-Path $WorkDir 'jump.inf'
  Set-Content -Path $infPath -Value $inf -Encoding ASCII
  certreq.exe -new -machine $infPath (Join-Path $WorkDir 'jump.csr')
  Write-Host "CSR created: $(Join-Path $WorkDir 'jump.csr') – sign it on the Ubuntu host."
}
else {
  if (-not $CertificatePath) { throw 'Specify -CertificatePath.' }
  certreq.exe -accept -machine $CertificatePath
  $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($CertificatePath)
  $installed = Get-ChildItem Cert:\LocalMachine\My | Where-Object Thumbprint -eq $cert.Thumbprint
  if (-not $installed.HasPrivateKey) { throw 'Certificate without private key – does not match the CSR.' }
  $ts = Get-CimInstance -Namespace root\cimv2\TerminalServices -ClassName Win32_TSGeneralSetting -Filter "TerminalName='RDP-tcp'"
  Set-CimInstance -InputObject $ts -Property @{ SSLCertificateSHA1Hash = $cert.Thumbprint }
  # NETWORK SERVICE (TermService) needs read access to the key
  $rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($installed)
  $keyFile = Get-ChildItem "$env:ProgramData\Microsoft\Crypto" -Recurse -Filter $rsa.Key.UniqueName -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($keyFile) { icacls $keyFile.FullName /grant 'NT AUTHORITY\NETWORK SERVICE:R' | Out-Null }
  Write-Host "RDP now uses certificate $($cert.Thumbprint)."
}

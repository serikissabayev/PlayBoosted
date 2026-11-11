# Downloads the latest Intel PresentMon console exe (MIT) into the tools folder. Failure is not fatal.
$ErrorActionPreference = 'Stop'
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $dir = Split-Path -Parent $MyInvocation.MyCommand.Path
  $rel = Invoke-RestMethod -UseBasicParsing -Headers @{ 'User-Agent' = 'PlayBoosted-build' } 'https://api.github.com/repos/GameTechDev/PresentMon/releases/latest'
  $a = $rel.assets | Where-Object { $_.name -match '^PresentMon-[\d\.]+-x64\.exe$' } | Select-Object -First 1
  if (-not $a) { $a = $rel.assets | Where-Object { $_.name -match 'x64.*\.exe$' -and $_.name -notmatch 'Capture|Service|Application' } | Select-Object -First 1 }
  if (-not $a) { throw 'no suitable asset in release' }
  $out = Join-Path $dir $a.name
  Invoke-WebRequest -UseBasicParsing -Headers @{ 'User-Agent' = 'PlayBoosted-build' } $a.browser_download_url -OutFile $out
  Write-Host ('PresentMon downloaded: ' + $a.name)
} catch {
  Write-Host ('PresentMon download failed: ' + $_.Exception.Message)
  exit 1
}

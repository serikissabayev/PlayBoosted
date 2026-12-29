# Downloads the pinned Intel PresentMon console exe (MIT) into the tools folder and checks its SHA-256.
# To update: change the version, take the hash of the file from the official release and test the FPS overlay.
$ErrorActionPreference = 'Stop'
$version = '2.6.1'
$sha256 = '809C339627136CB618B1C702A330045614D90BED42A9A4C74F0D817D8142845A'
$name = "PresentMon-$version-x64.exe"
$out = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) $name
$tmp = "$out.part"
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  Invoke-WebRequest -UseBasicParsing "https://github.com/GameTechDev/PresentMon/releases/download/v$version/$name" -OutFile $tmp
  $got = (Get-FileHash $tmp -Algorithm SHA256).Hash
  if ($got -ne $sha256) { throw "wrong SHA-256: $got" }
  Move-Item -Force $tmp $out
  Write-Host "PresentMon downloaded and verified: $name"
} catch {
  Remove-Item $tmp -Force -ErrorAction SilentlyContinue
  Write-Host ('PresentMon download failed: ' + $_.Exception.Message)
  exit 1
}

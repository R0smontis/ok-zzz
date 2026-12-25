$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $root 'desktop')
try {
    flutter pub get --enforce-lockfile
    if ($LASTEXITCODE) { throw 'Flutter pub get failed' }
    dart analyze lib test
    if ($LASTEXITCODE) { throw 'Dart analysis failed' }
    flutter test --no-pub
    if ($LASTEXITCODE) { throw 'Flutter tests failed' }
    flutter build windows --release --no-pub
    if ($LASTEXITCODE) { throw 'Flutter Windows build failed' }

    $release = Join-Path $PWD 'build/windows/x64/runner/Release'
    $destination = Join-Path $root 'flutter_ui'
    if (!(Test-Path -LiteralPath "$release/ok_zzz.exe")) { throw 'Missing Windows executable' }
    if (!(Test-Path -LiteralPath "$release/ok_zzz_pixels.dll")) { throw 'Missing frame converter' }
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    Get-ChildItem -LiteralPath $release | Copy-Item -Destination $destination -Force -Recurse
} finally {
    Pop-Location
}

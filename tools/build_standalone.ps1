param(
    [string]$Python = 'python',
    [string]$MakeNSIS = 'makensis',
    [string]$Desktop = 'flutter_ui',
    [switch]$ReuseBundle
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location $root
try {
    $version = & $Python -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
    if ($LASTEXITCODE -or !$version) { throw 'Cannot determine application version' }
    if (!$ReuseBundle) {
        & $Python -m PyInstaller --noconfirm deploy/ok-zzz.spec
        if ($LASTEXITCODE) { throw 'PyInstaller failed' }
    }
    $app = Join-Path $root 'dist/ok-zzz'
    if (!(Test-Path -LiteralPath "$Desktop/ok_zzz.exe")) { throw 'Build the Flutter UI first' }
    New-Item -ItemType Directory -Path "$app/flutter_ui" -Force | Out-Null
    Get-ChildItem -LiteralPath $Desktop | Copy-Item -Destination "$app/flutter_ui" -Recurse -Force
    foreach ($file in 'ok_zzz.exe','flutter_windows.dll','file_selector_windows_plugin.dll','data/app.so','data/icudtl.dat') {
        if ((Get-FileHash "$Desktop/$file").Hash -ne (Get-FileHash "$app/flutter_ui/$file").Hash) {
            throw "Flutter binary mismatch $file"
        }
    }
    [IO.File]::WriteAllText("$app/ok-zzz-version.txt", "v$version", [Text.UTF8Encoding]::new($false))
    $check = Start-Process -WindowStyle Hidden -FilePath "$app/ok-zzz.exe" -ArgumentList '--verify-update' -WorkingDirectory $app -PassThru
    if (!$check.WaitForExit(90000) -or $check.ExitCode) { throw 'Standalone verification failed' }
    & $Python -c "import zipfile, pathlib; root=pathlib.Path('dist/ok-zzz'); z=zipfile.ZipFile('dist/ok-zzz-windows-x64.zip','w',zipfile.ZIP_DEFLATED,compresslevel=5); [z.write(p,'app/'+p.relative_to(root).as_posix()) for p in sorted(root.rglob('*')) if p.is_file()];z.close()"
    if ($LASTEXITCODE) { throw 'Update ZIP build failed' }
    & $MakeNSIS /V2 "/DROOT=$root" "/DAPP_VERSION=$version" deploy/ok-zzz.nsi
    if ($LASTEXITCODE) { throw "NSIS failed ($LASTEXITCODE)" }
} finally {
    Pop-Location
}

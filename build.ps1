param([string]$Python = ".\.venv\Scripts\python.exe")

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $PSScriptRoot "build\cache"
    New-Item -ItemType Directory -Force -Path "build\release", "dist" | Out-Null
    $info = & $Python -c "import json; from app_info import APP_INFO; print(json.dumps(APP_INFO))"
    if ($LASTEXITCODE) { throw "Cannot load application metadata" }
    $metadata = $info | ConvertFrom-Json
    $version = [version]$metadata.version
    $tuple = "$($version.Major), $($version.Minor), $($version.Build), 0"
    @"
VSVersionInfo(
    ffi=FixedFileInfo(filevers=($tuple), prodvers=($tuple), mask=0x3f,
        flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable('040904b0', [
        StringStruct('CompanyName', '$($metadata.author)'),
        StringStruct('FileDescription', 'BlueIris Overlay Macros'),
        StringStruct('FileVersion', '$version'),
        StringStruct('OriginalFilename', 'BlueIrisOverlayMacros.exe'),
        StringStruct('ProductName', 'BlueIris Overlay Macros'),
        StringStruct('ProductVersion', '$version')
    ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
"@ | Set-Content -LiteralPath 'build\version.txt' -Encoding UTF8

    $versionFile = Join-Path $PSScriptRoot "build\version.txt"
    & $Python -c "from ui_preview import camera_mark; camera_mark(160).save('build/overlay.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128)])"
    if ($LASTEXITCODE) { throw "Cannot create the application icon" }
    $icon = Join-Path $PSScriptRoot "build\overlay.ico"
    $manifest = Join-Path $PSScriptRoot "blueiris.manifest"
    & $Python -m PyInstaller --noconfirm --onefile --console --hide-console hide-early --noupx --name BlueIrisOverlayMacros `
        --version-file $versionFile --specpath build --workpath build\work --distpath build\release `
        --icon $icon --manifest $manifest app.py
    if ($LASTEXITCODE) { throw "PyInstaller failed" }

    $exe = Get-Item -LiteralPath "build\release\BlueIrisOverlayMacros.exe"
    if ($exe.VersionInfo.ProductVersion -ne $metadata.version) { throw "Wrong packaged version" }
    $test = Start-Process -FilePath $exe.FullName -ArgumentList "--self-test" -WindowStyle Hidden -PassThru -Wait
    if ($test.ExitCode -ne 0) { throw "Packaged self-test failed ($($test.ExitCode))" }
    @'
import json
import subprocess
import sys
import zipfile
from pathlib import Path

exe = Path(sys.argv[1])
result = subprocess.run(
    [str(exe), "--sensors", "--demo"], cwd=exe.parent, capture_output=True,
    check=True, timeout=90, creationflags=subprocess.CREATE_NO_WINDOW,
)
if json.loads(result.stdout)["preview"]["overview.txt"] != "Gate Closed | UPS 98%":
    raise SystemExit("Packaged sensor demo failed.")
files = {
    exe.name: exe,
    "README.MD": Path("README.MD"),
    "docs/sensors.md": Path("docs/sensors.md"),
    "examples/sensors/settings.sample.json": Path("examples/sensors/settings.sample.json"),
    "examples/sensors/readings.sample.json": Path("examples/sensors/readings.sample.json"),
}
with zipfile.ZipFile(exe.with_suffix(".zip"), "w", compression=zipfile.ZIP_DEFLATED) as out:
    for name, path in files.items():
        out.write(path, name)
with zipfile.ZipFile(exe.with_suffix(".zip")) as bundle:
    if bundle.namelist() != list(files) or bundle.testzip() is not None:
        raise SystemExit("ZIP validation failed.")
'@ | & $Python -I -B - $exe.FullName
    if ($LASTEXITCODE) { throw "Packaged sensor or archive check failed" }
    Copy-Item -LiteralPath $exe.FullName, "build\release\BlueIrisOverlayMacros.zip" -Destination "dist" -Force
    Get-Item -LiteralPath "dist\BlueIrisOverlayMacros.exe", "dist\BlueIrisOverlayMacros.zip" |
        Select-Object FullName, Length
} finally {
    Pop-Location
}

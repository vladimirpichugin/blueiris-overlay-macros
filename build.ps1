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
    $resources = Join-Path $PSScriptRoot "resources"
    & $Python -m PyInstaller --noconfirm --onefile --windowed --noupx --name BlueIrisOverlayMacros `
        --version-file $versionFile --specpath build --workpath build\work --distpath build\release `
        --add-data "$resources\index.html;resources" --add-data "$resources\app.css;resources" `
        --add-data "$resources\app.js;resources" app.py
    if ($LASTEXITCODE) { throw "PyInstaller failed" }

    $exe = Get-Item -LiteralPath "build\release\BlueIrisOverlayMacros.exe"
    if ($exe.VersionInfo.ProductVersion -ne $metadata.version) { throw "Wrong packaged version" }
    $test = Start-Process -FilePath $exe.FullName -ArgumentList "--self-test" -WindowStyle Hidden -PassThru -Wait
    if ($test.ExitCode -ne 0) { throw "Packaged self-test failed ($($test.ExitCode))" }
    Compress-Archive -LiteralPath $exe.FullName -DestinationPath "build\release\BlueIrisOverlayMacros.zip" -Force
    Copy-Item -LiteralPath $exe.FullName, "build\release\BlueIrisOverlayMacros.zip" -Destination "dist" -Force
    Get-Item -LiteralPath "dist\BlueIrisOverlayMacros.exe", "dist\BlueIrisOverlayMacros.zip" |
        Select-Object FullName, Length
} finally {
    Pop-Location
}

param([switch]$Zip)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (!(Test-Path $python)) {
        py -3.13 -m venv .venv
        if ($LASTEXITCODE) { throw 'Python 3.13 x64 is required for building.' }
    }
    & $python -m pip install -r requirements.txt pyinstaller==6.22.3
    if ($LASTEXITCODE) { throw 'Could not install the build environment.' }
    & $python -m PyInstaller --clean --noconfirm DubStudio.spec
    if ($LASTEXITCODE) { throw 'Packaging failed.' }
    Copy-Item -LiteralPath README.md,THIRD-PARTY.md -Destination dist\DubStudio -Force
    Copy-Item -LiteralPath docs -Destination dist\DubStudio -Recurse -Force
    $demoDocs = New-Item -Type Directory -Path dist\DubStudio\demo -Force
    Copy-Item -LiteralPath demo\README.md,demo\BENCHMARK.md -Destination $demoDocs -Force
    if ($Zip) {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $folder = (Resolve-Path 'dist\DubStudio').Path
        $archive = Join-Path (Split-Path $folder) 'DubStudio-Windows-x64.zip'
        if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive }
        [IO.Compression.ZipFile]::CreateFromDirectory($folder, $archive, [IO.Compression.CompressionLevel]::Optimal, $true)
        Write-Output $archive
    }
    Write-Output (Join-Path $PSScriptRoot 'dist\DubStudio\DubStudio.exe')
} finally { Pop-Location }

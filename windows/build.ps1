# Builds "CSS Surf Panel.exe". Needs nothing but Windows itself:
#   powershell -ExecutionPolicy Bypass -File build.ps1 [-Out <folder>]
param([string]$Out = $PSScriptRoot)
$ErrorActionPreference = 'Stop'
$version = '1.0.4370.26'
$sha256 = '1C0DACAC84B70109B3FD42F90C53A0BA942ABC3A87590D7A4E0CCD86E4A06CF4'

$work = Join-Path ([IO.Path]::GetTempPath()) ('csssurf-' + [Guid]::NewGuid())
New-Item -ItemType Directory $work | Out-Null
try {
    $zip = "$work\webview2.zip"
    [Net.ServicePointManager]::SecurityProtocol = 'Tls12'
    (New-Object Net.WebClient).DownloadFile("https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg", $zip)
    if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha256) { throw 'The WebView2 download does not match its checksum.' }
    Expand-Archive $zip "$work\wv"
    $core = "$work\wv\lib\net462\Microsoft.Web.WebView2.Core.dll"
    $forms = "$work\wv\lib\net462\Microsoft.Web.WebView2.WinForms.dll"
    $loader = "$work\wv\runtimes\win-x64\native\WebView2Loader.dll"

    # The compiler gets local copies, it does not like network paths such as \\wsl.localhost
    Copy-Item "$PSScriptRoot\SurfPanel.cs", "$PSScriptRoot\app.manifest", "$PSScriptRoot\icon.ico" $work
    $exe = "$work\CSS Surf Panel.exe"
    & "$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /warnaserror- "/out:$exe" `
        "/win32icon:$work\icon.ico" "/win32manifest:$work\app.manifest" /r:System.dll /r:System.Core.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll `
        "/r:$core" "/r:$forms" "/resource:$core,Microsoft.Web.WebView2.Core.dll" "/resource:$forms,Microsoft.Web.WebView2.WinForms.dll" `
        "/resource:$loader,WebView2Loader.dll" "$work\SurfPanel.cs"
    if ($LASTEXITCODE) { throw 'Compiling failed.' }
    New-Item -ItemType Directory -Force $Out | Out-Null
    Copy-Item $exe $Out -Force
    Write-Output (Join-Path $Out 'CSS Surf Panel.exe')
} finally { Remove-Item $work -Recurse -Force }

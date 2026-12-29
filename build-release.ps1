<#  Builds the Windows and Android apps and everything a GitHub release needs into .\release.

    A new version for your users:
        powershell -ExecutionPolicy Bypass -File build-release.ps1 -Version 1.5 -Notes "Fixed Instagram albums"
    Only rebuild this version: leave out -Version and -Notes.

    Needs Android Studio and the server's Python environment (run start.ps1 once).  #>
param([string]$Version, [string]$Notes = 'Fixes and improvements.')
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$android = Join-Path $root 'android'
$repo = 'https://github.com/Likhithmessi10/Snapsave'
$utf8 = New-Object System.Text.UTF8Encoding $false
if (-not (Test-Path (Join-Path $android 'signing\snipsave.jks'))) {
    throw 'android\signing is missing. Restore your backup: phones refuse updates signed with a different key.'
}

# Every update needs a higher versionCode, or phones will not see it as newer.
$gradleFile = Join-Path $android 'app\build.gradle'
$before = [IO.File]::ReadAllText($gradleFile)
$code = [int][regex]::Match($before, 'versionCode (\d+)').Groups[1].Value
$current = [regex]::Match($before, "versionName '([^']+)'").Groups[1].Value
if ($Version) {
    if ($Version -notmatch '^\d+(\.\d+){1,2}$') { throw 'Write the version like 1.4 or 1.4.1.' }
    if ([version]$Version -lt [version]$current) { throw "Version $Version is older than the current $current." }
}
if ($Version -and $Version -ne $current) {
    $code++
    $after = $before -replace 'versionCode \d+', "versionCode $code" -replace "versionName '[^']+'", "versionName '$Version'"
    [IO.File]::WriteAllText($gradleFile, $after, $utf8)
} else { $Version = $current }

try {
    if (-not $env:JAVA_HOME -or $env:JAVA_HOME -notlike '*Android Studio*') { $env:JAVA_HOME = Join-Path $env:ProgramFiles 'Android\Android Studio\jbr' }
    & (Join-Path $root 'server\.venv\Scripts\python.exe') (Join-Path $android 'engine\bundle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Packing the engine failed.' }
    & (Join-Path $android 'gradlew.bat') -p $android assembleRelease --console=plain -q --no-daemon
    if ($LASTEXITCODE -ne 0) { throw 'The Android build failed.' }
    & (Join-Path $root 'server\.venv\Scripts\python.exe') (Join-Path $root 'desktop\build.py')
    if ($LASTEXITCODE -ne 0) { throw 'The Windows build failed.' }
} catch {
    [IO.File]::WriteAllText($gradleFile, $before, $utf8)   # a failed build uses up no version
    throw
}

$release = Join-Path $root 'release'
New-Item -ItemType Directory -Force $release | Out-Null
$files = [ordered]@{}
foreach ($kind in @(@('windows', 'Snipsave-Setup.exe'), @('arm64-v8a', 'Snipsave.apk'), @('armeabi-v7a', 'Snipsave-old-phones.apk'))) {
    $file = Join-Path $release $kind[1]
    if ($kind[0] -ne 'windows') { Copy-Item (Join-Path $android "app\build\outputs\apk\release\app-$($kind[0])-release.apk") $file -Force }
    $files[$kind[0]] = [ordered]@{
        url    = "$repo/releases/download/v$Version/$($kind[1])"
        size   = (Get-Item $file).Length
        sha256 = (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
    }
}
$about = [ordered]@{ version = $Version; versionCode = $code; notes = $Notes; files = $files }
[IO.File]::WriteAllText((Join-Path $release 'update.json'), ($about | ConvertTo-Json -Depth 4), $utf8)

$page = "$repo/releases/new?tag=v$Version&title=" + [uri]::EscapeDataString("Snipsave $Version") + '&body=' + [uri]::EscapeDataString($Notes)
Write-Host ''
Write-Host "Snipsave $Version is ready in $release"
Write-Host ''
Write-Host '1. Commit and push your code.'
Write-Host '2. Publish it:  powershell -ExecutionPolicy Bypass -File publish-release.ps1'
Write-Host '   Or open this page, drop in all 4 files from the release folder, and press Publish release:'
Write-Host "   $page"
Write-Host ''
Write-Host 'Both apps offer the update after you publish.'

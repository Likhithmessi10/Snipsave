<#  Publishes what build-release.ps1 built: creates the GitHub release and uploads its four files.
        powershell -ExecutionPolicy Bypass -File publish-release.ps1
    The first run fetches GitHub's command-line tool and asks you to sign in.  #>
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$repo = 'Likhithmessi10/Snipsave'
$release = Join-Path $root 'release'

$gh = (Get-Command gh -ErrorAction SilentlyContinue).Source
if (-not $gh) {
    $folder = Join-Path $root 'desktop\build\gh'
    $gh = Join-Path $folder 'bin\gh.exe'
    if (-not (Test-Path $gh)) {
        [Net.ServicePointManager]::SecurityProtocol = 'Tls12'
        $ProgressPreference = 'SilentlyContinue'
        $latest = Invoke-RestMethod 'https://api.github.com/repos/cli/cli/releases/latest'
        $asset = $latest.assets | Where-Object { $_.name -like '*windows_amd64.zip' }
        New-Item -ItemType Directory -Force $folder | Out-Null
        $zip = Join-Path $folder 'gh.zip'
        Invoke-WebRequest $asset.browser_download_url -OutFile $zip -UseBasicParsing
        if ($asset.digest -ne 'sha256:' + (Get-FileHash $zip).Hash.ToLower()) { Remove-Item $zip; throw 'The GitHub tool arrived damaged. Try again.' }
        Expand-Archive $zip $folder -Force
        Remove-Item $zip
    }
}

# gh and git report problems through exit codes; their messages must not stop the script.
$ErrorActionPreference = 'Continue'
& $gh auth token --hostname github.com *> $null
if ($LASTEXITCODE -ne 0) {
    # "ssh" only keeps gh from replacing Git's own sign-in; nothing here uses SSH.
    & $gh auth login --hostname github.com --git-protocol ssh --web --skip-ssh-key
    if ($LASTEXITCODE -ne 0) { throw 'Signing in to GitHub did not finish.' }
}

$about = [IO.File]::ReadAllText((Join-Path $release 'update.json')) | ConvertFrom-Json
$tag = "v$($about.version)"
$files = @(Join-Path $release 'update.json')
foreach ($file in $about.files.PSObject.Properties.Value) {
    $path = Join-Path $release ($file.url -split '/')[-1]
    if ((Get-FileHash $path).Hash -ne $file.sha256) { throw "$path doesn't match update.json. Run build-release.ps1 again." }
    $files += $path
}
if (& git -C $root status --porcelain) { throw 'Some changes are not committed. Commit and push them first.' }
& git -C $root fetch --quiet origin
$commit = & git -C $root rev-parse HEAD
if ($commit -ne (& git -C $root rev-parse origin/main)) { throw 'Your last commit is not on GitHub yet. Run git push first.' }

$notes = Join-Path $release 'notes.md'
$base = "https://github.com/$repo/releases/download/$tag"
$text = "$($about.notes)`n`n| Your device | Download |`n|---|---|`n| **Windows 10 or 11** | [Snipsave-Setup.exe]($base/Snipsave-Setup.exe) |`n" +
    "| **Android 10 or newer** | [Snipsave.apk]($base/Snipsave.apk) |`n| Older Android phones, if the first one isn't compatible | [Snipsave-old-phones.apk]($base/Snipsave-old-phones.apk) |`n`n" +
    "Already have Snipsave? The app offers this update by itself.`n"
[IO.File]::WriteAllText($notes, $text, (New-Object System.Text.UTF8Encoding $false))

# The optional watermark remover has a release of its own. It has to be there before an app that asks for it.
$cleaner = [IO.File]::ReadAllText((Join-Path $root 'server\app\cleaner.json')) | ConvertFrom-Json
$extra = "cleaner-$($cleaner.version)"
$wanted = @($cleaner.files.PSObject.Properties.Value) + $cleaner.model
$there = & $gh release view $extra --repo $repo --json assets 2>$null
if ($LASTEXITCODE -eq 0) {
    $assets = ($there | ConvertFrom-Json).assets
    foreach ($file in $wanted) {
        if (($assets | Where-Object { $_.name -eq $file.file }).digest -ne "sha256:$($file.sha256)") {
            throw "$($file.file) differs from the one published in $extra. Raise VERSION in cleaner\build.py, build it, then build the apps again."
        }
    }
} else {
    $parts = foreach ($file in $wanted) {
        $path = Join-Path $root "cleaner\dist\$($file.file)"
        if (-not (Test-Path $path) -or (Get-FileHash $path).Hash -ne $file.sha256) { throw "$path is missing or changed. Run cleaner\build.py, then build the apps again." }
        $path
    }
    & $gh release create $extra @parts --repo $repo --target $commit --title "Watermark remover $($cleaner.version)" --latest=false `
        --notes 'The optional watermark remover. Snipsave fetches it by itself when you press Get in Settings, so there is nothing to download here.'
    if ($LASTEXITCODE -ne 0) { throw "Publishing $extra failed." }
}

# gh uploads to a draft first, so nobody sees a release with files missing.
& $gh release create $tag @files --repo $repo --target $commit --title "Snipsave $($about.version)" --notes-file $notes --latest
if ($LASTEXITCODE -ne 0) { throw "Publishing failed. If $tag already exists, build a new version first." }
Write-Host "Snipsave $($about.version) is out. Both apps will now offer it."

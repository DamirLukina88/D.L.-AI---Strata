# Installs everything the demo needs on Windows: dictation, and a voice. Start it through install.bat:
#
#     install.bat               with Ray's own voice, for NON-COMMERCIAL USE ONLY
#     install.bat -FreeVoice    with the voice "john", free for every use
#     install.bat -NoVoice      only the dictation
#
# Everything goes into the folder "downloads" beside this file, and nothing else on the computer is changed. To remove
# it, delete that folder. If something fails, start the script again: finished downloads are kept.
# Only when the path to this folder has special letters, building needs another place for a moment (see Get-BuildFolder).
#
# This is the Windows version of install.sh and fetches the same versions. Two things are different:
#   - Rust is fetched here as well, only for building, and is deleted afterwards. The usual Rust for Windows also needs
#     Microsoft's build tools, which are several gigabytes. The one used here brings its own small linker.
#   - Windows keeps no word lists, so we look for the ones of LibreOffice.
#
# Please keep this file free of special letters: the PowerShell that comes with Windows would misread them.
param([switch]$FreeVoice, [switch]$NoVoice)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue' # the progress bars of Windows PowerShell make everything much slower

# We always install these exact versions, the ones we have tested. A changed file is refused (see "Test-Sum" below).
$tinyasrCommit = 'c2e03f26442ab2e4b9e14c3919a85eede2f86d84'
$modelsCommit = '0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239'
$sourceUrl = "https://raw.githubusercontent.com/dkaraush/tinyasr/$tinyasrCommit"
$modelsUrl = "https://huggingface.co/TelegramMessenger/TinyASR/resolve/$modelsCommit/models"

$rustVersion = '1.98.1-x86_64-pc-windows-gnu'
$rustupUrl = 'https://static.rust-lang.org/rustup/archive/1.29.4/x86_64-pc-windows-gnu/rustup-init.exe'
$rustupSum = '3363f8d4543cb7fc4fccd01acfd3cab48d17d6c2243e4fd8e8cc82db71ad5def'

$piperUrl = 'https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip'
$piperSum = 'f3c58906402b24f3a96d92145f58acba6d86c9b5db896d207f78dc80811efcea'
# Newer versions of these voices need a newer Piper, so this one is fixed as well.
$voicesUrl = 'https://huggingface.co/rhasspy/piper-voices/resolve/a6a610ca99eea18a5730d7db5b46ad129b80d5ac/en/en_US'

$sourceFiles = @('Cargo.toml') +
    ('compat context fbank ffi file kernels lib model no_std_runtime onnx par pool session text tinypar vad zapformer' -split ' ' |
        ForEach-Object { "src/$_.rs" }) +
    ('ffi gemm mod' -split ' ' | ForEach-Object { "src/lid/$_.rs" })
$sourceSum = '0d054268004d5556b312d39c190bff44adc8bf2308ed282d1871d40aa7edb670'

$downloads = Join-Path $PSScriptRoot 'downloads'

# The SHA-256 check sum of one or more files, as if they were one file.
function Get-Sum([string[]]$files) {
    $together = New-Object IO.MemoryStream
    foreach ($file in $files) {
        $bytes = [IO.File]::ReadAllBytes($file)
        $together.Write($bytes, 0, $bytes.Length)
    }
    $together.Position = 0
    $hash = [Security.Cryptography.SHA256]::Create().ComputeHash($together)
    return -join ($hash | ForEach-Object { $_.ToString('x2') })
}

# Stops when a downloaded file is not exactly the one we have tested.
function Test-Sum([string]$sum, [string]$file) {
    if ((Get-Sum $file) -ne $sum) {
        Remove-Item -LiteralPath $file
        throw "This download is damaged or was changed: $file"
    }
}

# Downloads one file, unless it is there already.
function Get-File([string]$address, [string]$file) {
    if (Test-Path -LiteralPath $file) { return }
    curl.exe --fail --silent --show-error --location --retry 2 --output "$file.part" $address
    if ($LASTEXITCODE -ne 0) { throw "This could not be downloaded: $address" }
    Move-Item -LiteralPath "$file.part" -Destination $file # only a complete file gets its real name
}

# Unpacks a .gz file, and removes it.
function Expand-Gz([string]$packed, [string]$file) {
    $from = New-Object IO.Compression.GZipStream([IO.File]::OpenRead($packed), [IO.Compression.CompressionMode]::Decompress)
    $to = [IO.File]::Create("$file.part")
    try { $from.CopyTo($to) } finally { $to.Dispose(); $from.Dispose() }
    Move-Item -LiteralPath "$file.part" -Destination $file
    Remove-Item -LiteralPath $packed
}

# Copies a word list as UTF-8, the only kind of text the recognizer reads. The German one of LibreOffice is older.
function Copy-WordList([string]$from, [string]$to) {
    $latin = [Text.Encoding]::GetEncoding('iso-8859-1')
    $isOld = $latin.GetString([IO.File]::ReadAllBytes("$from.aff")) -match '(?m)^SET ISO8859-1\s*$'
    foreach ($ending in 'aff', 'dic') {
        if ($isOld) {
            $text = $latin.GetString([IO.File]::ReadAllBytes("$from.$ending")) -replace '(?m)^SET ISO8859-1', 'SET UTF-8'
            [IO.File]::WriteAllText("$to.$ending", $text, (New-Object Text.UTF8Encoding $false))
        } else {
            Copy-Item -LiteralPath "$from.$ending" -Destination "$to.$ending"
        }
    }
}

function Install-Everything {
    # First we look for everything that is missing, so that nobody has to start again and again.
    $missing = @()
    if ($env:OS -ne 'Windows_NT') { $missing += 'Windows: on Linux, use ./install.sh' }
    elseif (-not [Environment]::Is64BitOperatingSystem) { $missing += 'a 64-bit Windows' }
    $node = Get-Command node -ErrorAction SilentlyContinue
    if ($node) { & $node.Source -e 'const [a, b] = process.versions.node.split(String.fromCharCode(46)); process.exit(a > 24 || (a == 24 && b >= 12) ? 0 : 1)' }
    if (-not $node -or $LASTEXITCODE -ne 0) { $missing += 'Node 24.12 or newer: https://nodejs.org' }
    if (-not (Get-Command curl.exe -ErrorAction SilentlyContinue)) { $missing += 'curl, which comes with Windows 10 (since 2018) and 11' }
    if ($missing) { throw "Please install this first, and then start install.bat again:`n  - " + ($missing -join "`n  - ") }

    foreach ($folder in 'tinyasr\src\lid', 'models\words', 'bin', 'voices') {
        New-Item -ItemType Directory -Force -Path (Join-Path $downloads $folder) | Out-Null
    }

    Write-Host '1/5  TinyASR, the speech recognition (source code)'
    foreach ($file in $sourceFiles) { Get-File "$sourceUrl/$file" "$downloads\tinyasr\$file" }
    if ((Get-Sum ($sourceFiles | ForEach-Object { "$downloads\tinyasr\$_" })) -ne $sourceSum) {
        throw "TinyASR's source is not the version we tested. Delete downloads\tinyasr and try again."
    }

    Write-Host '2/5  Models for English, Croatian and German (108 MB)'
    # Where each file comes from, and its check sum.
    $models = [ordered]@{
        "$sourceUrl/models/silero_vad.onnx.gz" = '4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13'
        "$modelsUrl/tinylid.bin.gz" = '40237963d6012b31ac8a62a3efe887f0a1a1a07ed6dd99bf0b3e48b739029876'
        "$modelsUrl/en-ru-uk.tzf.gz" = '5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53'
        "$modelsUrl/bg-sr-hr-bs-sl-mk.tzf.gz" = '5a0818f88129b4ca15a6e5684901329a056661d9b8b8025d69ac8bb242d9d189'
        "$modelsUrl/fr-de.tzf.gz" = 'bad824503ae2250abab9004e36e863746e540209e01200a2294314e185a6b226'
    }
    foreach ($address in $models.Keys) {
        $packed = Join-Path "$downloads\models" ($address -split '/')[-1]
        $file = $packed -replace '\.gz$', ''
        if (Test-Path -LiteralPath $file) { continue }
        Get-File $address $packed
        Test-Sum $models[$address] $packed
        Expand-Gz $packed $file
    }

    Write-Host '3/5  Word lists'
    # They help to notice when the wrong language was heard. We use the ones of LibreOffice, and do not download any.
    $libreOffice = Join-Path $env:ProgramFiles 'LibreOffice\share\extensions'
    $lists = [ordered]@{ en_US = 'dict-en\en_US'; hr_HR = 'dict-hr\hr_HR'; de_DE = 'dict-de\de_DE_frami' }
    foreach ($language in $lists.Keys) {
        $from = Join-Path $libreOffice $lists[$language]
        $to = "$downloads\models\words\$language"
        if (Test-Path -LiteralPath "$to.dic") { continue } # found earlier, or put there by hand
        if ((Test-Path -LiteralPath "$from.dic") -and (Test-Path -LiteralPath "$from.aff")) { Copy-WordList $from $to }
        else { Write-Host "     No word list for $language. It works without, but may mix up languages more often (see README.md)." }
    }

    if (Test-Recognizer) { Write-Host '4/5  The recognizer is built already' }
    else {
        Write-Host '4/5  Building the recognizer (this fetches Rust, 160 MB, and deletes it afterwards)'
        Build-Recognizer
    }

    if ($NoVoice) { Write-Host '5/5  No voice, as you wished' } else { Install-Voice }
    Write-Host 'Done. Start with: start.bat'
}

# Whether the recognizer is there, and newer than everything it is built from.
function Test-Recognizer {
    $program = Get-Item -LiteralPath "$downloads\bin\voice-recognizer.exe" -ErrorAction SilentlyContinue
    if (-not $program) { return $false }
    $parts = Get-ChildItem -LiteralPath "$PSScriptRoot\recognizer", "$downloads\tinyasr" -Recurse -File
    return -not ($parts | Where-Object { $_.LastWriteTime -gt $program.LastWriteTime })
}

# The folder for building. Rust's small linker cannot handle letters such as umlauts or Chinese characters in a path. If
# there are any in ours, for example in the name of the user, we build in the folder that Windows has for all programs.
function Get-BuildFolder {
    if ($downloads -match '^[\x20-\x7E]+$') { return "$downloads\build" }
    return Join-Path $env:ProgramData 'strata-voice-assistant-build'
}

# Fetches Rust into our own folder, builds the recognizer with it, and removes it again. A Rust that is installed on this
# computer is neither used nor changed.
function Build-Recognizer {
    $program = "$downloads\bin\voice-recognizer.exe"
    $build = Get-BuildFolder
    $rust = "$build\rust"
    New-Item -ItemType Directory -Force -Path $rust | Out-Null
    Get-File $rustupUrl "$rust\rustup-init.exe"
    Test-Sum $rustupSum "$rust\rustup-init.exe"

    $before = @{}
    $ours = @{
        CARGO_HOME = "$rust\cargo"; RUSTUP_HOME = "$rust\rustup"; RUSTUP_TOOLCHAIN = $rustVersion
        RUSTUP_INIT_SKIP_PATH_CHECK = 'yes'
        # The compiler has a remark about TinyASR's code that helps nobody here, so its remarks are switched off. Errors still show.
        RUSTFLAGS = '--cap-lints allow'
    }
    foreach ($name in $ours.Keys) {
        $before[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $ours[$name])
    }
    try {
        & "$rust\rustup-init.exe" -y --quiet --no-modify-path --profile minimal --default-toolchain $rustVersion
        if ($LASTEXITCODE -ne 0) { throw 'Rust could not be fetched. The lines above say why.' }
        & "$rust\cargo\bin\cargo.exe" build --release --locked --quiet --manifest-path "$PSScriptRoot\recognizer\Cargo.toml" --target-dir "$build\target"
        if ($LASTEXITCODE -ne 0) { throw 'The recognizer could not be built. The lines above say why.' }
    } finally {
        foreach ($name in $ours.Keys) { [Environment]::SetEnvironmentVariable($name, $before[$name]) }
    }
    Copy-Item -LiteralPath "$build\target\release\voice-recognizer.exe" -Destination $program -Force
    Remove-Item -LiteralPath $build -Recurse -Force # only needed while building
}

# Fetches Piper and one voice.
function Install-Voice {
    $voice = if ($FreeVoice) { 'john' } else { 'hfc_male' }
    Write-Host "5/5  Piper and the voice `"$voice`" (90 MB)"
    if (-not $FreeVoice) {
        Write-Host "     Ray's voice is for NON-COMMERCIAL USE ONLY (CC BY-NC-SA 4.0)."
        Write-Host '     For any other use: install.bat -FreeVoice'
    }
    if (-not (Test-Path -LiteralPath "$downloads\piper\piper.exe")) {
        Get-File $piperUrl "$downloads\piper.zip"
        Test-Sum $piperSum "$downloads\piper.zip"
        Expand-Archive -LiteralPath "$downloads\piper.zip" -DestinationPath $downloads -Force
        Remove-Item -LiteralPath "$downloads\piper.zip"
    }
    $sums = @{
        'en_US-hfc_male-medium.onnx' = 'd11e403a02bdf5a670c877b3dc56e0e1c8cece6fb30289586314dffdc0a78cb0'
        'en_US-hfc_male-medium.onnx.json' = 'f66847424aed0bf99ecbb5d7cfde47c0a906f426a0daf7c46f305e7d21afd886'
        'en_US-john-medium.onnx' = '789c6c875726e627ddee93d51d8727859abe9c091c3d141591f4b83c2072e988'
        'en_US-john-medium.onnx.json' = 'af60f177b6b550f3d7a302720c0fb89e7f94a82b5dca464775ef63b1c69ba09a'
    }
    foreach ($file in "en_US-$voice-medium.onnx", "en_US-$voice-medium.onnx.json") {
        Get-File "$voicesUrl/$voice/medium/$file" "$downloads\voices\$file"
        Test-Sum $sums[$file] "$downloads\voices\$file"
    }
}

try {
    Install-Everything
} catch {
    Write-Host ''
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}

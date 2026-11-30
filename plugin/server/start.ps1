# Start the Fairy Goodmothers server with uv and a Python that uv manages, so the volunteer installs nothing.
# uv comes from PATH, from Claude Desktop's own copy, from our cache, or is downloaded once: the same version and
# SHA-256 checksums Claude Desktop pins. Nothing may print to stdout: it carries the MCP messages.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$version = '0.9.7'
$cache = Join-Path $env:LOCALAPPDATA 'Fairy Goodmothers'

function Find-Uv {
    $onPath = Get-Command uv.exe -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    $desktop = Join-Path $env:APPDATA 'Claude\uv-runtime'
    if (Test-Path $desktop) {
        $found = Get-ChildItem -Path $desktop -Filter uv.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    $mine = Join-Path $cache "uv-$version\uv.exe"
    if (Test-Path $mine) { return $mine }
    if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
        $asset = 'uv-aarch64-pc-windows-msvc'; $sum = '4482ad2544544e1966b6d933d38e27368ce0307739d293322c10459f698a1629'
    } else {
        $asset = 'uv-x86_64-pc-windows-msvc'; $sum = '5d250c32d3604e28dbe18dc65c668ff628c53e00dde2c642576e831e4a60da64'
    }
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString())
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $zip = Join-Path $tmp 'uv.zip'
        Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/astral-sh/uv/releases/download/$version/$asset.zip" -OutFile $zip
        if ((Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $sum) {
            throw "the uv download didn't match its checksum"
        }
        Expand-Archive -Path $zip -DestinationPath $tmp
        New-Item -ItemType Directory -Force -Path (Split-Path $mine) | Out-Null
        Copy-Item -Path (Get-ChildItem -Path $tmp -Filter uv.exe -Recurse | Select-Object -First 1).FullName -Destination $mine
    } finally {
        Remove-Item -Recurse -Force -Path $tmp -ErrorAction SilentlyContinue
    }
    return $mine
}

try {
    $uv = Find-Uv
} catch {
    [Console]::Error.WriteLine("fairy-goodmothers: couldn't get uv: $_")
    exit 1
}
$env:UV_PYTHON_PREFERENCE = 'only-managed'  # never a system or Microsoft Store Python
# Start uv without redirecting anything: it inherits this process's stdin and stdout (the MCP pipe).
$info = New-Object System.Diagnostics.ProcessStartInfo
$info.FileName = $uv
$info.Arguments = 'run --quiet --no-project --python 3.12 "' + (Join-Path $PSScriptRoot 'fgm_server.py') + '"'
$info.UseShellExecute = $false
$process = [System.Diagnostics.Process]::Start($info)
$process.WaitForExit()
exit $process.ExitCode

# Start the Fairy Goodmothers server with uv and a Python that uv manages, so the volunteer installs nothing.
# uv comes from PATH, from Claude Desktop's own copy, from our cache, or is downloaded once: the same version and
# SHA-256 checksums Claude Desktop pins. Nothing may print to stdout: it carries the MCP messages.
# Only .NET calls, no cmdlets from modules: a PowerShell 7 module path can hide Windows PowerShell's own cmdlets.
$ErrorActionPreference = 'Stop'
$version = '0.9.7'
# Everything in the user folder, not AppData: when Claude is installed as a packaged app, Windows keeps AppData
# writes private to Claude, and Chrome must be able to start this same Python for the browser connection.
$cache = [IO.Path]::Combine($env:USERPROFILE, '.fairy-goodmothers')
$env:UV_PYTHON_INSTALL_DIR = [IO.Path]::Combine($cache, 'python')
$env:UV_CACHE_DIR = [IO.Path]::Combine($cache, 'uv-cache')

function Find-Uv {
    foreach ($dir in ($env:PATH -split ';')) {
        if ($dir -and [IO.File]::Exists([IO.Path]::Combine($dir, 'uv.exe'))) { return [IO.Path]::Combine($dir, 'uv.exe') }
    }
    $desktop = [IO.Path]::Combine($env:APPDATA, 'Claude', 'uv-runtime')
    if ([IO.Directory]::Exists($desktop)) {
        foreach ($found in [IO.Directory]::GetFiles($desktop, 'uv.exe', [IO.SearchOption]::AllDirectories)) { return $found }
    }
    $mine = [IO.Path]::Combine($cache, 'uv', $version, 'uv.exe')
    if ([IO.File]::Exists($mine)) { return $mine }
    if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
        $asset = 'uv-aarch64-pc-windows-msvc'; $sum = '4482ad2544544e1966b6d933d38e27368ce0307739d293322c10459f698a1629'
    } else {
        $asset = 'uv-x86_64-pc-windows-msvc'; $sum = '5d250c32d3604e28dbe18dc65c668ff628c53e00dde2c642576e831e4a60da64'
    }
    $tmp = [IO.Path]::Combine([IO.Path]::GetTempPath(), [Guid]::NewGuid().ToString())
    [void][IO.Directory]::CreateDirectory($tmp)
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $zip = [IO.Path]::Combine($tmp, 'uv.zip')
        [Net.WebClient]::new().DownloadFile("https://github.com/astral-sh/uv/releases/download/$version/$asset.zip", $zip)
        $stream = [IO.File]::OpenRead($zip)
        try {
            $bytes = [Security.Cryptography.SHA256]::Create().ComputeHash($stream)
        } finally {
            $stream.Dispose()
        }
        $hash = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
        if ($hash -ne $sum) { throw "the uv download didn't match its checksum" }
        [void][Reflection.Assembly]::LoadWithPartialName('System.IO.Compression.FileSystem')
        $unpacked = [IO.Path]::Combine($tmp, 'x')
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $unpacked)
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($mine))
        [IO.File]::Copy([IO.Path]::Combine($unpacked, 'uv.exe'), $mine, $true)
    } finally {
        try { [IO.Directory]::Delete($tmp, $true) } catch { }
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
$info = [Diagnostics.ProcessStartInfo]::new()
$info.FileName = $uv
$info.Arguments = 'run --quiet --no-project --python 3.12 "' + [IO.Path]::Combine($PSScriptRoot, 'fgm_server.py') + '"'
$info.UseShellExecute = $false
$process = [Diagnostics.Process]::Start($info)
$process.WaitForExit()
exit $process.ExitCode

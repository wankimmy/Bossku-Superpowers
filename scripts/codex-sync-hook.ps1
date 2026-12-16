# Managed by BosskuAI (`bossku hooks install`). Codex Stop/SessionEnd wrapper.
# Curated one-way Obsidian export, then continue JSON required by Codex Stop.
$ErrorActionPreference = 'Continue'
# Read and pass the payload as UTF-8: the console code page would turn a non-ASCII project path into '?'.
$utf8 = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = $utf8
$inputJson = ''
# Stop reading when the JSON is complete, after 1 s of silence, or after 2 s in all (Codex allows SessionEnd 3 s): a host that keeps the pipe open would hold us forever.
try {
  $buffer = New-Object System.IO.MemoryStream
  $stdin = [Console]::OpenStandardInput()
  $chunk = New-Object byte[] 65536
  $clock = [Diagnostics.Stopwatch]::StartNew()
  while ($clock.ElapsedMilliseconds -lt 2000) {
    $read = $stdin.ReadAsync($chunk, 0, $chunk.Length)
    if (-not $read.Wait(1000) -or $read.Result -le 0) { break }
    $buffer.Write($chunk, 0, $read.Result)
    $inputJson = $utf8.GetString($buffer.ToArray()).TrimStart([char]0xFEFF)
    if ($inputJson.TrimEnd().EndsWith('}')) { try { $null = $inputJson | ConvertFrom-Json; break } catch {} }
  }
} catch {}
# Always pipe something: without it bossku would inherit the open pipe and wait on it a second time.
if (-not $inputJson.Trim()) { $inputJson = '{}' }
function Invoke-BosskuSyncHook {
  if (Get-Command bossku -ErrorAction SilentlyContinue) {
    $inputJson | & bossku sync-hook | Out-Null
    return
  }
  $py = Get-Command python -ErrorAction SilentlyContinue
  if (-not $py) { $py = Get-Command python3 -ErrorAction SilentlyContinue }
  if ($py) {
    $inputJson | & $py.Source -m bossku sync-hook | Out-Null
  }
}
try { Invoke-BosskuSyncHook } catch {}
[Console]::Out.WriteLine('{"continue": true}')
[Console]::Out.Flush()
# A read that is still waiting would keep this process alive. Only then: this exit costs PowerShell 5.1 two seconds.
if ($read -and -not $read.IsCompleted) { [Environment]::Exit(0) }

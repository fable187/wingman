# LM Studio's server logs record every request in full, including Wingman's screenshots
# (as base64 image data), what you said, and the replies. This removes any log holding image data.
# start.bat runs it when Wingman starts and again when it closes.
$logs = Join-Path $env:USERPROFILE ".lmstudio\server-logs"
if (-not (Test-Path $logs)) { return }
$n = 0
Get-ChildItem $logs -Recurse -File -Filter *.log | ForEach-Object {
    if (Select-String -Path $_.FullName -Pattern 'data:image' -SimpleMatch -Quiet) {
        try { Remove-Item $_.FullName -Force -ErrorAction Stop }
        catch { Clear-Content $_.FullName -Force -ErrorAction SilentlyContinue }  # today's log may be open by LM Studio
        $n++
    }
}
if ($n) { Write-Output "Purged $n LM Studio log file(s) containing screenshots." }

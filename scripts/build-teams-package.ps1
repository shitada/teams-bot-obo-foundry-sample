param(
    [Parameter(Mandatory = $true)]
    [string]$BotAppId,

    [Parameter(Mandatory = $true)]
    [string]$BotAppFqdn,

    [string]$OutputZip = "teams-manifest\teams-app.zip"
)

$ErrorActionPreference = "Stop"

$workDir = Join-Path $env:TEMP ("teams-pkg-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $workDir -Force | Out-Null

try {
    # Render manifest.json from template
    $template = Get-Content -Path "teams-manifest\manifest.template.json" -Raw -Encoding UTF8
    $manifest = $template.Replace("{{BOT_APP_ID}}", $BotAppId).Replace("{{BOT_APP_FQDN}}", $BotAppFqdn)
    Set-Content -Path (Join-Path $workDir "manifest.json") -Value $manifest -Encoding UTF8

    # Generate valid 192x192 color.png and 32x32 outline.png using Python stdlib (no Pillow needed)
    $pyScript = @"
import struct, zlib, sys

def write_png(path, width, height, rgba):
    raw = b"".join(b"\x00" + bytes(rgba) * width for _ in range(height))
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)

write_png(sys.argv[1], 192, 192, (0, 120, 212, 255))
write_png(sys.argv[2], 32, 32, (255, 255, 255, 255))
"@
    $colorPng = Join-Path $workDir "color.png"
    $outlinePng = Join-Path $workDir "outline.png"
    $pyScript | python - $colorPng $outlinePng

    if (Test-Path $OutputZip) {
        Remove-Item $OutputZip -Force
    }
    Compress-Archive -Path (Join-Path $workDir "*") -DestinationPath $OutputZip
    Write-Host "Generated Teams app package: $OutputZip" -ForegroundColor Green
} finally {
    Remove-Item -Recurse -Force $workDir -ErrorAction SilentlyContinue
}

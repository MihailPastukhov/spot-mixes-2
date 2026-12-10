# One-time Spotify login without Python (works with Windows Smart App Control).
# Paste these lines into PowerShell, or run:  powershell -ExecutionPolicy Bypass -File login.ps1
# Prints nothing secret: the token goes straight to the clipboard.

$id     = Read-Host "Spotify Client ID"
$secret = Read-Host "Spotify Client Secret"
$redirect = "http://127.0.0.1:8888/callback"
$scope = "user-follow-read user-library-read playlist-read-private playlist-read-collaborative playlist-modify-private playlist-modify-public"

Start-Process ("https://accounts.spotify.com/authorize?response_type=code&client_id=$id" +
  "&redirect_uri=" + [uri]::EscapeDataString($redirect) +
  "&scope=" + [uri]::EscapeDataString($scope) + "&show_dialog=true")

Write-Host "Agree in the browser. The page will then fail to load - that is expected."
$url  = Read-Host "Paste the FULL address from the browser address bar"
$code = [regex]::Match($url, 'code=([^&]+)').Groups[1].Value
if (-not $code) { Write-Host "No code found in that address." -ForegroundColor Red; return }

$basic = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("${id}:${secret}"))
$token = Invoke-RestMethod -Method Post -Uri "https://accounts.spotify.com/api/token" `
  -Headers @{ Authorization = "Basic $basic" } `
  -Body @{ grant_type = "authorization_code"; code = $code; redirect_uri = $redirect }

$token | Add-Member -NotePropertyName expires_at -NotePropertyValue 0
$token | Add-Member -NotePropertyName authorized_at -NotePropertyValue ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
$token | ConvertTo-Json -Compress | Set-Clipboard
Write-Host "Done. Token copied to clipboard - paste it into the SPOTIFY_TOKEN_CACHE secret." -ForegroundColor Green

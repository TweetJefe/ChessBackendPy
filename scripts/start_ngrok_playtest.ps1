param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$ngrok = Join-Path $root '.local/tools/ngrok/ngrok.exe'
$envFile = Join-Path $root '.local/docker/compose.env'
$pidFile = Join-Path $root '.local/docker/ngrok.pid'
function Set-GameAddress([string]$Address) {
    $settings = [System.IO.File]::ReadAllText($envFile)
    $line = "PUBLIC_GAME_SERVER_URL=$Address"
    if ($settings -match '(?m)^PUBLIC_GAME_SERVER_URL=') {
        $settings = [regex]::Replace($settings, '(?m)^PUBLIC_GAME_SERVER_URL=[^\r\n]*', $line)
    } else { $settings = $settings.TrimEnd() + [Environment]::NewLine + $line + [Environment]::NewLine }
    [System.IO.File]::WriteAllText($envFile,$settings,[System.Text.UTF8Encoding]::new($false))
}
Push-Location $root
try {
    if ($Stop) {
        if (Test-Path -LiteralPath $pidFile) {
            $ngrokProcessId = [int]([System.IO.File]::ReadAllText($pidFile))
            $process = Get-Process -Id $ngrokProcessId -ErrorAction SilentlyContinue
            if ($process -and $process.Path -eq $ngrok) { Stop-Process -Id $ngrokProcessId }
        }
        Set-GameAddress 'wss://localhost:8443/ws'
    } else {
        if (-not (Test-Path -LiteralPath $ngrok)) { throw 'ngrok отсутствует в .local/tools/ngrok/ngrok.exe' }
        $tunnels = @()
        try { $tunnels = @((Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 2).tunnels) } catch {}
        $tunnel = $tunnels | Where-Object { $_.config.addr -eq 'https://localhost:8443' -and $_.public_url -like 'https://*' } | Select-Object -First 1
        if (-not $tunnel) {
            if ($tunnels.Count -gt 0) { throw 'Порт 4040 занят другим туннелем ngrok. Закройте его или используйте другую конфигурацию.' }
            $process = Start-Process -FilePath $ngrok -ArgumentList @('http','https://localhost:8443','--host-header=localhost','--inspect=false','--log=stdout','--log-format=json') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $root '.local/docker/ngrok.stdout.log') -RedirectStandardError (Join-Path $root '.local/docker/ngrok.stderr.log') -PassThru
            [System.IO.File]::WriteAllText($pidFile,[string]$process.Id)
            $deadline = [DateTime]::UtcNow.AddSeconds(25)
            while (-not $tunnel -and [DateTime]::UtcNow -lt $deadline) {
                Start-Sleep -Milliseconds 250
                try { $tunnel = (Invoke-RestMethod 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 2).tunnels | Where-Object { $_.config.addr -eq 'https://localhost:8443' -and $_.public_url -like 'https://*' } | Select-Object -First 1 } catch {}
                if ($process.HasExited) { throw 'ngrok завершился. Проверьте .local/docker/ngrok.stderr.log' }
            }
            if (-not $tunnel) { throw 'ngrok не выдал публичный адрес за 25 секунд.' }
        }
        $public = $tunnel.public_url.TrimEnd('/')
        Set-GameAddress ($public.Replace('https://','wss://') + '/ws')
        [System.IO.File]::WriteAllText((Join-Path $root '.local/docker/playtest-url.txt'),$public)
        Write-Output "Адрес плейтеста: $public"
    }
    & docker compose --env-file $envFile up -d --no-deps --wait backend
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось применить адрес игрового сервера.' }
} finally { Pop-Location }

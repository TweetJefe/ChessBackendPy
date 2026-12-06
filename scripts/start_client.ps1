param(
    [string]$ClientRoot = (Join-Path $env:USERPROFILE 'IdeaProjects/Moba Chess'),
    [string]$BackendUrl = 'https://localhost:8443',
    [string]$JavaHome
)
$ErrorActionPreference = 'Stop'
$backendRoot = Split-Path $PSScriptRoot -Parent
$trustStore = Join-Path $backendRoot '.local/docker/client-truststore.p12'
$backendUri = [Uri]$BackendUrl
$localTls = $backendUri.IsLoopback
if ($localTls -and -not (Test-Path -LiteralPath $trustStore)) { throw 'Сначала выполните local_compose.py init --java-home <JDK21>.' }
if (-not $JavaHome) {
    $jdk = Get-ChildItem -LiteralPath (Join-Path $env:USERPROFILE '.jdks') -Directory |
        Where-Object Name -Like '*21*' | Sort-Object Name -Descending | Select-Object -First 1
    if ($jdk) { $JavaHome = $jdk.FullName }
}
if (-not $JavaHome) { throw 'Укажите -JavaHome с путём к JDK 21.' }
$previousJavaHome = $env:JAVA_HOME
$previousPath = $env:PATH
Push-Location $ClientRoot
try {
    $env:JAVA_HOME = $JavaHome
    $env:PATH = (Join-Path $JavaHome 'bin') + ';' + $env:PATH
    $gradleArguments = @(':client-libgdx:run', "-PbackendUrl=$BackendUrl")
    if ($localTls) { $gradleArguments += "-PtrustStore=$trustStore" }
    & './gradlew.bat' @gradleArguments
    if ($LASTEXITCODE -ne 0) { throw 'Клиент завершился с ошибкой.' }
} finally {
    Pop-Location
    $env:JAVA_HOME = $previousJavaHome
    $env:PATH = $previousPath
}

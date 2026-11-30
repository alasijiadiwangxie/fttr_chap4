$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../../..')).Path
Push-Location -LiteralPath $repoRoot
try {
    $work = Join-Path $repoRoot 'target/ca-review-261129'
    New-Item -ItemType Directory -Force -Path (Join-Path $work 'classes') | Out-Null
    if (!(Test-Path -LiteralPath 'target/classes/edu/suda/fttr/App.class')) {
        & mvn -q -DskipTests compile
        if ($LASTEXITCODE -ne 0) { throw 'Java compilation failed' }
    }
    if (!$env:JAVA_HOME) { throw 'Set JAVA_HOME to a JDK before reproducing' }
    & "$env:JAVA_HOME/bin/javac.exe" -encoding UTF-8 -cp target/classes -d "$work/classes" "$PSScriptRoot/ReviewProbe.java"
    if ($LASTEXITCODE -ne 0) { throw 'Review probe compilation failed' }
    & python -B "$PSScriptRoot/run_sim_probes.py"
    if ($LASTEXITCODE -ne 0) { throw 'Cross-boundary simulation failed' }
    & "$env:JAVA_HOME/bin/java.exe" -cp "$work/classes;target/classes" edu.suda.fttr.simulator.ReviewProbe
    if ($LASTEXITCODE -ne 0) { throw 'Java review probe failed' }
    & "$env:JAVA_HOME/bin/java.exe" -cp "$work/classes;target/classes" edu.suda.fttr.simulator.ReviewProbe "$work/alpha.properties"
    if ($LASTEXITCODE -ne 0) { throw 'Alpha configuration probe failed' }
    foreach ($probe in @('review_python.py','probe_drain.py','probe_formal_energy.py')) {
        & python -B (Join-Path $PSScriptRoot $probe)
        if ($LASTEXITCODE -ne 0) { throw "Review probe failed: $probe" }
    }
} finally {
    Pop-Location
}

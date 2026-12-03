param(
    [ValidatePattern('^(latest|v?[0-9]+\.[0-9]+\.[0-9]+)$')]
    [string]$Version = 'latest'
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$Version = $Version.ToLowerInvariant().TrimStart('v')
$ref = if ($Version -eq 'latest') { 'main' } else { "v$Version" }
if (Test-Path -LiteralPath 'songmirror') { throw 'Choose a folder without an existing songmirror directory.' }
docker compose version | Out-Null
if ($LASTEXITCODE) { throw 'Docker Compose is required.' }
$containers = docker ps -a --format '{{.Names}}'
if ($LASTEXITCODE) { throw 'Could not connect to Docker.' }
if ($containers -contains 'songmirror') {
    throw 'A SongMirror container already exists. Manage it from its existing installation.'
}
$registry = 'ghcr.io/ahnafnafee/songmirror'
if ($Version -eq 'latest') {
    $image = "${registry}:latest"
    docker pull $image
    if ($LASTEXITCODE) { throw 'Could not pull the latest SongMirror image.' }
} else {
    if (Get-Command git -CommandType Application -ErrorAction SilentlyContinue) {
        # The peeled ref sorts last for annotated tags.
        $tags = @(git ls-remote --exit-code --sort=refname https://github.com/ahnafnafee/songmirror.git "refs/tags/$ref" "refs/tags/$ref^{}")
        if ($LASTEXITCODE -eq 0 -and $tags.Count) { $ref = ($tags[-1] -split '\s+')[0] }
    }
    if ($ref -eq "v$Version") {
        $ref = (Invoke-RestMethod "https://api.github.com/repos/ahnafnafee/songmirror/commits/refs/tags/$ref").sha
    }
    if ($ref -cnotmatch '^[a-f0-9]{40}$') { throw 'Invalid release commit.' }
    $image = "${registry}:sha-$($ref.Substring(0, 7))"
    docker pull $image
    $revision = if ($LASTEXITCODE -eq 0) {
        $labels = docker image inspect --format '{{json .Config.Labels}}' $image | ConvertFrom-Json
        $labels.'org.opencontainers.image.revision'
    }
    if ($revision -ne $ref) {
        $image = "songmirror:git-$ref"
        docker build --label "org.opencontainers.image.revision=$ref" -t $image "https://github.com/ahnafnafee/songmirror.git#$ref"
        if ($LASTEXITCODE) { throw 'Could not build the requested SongMirror release.' }
    }
}
$manifestUrl = "https://raw.githubusercontent.com/ahnafnafee/songmirror/$ref/docker-compose.yml"
$dir = New-Item -ItemType Directory -Path (Join-Path (Get-Location) 'songmirror')
$previousImage = $env:SONGMIRROR_IMAGE
Push-Location -LiteralPath $dir.FullName
try {
    New-Item -ItemType Directory -Path data, downloads | Out-Null
    Invoke-WebRequest -UseBasicParsing $manifestUrl -OutFile compose.yaml
    $env:SONGMIRROR_IMAGE = $image
    Set-Content -LiteralPath .env -Value "SONGMIRROR_IMAGE=$env:SONGMIRROR_IMAGE" -Encoding ascii
    # Docker Desktop can expose new Windows directories as root-owned inside Linux.
    docker run --rm --user 0:0 --cap-drop ALL --cap-add CHOWN --entrypoint chown `
        --mount "type=bind,src=$($dir.FullName)/data,dst=/data" `
        --mount "type=bind,src=$($dir.FullName)/downloads,dst=/music" `
        $image 1000:1000 /data /music
    if ($LASTEXITCODE) { throw 'Could not prepare the new data and downloads directories.' }
    docker compose -f compose.yaml up --pull never --no-build -d --wait --wait-timeout 180
    if ($LASTEXITCODE) { throw 'Docker Compose could not start SongMirror. Inspect the installation with docker compose logs.' }
    Write-Output 'Open http://localhost:8888. Manage the installation from the songmirror directory.'
} finally {
    $env:SONGMIRROR_IMAGE = $previousImage
    Pop-Location
}

# Manual alternative to the GitHub Actions deployment. Run after `terraform apply`, with the
# three images already in ECR under $ImageTag.
#   .\scripts\deploy-k8s.ps1 -ImageTag <commit sha> [-Fps 20]
param (
    [Parameter(Mandatory = $true)][string]$ImageTag,
    [string]$Fps = "5"
)

$ErrorActionPreference = "Stop"
$kedaVersion = "2.21.2"  # keep in step with .github/workflows/deploy.yaml
Set-Location (Split-Path -Parent $PSScriptRoot)

function Assert-Ok([string]$step) {
    if ($LASTEXITCODE -ne 0) { throw "$step failed" }
}

foreach ($tool in @("aws", "terraform", "kubectl", "helm", "python")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not in PATH" }
}

$config = terraform -chdir=infrastructure/terraform output -json deploy_config | ConvertFrom-Json
Assert-Ok "Reading Terraform outputs"
foreach ($entry in $config.PSObject.Properties) {
    Set-Item -Path "env:$($entry.Name)" -Value $entry.Value
}
$env:IMAGE_TAG = $ImageTag
$env:FPS = $Fps

aws eks update-kubeconfig --name $env:EKS_CLUSTER --region $env:AWS_REGION
Assert-Ok "Configuring kubectl"

python scripts/render_manifests.py rendered
Assert-Ok "Rendering manifests"

helm upgrade --install keda keda --repo https://kedacore.github.io/charts --version $kedaVersion `
    --namespace keda --create-namespace --wait --timeout 5m
Assert-Ok "Installing KEDA"

kubectl apply -f rendered/
Assert-Ok "Applying manifests"

foreach ($deployment in @("inference-service", "consumer-service", "frame-publisher")) {
    kubectl rollout status "deployment/$deployment" --timeout=5m
    Assert-Ok "Rollout of $deployment"
}
kubectl get pods

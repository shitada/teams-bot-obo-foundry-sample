param(
    [Parameter(Mandatory = $true)]
    [string]$SubscriptionId,

    [Parameter(Mandatory = $true)]
    [string]$TenantId,

    [string]$ResourceGroup = "rg-teams-obo-foundry",

    [string]$Location = "eastus2",

    [string]$BaseName = "tbof",

    [string]$EnvFile = ".env.deploy"
)

$ErrorActionPreference = "Stop"

az account set --subscription $SubscriptionId

if (-not (Test-Path $EnvFile)) {
    Write-Host "Env file $EnvFile not found. Running scripts\setup-entra.ps1..." -ForegroundColor Yellow
    & .\scripts\setup-entra.ps1 -TenantId $TenantId -OutputEnvFile $EnvFile
}

# Load .env.deploy
$envMap = @{}
Get-Content $EnvFile | ForEach-Object {
    if ($_ -match "^([^#=]+)=(.*)$") {
        $envMap[$matches[1].Trim()] = $matches[2].Trim()
    }
}

Write-Host "=== 1. Creating Resource Group $ResourceGroup ($Location) ===" -ForegroundColor Cyan
az group create --name $ResourceGroup --location $Location | Out-Null

Write-Host "=== 2. Deploying Bicep Infrastructure ===" -ForegroundColor Cyan
$deployRaw = az deployment group create `
    --resource-group $ResourceGroup `
    --template-file infra\main.bicep `
    --parameters `
        location=$Location `
        baseName=$BaseName `
        entraTenantId=$TenantId `
        botAppClientId=$($envMap["BOT_APP_CLIENT_ID"]) `
        botAppClientSecret=$($envMap["BOT_APP_CLIENT_SECRET"]) `
        authModuleClientId=$($envMap["AUTH_MODULE_CLIENT_ID"]) `
        authModuleClientSecret=$($envMap["AUTH_MODULE_CLIENT_SECRET"]) `
        apimSharedSecret=$($envMap["APIM_SHARED_SECRET"]) `
    -o json
if ($LASTEXITCODE -ne 0) { throw "Bicep deployment failed." }
$deployJson = $deployRaw | ConvertFrom-Json

$outputs = $deployJson.properties.outputs
$acrName = $outputs.acrName.value
$acrServer = $outputs.acrLoginServer.value
$authAppName = $outputs.authOboAppName.value
$botAppName = $outputs.botAppName.value
$botAppFqdn = $outputs.botAppFqdn.value
$foundryId = $outputs.foundryAccountId.value
$foundryEndpoint = $outputs.foundryProjectEndpoint.value
$apimResponsesUrl = $outputs.apimResponsesUrl.value

Write-Host "=== 3. Building & Pushing Container Images via ACR Build ===" -ForegroundColor Cyan
$tag = Get-Date -Format "yyyyMMddHHmmss"
az acr build --registry $acrName --image "auth-obo-module:$tag" --no-logs apps\auth-obo-module
if ($LASTEXITCODE -ne 0) { throw "ACR build for auth-obo-module failed." }
az acr build --registry $acrName --image "bot-app:$tag" --no-logs apps\bot-app
if ($LASTEXITCODE -ne 0) { throw "ACR build for bot-app failed." }

Write-Host "=== 4. Updating Container Apps to ACR Images ===" -ForegroundColor Cyan
az containerapp registry set --name $authAppName --resource-group $ResourceGroup --server $acrServer --identity system | Out-Null
az containerapp update --name $authAppName --resource-group $ResourceGroup --image "$acrServer/auth-obo-module:$tag" | Out-Null

az containerapp registry set --name $botAppName --resource-group $ResourceGroup --server $acrServer --identity system | Out-Null
az containerapp update --name $botAppName --resource-group $ResourceGroup --image "$acrServer/bot-app:$tag" | Out-Null

Write-Host "=== 5. Assigning 'Azure AI User' RBAC Role to Signed-in User on Foundry ===" -ForegroundColor Cyan
$signedInOid = az ad signed-in-user show --query id -o tsv
# Built-in role: Azure AI User (53ca6127-db72-4b80-b1b0-d745d6d5456d)
az role assignment create `
    --assignee-object-id $signedInOid `
    --assignee-principal-type User `
    --role "53ca6127-db72-4b80-b1b0-d745d6d5456d" `
    --scope $foundryId | Out-Null

Write-Host "=== 6. Creating Microsoft Foundry Agent (Code Interpreter Tool) ===" -ForegroundColor Cyan
python scripts\create-foundry-agent.py --project-endpoint $foundryEndpoint --agent-name "teams-obo-agent" --model "gpt-4.1"

Write-Host "=== 7. Building Teams App Package ===" -ForegroundColor Cyan
& .\scripts\build-teams-package.ps1 -BotAppId $envMap["BOT_APP_CLIENT_ID"] -BotAppFqdn $botAppFqdn

Write-Host "`n=== Deployment Complete ===" -ForegroundColor Green
Write-Host "Bot Endpoint:          https://$botAppFqdn/api/messages"
Write-Host "APIM Responses URL:    $apimResponsesUrl"
Write-Host "Foundry Project URL:   $foundryEndpoint"
Write-Host "Teams App Package:     teams-manifest\teams-app.zip"

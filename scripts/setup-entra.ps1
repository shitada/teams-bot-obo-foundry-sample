param(
    [Parameter(Mandatory = $true)]
    [string]$TenantId,

    [string]$Prefix = "teams-obo-foundry",

    [string]$OutputEnvFile = ".env.deploy"
)

$ErrorActionPreference = "Stop"

# Microsoft Teams Desktop & Web official client IDs for SSO pre-authorization
$TeamsDesktopClientId = "1fec8e78-bce4-4aaf-ab1b-5451cc387264"
$TeamsWebClientId     = "5e3ce6c0-2b1f-4285-8d4b-75ee78787346"

Write-Host "=== 1. Resolving Azure AI / Microsoft Foundry Resource App (https://ai.azure.com) ===" -ForegroundColor Cyan
$aiSpJson = az ad sp list --filter "servicePrincipalNames/any(c:c eq 'https://ai.azure.com')" --query "[0]" -o json | ConvertFrom-Json
if (-not $aiSpJson) {
    # Fallback: well-known Azure Machine Learning / Foundry first-party appId
    $aiSpJson = az ad sp show --id "18a66f5f-dbdf-4c17-9dd7-1634712a9cbe" -o json 2>$null | ConvertFrom-Json
}
if (-not $aiSpJson) {
    throw "Could not find https://ai.azure.com service principal in tenant $TenantId."
}
$foundryResourceAppId = $aiSpJson.appId
$foundryScopeId = ($aiSpJson.oauth2PermissionScopes | Where-Object { $_.value -eq "user_impersonation" } | Select-Object -First 1).id
if (-not $foundryScopeId) {
    $foundryScopeId = ($aiSpJson.oauth2PermissionScopes | Select-Object -First 1).id
}
Write-Host "Foundry Resource AppId: $foundryResourceAppId (scopeId: $foundryScopeId)"

Write-Host "`n=== 2. Creating App B: Auth/OBO Module API ===" -ForegroundColor Cyan
$authDisplayName = "$Prefix-auth-obo"
$authApp = az ad app create `
    --display-name $authDisplayName `
    --sign-in-audience AzureADMyOrg `
    -o json | ConvertFrom-Json
$authAppId = $authApp.appId
$authObjId = $authApp.id
$authScopeId = [guid]::NewGuid().ToString()

$authPatchBody = @{
    identifierUris = @("api://$authAppId")
    api = @{
        requestedAccessTokenVersion = 2
        oauth2PermissionScopes = @(
            @{
                id = $authScopeId
                adminConsentDescription = "Allow the Teams Bot to call the Auth/OBO Module on behalf of the signed-in user."
                adminConsentDisplayName = "Access Auth/OBO Module as user"
                userConsentDescription = "Allow the Teams Bot to access the Auth/OBO Module on your behalf."
                userConsentDisplayName = "Access Auth/OBO Module"
                isEnabled = $true
                type = "User"
                value = "access_as_user"
            }
        )
    }
    requiredResourceAccess = @(
        @{
            resourceAppId = $foundryResourceAppId
            resourceAccess = @(
                @{
                    id = $foundryScopeId
                    type = "Scope"
                }
            )
        }
    )
} | ConvertTo-Json -Depth 10 -Compress

$tmpAuthPatch = New-TemporaryFile
Set-Content -Path $tmpAuthPatch -Value $authPatchBody -Encoding UTF8
az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$authObjId" --headers "Content-Type=application/json" --body "@$tmpAuthPatch" | Out-Null
Remove-Item $tmpAuthPatch -Force

az ad sp create --id $authAppId | Out-Null
$authSecret = (az ad app credential reset --id $authAppId --display-name "obo-secret" --years 1 --query password -o tsv)
Write-Host "App B (Auth/OBO) AppId: $authAppId"

Write-Host "`n=== 3. Creating App A: Teams Bot Application ===" -ForegroundColor Cyan
$botDisplayName = "$Prefix-bot-app"
$botApp = az ad app create `
    --display-name $botDisplayName `
    --sign-in-audience AzureADMyOrg `
    --web-redirect-uris "https://token.botframework.com/.auth/web/redirect" `
    -o json | ConvertFrom-Json
$botAppId = $botApp.appId
$botObjId = $botApp.id
$botScopeId = [guid]::NewGuid().ToString()

$botPatchBody = @{
    identifierUris = @("api://botid-$botAppId")
    api = @{
        requestedAccessTokenVersion = 2
        oauth2PermissionScopes = @(
            @{
                id = $botScopeId
                adminConsentDescription = "Allow Teams to acquire an SSO token for the Bot on behalf of the user."
                adminConsentDisplayName = "Access Teams Bot as user"
                userConsentDescription = "Allow Teams to sign you in to the Bot."
                userConsentDisplayName = "Access Teams Bot"
                isEnabled = $true
                type = "User"
                value = "access_as_user"
            }
        )
    }
    requiredResourceAccess = @(
        @{
            resourceAppId = $authAppId
            resourceAccess = @(
                @{
                    id = $authScopeId
                    type = "Scope"
                }
            )
        }
    )
} | ConvertTo-Json -Depth 10 -Compress

$tmpBotPatch = New-TemporaryFile
Set-Content -Path $tmpBotPatch -Value $botPatchBody -Encoding UTF8
az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$botObjId" --headers "Content-Type=application/json" --body "@$tmpBotPatch" | Out-Null
Remove-Item $tmpBotPatch -Force

$botPreAuthBody = @{
    api = @{
        preAuthorizedApplications = @(
            @{ appId = $TeamsDesktopClientId; delegatedPermissionIds = @($botScopeId) },
            @{ appId = $TeamsWebClientId;     delegatedPermissionIds = @($botScopeId) }
        )
    }
} | ConvertTo-Json -Depth 6 -Compress

$tmpBotPreAuth = New-TemporaryFile
Set-Content -Path $tmpBotPreAuth -Value $botPreAuthBody -Encoding UTF8
az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$botObjId" --headers "Content-Type=application/json" --body "@$tmpBotPreAuth" | Out-Null
Remove-Item $tmpBotPreAuth -Force

az ad sp create --id $botAppId | Out-Null
$botSecret = (az ad app credential reset --id $botAppId --display-name "bot-secret" --years 1 --query password -o tsv)
Write-Host "App A (Teams Bot) AppId: $botAppId"

Write-Host "`n=== 4. Pre-authorizing App A on App B ===" -ForegroundColor Cyan
$preAuthBody = @{
    api = @{
        preAuthorizedApplications = @(
            @{ appId = $botAppId; delegatedPermissionIds = @($authScopeId) }
        )
    }
} | ConvertTo-Json -Depth 6 -Compress

$tmpPreAuth = New-TemporaryFile
Set-Content -Path $tmpPreAuth -Value $preAuthBody -Encoding UTF8
az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$authObjId" --headers "Content-Type=application/json" --body "@$tmpPreAuth" | Out-Null
Remove-Item $tmpPreAuth -Force

Write-Host "`n=== 5. Attempting Admin Consent (best effort) ===" -ForegroundColor Cyan
try {
    az ad app permission admin-consent --id $authAppId 2>$null
    az ad app permission admin-consent --id $botAppId 2>$null
    Write-Host "Admin consent granted for both App A and App B." -ForegroundColor Green
} catch {
    Write-Warning "Admin consent could not be auto-granted. Grant consent in Entra ID Portal if needed."
}

$apimSharedSecret = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")

@"
ENTRA_TENANT_ID=$TenantId
BOT_APP_CLIENT_ID=$botAppId
BOT_APP_CLIENT_SECRET=$botSecret
AUTH_MODULE_CLIENT_ID=$authAppId
AUTH_MODULE_CLIENT_SECRET=$authSecret
APIM_SHARED_SECRET=$apimSharedSecret
"@ | Set-Content -Path $OutputEnvFile -Encoding UTF8

Write-Host "`nSaved Entra ID configuration to $OutputEnvFile (keep secret, gitignored)." -ForegroundColor Green

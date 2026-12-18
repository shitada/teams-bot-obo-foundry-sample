targetScope = 'resourceGroup'

@description('Azure region for resources (Bot Service itself is always global).')
param location string = 'eastus2'

@description('Short prefix for resource names (lowercase alphanumeric/hyphen).')
param baseName string = 'tbof'

@description('Microsoft Entra ID tenant ID.')
param entraTenantId string

@description('Entra ID App A (Teams Bot) Client ID.')
param botAppClientId string

@secure()
@description('Entra ID App A (Teams Bot) Client Secret.')
param botAppClientSecret string

@description('Entra ID App B (Auth/OBO Module) Client ID.')
param authModuleClientId string

@secure()
@description('Entra ID App B (Auth/OBO Module) Client Secret.')
param authModuleClientSecret string

@secure()
@description('Shared secret header X-Auth-Module-Key between APIM and auth-obo-module.')
param apimSharedSecret string

@description('APIM publisher email.')
param apimPublisherEmail string = 'admin@contoso.com'

@description('APIM publisher name.')
param apimPublisherName string = 'Teams OBO Foundry Sample'

@description('APIM SKU (Consumption recommended for fast test provisioning).')
@allowed(['Consumption', 'BasicV2', 'Developer'])
param apimSku string = 'Consumption'

@description('Azure Bot Service OAuth Connection Name.')
param oauthConnectionName string = 'FoundryOboConnection'

@description('Microsoft Foundry Agent name invoked via Responses API.')
param foundryAgentName string = 'teams-obo-agent'

@description('Model deployment name in Microsoft Foundry.')
param foundryModelName string = 'gpt-4.1'

@description('Model version for Foundry deployment.')
param foundryModelVersion string = '2025-04-14'

@description('Initial container image for auth-obo-module (updated after ACR build).')
param authOboImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'

@description('Initial container image for bot-app (updated after ACR build).')
param botAppImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'

var suffix = uniqueString(resourceGroup().id, baseName)
var acrName = toLower(replace('${baseName}acr${suffix}', '-', ''))
var logAnalyticsName = '${baseName}-law-${suffix}'
var acaEnvName = '${baseName}-aca-env-${suffix}'
var authOboAppName = '${baseName}-auth-obo'
var botAppName = '${baseName}-bot-app'
var apimName = '${baseName}-apim-${suffix}'
var botServiceName = '${baseName}-bot-${suffix}'
var foundryAccountName = '${baseName}-foundry-${suffix}'
var foundryProjectName = 'default-project'

// AcrPull built-in role ID
var acrPullRoleId = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: take(acrName, 50)
  location: location
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
  }
}

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: logAnalyticsName
  location: location
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource acaEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: acaEnvName
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
  }
}

// Microsoft Foundry (AIServices with Project Management)
resource foundryAccount 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' = {
  name: foundryAccountName
  location: location
  kind: 'AIServices'
  identity: {
    type: 'SystemAssigned'
  }
  sku: {
    name: 'S0'
  }
  properties: {
    customSubDomainName: foundryAccountName
    allowProjectManagement: true
    publicNetworkAccess: 'Enabled'
  }
}

resource foundryProject 'Microsoft.CognitiveServices/accounts/projects@2025-04-01-preview' = {
  parent: foundryAccount
  name: foundryProjectName
  location: location
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    displayName: 'Teams OBO Foundry Sample Project'
    description: 'Project for Teams Bot SSO + APIM + OBO + Foundry Responses API sample'
  }
}

resource foundryModelDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-04-01-preview' = {
  parent: foundryAccount
  name: foundryModelName
  dependsOn: [
    foundryProject
  ]
  sku: {
    name: 'GlobalStandard'
    capacity: 30
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: foundryModelName
      version: foundryModelVersion
    }
  }
}

var foundryProjectEndpoint = 'https://${foundryAccount.name}.services.ai.azure.com/api/projects/${foundryProject.name}'

// Container App 2: Auth & OBO Module (minReplicas = 1 for low-latency OBO)
resource authOboApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: authOboAppName
  location: location
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    managedEnvironmentId: acaEnv.id
    configuration: {
      ingress: {
        external: true
        targetPort: 8000
        transport: 'http'
      }
      secrets: [
        {
          name: 'auth-module-client-secret'
          value: authModuleClientSecret
        }
        {
          name: 'apim-shared-secret'
          value: apimSharedSecret
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'auth-obo-module'
          image: authOboImage
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: [
            { name: 'ENTRA_TENANT_ID', value: entraTenantId }
            { name: 'AUTH_MODULE_CLIENT_ID', value: authModuleClientId }
            { name: 'AUTH_MODULE_CLIENT_SECRET', secretRef: 'auth-module-client-secret' }
            { name: 'ALLOWED_CALLER_APP_IDS', value: botAppClientId }
            { name: 'ALLOWED_TENANT_IDS', value: entraTenantId }
            { name: 'FOUNDRY_OBO_SCOPES', value: 'https://ai.azure.com/.default' }
            { name: 'APIM_SHARED_SECRET', secretRef: 'apim-shared-secret' }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 3
      }
    }
  }
}

resource authOboAcrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, authOboApp.id, acrPullRoleId)
  scope: acr
  properties: {
    principalId: authOboApp.identity.principalId
    roleDefinitionId: acrPullRoleId
    principalType: 'ServicePrincipal'
  }
}

// Azure API Management
resource apim 'Microsoft.ApiManagement/service@2023-09-01-preview' = {
  name: apimName
  location: location
  sku: {
    name: apimSku
    capacity: apimSku == 'Consumption' ? 0 : 1
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    publisherEmail: apimPublisherEmail
    publisherName: apimPublisherName
  }
}

resource apimNvAuthUrl 'Microsoft.ApiManagement/service/namedValues@2023-09-01-preview' = {
  parent: apim
  name: 'AuthOboModuleUrl'
  properties: {
    displayName: 'AuthOboModuleUrl'
    value: 'https://${authOboApp.properties.configuration.ingress.fqdn}'
    secret: false
  }
}

resource apimNvAuthSecret 'Microsoft.ApiManagement/service/namedValues@2023-09-01-preview' = {
  parent: apim
  name: 'AuthOboSharedSecret'
  properties: {
    displayName: 'AuthOboSharedSecret'
    value: apimSharedSecret
    secret: true
  }
}

resource apimNvFoundryEndpoint 'Microsoft.ApiManagement/service/namedValues@2023-09-01-preview' = {
  parent: apim
  name: 'FoundryProjectEndpoint'
  properties: {
    displayName: 'FoundryProjectEndpoint'
    value: foundryProjectEndpoint
    secret: false
  }
}

resource apimFoundryApi 'Microsoft.ApiManagement/service/apis@2023-09-01-preview' = {
  parent: apim
  name: 'foundry-api'
  properties: {
    displayName: 'Microsoft Foundry Responses API (OBO)'
    path: 'foundry'
    protocols: ['https']
    subscriptionRequired: false
  }
}

resource apimResponsesOp 'Microsoft.ApiManagement/service/apis/operations@2023-09-01-preview' = {
  parent: apimFoundryApi
  name: 'create-response'
  properties: {
    displayName: 'Create Foundry Response'
    method: 'POST'
    urlTemplate: '/responses'
  }
}

resource apimResponsesPolicy 'Microsoft.ApiManagement/service/apis/operations/policies@2023-09-01-preview' = {
  parent: apimResponsesOp
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: loadTextContent('../apim/policies/foundry-responses-policy.xml')
  }
  dependsOn: [
    apimNvAuthUrl
    apimNvAuthSecret
    apimNvFoundryEndpoint
  ]
}

var apimResponsesUrl = '${apim.properties.gatewayUrl}/foundry/responses'

// Container App 1: Teams Bot Application (minReplicas = 1 for Teams 15s sync timeout & cold-start mitigation)
resource botApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: botAppName
  location: location
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    managedEnvironmentId: acaEnv.id
    configuration: {
      ingress: {
        external: true
        targetPort: 3978
        transport: 'http'
      }
      secrets: [
        {
          name: 'bot-app-password'
          value: botAppClientSecret
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'bot-app'
          image: botAppImage
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: [
            // Microsoft 365 Agents SDK settings (read directly by the SDK)
            { name: 'CONNECTIONS__SERVICE_CONNECTION__SETTINGS__CLIENTID', value: botAppClientId }
            { name: 'CONNECTIONS__SERVICE_CONNECTION__SETTINGS__CLIENTSECRET', secretRef: 'bot-app-password' }
            { name: 'CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID', value: entraTenantId }
            { name: 'AGENTAPPLICATION__USERAUTHORIZATION__HANDLERS__FOUNDRY__SETTINGS__AZUREBOTOAUTHCONNECTIONNAME', value: oauthConnectionName }
            { name: 'APIM_RESPONSES_URL', value: apimResponsesUrl }
            { name: 'FOUNDRY_AGENT_NAME', value: foundryAgentName }
            { name: 'FOUNDRY_MODEL', value: foundryModelName }
            { name: 'PORT', value: '3978' }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 3
      }
    }
  }
}

resource botAppAcrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, botApp.id, acrPullRoleId)
  scope: acr
  properties: {
    principalId: botApp.identity.principalId
    roleDefinitionId: acrPullRoleId
    principalType: 'ServicePrincipal'
  }
}

// Azure Bot Service (SingleTenant + Teams Channel + OAuth Connection for Teams SSO)
resource botService 'Microsoft.BotService/botServices@2022-09-15' = {
  name: botServiceName
  location: 'global'
  kind: 'azurebot'
  sku: {
    name: 'F0'
  }
  properties: {
    displayName: 'Teams Foundry OBO Bot'
    endpoint: 'https://${botApp.properties.configuration.ingress.fqdn}/api/messages'
    msaAppType: 'SingleTenant'
    msaAppId: botAppClientId
    msaAppTenantId: entraTenantId
  }
}

resource teamsChannel 'Microsoft.BotService/botServices/channels@2022-09-15' = {
  parent: botService
  name: 'MsTeamsChannel'
  location: 'global'
  properties: {
    channelName: 'MsTeamsChannel'
    properties: {
      isEnabled: true
    }
  }
}

resource botOAuthConnection 'Microsoft.BotService/botServices/connections@2022-09-15' = {
  parent: botService
  name: oauthConnectionName
  location: 'global'
  properties: {
    serviceProviderId: '30dd229c-58e3-4a48-bdfd-91ec48eb906c' // Azure Active Directory v2
    serviceProviderDisplayName: 'Azure Active Directory v2'
    clientId: botAppClientId
    clientSecret: botAppClientSecret
    scopes: 'api://${authModuleClientId}/access_as_user'
    parameters: [
      { key: 'tenantID', value: entraTenantId }
      { key: 'tokenExchangeUrl', value: 'api://botid-${botAppClientId}' }
    ]
  }
}

output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output authOboAppName string = authOboApp.name
output authOboFqdn string = authOboApp.properties.configuration.ingress.fqdn
output botAppName string = botApp.name
output botAppFqdn string = botApp.properties.configuration.ingress.fqdn
output apimName string = apim.name
output apimResponsesUrl string = apimResponsesUrl
output botServiceName string = botService.name
output foundryAccountId string = foundryAccount.id
output foundryAccountName string = foundryAccount.name
output foundryProjectName string = foundryProject.name
output foundryProjectEndpoint string = foundryProjectEndpoint

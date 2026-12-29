// Whole production environment: private network, PostgreSQL without a public
// address, the application behind the HTTPS load balancer, and central logs.
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param name string = 'spinmee'

@description('Application image, for example ghcr.io/regulewicz/bsiaw:<commit>')
param image string

@description('False on the first run: the app cannot start before the database roles and tables exist')
param deployApp bool = true

@description('Database size; the smallest one is sometimes sold out in a region')
param dbSku string = 'Standard_B1ms'

@description('Repository whose main branch may deploy, with the owner and repository IDs that GitHub puts in its OIDC token')
param githubRepository string = 'Regulewicz@215545475/BSiAW@1429961433'

@description('Own domain and its managed certificate; both stay empty until the domain is connected')
param customDomain string = ''
param certificateName string = ''

@secure()
param dbAdminPassword string
@secure()
param dbOwnerPassword string
@secure()
param dbAppPassword string

var dbAdmin = 'spinmee_admin'
var dbName = 'ruletka'
var appsSubnet = '10.20.0.0/27'
var dbSubnet = '10.20.1.0/28'
var caBundle = '/etc/ssl/certs/ca-certificates.crt'
// verify-full checks both the certificate authority and the server name
var dbOptions = '${postgres.properties.fullyQualifiedDomainName}:5432/${dbName}?sslmode=verify-full&sslrootcert=${caBundle}'
// Only these addresses may set X-Forwarded-For: our subnet and the ranges reserved by Container Apps
var trustedProxies = '${appsSubnet},100.100.0.0/17,100.100.128.0/19,100.100.160.0/19,100.100.192.0/19'

// ---- Network ----

resource dbNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${name}-db-nsg'
  location: location
  properties: {
    securityRules: [
      {
        name: 'AllowAppsToPostgres'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: appsSubnet
          sourcePortRange: '*'
          destinationAddressPrefix: dbSubnet
          destinationPortRange: '5432'
        }
      }
      {
        name: 'DenyOtherInbound'
        properties: {
          priority: 4096
          direction: 'Inbound'
          access: 'Deny'
          protocol: '*'
          sourceAddressPrefix: '*'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '*'
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${name}-vnet'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.20.0.0/16'] }
    subnets: [
      {
        name: 'apps'
        properties: {
          addressPrefix: appsSubnet
          delegations: [
            { name: 'apps', properties: { serviceName: 'Microsoft.App/environments' } }
          ]
        }
      }
      {
        name: 'db'
        properties: {
          addressPrefix: dbSubnet
          networkSecurityGroup: { id: dbNsg.id }
          delegations: [
            { name: 'db', properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' } }
          ]
        }
      }
    ]
  }

  resource apps 'subnets' existing = { name: 'apps' }
  resource db 'subnets' existing = { name: 'db' }
}

resource dbZone 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: '${name}.private.postgres.database.azure.com'
  location: 'global'

  resource link 'virtualNetworkLinks' = {
    name: 'vnet'
    location: 'global'
    properties: {
      registrationEnabled: false
      virtualNetwork: { id: vnet.id }
    }
  }
}

// ---- Database ----

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: '${name}-db-${uniqueString(resourceGroup().id)}'
  location: location
  sku: { name: dbSku, tier: startsWith(dbSku, 'Standard_B') ? 'Burstable' : 'GeneralPurpose' }
  properties: {
    version: '17'
    administratorLogin: dbAdmin
    administratorLoginPassword: dbAdminPassword
    storage: { storageSizeGB: 32, autoGrow: 'Disabled' }
    backup: { backupRetentionDays: 7, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: 'Disabled' }
    network: {
      delegatedSubnetResourceId: vnet::db.id
      privateDnsZoneArmResourceId: dbZone.id
      publicNetworkAccess: 'Disabled'
    }
  }
  dependsOn: [dbZone::link]
}

// ---- Application ----

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${name}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    workspaceCapping: { dailyQuotaGb: json('0.1') } // keeps the logs inside the free 5 GB a month
  }
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${name}-env'
  location: location
  properties: {
    vnetConfiguration: { infrastructureSubnetId: vnet::apps.id, internal: false }
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource app 'Microsoft.App/containerApps@2024-03-01' = if (deployApp) {
  name: '${name}-app'
  location: location
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      secrets: [
        { name: 'database-url', value: 'postgresql+psycopg://ruletka_app:${dbAppPassword}@${dbOptions}' }
      ]
      ingress: {
        external: true
        targetPort: 8000
        transport: 'http' // HTTP/1.1, which WebSocket needs
        allowInsecure: false // port 80 only redirects to HTTPS
        customDomains: empty(customDomain) ? [] : [
          {
            name: customDomain
            bindingType: 'SniEnabled'
            certificateId: resourceId('Microsoft.App/managedEnvironments/managedCertificates', environment.name, certificateName)
          }
        ]
      }
    }
    template: {
      containers: [
        {
          name: 'app'
          image: image
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          env: [
            { name: 'DATABASE_URL', secretRef: 'database-url' }
            { name: 'ENVIRONMENT', value: 'production' }
            { name: 'COOKIE_SECURE', value: 'true' }
            { name: 'FORWARDED_ALLOW_IPS', value: trustedProxies }
          ]
          probes: [
            { type: 'Startup', httpGet: { path: '/health', port: 8000 }, periodSeconds: 5, failureThreshold: 12 }
            { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 30 }
          ]
        }
      ]
      // Exactly one instance: the round clock runs in the app and all players share one table
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

// ---- One-off jobs, the only way to reach the private database ----

// Creates the database and its two roles; the only place that uses the administrator
resource dbSetup 'Microsoft.App/jobs@2024-03-01' = {
  name: '${name}-db-setup'
  location: location
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      replicaTimeout: 300
      replicaRetryLimit: 0
      secrets: [
        { name: 'admin-password', value: dbAdminPassword }
        { name: 'owner-password', value: dbOwnerPassword }
        { name: 'app-password', value: dbAppPassword }
        #disable-next-line use-secure-value-for-secure-inputs // a public file, mounted as a secret volume
        { name: 'script', value: loadTextContent('db-setup.sql') }
      ]
    }
    template: {
      containers: [
        {
          name: 'psql'
          image: 'postgres:17-alpine'
          command: ['psql']
          args: ['--no-psqlrc', '--set', 'ON_ERROR_STOP=1', '--file', '/setup/script']
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          env: [
            { name: 'PGHOST', value: postgres.properties.fullyQualifiedDomainName }
            { name: 'PGUSER', value: dbAdmin }
            { name: 'PGDATABASE', value: 'postgres' }
            { name: 'PGSSLMODE', value: 'verify-full' }
            { name: 'PGSSLROOTCERT', value: caBundle }
            { name: 'PGPASSWORD', secretRef: 'admin-password' }
            { name: 'DB_OWNER_PASSWORD', secretRef: 'owner-password' }
            { name: 'DB_APP_PASSWORD', secretRef: 'app-password' }
          ]
          volumeMounts: [{ volumeName: 'setup', mountPath: '/setup' }]
        }
      ]
      volumes: [
        { name: 'setup', storageType: 'Secret', secrets: [{ secretRef: 'script', path: 'script' }] }
      ]
    }
  }
}

// Applies Alembic migrations as the schema owner, never as the application role
resource migrate 'Microsoft.App/jobs@2024-03-01' = {
  name: '${name}-migrate'
  location: location
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      replicaTimeout: 300
      replicaRetryLimit: 0
      secrets: [
        { name: 'migration-url', value: 'postgresql+psycopg://ruletka_owner:${dbOwnerPassword}@${dbOptions}' }
      ]
    }
    template: {
      containers: [
        {
          name: 'migrate'
          image: image
          command: ['alembic', 'upgrade', 'head']
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          env: [{ name: 'MIGRATION_DATABASE_URL', secretRef: 'migration-url' }]
        }
      ]
    }
  }
}

// ---- Deployment identity: GitHub Actions signs in with OIDC, so no password exists ----

resource deployer 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${name}-deployer'
  location: location

  resource github 'federatedIdentityCredentials' = {
    name: 'github-main'
    properties: {
      issuer: 'https://token.actions.githubusercontent.com'
      subject: 'repo:${githubRepository}:ref:refs/heads/main'
      audiences: ['api://AzureADTokenExchange']
    }
  }
}

// GitHub may update only the application and the migration job. It gets no role on the
// db-setup job, whose secrets include the database administrator password.
var appsContributor = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '358470bc-b998-42bd-ab17-a7e34c199c0f')
var jobsContributor = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '4e3d2b60-56ae-4dc6-a233-09c8e5a82e68')

resource deployApplication 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployApp) {
  scope: app
  name: guid(resourceGroup().id, name, 'app')
  properties: {
    principalId: deployer.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: appsContributor
  }
}

resource deployMigrations 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: migrate
  name: guid(resourceGroup().id, name, 'migrate')
  properties: {
    principalId: deployer.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: jobsContributor
  }
}

// On the environment this role only allows reading it and placing apps in it
resource useEnvironment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: environment
  name: guid(resourceGroup().id, name, 'environment')
  properties: {
    principalId: deployer.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: appsContributor
  }
}

output appHost string = '${name}-app.${environment.properties.defaultDomain}'
output staticIp string = environment.properties.staticIp
output databaseHost string = postgres.properties.fullyQualifiedDomainName
output deployerClientId string = deployer.properties.clientId

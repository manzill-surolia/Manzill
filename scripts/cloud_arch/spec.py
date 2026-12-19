"""Network diagram specs (Microsoft Learn style: virtual networks with subnets, private
endpoints to PaaS, captioned service groups) and the flows per page: every hop of a flow is one
connection drawn in the diagram (the flows themselves are not shown).

Blocks: G(...) a captioned group of nodes, V(...) a virtual network / VPC box holding rows of
S(...) subnets (NSG badge) or P(...) plain groups, R(...) the region. A row is a list of blocks
laid out side by side (stacked on phones). Node ids: '<family>.<i>' (data.ATLAS), a starting
point (web, app, phone, office, things, dev), a private endpoint 'pe.<id>' or a second-region
copy 'dr.db' / 'dr.st'."""


def G(label, nodes, kind="band", w=None):
    return {"t": "group", "kind": kind, "label": label, "nodes": nodes, "w": w}


def V(label, rows, w=None, kind="vnet", defer=False):
    return {"t": "box", "kind": kind, "label": label, "rows": rows, "w": w, "defer": defer}


def S(label, nodes, w=None):
    return {"t": "group", "kind": "subnet", "label": label, "nodes": nodes, "w": w}


def E(label, nodes, w=None):
    """endpoints that are not subnets (gateway endpoints, private services access)"""
    return {"t": "group", "kind": "endpoints", "label": label, "nodes": nodes, "w": w}


def P(label, nodes, w=None):
    return {"t": "group", "kind": "plain", "label": label, "nodes": nodes, "w": w}


def R(label, rows):
    return {"t": "box", "kind": "region", "label": label, "rows": rows, "w": None}


ACTORS = G("Customers, partners &amp; teams", ["web", "app", "phone", "office", "things", "dev"], kind="outside")

SPEC = {
"azure": dict(
  pe={"db.0", "db.2", "db.5", "storage.0", "sec.1", "integration.2", "ai.1", "compute.2"},
  pe_word="endpoint",
  rows=[
    [ACTORS],
    [G("On site &middot; warehouse", ["iot.2", "iot.3"], kind="outside", w=2),
     G("Global services", ["network.3", "network.2", "sec.0", "integration.5"], kind="global", w=4)],
    [R("Region: Central India (Pune) &middot; 3 availability zones", [
      [V("Hub virtual network", [[S("GatewaySubnet", ["network.4", "network.5"], w=2), S("AzureFirewallSubnet", ["sec.4"], w=1), P("Hub", ["network.0", "sec.5"], w=2)]])],
      [V("Spoke &middot; shopping platform (peered to hub)", [
         [S("Application Gateway subnet", ["network.1"], w=1), S("API Management subnet", ["integration.1"], w=1)],
         [S("VM subnet &middot; zones 1, 2, 3", ["compute.1"], w=1), S("AKS subnet", ["compute.5"], w=1), S("Container Apps subnet", ["compute.4"], w=1)],
         [S("App Service integration subnet (delegated)", ["compute.2", "compute.3"])],
         [S("Private endpoint subnet", ["pe.compute.2", "pe.db.0", "pe.db.2", "pe.db.5", "pe.storage.0", "pe.sec.1", "pe.integration.2", "pe.ai.1"])]], w=3),
       V("Spoke &middot; ERP (peered to hub)", [[S("ERP subnet", ["compute.0", "storage.2"])], [S("SQL MI subnet (delegated)", ["db.1"])]], w=1, defer=True)],
      [G("Data &amp; secrets", ["db.0", "db.2", "db.3", "db.4", "db.5", "storage.0", "storage.1", "storage.3", "storage.4", "storage.5", "sec.1"])],
      [G("Integration", ["integration.2", "integration.3", "integration.0", "integration.4"], w=1),
       G("IoT", ["iot.1", "iot.0", "iot.5", "iot.4"], w=1)],
      [G("AI", ["ai.1", "ai.0", "ai.3", "ai.4", "ai.5", "ai.2"])],
      [G("Analytics", ["analytics.2", "analytics.3", "analytics.1", "analytics.0", "analytics.4", "analytics.5"])],
      [G("Security", ["sec.2", "sec.3"], w=2), G("Monitoring", ["ops.0", "ops.5", "ops.4"], w=3),
       G("Governance &amp; DevOps", ["ops.3", "ops.2", "ops.1"], w=3)],
    ])],
    [G("Second region: South India (Chennai)", ["dr.db", "dr.st"], kind="dr")],
  ],
  flows=[
   ("Browse &amp; order", [("web", "network.3", "DNS lookup"), ("web", "network.2", "HTTPS"), ("network.2", "network.1", "request"), ("sec.5", "network.1", "guards public IP"), ("network.1", "compute.1", "WAF-checked"), ("compute.1", "sec.0", "token"), ("compute.1", "sec.1", "secret"), ("compute.1", "db.5", "cart"), ("compute.1", "db.0", "order"), ("compute.1", "storage.0", "invoice")],
    "Azure DNS points the shopper at Front Door, which has DDoS protection built in, ends TLS at the nearest edge, applies its WAF and serves cached product images. Dynamic requests cross Microsoft&rsquo;s network to Application Gateway in the platform spoke, whose public IP is covered by DDoS Protection on the network. A VM in the Scale Set (one per zone at least) signs in with its managed identity, reads secrets from Key Vault, checks Redis and writes the order to Azure SQL and the invoice to Blob Storage (geo-zone-redundant), all through private endpoints."),
   ("Use the app", [("app", "network.2", "API call"), ("network.2", "network.1", "API call"), ("network.1", "integration.1", "routed"), ("integration.1", "compute.4", "API call"), ("compute.4", "db.2", "basket"), ("compute.4", "integration.3", "return requested"), ("integration.3", "integration.0", "return workflow")],
    "The app calls APIs: Front Door forwards them through Application Gateway to API Management, deployed inside the spoke, which checks the key and rate limit and calls Container Apps. The basket lives in Cosmos DB. When the shopper asks for a return, the app publishes an Event Grid event that starts a Logic Apps workflow."),
   ("Chat with the assistant", [("web", "network.2", "question"), ("network.2", "network.1", "request"), ("network.1", "compute.2", "WAF-checked"), ("compute.2", "sec.0", "token"), ("compute.2", "ai.1", "prompt"), ("ai.1", "ai.0", "model call"), ("ai.1", "ai.3", "retrieve"), ("ai.3", "storage.0", "product sheets"), ("storage.0", "storage.3", "new PDF"), ("storage.3", "compute.3", "queue trigger"), ("compute.3", "ai.4", "extract"), ("compute.3", "ai.3", "index")],
    "The assistant comes through the same front door as the shop, then reaches an App Service app. Microsoft Foundry runs the agent: it calls an Azure OpenAI model and grounds answers in Foundry IQ (formerly Azure AI Search), which indexes the product sheets in Blob Storage. New seller PDFs are queued; a Function sends each to Document Intelligence and adds the result to the index."),
   ("Call support", [("phone", "integration.5", "Teams Phone number"), ("integration.5", "integration.3", "IncomingCall"), ("integration.3", "compute.4", "IncomingCall"), ("integration.5", "ai.5", "speech to text"), ("compute.4", "ai.1", "caller&rsquo;s words"), ("ai.1", "compute.3", "look up order"), ("compute.3", "db.0", "query")],
    "The support line is a Teams Phone number: through Teams Phone extensibility the call raises an IncomingCall event in Event Grid, and a Container App kept warm answers it with Call Automation, which uses Azure Speech to turn the caller&rsquo;s voice into text for the Foundry agent. A Function looks the order up in Azure SQL; anything the agent cannot answer goes to a person. Since 23 October 2026 new tenants cannot buy Communication Services numbers for phone calls, and standalone Communication Services retires on 30 September 2028."),
   ("Confirm &amp; replicate", [("compute.1", "integration.2", "order placed"), ("integration.2", "compute.3", "message"), ("compute.3", "integration.4", "push"), ("integration.4", "app", "notification"), ("db.0", "dr.db", "geo-replica"), ("storage.0", "dr.st", "GZRS copy")],
    "After the order is saved, the app drops an &ldquo;order placed&rdquo; message on Service Bus instead of making the shopper wait; a Function picks it up and sends the confirmation through Notification Hubs to the shopper&rsquo;s phone. Meanwhile Azure SQL keeps a geo-replica and Blob Storage a geo-zone-redundant copy in Chennai, each with its own private endpoints, so a failover stays private."),
   ("Sellers &amp; office", [("office", "network.5", "private line"), ("office", "network.4", "backup tunnel"), ("network.5", "sec.4", "traffic"), ("network.4", "sec.4", "traffic"), ("sec.4", "network.0", "inspected"), ("network.0", "compute.0", "peering to spoke"), ("compute.0", "storage.2", "disk"), ("compute.0", "db.1", "ERP data"), ("compute.0", "storage.1", "shared drive"), ("office", "sec.0", "staff sign-in")],
    "The office reaches Azure over ExpressRoute, with a site-to-site VPN as backup; both land on gateways in the hub. Azure Firewall inspects the traffic, then peering carries it to the ERP spoke, where the seller and accounting ERP runs on VMs with Managed Disks, its database on SQL Managed Instance and the shared drive on Azure Files. Workloads stay out of the hub; staff sign in with Entra ID."),
   ("Warehouse sensors", [("things", "iot.1", "enrol"), ("things", "iot.2", "readings"), ("iot.2", "iot.1", "gateway enrols"), ("iot.1", "iot.0", "assigned hub"), ("iot.2", "iot.0", "telemetry"), ("things", "iot.3", "machine data"), ("iot.3", "analytics.5", "events"), ("iot.0", "iot.5", "telemetry"), ("analytics.5", "iot.5", "events"), ("iot.5", "compute.3", "hot conveyor"), ("compute.3", "iot.4", "twin update"), ("iot.5", "analytics.4", "history"), ("iot.5", "storage.4", "latest state"), ("iot.0", "ops.0", "device metrics")],
    "Sensors that connect directly enrol through Device Provisioning; the rest talk to an IoT Edge gateway in the warehouse, which enrols itself and forwards their readings. Sorting machines use IoT Operations on site and Event Hubs. Stream Analytics flags a hot conveyor and a Function updates the Digital Twins model; history goes to Data Explorer and the latest state to Table Storage."),
   ("Analytics", [("db.0", "analytics.2", "nightly copy"), ("db.3", "analytics.2", "copy"), ("db.4", "analytics.2", "copy"), ("analytics.2", "storage.5", "raw data"), ("storage.5", "analytics.3", "prepare"), ("storage.5", "analytics.1", "load"), ("analytics.3", "analytics.0", "tables"), ("analytics.1", "analytics.0", "tables"), ("analytics.4", "analytics.0", "sensor history"), ("analytics.3", "ai.2", "training data")],
    "Each night Data Factory copies orders and app data into Data Lake Storage. Databricks and Synapse shape it, Microsoft Fabric serves the sales reports alongside sensor history from Data Explorer, and Machine Learning trains the next sale&rsquo;s demand forecast."),
   ("Release", [("dev", "ops.3", "git push"), ("ops.3", "ops.2", "deploy infra"), ("ops.2", "ops.1", "policy check"), ("ops.3", "compute.5", "roll out"), ("ops.3", "compute.2", "roll out")],
    "A developer merges code; Azure DevOps builds and tests it, deploys the infrastructure from Bicep templates, which Azure Policy checks (Indian regions only, tags present), and rolls the release out to AKS and App Service."),
   ("Watch &amp; defend", [("compute.1", "ops.0", "metrics, logs"), ("compute.5", "ops.0", "metrics, logs"), ("compute.0", "ops.0", "metrics"), ("sec.4", "ops.0", "firewall logs"), ("ops.0", "sec.3", "logs"), ("sec.2", "sec.3", "alerts"), ("sec.3", "integration.0", "playbook"), ("integration.0", "sec.0", "block user"), ("ops.0", "ops.5", "usage"), ("ops.5", "ops.4", "savings")],
    "Everything reports to Azure Monitor, which also drives autoscaling on sale days; outbound traffic from the spokes leaves through Azure Firewall, whose logs join the rest. Sentinel correlates them with Defender for Cloud alerts and runs a Logic Apps playbook that blocks a stolen account in Entra ID. Advisor turns usage into savings shown in Cost Management."),
  ],
),
"aws": dict(
  pe={"storage.0", "db.2", "sec.1"},
  pe_word="endpoint",
  short={   # phone-only box headers (the full ones do not fit 360px)
    "Region: Asia Pacific (Mumbai) ap-south-1 &middot; 3 availability zones": "Region: Mumbai (ap-south-1) &middot; 3 zones",
    "VPC &middot; streaming platform (Transit Gateway attachment)": "VPC &middot; streaming platform (TGW attachment)",
  },
  rows=[
    [ACTORS],
    [G("On site &middot; studio &amp; devices", ["iot.1", "iot.5"], kind="outside", w=2),
     G("Global services", ["network.3", "network.2", "sec.5", "sec.0"], kind="global", w=4)],
    [R("Region: Asia Pacific (Mumbai) ap-south-1 &middot; 3 availability zones", [
      [V("Network hub", [[P("Transit Gateway hub", ["network.6", "network.5", "network.4"])]], kind="hub")],
      [V("VPC &middot; streaming platform (Transit Gateway attachment)", [
         [S("Public subnets", ["network.1"], w=1), S("Private app subnets &middot; AZ a, b, c", ["compute.1", "compute.2", "compute.4", "compute.5", "compute.3"], w=5)],
         [S("Data subnets", ["db.0", "db.3", "db.4", "db.5"], w=4), E("Gateway endpoints &middot; route tables", ["pe.storage.0", "pe.db.2"], w=2), S("Interface endpoints", ["pe.sec.1"], w=1)]])],
      [G("Regional data &amp; security services", ["db.2", "storage.0", "storage.4", "storage.5", "sec.1", "sec.2"])],
      [G("Integration", ["integration.4", "integration.0", "integration.1", "integration.2", "integration.3", "integration.5"])],
      [V("VPC &middot; studio (Transit Gateway attachment)", [[S("Private subnet", ["network.0", "compute.0", "storage.1", "storage.2", "storage.3", "db.1"])]])],
      [G("IoT", ["iot.0", "iot.2", "iot.3", "iot.4"])],
      [G("AI", ["ai.0", "ai.1", "ai.2", "ai.3", "ai.4", "ai.5"])],
      [G("Analytics &amp; event processing", ["analytics.2", "analytics.1", "analytics.3", "analytics.0", "analytics.4", "analytics.5"])],
      [G("Security", ["sec.3", "sec.4"], w=2), G("Monitoring", ["ops.0", "ops.1", "ops.5"], w=3),
       G("Governance &amp; DevOps", ["ops.3", "ops.2", "ops.4"], w=3)],
    ])],
    [G("Second region: Asia Pacific (Hyderabad) ap-south-2", ["dr.db", "dr.st"], kind="dr")],
  ],
  flows=[
   ("Browse &amp; play", [("web", "network.3", "DNS lookup"), ("web", "network.2", "HTTPS"), ("sec.5", "network.2", "filters"), ("network.2", "network.1", "API request"), ("network.1", "compute.1", "request"), ("compute.1", "sec.0", "role"), ("compute.1", "sec.1", "secret"), ("compute.1", "db.3", "session"), ("compute.1", "db.0", "billing"), ("db.0", "sec.2", "key"), ("compute.1", "storage.0", "manifest"), ("storage.0", "network.2", "video chunks")],
    "Route 53 points the viewer at CloudFront, with AWS WAF and Shield filtering at the edge. API calls pass the Application Load Balancer to a service in the Auto Scaling group spread over three zones: it gets credentials from its IAM role, a secret from Secrets Manager through an interface endpoint, the session from ElastiCache and billing from RDS (encrypted with KMS). The video itself streams in chunks from S3, reached privately through a gateway endpoint, out through CloudFront."),
   ("Use the TV app", [("app", "network.2", "API call"), ("network.2", "integration.4", "API call"), ("integration.4", "compute.4", "VPC link"), ("compute.4", "db.2", "watch history"), ("compute.4", "db.4", "catalogue"), ("compute.4", "db.5", "similar titles"), ("db.2", "integration.2", "stream (Pipes)"), ("integration.2", "integration.3", "workflow")],
    "The TV and phone apps call APIs: CloudFront forwards them to API Gateway, which reaches containers on ECS over a VPC link. Watch history lives in DynamoDB (through a gateway endpoint), the catalogue in DocumentDB and &ldquo;because you watched&rdquo; links in Neptune. DynamoDB Streams feed EventBridge Pipes, which start a Step Functions workflow."),
   ("Ask the assistant", [("app", "integration.4", "question"), ("integration.4", "compute.2", "routed"), ("compute.2", "ai.0", "prompt"), ("ai.0", "storage.0", "title metadata"), ("storage.0", "compute.3", "new file"), ("compute.3", "ai.4", "read script"), ("compute.3", "ai.3", "check artwork")],
    "&ldquo;Find me a thriller like the last one&rdquo;: the assistant runs on Elastic Beanstalk behind API Gateway, and Bedrock answers from a knowledge base of title metadata in S3. New files in S3 trigger Lambda, which sends scripts and contracts to Textract and artwork to Rekognition."),
   ("Call support", [("phone", "integration.5", "call"), ("integration.5", "ai.5", "live transcript"), ("integration.5", "compute.3", "contact flow"), ("compute.3", "ai.0", "ask agent"), ("compute.3", "db.2", "look up account")],
    "The support line runs on Amazon Connect. Contact Lens transcribes the call with Transcribe, the contact flow calls Lambda, which asks a Bedrock agent and checks the account in DynamoDB. Anything it cannot solve goes to a person in the Connect queue."),
   ("Notify &amp; replicate", [("compute.1", "integration.0", "view event"), ("integration.0", "compute.3", "message"), ("compute.3", "integration.1", "alert"), ("integration.1", "app", "push"), ("db.0", "dr.db", "replica"), ("storage.0", "dr.st", "replication")],
    "Each play leaves a view event on SQS; Lambda reads it and pushes &ldquo;new episode&rdquo; alerts through SNS to the app. In the background RDS keeps a cross-region read replica and S3 replicates to Hyderabad, so a regional outage costs minutes, not the service."),
   ("Studio &amp; office", [("office", "network.5", "private line"), ("office", "network.4", "backup tunnel"), ("network.5", "network.6", "DX gateway"), ("network.4", "network.6", "IPsec"), ("network.6", "network.0", "attachment"), ("network.0", "compute.0", "studio VPC"), ("compute.0", "storage.1", "disk"), ("storage.1", "storage.5", "backup"), ("compute.0", "storage.3", "file shares"), ("compute.0", "storage.2", "shared files"), ("compute.0", "db.1", "finance data")],
    "The studio reaches AWS over Direct Connect, with a Site-to-Site VPN as backup; both land on Transit Gateway, which routes them into the studio VPC (VPC peering alone is not transitive). Editing and finance servers run on EC2 with EBS volumes backed up by AWS Backup, media shares on FSx and EFS, and the finance database on Aurora."),
   ("Device telemetry", [("things", "iot.5", "runs"), ("iot.5", "iot.0", "MQTT"), ("things", "iot.1", "local gateway"), ("iot.1", "iot.0", "telemetry"), ("iot.1", "iot.2", "equipment data"), ("iot.4", "things", "firmware update"), ("iot.0", "iot.3", "audit"), ("iot.3", "sec.4", "findings"), ("iot.0", "analytics.4", "stream"), ("analytics.4", "analytics.5", "dashboards"), ("iot.0", "ops.0", "IoT metrics")],
    "Streaming devices run FreeRTOS libraries and report playback quality to IoT Core over MQTT; studio gear sends data through an IoT Greengrass gateway to IoT SiteWise. Device Management pushes firmware, Device Defender audits the fleet and reports to Security Hub, and Kinesis carries the stream to OpenSearch dashboards."),
   ("Analytics", [("db.0", "analytics.2", "nightly copy"), ("analytics.2", "storage.0", "data lake"), ("storage.0", "analytics.1", "SQL"), ("storage.0", "analytics.3", "Spark jobs"), ("analytics.3", "analytics.0", "tables"), ("analytics.0", "ai.1", "training data"), ("storage.0", "storage.4", "archive")],
    "Glue copies the night&rsquo;s data into an S3 lake. Athena answers quick questions, EMR runs Spark for Redshift, and SageMaker AI trains the recommendation model, the job Netflix&rsquo;s own Kafka-to-Spark pipeline does. Old data moves to the Glacier classes."),
   ("Release", [("dev", "ai.2", "code help"), ("dev", "ops.3", "git push"), ("ops.3", "ops.2", "deploy"), ("ops.2", "compute.5", "roll out"), ("ops.2", "compute.2", "roll out"), ("ops.2", "ops.4", "recorded")],
    "Engineers code with Amazon Q; CodePipeline builds, tests and deploys through CloudFormation to EKS and Elastic Beanstalk, while AWS Config records every resource it changes."),
   ("Watch &amp; defend", [("compute.1", "ops.0", "metrics"), ("compute.5", "ops.0", "metrics"), ("compute.0", "ops.0", "metrics"), ("ops.0", "integration.1", "alarm"), ("ops.1", "sec.3", "API log"), ("network.0", "sec.3", "flow logs"), ("sec.3", "sec.4", "findings"), ("ops.4", "sec.4", "checks"), ("sec.4", "integration.2", "auto-response"), ("integration.2", "integration.1", "notify"), ("ops.5", "integration.1", "budget alert")],
    "Services report to CloudWatch, which also drives autoscaling at evening peak and raises alarms through SNS. GuardDuty reads CloudTrail, VPC flow logs and DNS logs; Security Hub CSPM gathers its findings with Config checks, and EventBridge triggers the response and notifies the team. A cost budget alerts through SNS too."),
  ],
),
"gcp": dict(
  pe={"db.0", "db.5", "storage.0", "sec.2"},
  pe_word="private access",
  short={   # phone-only box headers (the zone tags under Instance groups still show the zones)
    "GKE &amp; VM subnet &middot; zones a, b, c": "GKE &amp; VM subnet",
  },
  rows=[
    [ACTORS],
    [G("On site &middot; depots", ["iot.5"], kind="outside", w=1),
     G("Global services", ["network.3", "network.1", "network.2", "sec.5", "sec.1"], kind="global", w=5)],
    [R("Region: asia-south1 (Mumbai) &middot; 3 zones", [
      [V("Shared VPC &middot; host project (hub)", [[P("Hub", ["network.0", "network.5", "network.4"])]], kind="hub")],
      [V("Service project &middot; ride platform (Shared VPC)", [
         [S("GKE &amp; VM subnet &middot; zones a, b, c", ["compute.1", "compute.4"], w=2), E("Private services access", ["pe.db.0", "pe.db.5"], w=2), E("Private Google Access", ["pe.storage.0", "pe.sec.2"], w=2)]])],
      [V("Service project &middot; finance (Shared VPC)", [[S("Finance subnet", ["compute.0", "storage.1", "storage.2", "storage.3", "db.1"])]])],
      [G("Serverless", ["compute.2", "compute.3", "compute.5"], w=3), G("Integration", ["integration.3", "integration.0", "integration.1", "integration.2", "integration.4", "integration.5"], w=6)],
      [G("Data &amp; storage services", ["db.0", "db.5", "db.2", "db.3", "db.4", "storage.0", "storage.4", "storage.5", "sec.2", "sec.3"])],
      [G("IoT", ["iot.0", "iot.1", "iot.2", "iot.3", "iot.4"])],
      [G("AI", ["ai.1", "ai.0", "ai.2", "ai.3", "ai.4", "ai.5"])],
      [G("Analytics &middot; surge pricing", ["analytics.5", "analytics.1", "analytics.2", "analytics.0", "analytics.3", "analytics.4"])],
      [G("Security", ["sec.0", "sec.4"], w=2), G("Monitoring", ["ops.0", "ops.1"], w=2),
       G("Governance &amp; DevOps", ["ops.3", "ops.4", "ops.2", "ops.5"], w=4)],
    ])],
    [G("Second region: asia-south2 (Delhi)", ["dr.db", "dr.st"], kind="dr")],
  ],
  flows=[
   ("Book a ride", [("app", "network.3", "DNS lookup"), ("app", "network.1", "HTTPS"), ("sec.5", "network.1", "WAF policy"), ("network.2", "network.1", "cache"), ("network.1", "compute.1", "ride request"), ("compute.1", "sec.0", "service account"), ("compute.1", "sec.2", "secret"), ("compute.1", "db.5", "nearby drivers"), ("compute.1", "db.0", "trip, fare"), ("sec.3", "db.0", "encryption key"), ("compute.1", "storage.0", "receipt")],
    "Cloud DNS returns the global external Application Load Balancer&rsquo;s single anycast IP; Cloud Armor and Cloud CDN are attached to it at Google&rsquo;s edge. The ride request reaches a VM in the managed instance group across three zones, which uses its service account to read secrets, finds nearby drivers in Memorystore through private services access and writes the trip and fare to Cloud SQL (encrypted with a Cloud KMS key) and the receipt to Cloud Storage through Private Google Access."),
   ("Driver app", [("app", "network.1", "API call"), ("network.1", "integration.3", "routed"), ("integration.3", "compute.2", "API call"), ("compute.2", "db.3", "driver status"), ("compute.2", "db.2", "trip state"), ("db.3", "integration.1", "change event"), ("integration.1", "integration.2", "payout workflow")],
    "The driver app calls APIs through the load balancer and Apigee to Cloud Run. Driver status lives in Firestore and trip state in Spanner; a Firestore change raises an Eventarc event that starts the payout workflow."),
   ("Support assistant", [("web", "network.1", "question"), ("network.1", "compute.5", "routed"), ("compute.5", "ai.1", "prompt"), ("ai.1", "ai.2", "search"), ("ai.2", "storage.0", "help articles"), ("storage.0", "compute.3", "new upload"), ("compute.3", "ai.3", "read documents"), ("compute.3", "ai.5", "check photo")],
    "The help assistant runs on App Engine. Gemini answers using Vertex AI Search over help articles in Cloud Storage; new uploads trigger a function that sends driver documents to Document AI and licence photos to the Vision API."),
   ("Call support", [("phone", "integration.5", "call"), ("integration.5", "ai.4", "speech"), ("integration.5", "ai.1", "agent"), ("integration.5", "compute.3", "webhook"), ("compute.3", "db.0", "look up trip")],
    "The support number runs on Customer Engagement Suite. Speech-to-Text turns the call into text, a Gemini-based agent works out the issue (&ldquo;I left my phone in the car&rdquo;), and a webhook to a Cloud Run function looks the trip up in Cloud SQL."),
   ("Confirm &amp; replicate", [("compute.1", "integration.0", "trip booked"), ("integration.0", "compute.3", "message"), ("compute.3", "integration.4", "SMS task"), ("integration.4", "app", "SMS"), ("db.0", "dr.db", "replica"), ("storage.0", "dr.st", "copy")],
    "The booking publishes &ldquo;trip booked&rdquo; to Pub/Sub; a Cloud Run function queues the confirmation SMS in Cloud Tasks, which retries and rate-limits the sends. Cloud SQL keeps a cross-region replica and the buckets a copy in Delhi."),
   ("Operations office", [("office", "sec.1", "staff sign-in"), ("office", "network.5", "private line"), ("office", "network.4", "backup tunnel"), ("network.5", "network.0", "traffic"), ("network.4", "network.0", "traffic"), ("network.0", "compute.0", "finance project"), ("compute.0", "storage.1", "disk"), ("compute.0", "storage.2", "shared files"), ("compute.0", "storage.3", "file shares"), ("compute.0", "db.1", "finance data"), ("compute.0", "storage.4", "backup"), ("office", "storage.5", "old archives"), ("storage.5", "storage.0", "upload")],
    "Staff sign in with Cloud Identity; the office reaches the Shared VPC over Cloud Interconnect, with Cloud VPN as backup. Finance servers run on Compute Engine with Persistent Disk and Backup and DR, shares on Filestore and NetApp Volumes, and the finance database on AlloyDB."),
   ("Driver GPS", [("iot.0", "iot.1", "replaced by"), ("things", "iot.1", "GPS pings"), ("iot.1", "iot.2", "messages"), ("iot.2", "iot.3", "stream"), ("iot.3", "iot.4", "location history"), ("things", "iot.5", "depot data"), ("iot.5", "iot.2", "messages"), ("iot.3", "analytics.0", "trips")],
    "Driver phones send a GPS ping every few seconds. Cloud IoT Core retired in 2023, so a partner MQTT broker hands them to Pub/Sub; depots run Google Distributed Cloud. Dataflow cleans the stream, Bigtable keeps location history and BigQuery the trips."),
   ("Surge pricing", [("analytics.5", "analytics.1", "schedule"), ("db.0", "analytics.1", "trips"), ("analytics.1", "analytics.0", "tables"), ("analytics.1", "db.4", "demand features"), ("storage.0", "analytics.2", "raw files"), ("analytics.2", "analytics.0", "tables"), ("analytics.4", "analytics.0", "catalogue"), ("analytics.0", "analytics.3", "reports"), ("analytics.0", "ai.0", "surge model")],
    "Composer schedules Dataflow jobs that turn trips into demand features in BigQuery and Bigtable; Dataproc handles raw files and Dataplex catalogues it all. Looker shows city reports, and Vertex AI trains the model that sets surge prices."),
   ("Release", [("dev", "ops.3", "git push"), ("ops.3", "ops.4", "release"), ("ops.4", "compute.4", "roll out"), ("ops.4", "compute.2", "roll out"), ("dev", "ops.2", "Terraform"), ("ops.2", "ops.5", "policy check")],
    "Cloud Build tests each merge and Cloud Deploy rolls it out to GKE and Cloud Run; infrastructure goes through Infrastructure Manager, checked by Organization Policy."),
   ("Watch &amp; defend", [("compute.1", "ops.0", "metrics"), ("compute.4", "ops.1", "logs"), ("compute.0", "ops.1", "logs"), ("ops.1", "sec.4", "audit logs"), ("sec.4", "integration.2", "response")],
    "VMs report to Cloud Monitoring, which drives autoscaling at rush hour; GKE, the finance servers and everything else log to Cloud Logging, including Cloud Audit Logs. Security Command Center finds threats and misconfigurations, and a Workflows run carries out the response."),
  ],
),
}

"""Per-page prose for /azure, /aws, /gcp. HTML allowed. Links follow AGENTS.md:
first mention in running text, one link per target per page, plain <a href>.
Links out: DPDP Act (/dpdp-gdpr-iso-27701) here, the other two cloud pages in gen.prose();
/azure adds /azure-storage-redundancy."""

PAGES = {
"azure": dict(
  title="Azure Architecture",
  cloud="Microsoft Azure",
  keywords="Azure architecture, Azure network diagram, Azure reference architecture, hub and spoke, Azure Virtual Network, private endpoints, Azure Front Door, Application Gateway, Azure Firewall, AKS, Azure SQL, Blob Storage, Microsoft Entra ID, Azure Central India, Pune",
  where="Azure&rsquo;s Central India region in Pune",
  hub="a hub network for the shared networking, spoke networks for the workloads, and private endpoints to the platform services",
  why_region="<strong>Why Pune:</strong> Central India has three availability zones, so each tier can be spread over separate buildings, and Azure pairs it with South India in Chennai for <a href=\"/azure-storage-redundancy\">disaster recovery</a>. Keeping both copies in India also keeps customers&rsquo; personal data in the country, the simplest position under India&rsquo;s <a href=\"/dpdp-gdpr-iso-27701\">DPDP Act</a>.",
  sources="<strong>Sources &amp; method.</strong> Service names and descriptions follow Microsoft Learn: <strong>&ldquo;Describe the core architectural components of Azure&rdquo;</strong> (AZ-900), the <strong>Azure products</strong> directory, <strong>&ldquo;Azure regions list&rdquo;</strong> and <strong>&ldquo;Azure region pairs and nonpaired regions&rdquo;</strong>. The network diagram and the choice of services are this page&rsquo;s. Azure renames products often (Azure AD became Microsoft Entra ID, Azure AI Foundry became Microsoft Foundry, Azure AI Search became Foundry IQ, and the AI services now sit &ldquo;in Foundry Tools&rdquo; or &ldquo;in Foundry Models&rdquo;): names are as of December 2026. The example follows the public announcement of the <strong>&ldquo;Microsoft and Flipkart strategic partnership&rdquo;</strong> (2017); everything inside the diagram is illustrative.",
),
"aws": dict(
  title="AWS Architecture",
  cloud="Amazon Web Services",
  keywords="AWS architecture, AWS network diagram, AWS reference architecture, Amazon VPC, Transit Gateway, VPC endpoints, CloudFront, Application Load Balancer, EC2 Auto Scaling, Amazon EKS, Amazon RDS, Amazon S3, IAM, ap-south-1 Mumbai, ap-south-2 Hyderabad",
  where="the Asia Pacific (Mumbai) region",
  hub="a Transit Gateway hub, one VPC per workload, and VPC endpoints to the platform services",
  why_region="<strong>Why Mumbai:</strong> ap-south-1 has three availability zones and the widest choice of services in India, and Hyderabad (ap-south-2, also three zones) is the natural second region. AWS has no fixed region pairs, so the second region is the company&rsquo;s choice. Keeping both copies in India also keeps customers&rsquo; personal data in the country, the simplest position under India&rsquo;s <a href=\"/dpdp-gdpr-iso-27701\">DPDP Act</a>.",
  sources="<strong>Sources &amp; method.</strong> Service names and descriptions follow AWS documentation: the <strong>&ldquo;Overview of Amazon Web Services&rdquo;</strong> whitepaper, <strong>&ldquo;AWS Regions and Availability Zones&rdquo;</strong> and the <strong>AWS Well-Architected Framework</strong>. The network diagram and the choice of services are this page&rsquo;s own. Names are as of December 2026. The Netflix components named come from the <strong>Netflix Technology Blog</strong> and Netflix&rsquo;s open-source projects; the AWS mapping in the diagram is illustrative.",
),
"gcp": dict(
  title="Google Cloud Architecture",
  cloud="Google Cloud",
  keywords="Google Cloud architecture, GCP network diagram, Google Cloud reference architecture, Shared VPC, private services access, Private Google Access, Cloud Load Balancing, Cloud Armor, GKE, Cloud SQL, Cloud Storage, BigQuery, asia-south1 Mumbai, asia-south2 Delhi",
  where="the asia-south1 region in Mumbai",
  hub="a Shared VPC host project for the shared networking, service projects for the workloads, and private access to the platform services",
  why_region="<strong>Why Mumbai:</strong> asia-south1 has three zones and the widest choice of services in India, and Delhi (asia-south2, also three zones) is the natural second region. Google Cloud has no fixed region pairs, so the second region is the company&rsquo;s choice. Keeping both copies in India also keeps customers&rsquo; personal data in the country, the simplest position under India&rsquo;s <a href=\"/dpdp-gdpr-iso-27701\">DPDP Act</a>.",
  sources="<strong>Sources &amp; method.</strong> Service names and descriptions follow Google Cloud documentation: <strong>&ldquo;Google Cloud products&rdquo;</strong>, <strong>&ldquo;Geography and regions&rdquo;</strong>, <strong>&ldquo;Shared VPC overview&rdquo;</strong> and the <strong>&ldquo;IoT Core deprecation&rdquo;</strong> notice. The network diagram and the choice of services are this page&rsquo;s own. Names are as of December 2026. The Uber example follows Uber&rsquo;s and Google&rsquo;s public <strong>2023 announcements</strong> of the move; everything inside the diagram is illustrative.",
),
}

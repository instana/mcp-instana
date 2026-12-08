[← Back to README](../README.md)

# AWS Marketplace Deployment Guide

The IBM Instana Observability MCP Server is published on AWS Marketplace as a **free container image**:

👉 **[IBM Instana Observability MCP Server on AWS Marketplace](https://aws.amazon.com/marketplace/pp/prodview-q2hjdyja2mg5o)**

AWS Marketplace delivers the container image through Amazon ECR. It does not provision infrastructure or install IDE extensions automatically. You run the container in your own environment (local Docker, Amazon ECS, or Amazon EKS) and point your MCP clients to it.

> **Note on Access:** The container image is private and hosted in an AWS Marketplace Amazon ECR registry. It can only be pulled by an AWS account with an active subscription to the listing. If you do not have an AWS account, see [Other ways to get the server](#other-ways-to-get-the-server).

---

## Check the Published Version

1. Open the [AWS Marketplace Listing](https://aws.amazon.com/marketplace/pp/prodview-q2hjdyja2mg5o).
2. Under **Delivery options** → **Version**, view the recommended release (e.g. `IBM Instana MCP Server v.1.0.4`).
3. Expand **Usage information** → **Version release notes** to see what changed in that version.

The image tag matches the release version (e.g. `.../ibm-software/mcp-instana-server:1.0.4`).

---

## Prerequisites

- An **AWS Account** with permissions to subscribe to Marketplace products and pull from ECR.
- An **Instana Instance** (SaaS or self-hosted) with your **Base URL** (e.g. `https://your-tenant.instana.io`).
- An **Instana API Token** with required tool permissions. See [API Token Permissions](PERMISSIONS.md).
- A container runtime: **Docker**, **Amazon ECS**, or **Amazon EKS**.
- For local Docker: **AWS CLI** configured (`aws configure`) with credentials for the subscribed account.

---

## Step-by-Step Deployment

### Step 1: Subscribe to the Listing

1. Sign in to AWS Marketplace with your AWS account.
2. Open the [IBM Instana Observability MCP Server listing](https://aws.amazon.com/marketplace/pp/prodview-q2hjdyja2mg5o).
3. Click **Continue to Subscribe** → **Accept Terms** (Free subscription).
4. Click **Continue to Configuration** / **Launch**.

### Step 2: Retrieve Image URI & ECR Login Command

On the Marketplace Launch page:
1. Set **Delivery Method** to `Container image`.
2. Select the desired **Version** (e.g., `IBM Instana MCP Server v.1.0.4`).
3. Under **Follow the vendor's instructions**, expand **Pull container image** to get your exact ECR authentication command and image URI.

### Step 3: Run the Container

#### Option A: Local Docker

Authenticate your local Docker client to the AWS Marketplace ECR registry in `us-east-1` and pull the image:

```bash
# 1. Log in to AWS Marketplace ECR
aws ecr get-login-password --region us-east-1 \
  | docker login --username AWS --password-stdin 709825985650.dkr.ecr.us-east-1.amazonaws.com

# 2. Set the image URI (copy from Launch page)
IMAGE=709825985650.dkr.ecr.us-east-1.amazonaws.com/ibm-software/mcp-instana-server:1.0.4

# 3. Pull the container
docker pull $IMAGE
```

Run the container using one of two authentication models:

**Model 1: Dynamic Client Credentials (Recommended)**  
Client passes credentials dynamically via HTTP headers (`instana-base-url` and `instana-api-token`):
```bash
docker run --rm -p 8000:8000 $IMAGE
```

**Model 2: Static Container Environment Variables**  
Credentials are set on the container; clients do not need to send headers:
```bash
docker run --rm -p 8000:8000 \
  -e INSTANA_BASE_URL="https://your-tenant.instana.io" \
  -e INSTANA_API_TOKEN="your_instana_api_token" \
  $IMAGE
```

#### Container Environment Variables Reference

| Variable | Required | Default | Description |
| :--- | :---: | :---: | :--- |
| `INSTANA_BASE_URL` | No* | _None_ | Instana tenant URL (e.g. `https://tenant.instana.io`). *Required if not passing `instana-base-url` header. |
| `INSTANA_API_TOKEN` | No* | _None_ | Instana API token with read access. *Required if not passing `instana-api-token` header. |
| `PORT` | No | `8000` | Port the server listens on inside the container. |
| `LOG_LEVEL` | No | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `INSTANA_SSL_VERIFY` | No | `true` | Set to `false` when connecting to self-hosted Instana with self-signed TLS certificates. |
| `INSTANA_CA_BUNDLE` | No | _None_ | Path to custom CA certificate bundle inside the container. |

> **Precedence:** Request headers (`instana-base-url`, `instana-api-token`) always override container environment variables.

---

#### Option B: Amazon ECS

In your ECS Task Definition:
1. Set the container image to the Marketplace ECR URI.
2. Expose container port `8000`.
3. Store `INSTANA_API_TOKEN` in **AWS Secrets Manager** or **SSM Parameter Store** and map it to the container via `secrets`.

```json
{
  "containerDefinitions": [
    {
      "name": "mcp-instana",
      "image": "709825985650.dkr.ecr.us-east-1.amazonaws.com/ibm-software/mcp-instana-server:1.0.4",
      "portMappings": [{ "containerPort": 8000, "protocol": "tcp" }],
      "environment": [
        { "name": "PORT", "value": "8000" },
        { "name": "INSTANA_BASE_URL", "value": "https://your-tenant.instana.io" }
      ],
      "secrets": [
        { "name": "INSTANA_API_TOKEN", "valueFrom": "arn:aws:secretsmanager:us-east-1:123456789012:secret:instana/api-token" }
      ]
    }
  ]
}
```

---

#### Option C: Amazon EKS

Deploy using a Kubernetes `Secret` and `Deployment`:

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: instana-mcp-secret
type: Opaque
stringData:
  INSTANA_API_TOKEN: "your_instana_api_token"
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: mcp-instana
spec:
  replicas: 1
  selector:
    matchLabels:
      app: mcp-instana
  template:
    metadata:
      labels:
        app: mcp-instana
    spec:
      containers:
      - name: mcp-instana
        image: 709825985650.dkr.ecr.us-east-1.amazonaws.com/ibm-software/mcp-instana-server:1.0.4
        ports:
        - containerPort: 8000
        env:
        - name: PORT
          value: "8000"
        - name: INSTANA_BASE_URL
          value: "https://your-tenant.instana.io"
        - name: INSTANA_API_TOKEN
          valueFrom:
            secretKeyRef:
              name: instana-mcp-secret
              key: INSTANA_API_TOKEN
        livenessProbe:
          tcpSocket:
            port: 8000
          initialDelaySeconds: 15
          periodSeconds: 10
```

---

### Step 4: Verify Server Health

The server uses Streamable HTTP transport at `/mcp`. A bare `GET` request returns HTTP `405 Method Not Allowed`, confirming that the server is active:

```bash
curl -i http://localhost:8000/mcp
```

Expected response:
```http
HTTP/1.1 405 Method Not Allowed
content-length: 0
```

Alternatively, test with the official MCP Inspector:
```bash
npx @modelcontextprotocol/inspector http://localhost:8000/mcp
```

---

### Step 5: Connect Your MCP Client

Configure your MCP host client (Claude Desktop, Kiro, Cursor, etc.) using `mcp-remote`:

```json
{
  "mcpServers": {
    "Instana MCP Server": {
      "command": "npx",
      "args": [
        "mcp-remote",
        "http://localhost:8000/mcp",
        "--allow-http",
        "--header", "instana-base-url: https://your-tenant.instana.io",
        "--header", "instana-api-token: your_instana_api_token"
      ]
    }
  }
}
```

*If you configured credentials as container environment variables (Model 2), omit the `--header` arguments.*

For client-specific setup, see:
- [Supported MCP Clients](../README.md#supported-mcp-clients)
- [Amazon Bedrock Guide](mcp-clients/amazon-bedrock.md)

---

### Step 6: Verify with a Prompt

Ask your assistant:
> *"Show me all unhealthy applications in Instana."*

A successful response verifies connectivity across the client, MCP server container, and Instana backend.

---

## Other Ways to Get the Server

If you do not have an AWS account or prefer other deployment methods:

- **PyPI Installation (CLI):** `pip install mcp-instana`. See [Installation Guide](../README.md#option-1-install-from-pypi-recommended).
- **Build Docker Image Locally:** `docker build -t mcp-instana .`. See [Docker Guide](../DOCKER.md).
- **Run from Source:** See [Development Setup](../README.md#option-2-development-installation).

---

## Resources

- [AWS Marketplace Listing](https://aws.amazon.com/marketplace/pp/prodview-q2hjdyja2mg5o)
- [IBM Instana Documentation](https://www.ibm.com/docs/en/instana-observability/1.0.306?topic=apis-mcp-server-instana)
- [Instana Support](https://ibm.biz/instana-support)

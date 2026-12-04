[← Back to README](../README.md)

## AWS Marketplace

The IBM Instana Observability MCP Server is published on AWS Marketplace as a **free container image**:

**[IBM Instana Observability MCP Server](https://aws.amazon.com/marketplace/pp/prodview-q2hjdyja2mg5o)**

AWS Marketplace delivers only the container image. It is not an IDE extension and it does not deploy or host anything for you. You run the image yourself, then point your MCP client at it.

> **The image is private.** It lives in a Marketplace-owned Amazon ECR registry and can only be pulled by an AWS account with an active subscription to the listing. If you do not have an AWS account, see [Other ways to get the server](#other-ways-to-get-the-server).

---

### Check the currently published version

1. Open the [listing page](https://aws.amazon.com/marketplace/pp/prodview-q2hjdyja2mg5o). No sign-in is needed to view it. If the page loads, the listing is live.
2. On the page, find the **Delivery options** / **Version** section. It shows the recommended version, for example `IBM Instana MCP Server v.1.0.4`.
3. Open **Usage information** → **Version release notes** to see what changed in that version.

The image tag is the version. For example, the image `.../ibm-software/mcp-instana-server:1.0.4` is version `1.0.4`.

> The Marketplace version is a separate release number from the `version` in `pyproject.toml`. Use the release notes on the listing to see what a given image contains.

---

### Prerequisites

- An **AWS account**.
- An **Instana instance** (SaaS or self-hosted). The MCP server is free but needs Instana to return data.
- Your **Instana base URL** (for example `https://your-tenant.instana.io`) and an **Instana API token**. See [Permissions](PERMISSIONS.md).
- A place to run the container: local Docker, Amazon ECS, or Amazon EKS (the listing also supports ECS Anywhere and EKS Anywhere).
- For local Docker: Docker and the AWS CLI configured with credentials for the subscribed AWS account.

---

### Step 1: Subscribe

1. Sign in to AWS Marketplace with the AWS account that will pull the image.
2. Open the [listing](https://aws.amazon.com/marketplace/pp/prodview-q2hjdyja2mg5o) and subscribe. There is no software charge.
3. After you subscribe, AWS opens the **Launch IBM Instana Observability MCP Server** page. You can also reach it later from [this link](https://aws.amazon.com/marketplace/launch?ref_=aws_mp_pw&productId=prod-rqw3kuvpdcvs2).

### Step 2: Choose the version on the Launch page

On the Launch page:

1. **Service:** pick where you will run it: **ECS**, **EKS**, **ECS Anywhere**, or **EKS Anywhere / self-managed Kubernetes**. This only tailors the page. For plain local Docker, any choice works.
2. **Delivery method:** **Container image**.
3. **Version:** choose a version. The latest is marked `latest, stable` (for example `IBM Instana MCP Server v.1.0.4 (19 Nov 2026)`). The **Release notes** below it describe that version.
4. Under **Follow the vendor's instructions**, find **Pull container image — optional**. It shows the exact `aws ecr get-login-password` command and the image URI (`CONTAINER_IMAGES=...`) for the version you selected.

The image tag is the version, so the URI changes with each release. Use the URI from this page.

### Step 3: Run the container

#### Local Docker

Run the two commands from **Pull container image** on the Launch page. They authenticate Docker to the Marketplace ECR registry and pull the image. They have this shape:

```bash
aws ecr get-login-password --region us-east-1 \
  | docker login --username AWS --password-stdin 709825985650.dkr.ecr.us-east-1.amazonaws.com

IMAGE=709825985650.dkr.ecr.us-east-1.amazonaws.com/ibm-software/mcp-instana-server:1.0.4   # copy the URI from the Launch page

docker pull $IMAGE
```

Without an active subscription the pull is denied. Then run the image. The server listens on port `8000` and uses the `streamable-http` transport.

```bash
# Option A: credentials are sent by the MCP client as HTTP headers (see Step 5)
docker run --rm -p 8000:8000 $IMAGE

# Option B: credentials are set on the container; clients then do not need to send headers
docker run --rm -p 8000:8000 \
  -e INSTANA_BASE_URL=https://your-tenant.instana.io \
  -e INSTANA_API_TOKEN=your_instana_api_token \
  $IMAGE
```

Optional environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8000` | Port the server listens on inside the container. |
| `INSTANA_SSL_VERIFY` | `true` | Set to `false` if your Instana backend uses a private or self-signed certificate. |

If a request carries `instana-*` headers, they take precedence over the environment variables.

#### Amazon ECS

Create a task definition that uses the image URI, exposes container port `8000`, and sets `INSTANA_BASE_URL` and `INSTANA_API_TOKEN`. Pull the token from AWS Secrets Manager (`secrets`) instead of putting it in plain text.

#### Amazon EKS

Create a `Deployment` and `Service` for the image on port `8000`. Store the token in a Kubernetes `Secret` and inject it with `secretKeyRef`. See the [Kubernetes example](../DOCKER.md#kubernetes-example) for a starting manifest.

### Step 4: Verify the server is up

```bash
# A bare GET returns 405 (the endpoint only accepts POST and DELETE). That means the MCP server is responding.
curl -i http://localhost:8000/mcp
```

### Step 5: Connect your MCP client

Point your client at `http://<host>:8000/mcp`. Example for clients that use `mcp-remote` (Kiro, Claude Desktop, and others):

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

If you set `INSTANA_BASE_URL` and `INSTANA_API_TOKEN` on the container (Option B), drop the two `--header` entries. Client-specific setup is in the [client guides](../README.md). For Amazon Bedrock, see [Amazon Bedrock](mcp-clients/amazon-bedrock.md).

### Step 6: Try it

Ask your assistant something like *"Show me three applications with their health status."* A valid answer means the server, credentials, and client are all connected.

---

### Other ways to get the server

The Marketplace image needs an AWS account. These options do not:

- **Install from PyPI:** `pip install mcp-instana`. See [Installation](../README.md).
- **Build the image yourself:** `docker build -t mcp-instana .` See the [Docker guide](../DOCKER.md).
- **Run from source:** see the [README](../README.md).

### Resources

- [Marketplace listing](https://aws.amazon.com/marketplace/pp/prodview-q2hjdyja2mg5o)
- [Instana MCP Server documentation](https://www.ibm.com/docs/en/instana-observability/1.0.306?topic=apis-mcp-server-instana)
- [GitHub repository](https://github.com/instana/mcp-instana)
- Vendor support: <https://ibm.biz/instana-support>

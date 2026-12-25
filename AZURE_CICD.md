# Phase 3: CI/CD with GitHub Actions → Azure Kubernetes Service (AKS)

This phase builds on Phase 2 ([DEPLOYMENT.md](DEPLOYMENT.md)). Every push to `main` now goes through an automated pipeline that lints and tests the code, builds the container images, pushes them to **Azure Container Registry (ACR)** and deploys them to **Azure Kubernetes Service (AKS)**. It then checks that the new version is healthy, and rolls back automatically if it isn't.

> [!WARNING]
> **Azure is not free.** Following this guide creates resources that are **billed by the hour, even when nobody uses the app**: a VM node, disks, a load balancer, public IP addresses and a container registry. Read [section 2 (Costs)](#2-costs-read-this-first) before you create anything, set a budget alert, and follow [section 12 (Clean up)](#12-clean-up-delete-everything) when you're done. Azure free credits, if you have them, run out, and some of these resources are not covered by "always free" offers.

Phase 2 is unchanged: `k8s/` still deploys to Rancher Desktop exactly as before. Azure-specific changes live in a separate **overlay** (`deploy/aks/`) that reuses those manifests.

---

## Contents

1. [What this phase adds](#1-what-this-phase-adds)
2. [Costs: read this first](#2-costs-read-this-first)
3. [Prerequisites](#3-prerequisites)
4. [Create the Azure resources](#4-create-the-azure-resources)
5. [Secure GitHub → Azure login with OIDC](#5-secure-github--azure-login-with-oidc)
6. [Configure GitHub](#6-configure-github)
7. [The pipeline, stage by stage (for beginners)](#7-the-pipeline-stage-by-stage-for-beginners)
8. [First deployment and verification](#8-first-deployment-and-verification)
9. [Health checks and failure handling](#9-health-checks-and-failure-handling)
10. [Rollback](#10-rollback)
11. [Troubleshooting](#11-troubleshooting)
12. [Clean up (delete everything)](#12-clean-up-delete-everything)
13. [Security notes and next steps](#13-security-notes-and-next-steps)

---

## 1. What this phase adds

```
 developer ── git push ──► GitHub
                              │
             ┌────────────────┴───────────────── GitHub Actions ─────────────────────────────┐
             │ 1. Lint        2. Test              3. Build & push           4. Deploy & verify│
             │ ruff           pytest (offline)     docker build ×2           kubectl apply     │
             │ hadolint       npm run build        tag: sha-<commit>         rollout status    │
             │ kubeconform                         push ──┐                  health checks     │
             └────────────────────────────────────────────┼──────────────────────┬────────────┘
                     OIDC token (no stored password) ─────┤                      │
                                                          ▼                      ▼
   Azure  ┌────────────────────────── Resource group rg-rag-chatbot ─────────────────────────┐
          │  ACR (Basic)                       AKS (Free tier, 1 node)                       │
          │  rag-backend:sha-…   ◄── pull ───  namespace rag-chatbot                         │
          │  rag-frontend:sha-…                  frontend ×2 ─► backend ─► postgres          │
          │                                      Service type LoadBalancer ── public IP ◄── browser
          │  2 managed identities (push / deploy), each trusted only for specific GitHub runs│
          └──────────────────────────────────────────────────────────────────────────────────┘
```

### Files added in this phase

| File | Purpose |
|---|---|
| `.github/workflows/ci-cd-aks.yml` | The pipeline |
| `deploy/aks/kustomization.yaml` | AKS overlay: ACR image names, LoadBalancer Service, version label. Reuses `k8s/` unchanged |
| `backend/ruff.toml` | Python lint rules (used locally and in CI) |
| `AZURE_CICD.md` | This guide |

### What the overlay changes compared to `k8s/`

| Setting | Phase 2 (`k8s/`, Rancher Desktop) | Phase 3 (`deploy/aks/`, AKS) |
|---|---|---|
| Images | `rag-backend:1.1.0` (built locally) | `<acr>.azurecr.io/rag-backend:sha-<commit>` |
| Frontend Service | `NodePort 30080` | `LoadBalancer` (public IP) |
| Namespace object | Created by `kubectl apply -k` | Created once by an admin, so CI needs only namespace-level rights |
| Pod label | (none) | `app.kubernetes.io/version: sha-<commit>` |
| Everything else | ConfigMap, probes, resources, security, PVCs | **Identical** |

---

## 2. Costs: read this first

### What you pay for

Prices vary by region, change over time and depend on your agreement. **Check the [Azure Pricing Calculator](https://azure.microsoft.com/pricing/calculator/) for your region before creating anything.** These resources are billed:

| Resource | Billed how | Notes |
|---|---|---|
| **AKS node VM** (1 × `Standard_B2s` suggested) | Per second while running | Usually the largest item |
| **Node OS disk** | Per month, by size tier | This guide uses a 30 GB disk instead of the 128 GB default |
| **AKS control plane** | Free tier: no charge. Standard/Premium tiers: per cluster-hour | This guide uses `--tier free` (no uptime SLA, fine for learning) |
| **Standard Load Balancer** | Per hour + data processed | AKS creates one for outbound traffic even before you deploy anything |
| **Public IP addresses** (Standard) | Per hour each | One for cluster outbound traffic, one for the app's LoadBalancer Service |
| **Azure Disks for the PVCs** (2) | Per month, by size tier | The backend's 2 Gi and Postgres's 1 Gi are billed at the smallest disk tier. **Still billed when the cluster is stopped** |
| **ACR Basic** | Per day + storage above the included amount | Every commit to `main` adds 2 images: purge old ones ([section 2.3](#23-keep-acr-small)) |
| **Network egress** | Per GB leaving Azure | Small for this app |
| Log Analytics / Container Insights | Per GB ingested | **Not enabled** by this guide. Enabling monitoring can cost more than the cluster itself |
| **OpenAI API** | Per token (billed by OpenAI, not Azure) | Uploads (embeddings) and every question (rerank + answer) |
| **GitHub Actions minutes** | Free for public repos; private repos get included minutes, then pay per minute | Each pipeline run takes several minutes |

As a rough order of magnitude, this setup left running 24/7 typically costs **tens of US dollars per month (roughly 50–100 USD at list prices in common regions)**. That's an estimate, not a quote: verify it in the calculator for your region.

### 2.1 Set a budget alert before you start

A budget **does not stop spending**. It only emails you, but it's the cheapest insurance there is.

Azure Portal → **Cost Management + Billing** → **Budgets** → **+ Add**:
- Scope: your subscription (or the `rg-rag-chatbot` resource group once it exists)
- Amount: e.g. 20 (in your billing currency), monthly
- Alerts: at 50 %, 80 % and 100 % of actual cost, to your email

Cost data lags by up to about a day, so check **Cost Management → Cost analysis** filtered on the resource group, not just the alerts.

### 2.2 Ways to spend less

| Action | Saves | Still billed |
|---|---|---|
| `az aks stop -g rg-rag-chatbot -n aks-rag-chatbot` (pause), later `az aks start ...` | The node VM | Disks, public IPs, load balancer, ACR. **Stopping is not deleting.** Disable the workflow while stopped (deploys will fail) |
| Delete the namespace (`kubectl delete ns rag-chatbot`) | App public IP + PVC disks | Cluster, node, ACR (and **your data is gone**) |
| Delete the resource group ([section 12](#12-clean-up-delete-everything)) | **Everything** | Nothing (after billing catches up) |

Don't enable cluster autoscaling, more nodes, Container Insights, Defender for Containers, Premium ACR or the Standard AKS tier unless you mean to pay for them.

### 2.3 Keep ACR small

Each commit to `main` pushes two new images. To delete images older than 30 days, keeping the 10 newest per repository:

```bash
az acr run --registry "$ACR_NAME" /dev/null --cmd \
  "acr purge --filter 'rag-backend:sha-.*' --filter 'rag-frontend:sha-.*' --ago 30d --keep 10 --untagged"
```

(`az acr run` uses ACR Tasks, which are billed per second of run time: a purge takes seconds.)

---

## 3. Prerequisites

| Need | Why |
|---|---|
| An Azure subscription **with a payment method or credits** | AKS and ACR are paid services |
| Your Azure role: **Owner** on the subscription (or on the resource group), or **Contributor + Role Based Access Control Administrator** | You create resources **and** role assignments (`--attach-acr` and the identity roles below are role assignments) |
| Permission to read your own Entra ID user (default for members) | `az ad signed-in-user show` |
| Admin rights on the GitHub repository `Shivan118/RAG_Ops_Demo` | To create environments and variables |
| Azure CLI 2.60+ and `kubectl` + `kubelogin` | Run everything in **[Azure Cloud Shell](https://shell.azure.com) (Bash)**, which has them preinstalled, or install locally: [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), then `az aks install-cli` |
| Your OpenAI API key | Stored only in the Kubernetes Secret, never in GitHub |

All commands below are **Bash** (Cloud Shell, Git Bash, WSL, macOS/Linux). Run them in one terminal session: later steps reuse the variables.

---

## 4. Create the Azure resources

### 4.1 Variables

```bash
az login                                   # Cloud Shell: already logged in
az account set --subscription "<your subscription name or id>"

SUBSCRIPTION_ID=$(az account show --query id -o tsv)
TENANT_ID=$(az account show --query tenantId -o tsv)
LOCATION=eastus                            # pick a region near you; prices differ per region
RG=rg-rag-chatbot
AKS_NAME=aks-rag-chatbot
ACR_NAME=ragchatbot$RANDOM                 # must be globally unique, 5-50 lowercase letters/digits
NODE_SIZE=Standard_B2s                     # 2 vCPU / 4 GiB: the smallest size AKS accepts for a system pool
GITHUB_REPO=Shivan118/RAG_Ops_Demo         # owner/repo, exactly as on GitHub
NAMESPACE=rag-chatbot
echo "ACR name: $ACR_NAME   <- write this down, you need it in GitHub"
```

> If a later command fails because `Standard_B2s` isn't available in your region or subscription (a "SKU not available" or quota error), try `NODE_SIZE=Standard_D2s_v5` (more memory, costs more) or another region. List what your subscription can use with `az vm list-skus -l $LOCATION --resource-type virtualMachines --query "[?restrictions==\`[]\`].name" -o tsv | grep -E '^Standard_(B2|D2)'`.

### 4.2 Resource group, registry and cluster

```bash
# Register the resource providers (one-time per subscription; harmless if already done).
az provider register --namespace Microsoft.ContainerService --wait
az provider register --namespace Microsoft.ContainerRegistry --wait
az provider register --namespace Microsoft.ManagedIdentity --wait

# Resource group: a folder for everything. Deleting it later deletes everything inside.
az group create -n $RG -l $LOCATION --tags project=rag-chatbot purpose=learning

# Container registry, Basic tier (cheapest; billed per day).
az acr create -g $RG -n $ACR_NAME --sku Basic --tags project=rag-chatbot

# AKS cluster (takes about 5-10 minutes).
az aks create -g $RG -n $AKS_NAME \
  --tier free \
  --node-count 1 \
  --node-vm-size $NODE_SIZE \
  --node-osdisk-size 30 \
  --enable-aad \
  --enable-azure-rbac \
  --disable-local-accounts \
  --attach-acr $ACR_NAME \
  --generate-ssh-keys \
  --tags project=rag-chatbot
```

What the flags mean:

| Flag | Meaning |
|---|---|
| `--tier free` | No charge for the control plane (no SLA). |
| `--node-count 1`, no autoscaler | One VM, predictable cost. The backend's disk can attach to one node at a time, so one node also keeps its rolling update simple (see the note in `deploy/aks/kustomization.yaml`). |
| `--node-osdisk-size 30` | 30 GB OS disk instead of the 128 GB default: a cheaper disk tier. |
| `--enable-aad --enable-azure-rbac` | Logging in to Kubernetes uses Microsoft Entra ID, and permissions are Azure role assignments, so CI gets rights for **one namespace only**. |
| `--disable-local-accounts` | Turns off the all-powerful static admin kubeconfig: every login is a named identity. |
| `--attach-acr` | Lets the cluster's nodes **pull** images from your ACR (assigns `AcrPull` to the kubelet identity). |
| (no `--enable-addons monitoring`) | Container Insights / Log Analytics stays **off**, because it's billed per GB of logs. |

AKS also creates a second resource group named `MC_rg-rag-chatbot_aks-rag-chatbot_<region>` holding the VM, disks, load balancer and public IPs. Don't edit it by hand; it's deleted together with the cluster.

### 4.3 Give yourself access to the cluster

With Azure RBAC, **even a subscription Owner can't use `kubectl` until they get a Kubernetes data-plane role**:

```bash
AKS_ID=$(az aks show -g $RG -n $AKS_NAME --query id -o tsv)
ME=$(az ad signed-in-user show --query id -o tsv)
az role assignment create --assignee-object-id $ME --assignee-principal-type User \
  --role "Azure Kubernetes Service RBAC Cluster Admin" --scope $AKS_ID

az aks get-credentials -g $RG -n $AKS_NAME --overwrite-existing
kubelogin convert-kubeconfig -l azurecli   # use your `az login` session for kubectl
kubectl get nodes                          # role assignments can take 2-5 minutes to apply; retry if Forbidden
```

### 4.4 One-time bootstrap: namespace and Secret

The pipeline never creates the namespace and never handles your OpenAI key. You do both once:

```bash
kubectl apply -f k8s/00-namespace.yaml     # run from the repository root (in Cloud Shell: git clone it first)

read -rsp "OpenAI API key: " OPENAI_KEY; echo
PG_PASSWORD=$(openssl rand -hex 16)        # letters and digits only (it's embedded in the DB URL)
kubectl create secret generic rag-secrets -n $NAMESPACE \
  --from-literal=OPENAI_API_KEY="$OPENAI_KEY" \
  --from-literal=POSTGRES_PASSWORD="$PG_PASSWORD"
unset OPENAI_KEY PG_PASSWORD
```

`read -s` keeps the key out of your shell history. Postgres only reads the password the first time its disk is initialised. To rotate the OpenAI key later, follow "Rotate the OpenAI key" in [DEPLOYMENT.md](DEPLOYMENT.md) (same commands, against the AKS context).

---

## 5. Secure GitHub → Azure login with OIDC

### Why OIDC instead of a password

The classic approach is to create a service principal, copy its **client secret** into a GitHub secret, and hope it never leaks or expires. With **OpenID Connect (OIDC) workload identity federation**:

1. When a job runs, GitHub issues it a short-lived, signed token that says, for example, "this is repo `Shivan118/RAG_Ops_Demo`, environment `production`".
2. Azure has a **federated credential** saying "trust GitHub tokens with exactly this subject".
3. Azure exchanges the GitHub token for an Azure access token that's valid for about an hour.

Nothing long-lived is stored anywhere, so there is nothing to leak or rotate.

### Two identities, least privilege

| Identity | Trusted for (OIDC subject) | Azure roles | Can do |
|---|---|---|---|
| `id-rag-gha-push` | `repo:Shivan118/RAG_Ops_Demo:ref:refs/heads/main` (jobs on `main` with no environment) | `AcrPush` + `Reader` on the **ACR only** | Push images. Can't touch the cluster. |
| `id-rag-gha-deploy` | `repo:Shivan118/RAG_Ops_Demo:environment:production` (jobs in the `production` environment) | `AcrPull` + `Reader` on the ACR; `Azure Kubernetes Service Cluster User Role` on the AKS cluster; `Azure Kubernetes Service RBAC Writer` on **namespace `rag-chatbot` only** | Deploy workloads into one namespace. Can't create namespaces, change RBAC, touch other namespaces or delete the cluster. |

Pull requests get neither: their token subject is `repo:…:pull_request`, which matches no federated credential, which is why PR runs only build and never push or deploy.

### Commands

```bash
# 1. Two user-assigned managed identities
az identity create -g $RG -n id-rag-gha-push   --tags project=rag-chatbot
az identity create -g $RG -n id-rag-gha-deploy --tags project=rag-chatbot

PUSH_CLIENT_ID=$(az identity show -g $RG -n id-rag-gha-push --query clientId -o tsv)
PUSH_PRINCIPAL_ID=$(az identity show -g $RG -n id-rag-gha-push --query principalId -o tsv)
DEPLOY_CLIENT_ID=$(az identity show -g $RG -n id-rag-gha-deploy --query clientId -o tsv)
DEPLOY_PRINCIPAL_ID=$(az identity show -g $RG -n id-rag-gha-deploy --query principalId -o tsv)

# 2. Federated credentials: WHICH GitHub runs may use each identity
az identity federated-credential create -g $RG --identity-name id-rag-gha-push \
  --name github-main-branch \
  --issuer https://token.actions.githubusercontent.com \
  --subject "repo:${GITHUB_REPO}:ref:refs/heads/main" \
  --audiences api://AzureADTokenExchange

az identity federated-credential create -g $RG --identity-name id-rag-gha-deploy \
  --name github-env-production \
  --issuer https://token.actions.githubusercontent.com \
  --subject "repo:${GITHUB_REPO}:environment:production" \
  --audiences api://AzureADTokenExchange

# 3. Role assignments: WHAT each identity may do
ACR_ID=$(az acr show -n $ACR_NAME --query id -o tsv)
AKS_ID=$(az aks show -g $RG -n $AKS_NAME --query id -o tsv)

assign() {  # assign <principal-id> <role> <scope>
  az role assignment create --assignee-object-id "$1" --assignee-principal-type ServicePrincipal \
    --role "$2" --scope "$3" -o none && echo "OK: $2"
}
# push identity
assign $PUSH_PRINCIPAL_ID   "AcrPush" $ACR_ID
assign $PUSH_PRINCIPAL_ID   "Reader"  $ACR_ID     # lets `az acr show/login` read the registry's metadata
# deploy identity
assign $DEPLOY_PRINCIPAL_ID "AcrPull" $ACR_ID     # check that an image tag exists before deploying
assign $DEPLOY_PRINCIPAL_ID "Reader"  $ACR_ID
assign $DEPLOY_PRINCIPAL_ID "Azure Kubernetes Service Cluster User Role" $AKS_ID
assign $DEPLOY_PRINCIPAL_ID "Azure Kubernetes Service RBAC Writer" "$AKS_ID/namespaces/$NAMESPACE"

# 4. Values for GitHub (none of these is a secret)
cat <<EOF

=== Paste these into GitHub (section 6) ===
AZURE_TENANT_ID        = $TENANT_ID
AZURE_SUBSCRIPTION_ID  = $SUBSCRIPTION_ID
AZURE_PUSH_CLIENT_ID   = $PUSH_CLIENT_ID
AZURE_DEPLOY_CLIENT_ID = $DEPLOY_CLIENT_ID   (environment variable of "production")
ACR_NAME               = $ACR_NAME
AKS_RESOURCE_GROUP     = $RG
AKS_CLUSTER_NAME       = $AKS_NAME
EOF
```

The OIDC subject is **case-sensitive and exact**: owner and repo name as GitHub shows them, the branch `main`, the environment `production`. If you rename the repository, branch or environment, update the federated credential.

---

## 6. Configure GitHub

### 6.1 Secrets: none needed (and why)

| Value | Where it lives | Secret? |
|---|---|---|
| Azure tenant, subscription and client IDs | GitHub **variables** | **No.** They're identifiers, not credentials. Without a matching federated credential they're useless. (Storing them as secrets also works; the workflow would then need `secrets.` instead of `vars.`) |
| Azure password / client secret | **Doesn't exist** (OIDC) | n/a |
| OpenAI API key, Postgres password | Kubernetes Secret `rag-secrets` in the cluster ([step 4.4](#44-one-time-bootstrap-namespace-and-secret)) | Yes, and it never passes through GitHub |

### 6.2 Repository variables

GitHub → repository → **Settings → Secrets and variables → Actions → Variables tab → New repository variable**:

| Name | Value |
|---|---|
| `AZURE_TENANT_ID` | from step 5 output |
| `AZURE_SUBSCRIPTION_ID` | from step 5 output |
| `AZURE_PUSH_CLIENT_ID` | from step 5 output |
| `ACR_NAME` | e.g. `ragchatbot12345` (name only, without `.azurecr.io`) |
| `AKS_RESOURCE_GROUP` | `rg-rag-chatbot` |
| `AKS_CLUSTER_NAME` | `aks-rag-chatbot` |

### 6.3 The `production` environment

GitHub → **Settings → Environments → New environment** → name it exactly `production`:

1. **Deployment branches and tags** → *Selected branches and tags* → add `main`. This matters: the deploy identity trusts *any* run that uses this environment, so only `main` may use it.
2. **Environment variables** → add `AZURE_DEPLOY_CLIENT_ID` = deploy client ID from step 5.
3. *(Optional)* **Required reviewers** → add yourself, so every deployment waits for a click on "Approve". Required reviewers on **private** repositories need a paid GitHub plan; public repositories have them on every plan.

Or with the GitHub CLI (`gh auth login` first):

```bash
gh variable set AZURE_TENANT_ID        --body "$TENANT_ID"       -R $GITHUB_REPO
gh variable set AZURE_SUBSCRIPTION_ID  --body "$SUBSCRIPTION_ID" -R $GITHUB_REPO
gh variable set AZURE_PUSH_CLIENT_ID   --body "$PUSH_CLIENT_ID"  -R $GITHUB_REPO
gh variable set ACR_NAME               --body "$ACR_NAME"        -R $GITHUB_REPO
gh variable set AKS_RESOURCE_GROUP     --body "$RG"              -R $GITHUB_REPO
gh variable set AKS_CLUSTER_NAME       --body "$AKS_NAME"        -R $GITHUB_REPO
gh api -X PUT "repos/$GITHUB_REPO/environments/production"       # creates the environment
gh variable set AZURE_DEPLOY_CLIENT_ID --body "$DEPLOY_CLIENT_ID" --env production -R $GITHUB_REPO
# then set the branch rule (step 1 above) in the web UI
```

### 6.4 Recommended repository settings

- **Settings → Actions → General → Workflow permissions:** *Read repository contents*. The workflow asks for `id-token: write` itself, only in the jobs that need it.
- **Settings → Branches → Add rule for `main`:** require a pull request, and require these status checks to pass: `1. Lint`, `2a. Test backend (pytest)`, `2b. Test frontend (build)`, `3. Build & push (backend)`, `3. Build & push (frontend)`. Then broken code can't reach `main`, and so can't be deployed.

---

## 7. The pipeline, stage by stage (for beginners)

**CI (Continuous Integration)** checks every change automatically. **CD (Continuous Delivery/Deployment)** ships changes that passed those checks automatically. A GitHub Actions **workflow** is a YAML file in `.github/workflows/`. It contains **jobs** (each runs on a fresh, throw-away Linux VM called a *runner*), and each job contains **steps**. `needs:` makes one job wait for another; jobs without `needs:` run in parallel.

| Trigger | 1. Lint | 2. Test | 3. Build | 3. Push | 4. Deploy |
|---|---|---|---|---|---|
| Pull request to `main` | ✅ | ✅ | ✅ | ❌ | ❌ |
| Push/merge to `main` | ✅ | ✅ | ✅ | ✅ | ✅ |
| Manual run, `rollback_tag` empty | ✅ | ✅ | ✅ | ✅ | ✅ |
| Manual run, `rollback_tag` set | skipped | skipped | skipped | skipped | ✅ (existing image) |

Commits that change only `*.md` files don't trigger the push pipeline.

### Stage 1: Lint (`1. Lint`)

*What:* reads the code without running it.
- **ruff** checks Python for real errors: unused imports, undefined names, syntax problems (rules in `backend/ruff.toml`).
- **hadolint** checks both Dockerfiles for mistakes (it fails only on errors; warnings are shown but allowed).
- **kustomize + kubeconform** render the Phase 2 manifests *and* the AKS overlay, and validate every object against the Kubernetes API schema. A typo like `replicas: "two"` fails here, in seconds, instead of during a deploy.

*Why first:* it's the cheapest stage (about 30 seconds). Fail fast.

### Stage 2: Test (`2a`, `2b`)

- **pytest** runs the backend's 55 tests. They're **fully offline**: a mock LLM, a fake embedder, in-memory ChromaDB and SQLite instead of Postgres. No OpenAI key, no database, no cost. The report is uploaded as the `pytest-report` artifact.
- **npm run build** compiles the React app. If the frontend has a syntax or import error, this fails.

*Why:* proves the code still behaves correctly before we spend time building images.

### Stage 3: Build & push (`3. Build & push (backend|frontend)`)

*What:* runs `docker build` for both images in parallel (a **matrix** job), using the existing Dockerfiles.
- Images are tagged `sha-<first 12 characters of the commit>`, e.g. `sha-1a2b3c4d5e6f`. That tag is **immutable and traceable**: you always know which code is running, and rolling back means "run an older tag". We never deploy `latest`, because it would point at a different image tomorrow.
- On pull requests the images are only built (proving the Dockerfiles work), not pushed.
- On `main` the job logs in to Azure **with OIDC** as the *push* identity, logs Docker in to ACR, pushes, then confirms the image is in the registry.
- Docker layer caching (`type=gha`) makes later builds much faster.

### Stage 4: Deploy & verify (`4. Deploy to AKS`)

Runs only on `main`, in the `production` environment (where approval is requested, if you enabled required reviewers). `concurrency` makes sure two deployments never overlap and that one is never cancelled halfway.

| Step | What happens |
|---|---|
| Choose image tag | `sha-<commit>`, or the `rollback_tag` you typed (validated to contain only safe characters) |
| Azure login | OIDC, as the *deploy* identity |
| Check images exist in ACR | Refuses to deploy a tag that isn't in the registry |
| Connect to AKS | Gets a **non-admin** kubeconfig; `kubelogin` turns the Azure login into a Kubernetes login |
| Pre-flight | Checks the `rag-secrets` Secret exists, and **records the currently running images** (used for automatic rollback) |
| Render manifests | Fills the ACR name and tag into `deploy/aks/`, renders it, then `kubectl apply --dry-run=server` has the cluster validate everything **without changing anything**. The rendered YAML is saved as an artifact for 30 days |
| Apply | `kubectl apply`, plus a `change-cause` annotation (visible in `kubectl rollout history`) |
| Wait for rollout | `kubectl rollout status` for Postgres, backend and frontend. Kubernetes starts new pods, waits until their **readiness probes** pass, and only then removes old ones (`maxUnavailable: 0`), so a broken version never replaces a working one |
| Verify | See [section 9](#9-health-checks-and-failure-handling) |
| On failure | Diagnostics (pods, events, describe, logs), then automatic rollback |

---

## 8. First deployment and verification

1. Finish sections 4–6.
2. Open a pull request from this feature branch: stages 1–3 run (build only). Fix anything red.
3. Merge into `main`. The full pipeline runs. The first deploy is slower: it provisions two Azure Disks, pulls images and requests a public IP.
4. Open the run: **Actions → CI/CD - AKS → (the run)**. The job summary shows the deployed tag and the **URL** (`http://<public-ip>`), also linked from the `production` environment.

Check it yourself:

```bash
kubectl get pods -n rag-chatbot -L app.kubernetes.io/version     # all Running/Ready, label = deployed tag
kubectl get svc rag-frontend -n rag-chatbot                      # EXTERNAL-IP = the public IP
kubectl rollout history deployment/rag-backend -n rag-chatbot    # one line per deploy, with change-cause
IP=$(kubectl get svc rag-frontend -n rag-chatbot -o jsonpath='{.status.loadBalancer.ingress[0].ip}')
curl -s http://$IP/healthz            # ok         (nginx)
curl -s http://$IP/api/health/ready   # {"status":"ready",...}  (backend + Postgres + ChromaDB)
```

Then open `http://<public-ip>` in a browser, upload a PDF and ask a question. This calls the OpenAI API, which costs money per request.

> [!CAUTION]
> The app is now on the public internet over plain HTTP **with no login**. Anyone who finds the IP can upload documents and spend your OpenAI credit. For anything beyond a short test, see [section 13](#13-security-notes-and-next-steps), or delete the namespace when you're not using it.

---

## 9. Health checks and failure handling

### Three layers of health checking

| Layer | Where | What it protects |
|---|---|---|
| **Kubernetes probes** (unchanged from Phase 2) | `k8s/03-backend.yaml`, `k8s/04-frontend.yaml` | **startup:** give the backend time to boot. **readiness:** `/api/health/ready` returns 503 if Postgres or ChromaDB is unreachable, and the pod gets no traffic. **liveness:** restart a hung container |
| **Rolling update rules** | `maxSurge: 1`, `maxUnavailable: 0` | The old pod keeps serving until the new one is Ready. A version that never becomes Ready never takes traffic |
| **Pipeline verification** | "Verify deployment" step | Checks the running image is exactly the tag we built; backend `/api/health/ready` from inside a **new** pod (chosen by the version label, so a still-terminating old pod can't fake a pass); frontend `/healthz`; the frontend's `/api/health` (proves the nginx → backend proxy works); then the **public IP** (`/healthz` and `/api/health`). Each check retries before failing |

If the public IP is still being provisioned after about 5 minutes, the step warns instead of failing: the app is healthy inside the cluster and the problem is Azure networking, not the release.

### What happens when something fails

| Fails at | Effect | What you do |
|---|---|---|
| Lint / test / build | Nothing is pushed or deployed. The cluster is untouched | Fix the code, push again |
| "Check images exist" / pre-flight / dry-run | Nothing was changed in the cluster | Read the error (missing Secret, wrong tag, invalid manifest) |
| Rollout or verification **after** apply | **Diagnostics** prints pods, events, `describe` and logs. **Automatic rollback** runs `kubectl rollout undo` on each Deployment whose image changed, then waits for it to be healthy again. The job stays **red** on purpose | Read the Diagnostics output, fix, push. Also see "Keep `main` honest" below |
| First-ever deploy | There's no previous version, so nothing is rolled back | Fix and push |

GitHub emails the person who triggered a failed run (configurable under your GitHub notification settings).

What automatic rollback does **not** undo:
- **ConfigMap changes.** `rollout undo` restores the pod template (image, env), not the ConfigMap. If a config change broke things, revert the commit and let the pipeline redeploy.
- **Data.** Rows written to Postgres and documents in ChromaDB stay. This app has no schema migrations, so that's usually fine; add backups before you rely on it.

---

## 10. Rollback

### Option A: redeploy a known-good tag (recommended)

1. Find the tag. Either take it from the summary of an earlier green run, or list it:
   ```bash
   az acr repository show-tags -n $ACR_NAME --repository rag-backend --orderby time_desc -o table
   kubectl rollout history deployment/rag-backend -n rag-chatbot    # change-cause shows each tag
   ```
2. GitHub → **Actions → CI/CD - AKS → Run workflow** → branch `main` → `rollback_tag` = e.g. `sha-1a2b3c4d5e6f` → **Run**.
3. The pipeline skips lint, test and build, checks that both images exist, deploys them and runs the full verification.

This uses the same audited, verified path as a normal release, with no laptop credentials involved. It applies the *current* manifests from `main` with the *old* images.

### Option B: emergency `kubectl` rollback (from your machine)

```bash
kubectl rollout history deployment/rag-backend -n rag-chatbot
kubectl rollout undo deployment/rag-backend  -n rag-chatbot                 # back one revision
kubectl rollout undo deployment/rag-frontend -n rag-chatbot --to-revision=3 # or to a specific revision
kubectl rollout status deployment/rag-backend -n rag-chatbot
```

Fastest, but it happens outside the pipeline. Kubernetes keeps the last 5 revisions (`revisionHistoryLimit: 5`).

### Keep `main` honest

After any rollback, the cluster runs older code than `main`. **The next push to `main` would redeploy the broken code**, so revert the bad commit:

```bash
git revert <bad-commit-sha>
git push origin main      # or open a PR with the revert
```

### Rolling back a configuration change

Revert the commit that changed `k8s/01-configmap.yaml` (or the overlay) and push. A ConfigMap change alone doesn't restart pods; if only config changed, restart them after the pipeline applies it:

```bash
kubectl rollout restart deployment/rag-backend -n rag-chatbot
```

---

## 11. Troubleshooting

| Symptom (where) | Cause | Fix |
|---|---|---|
| `AADSTS70021: No matching federated identity record found` (Azure login) | The OIDC subject doesn't match | Check repo owner/name case, branch `main`, environment name `production`. Inspect with `az identity federated-credential list -g $RG --identity-name id-rag-gha-deploy -o table` |
| `AADSTS700016` / `Login failed` (Azure login) | Wrong client or tenant ID variable, or deploy job can't see `AZURE_DEPLOY_CLIENT_ID` | It must be an **environment** variable of `production` (or a repo variable) |
| `Error: ... id-token` / no OIDC token | Workflow permissions | The job needs `permissions: id-token: write` (already set); check org policy doesn't block it |
| `AADSTS700024: Client assertion is not within its valid time range` | The short-lived GitHub token expired before Azure needed a new token | Re-run the job. If it repeats, a step before AKS access is too slow |
| `unauthorized` / `denied` on `docker push` | Push identity lacks `AcrPush`, or role not propagated yet | Re-check step 5; wait 5 minutes. If your registry uses **ABAC repository permissions** mode, assign `Container Registry Repository Writer` (push) / `Container Registry Repository Reader` (deploy, kubelet) instead of `AcrPush`/`AcrPull` |
| `Forbidden ... cannot list resource` (deploy) | Deploy identity missing `RBAC Writer` on the namespace, or role propagation delay | `az role assignment list --assignee $DEPLOY_PRINCIPAL_ID --all -o table`; wait a few minutes |
| `Secret rag-secrets is missing` (pre-flight) | Bootstrap not done | Step 4.4 |
| Pods `ImagePullBackOff` | Cluster can't pull from ACR | `az aks check-acr -g $RG -n $AKS_NAME --acr $ACR_NAME.azurecr.io`; re-attach: `az aks update -g $RG -n $AKS_NAME --attach-acr $ACR_NAME` |
| Backend pod `Pending`, event `Multi-Attach error` | New pod landed on another node while the old one holds the Azure Disk | Keep 1 node, or enable the `Recreate` patch in `deploy/aks/kustomization.yaml` |
| Pods `Pending`, `Insufficient memory/cpu` | Node too small for the system pods plus the app | Use a bigger `NODE_SIZE` (costs more): `az aks nodepool add` a new pool, then delete the old one |
| `EXTERNAL-IP <pending>` for a long time | Public IP quota or Load Balancer provisioning | `kubectl describe svc rag-frontend -n rag-chatbot` (events); check the **Public IP addresses** quota in the portal |
| `kubectl` locally: `Forbidden` or a login prompt loop | Missing your data-plane role, or kubeconfig not converted | Step 4.3 (`RBAC Cluster Admin` + `kubelogin convert-kubeconfig -l azurecli`) |
| Answers say "mock" or OpenAI errors in logs | `LLM_PROVIDER` / key issues | `kubectl logs deploy/rag-backend -n rag-chatbot`; check the Secret value and the ConfigMap |
| Deploy fails right after `az aks stop` | Cluster is stopped | `az aks start ...`, or disable the workflow while paused |

---

## 12. Clean up (delete everything)

Do this when you're finished, or whenever you won't use the app for a while. **Deleting removes all uploaded documents and chat history.**

### Step 1: stop new deployments

GitHub → **Actions → CI/CD - AKS → ⋯ → Disable workflow** (or `gh workflow disable ci-cd-aks.yml -R $GITHUB_REPO`). Otherwise the next push to `main` fails, or deploys again if the cluster still exists.

### Step 2: delete the app (releases the public IP and the PVC disks)

```bash
kubectl delete namespace rag-chatbot --wait=true
```

Deleting the namespace deletes the LoadBalancer Service (and its public IP) and the PVCs. AKS's default storage class has `reclaimPolicy: Delete`, so the Azure Disks go with them.

### Step 3: delete all Azure resources

```bash
RG=rg-rag-chatbot   # re-set the variables if this is a new terminal
az group delete --name $RG --yes      # takes several minutes; add --no-wait to return immediately
```

This deletes the AKS cluster (and with it the `MC_…` node resource group: VM, OS disk, load balancer, public IPs, any remaining disks), the ACR with all images, both managed identities with their federated credentials, and the role assignments scoped to those resources.

### Step 4: verify nothing is left

```bash
az group exists --name rg-rag-chatbot                               # false
az group list --query "[?starts_with(name, 'MC_rg-rag-chatbot')].name" -o tsv   # empty
az resource list --tag project=rag-chatbot -o table                 # empty
az disk list --query "[?contains(name, 'pvc')].{name:name, rg:resourceGroup}" -o table  # no leftover PVC disks
az network public-ip list --query "[].{name:name, rg:resourceGroup}" -o table           # nothing from this project
az role assignment list --assignee $(az ad signed-in-user show --query id -o tsv) --all \
  --query "[?contains(scope, 'rag-chatbot')]" -o table             # empty
```

Also check:
- **NetworkWatcherRG**: Azure may have created this group automatically when networking was set up. Network Watcher itself has no hourly charge when idle; you can leave it or delete it if you created no other networks.
- **Log Analytics workspace** / `DefaultResourceGroup-*`: only exists if you enabled monitoring. Delete it if so, because it's billed per GB.
- **Cloud Shell storage**: if Cloud Shell created a storage account for you, it costs a little per month. Delete it in the portal if you don't use Cloud Shell.
- **Cost Management → Cost analysis** for the next 1–2 days: charges for the final hours still appear after deletion; after that they should drop to zero.

### Step 5: tidy up locally and in GitHub

```bash
kubectl config delete-context aks-rag-chatbot
kubectl config delete-cluster aks-rag-chatbot
kubectl config use-context rancher-desktop       # back to Phase 2
```

In GitHub, optionally delete the `production` environment and the repository variables from [section 6](#6-configure-github).

### Start again later

Repeat sections 4.1–4.4 and 5 (the ACR name will change, so update the `ACR_NAME`, client ID and `AZURE_DEPLOY_CLIENT_ID` variables), re-enable the workflow, and run it manually.

---

## 13. Security notes and next steps

Already in place:
- No long-lived Azure credentials anywhere (OIDC), and two identities with separate, minimal rights.
- The deploy identity is limited to one namespace and can be used only from the `production` environment on `main`; pull requests can't obtain Azure tokens.
- AKS local admin accounts are disabled; CI uses a non-admin kubeconfig.
- Images are immutable, commit-tagged and validated before deploy; the workflow token is read-only by default.
- The OpenAI key exists only in the cluster's Secret.

Worth adding before real use (some add cost):

| Improvement | Why |
|---|---|
| HTTPS + a domain (ingress controller such as the AKS application routing add-on, plus cert-manager / Let's Encrypt) | Traffic is plain HTTP today |
| Authentication in front of the app (e.g. oauth2-proxy with Entra ID) | Anyone with the IP can use your OpenAI credit |
| Azure Key Vault + Secrets Store CSI driver for `rag-secrets` | Central secret rotation and audit (Key Vault is billed per operation) |
| Image vulnerability scanning in CI (e.g. Trivy) | Catch known CVEs in base images before deploy |
| Pin third-party actions to commit SHAs | Stronger protection against a compromised action tag |
| Postgres on Azure Database for PostgreSQL Flexible Server, or volume snapshots | Backups and point-in-time restore (paid) |
| Staging environment + manual approval for production | Test a release on a copy first (roughly doubles the cost) |

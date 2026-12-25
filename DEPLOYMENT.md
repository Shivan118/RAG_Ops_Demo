# Phase 2: Docker + Kubernetes (Rancher Desktop)

This phase packages the PDF RAG chatbot into container images and runs it on a local Kubernetes cluster provided by **Rancher Desktop**. It's sized for an **8 GB RAM laptop**.

---

## 1. Architecture

```
                 http://localhost:30080
Browser ─────────────────────────────────────────┐
                                                 ▼
                                   ┌───────────────────────────┐
                                   │ Service rag-frontend      │  NodePort 30080
                                   └─────────────┬─────────────┘
                                   ┌─────────────▼─────────────┐
                                   │ Deployment rag-frontend   │  2 × nginx (static UI)
                                   │  /      → React files     │
                                   │  /api/* → proxy ──────────┼──┐
                                   └───────────────────────────┘  │
                                   ┌───────────────────────────┐  │
                                   │ Service rag-backend :8000 │◄─┘ ClusterIP (internal)
                                   └─────────────┬─────────────┘
                                   ┌─────────────▼─────────────┐   PVC rag-backend-data (2Gi)
                                   │ Deployment rag-backend    │── ChromaDB + uploaded PDFs
                                   │  FastAPI + OpenAI client  │
                                   └─────────────┬─────────────┘
                                   ┌─────────────▼─────────────┐   PVC data-rag-postgres-0 (1Gi)
                                   │ StatefulSet rag-postgres  │── chat history
                                   └───────────────────────────┘
          ConfigMap rag-config (settings)   ·   Secret rag-secrets (API key, DB password)
```

Design choices:
- **nginx proxies `/api` to the backend.** The browser only talks to one origin, so there are no CORS issues. Proxy buffering is turned off so the live Pipeline view (Server-Sent Events) still streams step by step.
- **No local ML models.** Embeddings (`text-embedding-3-small`) and reranking (`gpt-4o-mini` as an LLM judge) are OpenAI API calls. The backend image carries no PyTorch, starts in seconds, and needs only a few hundred MB of RAM. The trade-off: the pod needs internet access and an API key, and each new question costs one extra small LLM call for reranking.
- **The backend runs one replica.** ChromaDB here is an embedded, file-based database on a ReadWriteOnce volume, and the answer cache lives in process memory. Scaling out would need Chroma as its own server and Redis for the cache. The frontend is stateless and runs 2 replicas.
- **Postgres is a StatefulSet** with its own volume. Chat history survives pod restarts and redeploys.

### Files added in this phase

| File | Purpose |
|---|---|
| `backend/Dockerfile` | Multi-stage build: no ML libraries (embeddings and reranking are OpenAI calls), non-root user, healthcheck |
| `backend/.dockerignore` | Keeps `.venv`, `data/`, tests and `.env` (secrets) out of the image |
| `frontend/Dockerfile` | Node build stage → `nginx-unprivileged` runtime (~50 MB of content) |
| `frontend/nginx.conf.template` | SPA serving, `/api` reverse proxy (SSE-friendly), `/healthz`, asset caching |
| `frontend/.dockerignore` | Keeps `node_modules`, `dist`, `.env` out |
| `k8s/00-namespace.yaml` | Namespace `rag-chatbot` |
| `k8s/01-configmap.yaml` | All non-secret settings (`rag-config`) |
| `k8s/secret.example.yaml` | **Template** for `rag-secrets` (never commit real values) |
| `k8s/02-postgres.yaml` | Postgres Service + StatefulSet + volume |
| `k8s/03-backend.yaml` | Backend PVC + Service + Deployment (probes, limits, rolling update) |
| `k8s/04-frontend.yaml` | Frontend NodePort Service + Deployment |
| `k8s/kustomization.yaml` | Applies everything with one command, and pins image tags |
| `docker-compose.yml` | New `app` profile that runs the full stack with plain Docker |

Small app changes (the only ones needed):
- `GET /api/health/live` and `GET /api/health/ready` endpoints for the probes. Readiness checks Postgres and ChromaDB.
- `frontend/src/api.js` treats an empty `VITE_API_URL` as same-origin.

---

## 2. Memory budget (8 GB laptop)

| Component | Request | Limit | Typical use |
|---|---|---|---|
| rag-backend (1 pod) | 256 Mi | 768 Mi | ~200–300 Mi expected (no local models); check with `kubectl top pods` |
| rag-frontend (2 pods) | 2 × 16 Mi | 2 × 64 Mi | ~5 Mi each |
| rag-postgres | 96 Mi | 256 Mi | ~40 Mi |
| wait-for-postgres init | 8 Mi | 16 Mi | runs once |
| k3s system pods (coredns, traefik, metrics…) | | | ~300–500 Mi |

During a backend **rolling update**, two backend pods run briefly (`maxSurge: 1`). The VM therefore needs room for about 2 × the backend's usage. With WSL capped at **5 GB** (`.wslconfig`), there is enough headroom.

> Requests are what the scheduler *reserves*. Limits are the hard ceiling: going over the memory limit gets the container **OOMKilled**. Going over the CPU limit only throttles it.

---

## 3. Set up Rancher Desktop

1. Install Rancher Desktop from https://rancherdesktop.io.
2. In **Preferences**:
   - **Container Engine → dockerd (moby).** With moby, images you `docker build` are immediately visible to Kubernetes, so no registry is needed. (With containerd you'd build with `nerdctl --namespace k8s.io build ...` instead.)
   - **Kubernetes → Enable Kubernetes.** Pick a stable version. Traefik can stay on; we don't use it.
3. On Windows, Rancher Desktop runs inside WSL2, and WSL memory is set in `%UserProfile%\.wslconfig`:
   ```ini
   [wsl2]
   memory=5GB
   processors=4
   swap=4GB
   ```
   Run `wsl --shutdown` after editing, then restart Rancher Desktop.
4. Start Rancher Desktop from the app, or from a terminal:
   ```powershell
   rdctl start
   ```
5. Verify:
   ```powershell
   docker version                         # shows a Server section
   kubectl config current-context         # rancher-desktop
   kubectl get nodes                      # STATUS Ready
   kubectl get pods -A                    # system pods Running
   ```

---

## 4. Build and run the images

```powershell
cd backend
docker build -t rag-backend:1.1.0 .
cd ..\frontend
docker build -t rag-frontend:1.1.0 .
cd ..
docker images "rag-*"
```

- **First backend build:** it downloads the Python dependencies, so it takes a few minutes on a slow connection. Later builds reuse cached layers. A code-only change rebuilds in seconds, because `requirements.txt` is copied and installed **before** the code.
- **Inspect the layers:** `docker history rag-backend:1.1.0`

**Check that the images are hardened:**
```powershell
docker run --rm --entrypoint id rag-backend:1.1.0           # uid=10001(app), not root
docker run --rm --entrypoint id rag-frontend:1.1.0          # uid=101(nginx)
```

**Optional: run the full stack with Docker only (no Kubernetes):**
```powershell
docker compose --profile app up -d --build
# open http://localhost:8080
docker compose --profile app logs -f backend
docker compose --profile app down
```
This reads `OPENAI_API_KEY` from `backend/.env`.

---

## 5. Deploy to Kubernetes

```powershell
# 1. Namespace
kubectl apply -f k8s/00-namespace.yaml

# 2. Secret. Created from the command line, so real values never touch a file in git.
#    The password must be letters and digits only (it's embedded in the database URL).
kubectl create secret generic rag-secrets -n rag-chatbot `
  --from-literal=OPENAI_API_KEY=sk-your-key `
  --from-literal=POSTGRES_PASSWORD=ChangeMe12345

# 3. Everything else (ConfigMap, Postgres, backend, frontend)
kubectl apply -k k8s/

# 4. Watch it come up (Ctrl+C to stop watching)
kubectl get pods -n rag-chatbot -w
```

Expected startup order:
1. `rag-postgres-0` becomes Ready (~10 s).
2. The backend's `wait-for-postgres` init container finishes.
3. The backend starts (no models to load) and passes its startup probe within seconds.
4. The backend becomes Ready.

The frontend pods are Ready within seconds.

```powershell
kubectl rollout status deployment/rag-backend  -n rag-chatbot
kubectl rollout status deployment/rag-frontend -n rag-chatbot
```

**No OpenAI key?** Run with the offline mock LLM instead:
```powershell
kubectl patch configmap rag-config -n rag-chatbot --type merge -p '{"data":{"LLM_PROVIDER":"mock"}}'
kubectl rollout restart deployment/rag-backend -n rag-chatbot
```

---

## 6. Access the application

- **NodePort (default): http://localhost:30080.** Rancher Desktop forwards NodePorts to localhost.
- **Port-forward (always works, even if NodePorts are blocked):**
  ```powershell
  kubectl port-forward -n rag-chatbot svc/rag-frontend 8080:80
  # http://localhost:8080
  ```
- **Call the backend API directly, bypassing nginx:**
  ```powershell
  kubectl port-forward -n rag-chatbot svc/rag-backend 8001:8000
  # http://localhost:8001/docs
  ```

**Note:** the cluster has its **own** ChromaDB and Postgres, separate from your local dev setup. Upload your PDFs again through the UI at :30080.

---

## 7. Verification checklist

```powershell
kubectl get all,pvc,configmap,secret -n rag-chatbot          # everything exists
kubectl get pods -n rag-chatbot -o wide                      # all Running, READY 1/1
kubectl get endpoints -n rag-chatbot                         # every Service has pod IPs
kubectl top pods -n rag-chatbot                              # actual CPU / memory use

curl.exe http://localhost:30080/healthz                      # ok (nginx)
curl.exe http://localhost:30080/api/health/live              # {"status":"alive"}
curl.exe http://localhost:30080/api/health/ready             # {"status":"ready",...}
curl.exe http://localhost:30080/api/health                   # shows the LLM + chunk count

# Upload a PDF and ask a question through the same path the browser uses:
curl.exe -F "file=@C:\path\to\some.pdf" http://localhost:30080/api/documents
curl.exe -X POST http://localhost:30080/api/chat -H "Content-Type: application/json" -d "{\"question\":\"What is this document about?\"}"

# Postgres really stores the chats:
kubectl exec -n rag-chatbot rag-postgres-0 -- psql -U rag -d rag_chatbot -c "select count(*) from messages;"

# Security settings took effect:
kubectl exec -n rag-chatbot deploy/rag-backend -- id        # uid=10001
```

---

## 8. Day-2 operations

### Logs
```powershell
kubectl logs -n rag-chatbot deploy/rag-backend -f                  # follow the backend
kubectl logs -n rag-chatbot deploy/rag-backend --previous          # logs of the crashed (previous) container
kubectl logs -n rag-chatbot -l app.kubernetes.io/name=rag-frontend --prefix   # all frontend pods
kubectl logs -n rag-chatbot deploy/rag-backend -c wait-for-postgres            # the init container
kubectl get events -n rag-chatbot --sort-by=.lastTimestamp         # what Kubernetes did, and why
kubectl describe pod -n rag-chatbot -l app.kubernetes.io/name=rag-backend     # probes, restarts, OOM reasons
```

### Restart pods
```powershell
kubectl rollout restart deployment/rag-backend -n rag-chatbot      # graceful, zero-downtime restart
kubectl delete pod -n rag-chatbot -l app.kubernetes.io/name=rag-frontend   # the Deployment replaces them
kubectl delete pod -n rag-chatbot rag-postgres-0                   # recreated with the SAME volume, data kept
```

### Change configuration
```powershell
kubectl edit configmap rag-config -n rag-chatbot      # or edit k8s/01-configmap.yaml and `kubectl apply -k k8s/`
kubectl rollout restart deployment/rag-backend -n rag-chatbot      # env vars are only read at pod start
```

### Rotate the OpenAI key
```powershell
kubectl create secret generic rag-secrets -n rag-chatbot `
  --from-literal=OPENAI_API_KEY=sk-new --from-literal=POSTGRES_PASSWORD=ChangeMe12345 `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl rollout restart deployment/rag-backend -n rag-chatbot
```

### Scale the frontend
```powershell
kubectl scale deployment/rag-frontend -n rag-chatbot --replicas=3
kubectl get pods -n rag-chatbot -l app.kubernetes.io/name=rag-frontend
```

### Shell into a pod
```powershell
kubectl exec -it -n rag-chatbot deploy/rag-backend -- bash
kubectl exec -it -n rag-chatbot rag-postgres-0 -- psql -U rag -d rag_chatbot
```

---

## 9. Rolling updates and rollbacks

The Deployments use `RollingUpdate` with `maxSurge: 1, maxUnavailable: 0`. The new pod must pass its **readiness probe** before the old one is removed, so users never see downtime, and a broken release never replaces a working one.

### Ship a new version
```powershell
# 1. Change something visible, e.g. the <title> in frontend/index.html, then build a NEW tag
docker build -t rag-frontend:1.1.1 frontend

# 2. Roll it out and record why
kubectl set image deployment/rag-frontend -n rag-chatbot frontend=rag-frontend:1.1.1
kubectl annotate deployment/rag-frontend -n rag-chatbot kubernetes.io/change-cause="1.1.1: new page title" --overwrite

# 3. Watch the old pods being replaced one by one
kubectl rollout status deployment/rag-frontend -n rag-chatbot
kubectl get rs -n rag-chatbot -l app.kubernetes.io/name=rag-frontend    # old ReplicaSet scaled to 0, new one at 2
kubectl rollout history deployment/rag-frontend -n rag-chatbot
```

**Always use a new tag.** Re-using `1.1.0` doesn't trigger a rollout, because the pod spec doesn't change, and nodes may keep running the old cached image. The same steps work for the backend: `docker build -t rag-backend:1.1.1 backend`, then `kubectl set image deployment/rag-backend backend=rag-backend:1.1.1 ...`.

> `kubectl set image` is quick for experiments. In a real repo, change `newTag` in `k8s/kustomization.yaml` and `kubectl apply -k k8s/`, so git always describes what is running. Mixing both approaches means the next `apply -k` resets the tag.

### Roll back
```powershell
kubectl rollout undo deployment/rag-frontend -n rag-chatbot                 # back to the previous revision
kubectl rollout undo deployment/rag-frontend -n rag-chatbot --to-revision=1 # to a specific revision
kubectl rollout history deployment/rag-frontend -n rag-chatbot --revision=2 # what was in revision 2
kubectl rollout pause  deployment/rag-frontend -n rag-chatbot               # freeze mid-rollout (canary-style check)
kubectl rollout resume deployment/rag-frontend -n rag-chatbot
```
`revisionHistoryLimit: 5` keeps the last five ReplicaSets available for rollback.

---

## 10. Troubleshooting exercises

Each exercise **breaks** something on purpose, shows what you'll **see**, how to **diagnose** it, and how to **fix** it. Do them one at a time on a healthy deployment.

### Exercise 1: ErrImageNeverPull / ImagePullBackOff (wrong image tag)
```powershell
kubectl set image deployment/rag-frontend -n rag-chatbot frontend=rag-frontend:9.9.9
kubectl get pods -n rag-chatbot -w
```
- **See:** one new pod stuck in `ErrImagePull` / `ImagePullBackOff`. The old pods **keep serving**, thanks to `maxUnavailable: 0`, and the site stays up.
- **Diagnose:** `kubectl describe pod <new-pod> -n rag-chatbot`. The Events show `pull access denied` / `not found`. Check `docker images rag-frontend`.
- **Fix:** `kubectl rollout undo deployment/rag-frontend -n rag-chatbot`

### Exercise 2: CrashLoopBackOff (bad configuration)
```powershell
kubectl patch configmap rag-config -n rag-chatbot --type merge -p '{"data":{"LLM_PROVIDER":"nope"}}'
kubectl rollout restart deployment/rag-backend -n rag-chatbot
kubectl get pods -n rag-chatbot -w
```
- **See:** the new backend pod restarts again and again (`CrashLoopBackOff`) and never becomes Ready, while the old pod keeps running.
- **Diagnose:** `kubectl logs -n rag-chatbot <new-pod>` shows `Unknown LLM_PROVIDER 'nope'`. `kubectl describe pod` shows `Last State: Terminated, Exit Code: 3` and the restart count.
- **Fix:**
  ```powershell
  kubectl patch configmap rag-config -n rag-chatbot --type merge -p '{"data":{"LLM_PROVIDER":"openai"}}'
  kubectl rollout restart deployment/rag-backend -n rag-chatbot
  ```
- **Lesson:** a ConfigMap change doesn't affect running pods until they restart.

### Exercise 3: Readiness vs liveness (dependency down)
```powershell
kubectl scale statefulset/rag-postgres -n rag-chatbot --replicas=0
kubectl get pods -n rag-chatbot -w                 # backend becomes 0/1 READY, but is NOT restarted
curl.exe http://localhost:30080/api/health/ready   # 503 not ready
kubectl get endpoints rag-backend -n rag-chatbot   # no endpoints: the Service stops routing to it
```
- **Lesson:** readiness failing means "don't send me traffic", while liveness failing means "restart me". Restarting the backend wouldn't fix a database outage, so liveness deliberately doesn't check Postgres.
- **Fix:** `kubectl scale statefulset/rag-postgres -n rag-chatbot --replicas=1`. The backend turns Ready again by itself, and the chat history is still there (it lives on the PVC).

### Exercise 4: OOMKilled (memory limit too low)
```powershell
kubectl set resources deployment/rag-backend -n rag-chatbot --limits=memory=48Mi
kubectl get pods -n rag-chatbot -w
```
- **See:** the new pod is killed while Python imports its libraries, and restarts again and again.
- **Diagnose:** `kubectl describe pod <pod> -n rag-chatbot` shows `Last State: Terminated, Reason: OOMKilled, Exit Code: 137`.
- **Fix:** `kubectl rollout undo deployment/rag-backend -n rag-chatbot`, or set the limit back to `768Mi`.

### Exercise 5: Pending pod (requests too high)
```powershell
kubectl set resources deployment/rag-frontend -n rag-chatbot --requests=memory=20Gi
kubectl get pods -n rag-chatbot
```
- **See:** the new pod stays `Pending` forever.
- **Diagnose:** `kubectl describe pod <pod>` shows `FailedScheduling: 0/1 nodes are available: 1 Insufficient memory`. Compare with `kubectl describe node | Select-String -Context 0,8 "Allocated resources"`.
- **Fix:** `kubectl rollout undo deployment/rag-frontend -n rag-chatbot`
- **Lesson:** requests are reservations. The scheduler places pods by requests, not by actual usage.

### Exercise 6: Service with no endpoints (label/selector mismatch)
```powershell
kubectl patch service rag-backend -n rag-chatbot -p '{"spec":{"selector":{"app.kubernetes.io/name":"rag-backendX"}}}'
curl.exe http://localhost:30080/api/health         # 502 Bad Gateway from nginx
kubectl get endpoints rag-backend -n rag-chatbot   # <none>
```
- **Diagnose:** compare `kubectl get svc rag-backend -n rag-chatbot -o yaml` (the selector) with `kubectl get pods -n rag-chatbot --show-labels`.
- **Fix:** `kubectl apply -k k8s/` restores the correct selector from git.

### Exercise 7: Stuck rollout (new version never becomes Ready)
```powershell
kubectl set env deployment/rag-backend -n rag-chatbot DATABASE_URL=postgresql+psycopg://rag:wrong@rag-postgres:5432/rag_chatbot
kubectl rollout status deployment/rag-backend -n rag-chatbot --timeout=120s   # times out
```
- **See:** the new pod fails at startup (password authentication fails), while the old pod keeps serving. `rollout status` reports that the rollout isn't finishing.
- **Diagnose:** run `kubectl logs` on the new pod.
- **Fix:** `kubectl rollout undo deployment/rag-backend -n rag-chatbot`
- **Note:** this sets `DATABASE_URL` directly and overrides the value built from the Secret. Undo removes it again.

### Exercise 8: Data persistence
```powershell
kubectl delete pod -n rag-chatbot rag-postgres-0
kubectl delete pod -n rag-chatbot -l app.kubernetes.io/name=rag-backend
```
Wait until both pods are Ready, then reload the UI. Your PDFs, chats and the index are all still there, because they live on PVCs, not in the containers. `kubectl get pvc -n rag-chatbot` shows the volumes.

---

## 11. Common problems

| Symptom | Likely cause | Check / fix |
|---|---|---|
| `kubectl`: connection refused on 127.0.0.1:6443 | Rancher Desktop not running, or Kubernetes disabled | `rdctl start`; Preferences → Kubernetes |
| `ErrImageNeverPull` / `ImagePullBackOff` for `rag-*` | Image built with a different engine/namespace, or the tag is wrong | `docker images rag-*`; make sure the engine is **dockerd (moby)** |
| Backend `0/1` Running for over a minute | Waiting for Postgres, or readiness failing | `kubectl logs` and `kubectl describe pod`; check `/api/health/ready` |
| Backend `CrashLoopBackOff` | Bad config, missing key, or DB auth | `kubectl logs <pod> --previous` |
| `password authentication failed` | Secret password changed after Postgres first initialised its volume | Change it back, `ALTER USER rag PASSWORD '...'`, or delete PVC `data-rag-postgres-0` (**this erases chats**) |
| 502 from nginx on `/api` | Backend not Ready, or Service has no endpoints | `kubectl get endpoints -n rag-chatbot` |
| UI loads but upload fails with 413 | File larger than nginx `client_max_body_size` (30m) / `MAX_UPLOAD_MB` | Raise both together |
| Pipeline view shows all steps at once | A proxy buffering SSE | `proxy_buffering off` is already set in `nginx.conf.template` |
| Laptop slow, pods restarting, `kubectl` TLS timeouts | VM CPU/memory saturated, often by *other* projects' pods sharing the cluster | `kubectl top pods -A`; scale down workloads you aren't using; close other apps |
| `localhost:30080` unreachable | NodePort forwarding blocked | Use `kubectl port-forward svc/rag-frontend 8080:80` |

---

## 12. Clean up

```powershell
# Pause the app but KEEP all data (PVCs, Secret, ConfigMap stay):
kubectl scale deployment --all -n rag-chatbot --replicas=0
kubectl scale statefulset rag-postgres -n rag-chatbot --replicas=0
# ...and bring it back later:
kubectl apply -k k8s/

# Remove EVERYTHING, including the data volumes. The kustomization contains the
# namespace, so this deletes the namespace and every PVC in it:
kubectl delete -k k8s/

rdctl shutdown                                # stop Rancher Desktop and free its memory
```

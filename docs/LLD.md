# LLD: Video Ingestion and Inference Pipeline

Related: [PRD](PRD.md) · [HLD](HLD.md)

Sections 1 to 6 describe the **target design**. Section 7 lists what is wrong today, and section 8 gives the fix order.

## 1. Data contracts

**Kafka topic:** `video-frames-<stream_id>`, 3 partitions, replication 2, 24-hour retention.

| Part | Content |
|---|---|
| Value | Raw JPEG bytes (no base64, no gzip) |
| Headers | `stream_id`, `frame_seq`, `captured_at` |
| Partition | `floor(frame_seq / 25) mod 3` |

```mermaid
flowchart LR
    A["Frames 0-24"] --> P0[Partition 0]
    B["Frames 25-49"] --> P1[Partition 1]
    C["Frames 50-74"] --> P2[Partition 2]
    D["Frames 75-99"] --> P0
```

**Inference API**

| Endpoint | Behaviour |
|---|---|
| `POST /infer` | In: `frames`, a list of 25 base64 JPEGs. Out: `predictions`, always one entry per input frame, in order |
| `GET /health` | 200 only once the model is loaded, otherwise 503 |

Each prediction has `frame_idx` and `boxes` (`x1, y1, x2, y2, class_id, class_name, confidence`). A bad frame returns an empty `boxes` list plus an `error`. A model failure returns 500, never a short list.

**S3 key:** `annotated/<stream_id>/<capture date>/p<partition>-o<first offset>.jpg`. The key depends only on the batch, so a retry overwrites the same object.

## 2. Frame publisher

```mermaid
flowchart TD
    A[Connect to RTSP] --> B{Frame read?}
    B -- No --> C[Wait with backoff] --> A
    B -- Yes --> D{Due at target rate?}
    D -- No, discard --> B
    D -- Yes --> E[Encode JPEG] --> F[Send to Kafka asynchronously] --> B
```

- Always read at stream speed and discard surplus frames. Sleeping between reads makes the stream fall behind.
- If Kafka is unavailable and the send buffer fills, drop the frame and count it.
- Run one replica with the `Recreate` strategy and no HPA.

## 3. Consumer

State of each partition:

```mermaid
stateDiagram-v2
    [*] --> Collecting
    Collecting --> InFlight: 25 frames buffered, pause partition
    InFlight --> Committed: S3 upload succeeded
    InFlight --> InFlight: temporary error, retry
    InFlight --> Skipped: permanent error, log it
    InFlight --> Failed: retries exhausted
    Committed --> Collecting: commit, resume
    Skipped --> Collecting: commit, resume
    Failed --> [*]: exit without commit, pod restarts
```

- The main loop keeps polling while batches run, so Kafka does not treat the consumer as dead.
- A partial batch waits for more frames. It is never padded or sent short.
- If a partition is reassigned, its buffer is dropped. The new owner re-reads from the last commit.
- Open a new HTTP connection per batch. Kept-alive connections stay pinned to old pods, so new pods would get no traffic.
- On SIGTERM: stop collecting, finish batches in flight, commit, exit.

| Error | Action |
|---|---|
| Timeout, connection error, 5xx, S3 error | Up to 3 attempts with backoff |
| 4xx, or first frame cannot be decoded | Log, count, skip the batch |

## 4. Inference service

- YOLOv8n is exported to ONNX at image build, with **all dependency versions pinned**.
- Each pod handles one batch at a time. The shared model object is not safe for parallel calls.
- The container uses a CPU-only PyTorch build, or just ONNX Runtime, to keep the image small.

## 5. Kubernetes and autoscaling

| Workload | Replicas | CPU request / limit | Memory request / limit | Health check |
|---|---|---|---|---|
| Publisher | 1 | 250m / 500m | 512Mi / 1Gi | Recent frame sent |
| Consumer | 1 | 250m / 500m | 512Mi / 1Gi | Recent successful poll |
| Inference | 1 to 3 (KEDA) | 700m / 1000m | 1Gi / 2Gi | `GET /health` |

Nodes: 2 × t3.medium Spot, fixed. By CPU requests, all pods fit, so no cluster autoscaler is needed.

KEDA uses `ceil(total lag / 75)`, limited to 1 to 3 pods, and checks every 15 s. Lag is counted in **frames**. Normal running holds up to about 50 (one batch in flight, one filling), so 75 avoids false scaling.

```mermaid
flowchart LR
    A["Lag up to 75"] --> P1[1 pod]
    B["76 to 150"] --> P2[2 pods]
    C["Over 150"] --> P3[3 pods]
```

**Partitions, consumer parallelism and maximum pods must all stay at 3.** KEDA will not scale past the partition count, and extra pods sit idle if the consumer sends fewer batches at once.

## 6. Infrastructure and CI/CD

| Area | Target |
|---|---|
| EKS | Module v20 or later, API authentication mode, a version in standard support, 2 nodes |
| MSK | Set `num.partitions=3`, TLS only |
| RTSP server | Pinned MediaMTX image that includes FFmpeg, which loops the file into the server |
| ECR | Three repositories created by Terraform |
| State | Remote state in S3, so CI can read outputs |
| Teardown | S3 and ECR set to delete even when not empty |

```mermaid
flowchart TD
    PR[Pull request] --> L[Lint, unit tests, Terraform validate]
    M[Merge to main] --> L2[Same checks] --> B[Build 3 images, tag with commit SHA] --> E[Push to ECR]
    E --> R[Fill manifests from Terraform outputs] --> K[Install or upgrade KEDA] --> A[Apply manifests] --> W{Rollout healthy?}
    W -- Yes --> OK[Done]
    W -- No --> U[Roll back and fail]
```

## 7. Issues found in the current code

**Evidence:** *Tested* means reproduced locally. *Review* means found by reading the code and not run on AWS.

### Blockers

| # | Issue | Where | Evidence | Fix |
|---|---|---|---|---|
| 1 | RTSP server exits with `invalid source`. `file://` is not supported and `loop` is not a command. **No frames ever reach Kafka, which matches "pods ran, no S3 output"** | `rtsp.tf` | Tested (v0.21.6) | Section 6, RTSP server |
| 2 | Publisher health checks call `pgrep`, but its image does not install it (the consumer's does). The pod would never be ready and would keep restarting | `frame-publisher/Dockerfile` | Review | Section 5 health check |
| 3 | Access entries need API authentication mode, which EKS module v19 never sets, so a clean `terraform apply` should fail | `eks.tf` | Review, module source checked | EKS module v20+ |
| 4 | No ECR repositories are created, so a first image push fails | Terraform | Review | Add to Terraform |
| 5 | CI only updates existing Deployments. It never applies manifests or installs KEDA | `deploy.yaml` | Review | Section 6 pipeline |
| 6 | Both services force TLS to Kafka, so a plain local broker cannot work. `env.example` also blanks `KAFKA_BOOTSTRAP` lower down | services, `env.example` | Review | Make the protocol configurable |

### Wrong results or lost data

| # | Issue | Where | Evidence | Fix |
|---|---|---|---|---|
| 7 | 25 frames in one message exceed the roughly 1 MB broker limit for detailed 720p video, and the batch is dropped. The small default clip fits | `publisher.py` | Tested (Kafka 3.6.0 defaults) | One message per frame |
| 8 | Processing errors are swallowed and offsets auto-commit, so failed batches are lost | `consumer.py` | Review | Commit after upload |
| 9 | One undecodable frame gives 24 results with status 200. If it is the first, boxes from another frame would be drawn | `app.py`, `consumer.py` | Tested (API) | Section 1 contract |
| 10 | An exception mid-batch drops all later frames but still returns 200 (2 of 25 results returned) | `app.py` | Tested | Return 500 |
| 11 | Publisher HPA can start up to 3 publishers, each duplicating the stream | `publisher-deployment.yaml` | Review | Remove HPA |
| 12 | Batch numbers restart at 0 with the publisher, so S3 names do not identify a batch | `publisher.py` | Review | Offset-based key |

### Autoscaling and performance

| # | Issue | Where | Evidence | Fix |
|---|---|---|---|---|
| 13 | The topic gets 1 partition by default and KEDA caps pods at the partition count, so it **never scales past 1** | `msk.tf`, KEDA manifest | Tested default, KEDA source checked | 3 partitions |
| 14 | The consumer sends one batch at a time, so extra pods would not help anyway | `consumer.py` | Review | 3 in parallel |
| 15 | Kept-alive connections would keep traffic on old pods | `consumer.py` | Review | New connection per batch |
| 16 | At 30 frames/s, demand is 1.2 batches/s against about 0.48 per pod, so lag grows without limit | publisher config | Tested speed, 1 core | Sample at 5 frames/s |
| 17 | KEDA maximum is 10 pods on at most 2 small nodes, with no cluster autoscaler | KEDA manifest, `variables.tf` | Review | Max 3 pods, 2 nodes |
| 18 | Parallel requests share one model object | `app.py` | Review | One batch at a time |

### Security, cost and upkeep

| # | Issue | Where | Fix |
|---|---|---|---|
| 19 | **Pexels API key committed in a public repo** | `script.py` | Revoke it now. Deleting the line leaves it in git history |
| 20 | AWS account ID, broker and bucket names committed. The README says they are not | `*-final.yaml` | Remove from git |
| 21 | Kafka certificate checks are disabled | `consumer.py`, KEDA manifest | Verify certificates |
| 22 | CI uses long-lived AWS keys | `deploy.yaml` | GitHub OIDC |
| 23 | EKS 1.33 appears to be in extended support, at 6 times the control plane price | `eks.tf` | Newer version |
| 24 | `terraform destroy` fails while the bucket has images, so costs could continue | `s3.tf` | Allow forced delete |
| 25 | PyTorch and ONNX versions are not pinned. The export works today but logs a conversion error | inference `Dockerfile` | Pin versions |
| 26 | `test.py` files are manual scripts. The consumer's prints success without using Kafka or S3 | `services/*/test.py` | Real unit tests |
| 27 | The Kafka address in Terraform's summary will be blank, as only TLS is enabled | `msk.tf`, `outputs.tf` | Use the TLS output |
| 28 | Docs are out of date: a CPU HPA that no longer exists, `kubectl apply` on a folder with unfilled placeholders, and an IAM email invite that AWS does not offer | `README.md`, `docs/` | Update. Give reviewers an IAM or Identity Center user |

## 8. Fix order and checks

```mermaid
flowchart LR
    A["1. Security<br/>#19, #20"] --> B["2. Get frames flowing<br/>#1 to #4, #6"] --> C["3. Correct batching<br/>#7 to #12"] --> D["4. Scaling<br/>#13 to #18"] --> E["5. CI/CD and upkeep<br/>#5, #21 to #28"]
```

| Check | Pass when |
|---|---|
| Local run, plain Kafka and a sample video | Annotated images are produced |
| Kill the consumer mid-batch | The batch is reprocessed, with no gap or duplicate |
| Send a corrupt frame | 25 results returned, with that frame marked as an error |
| Raise to 20 frames/s | Inference scales up, and lag falls |
| Deploy to an empty account, then destroy | Works from the repo alone, and nothing is left running |

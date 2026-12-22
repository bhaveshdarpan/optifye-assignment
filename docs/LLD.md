# LLD: Video Ingestion and Inference Pipeline

Related: [PRD](PRD.md) · [HLD](HLD.md)

Sections 1 to 6 describe the design the code implements. Section 7 covers the main problems found and how each was fixed. Section 8 lists what was tested.

## 1. Data contracts

**Kafka topic:** `video-frames-<stream_id>`, 3 partitions, replication 2. Kept for 24 hours or 1 GB per partition, whichever comes first.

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
- Each block of 25 frames stays on one partition. Block numbering restarts with the publisher, so a batch may then span the gap.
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
| Timeout, connection error, 5xx, S3 error | Up to 5 attempts with backoff |
| Other 4xx, or no frame can be decoded | Log and skip the batch |

The annotated image uses the first frame that can be decoded.

## 4. Inference service

- YOLOv8n is exported to ONNX at image build, with **all dependency versions pinned**.
- Each pod handles one batch at a time. The shared model object is not safe for parallel calls.
- PyTorch is used only in the build stage. The final image has ONNX Runtime alone.
- Frames are padded only to a multiple of 32, not to a full square, which almost halves the time for widescreen video.
- ONNX Runtime uses one thread, to match the CPU limit.

## 5. Kubernetes and autoscaling

| Workload | Replicas | CPU request / limit | Memory request / limit | Health check |
|---|---|---|---|---|
| Publisher | 1 | 250m / 1000m | 512Mi / 1Gi | Recent frame sent |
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

After a peak, KEDA waits 2 minutes before removing pods.

**Partitions, consumer parallelism and maximum pods must all stay at 3.** KEDA will not scale past the partition count, and extra pods sit idle if the consumer sends fewer batches at once.

## 6. Infrastructure and CI/CD

| Area | Target |
|---|---|
| EKS | Module v20 or later, API authentication mode, a version in standard support, 2 nodes |
| MSK | Set `num.partitions=3`, TLS only |
| RTSP server | Pinned MediaMTX image that includes FFmpeg, which loops the file into the server |
| ECR | Three repositories created by Terraform |
| Settings for CI | Terraform writes them to an SSM parameter, which the pipeline reads |
| CI sign-in | GitHub OIDC role, usable only from `main` |
| Teardown | S3 and ECR set to delete even when not empty |

```mermaid
flowchart TD
    PR[Pull request] --> L[Unit tests, Terraform validate]
    M[Merge to main] --> L2[Same checks] --> B[Build 3 images, tag with commit SHA] --> E[Push to ECR]
    E --> R[Fill manifests from SSM settings] --> K[Install or upgrade KEDA] --> A[Apply manifests] --> W{Rollout healthy?}
    W -- Yes --> OK[Done]
    W -- No --> U[Roll back and fail]
```

## 7. Problems found and fixed

An earlier version of this pipeline deployed but produced no output. These are the main problems found while reviewing and testing it. *Tested* means reproduced locally, and *Review* means found by reading the code.

### Nothing reached the output

| Problem | Evidence | Fix |
|---|---|---|
| The RTSP server rejected its config and exited, so no frame ever reached Kafka | Tested | FFmpeg loops the file into MediaMTX |
| The publisher's health check used a tool missing from its image, so its pod would keep restarting | Review | Check files that the publisher updates |
| A clean Terraform apply was expected to fail on EKS access settings, and no image repositories were created | Review | Newer EKS module, ECR added |
| The pipeline could only update existing Deployments, not create them | Review | Render and apply the full manifests |

### Data lost without an error

| Problem | Evidence | Fix |
|---|---|---|
| `kafka-python` 2.0.2 skipped records when a partition was paused and resumed: 759 of 6,000 delivered in a stress test | Tested | Version 2.3.3 delivers all 6,000 |
| 25 frames in one message exceeded Kafka's limit of about 1 MB for detailed 720p video | Tested | One message per frame |
| Failed batches were skipped, because offsets were committed automatically | Review | Commit only after the upload |
| One bad frame shortened the inference response, but the status was still 200 | Tested | One result per frame, always |

### Scaling that could not work

| Problem | Evidence | Fix |
|---|---|---|
| The topic had one partition, and KEDA never scales past the partition count | Tested, KEDA source checked | 3 partitions |
| The consumer sent one batch at a time, so extra pods would sit idle | Review | Up to 3 batches in parallel |
| Reused HTTP connections would keep traffic on old pods | Review | New connection per batch |
| A CPU autoscaler on the publisher would have duplicated the stream | Review | Exactly one publisher per stream |
| Checksums in pure Python used up the consumer's CPU limit | Tested | Native `crc32c` package |

### Security

Kafka certificates are now verified, CI signs in to AWS with short-lived credentials instead of stored keys, and configuration values are supplied at deploy time instead of being committed.

## 8. Test status

Tested locally with the real container images, Kafka 3.6.0, the RTSP server config from `rtsp.tf`, and a simple stand-in for S3.

| Check | Result |
|---|---|
| Full path from RTSP to annotated image | ✅ Boxes match the original YOLOv8n model |
| Consumer killed, S3 down, Kafka restarted | ✅ Every full batch processed, with no gap. One was redone, onto the same S3 key |
| Inference down, RTSP stream lost | ✅ Recovered without a restart |
| Corrupt frame | ✅ 25 results returned, and the batch completed |
| TLS to Kafka | ✅ Works with a trusted certificate, refuses an untrusted one |
| Scaling decision, using KEDA's own Kafka scaler code | ✅ 1 pod at 5 frames/s, 2 then 3 at 15 frames/s. Lag fell once pods were added |
| Unit tests | ✅ 20 pass |
| Manifests | ✅ Accepted by a Kubernetes 1.34 API server |
| Terraform | ✅ `validate` passes. ❌ `plan` and `apply` not run |
| GitHub workflow | ✅ Tests and Terraform validation pass. ❌ Deploy stage not run to completion |
| Pods on a real cluster, IAM roles, MSK | ❌ **Not tested. Needs an AWS account** |

### Next steps

1. Deploy to AWS and repeat the failure and scaling checks on a real cluster.
2. Measure batch time on t3.medium, and adjust the frame rate if it is well above 2.2 s.
3. Balance batches across pods by load. Random balancing limits 3 pods to about 1.6 times the throughput of one.

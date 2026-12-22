# HLD: Video Ingestion and Inference Pipeline

Related: [PRD](PRD.md) · [LLD](LLD.md)

This describes the design the code now implements. It has not been deployed to AWS yet.

## 1. Architecture

```mermaid
flowchart TB
    subgraph VPC
        subgraph Public subnet
            R["RTSP server<br/>t3.micro"]
        end
        subgraph Private subnets
            subgraph EKS
                P["Frame publisher<br/>1 pod"]
                C["Consumer<br/>batches, annotates"]
                I["Inference<br/>1 to 3 pods"]
                K["KEDA"]
            end
            M[("MSK<br/>1 topic per stream<br/>3 partitions")]
        end
    end
    S[("S3")]

    R -->|RTSP| P
    P -->|1 message per frame| M
    M --> C
    C -->|25 frames, HTTP| I
    I -->|bounding boxes| C
    C -->|annotated JPEG| S
    M -.->|consumer lag| K
    K -.->|scales| I
```

| Component | Responsibility |
|---|---|
| RTSP server | Loops the demo video as a live stream |
| Frame publisher | Samples frames, encodes them as JPEG, sends one Kafka message each |
| MSK | Buffers frames and absorbs bursts. Its lag drives scaling |
| Consumer | Builds batches of 25, calls inference, draws boxes, uploads, commits |
| Inference | Stateless YOLOv8n (ONNX, CPU). Returns boxes only |
| KEDA | Sets the inference pod count from consumer lag |
| S3 | Stores annotated images, which expire after 7 days |

## 2. Data flow

```mermaid
sequenceDiagram
    participant P as Publisher
    participant K as Kafka
    participant C as Consumer
    participant I as Inference
    participant S as S3
    loop every sampled frame
        P->>K: one frame
    end
    K->>C: frames
    Note over C: collect 25 from one partition
    C->>I: batch of 25
    I-->>C: 25 sets of boxes
    Note over C: draw boxes on first frame
    C->>S: annotated image
    C->>K: commit offsets
```

Offsets are committed **only after the S3 upload**. After a crash the batch is processed again and overwrites the same S3 object, so nothing is lost or duplicated.

This was tested locally by killing the consumer, stopping S3 and restarting Kafka.

## 3. Key decisions

| Decision | Reason | Trade-off |
|---|---|---|
| Batch in the consumer | Small messages, and matches the brief | Consumer must hold and track partial batches |
| Whole blocks of 25 frames go to one partition | Each batch stays consecutive while partitions run in parallel | Batches may finish out of order |
| One batch in flight per partition | Simple commits, and work for up to 3 inference pods | Parallelism is capped by the partition count |
| Annotate in the consumer | The brief forbids it in the model container | Consumer needs OpenCV |
| Exactly one publisher per stream | A second one would duplicate every frame | After a restart, a batch can span the gap in the stream |
| HTTP/JSON for inference | Already works and is easy to demo | Base64 adds about a third to payload size |

## 4. Scaling

```mermaid
flowchart LR
    A[Frame rate rises] --> B[Lag grows] --> C[KEDA adds inference pods] --> D[Consumer sends up to 3 batches at once] --> E[Lag falls] --> F[KEDA removes pods]
```

Inference is the bottleneck: one batch of 25 widescreen frames takes about 2.2 s on one CPU core. Measured in a local test with one core per pod:

```mermaid
xychart-beta
    title "Measured capacity (batches per second)"
    x-axis ["1 pod", "2 pods", "3 pods"]
    y-axis "Batches per second" 0 --> 1
    bar [0.47, 0.68, 0.75]
```

| Load | Demand | Pods needed |
|---|---|---|
| Normal, 5 frames/s | 0.2 batches/s | 1 |
| Demo burst, 15 frames/s | 0.6 batches/s | 2 |

Extra pods add less than a full share because a Kubernetes Service picks pods at random, so two batches can land on the same one. **Re-measure on t3.medium**, which may be slower.

## 5. Deployment

```mermaid
flowchart LR
    T[Terraform] --> A["VPC, EKS, MSK, S3,<br/>ECR, RTSP server, IAM"]
    G[Push to main] --> H[Test] --> B[Build images] --> E[Push to ECR] --> D[Apply manifests and KEDA] --> V[Check rollout]
    A -.->|outputs| D
```

Terraform is run by hand because it creates billable resources. Everything after that is GitHub Actions.

## 6. Security and reliability

- **Network:** MSK and the EKS nodes are private. The RTSP port is reachable only from inside the VPC.
- **Access:** The consumer gets S3 access through its own IAM role. CI uses short-lived OIDC credentials, with no stored AWS keys.
- **Encryption:** TLS to Kafka with certificates verified, and S3 encrypted at rest.
- **Accepted limits:** two brokers, one NAT gateway, Spot nodes. Fine for a demo, not for production.

## 7. Cost

```mermaid
xychart-beta
    title "Estimated cost per hour (US cents)"
    x-axis ["EKS control plane", "2 MSK brokers", "NAT gateway", "2 Spot nodes", "RTSP and IPs"]
    y-axis "US cents" 0 --> 12
    bar [10, 10, 6, 4, 2]
```

This is about $0.32 per hour, so ₹1000 lasts **roughly 34 hours** at ₹90 per dollar.

- Only the EKS price was checked against AWS sources. The rest are estimates, so confirm them in the AWS Pricing Calculator.
- **Use an EKS version in standard support.** Extended support costs $0.60 per hour instead of $0.10, which cuts the budget to about 13 hours. The repo now uses 1.35 instead of 1.33, which appears to be in extended support. Check the [EKS version calendar](https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html).
- Create the stack shortly before the demo, set a billing alarm at ₹800, and destroy it straight after.

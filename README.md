# Real-time video inference pipeline

An event-driven pipeline that reads a live video stream, detects objects in it, and saves annotated images. It is built with Kafka, Kubernetes and Terraform on AWS, and is designed to lose no batch when a component fails and to scale with the workload.

**Stack:** Python · Kafka (AWS MSK) · Kubernetes (AWS EKS) · KEDA · YOLOv8 on ONNX Runtime · FastAPI · Terraform · GitHub Actions · Docker · S3

## Use case

Factories, warehouses, shops and roads already have cameras, but nobody can watch every feed. A pipeline like this turns raw video into data that software can act on, for example:

- **Manufacturing:** spotting stalled lines or missing safety gear
- **Warehousing and retail:** counting people, vehicles or stock
- **Traffic and security:** detecting vehicles or people in restricted areas

The hard part is less the model than everything around it. Video never pauses, inference is slow, and components fail. This project focuses on that engineering. It uses a general-purpose detection model, which could be replaced by one trained for a specific task.

## Architecture

```mermaid
flowchart LR
    A[RTSP camera stream] --> B[Frame publisher]
    B -->|one message per frame| C[("Kafka<br/>3 partitions")]
    C --> D["Consumer<br/>batches of 25"]
    D <-->|frames, bounding boxes| E["Inference service<br/>1 to 3 pods"]
    D -->|annotated image| F[("S3")]
    C -.->|consumer lag| G[KEDA]
    G -.->|scales| E
```

1. **The publisher** samples frames from the stream and sends each one to Kafka.
2. **Kafka** absorbs bursts, so a slow model never blocks the live stream.
3. **The consumer** groups frames into batches of 25, calls the model, draws the boxes and uploads one annotated image per batch.
4. **The inference service** is stateless and runs on CPU, so it can scale separately from everything else.
5. **KEDA** adds inference pods when unprocessed frames build up, and removes them when the backlog clears.

Terraform defines the infrastructure. GitHub Actions tests every pull request and contains the deployment pipeline for EKS.

## Engineering highlights

| Challenge | Approach | Result in local tests |
|---|---|---|
| Losing work when something crashes | Commit Kafka offsets only after the upload, and give each batch a fixed S3 key so a retry is harmless | No gaps after killing the consumer, stopping storage and restarting Kafka |
| Knowing when to scale | Scale on Kafka lag, which measures the backlog directly, instead of CPU | KEDA's scaler asked for 1 pod at 5 frames/s, and up to 3 at 15 frames/s |
| Slow CPU inference | Use ONNX Runtime, and avoid padding widescreen frames to a square | Batch time cut from 4.1 s to 2.2 s on one core |
| Frames vanishing without an error | Traced gaps in Kafka offsets to a bug in the client library | Delivery went from 759 to all 6,000 messages in a stress test |

**Status:** tested end to end on one machine with the real container images, Kafka, and a stand-in for S3. The current version has not been run on AWS. The LLD lists [what was and was not tested](docs/LLD.md#8-test-status).

## Documents

| Document | Read it for |
|---|---|
| [Product requirements (PRD)](docs/PRD.md) | The problem, requirements and success criteria |
| [High-level design (HLD)](docs/HLD.md) | Architecture, key decisions and their trade-offs, scaling and cost |
| [Low-level design (LLD)](docs/LLD.md) | Data contracts, failure handling, issues found and test results |
| [Autoscaling on Kafka lag](docs/KEDA_KAFKA_LAG.md) | How KEDA is configured, and why |

Short on time? The [key decisions in the HLD](docs/HLD.md#3-key-decisions) are the best place to start.

## Repository layout

| Path | Content |
|---|---|
| [`services/frame-publisher`](services/frame-publisher) | Video stream to Kafka |
| [`services/consumer-service`](services/consumer-service) | Batching, retries, annotation and upload |
| [`services/inference-service`](services/inference-service) | Object detection API |
| [`infrastructure/terraform`](infrastructure/terraform) | Network, EKS, MSK, ECR, S3, stream server and access roles |
| [`infrastructure/kubernetes`](infrastructure/kubernetes) | Kubernetes manifest templates and autoscaling rule |
| [`.github/workflows`](.github/workflows) | CI/CD pipeline |

<details>
<summary>Deploying it to AWS</summary>

This creates billable resources, at roughly $0.32 per hour ([cost breakdown](docs/HLD.md#7-cost)).

1. If you use a fork, set the Terraform variable `github_repository` to its `owner/name`.
2. With AWS credentials set, run `terraform init` and `terraform apply` in `infrastructure/terraform`.
3. In GitHub, set the repository variable `AWS_DEPLOY_ROLE_ARN` to the `github_deploy_role_arn` output.
4. Run the workflow on `main`. Images appear in the S3 bucket under `annotated/`.
5. Run `terraform destroy` when finished.

</details>

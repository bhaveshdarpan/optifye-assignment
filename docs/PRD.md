# PRD: Video Ingestion and Inference Pipeline

Related: [HLD](HLD.md) · [LLD and issue list](LLD.md)

## 1. Problem and goal

Take a live RTSP video stream, detect objects in it on AWS, and save annotated images as proof that it works. The result must be reproducible from code and cheap enough for a short demo.

```mermaid
flowchart LR
    A[RTSP video] --> B[Kafka] --> C[Batches of 25 frames] --> D[Object detection on EKS] --> E[Annotated images in S3]
```

**Users:** the Optifye reviewers, who inspect the AWS account and watch a live walkthrough, and the engineer who deploys, demos and tears down the system.

## 2. Requirements

| ID | Requirement | Priority |
|---|---|---|
| R1 | A t3.micro runs an RTSP server that loops a demo video | Must |
| R2 | Frames are published to MSK, one topic per video stream | Must |
| R3 | Frames are grouped into batches of 25 before inference | Must |
| R4 | A containerised CPU detection model runs on EKS (Deployment + Service) | Must |
| R5 | A consumer service calls inference once per batch | Must |
| R6 | At least one annotated frame per batch is uploaded to S3, drawn **outside** the model container | Must |
| R7 | Infrastructure is defined as code, with K8s manifests | Must |
| R8 | New AWS account, with `founders@optifye.ai` as administrator | Must |
| R9 | Inference autoscales on Kafka lag | Bonus |
| R10 | A real CI/CD pipeline deploys the services, not a shell script | Bonus |

**Constraints:** 24-hour delivery, CPU only, AWS spend within ₹1000.

**Out of scope:** GPU inference, model training, a user interface, multi-region, long-term storage, and production-grade availability.

## 3. Success criteria

| Measure | Target |
|---|---|
| End to end | Images appear in S3 with no manual steps after deployment |
| Batch size | Every inference call has exactly 25 frames |
| Coverage | One annotated image for each successfully processed batch |
| Failure recovery | Killing the consumer or an inference pod loses no batch already in Kafka |
| Autoscaling | Raising the frame rate adds inference pods, and lag then falls |
| Reproducibility | A clean account reaches a working state from the repo alone |
| Cost | Total spend under ₹1000, and teardown leaves nothing running |

## 4. Current status

The design covers every technical requirement, but the code does not yet work from a clean start. Details are in the [LLD issue list](LLD.md#7-issues-found-in-the-current-code).

| Requirement | Status | Why |
|---|---|---|
| R1 | ❌ Broken | The RTSP server rejects its config and exits |
| R2 | ⚠️ Partial | Publisher exists, but receives no frames and its probes likely fail |
| R3 | ⚠️ Partial | Batched in the publisher, so large batches exceed the Kafka message limit |
| R4 | ✅ Works | Model exports and answered a 25-frame request in a local test |
| R5, R6 | ⚠️ Partial | Logic exists, but failed batches are silently lost |
| R7 | ⚠️ Partial | No ECR repositories, and a clean `terraform apply` is expected to fail |
| R8 | ❔ Unverified | Needs a check in the AWS account |
| R9 | ❌ Broken | Can never scale beyond one pod |
| R10 | ⚠️ Partial | Cannot do a first deployment. GitHub shows no runs |

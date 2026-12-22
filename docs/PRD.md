# PRD: Video Ingestion and Inference Pipeline

Related: [HLD](HLD.md) · [LLD](LLD.md)

## 1. Problem and goal

Cameras produce more video than people can watch. The goal is a pipeline that takes a live stream, detects objects in it, and saves annotated images that a person or another system can act on. It must survive component failures, scale with the workload, and be reproducible from code at low cost.

```mermaid
flowchart LR
    A[RTSP video] --> B[Kafka] --> C[Batches of 25 frames] --> D[Object detection on EKS] --> E[Annotated images in S3]
```

**Users:**

- **Operations teams**, who review the annotated images
- **Application developers**, who build alerts or reports on the detections
- **Platform engineers**, who deploy and run the pipeline

## 2. Requirements

| ID | Requirement | Priority |
|---|---|---|
| R1 | Read a live RTSP stream. A small server loops a sample video in place of a camera | Must |
| R2 | Frames are published to MSK, one topic per video stream | Must |
| R3 | Frames are grouped into batches of 25 before inference | Must |
| R4 | A containerised CPU detection model runs on EKS (Deployment + Service) | Must |
| R5 | A consumer service calls inference once per batch | Must |
| R6 | At least one annotated frame per batch is uploaded to S3, drawn **outside** the model container | Must |
| R7 | Infrastructure is defined as code, with K8s manifests | Must |
| R8 | Inference autoscales on Kafka lag | Should |
| R9 | A CI/CD pipeline tests and deploys the services | Should |

**Constraints:** CPU only, and small enough to run for well under $1 per hour.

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
| Cost | Under $1 per hour, and teardown leaves nothing running |

## 4. Current status

The code now covers every technical requirement and passes local tests. This version has **not been run on AWS**. See the [test status](LLD.md#8-test-status) and the [problems solved](LLD.md#7-problems-found-and-fixed) along the way.

| Requirement | Code | Tested locally | Tested on AWS |
|---|---|---|---|
| R1 to R3: stream, Kafka, batches of 25 | ✅ | ✅ | ❌ |
| R4 to R6: inference, consumer, S3 images | ✅ | ✅ | ❌ |
| R7: infrastructure as code | ✅ | ⚠️ Validated only | ❌ |
| R8: autoscaling on Kafka lag | ✅ | ⚠️ Scaling decision only | ❌ |
| R9: CI/CD pipeline | ✅ | ✅ Test stages pass on GitHub | ❌ Deploy stage |

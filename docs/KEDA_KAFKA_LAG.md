# Autoscaling inference on Kafka lag

KEDA reads the consumer group's lag from MSK and sets the number of inference pods. The pipeline installs KEDA and applies the ScaledObject, so there is nothing to do by hand.

| Setting | Value | Why |
|---|---|---|
| `lagThreshold` | 75 frames per pod | Normal running holds up to about 50 |
| `minReplicaCount` / `maxReplicaCount` | 1 / 3 | The maximum must equal the topic's partition count |
| `pollingInterval` | 15 s | Reacts quickly to bursts |
| Scale-down wait | 120 s | Avoids adding and removing pods repeatedly |

Do not add a CPU autoscaler to the same Deployment, as the two would conflict.

## See it scale

Raise the frame rate, then watch the pods:

```bash
kubectl set env deployment/frame-publisher FPS=15
```

```bash
kubectl get hpa,pods -w
```

Lag passes 75 and KEDA adds pods. Return to normal by removing the override:

```bash
kubectl set env deployment/frame-publisher FPS-
```

To raise the maximum, change three values together: `num.partitions` in `msk.tf`, `MAX_PARALLEL_BATCHES` in the consumer manifest, and `maxReplicaCount`. `num.partitions` only affects new topics.

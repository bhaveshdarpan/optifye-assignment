# Video ingestion and inference

Reads an RTSP stream, sends frames through Kafka, detects objects in batches of 25 on Kubernetes, and saves annotated images to S3.

| Document | Content |
|---|---|
| [PRD](docs/PRD.md) | Requirements and success criteria |
| [HLD](docs/HLD.md) | Architecture, data flow, scaling, cost |
| [LLD](docs/LLD.md) | Contracts, behaviour, issues found, test status |
| [Account and cost](docs/AWS_ACCOUNT_AND_COST.md) | Reviewer access and budget |
| [KEDA](docs/KEDA_KAFKA_LAG.md) | Autoscaling on Kafka lag |

## Layout

- `services/frame-publisher`: RTSP to Kafka, one message per frame
- `services/consumer-service`: batches frames, calls inference, annotates, uploads to S3
- `services/inference-service`: YOLOv8n on ONNX Runtime, CPU only
- `infrastructure/terraform`: VPC, EKS, MSK, ECR, S3, RTSP server, GitHub deploy role
- `infrastructure/kubernetes`: manifest templates, filled in by `scripts/render_manifests.py`. Do not apply them directly.
- `.github/workflows/deploy.yaml`: tests on pull requests, deploys from `main`

## Deploy

1. With AWS credentials set, create the infrastructure. This starts billing.

   ```bash
   terraform -chdir=infrastructure/terraform init
   ```

   ```bash
   terraform -chdir=infrastructure/terraform apply
   ```

2. In GitHub, set the repository variable `AWS_DEPLOY_ROLE_ARN` to the `github_deploy_role_arn` output (Settings > Secrets and variables > Actions > Variables).
3. Push to `main`, or run the workflow by hand. Images appear in the bucket under `annotated/`.
4. Destroy everything after the demo.

   ```bash
   terraform -chdir=infrastructure/terraform destroy
   ```

If you deploy from a fork, also set the Terraform variable `github_repository`.

## Test

From a service's folder, with Python 3.11:

```bash
pip install -r requirements.txt -r ../requirements-dev.txt
```

```bash
python -m pytest
```

To run the services locally you need a Kafka broker and an RTSP stream. See [env.example](env.example).

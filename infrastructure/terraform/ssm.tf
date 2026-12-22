locals {
  deploy_config = {
    EKS_CLUSTER           = module.eks.cluster_name
    AWS_REGION            = var.aws_region
    ECR_REGISTRY          = split("/", aws_ecr_repository.services["inference-service"].repository_url)[0]
    MSK_BOOTSTRAP_SERVERS = aws_msk_cluster.main.bootstrap_brokers_tls
    S3_BUCKET_NAME        = aws_s3_bucket.inference_results.id
    IAM_ROLE_ARN          = module.s3_irsa_role.iam_role_arn
    RTSP_URL              = "rtsp://${aws_instance.rtsp.private_ip}:8554/media"
  }
}

# Values needed to render the Kubernetes manifests. Published here because Terraform state is
# local, so CI cannot read its outputs.
resource "aws_ssm_parameter" "deploy_config" {
  name  = "/${var.cluster_name}/deploy-config"
  type  = "String"
  value = jsonencode(local.deploy_config)
}

output "deploy_config" {
  description = "Values used by scripts/deploy-k8s.ps1"
  value       = local.deploy_config
}

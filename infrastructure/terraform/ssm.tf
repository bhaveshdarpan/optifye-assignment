# Values the CI/CD pipeline needs to render the Kubernetes manifests.
# Published here because Terraform state is local and CI cannot read it.
resource "aws_ssm_parameter" "deploy_config" {
  name = "/${var.cluster_name}/deploy-config"
  type = "String"

  value = jsonencode({
    MSK_BOOTSTRAP_SERVERS = aws_msk_cluster.main.bootstrap_brokers_tls
    S3_BUCKET_NAME        = aws_s3_bucket.inference_results.id
    IAM_ROLE_ARN          = module.s3_irsa_role.iam_role_arn
    RTSP_URL              = "rtsp://${aws_instance.rtsp.private_ip}:8554/media"
    AWS_REGION            = var.aws_region
  })
}

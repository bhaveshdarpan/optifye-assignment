output "region" {
  description = "AWS region"
  value       = var.aws_region
}

output "cluster_name" {
  description = "Name of the EKS cluster"
  value       = var.cluster_name
}

output "vpc_id" {
  description = "VPC ID"
  value       = module.vpc.vpc_id
}

output "private_subnets" {
  description = "Private subnet IDs"
  value       = module.vpc.private_subnets
}

output "public_subnets" {
  description = "Public subnet IDs"
  value       = module.vpc.public_subnets
}

output "deployment_summary" {
  description = "Summary of deployed resources"
  value       = <<-EOT
  
  ================================
  DEPLOYMENT SUMMARY
  ================================
  
  Region: ${var.aws_region}
  Cluster: ${var.cluster_name}
  
  KAFKA (MSK):
  - Bootstrap Servers: ${aws_msk_cluster.main.bootstrap_brokers_tls}
  
  KUBERNETES (EKS):
  - Cluster Name: ${module.eks.cluster_name}
  - Endpoint: ${module.eks.cluster_endpoint}
  - Configure kubectl: aws eks update-kubeconfig --region ${var.aws_region} --name ${module.eks.cluster_name}
  
  S3:
  - Bucket: ${aws_s3_bucket.inference_results.id}
  - Region: ${aws_s3_bucket.inference_results.region}
  
  IAM:
  - Consumer Service Role ARN: ${module.s3_irsa_role.iam_role_arn}
  
  NEXT STEPS:
  1. Set the GitHub repository variable AWS_DEPLOY_ROLE_ARN to: ${aws_iam_role.github_deploy.arn}
  2. Push to main, or run the "Build and Deploy to EKS" workflow
  
  ================================
  EOT
}

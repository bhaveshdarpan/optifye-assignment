# AWS account and cost

## Account and reviewer access

1. Create a new AWS account for this assignment. Do not reuse a personal one.
2. Give `founders@optifye.ai` administrator access. AWS cannot invite an IAM user by email, so use one of these:
   - **IAM Identity Center:** add a user with that email and assign the `AdministratorAccess` permission set. AWS emails them an invitation.
   - **IAM user:** create a console user with the `AdministratorAccess` policy, and send the sign-in link and temporary password privately.

## Cost

The reimbursement limit is ₹1000. The stack costs roughly $0.32 per hour, so that lasts about 34 hours. See the [HLD](HLD.md#7-cost) for the breakdown and how certain it is.

- Leaving it running for a month would cost far more than the limit.
- Set a billing alarm at ₹800.
- Run `terraform destroy` straight after the demo. It also deletes the images in S3 and ECR.

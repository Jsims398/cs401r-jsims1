#!/usr/bin/env bash
# Lab 7 Task 2a — AWS Price List API pulls. Run 2026-12-03T02:54Z (2026-12-02 local).
# --region us-east-1 selects the pricing API endpoint; the regionCode filter selects what is priced.
set -e
R="--region us-east-1 --output json"
aws pricing get-products --service-code AmazonSageMaker $R --filters 'Type=TERM_MATCH,Field=instanceName,Value=ml.m5.large'  'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' > sagemaker-ml.m5.large.json
aws pricing get-products --service-code AmazonSageMaker $R --filters 'Type=TERM_MATCH,Field=instanceName,Value=ml.t2.medium' 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' > sagemaker-ml.t2.medium.json
aws pricing get-products --service-code AmazonSageMaker $R --filters 'Type=TERM_MATCH,Field=instanceName,Value=ml.t3.medium' 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' > sagemaker-ml.t3.medium.json
aws pricing get-products --service-code AmazonSageMaker $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' 'Type=TERM_MATCH,Field=productFamily,Value=FeatureStore PayPerRequestThroughput' > sagemaker-featurestore-requests.json
aws pricing get-products --service-code AmazonSageMaker $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' 'Type=TERM_MATCH,Field=productFamily,Value=FeatureStore Storage' > sagemaker-featurestore-storage.json
aws pricing get-products --service-code AWSGlue $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' > glue.json
aws pricing get-products --service-code AmazonCloudWatch $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' > cloudwatch.json
aws pricing get-products --service-code AmazonEC2 $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' 'Type=TERM_MATCH,Field=productFamily,Value=NAT Gateway' > ec2-nat-gateway.json
aws pricing get-products --service-code AmazonS3 $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' 'Type=TERM_MATCH,Field=volumeType,Value=Standard' > s3-standard.json
aws pricing get-products --service-code AmazonS3 $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' 'Type=TERM_MATCH,Field=productFamily,Value=API Request' > s3-requests.json
aws pricing get-products --service-code AmazonBedrock $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' > bedrock.json
aws pricing get-products --service-code CodeBuild $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' > codebuild.json
aws pricing get-products --service-code awskms $R --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' > kms.json

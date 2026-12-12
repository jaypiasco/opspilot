#!/usr/bin/env node
import * as cdk from "aws-cdk-lib";
import { OpsPilotStack } from "../lib/opspilot-stack";

const app = new cdk.App();
new OpsPilotStack(app, "OpsPilotStack", {
  env: {
    account: process.env.CDK_DEFAULT_ACCOUNT,
    region: process.env.CDK_DEFAULT_REGION ?? "ap-southeast-1",
  },
});

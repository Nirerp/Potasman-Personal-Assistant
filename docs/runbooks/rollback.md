# Pause, rollback and cleanup

Source your private operator environment and check the project and region with `make status`. Back up state, private variables, database and storage securely. Keep grant encryption keys available and test restore in isolation.

- Restore the affected specialist mode to legacy for a regression. Completed writes remain in effect.
- Use `make stop` for a pause with the portal available or `make stop-all` to pause it too. Inspect the backlog before `make start`. Never replay a purchase or approval as a test.
- Terraform ignores image changes after initial creation. For manual updates, push a new immutable tag using the [registry instructions](../deployment.md#3-registry-and-image). Record current serving revisions. Deploy the verified digest with zero traffic to each role, check readiness and shift traffic in Cloud Run. Verify API health, unsigned webhook rejection, private service access and delivery. If a check fails, restore each recorded revision.

```bash
gcloud run services update-traffic "$SERVICE" --to-revisions="$PREVIOUS_REVISION=100" \
  --project="$PROJECT_ID" --region="$GCP_REGION"
```

For permanent shutdown, confirm backups, revoke grants and tokens, remove the webhook and pause workloads. Inspect `terraform -chdir=terraform plan -destroy` privately before authorizing any removal. The optional KMS key and OAuth project intentionally resist deletion. Never bypass protection blindly. Destroying keys can permanently prevent recovery. Firestore may be abandoned in place. Review remaining secrets, images, data and billing before separately authorizing closure of dedicated projects. Never close a shared project.

# OCI Always Free retry

A generic GitHub Actions job for an existing Oracle Cloud **Free Tier** account. Do not upgrade the account to run it. Use a standard GitHub-hosted Linux runner. The schedule is nominally every ten minutes; scheduled jobs may be delayed. Do not run another launcher during activation.

1. Verify that the account is still Free Tier, its home region is São Paulo, and the approved image, boot volume and available tenancy quota remain Always Free. The job only allows A1 Flex (1 OCPU, 6 GB RAM) and E2.1 Micro, with a 50 GB boot volume.
2. Add an OCI Notifications topic and confirm an email subscription before activating. Use an OCI identity scoped to read instances, launch in the intended compartment and network, and publish to this topic.
3. Under **Settings → Secrets and variables → Actions**, set repository secrets named `OCI_KEY_PEM` (OCI API signing PEM, not the SSH key) and `OCI_SETTINGS` (JSON with the following keys). Never commit either secret or diagnostic logs with identities or payloads. Use only a public SSH key in `ssh_public_key`.

```json
{
  "user": "OCID of API user",
  "tenancy": "OCID of tenancy",
  "fingerprint": "fingerprint of API signing key",
  "compartment": "OCID of target compartment",
  "subnet": "OCID of existing public subnet",
  "ad": "tenancy-specific São Paulo AD-1 name",
  "instance_name": "desired instance display name",
  "attempt_id": "fixed identifier for this provisioning campaign",
  "arm_image": "OCID of an eligible ARM image",
  "amd_image": "OCID of an eligible AMD image",
  "ssh_public_key": "ssh-ed25519 ...",
  "notify_topic": "OCID of confirmed OCI Notifications topic"
}
```

4. Run the workflow manually with **read_only** selected. Use **self_test** first to verify the job without accessing Oracle. It lists instances of the configured name and does not create anything.
5. Verify notifications separately in the OCI Console. Stop the old scheduler, confirm that no other launch is in flight, and set the Actions repository variable `OCI_RETRY_ENABLED` to `true`.
6. When the instance reaches RUNNING, the workflow requests the email notification and disables itself. If a launch response is ambiguous, it disables rather than switching shapes. Check Compute and current workflow logs before re-enabling anything. Keep the same attempt ID while resolving an uncertain launch. Provider and email delivery are not guaranteed.

Tests: `python -m unittest -v` runs locally without accessing OCI.

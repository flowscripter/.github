# Windows Code Signing

`release-bun-executable.yml` signs the Windows x64 and arm64 executables, and `release-bun-rust-library.yml` signs the Windows x64 and arm64 FFI `.dll` files, with [Azure Artifact Signing](https://learn.microsoft.com/azure/artifact-signing/) before releasing them. 

NOTE: Unsigned binaries are blocked by Windows Smart App Control ("An Application Control policy has blocked this file") until they gain cloud reputation, which a new release never has. 

NOTE: Smart App Control checks every binary that is loaded, so a signed executable does not cover an unsigned `.dll` that it loads through FFI: the library has to be signed too.

## How It Works

- Each Windows release job logs in to Azure with `azure/login` using GitHub OIDC (no client secret), then signs with `azure/artifact-signing-action`, timestamped by `http://timestamp.acs.microsoft.com`.
- Executables sign `<executable-name>.exe` before zipping.
- Libraries sign the `.dll` files in `target/release` before the `.shasum` files are written, so the checksums match the signed files.
- `azure/artifact-signing-action` does not run on Windows ARM runners. In both workflows the arm64 binary is compiled on `windows-11-arm` (`build-windows-arm64`), uploaded as a workflow artifact, and signed and released on `windows-latest` (`release-windows-arm64`).
- All settings are GitHub Actions variables, not secrets.
- When `AZURE_CLIENT_ID` or `AZURE_SIGNING_ACCOUNT` is not set for the calling repo, the signing steps are skipped, a notice is written to the run, and the executable is released unsigned.

## One-Time Azure Setup

1. **Azure account and subscription.** Sign in at <https://portal.azure.com> and create a pay-as-you-go subscription if you don't have one. Artifact Signing Basic costs about USD 10 per month.
2. **Register the resource provider.** Subscriptions > your subscription > Resource providers > `Microsoft.CodeSigning` > Register.
3. **Create the Artifact Signing account.** Search "Artifact Signing Accounts" > Create. Pick the subscription, a new resource group (for example `flowscripter-signing`), a name (for example `flowscripter`), a region and the Basic SKU. When it is created, copy the **Account URI** from its Overview page (for example `https://weu.codesigning.azure.net/`). This is the endpoint.
4. **Give yourself the verifier role.** On the signing account > Access control (IAM) > Add role assignment > `Artifact Signing Identity Verifier` > assign it to your own user. Identity validation needs it.
5. **Validate your identity.** On the signing account > Identity validations > New. Choose **Public** trust, then **Individual** (developer) or **Organization**. Individual validation is not offered in every country; the portal shows whether it is available to you. Microsoft verifies the details (and for individuals, a government ID through a verification partner). This can take from hours to several days. Wait for status **Completed**.
6. **Create the certificate profile.** On the signing account > Certificate profiles > Create > **Public Trust**. Name it (for example `flowscripter-public`), select the completed identity validation and create it. The publisher name shown on signed files comes from the validated identity.

## App Registration and OIDC

7. **Create the app registration.** Microsoft Entra ID > App registrations > New registration, name it (for example `flowscripter-github-signing`), single tenant, no redirect URI. From its Overview copy the **Application (client) ID** and **Directory (tenant) ID**. Do not create a client secret.
8. **Add a federated credential for each signed repo.** The subject must match the one in the repo's OIDC token, and flowscripter repos use one of two formats. Check the repo first:

   ```
   gh api repos/flowscripter/<repo>/actions/oidc/customization/sub --jq .sub_claim_prefix
   ```

   The credential's subject is that prefix followed by `:ref:refs/heads/main`. A reusable workflow gets the caller's token, so the subject names the calling repo, not `.github`.

   - **Name-based prefix** (`repo:flowscripter/<repo>`, repos created up to 2026-07): on the app registration > Certificates & secrets > Federated credentials > Add credential > scenario **GitHub Actions deploying Azure resources**, enter Organization `flowscripter`, Repository the repo (for example `example-cli`), Entity type **Branch**, branch `main`, and Name the repo name. This gives the subject `repo:flowscripter/<repo>:ref:refs/heads/main`.
   - **ID-based prefix** (`repo:flowscripter@40216570/<repo>@<repo id>`, repos created from 2026-08, where `use_immutable_subject` is `true`): the GitHub scenario builds a name-based subject, which these tokens don't match (Azure login fails with `AADSTS700213: No matching federated identity record found`). Use scenario **Other issuer** instead, with Issuer `https://token.actions.githubusercontent.com`, Subject identifier the prefix plus `:ref:refs/heads/main` (for example `repo:flowscripter@40216570/io-plugin-filesystem-native@1410433076:ref:refs/heads/main`), and Name the repo name.

   The audience is `api://AzureADTokenExchange` in both cases. Add one for each repo that should be signed. An app registration allows 20.
9. **Grant the signing role.** On the signing account (or just the certificate profile) > Access control (IAM) > Add role assignment > `Artifact Signing Certificate Profile Signer` > User, group, or service principal > select the app registration from step 7.

## GitHub Variables

10. In GitHub: flowscripter org > Settings > Secrets and variables > Actions > **Variables** tab > New organization variable. Add each of these, with Repository access set to **Selected repositories** and the repos from step 8 selected:

| Variable | Value |
| --- | --- |
| `AZURE_TENANT_ID` | Directory (tenant) ID from step 7 |
| `AZURE_CLIENT_ID` | Application (client) ID from step 7 |
| `AZURE_SIGNING_ENDPOINT` | Account URI from step 3, for example `https://weu.codesigning.azure.net/` |
| `AZURE_SIGNING_ACCOUNT` | Signing account name from step 3 |
| `AZURE_SIGNING_CERTIFICATE_PROFILE` | Certificate profile name from step 6 |

No secrets are needed, and no subscription ID: the service principal's only role is the signer role from step 9, which is scoped below the subscription, so `azure/login` runs with `allow-no-subscriptions: true` and the signing action only needs a token for the signing endpoint. An `AZURE_SUBSCRIPTION_ID` variable left over from earlier setup is unused and can be deleted. Selecting a repo in the variables' repository access opts it in to signing. A selected repo without a federated credential (step 8) fails at the Azure login step instead of releasing unsigned, so add both together.

## Caller Workflows

A reusable workflow reads the `vars` context of the calling repo, and every `release-bun-executable.yml` and `release-bun-rust-library.yml` caller already grants `id-token: write`, which the OIDC login needs.

## Verifying

After the next release, download a Windows zip, extract it and in PowerShell run:

```powershell
Get-AuthenticodeSignature .\example-cli.exe | Format-List Status, SignerCertificate
.\example-cli.exe --version
```

`Status` should be `Valid` and the signer your validated identity. Running it confirms the signed executable still loads its embedded Bun payload.

For a Rust library, download the `.x64.dll` or `.arm64.dll` from the release and run the same `Get-AuthenticodeSignature` check on it.

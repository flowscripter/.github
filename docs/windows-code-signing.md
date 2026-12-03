# Windows Code Signing

`release-bun-executable.yml` signs the Windows x64 and arm64 executables with [Azure Artifact Signing](https://learn.microsoft.com/azure/artifact-signing/) (formerly Trusted Signing) before zipping them. Unsigned executables are blocked by Windows Smart App Control ("An Application Control policy has blocked this file") until they gain cloud reputation, which a new release never has.

## How It Works

- Each Windows release job logs in to Azure with `azure/login` using GitHub OIDC (no client secret), then signs `<executable-name>.exe` with `azure/artifact-signing-action`, timestamped by `http://timestamp.acs.microsoft.com`.
- `azure/artifact-signing-action` does not run on Windows ARM runners. The arm64 executable is compiled on `windows-11-arm` (`build-windows-arm64`), uploaded as a workflow artifact, and signed, zipped and released on `windows-latest` (`release-windows-arm64`).
- All settings are GitHub Actions variables, not secrets. When `AZURE_CLIENT_ID` or `AZURE_SIGNING_ACCOUNT` is not set for the calling repo, the signing steps are skipped, a notice is written to the run, and the executable is released unsigned. Repos without access to the variables keep releasing as before.

## One-Time Azure Setup

1. **Azure account and subscription.** Sign in at <https://portal.azure.com> and create a pay-as-you-go subscription if you don't have one. Artifact Signing Basic costs about USD 10 per month.
2. **Register the resource provider.** Subscriptions > your subscription > Resource providers > `Microsoft.CodeSigning` > Register.
3. **Create the Artifact Signing account.** Search "Artifact Signing Accounts" > Create. Pick the subscription, a new resource group (for example `flowscripter-signing`), a name (for example `flowscripter`), a region and the Basic SKU. When it is created, copy the **Account URI** from its Overview page (for example `https://weu.codesigning.azure.net/`). This is the endpoint.
4. **Give yourself the verifier role.** On the signing account > Access control (IAM) > Add role assignment > `Artifact Signing Identity Verifier` > assign it to your own user. Identity validation needs it.
5. **Validate your identity.** On the signing account > Identity validations > New. Choose **Public** trust, then **Individual** (developer) or **Organization**. Individual validation is not offered in every country; the portal shows whether it is available to you. Microsoft verifies the details (and for individuals, a government ID through a verification partner). This can take from hours to several days. Wait for status **Completed**.
6. **Create the certificate profile.** On the signing account > Certificate profiles > Create > **Public Trust**. Name it (for example `flowscripter-public`), select the completed identity validation and create it. The publisher name shown on signed files comes from the validated identity.

## App Registration and OIDC

7. **Create the app registration.** Microsoft Entra ID > App registrations > New registration, name it (for example `flowscripter-github-signing`), single tenant, no redirect URI. From its Overview copy the **Application (client) ID** and **Directory (tenant) ID**. Do not create a client secret.
8. **Add a federated credential for each executable repo.** On the app registration > Certificates & secrets > Federated credentials > Add credential > scenario **GitHub Actions deploying Azure resources**:
   - Organization: `flowscripter`
   - Repository: the repo, for example `example-cli`
   - Entity type: **Branch**, branch `main`
   - Name: the repo name

   This gives the subject `repo:flowscripter/<repo>:ref:refs/heads/main` and audience `api://AzureADTokenExchange`. A reusable workflow gets the caller's token, so the subject names the calling repo, not `.github`. Add one for each repo that should be signed: `example-cli`, `cli`, `flowscripter-io-cli`, `mpeg-sdl-tool`, `example-host-application` and `template-bun-executable` (an app registration allows 20).
9. **Grant the signing role.** On the signing account (or just the certificate profile) > Access control (IAM) > Add role assignment > `Artifact Signing Certificate Profile Signer` > User, group, or service principal > select the app registration from step 7.

## GitHub Variables

10. In GitHub: flowscripter org > Settings > Secrets and variables > Actions > **Variables** tab > New organization variable. Add each of these, with Repository access set to **Selected repositories** and the executable repos from step 8 selected:

| Variable | Value |
| --- | --- |
| `AZURE_TENANT_ID` | Directory (tenant) ID from step 7 |
| `AZURE_CLIENT_ID` | Application (client) ID from step 7 |
| `AZURE_SUBSCRIPTION_ID` | Subscription ID that holds the signing account |
| `AZURE_SIGNING_ENDPOINT` | Account URI from step 3, for example `https://weu.codesigning.azure.net/` |
| `AZURE_SIGNING_ACCOUNT` | Signing account name from step 3 |
| `AZURE_SIGNING_CERTIFICATE_PROFILE` | Certificate profile name from step 6 |

No secrets are needed. Selecting a repo in the variables' repository access opts it in to signing. A selected repo without a federated credential (step 8) fails at the Azure login step instead of releasing unsigned, so add both together.

## Caller Workflows

Nothing changes in the callers. A reusable workflow reads the `vars` context of the calling repo, and every executable repo's `release-bun-executable.yml` caller already grants `id-token: write`, which the OIDC login needs. Callers keep `secrets: inherit` for `PUSH_TO_MAIN_TOKEN` and `WINGET_TOKEN`; signing uses no secrets. The old `WINDOWS_CODESIGN_CERTIFICATE_*` secrets are not used and can be deleted.

## Verifying

After the next release, download a Windows zip, extract it and in PowerShell run:

```powershell
Get-AuthenticodeSignature .\example-cli.exe | Format-List Status, SignerCertificate
.\example-cli.exe --version
```

`Status` should be `Valid` and the signer your validated identity. Running it confirms the signed executable still loads its embedded Bun payload. In the release run, the `Sign Windows` steps run instead of `Skip signing`.

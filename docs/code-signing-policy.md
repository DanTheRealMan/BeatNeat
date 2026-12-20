# Code signing policy

This draft explains how to check a BeatNeat download and how the project proposes to approve
Windows signatures. For the build steps, see [Building setup files on GitHub](testing-ci-release.md#building-setup-files-on-github).

> [!IMPORTANT]
> Windows setup files are **unsigned**. BeatNeat has no SignPath approval or certificate.
> Windows may show **Unknown publisher**. Stop if you cannot verify the download.

## Check a download

1. Start at the [BeatNeat releases page](https://github.com/DanTheRealMan/BeatNeat/releases).
   Check the version and file name. A build from the Actions tab is a test candidate.
2. In PowerShell, open the download folder. Replace `X.Y.Z` with the version you downloaded.
   Run these checks before opening the file.

   ```powershell
   $file = '.\beatneat-X.Y.Z-setup.exe'
   Get-FileHash -LiteralPath $file -Algorithm SHA256
   Get-AuthenticodeSignature -LiteralPath $file | Format-List Status, SignerCertificate
   ```

3. Compare all 64 characters of the hash with the SHA-256 for that file on the release page.
   A match checks the bytes. It cannot identify a publisher. An unsigned file normally shows
   `NotSigned`. If the release says a file is signed, require `Valid` and the publisher named
   on that release. Stop on any discrepancy and [report it privately](../SECURITY.md).

## Proposed signing process

The project plans to use [SignPath Foundation](https://signpath.org/terms). One maintainer,
DanTheRealMan, holds all three roles, reviews every pull request from others and approves
each signing request by hand. This policy requires two-factor authentication on both GitHub
and SignPath.

| Role | GitHub name | Responsibility |
|---|---|---|
| Authors | DanTheRealMan | Maintain the source, packaging scripts and workflows. |
| Reviewers | DanTheRealMan | Review proposed changes, including changes to build inputs. |
| Approvers | DanTheRealMan | Check the commit, build, tests and file list before approving a signature. |

1. Build from reviewed source in the [BeatNeat repository](https://github.com/DanTheRealMan/BeatNeat).
   Require a verifiable GitHub build for the exact commit. Reject files supplied separately.
2. Limit signing to `BeatNeat Desktop.exe`, `beatneat.exe` and the Windows setup program.
   Enforce the product name **BeatNeat** and the same product version for all three in
   SignPath. Sign the launchers before packaging them. Leave upstream programs and libraries
   under their own publishers. The source archive gets a checksum and build evidence.
3. Check signatures, regenerate checksums and provenance for the final bytes, and verify the
   repository build attestations. Test the exact installer in a clean Windows guest before
   publication. Investigate any report of misuse with the Foundation.

Only after approval, include this credit with the policy and link **Code signing policy**
from the project home page, download pages and release notes.

> Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

## Privacy

The build uses repository files. It needs no music library, account details from the app or
personal settings. [GitHub's privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement)
covers downloads and GitHub services. [SignPath's privacy policy](https://signpath.io/privacy-policy)
applies to use of its signing service.

The [BeatNeat privacy policy](privacy.md) lists what stays on your computer and what each
online feature can send. Before enabling a service, check its own privacy policy, including
[AcoustID](https://acoustid.org/privacy), [MusicBrainz](https://metabrainz.org/privacy)
and [AudD](https://audd.io/privacy/), and review any AI provider you choose.

## See also

- [Release checks](testing-ci-release.md#release-process)
- [Third-party notices](../THIRD_PARTY_NOTICES.md)
- [Microsoft's guide to checking a Windows signature](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/get-authenticodesignature)

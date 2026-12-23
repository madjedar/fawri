# Code Signing Policy

This project (**Fawri**) is open-source software licensed under the [MIT License](./LICENSE).

## SignPath Foundation Code Signing

Free code signing is provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/) (upon approval).

### Team Roles & Permissions
- **Committers & Reviewers:** [madjedar](https://github.com/madjedar)
- **Approvers (release signing):** [madjedar](https://github.com/madjedar)

### Build & Integrity Guarantees
- All signed Windows binaries (`Fawri.exe`, `Fawri-Setup-v*.exe`) are built strictly from this public repository using GitHub Actions (`.github/workflows/windows-build.yml`).
- No private API keys, credentials, or `.env` files are bundled in any release artifact.
- Checksums (`SHA-256`) are published on each [GitHub Release](https://github.com/madjedar/fawri/releases).

## Privacy Policy
- Fawri executes file, document, and desktop automation tools locally on the user's Windows PC.
- Natural-language prompts (and optional voice clips or screenshots when requested by the user) are transmitted over HTTPS to process the user's command.
- No telemetry, adware, or potentially unwanted programs (PUPs) are included.

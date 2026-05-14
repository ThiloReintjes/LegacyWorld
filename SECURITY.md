# Security Policy

## Supported Versions

Security reports should target the current `main` branch unless a maintained release branch is documented.

## Reporting a Vulnerability

Please report vulnerabilities privately before public disclosure. You can either:

- email `thilo.reintjes+legacyworld@gmail.com`, or
- open a private advisory via GitHub's [Security Advisories](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability) on this repository.

Please include:

- affected component and version or commit,
- reproduction steps,
- expected and actual impact,
- any suggested mitigation.

## BenchSvc Exposure

`BenchSvc` is a VM control service for benchmark automation. It can execute commands and inspect files inside the configured benchmark environment. Treat it as privileged infrastructure and run it only inside isolated benchmark VMs or trusted local networks.

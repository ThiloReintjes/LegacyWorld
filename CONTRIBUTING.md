# Contributing

Contributions should keep the public benchmark self-contained and reproducible.

Before submitting changes:

- run `make test`,
- avoid committing generated outputs, VM images, local credentials, notebooks, benchmark results, or proprietary artifacts,
- document any task that depends on non-public software or demo credentials,
- keep `BenchSvc` network exposure explicit and conservative.

Generated files such as `TASKS.generated.md` are useful for local review but should not be committed unless maintainers explicitly request them.

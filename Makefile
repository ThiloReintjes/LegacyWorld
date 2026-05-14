.PHONY: test benchsvc-publish task-catalog clean

PYTHON ?= uv run python
DOTNET ?= dotnet
BENCHSVC_RUNTIME ?= win-x64
BENCHSVC_OUTPUT ?= dist/BenchSvc

test:
	$(PYTHON) -m unittest discover -s tests

benchsvc-publish:
	$(DOTNET) publish BenchSvc/BenchSvc.csproj -c Release -r $(BENCHSVC_RUNTIME) /p:PublishSingleFile=true -o $(BENCHSVC_OUTPUT)

task-catalog:
	$(PYTHON) scripts/generate_tasks_markdown.py --output TASKS.generated.md

clean:
	rm -rf .pytest_cache .ruff_cache bench_results dist
	find . -type d -name __pycache__ -prune -exec rm -rf {} +

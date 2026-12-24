.PHONY: help doctor demo credentials test lint lifecycle mutants bench verify screenshots package logs stop clean

help: ## Show the available commands
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

doctor: ## Check prerequisites and generate local settings
demo: ## Build and start the seeded demo, print its URL
credentials: ## Show the demo logins
test: ## Run the automated tests in a fresh database
lint: ## Run the static checks
lifecycle: ## Check install, repeated seeding, restart and module update
mutants: ## Remove safeguards one by one and check that the tests notice
bench: ## Measure the balance query on synthetic volume
verify: ## Run lint, test and lifecycle
screenshots: ## Take the pictures of the documentation in a disposable stack
package: ## Build the source ZIP in dist/ from the last commit
logs: ## Show the demo server log
stop: ## Stop the demo, keep its data
clean: ## Delete this project's containers, volumes and images (asks first)

doctor demo credentials test lint lifecycle mutants bench verify screenshots package logs stop clean:
	@bash scripts/dockclaim $@

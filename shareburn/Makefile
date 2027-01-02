# Deployment with https://github.com/EnigmaCurry/d.rymcg.tech
# For tests and local use, which need only Docker, see README.md.
# Path to your d.rymcg.tech checkout (override with: make ROOT_DIR=... <target>)
ROOT_DIR ?= ${HOME}/git/vendor/enigmacurry/d.rymcg.tech
include ${ROOT_DIR}/_scripts/Makefile.projects
include ${ROOT_DIR}/_scripts/Makefile.instance

## The image is built from this checkout; record which commit it came from.
export SHAREBURN_REVISION := $(shell git describe --always --dirty 2>/dev/null || echo unknown)

.PHONY: config-hook
config-hook:
	@${BIN}/reconfigure_ask ${ENV_FILE} SHAREBURN_TRAEFIK_HOST "Enter the shareburn domain name" shareburn${INSTANCE_URL_SUFFIX}.${ROOT_DOMAIN}
	@${BIN}/reconfigure ${ENV_FILE} SHAREBURN_INSTANCE=$${instance:-default}
	@make --no-print-directory derived-config instance=${INSTANCE}

.PHONY: derived-config # Set the base URL and create the encryption key
derived-config:
	@host="$$(${BIN}/dotenv -f ${ENV_FILE} get SHAREBURN_TRAEFIK_HOST)"; port="${PUBLIC_HTTPS_PORT}"; \
	case "$${port}" in ""|443) ;; *) host="$${host}:$${port}" ;; esac; \
	${BIN}/reconfigure ${ENV_FILE} SHAREBURN_BASE_URL="https://$${host}"
	@if [ -z "$$(${BIN}/dotenv -f ${ENV_FILE} get SHAREBURN_ENCRYPTION_KEY)" ]; then \
		${BIN}/reconfigure ${ENV_FILE} SHAREBURN_ENCRYPTION_KEY="$$(openssl rand -hex 32)" > /dev/null && echo "Created SHAREBURN_ENCRYPTION_KEY"; \
	else echo "Keeping the existing SHAREBURN_ENCRYPTION_KEY"; fi

.PHONY: override-hook
override-hook:
	@${BIN}/docker_compose_override ${ENV_FILE} project=:shareburn instance=@SHAREBURN_INSTANCE traefik_host=@SHAREBURN_TRAEFIK_HOST traefik_entrypoint=SHAREBURN_TRAEFIK_ENTRYPOINT ip_sourcerange=@SHAREBURN_IP_SOURCERANGE homepage_labels_enable=SHAREBURN_HOMEPAGE_LABELS_ENABLE homepage_group=SHAREBURN_HOMEPAGE_GROUP homepage_name=SHAREBURN_HOMEPAGE_NAME homepage_icon=SHAREBURN_HOMEPAGE_ICON homepage_description=SHAREBURN_HOMEPAGE_DESCRIPTION homepage_show_stats=SHAREBURN_HOMEPAGE_SHOW_STATS

.PHONY: check-deploy-branch # Refuse the wrong branch or a dirty tree when the instance sets SHAREBURN_DEPLOY_BRANCH
check-deploy-branch:
	@branch="$$(${BIN}/dotenv -f ${ENV_FILE} get SHAREBURN_DEPLOY_BRANCH 2>/dev/null || true)"; \
	if [ -n "$${branch}" ]; then \
	  current="$$(git rev-parse --abbrev-ref HEAD)"; \
	  if [ "$${current}" != "$${branch}" ]; then \
	    echo "Refusing to deploy: instance '${INSTANCE}' deploys only from branch '$${branch}', but '$${current}' is checked out."; exit 1; \
	  fi; \
	  if [ -n "$$(git status --porcelain -- .)" ]; then \
	    echo "Refusing to deploy: instance '${INSTANCE}' needs a clean working tree on '$${branch}'. Commit or stash first."; exit 1; \
	  fi; \
	fi
	@echo "Deploying Shareburn $${SHAREBURN_REVISION} to instance '${INSTANCE}'"

.PHONY: install-hook-pre
install-hook-pre: check-deploy-branch
	@make --no-print-directory derived-config instance=${INSTANCE}
## d.rymcg.tech can start services with --no-build, so always build here: the first
## install needs an image, and later installs need the new code.
	@make --no-print-directory build instance=${INSTANCE}

.PHONY: install-hook
install-hook:
	@echo

.PHONY: shell
shell:
	@echo "The Shareburn image contains only the program, so there is no shell. Try: make logs"

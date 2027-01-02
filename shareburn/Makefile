# Deployment with https://github.com/EnigmaCurry/d.rymcg.tech
# For tests and local use, which need only Docker, see README.md.
ROOT_DIR = ${HOME}/git/vendor/enigmacurry/d.rymcg.tech
include ${ROOT_DIR}/_scripts/Makefile.projects
include ${ROOT_DIR}/_scripts/Makefile.instance

.PHONY: config-hook
config-hook:
	@${BIN}/reconfigure_ask ${ENV_FILE} SHAREBURN_TRAEFIK_HOST "Enter the shareburn domain name" shareburn${INSTANCE_URL_SUFFIX}.${ROOT_DOMAIN}
	@${BIN}/reconfigure ${ENV_FILE} SHAREBURN_INSTANCE=$${instance:-default}
	@make --no-print-directory derived-config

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
	@${BIN}/docker_compose_override ${ENV_FILE} project=:shareburn instance=@SHAREBURN_INSTANCE traefik_host=@SHAREBURN_TRAEFIK_HOST traefik_entrypoint=SHAREBURN_TRAEFIK_ENTRYPOINT ip_sourcerange=@SHAREBURN_IP_SOURCERANGE

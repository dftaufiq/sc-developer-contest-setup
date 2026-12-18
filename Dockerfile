# CrunchCo Supply Chain Tools — self-contained SCO image for the
# InterSystems Developer Cloud online demo (and local `docker build`).
# Developer Cloud deploys straight from this GitHub repo and requires a
# Dockerfile in the repo root that builds a self-contained IRIS image:
# dataset loaded, Embedded Python + %CSP.REST wired, all at build time.
ARG SCO_IMAGE=containers.intersystems.com/intersystems/supplychainorchestrator-community:2026.1-1.7.3
FROM ${SCO_IMAGE}

COPY --chown=irisowner:irisowner . /home/irisowner/app
WORKDIR /home/irisowner/app

RUN sed -i 's/\r$//' crunchco/cloud-install.sh \
 && chmod +x crunchco/cloud-install.sh \
 && bash crunchco/cloud-install.sh

PY := .venv/bin/python
RUFF := .venv/bin/ruff
SRC := lpcore lp lpdeck lpstudio lpdiscover main.py dev_spin.py gen_release_icon.py gen_pwa_icons.py tests

.PHONY: help check lint test test-kiosk test-deck test-studio fix run deck shot shot-kiosk gammaray studio studio-shot prerender video release-assets pack-previews icons package test-discover discover discover-scan discover-fetch discover-install discover-build discover-deploy discover-ship discover-template discover-status discover-logs discover-undeploy

check: lint test          ## lint + tests (run before pushing)

lint:                     ## ruff (rules + rationale live in ruff.toml)
	$(RUFF) check $(SRC)

# One target per app, so a slow or broken lp-deck test never holds up the
# kiosk. tests/conftest.py tags each test file by what it imports; the kiosk
# group is lp plus the shared lpcore. Test scratch files go to .test-tmp/.
test: test-kiosk test-deck test-studio test-discover  ## run every app's tests (headless)

test-kiosk:               ## tests for the kiosk (lp) and shared lpcore
	$(PY) -m pytest tests/ -q -m "not deck and not studio and not discover"

test-deck:                ## tests for lp-deck
	$(PY) -m pytest tests/ -q -m deck

test-studio:              ## tests for lp-studio
	$(PY) -m pytest tests/ -q -m studio

test-discover:            ## tests for lp-discover
	$(PY) -m pytest tests/ -q -m discover

fix:                      ## auto-fix what ruff can
	$(RUFF) check --fix $(SRC)

run:                      ## launch the app
	$(PY) main.py

deck:                     ## launch lp-deck (the desktop QML player)
	$(PY) -m lpdeck

studio:                   ## launch lp-studio (the vinyl-style authoring tool)
	$(PY) -m lpstudio

# lp-discover reads ~/.config/lp-discover/config.yml (or CONFIG=path).
DISCOVER := $(PY) -m lpdiscover $(if $(CONFIG),--config $(CONFIG),)

discover:                 ## lp-discover API + web UI in one process, for development (CONFIG=...)
	$(DISCOVER) serve --web $(ARGS)

discover-scan:            ## index the library for lp-discover now (ARGS=--full to reread every file)
	$(DISCOVER) scan $(ARGS)

discover-fetch:           ## fetch missing MusicBrainz credits for lp-discover, with progress
	$(DISCOVER) fetch

discover-install:         ## install the lp-discover API as a systemd user service (on the music machine)
	deploy/discover/install-service.sh

# Cluster targets read deploy/discover/local.env (see local.env.example).
DISCOVER_K8S := $(PY) deploy/discover/deploy.py

discover-build:           ## build and push the lp-discover web image
	$(DISCOVER_K8S) build

discover-deploy:          ## helm upgrade lp-discover to the last built image
	$(DISCOVER_K8S) deploy

discover-ship:            ## build the lp-discover web image, then deploy it
	$(DISCOVER_K8S) ship

discover-template:        ## render lp-discover's Helm chart as deploy would
	$(DISCOVER_K8S) template

discover-status:          ## lp-discover pods, service and ingress
	$(DISCOVER_K8S) status

discover-logs:            ## lp-discover web logs (ARGS=-f to follow)
	$(DISCOVER_K8S) logs $(ARGS)

discover-undeploy:        ## remove the lp-discover release
	$(DISCOVER_K8S) undeploy

studio-shot:              ## headless screenshot of lp-studio → /tmp/lpstudio.png (ARGS=...)
	$(PY) -m lpstudio.shot /tmp/lpstudio.png $(ARGS)

shot:                     ## headless screenshot of lp-deck → /tmp/lpdeck.png (ARGS=...)
	$(PY) -m lpdeck.shot /tmp/lpdeck.png --play $(ARGS)
	@echo "wrote /tmp/lpdeck.png"

prerender:                ## render missing vinyl style images (ONLY=name, FORCE=1 for all)
	$(PY) -m lpcore.vinyl.prerender $(foreach n,$(ONLY),--only $(n)) $(if $(FORCE),--force,)

pack-previews:            ## redraw the strip the web UI shows for each vinyl pack → static/packs/
	$(PY) -m lpcore.vinyl.prerender --previews static/packs

shot-kiosk:               ## headless screenshot of the lp kiosk → /tmp/lp.png (ARGS=...)
	$(PY) -m lp.shot /tmp/lp.png $(ARGS)
	@echo "wrote /tmp/lp.png"

video:                    ## render an album as the kiosk plays it: ALBUM="/music/Artist/Album" OUT=x.mp4 (ARGS=...)
	$(PY) -m lp.video "$(ALBUM)" $(OUT) $(ARGS)

release-assets:           ## build what the Release workflow ships, into dist/ (TAG=name)
	$(PY) -m lp.release --tag $(TAG) --out dist

package:                  ## Arch packages lp-core, lp-vinyl-*, lp-deck, lp-studio (ARGS=--bump-rel / --repo DIR)
	pkg/arch/release $(ARGS)

icons:                    ## regenerate the PWA icons from the release disc art → static/icons/
	$(PY) gen_pwa_icons.py

gammaray:                 ## inspect a running lp-deck live (needs gammaray installed)
	gammaray $(PY) -m lpdeck

help:                     ## list these targets
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-10s %s\n", $$1, $$2}'

# lp-discover web UI: nginx (running as an unprivileged user) with the static
# files baked in. Built by `make discover-build` with lpdiscover/web as the
# context. The site config comes from the chart (a ConfigMap), not the image.
FROM nginxinc/nginx-unprivileged:1.29-alpine
COPY . /usr/share/nginx/html
EXPOSE 8080

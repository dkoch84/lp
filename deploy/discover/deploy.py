"""lp-discover web UI on Kubernetes: the `make discover-*` cluster targets.

Settings come from deploy/discover/local.env (see local.env.example).

  build      build the nginx image with lpdiscover/web baked in and push it;
             the tag (date, commit, -dirty for uncommitted work) is kept in
             deploy/discover/.image-tag
  deploy     helm upgrade --install the chart with the last built image
  ship       build, then deploy
  template   render the chart as deploy would, without touching the cluster
  status     pods, service and ingress
  logs       nginx logs (extra arguments go to kubectl logs, e.g. -f)
  undeploy   remove the release
"""
import datetime
import os
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
WEB = os.path.join(REPO, "lpdiscover", "web")
CHART = os.path.join(HERE, "helm", "lp-discover")
TAG_FILE = os.path.join(HERE, ".image-tag")
RELEASE = "lp-discover"
NEEDED = ("NAMESPACE", "HOST", "LP_DISCOVER_API", "KUBE_CONTEXT", "IMAGE_PUSH", "IMAGE_PULL")


def load_env():
    path = os.path.join(HERE, "local.env")
    if not os.path.isfile(path):
        sys.exit(f"no {path}: copy local.env.example and fill it in")
    env = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip().strip('"').strip("'")
    missing = [k for k in NEEDED if not env.get(k)]
    if missing:
        sys.exit(f"{path}: missing {', '.join(missing)}")
    return env


def run(*args, check=True):
    print("+", " ".join(args), flush=True)
    code = subprocess.run(args).returncode
    if check and code:
        sys.exit(f"{args[0]} failed ({code})")
    return code


def git(*args):
    r = subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def new_tag():
    tag = datetime.datetime.now().strftime("%Y%m%d.%H%M%S") + "-" + (git("rev-parse", "--short", "HEAD") or "nogit")
    if git("status", "--porcelain", "--", "lpdiscover/web", "deploy/discover"):
        tag += "-dirty"
    return tag


def check_registry(image):
    host = image.split("/", 1)[0]
    try:
        urllib.request.urlopen(f"http://{host}/v2/", timeout=5).read()
    except Exception as e:  # any failure means the registry is unreachable
        sys.exit(f"registry {host} is not reachable: {e}")


def build(env):
    check_registry(env["IMAGE_PUSH"])
    tag = new_tag()
    image = f"{env['IMAGE_PUSH']}:{tag}"
    run("timeout", "--foreground", "10m", "docker", "build",
        "-f", os.path.join(HERE, "Dockerfile"), "-t", image, WEB)
    run("docker", "push", image)
    with open(TAG_FILE, "w") as f:
        f.write(tag + "\n")
    print(f"built and pushed {image}")


def helm_values(env):
    if not os.path.isfile(TAG_FILE):
        sys.exit("no image built yet: run `make discover-build`")
    with open(TAG_FILE) as f:
        tag = f.read().strip()
    return tag, [
        "--namespace", env["NAMESPACE"],
        "--set-string", f"image.repository={env['IMAGE_PULL']}",
        "--set-string", f"image.tag={tag}",
        "--set-string", f"api={env['LP_DISCOVER_API']}",
        "--set-string", f"ingress.host={env['HOST']}",
        "--set-string", f"ingress.tlsSecret={env.get('TLS_SECRET', '')}",
    ]


def deploy(env):
    tag, values = helm_values(env)
    run("helm", "upgrade", "--install", RELEASE, CHART, *values, "--create-namespace",
        "--kube-context", env["KUBE_CONTEXT"])
    kubectl(env, "rollout", "status", f"deployment/{RELEASE}", "--timeout=120s")
    print(f"deployed lp-discover-web:{tag}: https://{env['HOST']}/")


def kubectl(env, *args, check=True):
    return run("kubectl", "--context", env["KUBE_CONTEXT"], "-n", env["NAMESPACE"], *args, check=check)


def main():
    cmd, extra = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("help", [])
    if cmd not in ("build", "deploy", "ship", "template", "status", "logs", "undeploy"):
        print(__doc__)
        sys.exit(0 if cmd in ("help", "-h", "--help") else 2)
    env = load_env()
    if cmd in ("build", "ship"):
        build(env)
    if cmd in ("deploy", "ship"):
        deploy(env)
    elif cmd == "template":
        run("helm", "template", RELEASE, CHART, *helm_values(env)[1])
    elif cmd == "status":
        if kubectl(env, "get", "pods,svc,ingress", "-l", "app.kubernetes.io/name=lp-discover",
                   check=False):
            print("not deployed")
    elif cmd == "logs":
        kubectl(env, "logs", f"deployment/{RELEASE}", "--tail=200", *extra)
    elif cmd == "undeploy":
        run("helm", "uninstall", RELEASE, "-n", env["NAMESPACE"], "--kube-context", env["KUBE_CONTEXT"])


if __name__ == "__main__":
    main()

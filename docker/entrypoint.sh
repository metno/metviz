#!/bin/bash
LOG_LEVEL=${LOG_LEVEL:-debug}

# Serve the Panel apps under a path prefix when mounted behind a proxy
# (PANEL_PREFIX=/panel in production). Unset in dev -> served at the root.
PREFIX_ARG=""
if [ -n "${PANEL_PREFIX}" ]; then
  PREFIX_ARG="--prefix ${PANEL_PREFIX}"
fi

# Hot reload is opt-in, and must stay off in production.
#
# The apps are served straight out of a git checkout, so --autoreload makes
# Panel watch that tree: a pull or a branch switch reloads the apps mid-flight,
# possibly on half-updated files, with no deploy step. Set PANEL_AUTORELOAD=1
# in dev, where that is the point.
AUTORELOAD_ARG=""
case "${PANEL_AUTORELOAD}" in
  1|true|TRUE|yes|YES) AUTORELOAD_ARG="--autoreload" ;;
esac

# WebSocket origin allow-list. PANEL_ALLOW_ORIGIN may hold several space-
# separated hosts; each becomes its own --allow-websocket-origin flag. Default
# '*' allows any origin (dev/VPN). In production pin to the public host(s), e.g.:
#   PANEL_ALLOW_ORIGIN="metviz.metsis-dev.k8s.met.no 192.168.12.115"
ORIGIN_ARGS=""
set -f  # disable globbing so a bare '*' is passed literally, not expanded to files
for _o in ${PANEL_ALLOW_ORIGIN:-*}; do
  ORIGIN_ARGS="${ORIGIN_ARGS} --allow-websocket-origin=${_o}"
done
set +f

# Serve Panel's bundled assets ourselves instead of from cdn.holoviz.org.
#
# panel/theme/base.py builds theme CSS URLs from CDN_DIST unconditionally, so
# those stay on the CDN even though use_cdn() is already False here. CDN_DIST
# derives from PANEL_CDN_ROOT, so pointing that at a path we serve brings them
# in-house. The layout CDN_DIST expects is <root>/<JS_VERSION>/dist/.
#
# Taken from the installed panel package rather than vendored, so it can never
# drift from the running version. Hard-linked where the filesystem allows, so
# it costs no extra space and is near-instant.
#
# PANEL_CDN_ROOT must be absolute: when the app is embedded, a root-relative
# URL would resolve against the embedding site's origin. So an unset or empty
# PUBLIC_HOST yields "https:///..." — rejected here rather than shipped, since
# a broken stylesheet URL is worse than using the public CDN.
PANEL_CDN_DIR=${PANEL_CDN_DIR:-/opt/panel-cdn}
case "${PANEL_CDN_ROOT}" in
  *://[!/]*) : ;;                       # has a host, good
  "") : ;;                              # not configured, nothing to check
  *) echo "panel-cdn: PANEL_CDN_ROOT='${PANEL_CDN_ROOT}' has no host; ignoring it" >&2
     unset PANEL_CDN_ROOT ;;
esac
_panel_dist=$(python -c 'import os, panel; print(os.path.join(os.path.dirname(panel.__file__), "dist"))' 2>/dev/null)
_js_version=$(python -c 'from panel.io.resources import JS_VERSION; print(JS_VERSION)' 2>/dev/null)
CDN_STATIC_ARG=""
if [ -n "${_js_version}" ] && [ -d "${_panel_dist}" ]; then
  if [ ! -e "${PANEL_CDN_DIR}/${_js_version}/dist" ]; then
    mkdir -p "${PANEL_CDN_DIR}/${_js_version}"
    # Symlink first: the package dist is ~107MB and lives on a read-only
    # overlay layer, so hard links fall back to a full copy on every start.
    ln -s "${_panel_dist}" "${PANEL_CDN_DIR}/${_js_version}/dist" 2>/dev/null \
      || cp -al "${_panel_dist}" "${PANEL_CDN_DIR}/${_js_version}/dist" 2>/dev/null \
      || cp -a "${_panel_dist}" "${PANEL_CDN_DIR}/${_js_version}/dist"
  fi
  CDN_STATIC_ARG="panel-cdn=${PANEL_CDN_DIR}"
  echo "panel-cdn: serving panel ${_js_version} assets from ${PANEL_CDN_DIR}"
else
  # Without the mirror, leave PANEL_CDN_ROOT unset so Panel falls back to its
  # public CDN; a missing local copy must not blank out the stylesheets.
  unset PANEL_CDN_ROOT
  echo "panel-cdn: panel dist not found; falling back to the public CDN" >&2
fi

# cryo colorscheme
## light #beb9d7   
## dark #464769 

# --basic-auth /credentials.json
# /mapdap /mapdap="Trajectory Loader"
# /map="Trajectory widget"
# /trajectory
# /tspt
# /OGC_client /seaice/daily /seaice/monthly /seaicemod/monthlymod /anymap
# Session cookie secret (audit finding F7). It used to be the literal
# "my_super_safe_cookie_secret", committed to a public repository -- low impact
# while no Panel auth is configured, but it is what any future Panel auth or
# signed-cookie feature would rest on, and anyone could read it.
#
# No insecure default: in production an unset value is a hard stop, not a
# fallback. A fallback here is the same bug with a different string in it, and
# it would be invisible -- Panel starts, pages render, and the secret is
# whatever the fallback says. Generate one with
#   python3 -c "import secrets; print(secrets.token_hex(32))"
# and put it in .env as PANEL_COOKIE_SECRET.
#
# NOT passed as --cookie-secret: PANEL_COOKIE_SECRET is the environment
# variable Panel's own serve command reads for this option, and Bokeh refuses
# to start when a value arrives both ways -- "Supply cookie secret either
# using environment variable or via explicit argument, not both". That took
# the Panel apps to 502 in a crash loop when this landed, which is how we
# know. Passing it only in the environment is better anyway: a secret on a
# command line is readable in `ps` by every process on the host. So the flag
# is absent on purpose, and the variable below is what carries the value.
#
# Dev is allowed to be careless on purpose: PANEL_AUTORELOAD is only ever set
# in docker-compose.yml, so it is the one signal here that says "not
# production" without needing a second variable to be kept in step.
if [ -z "${PANEL_COOKIE_SECRET}" ]; then
  case "${PANEL_AUTORELOAD}" in
    1|true|TRUE|yes|YES)
      PANEL_COOKIE_SECRET="dev-only-insecure-cookie-secret"
      echo "cookie-secret: PANEL_COOKIE_SECRET unset; using the dev value (PANEL_AUTORELOAD is on)" >&2
      ;;
    *)
      echo "FATAL: PANEL_COOKIE_SECRET is unset." >&2
      echo "  Set it in .env. Generate one with:" >&2
      echo "    python3 -c \"import secrets; print(secrets.token_hex(32))\"" >&2
      echo "  Refusing to start rather than fall back to a known secret (audit F7)." >&2
      exit 1
      ;;
  esac
fi

# Behind a TLS-terminating proxy: --use-xheaders makes Bokeh honor
# X-Forwarded-Proto/Host (so it emits wss:// + the public host). The allowed
# WebSocket origin defaults to '*' (dev/VPN); in production set
# PANEL_ALLOW_ORIGIN to the public host, e.g. metviz.metsis-dev.k8s.met.no.
panel serve ${PREFIX_ARG} --use-xheaders ${AUTORELOAD_ARG} --port ${PORT} --address 0.0.0.0 --log-level ${LOG_LEVEL} --index /assets/custom_index.html --static-dirs assets=/assets ${CDN_STATIC_ARG} ${ORIGIN_ARGS}  /TSP /TRJ /Catalog /OGC_client --index-titles /TSP="NC-Visualization Tool" /TRJ="Trajectory" /Catalog="Search Catalog" /OGC_client="OGC Client"
# /OGC_client="OGC Client" /daily="Sea Ice Daily" /monthly="Sea Ice Monthly" /monthlymod="Sea Ice Model" /anymap="Anymap"

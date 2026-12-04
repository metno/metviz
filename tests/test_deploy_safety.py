# Copyright (C) 2025 MET Norway
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Properties of the production stack that break quietly when they regress.

Two themes, both of them lessons rather than theory.

**Production must not read the working tree while it is running.** The stack
is bind-mounted straight from a git checkout, so anything that re-reads files
at request time turns `git pull` into an unannounced — and half-applied —
deploy. That is not hypothetical: a branch switch once took every HTML page to
500 because Jinja picked up new templates while the Python modules stayed as
they were.

**A control that disappears looks exactly like a control that works.** The
CORS headers once vanished because a router outlived the middleware it named,
and nothing failed loudly. So the access log, the log rotation and the
content-security policy are asserted here too: `curl` cannot tell you that
nobody is recording who calls this service, and it cannot evaluate a CSP at
all.
"""

from __future__ import annotations

import pathlib
import re

import pytest

# D-002's declared-origin set, from the one place that holds it rather than
# copied. Only its KEYS are read — the hosts — never its reason strings.
# §5.1 of the audit plan asks for exactly this: "the design makes
# that set a single named thing that both the enforcement and the test read,
# so they cannot disagree". test_external_origins.py (audit WP-1,
# seq-V1-declared-origins) walks the shipped assets for undeclared hosts;
# this file checks the CSP that enforces the same set at the edge. A second
# copy of the list here is how the two would drift apart.
from test_external_origins import DECLARED_ORIGINS as _D_002

REPO = pathlib.Path(__file__).resolve().parent.parent


def test_templates_are_cached_by_default():
    """No TEMPLATE_AUTO_RELOAD in the environment means the tree is inert."""
    import download_api
    import main

    assert main.TEMPLATE_AUTO_RELOAD is False
    assert main.templates.env.auto_reload is False
    assert download_api.templates.env.auto_reload is False


def test_template_edit_is_invisible_while_running(tmp_path):
    """Editing a template on disk must not change what a running app renders."""
    import main
    from fastapi.testclient import TestClient

    client = TestClient(main.app)
    template = pathlib.Path(main.templates.env.loader.searchpath[0]) / "status.html"
    original = template.read_text()

    before = client.get("/nope", headers={"Accept": "text/html"}).text
    try:
        template.write_text(original.replace("<h1>{{ title }}</h1>", "<h1>SENTINEL</h1>"))
        after = client.get("/nope", headers={"Accept": "text/html"}).text
    finally:
        template.write_text(original)

    assert "SENTINEL" not in after
    assert before == after


def test_production_compose_does_not_enable_live_reload():
    """The dev conveniences must not be switched on in the production stack."""
    prod = (REPO / "docker-compose.prod.yml").read_text()
    assert "TEMPLATE_AUTO_RELOAD" not in prod
    assert "PANEL_AUTORELOAD" not in prod


def test_panel_autoreload_is_opt_in():
    """--autoreload must reach panel serve through a variable, never literally.

    Inspects the command line rather than the whole file, so prose in the
    comments explaining the flag does not trip it.
    """
    entrypoint = (REPO / "docker" / "entrypoint.sh").read_text()
    serve = [ln for ln in entrypoint.splitlines() if ln.strip().startswith("panel serve")]
    assert len(serve) == 1, "expected exactly one panel serve command"
    assert "--autoreload" not in serve[0]
    assert "${AUTORELOAD_ARG}" in serve[0]
    assert "PANEL_AUTORELOAD" in entrypoint


@pytest.mark.parametrize("compose", ["docker-compose.yml"])
def test_dev_keeps_the_conveniences(compose):
    """Turning them off in production must not silently remove them from dev."""
    text = (REPO / compose).read_text()
    assert "TEMPLATE_AUTO_RELOAD: '1'" in text
    assert "PANEL_AUTORELOAD: '1'" in text


def _traefik_block(yaml_text: str) -> str:
    """Run deploy.sh's own awk extractor, so the test cannot drift from it."""
    import re
    import subprocess

    script = (REPO / "docker" / "deploy.sh").read_text()
    match = re.search(r"\|\s*awk '(/\^  traefik:.*?)'\s*\n", script, re.S)
    assert match, "could not find the traefik block extractor in deploy.sh"
    return subprocess.run(
        ["awk", match.group(1)], input=yaml_text, capture_output=True, text=True, check=True
    ).stdout


def test_traefik_block_extractor_covers_exactly_that_service():
    """Over-matching would recreate traefik needlessly; under-matching ships a
    broken router, which is how the CORS headers once silently disappeared."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    block = _traefik_block(compose)

    assert block.strip(), "extracted nothing"
    # Everything that only traefik's own container can provide.
    for middleware in ("secure-headers", "met-nets", "deny-edge", "panel-cors", "traefik-auth"):
        assert f"middlewares.{middleware}" in block, middleware
    assert "traefik-dashboard" in block
    # And no other service's definition. Matched as YAML keys at service
    # indentation, not as substrings: the comments legitimately mention
    # things like http://ncapp:8000.
    service_keys = [ln for ln in block.splitlines() if re.match(r"^  [A-Za-z0-9_-]+:\s*$", ln)]
    assert service_keys == ["  traefik:"], service_keys
    for other in ("routers.panel-static", "routers.api-public", "routers.api-deny"):
        assert other not in block, other


def test_traefik_block_notices_a_middleware_change():
    compose = (REPO / "docker-compose.prod.yml").read_text()
    before = _traefik_block(compose)
    after = _traefik_block(compose.replace("panel-cors", "panel-cors-renamed"))
    assert before != after


def test_traefik_block_ignores_changes_to_other_services():
    """A router rule on ncview is applied when ncview is recreated."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    before = _traefik_block(compose)
    after = _traefik_block(compose.replace("PathPrefix(`/panel/assets`)", "PathPrefix(`/panel/elsewhere`)"))
    assert before == after


def test_deploy_recreates_traefik_when_it_cannot_tell():
    """Unparseable config must fail towards recreating, not towards skipping."""
    script = (REPO / "docker" / "deploy.sh").read_text()
    assert 'if [ -z "$before" ] || [ -z "$after" ]; then' in script
    guard = script[script.index('if [ -z "$before" ]'):]
    assert "SERVICES+=(traefik)" in guard[: guard.index("elif")]


# --------------------------------------------------------------------------
# Observability: the access log, and the rotation that keeps it from filling
# the disk. Both were absent until seq-I1-observability (audit F1, F2).
# --------------------------------------------------------------------------

PROD_SERVICES = ("traefik", "ncview", "ncapp", "worker", "redis")


def _service_block(name: str) -> str:
    """The lines of one service's block, by indentation. Same idea as
    deploy.sh's awk extractor, but for any service rather than traefik."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    out, inside = [], False
    for line in compose.splitlines():
        if re.match(r"^  [A-Za-z0-9_-]+:\s*$", line):
            inside = line.strip() == f"{name}:"
            continue
        if inside:
            out.append(line)
    assert out, f"no {name} service in docker-compose.prod.yml"
    return "\n".join(out)


def test_every_service_is_named_in_the_compose_file():
    """Guards the two tests below: a renamed service would silently pass
    them by matching nothing, so prove the names resolve first."""
    for name in PROD_SERVICES:
        assert _service_block(name).strip(), name


def test_the_edge_keeps_an_access_log():
    """F1: without this, nothing records who calls the service, how often,
    or with which dataset URL — so abuse is undetectable by construction."""
    traefik = _service_block("traefik")
    assert "--accesslog=true" in traefik
    assert "--accesslog.format=json" in traefik, "a parseable log, not 'common'"


def test_the_access_log_drops_credential_headers():
    """Authorization is the dashboard's basic-auth and X-Api-Key is the
    /process_data secret. Neither belongs in a log we keep for weeks."""
    traefik = _service_block("traefik")
    assert "--accesslog.fields.headers.defaultmode=drop" in traefik
    for kept in ("Referer", "User-Agent"):
        assert f"--accesslog.fields.headers.names.{kept}=keep" in traefik, kept
    for secret in ("Authorization", "Cookie", "X-Api-Key"):
        assert f"names.{secret}=keep" not in traefik, secret


@pytest.mark.parametrize("service", PROD_SERVICES)
def test_every_service_rotates_its_logs(service):
    """F2: all five ran json-file with an empty config, so every log grew
    until the disk filled. A log that fills the disk takes the stack with it."""
    block = _service_block(service)
    assert "driver: json-file" in block, service
    assert re.search(r'max-size: "\d+[kmg]"', block), service
    assert re.search(r'max-file: "\d+"', block), service


# --------------------------------------------------------------------------
# The content-security policy (audit F9, D-002). Two separate headers, and
# the distinction is the whole safety property of this step:
#
#   contentSecurityPolicy            enforcing, frame-ancestors ONLY
#   contentSecurityPolicyReportOnly  the rest of the policy, blocking nothing
#
# curl does not evaluate CSP, so all five of deploy.sh's health checks pass
# against a policy that blanks every page in every browser on all sixteen
# embedding sites. That is why the real policy ships report-only, and why the
# flip is a later session's deliberate act -- one that has to change the
# assertions below to make it.
# --------------------------------------------------------------------------

# D-002's set, read from the one place that holds it rather than copied: see
# the import at the top of this file.


def _app_host() -> str:
    """Our own host, read from the router that serves the report endpoint.

    This is a lane I file asking a lane I question, which is the point: it
    needs no agreement with anyone about how D-002's list is spelled.
    """
    compose = (REPO / "docker-compose.prod.yml").read_text()
    rule = [ln for ln in compose.splitlines() if "routers.api-public.rule" in ln]
    assert len(rule) == 1, rule
    host = re.search(r"Host\(`([^`]+)`\)", rule[0])
    assert host, rule[0]
    return host.group(1)


def _declared_exceptions() -> tuple[str, ...]:
    """The two third-party origins, as CSP sources.

    'self' is not one of them: our own host appears in the policy as the
    keyword, not as a host — so it is subtracted, and what remains is "the
    declared origins that are not us".

    Selected by subtracting a HOST rather than by matching the prose in
    WP-1's reason strings. An earlier version keyed off the words "declared
    exception" in those values, which made a lane V reword break a lane I
    test; nothing in that file declares its prose an interface, and this
    way nothing has to. The count is still asserted, so if D-002 ever gains
    a third exception this fails here loudly instead of quietly allowing
    anything.
    """
    hosts = sorted(set(_D_002) - {_app_host()})
    assert len(hosts) == 2, f"D-002 has two declared exceptions besides us, found {hosts}"
    return tuple(f"https://{h}" for h in hosts)


DECLARED_ORIGINS = _declared_exceptions()


def _csp_label(suffix: str) -> str:
    """The value of one secure-headers CSP label, as the compose file sets it."""
    compose = (REPO / "docker-compose.prod.yml").read_text()
    pattern = rf"secure-headers\.headers\.{suffix}=(.*?)[\"']?\s*$"
    for line in compose.splitlines():
        match = re.search(pattern, line.strip())
        if match and "middlewares.secure-headers" in line:
            return match.group(1)
    return ""


def test_the_full_policy_ships_report_only():
    """It must be the Report-Only header. Report-only cannot block anything,
    which is the point: the reports say what the enforcing version WOULD
    break, on real traffic, before it breaks it."""
    policy = _csp_label("contentSecurityPolicyReportOnly")
    assert policy, "no report-only CSP in the production compose"
    assert "default-src 'self'" in policy


def test_the_enforcing_policy_is_still_frame_ancestors_only():
    """seq-I4-enforce-limits (audit WP-7) flips the policy to enforcing, on
    the evidence the report-only soak collects plus the owner's browser check.

    This assertion is the gate on that: the flip cannot happen as a quiet
    edit, because it has to change this test. A header that silently appeared
    or disappeared is how the CORS regression happened (see the docstring).
    """
    enforcing = _csp_label("contentSecurityPolicy")
    assert enforcing.startswith("frame-ancestors"), enforcing
    for directive in ("default-src", "script-src", "img-src", "connect-src", "style-src"):
        assert directive not in enforcing, (
            f"{directive} is in the ENFORCING policy. If this is the WP-7 flip, "
            "that is a deliberate act: update this test and say so."
        )


def test_frame_ancestors_is_not_folded_into_the_report_only_policy():
    """frame-ancestors is IGNORED in report-only mode, so moving it there
    would silently stop restricting who may embed us at all."""
    assert "frame-ancestors" not in _csp_label("contentSecurityPolicyReportOnly")
    assert "frame-ancestors" in _csp_label("contentSecurityPolicy")


def test_the_policy_allows_exactly_the_two_declared_origins():
    """D-002: a third third-party origin needs a new decision record, not a
    commit. The offline test that walks the shipped assets is WP-1's; this
    one pins the policy that enforces the same set at the edge.

    EQUALITY, not containment, and over the whole policy rather than one
    directive. A subset check would say "the declared ones are present",
    which a reintroduced CDN passes happily -- and F9 is precisely that the
    self-hosting of #17 and b8ae819 was never enforced. So a host added to
    img-src, script-src, connect-src or anywhere else fails here.
    """
    policy = _csp_label("contentSecurityPolicyReportOnly")
    for origin in DECLARED_ORIGINS:
        assert origin in policy, origin

    # ws/wss as well as http/https: connect-src is where a WebSocket to
    # somewhere else would go, and it would not look like an http:// URL.
    found = set(re.findall(r"(?:https?|wss?)://[^\s;']+", policy))
    # Our own origin is the one allowed non-'self' spelling: Panel's
    # WebSocket needs the scheme written out.
    allowed = set(DECLARED_ORIGINS) | {"wss://${PUBLIC_HOST}"}
    assert found == allowed, f"undeclared origin in the CSP: {found - allowed}"


def test_the_policy_reports_where_the_app_can_receive_them():
    """A policy with nowhere to report to is a policy nobody learns from,
    and the soak that WP-7 depends on would collect nothing."""
    policy = _csp_label("contentSecurityPolicyReportOnly")
    assert "report-uri /csp-report" in policy, "the universally-supported form"
    assert "report-to csp-endpoint" in policy, "the current form"
    traefik = _service_block("traefik")
    assert "Reporting-Endpoints=csp-endpoint=" in traefik, "report-to needs this header to resolve"
    assert "/csp-report" in traefik


def test_the_report_route_is_publicly_reachable():
    """The reporters are the browsers of real users on sixteen other sites.
    Behind met-nets -- which seq-I2-real-client-ips is about to make real --
    the soak would only ever see MET's own traffic."""
    ncapp = _service_block("ncapp")
    public = [ln for ln in ncapp.splitlines() if "routers.api-public.rule" in ln]
    assert len(public) == 1, public
    assert "PathPrefix(`/csp-report`)" in public[0]
    for private in ("routers.api.rule", "routers.api-internal.rule"):
        line = [ln for ln in ncapp.splitlines() if private in ln]
        assert "/csp-report" not in "".join(line), private


def test_script_src_declares_inline_eval_and_blob():
    """Every weakening of script-src is written out rather than left implied
    (the audit plan's rule 3). All three are real weakenings.

    'unsafe-inline': Bokeh and Panel emit inline <script> and <style> blocks,
    so the policy cannot hold without it today.

    'unsafe-eval' and blob': the earlier spelling of this test asserted that
    eval was ABSENT, on purpose, so that adding it could not be a quiet edit
    -- the report-only soak had to say it was needed first. It has.

    Two instruments, and only one names a file. The sink logs that eval
    happens, never which script did it; Firefox's console attributes, and
    splits the 17 blocks across ipywidgets_bokeh.js (5), jupyter-leaflet's
    index.js (5), bokeh-gl.min.js (4) and panel.min.js (3). Two of those four
    are Panel and Bokeh core, so this is not the widget bridge alone and the
    WP-7 flip without eval would blank every page, not only the maps.

    blob: has at least two sources and one is ours -- the embed script ncapp
    returns fetches autoload.js as a Blob, URL.createObjectURL's it and
    appends that as a <script>; es-module-shims.min.js does the same for
    module shims. Which one the reported blocks came from is not established;
    that both do it is, which is why blob: cannot be dropped later as the
    bridge's. The worker-src blob: entry is a different directive either way.

    With all three present script-src constrains almost nothing -- an
    injected string runs. The policy's remaining value is in the origin
    directives, which the tests above pin, so a weakening THERE still fails.
    """
    policy = _csp_label("contentSecurityPolicyReportOnly")
    assert "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:" in policy
    assert "style-src 'self' 'unsafe-inline'" in policy
    # script-src only. Stylesheets need no eval and none was ever reported,
    # so a second occurrence means a directive grew one by accident.
    assert policy.count("'unsafe-eval'") == 1, policy


# --------------------------------------------------------------------------
# The client IP, and the controls that are only worth anything once it is real
# (audit F5, F6, F7, F12, F15 — seq-I2-real-client-ips).
#
# Every one of these was true on 2026-12-03 and must not come back. They are
# asserted on the files that configure the behaviour, not on the prose around
# it: a reworded comment is not a regression, a changed value is.
# --------------------------------------------------------------------------


def test_the_rootless_installer_preserves_the_client_ip():
    """F5: rootlesskit's default "builtin" port driver proxies inbound
    connections from inside the network namespace, so Traefik saw the bridge
    gateway as the client for every request and a source-IP allowlist could
    only match everyone or nobody.

    Asserted on the installer rather than on the live daemon, because the
    drop-in lives outside this repo: this is the only place a rebuilt host
    would read it from, and without it the next install silently goes back to
    SNAT with every control below still looking configured.
    """
    script = (REPO / "docker" / "install_rootless_docker.sh").read_text()
    assert 'DOCKERD_ROOTLESS_ROOTLESSKIT_PORT_DRIVER=slirp4netns' in script
    # Written before the daemon is enabled, or a fresh install comes up on the
    # builtin driver and needs a restart nobody knows to do.
    assert script.index("PORT_DRIVER=slirp4netns") < script.index(
        "systemctl --user enable --now docker"
    ), "the drop-in must be written before the daemon is enabled"


def _uncommented(text: str) -> str:
    """The lines of a shell or YAML file that are not comments.

    Every assertion below is about configuration, never about the prose
    around it. Without this, explaining a fixed bug in a comment trips the
    test written to catch that bug — which happened while writing these.
    """
    return "\n".join(
        ln for ln in text.splitlines() if not ln.lstrip().startswith("#")
    )


def test_the_dashboard_is_not_behind_an_inert_allowlist():
    """F15: traefik.metviz.met.no resolves publicly and answered 401 from
    anywhere, so basic-auth was the only thing in front of the router table,
    the middleware list and every dataset URL in flight. Its router carried
    met-nets, which defaulted to 0.0.0.0/0 and named nobody.

    The dashboard is operator-only, so unlike the met-internal routes it can
    be tightened on no traffic evidence at all — which is why it has its own
    middleware rather than sharing met-nets' fate.
    """
    traefik = _uncommented(_service_block("traefik"))

    router = [ln for ln in traefik.splitlines() if "routers.traefik-dashboard.middlewares" in ln]
    assert len(router) == 1, router
    assert "dashboard-nets" in router[0], router[0]
    assert "traefik-auth" in router[0], "basic-auth must stay as well, not be replaced"
    assert "met-nets" not in router[0], (
        "the dashboard is back on the shared allowlist, which is held permissive"
    )

    allowlist = [ln for ln in traefik.splitlines() if "dashboard-nets.ipallowlist.sourcerange" in ln]
    assert len(allowlist) == 1, allowlist
    value = allowlist[0].split("sourcerange=", 1)[1].rstrip('"')
    assert "0.0.0.0/0" not in value, "an unset variable must deny, not admit the internet"
    for wide in ("172.18.0.0/16", "172.17.0.0/16", "172.16.0.0/12", "::/0"):
        assert wide not in value, f"{wide} in the allowlist permits everyone"


def test_the_met_allowlist_is_held_permissive_on_purpose():
    """The inverse assertion, and it is deliberate.

    `met-nets` still defaults to 0.0.0.0/0, so F5's enforcing half is open.
    That is epifanio's decision of 2026-12-03 on evidence from the access log
    that `seq-I2-real-client-ips` had just switched on, not an oversight:

    - real MET clients arrive from 10.112.4.0/24, which is in neither of the
      ranges originally named for this variable;
    - and /bokehplot and /metviz are EMBED entry points like the public /TSP,
      one of them observed in use by a MET Drupal site. If a site outside
      met.no embeds either, the iframe is fetched by the end user's browser
      from their own address, so an allowlist here blanks the plot there —
      invisibly, because curl reports 200 either way.

    This test exists so that closing it is a deliberate act with a diff,
    rather than someone reading the 0.0.0.0/0 as the old defect and quietly
    "fixing" it. Whoever sets MET_IP_RANGES changes this test and says what
    evidence they had. The query to gather it is in the compose comment.
    """
    traefik = _uncommented(_service_block("traefik"))
    allowlist = [ln for ln in traefik.splitlines() if "met-nets.ipallowlist.sourcerange" in ln]
    assert len(allowlist) == 1, allowlist
    assert "${MET_IP_RANGES:-0.0.0.0/0}" in allowlist[0], (
        "met-nets' default changed. If this is the deliberate enforcing step, "
        "update this test and record the evidence; see the compose comment for "
        "the log query that produces it."
    )
    # And it must still be ON the routes it is meant to protect, so that
    # setting the variable is all that enforcement takes.
    ncapp = _uncommented(_service_block("ncapp"))
    for router in ("routers.api-internal.middlewares", "routers.api.middlewares"):
        line = [ln for ln in ncapp.splitlines() if router in ln]
        assert len(line) == 1, (router, line)
        assert "met-nets" in line[0], f"{router} lost the allowlist it is supposed to carry"


def test_uvicorn_does_not_trust_a_caller_supplied_forwarded_for():
    """F6: with `--forwarded-allow-ips=*`, uvicorn trusts any peer and takes
    X-Forwarded-For's FIRST entry as the client — the end a caller writes. So
    every per-IP log line or decision the app made was forgeable with a
    header, which would have made WP-5's usage log fiction.

    Scoped to a network instead, uvicorn walks the list in reverse and takes
    the first untrusted hop.
    """
    ncapp = _uncommented(_service_block("ncapp"))
    flags = [ln for ln in ncapp.splitlines() if "--forwarded-allow-ips" in ln]
    assert len(flags) == 1, flags
    value = flags[0].split("--forwarded-allow-ips=", 1)[1].strip().rstrip("'")
    assert value != "*", "X-Forwarded-For is caller-controlled again"
    assert "*" not in value, value
    # --proxy-headers without a trusted list does nothing useful, and a
    # trusted list without --proxy-headers is not consulted at all.
    assert "--proxy-headers" in ncapp


def test_the_entrypoint_carries_no_literal_cookie_secret():
    """F7: `panel serve --cookie-secret my_super_safe_cookie_secret` sat in a
    public repository. Low impact while no Panel auth is configured, but it is
    what any future Panel auth or signed-cookie feature would rest on.

    Asserted on the `panel serve` line, not the whole file, so the prose
    explaining the variable does not trip it.
    """
    entrypoint = (REPO / "docker" / "entrypoint.sh").read_text()
    serve = [ln for ln in entrypoint.splitlines() if ln.strip().startswith("panel serve")]
    assert len(serve) == 1, "expected exactly one panel serve command"
    assert "my_super_safe_cookie_secret" not in serve[0]
    # No --cookie-secret flag AT ALL. PANEL_COOKIE_SECRET is the environment
    # variable Panel's serve command reads for this option, and Bokeh refuses
    # to start when the value arrives both ways: "Supply cookie secret either
    # using environment variable or via explicit argument, not both". The
    # first version of this fix passed both and put the Panel apps into a 502
    # crash loop. It is also better not to: a secret on a command line is
    # readable in `ps` by every process on the host.
    assert "--cookie-secret" not in serve[0], (
        "Panel reads PANEL_COOKIE_SECRET from the environment; passing the "
        "flag as well makes bokeh refuse to start"
    )
    # And nowhere else in the file as a FALLBACK — the failure mode that
    # would look fixed and not be. Comments excluded: the one above the guard
    # quotes the old value to say what it was, which is documentation.
    assert "my_super_safe_cookie_secret" not in _uncommented(entrypoint)
    # The variable still has to reach the process, or nothing sets the secret.
    assert "PANEL_COOKIE_SECRET" in _uncommented(entrypoint)


def test_production_has_no_fallback_cookie_secret():
    """A default here would defeat the point: Panel would start, pages would
    render, and the secret would be whatever the fallback says — the same bug
    with a different string in it, and invisible."""
    ncview = _service_block("ncview")
    line = [ln for ln in ncview.splitlines() if "PANEL_COOKIE_SECRET" in ln]
    assert len(line) == 1, line
    assert "${PANEL_COOKIE_SECRET}" in line[0], line[0]
    assert ":-" not in line[0], "no default: an unset secret must stop the start, not be papered over"


def test_the_entrypoint_refuses_to_start_without_a_cookie_secret():
    """And it must actually exit, not warn. Checked by running the guard's
    own logic rather than by reading it: a guard that only logs is the
    fallback above wearing a different hat."""
    import subprocess

    entrypoint = (REPO / "docker" / "entrypoint.sh").read_text()
    start = entrypoint.index('if [ -z "${PANEL_COOKIE_SECRET}" ]; then')
    guard = entrypoint[start : entrypoint.index("\nfi\n", start) + 4]

    # Production shape: no secret, no PANEL_AUTORELOAD -> must exit non-zero.
    prod = subprocess.run(
        ["bash", "-c", guard], capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "PANEL_COOKIE_SECRET": "", "PANEL_AUTORELOAD": ""},
    )
    assert prod.returncode != 0, "an unset secret must stop production from starting"
    assert "PANEL_COOKIE_SECRET" in prod.stderr

    # Dev shape: no secret, but autoreload on -> must carry on.
    dev = subprocess.run(
        ["bash", "-c", guard + "\necho \"$PANEL_COOKIE_SECRET\""], capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "PANEL_COOKIE_SECRET": "", "PANEL_AUTORELOAD": "1"},
    )
    assert dev.returncode == 0, dev.stderr
    assert dev.stdout.strip(), "dev must get a value, not an empty secret"

    # A secret already set -> untouched, in either shape.
    for autoreload in ("", "1"):
        kept = subprocess.run(
            ["bash", "-c", guard + "\necho \"$PANEL_COOKIE_SECRET\""], capture_output=True, text=True,
            env={"PATH": "/usr/bin:/bin", "PANEL_COOKIE_SECRET": "sentinel", "PANEL_AUTORELOAD": autoreload},
        )
        assert kept.returncode == 0, kept.stderr
        assert kept.stdout.strip() == "sentinel"


def test_the_dev_compose_refuses_to_run_without_an_opt_in():
    """F12: metviz-host IS production and serves from this working tree, and
    `docker-compose.yml` publishes 6379/7000/8000 while setting
    DOWNLOAD_SIGNING_KEY to 'change-me-in-production'. A bare
    `docker compose up` here — one forgotten `-f` — exposes an
    unauthenticated Redis and switches the signing key under every in-flight
    download link.

    Nothing in a compose file can tell which host it is on, so the guard
    requires an opt-in that production does not have. Compose interpolates the
    whole file at load time, so no subcommand slips past it.
    """
    dev = (REPO / "docker-compose.yml").read_text()
    assert "${METVIZ_DEV:?" in dev, "the dev stack has no opt-in guard"
    # The message has to say what to do, or it is a puzzle rather than a guard.
    guard = dev[dev.index("${METVIZ_DEV:?") :]
    guard = guard[: guard.index("}")]
    for needed in ("docker-compose.prod.yml", "METVIZ_DEV=1", "production"):
        assert needed in guard, needed
    # And production must not accidentally satisfy it.
    assert "METVIZ_DEV" not in (REPO / "docker-compose.prod.yml").read_text()


def test_the_dangerous_dev_values_are_still_in_the_dev_file():
    """The guard is what makes the dev file safe to leave as it is. If someone
    'fixes' F12 by making the dev stack production-shaped instead, this test
    is where that choice gets noticed — and the guard would then be guarding
    nothing while still refusing to run."""
    dev = (REPO / "docker-compose.yml").read_text()
    assert "change-me-in-production" in dev
    assert '"6379:6379"' in dev

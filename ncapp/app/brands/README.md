# Site brands

One JSON file per embedding site. `branding.py` loads every `*.json` here at
import and picks one per request, so adding a site needs no code change —
drop in a file, put its logo in `metviz/assets/`, and restart ncapp.

## Fields

| Field | Required | Meaning |
| --- | --- | --- |
| `key` | yes | Short identifier; also the value accepted by `?brand=`. |
| `product` | yes | Shown large in the header bar. |
| `org` | yes | Shown small under the product name. |
| `org_url` | yes | Link target for the organisation in the footer. |
| `logo` | no | Filename in `metviz/assets/`, inlined as a data URI. Omit for a type-only header. |
| `origins` | no | Hostnames that select this brand. `*.example.org` matches subdomains and `example.org` itself. |
| `default` | no | Exactly one brand should set this; it is used when nothing else matches. |
| `colors` | no | `header_background`, `header_text`, `link`, `link_dark`. Missing keys fall back to the ADC values. |

## What is *not* per-brand

The header follows the embedding site. Attribution does not: MET Norway runs
MetViz for all of these sites, so the footer always reads "MetViz is provided
by MET Norway" and carries the copyright, GPL v3.0 and source link, whichever
brand is selected. Those live in `branding.py` as `PROVIDER`, `PROVIDER_URL`,
`COPYRIGHT`, `LICENSE_NAME` and `SOURCE_URL` — not as brand fields.

A brand's `org` / `org_url` therefore name the *embedding site* and appear only
in the header, never as the service provider.

## Configured sites

| Origin | Key | Logo | Colours |
| --- | --- | --- | --- |
| `adc.met.no` (+ `*.met.no` fallback) | `adc` | yes | yes |
| `cvl.eo.esa.int` | `cvl` | — | — |
| `sios-svalbard.org` | `sios` | — | — |
| `nordatanet.no` | `nordatanet` | — | — |
| `satellittdata.no` | `satellittdata` | — | — |
| `gcw.met.no` | `gcw` | — | — |
| `data.arcticobserving.org` | `arcticobserving` | — | — |
| `yopp.met.no` | `yopp` | — | — |
| `applicate.met.no` | `applicate` | — | — |
| `data.met.no` | `metdata` | — | — |

Entries marked "—" inherit the ADC logo-less header and the fallback colours.
Fill them in by adding `logo` (with the file in `metviz/assets/`) and `colors`.
An explicitly listed `*.met.no` subdomain beats the ADC wildcard, so `gcw.met.no`
resolves to `gcw`, not `adc`.

## How a brand is chosen

First match wins:

1. `?brand=<key>` on the request — an explicit override for embedders.
2. The `Origin` request header.
3. The host of the `Referer` header — this is what identifies an embedding page.
4. The `Host` the request arrived on, so a dedicated hostname can carry its own brand.
5. The brand marked `default`.

Note the site's referrer policy affects step 3: MetViz sends
`strict-origin-when-cross-origin`, so a cross-origin embedder supplies its
origin but not the full path, which is all this needs.

## Adding a site

```json
{
  "key": "example",
  "product": "Example Data Portal",
  "org": "Example Institute",
  "org_url": "https://example.org",
  "logo": "example_logo.png",
  "origins": ["example.org", "*.example.org"],
  "colors": { "header_background": "#123456", "link": "#1a6fb0" }
}
```

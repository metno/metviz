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

Licence, copyright and the source-code link are **not** per-brand: they describe
the software, not the site embedding it, so they appear on every page.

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
